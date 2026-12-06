"""Custody ("takas") holdings per broker for BIST stocks.

*Takas* is where the shares sit: for every stock, how many lots each custodian or brokerage
house holds at the end of a day. It answers "who is accumulating, who is unloading" and is the
closest thing BIST has to a daily ownership file.

Source: the public WebSocket behind myfinans.net (no login). The protocol is one text command
per connection and one JSON reply::

    takasanaliz,ASELS,20261127  ->  {"p": price, "t": total lots, "d": epoch ms,
                                     "i": [{"rc": "CIY.B", "a": lots, "dd": 1-day change,
                                            "wd": 1-week, "md": 1-month, "qd": 3-month}, ...]}

A non-trading day or an unknown symbol answers ``{}``.

Rules for this module (the data is somebody else's free service):

* honest User-Agent, no login or protection is bypassed;
* requests are spaced out (``FINSENT_TAKAS_INTERVAL_S``) with at most two connections at a time;
* every reply is stored (raw + parsed) in a local SQLite file, so nothing is ever fetched twice;
* repeated failures stop the run instead of hammering the server.

The underlying figures are licensed market data. Personal research is one thing; a product that
redistributes them needs its own data licence (see README).

    finsent takas-backfill --start 2021-01-01 --end 2026-11-27 --freq M --top 300
    finsent takas-update           # recent trading days for the whole universe
"""
from __future__ import annotations

import json
import logging
import random
import sqlite3
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from .config import RESOURCES, Settings, get_settings

log = logging.getLogger(__name__)

