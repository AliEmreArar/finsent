"""Bring market data up to date from Yahoo Finance (the chart endpoint, free, delayed).

The original history (``bist_model_ready.db``) is never modified. New bars go
to a separate SQLite file (``FINSENT_MARKET_UPDATES``, default
``data/market/bist_updates.db``) with the same ``model_data`` columns plus a
real ``open``; ``market.extract_market`` in ``auto`` mode serves the original
history up to its last day and the updates after it.

Indicators (RSI/MACD/SMA/Bollinger) and the day's change are computed on the
stores' own series (~300 days of warm-up) continued by Yahoo's new bars, on the
scale of today's shares: splits and bonus issues are recorded in the updates
store and divided out when the stores are read (``adjustments``). A bar with no
trade is not stored, and a change beyond the exchange's limits that no recorded
action explains is left empty. Market cap columns are not available from Yahoo
and stay NULL.

The bars are asked for directly (``world.Http``: this project's own User-Agent, request starts
spaced out, HTTP 418 / 429 stops the run), one request a symbol; the ``yfinance`` package, which
presents itself as a browser, is not used. Only finished sessions are stored: a run during the
session, or in the half hour after it while the closing auction's price is still on its way,
leaves today for the next run (a bar stored half-way used to count as the day's bar for good).

A symbol whose request failed (a timeout that outlasted the retries) is remembered with the first
day of the window it was asked for (the ``owed`` table) and asked again from that day by the next run, whether or not
the market has a new session by then: the store's last day moves on with the other symbols, so
without this the day would stay a hole in that symbol's history for good.

    python -m finsent.market_refresh               # from the day after the last stored bar to today
    python -m finsent.market_refresh --start 2026-10-01 --symbols ASELS,THYAO
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import threading
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import adjustments, market, world
from .config import Settings, get_settings
from .market import compute_indicators

log = logging.getLogger(__name__)

INDEX_TICKER = "XU100.IS"
FX_TICKER = "USDTRY=X"
# A session's bar is the day's bar this long after the continuous session ends: the closing auction
# prints ten minutes later and Yahoo is a quarter of an hour behind.
SETTLE_S = 30 * 60
WORKERS = 2                       # requests in flight; their starts are spaced by world.YAHOO_INTERVAL_S whatever this is
ABSENT_DAYS = 7                   # a code from KAP that Yahoo did not know is asked about again after this long
TABLE_COLUMNS = [
    "symbol", "date", "open", "close", "low", "high", "volume", "volume_try", "BIST",
    "usd_kur_price", "close_usd", "relative_to_index", "volume_usd", "market_cap_try",
    "pct_change", "RSI_14", "MACD_12_26_9", "MACDh_12_26_9", "MACDs_12_26_9", "SMA_50", "SMA_200",
    "BBL_20_2.0_2.0", "BBM_20_2.0_2.0", "BBU_20_2.0_2.0", "source",
]


def updates_path(settings: Settings) -> Path:
    return Path(settings.market_updates_path)


def _ensure_table(conn: sqlite3.Connection) -> None:
    cols = ", ".join(f'"{c}" {"TEXT" if c in ("symbol", "date", "source") else "REAL"}' for c in TABLE_COLUMNS)
    conn.execute(f"CREATE TABLE IF NOT EXISTS model_data ({cols}, PRIMARY KEY (symbol, date))")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_updates_date ON model_data(date)")
    # codes seen in KAP that had no bars at the source when asked (funds, issuers of bonds, a listing that has not begun)
    conn.execute("CREATE TABLE IF NOT EXISTS absent (symbol TEXT PRIMARY KEY, asked TEXT NOT NULL)")
    # symbols whose request failed, with the first day each lacks: asked again from there by the next run
    conn.execute("CREATE TABLE IF NOT EXISTS owed (symbol TEXT PRIMARY KEY, since TEXT NOT NULL)")
    adjustments.ensure(conn)                   # splits and bonus issues, and the jumps nothing explains yet


def history_last_date(settings: Settings) -> date | None:
    uri = f"file:{settings.market_sqlite_path}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        row = conn.execute("SELECT MAX(date) FROM model_data").fetchone()
    return date.fromisoformat(row[0][:10]) if row and row[0] else None


def updates_last_date(settings: Settings) -> date | None:
    """Last day with a full set of bars. A thin last day (Yahoo had only a handful of symbols when
    the refresh ran) does not count, so the next refresh fetches it again instead of skipping it."""
    p = updates_path(settings)
    if not p.exists():
        return None
    with sqlite3.connect(p) as conn:
        try:
            rows = conn.execute("SELECT date, COUNT(*) FROM model_data GROUP BY date "
                                "ORDER BY date DESC LIMIT 30").fetchall()
        except sqlite3.OperationalError:
            return None
    if not rows:
        return None
    typical = sorted(n for _, n in rows)[len(rows) // 2]
    full = [d for d, n in rows if n >= 0.5 * typical]
    return date.fromisoformat((full[0] if full else rows[-1][0])[:10])


def absent_symbols(settings: Settings, today: date | None = None) -> set[str]:
    """Codes that had no bars at the source when last asked, less than ``ABSENT_DAYS`` ago."""
    p = updates_path(settings)
    if not p.exists():
        return set()
    since = ((today or date.today()) - timedelta(days=ABSENT_DAYS)).isoformat()
    with sqlite3.connect(p) as conn:
        try:
            return {r[0] for r in conn.execute("SELECT symbol FROM absent WHERE asked > ?", (since,))}
        except sqlite3.OperationalError:
            return set()


def owed_symbols(settings: Settings) -> dict[str, date]:
    """Symbols whose request failed in an earlier run, each with the first day it may lack (the start of that run's window)."""
    p = updates_path(settings)
    if not p.exists():
        return {}
    with sqlite3.connect(p) as conn:
        try:
            return {r[0]: date.fromisoformat(r[1][:10]) for r in conn.execute("SELECT symbol, since FROM owed")}
        except sqlite3.OperationalError:       # a store from before the table
            return {}


def symbol_universe(settings: Settings, extra: set[str] | None = None) -> list[str]:
    """Symbols still trading at the end of the history, plus anything already in the
    updates DB and any ``extra`` codes (e.g. new listings seen in KAP disclosures): those that look
    like a stock's code (four or five characters; three are funds) and were not found missing at
    the source in the last days (each costs a request of its own)."""
    uri = f"file:{settings.market_sqlite_path}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        cutoff = conn.execute("SELECT date(MAX(date), '-30 day') FROM model_data").fetchone()[0]
        rows = {r[0] for r in conn.execute("SELECT DISTINCT symbol FROM model_data WHERE date >= ?", (cutoff,))}
    p = updates_path(settings)
    if p.exists():
        with sqlite3.connect(p) as conn:
            try:
                rows |= {r[0] for r in conn.execute("SELECT DISTINCT symbol FROM model_data")}
            except sqlite3.OperationalError:
                pass
    rows |= {s for s in (extra or set()) - absent_symbols(settings) if s.isascii() and s.isalnum() and s.isupper() and 4 <= len(s) <= 5}
    return sorted(rows)


def _bars(http: world.Http, ticker: str, start: date, now: datetime, open_session: bool) -> list[tuple]:
    """One ticker's daily bars from ``start``: ``(date, open, high, low, close, volume, dividend)``,
    finished sessions only unless ``open_session``. A ticker the source does not know gives none."""
    p1 = int(datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc).timestamp())
    p2 = int((now + timedelta(days=1)).timestamp())
    url = f"{world.YAHOO}{urllib.parse.quote(ticker, safe='')}?interval=1d&period1={p1}&period2={p2}"
    try:
        payload = json.loads(http.get(url))
    except urllib.error.HTTPError:             # 400 / 404: not a ticker there
        return []
    return world.parse_chart(payload, now, settle_s=SETTLE_S, open_session=open_session)[0]


