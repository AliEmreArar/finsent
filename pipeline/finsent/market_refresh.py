"""Bring market data up to date from Yahoo Finance (the chart endpoint, free, delayed).

The original history (``bist_model_ready.db``) is never modified. New bars go
to a separate SQLite file (``FINSENT_MARKET_UPDATES``, default
``data/market/bist_updates.db``) with the same ``model_data`` columns plus a
real ``open``; ``market.extract_market`` in ``auto`` mode serves the original
history up to its last day and the updates after it.

Indicators (RSI/MACD/SMA/Bollinger) are computed on the Yahoo series itself
with ~300 days of warm-up, so they stay consistent across splits/bonus issues
that Yahoo adjusts for. Market cap columns are not available from Yahoo and
stay NULL.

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

from . import world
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
    if bars.empty:                             # no stock answered with bars (the few that were asked all failed): nothing to compute
        bars = bars.reindex(columns=[*bars.columns, "pct_change", "rsi_14", "macd", "macd_hist", "macd_signal", "sma_50", "sma_200",
                                     "bb_lower", "bb_mid", "bb_upper"])
    bars = compute_indicators(bars.drop(columns="ticker"))
    bars = bars[(bars.trade_date >= bars["symbol"].map(first)) & (bars.trade_date <= end)]      # each symbol from the first day it lacks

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