PROBE_SYMBOLS = ("THYAO", "GARAN", "ASELS")   # liquid names: if all are empty the day is not published
FOREIGN, FUND = "foreign", "fund"
CAPITAL_CHANGE = 0.03     # lots in custody moved by more than this: a capital change, not trading

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
    symbol TEXT NOT NULL, date TEXT NOT NULL, price REAL, total REAL, lots REAL, holders INTEGER,
    fetched_at TEXT NOT NULL, PRIMARY KEY (symbol, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS holding (
    symbol TEXT NOT NULL, date TEXT NOT NULL, broker TEXT NOT NULL, lots REAL NOT NULL,
    d1 REAL, w1 REAL, m1 REAL, q3 REAL, PRIMARY KEY (symbol, date, broker)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS empty (
    symbol TEXT NOT NULL, date TEXT NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS raw (
    symbol TEXT NOT NULL, date TEXT NOT NULL, payload BLOB NOT NULL, PRIMARY KEY (symbol, date));
CREATE INDEX IF NOT EXISTS idx_holding_date ON holding(date);
CREATE INDEX IF NOT EXISTS idx_snapshot_date ON snapshot(date);
"""


class TakasError(RuntimeError):
    pass


def load_brokers() -> dict[str, dict]:
    data = json.loads((RESOURCES / "brokers_tr.json").read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def db_path(settings: Settings) -> Path:
    return Path(settings.takas_db_path)


def connect(settings: Settings, readonly: bool = False) -> sqlite3.Connection:
    p = db_path(settings)
    if readonly:   # a running fetch commits in batches: wait for it instead of failing with "locked"
        return sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=180)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=60)
    conn.executescript(SCHEMA)
    return conn


# --------------------------------------------------------------------------- feed
class TakasFeed:
    """One command per connection, politely spaced. Thread-safe."""

    def __init__(self, settings: Settings):
        self.url = settings.takas_ws_url
        self.user_agent = settings.takas_user_agent
        self.interval = max(0.1, settings.takas_interval_s)
        self._lock = threading.Lock()
        self._next = 0.0

    def _wait_turn(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.interval * random.uniform(0.85, 1.25)
        if start > now:
            time.sleep(start - now)

    def ask(self, command: str, timeout: float = 30.0, tries: int = 3):
        from websockets.sync.client import connect as ws_connect

        last: Exception | None = None
        for attempt in range(tries):
            self._wait_turn()
            try:
                with ws_connect(self.url, user_agent_header=self.user_agent, open_timeout=15,
                                max_size=128 * 1024 * 1024) as ws:
                    ws.send(command)
                    raw = ws.recv(timeout=timeout)
                return raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
            except Exception as exc:  # noqa: BLE001 - network errors of any kind: back off and retry
                last = exc
                time.sleep((2, 8, 30)[min(attempt, 2)])
        raise TakasError(f"{command}: {type(last).__name__}: {last}")

    def holdings(self, symbol: str, day: date) -> str:
        return self.ask(f"takasanaliz,{symbol},{day:%Y%m%d}")


def parse(raw: str) -> dict | None:
    """Reply -> {"price", "total", "rows": [(broker, lots, d1, w1, m1, q3)]}; None for an empty reply."""
    obj = json.loads(raw)
    items = obj.get("i") if isinstance(obj, dict) else None
    if not items:
        return None
    rows = []
    for it in items:
        code = str(it.get("rc") or "").split(".")[0].strip()
        lots = it.get("a")
        if not code or lots is None:
            continue
        rows.append((code, float(lots), *(float(it.get(k) or 0.0) for k in ("dd", "wd", "md", "qd"))))
    if not rows:
        return None
    return {"price": obj.get("p"), "total": obj.get("t"), "rows": rows}


def _store(conn: sqlite3.Connection, symbol: str, day: date, raw: str, parsed: dict | None) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    d = day.isoformat()
    if parsed is None:
        conn.execute("INSERT OR REPLACE INTO empty VALUES (?,?,?)", (symbol, d, now))
        return
    rows = parsed["rows"]
    lots = sum(r[1] for r in rows)
    conn.execute("INSERT OR REPLACE INTO snapshot VALUES (?,?,?,?,?,?,?)",
                 (symbol, d, parsed["price"], parsed["total"], lots, sum(1 for r in rows if r[1] > 0), now))
    conn.execute("DELETE FROM holding WHERE symbol = ? AND date = ?", (symbol, d))
    conn.executemany("INSERT INTO holding VALUES (?,?,?,?,?,?,?,?)", [(symbol, d, *r) for r in rows])
    conn.execute("INSERT OR REPLACE INTO raw VALUES (?,?,?)", (symbol, d, zlib.compress(raw.encode("utf-8"), 6)))
    conn.execute("DELETE FROM empty WHERE symbol = ? AND date = ?", (symbol, d))


def fetch_many(settings: Settings, tasks: list[tuple[str, date]], workers: int | None = None,
               max_consecutive_failures: int = 15, progress_every: int = 250) -> dict:
    """Fetch the (symbol, day) pairs that are not stored yet. Safe to stop and restart."""
    conn = connect(settings)
    have = {(s, d) for s, d in conn.execute("SELECT symbol, date FROM snapshot")}
    have |= {(s, d) for s, d in conn.execute("SELECT symbol, date FROM empty")}
    todo = [(s, d) for s, d in dict.fromkeys(tasks) if (s, d.isoformat()) not in have]
    stats = {"requested": len(tasks), "already": len(tasks) - len(todo), "fetched": 0, "empty": 0, "failed": 0}
    if not todo:
        conn.close()
        return stats
    feed = TakasFeed(settings)
    workers = max(1, min(workers or settings.takas_workers, 4))
    t0, streak, aborted = time.time(), 0, False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = iter(todo)
        running = {}

        def submit_next() -> None:
            nxt = next(pending, None)
            if nxt is not None:
                running[pool.submit(feed.holdings, nxt[0], nxt[1])] = nxt

        for _ in range(workers * 2):
            submit_next()
        while running:
            fut = next(as_completed(list(running)))
            sym, day = running.pop(fut)
            try:
                raw = fut.result()
                parsed = parse(raw)
                _store(conn, sym, day, raw, parsed)
                stats["fetched" if parsed else "empty"] += 1
                streak = 0
            except Exception as exc:  # noqa: BLE001 - one bad reply must not lose the run
                stats["failed"] += 1
                streak += 1
                log.warning("takas %s %s failed: %s", sym, day, str(exc)[:160])
                if streak >= max_consecutive_failures:
                    aborted = True
                    log.error("takas: %d failures in a row, stopping", streak)
            done = stats["fetched"] + stats["empty"] + stats["failed"]
            if done % 20 == 0:
                conn.commit()      # short write transactions: readers (the study, the serving load) are never locked out for long
            if done % progress_every == 0:
                rate = done / max(time.time() - t0, 1e-9)
                log.info("takas %d/%d (%.1f/s, eta %.0f min) last %s %s", done, len(todo), rate,
                         (len(todo) - done) / max(rate, 1e-9) / 60, sym, day)
            if not aborted:
                submit_next()
    conn.commit()
    conn.close()
    stats["seconds"] = round(time.time() - t0, 1)
    stats["aborted"] = aborted
    return stats


# --------------------------------------------------------------------------- what to fetch
def _liquidity(settings: Settings, start: date, end: date) -> pd.DataFrame:
    """Trailing 60-day median traded value per stock and day (wide, dates x symbols)."""
    from . import market

    mk = market.extract_market(settings, start - timedelta(days=120), end)
    mk = mk[["symbol", "trade_date", "volume_try"]].dropna()
    wide = mk.pivot_table(index="trade_date", columns="symbol", values="volume_try", aggfunc="last").sort_index()
    wide = wide[wide.notna().sum(axis=1) >= 50]          # real sessions only
    return wide.rolling(60, min_periods=20).median()


def plan(settings: Settings, start: date, end: date, freq: str = "M", top_n: int = 300,
         newest_first: bool = True) -> list[tuple[str, date]]:
    """(symbol, day) pairs: the ``top_n`` most traded stocks *as of each day* (no survivorship
    bias), on the last session of every month (``M``), week (``W``) or every session (``D``)."""
    liq = _liquidity(settings, start, end)
    days = pd.Series(liq.index, index=pd.to_datetime(liq.index))
    days = days[(days.index >= pd.Timestamp(start)) & (days.index <= pd.Timestamp(end))]
    if freq == "M":
        picked = days.groupby([days.index.year, days.index.month]).last()
    elif freq == "W":
        iso = days.index.isocalendar()
        picked = days.groupby([iso.year.values, iso.week.values]).last()
    elif freq == "D":
        picked = days
    else:
        raise ValueError("freq must be M, W or D")
    out: list[tuple[str, date]] = []
    for day in sorted(picked.tolist(), reverse=newest_first):
        row = liq.loc[day].dropna().sort_values(ascending=False)
        out.extend((sym, day) for sym in row.index[:top_n])
    return out


def _lock_path(settings: Settings) -> Path:
    return db_path(settings).with_suffix(".backfill.lock")


def backfill_running(settings: Settings, max_age_h: float = 12.0) -> bool:
    """A long backfill owns the store (one SQLite writer, one stream of requests to the source)."""
    p = _lock_path(settings)
    return p.exists() and (time.time() - p.stat().st_mtime) < max_age_h * 3600


def backfill(settings: Settings, start: date, end: date, freq: str = "M", top_n: int = 300) -> dict:
    tasks = plan(settings, start, end, freq, top_n)
    log.info("takas backfill %s..%s freq=%s top=%d: %d pairs", start, end, freq, top_n, len(tasks))
    lock = _lock_path(settings)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(datetime.now().isoformat(timespec="seconds"))
    try:
        return {"planned": len(tasks), **fetch_many(settings, tasks)}
    finally:
        lock.unlink(missing_ok=True)


def update(settings: Settings, end: date | None = None, lookback_sessions: int = 5,
           top_n: int | None = None) -> dict:
    """Daily job: fill the recent sessions that are still missing, for every stock that trades.

    The custody file of a session is published late in the evening, sometimes the next morning.
    A day whose probe symbols all come back empty is treated as "not published yet" and left
    for the next run instead of being recorded as empty."""
    end = end or date.today()
    liq = _liquidity(settings, end - timedelta(days=30), end)
    sessions = [d for d in liq.index if d <= end][-lookback_sessions:]
    if not sessions:
        return {"skipped": "no recent sessions in the market data"}
    last_row = liq.loc[sessions[-1]].dropna().sort_values(ascending=False)
    symbols = list(last_row.index[:top_n] if top_n else last_row.index)
    feed, published, waiting = TakasFeed(settings), [], []
    conn = connect(settings)
    for day in sessions:
        d = day.isoformat()
        if conn.execute("SELECT 1 FROM snapshot WHERE date = ? LIMIT 1", (d,)).fetchone():
            published.append(day)
            continue
        got = False
        for sym in PROBE_SYMBOLS:
            raw = feed.holdings(sym, day)
            parsed = parse(raw)
            if parsed:
                _store(conn, sym, day, raw, parsed)
                got = True
                break
        (published if got else waiting).append(day)
    conn.commit()
    conn.close()
    tasks = [(sym, day) for day in published for sym in symbols]
    out = fetch_many(settings, tasks)
    out.update(sessions=[str(d) for d in published], not_published=[str(d) for d in waiting], symbols=len(symbols))
    return out


# --------------------------------------------------------------------------- features
def features(settings: Settings, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    """One row per (symbol, date): who holds the stock, how concentrated it is, how it changed.

    Shares are fractions of the lots in custody that day. Changes use the source's own 1-day /
    1-week / 1-month / 3-month deltas, so they do not depend on which days were fetched."""
    brokers = load_brokers()
    kind = {code: info.get("kind", "broker") for code, info in brokers.items()}
    where, params = [], []
    if start:
        where.append("date >= ?")
        params.append(start.isoformat())
    if end:
        where.append("date <= ?")
        params.append(end.isoformat())
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with connect(settings, readonly=True) as conn:
        h = pd.read_sql_query(f"SELECT symbol, date, broker, lots, d1, w1, m1, q3 FROM holding{clause}", conn,
                              params=params)
        snap = pd.read_sql_query(f"SELECT symbol, date, price, total, lots AS lots_sum, holders FROM snapshot{clause}",
                                 conn, params=params)
    if h.empty:
        return pd.DataFrame()
    h["kind"] = h["broker"].map(kind).fillna("broker")
    key = ["symbol", "date"]
    tot = h.groupby(key)["lots"].transform("sum")
    h["share"] = h["lots"] / tot.where(tot > 0)
    for c in ("d1", "w1", "m1", "q3"):
        h[c + "_sh"] = h[c] / tot.where(tot > 0)

    g = h.groupby(key)
    out = g["share"].agg(top1="max", hhi=lambda s: float((s ** 2).sum())).reset_index()
    top5 = (h.sort_values("share", ascending=False).groupby(key)["share"]
            .apply(lambda s: float(s.head(5).sum())).rename("top5").reset_index())
    out = out.merge(top5, on=key)

    def kind_sum(k: str, col: str, name: str) -> pd.DataFrame:
        return h[h["kind"] == k].groupby(key)[col].sum().rename(name).reset_index()

    for k, prefix in ((FOREIGN, "foreign"), (FUND, "fund")):
        out = out.merge(kind_sum(k, "share", prefix), on=key, how="left")
        for c in ("d1", "w1", "m1", "q3"):
            out = out.merge(kind_sum(k, c + "_sh", f"{prefix}_{c}"), on=key, how="left")
    # breadth of accumulation: share of holders that added over the month, weighted and unweighted
    act = h[h["kind"].isin(("broker", "bank"))]
    br = act.groupby(key).agg(
        buyers_m1=("m1", lambda s: int((s > 0).sum())), sellers_m1=("m1", lambda s: int((s < 0).sum())),
        buyers_w1=("w1", lambda s: int((s > 0).sum())), sellers_w1=("w1", lambda s: int((s < 0).sum())),
    ).reset_index()
    out = out.merge(br, on=key, how="left")
    # the five largest non-fund holders at the start of the month: did they add or cut?
    h["prev_m"] = h["lots"] - h["m1"]
    big = (h.sort_values("prev_m", ascending=False).groupby(key).head(5).groupby(key)["m1_sh"].sum()
           .rename("top5_m1").reset_index())
    out = out.merge(big, on=key, how="left")
    out = out.merge(snap, on=key, how="left")
    num = [c for c in out.columns if c not in key]
    out[num] = out[num].astype("float64")
    for c in out.columns:
        if c.startswith(("foreign", "fund")):
            out[c] = out[c].fillna(0.0)
    # Capital changes (bonus and rights issues, new listings) raise everybody's lots at once, so the
    # holders' lot changes no longer say who bought. The sum of all holders' changes is the change of
    # the lots in custody: when that moved by more than 3 %, the change-based figures are blanked.
    net = h.groupby(key)[["d1_sh", "w1_sh", "m1_sh", "q3_sh"]].sum().abs().reset_index()
    out = out.merge(net.rename(columns={c + "_sh": "net_" + c for c in ("d1", "w1", "m1", "q3")}), on=key, how="left")
    for c in ("d1", "w1", "m1", "q3"):
        bad = out["net_" + c] > CAPITAL_CHANGE
        out.loc[bad, [f"foreign_{c}", f"fund_{c}"]] = float("nan")
        if c == "m1":
            out.loc[bad, ["top5_m1", "buyers_m1", "sellers_m1"]] = float("nan")
        if c == "w1":
            out.loc[bad, ["buyers_w1", "sellers_w1"]] = float("nan")
    out = out.drop(columns=[c for c in out.columns if c.startswith("net_")])
    out["date"] = pd.to_datetime(out["date"]).dt.date
    return out.sort_values(key).reset_index(drop=True)


def latest_holdings(settings: Settings) -> pd.DataFrame:
    """Per symbol, the newest stored snapshot with one row per holder (for the stock page)."""
    with connect(settings, readonly=True) as conn:
        h = pd.read_sql_query(
            "SELECT h.symbol, h.date, h.broker, h.lots, h.d1, h.w1, h.m1, h.q3 FROM holding h "
            "JOIN (SELECT symbol, MAX(date) AS d FROM snapshot GROUP BY symbol) m "
            "ON m.symbol = h.symbol AND m.d = h.date", conn)
    if h.empty:
        return h
    tot = h.groupby("symbol")["lots"].transform("sum")
    h["share"] = h["lots"] / tot.where(tot > 0)
    h["date"] = pd.to_datetime(h["date"]).dt.date
    return h


# --------------------------------------------------------------------------- serving DB
# Mirrors backend/sql/schema.sql (which only runs on a fresh database).
SERVING_DDL = (
    """CREATE TABLE IF NOT EXISTS brokers (
        code VARCHAR(8) NOT NULL PRIMARY KEY, name VARCHAR(80) NOT NULL, kind VARCHAR(12) NOT NULL
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS takas_daily (
        symbol VARCHAR(12) NOT NULL, trade_date DATE NOT NULL, price DOUBLE NULL, total_lots DOUBLE NULL,
        holders INT NULL, foreign_pct DOUBLE NULL, fund_pct DOUBLE NULL, top1_pct DOUBLE NULL,
        top5_pct DOUBLE NULL, hhi DOUBLE NULL, foreign_d1 DOUBLE NULL, foreign_w1 DOUBLE NULL,
        foreign_m1 DOUBLE NULL, foreign_q3 DOUBLE NULL, fund_m1 DOUBLE NULL, top5_m1 DOUBLE NULL,
        buyers_m1 INT NULL, sellers_m1 INT NULL,
        PRIMARY KEY (symbol, trade_date), KEY idx_takas_date (trade_date)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS takas_holdings (
        symbol VARCHAR(12) NOT NULL, trade_date DATE NOT NULL, broker VARCHAR(8) NOT NULL,
        lots DOUBLE NOT NULL, share_pct DOUBLE NULL, d1 DOUBLE NULL, w1 DOUBLE NULL, m1 DOUBLE NULL, q3 DOUBLE NULL,
        PRIMARY KEY (symbol, broker), KEY idx_takas_broker (broker)
    ) ENGINE=InnoDB""",
)
DAILY_COLS = ["symbol", "trade_date", "price", "total_lots", "holders", "foreign_pct", "fund_pct",
              "top1_pct", "top5_pct", "hhi", "foreign_d1", "foreign_w1", "foreign_m1", "foreign_q3",
              "fund_m1", "top5_m1", "buyers_m1", "sellers_m1"]
HOLDING_COLS = ["symbol", "trade_date", "broker", "lots", "share_pct", "d1", "w1", "m1", "q3"]


def days_to_send(store: dict[str, int], serving: dict[str, int], tail: int = 2) -> list[str]:
    """The days of a per-day table to write: those of which the serving database holds another
    number of rows than the local store gives (none at all included), and the store's newest
    ``tail`` days whatever their count. Only days the store holds: a day it does not have is never
    touched. Both sides as {day: rows}."""
    days = sorted(store)
    newest = set(days[-tail:]) if tail else set()
    return [d for d in days if d in newest or serving.get(d, 0) != store[d]]


def holdings_to_replace(store: dict[str, tuple[str, int]], serving: dict[str, tuple[str, int]]) -> list[str]:
    """The stocks whose holders' table (each stock's newest snapshot) is replaced: those of which
    the local store holds a later snapshot than the serving database, or the same day's with
    another number of holders, or one the serving database does not have. A stock the store does
    not know, or knows only from an earlier day, keeps its serving rows: a store that is days old
    must not empty a table filled from a longer one. Both sides as {symbol: (day, rows)}."""
    out = []
    for symbol, (day, n) in store.items():
        have = serving.get(symbol)
        if have is None or str(day) > str(have[0]) or (str(day) == str(have[0]) and n != have[1]):
            out.append(symbol)
    return sorted(out)


def load_serving_db(settings: Settings, since: date | None = None, everything: bool = False) -> dict:
    """The serving tables from the local store, without taking away what the store does not hold
    (the serving database may have been filled from another machine's longer store): the per-day
    table gets the store's days that differ (``everything``: all of its days from ``since`` on,
    as ``finsent takas-load`` asks), and the holders' table is replaced stock by stock, only
    where the store's snapshot is the newer one."""
    from . import mysql_sink

    f = features(settings, start=since)
    if f.empty:
        return {"takas_daily": 0, "takas_holdings": 0}
    pct = lambda s: s * 100.0  # noqa: E731
    daily = pd.DataFrame({
        "symbol": f["symbol"], "trade_date": f["date"], "price": f["price"],
        "total_lots": f["total"].fillna(f["lots_sum"]), "holders": f["holders"],
        "foreign_pct": pct(f["foreign"]), "fund_pct": pct(f["fund"]), "top1_pct": pct(f["top1"]),
        "top5_pct": pct(f["top5"]), "hhi": f["hhi"],
        "foreign_d1": pct(f["foreign_d1"]), "foreign_w1": pct(f["foreign_w1"]),
        "foreign_m1": pct(f["foreign_m1"]), "foreign_q3": pct(f["foreign_q3"]),
        "fund_m1": pct(f["fund_m1"]), "top5_m1": pct(f["top5_m1"]),
        "buyers_m1": f["buyers_m1"], "sellers_m1": f["sellers_m1"],
    })
    h = latest_holdings(settings)
    holds = pd.DataFrame({"symbol": h["symbol"], "trade_date": h["date"], "broker": h["broker"], "lots": h["lots"],
                          "share_pct": h["share"] * 100.0, "d1": h["d1"], "w1": h["w1"], "m1": h["m1"], "q3": h["q3"]})
    brokers = pd.DataFrame([{"code": c, "name": v["name"], "kind": v.get("kind", "broker")}
                            for c, v in load_brokers().items()])
    day_of = daily["trade_date"].astype(str)
    first_day = day_of.min()
    with mysql_sink.connect(settings) as conn:
        with conn.cursor() as cur:
            for ddl in SERVING_DDL:
                cur.execute(ddl)
            cur.execute("SELECT trade_date, COUNT(*) FROM takas_daily WHERE trade_date >= %s GROUP BY trade_date", (first_day,))
            per_day = {str(d)[:10]: int(n) for d, n in cur.fetchall()}
            cur.execute("SELECT symbol, MAX(trade_date), COUNT(*) FROM takas_holdings GROUP BY symbol")
            held = {str(s): (str(d)[:10], int(n)) for s, d, n in cur.fetchall()}
        mysql_sink.upsert(conn, "brokers", brokers, ["code", "name", "kind"])
        mine_days = day_of.value_counts().to_dict()
        # A day of which the serving database holds MORE stocks than this store (a period end fetched
        # for the funds' holdings only, a month end of the most traded stocks) gains nothing from the
        # stocks both have: a row is one stock's own snapshot. Counted as a day that differs it would
        # be written again by every run, each time with a new data version. Only the stocks the
        # serving rows of such a day lack are sent.
        fuller = [] if everything else sorted(d for d, n in mine_days.items() if per_day.get(d, 0) > n)
        lacking = pd.Series(False, index=daily.index)
        if fuller:
            with conn.cursor() as cur:
                cur.execute(f"SELECT trade_date, symbol FROM takas_daily WHERE trade_date IN ({','.join(['%s'] * len(fuller))})", fuller)
                there = {(str(d)[:10], str(sym)) for d, sym in cur.fetchall()}
            lacking = pd.Series([d in fuller and (d, sym) not in there for d, sym in zip(day_of, daily["symbol"])], index=daily.index)
        send = set(mine_days) if everything else set(days_to_send(mine_days, per_day)) - set(fuller)
        # without the tail: what the serving database did not have as the store has it
        differ = [d for d in days_to_send(mine_days, per_day, tail=0) if d not in fuller] + sorted(set(day_of[lacking]))
        n_daily = mysql_sink.upsert(conn, "takas_daily", daily[day_of.isin(send) | lacking], DAILY_COLS)
        send |= set(day_of[lacking])
        mine = {str(s): (str(g["trade_date"].iloc[0]), len(g)) for s, g in holds.groupby("symbol")}
        replace = holdings_to_replace(mine, held)
        with conn.cursor() as cur:      # the holdings table keeps only each stock's newest snapshot
            for i in range(0, len(replace), 500):
                chunk = replace[i:i + 500]
                cur.execute(f"DELETE FROM takas_holdings WHERE symbol IN ({','.join(['%s'] * len(chunk))})", chunk)
        n_hold = mysql_sink.upsert(conn, "takas_holdings", holds[holds["symbol"].isin(set(replace))], HOLDING_COLS)
    out = {"takas_daily": n_daily, "takas_holdings": n_hold, "brokers": len(brokers), "days": sorted(send), "stocks_replaced": len(replace),
           "changed": bool(differ or replace)}
    left = len(set(held) - set(mine))
    if left:
        out["stocks_kept"] = left          # in the serving database, not in this store: their rows stay
    return out


def status(settings: Settings) -> dict:
    if not db_path(settings).exists():
        return {"exists": False}
    with connect(settings, readonly=True) as conn:
        n, d0, d1, ns = conn.execute("SELECT COUNT(*), MIN(date), MAX(date), COUNT(DISTINCT symbol) FROM snapshot").fetchone()
        days = conn.execute("SELECT COUNT(DISTINCT date) FROM snapshot").fetchone()[0]
        empty = conn.execute("SELECT COUNT(*) FROM empty").fetchone()[0]
        rows = conn.execute("SELECT COUNT(*) FROM holding").fetchone()[0]
    return {"exists": True, "snapshots": n, "from": d0, "to": d1, "symbols": ns, "days": days,
            "empty": empty, "holding_rows": rows, "size_mb": round(db_path(settings).stat().st_size / 1e6, 1)}


def run(settings: Settings | None = None, end: date | None = None) -> dict:
    """DAG entry point: fetch what is missing, then refresh the serving tables."""
    settings = settings or get_settings()
    if backfill_running(settings):
        # the lock is also held by a broker-distribution backfill (finsent.akd): one stream of requests to the source
        return {"skipped": "a backfill is using the source; the daily update waits for it"}
    stats = update(settings, end)
    try:
        stats["serving"] = load_serving_db(settings, since=(end or date.today()) - timedelta(days=120))
    except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; serving can be reloaded
        log.warning("takas serving load failed: %s", exc)
        stats["serving_error"] = str(exc)[:200]
    return stats