def _download(tickers: list[str], start: date, end: date, http: world.Http | None = None, now: datetime | None = None,
              open_tickers: tuple[str, ...] = (FX_TICKER,), user_agent: str | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Daily bars of every ticker between two days, one request each: a frame of ``ticker,
    trade_date, open, high, low, close, volume`` and the tickers whose request failed. The session
    that has not closed is left out, except for ``open_tickers`` (the dollar rate: a stock's row
    carries the rate at the time of the run, as it always has). A "slow down" answer from the
    source ends the download with ``world.RateLimited``: nothing of it is kept."""
    http = http or world.Http(user_agent or get_settings().world_user_agent, world.YAHOO_INTERVAL_S)
    now = now or datetime.now(timezone.utc)
    stop = threading.Event()

    def one(ticker: str) -> list[tuple]:
        if stop.is_set():
            raise world.RateLimited("stopped after a slow-down answer")
        try:
            return _bars(http, ticker, start, now, ticker in open_tickers)
        except world.RateLimited:
            stop.set()
            raise

    frames, failed = [], []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(one, t): t for t in tickers}
        for n, fut in enumerate(as_completed(futures), 1):
            ticker = futures[fut]
            try:
                rows = fut.result()
            except world.RateLimited:
                pool.shutdown(wait=True, cancel_futures=True)
                raise
            except Exception as exc:  # noqa: BLE001 - one ticker must not lose the run
                failed.append(ticker)
                log.warning("market refresh: %s failed: %s", ticker, str(exc)[:160])
                continue
            rows = [r for r in rows if start.isoformat() <= r[0] <= end.isoformat()]
            if rows:
                x = pd.DataFrame(rows, columns=["trade_date", "open", "high", "low", "close", "volume", "dividend"])
                frames.append(pd.DataFrame({
                    "ticker": ticker, "trade_date": [date.fromisoformat(d) for d in x["trade_date"]],
                    **{c: pd.to_numeric(x[c], errors="coerce").to_numpy(dtype="float64") for c in ("open", "high", "low", "close", "volume")},
                }))
            if n % 100 == 0:
                log.info("market refresh: %d/%d tickers", n, len(futures))
    order = {t: i for i, t in enumerate(tickers)}
    frames.sort(key=lambda f: order[f["ticker"].iat[0]])
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), sorted(failed)


INDICATORS = ["pct_change", "rsi_14", "macd", "macd_hist", "macd_signal", "sma_50", "sma_200", "bb_lower", "bb_mid", "bb_upper"]
STORE_INDICATORS = {"pct_change": "pct_change", "rsi_14": "RSI_14", "macd": "MACD_12_26_9", "macd_hist": "MACDh_12_26_9",
                    "macd_signal": "MACDs_12_26_9", "sma_50": "SMA_50", "sma_200": "SMA_200", "bb_lower": "BBL_20_2.0_2.0",
                    "bb_mid": "BBM_20_2.0_2.0", "bb_upper": "BBU_20_2.0_2.0"}
SCALED = tuple(c for c in adjustments.PRICE_COLS if c in INDICATORS)        # the indicators that move with the price


def _stored_closes(settings: Settings, since: date, until: date, hist_end: date | None) -> pd.DataFrame:
    """``symbol, trade_date, close, high, low, volume_try`` of both stores between two days, each
    day's own prices (no adjustment), filler bars left out: the history up to its last day, the
    updates store after it."""
    q = "SELECT symbol, substr(date, 1, 10) AS d, close, high, low, volume_try FROM model_data WHERE date >= ? AND date <= ?"
    parts = []
    stores = [(settings.market_sqlite_path, since, min(until, hist_end) if hist_end else None),
              (str(updates_path(settings)), max(since, hist_end + timedelta(days=1)) if hist_end else since, until)]
    for path, lo, hi in stores:
        if hi is None or lo > hi or not Path(path).exists():
            continue
        try:
            with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
                parts.append(pd.read_sql_query(q, conn, params=[lo.isoformat(), hi.isoformat() + "~"]))
        except (sqlite3.Error, pd.errors.DatabaseError):           # no updates store yet
            continue
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["symbol", "d", "close", "high", "low", "volume_try"])
    df["trade_date"] = pd.to_datetime(df.pop("d")).dt.date
    for c in ("close", "high", "low", "volume_try"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df[df["close"].notna() & ~adjustments.filler(df)].reset_index(drop=True)


def _yahoo_actions(conn: sqlite3.Connection, stored: pd.DataFrame, older: pd.DataFrame, new: pd.DataFrame, first: dict[str, date],
                   path: Path) -> dict[str, date]:
    """Splits Yahoo has adjusted its series for since the store took those days: its closes of
    days the store holds against the stored ones (``adjustments.yahoo_breaks``), recorded. {symbol: earliest ex_date}."""
    found: dict[str, date] = {}
    if stored.empty or older.empty:
        return found
    first_new = new.groupby("symbol")["trade_date"].min().to_dict() if len(new) else {}
    st = adjustments.apply(stored, adjustments.load(path, sources=("yahoo",)))
    both = older[["symbol", "trade_date", "close"]].merge(st[["symbol", "trade_date", "close"]], on=["symbol", "trade_date"], suffixes=("_y", "_s"))
    for sym, g in both.sort_values("trade_date").groupby("symbol", sort=True):
        for ex, f in adjustments.yahoo_breaks(list(zip(g["trade_date"], g["close_s"] / g["close_y"])), first_new.get(sym, first[sym])):
            adjustments.record(conn, sym, ex, f, "yahoo")
            found[sym] = min(found.get(sym, ex), ex)
    conn.commit()
    return found


def _takas_actions(settings: Settings, conn: sqlite3.Connection, jumps: list[tuple[str, date, float]]) -> dict[str, date]:
    """The jumps (symbol, day, close / previous close) the custody totals explain as a bonus issue
    or a split, recorded. {symbol: earliest ex_date}."""
    found: dict[str, date] = {}
    if not jumps:
        return found
    totals = adjustments.takas_totals(settings, sorted({s for s, _, _ in jumps}), min(d for _, d, _ in jumps) - timedelta(days=adjustments.TAKAS_DAYS))
    for sym, day, ratio in jumps:
        f = adjustments.takas_factor(totals.get(sym, []), day, ratio)
        if f:
            adjustments.record(conn, sym, day, f, "takas")
            found[sym] = min(found.get(sym, day), day)
    conn.commit()
    return found


# Sessions after a jump no recorded action explains during which an indicator's window still
# reaches over it: it measures the jump there, not the market (a -87 % day keeps RSI near 20 for
# two months), so it is left empty. The day's own change is left empty on the jump day.
AFTER_JUMP = {"pct_change": 1, "rsi_14": 60, "macd": 60, "macd_signal": 60, "macd_hist": 60, "sma_50": 50, "sma_200": 200,
              "bb_lower": 20, "bb_mid": 20, "bb_upper": 20}


def _blank_after_jumps(df: pd.DataFrame) -> tuple[pd.DataFrame, list[tuple[str, date, float]]]:
    """The computed series (``compute_indicators``) with the indicators a jump beyond
    ``adjustments.JUMP`` still reaches left empty (``AFTER_JUMP``), and the jumps: (symbol, day,
    close / previous close). The series is on today's scale, so a jump left in it is one that no
    recorded action explains; it is not a session's move (the limit is ±10 %), and as one it led
    the losers' list, the breadth and the signals."""
    df = df.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
    ratio = df["close"] / df.groupby("symbol")["close"].shift(1)
    jump = (ratio - 1).abs() > adjustments.JUMP
    if not jump.any():
        return df, []
    pos = df.groupby("symbol").cumcount()
    since = pos - pos.where(jump).groupby(df["symbol"]).ffill()
    for col, span in AFTER_JUMP.items():
        if col in df.columns:
            df.loc[since < span, col] = np.nan
    return df, list(zip(df.loc[jump, "symbol"], df.loc[jump, "trade_date"], ratio[jump].astype(float)))


def _rebuild(settings: Settings, conn: sqlite3.Connection, symbols: dict[str, date], hist_end: date | None) -> int:
    """After a new action: the updates store's indicators of each symbol from its ex_date on,
    computed again on the adjusted series (the prices stay: they are each day's own). Rows."""
    n = 0
    adj = adjustments.load(updates_path(settings))
    sets = ", ".join(f'"{c}" = ?' for c in STORE_INDICATORS.values())
    for sym, ex in sorted(symbols.items()):
        f = market.load_auto(settings, ex - timedelta(days=420), date(9999, 12, 31), [sym])
        f = f[~adjustments.filler(f) & f["close"].notna()]
        if f.empty:
            continue
        comp, jumps = _blank_after_jumps(compute_indicators(f[["symbol", "trade_date", "close"]].copy()))
        low = max(ex, hist_end + timedelta(days=1)) if hist_end else ex
        comp = comp[comp["trade_date"] >= low]
        for s_, d, r in jumps:
            if d >= low:
                adjustments.note_jump(conn, s_, d, r)
        comp = adjustments.apply(comp, adj, inverse=True, columns=SCALED)
        rows = [tuple(None if pd.isna(v) else float(v) for v in r[2:]) + (r[0], str(r[1]))
                for r in comp[["symbol", "trade_date", *STORE_INDICATORS]].itertuples(index=False, name=None)]
        conn.executemany(f"UPDATE model_data SET {sets} WHERE symbol = ? AND date = ?", rows)
        n += len(rows)
    conn.commit()
    return n


def _indicators(settings: Settings, bars: pd.DataFrame, first: dict[str, date], end: date, hist_end: date | None) -> pd.DataFrame:
    """The new days of each symbol (from ``first[symbol]``) with their change and indicators,
    every price on its own day's scale, as the store keeps them.

    The series the indicators run on is the store's own (on today's scale, ``adjustments``) up to
    the first new day, then Yahoo's new bars: Yahoo's older days are not a base (they were the
    base until December 2026, and they are adjusted for a split when Yahoo has caught up and not
    when it has not, or are filler bars). A symbol the store has no days of before its window
    (a new listing) runs on Yahoo's own. On the way, actions Yahoo has adjusted for, and jumps the
    custody data explains, are recorded (``adjustments``), and the stored days after such an
    action get their indicators again."""
    if bars.empty:
        return bars.reindex(columns=[*bars.columns, *INDICATORS])
    path = updates_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    stored = _stored_closes(settings, bars["trade_date"].min(), end, hist_end)
    stored = stored[stored["symbol"].isin(set(bars["symbol"]))]
    older = bars[bars["trade_date"] < bars["symbol"].map(first)]
    new = bars[bars["trade_date"] >= bars["symbol"].map(first)]
    before = stored[stored["trade_date"] < stored["symbol"].map(first)]

    def build() -> tuple[pd.DataFrame, list[tuple[str, date, float]]]:
        yahoo, every = adjustments.load(path, sources=("yahoo",)), adjustments.load(path)
        own = adjustments.apply(new, yahoo, inverse=True)        # Yahoo's scale -> each day's own prices
        base = adjustments.apply(before, every)[["symbol", "trade_date", "close"]]
        lone = older[~older["symbol"].isin(set(base["symbol"]))]
        base = pd.concat([base, adjustments.apply(adjustments.apply(lone, yahoo, inverse=True), every)[["symbol", "trade_date", "close"]]])
        series = pd.concat([base.assign(_new=False), adjustments.apply(own, every).assign(_new=True)], ignore_index=True)
        out, jumps = _blank_after_jumps(compute_indicators(series))
        fresh = out["_new"].astype(bool)
        days = set(zip(out.loc[fresh, "symbol"], out.loc[fresh, "trade_date"]))
        return adjustments.apply(out[fresh].drop(columns="_new"), every, inverse=True), [j for j in jumps if (j[0], j[1]) in days]

    with sqlite3.connect(path) as conn:
        _ensure_table(conn)
        found = _yahoo_actions(conn, stored, older, new, first, path)
        rows, jumps = build()
        known = {(s, d) for s, d, _ in jumps}
        explained = _takas_actions(settings, conn, jumps + [j for j in adjustments.open_jumps(path, end) if (j[0], j[1]) not in known])
        # computed again whenever the custody data explained a jump, not only one of the new days:
        # it usually explains one an earlier run noted, and the new days were computed above with
        # that jump still in the series (empty). _rebuild below reaches only the stored days.
        if explained:
            rows, jumps = build()
        for sym, day, ratio in jumps:                # left: the custody data does not show it (yet)
            adjustments.note_jump(conn, sym, day, ratio)
        conn.commit()
        for sym, ex in explained.items():
            found[sym] = min(found.get(sym, ex), ex)
        if found:
            log.warning("market refresh: new splits or bonus issues %s: their stored days are computed again", found)
            _rebuild(settings, conn, found, hist_end)
    return rows


def refresh(settings: Settings, start: date | None = None, end: date | None = None,
            symbols: list[str] | None = None, extra_symbols: set[str] | None = None,
            http: world.Http | None = None, now: datetime | None = None) -> dict:
    """New finished sessions into the updates store, from the day after the last full one to
    ``end`` (today). Safe to run at any hour and to repeat: a session that has not closed is not
    in the answer, so nothing of it is stored.

    The symbols an earlier run could not fetch (``owed_symbols``) are asked from the first day
    they lack, not from the store's last day; when the market itself has nothing new (a second
    run of the evening, a holiday) they alone are asked. ``failed`` in the answer counts the
    symbols this run could not fetch: they are owed to the next one."""
    hist_end = history_last_date(settings)
    start = start or max(d for d in (hist_end, updates_last_date(settings)) if d) + timedelta(days=1)
    end = end or date.today()
    owed = {s: d for s, d in owed_symbols(settings).items() if d <= end and (not symbols or s in symbols)}
    http = http or world.Http(settings.world_user_agent, world.YAHOO_INTERVAL_S)
    now = now or datetime.now(timezone.utc)
    note = None
    if start > end:
        note = "already up to date"
    # one request before six hundred: has the index a finished session in the window at all?
    # (a weekend, a holiday, a second run of the evening, a run during the session)
    elif not [r for r in _bars(http, INDEX_TICKER, start, now, False) if start.isoformat() <= r[0] <= end.isoformat()]:
        note = "no finished session in the window"
    if note and not owed:
        return {"rows": 0, "start": str(start), "end": str(end), "note": note}
    if note:                                   # nothing new for the market: only the symbols that are owed days are asked
        symbols, first = sorted(owed), dict(owed)
        note += f"; {len(owed)} symbols an earlier run could not fetch were asked again"
    else:
        symbols = sorted(set(symbols or symbol_universe(settings, extra_symbols)) | set(owed))       # an owed symbol is asked until it is answered
        first = {s: min(start, owed[s]) if s in owed else start for s in symbols}
    start = min(first.values())
    warmup = start - timedelta(days=420)  # ~300 trading days for SMA200

    tickers = [f"{s}.IS" for s in symbols] + [INDEX_TICKER, FX_TICKER]
    raw, failed = _download(tickers, warmup, end, http, now, user_agent=settings.world_user_agent)
    if raw.empty:
        raise RuntimeError("Yahoo returned no data")
    idx = raw[raw.ticker == INDEX_TICKER].set_index("trade_date")["close"].rename("bist100")
    fx = raw[raw.ticker == FX_TICKER].set_index("trade_date")["close"].rename("usd_try")
    if idx.empty or fx.empty:
        raise RuntimeError("Yahoo returned no index or no dollar rate: nothing was stored")
    bars = raw[raw.ticker.str.endswith(".IS") & (raw.ticker != INDEX_TICKER)].copy()
    bars["symbol"] = bars.ticker.str[:-3]
    bars = bars.join(idx, on="trade_date").join(fx, on="trade_date")
    bars["usd_try"] = bars.groupby("symbol")["usd_try"].ffill()
    bars["volume_try"] = bars["volume"] * bars["close"]
    # a filler bar is no session of that stock (adjustments.filler): as the base of the next day's
    # change one made DUNYH fall 87-89 % every day for two weeks
    bars = bars[~adjustments.filler(bars)].drop(columns="ticker")
    bars = _indicators(settings, bars, first, end, hist_end)

    out = pd.DataFrame({
        "symbol": bars["symbol"], "date": bars["trade_date"].astype(str), "open": bars["open"],
        "close": bars["close"], "low": bars["low"], "high": bars["high"], "volume": bars["volume"],
        "volume_try": bars["volume_try"], "BIST": bars["bist100"], "usd_kur_price": bars["usd_try"],
        "close_usd": bars["close"] / bars["usd_try"],
        "relative_to_index": bars["close"] / bars["bist100"],
        "volume_usd": bars["volume_try"] / bars["usd_try"], "market_cap_try": np.nan,
        "pct_change": bars["pct_change"], "RSI_14": bars["rsi_14"], "MACD_12_26_9": bars["macd"],
        "MACDh_12_26_9": bars["macd_hist"], "MACDs_12_26_9": bars["macd_signal"],
        "SMA_50": bars["sma_50"], "SMA_200": bars["sma_200"], "BBL_20_2.0_2.0": bars["bb_lower"],
        "BBM_20_2.0_2.0": bars["bb_mid"], "BBU_20_2.0_2.0": bars["bb_upper"], "source": "yahoo",
    })
    out = out.replace([np.inf, -np.inf], np.nan)

    p = updates_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    answered = set(raw.loc[raw.ticker.str.endswith(".IS"), "ticker"].str[:-3])       # had bars in the window, new or not
    unknown = sorted(set(symbols) - answered - {t[:-3] for t in failed})
    with sqlite3.connect(p) as conn:
        _ensure_table(conn)
        cols = ", ".join(f'"{c}"' for c in TABLE_COLUMNS)
        conn.executemany(f"INSERT OR REPLACE INTO model_data ({cols}) VALUES ({','.join('?' * len(TABLE_COLUMNS))})",
                         [tuple(None if (isinstance(v, float) and np.isnan(v)) else v for v in r)
                          for r in out[TABLE_COLUMNS].itertuples(index=False, name=None)])
        conn.executemany("INSERT OR REPLACE INTO absent (symbol, asked) VALUES (?, ?)", [(s, date.today().isoformat()) for s in unknown])
        conn.executemany("DELETE FROM absent WHERE symbol = ?", [(s,) for s in sorted(answered)])
        # a symbol whose request failed lacks every day from its first one on; one that was answered is owed nothing
        lacking = sorted({t[:-3] for t in failed} & set(symbols))
        conn.executemany("INSERT OR REPLACE INTO owed (symbol, since) VALUES (?, ?)", [(s, first[s].isoformat()) for s in lacking])
        conn.executemany("DELETE FROM owed WHERE symbol = ?", [(s,) for s in sorted(set(symbols) - set(lacking))])
    got = out["symbol"].nunique()
    log.info("market refresh %s..%s: %d rows, %d/%d symbols -> %s", start, end, len(out), got, len(symbols), p)
    if lacking:
        log.warning("market refresh: %d symbols could not be fetched and are asked again by the next run: %s", len(lacking), ", ".join(lacking[:20]))
    return {"rows": len(out), "symbols": got, "requested": len(symbols), "start": str(start),
            "end": str(end), "last_bar": out["date"].max() if len(out) else None, "failed": len(failed),
            "owed": lacking[:50], "missing_symbols": sorted(set(symbols) - set(out["symbol"]))[:50]} | ({"note": note} if note else {})


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--end", type=date.fromisoformat)
    ap.add_argument("--symbols", help="comma separated, default: all active symbols")
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",")] if a.symbols else None
    print(refresh(get_settings(), a.start, a.end, syms))


if __name__ == "__main__":
    main()
