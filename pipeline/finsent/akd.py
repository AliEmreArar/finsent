"""Broker distribution ("aracı kurum dağılımı", AKD): who bought and who sold.

For every stock and session: how many lots each exchange member bought and sold, and for how
much. Custody (``finsent.takas``) shows where the shares sit two days later, transfers included;
this is the trading itself, on the day it happened.

Source: the public WebSocket that also serves the custody data (no login), one text command per
connection and one JSON reply::

    akdk,YKR,20261127/to/20261127    ->  one member's dealings that day, an item per instrument:
        {"i": [{"code": "ASELS.E.BIST", "tba": lots bought, "tsa": lots sold,
                "tbv": value bought, "tsv": value sold, ...}, ...], ...}
    akdh,ASELS,20261127/to/20261127  ->  one stock's dealings that day, an item per member ("KVY.B")

A range of days answers with the sum over the range, so sessions are asked one at a time. A
session is asked member by member (about 90 requests) instead of stock by stock (about 630):
the same table from a seventh of the connections. A day without trading answers ``{}``.

Rules (those of the custody module: the data is somebody else's free service):

* honest User-Agent, nothing is logged into or worked around;
* request starts are spaced out (``FINSENT_TAKAS_INTERVAL_S``), at most two connections at a time;
* every answered (session, member) is recorded, so nothing is asked twice;
* only finished sessions are asked. For live data the source answers ``{"needLicence": true}``:
  that stops the run. It is not retried and not asked for in another way;
* repeated failures stop the run instead of hammering the server.

A session's table checks itself: every lot bought was sold by someone, so in each stock the
members' buy lots must equal their sell lots. For a stock that does not balance the stock's own
distribution is asked: it names a member that was not asked yet, and where a member's reply
miscounts a stock (seen: one stock counted twice in one member's reply) the stock's own table,
which does balance, replaces that stock's rows.

The figures are licensed market data, as custody is. Personal research is one thing; a product
that redistributes them needs its own data licence. They are not part of the public snapshot.

    finsent akd-backfill --start 2026-09-01 --end 2026-11-27
    finsent akd-update           # the recent sessions that are missing, then the serving tables
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from datetime import time as clock
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from . import takas
from .config import Settings, get_settings

log = logging.getLogger(__name__)

SHARE = ".E.BIST"                # the instrument codes of shares; warrants (".V"), funds and rights are left out
WINDOWS = (1, 5, 21, 63)         # sessions: a day, a week, a month, three months
LEADERS = 5                      # the members charted day by day on a stock's card: its largest net buyers and sellers
READY_AT = clock(18, 45)         # Istanbul: the closing session is over; before it the day's table is live data
ISTANBUL = ZoneInfo("Europe/Istanbul")
IDLE_AFTER = 5                   # a member without a single share trade in this many asked sessions is not asked first
BALANCE_ROUNDS, BALANCE_STOCKS = 3, 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS trade (            -- one member's dealings in one stock on one session
    date TEXT NOT NULL, symbol TEXT NOT NULL, broker TEXT NOT NULL,
    buy_lots REAL NOT NULL, sell_lots REAL NOT NULL, buy_value REAL NOT NULL, sell_value REAL NOT NULL,
    PRIMARY KEY (date, symbol, broker)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS asked (            -- every (session, member) the source answered, with trades or without
    date TEXT NOT NULL, broker TEXT NOT NULL, rows INTEGER NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (date, broker)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS day (              -- a session whose table was taken whole
    date TEXT PRIMARY KEY, brokers INTEGER NOT NULL, symbols INTEGER NOT NULL, lots REAL NOT NULL,
    value REAL NOT NULL, unbalanced INTEGER NOT NULL, checked_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS closed (date TEXT PRIMARY KEY, checked_at TEXT NOT NULL);   -- a weekday without trading
CREATE INDEX IF NOT EXISTS idx_trade_symbol ON trade(symbol, date);
CREATE INDEX IF NOT EXISTS idx_trade_broker ON trade(broker, date);
"""


class LicenceNeeded(takas.TakasError):
    """The source wants a licence for what was asked (live data). Never retried."""


def db_path(settings: Settings) -> Path:
    return Path(settings.akd_db_path)


def connect(settings: Settings, readonly: bool = False) -> sqlite3.Connection:
    p = db_path(settings)
    if readonly:
        return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=180)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=60)
    conn.executescript(SCHEMA)
    return conn


# --------------------------------------------------------------------------- replies
def _items(raw: str) -> list[dict]:
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        return []
    if obj.get("needLicence"):
        raise LicenceNeeded("the source wants a licence for this request: live data is not asked for")
    return [it for it in obj.get("i") or [] if isinstance(it, dict)]


def parse_member(raw: str) -> list[tuple[str, float, float, float, float]]:
    """A member's reply -> ``(symbol, lots bought, lots sold, value bought, value sold)`` for
    every share it dealt in. Empty for a day (or a member) without trades."""
    rows = []
    for it in _items(raw):
        code = str(it.get("code") or "")
        if not code.endswith(SHARE):
            continue
        buy, sell = float(it.get("tba") or 0.0), float(it.get("tsa") or 0.0)
        if code[:-len(SHARE)] and (buy or sell):
            rows.append((code[:-len(SHARE)], buy, sell, float(it.get("tbv") or 0.0), float(it.get("tsv") or 0.0)))
    return rows


def parse_stock(raw: str) -> dict[str, tuple[float, float, float, float]]:
    """A stock's reply -> for every member that dealt in it that day: ``(lots bought, lots sold,
    value bought, value sold)``."""
    out = {}
    for it in _items(raw):
        code = str(it.get("code") or "").split(".")[0].strip()
        if code:
            out[code] = (float(it.get("tba") or 0.0), float(it.get("tsa") or 0.0), float(it.get("tbv") or 0.0), float(it.get("tsv") or 0.0))
    return out


def _span(day: date) -> str:
    return f"{day:%Y%m%d}/to/{day:%Y%m%d}"


# --------------------------------------------------------------------------- fetching a session
def _members(conn: sqlite3.Connection, seen: set[str]) -> list[str]:
    """Whom to ask: the brokerage houses of the broker list, every member that has ever traded
    here, and the ones seen in today's liquid stocks. A member that showed no share trade in its
    last sessions is not asked up front; if it did trade, a stock will not balance and it is found."""
    known = {code for code, info in takas.load_brokers().items() if info.get("kind", "broker") == "broker"}
    traded = {b for (b,) in conn.execute("SELECT DISTINCT broker FROM trade")}
    idle = {b for b, n, rows in conn.execute("SELECT broker, COUNT(*), SUM(rows) FROM asked GROUP BY broker")
            if n >= IDLE_AFTER and not rows}
    return sorted((known | traded | seen) - (idle - seen))


def _store(conn: sqlite3.Connection, day: date, broker: str, rows: list[tuple]) -> None:
    d = day.isoformat()
    conn.execute("DELETE FROM trade WHERE date = ? AND broker = ?", (d, broker))
    conn.executemany("INSERT INTO trade VALUES (?,?,?,?,?,?,?)", [(d, sym, broker, *rest) for sym, *rest in rows])
    conn.execute("INSERT OR REPLACE INTO asked VALUES (?,?,?,?)", (d, broker, len(rows), datetime.now().isoformat(timespec="seconds")))


def _ask(conn: sqlite3.Connection, feed, day: date, codes: list[str], stats: dict, workers: int,
         max_consecutive_failures: int = 15) -> None:
    """Ask the given members for a session, a few at a time; replies are stored as they come."""
    if not codes or stats["aborted"]:
        return
    streak = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending, running = iter(codes), {}

        def submit_next() -> None:
            code = next(pending, None)
            if code is not None:
                running[pool.submit(feed.ask, f"akdk,{code},{_span(day)}")] = code

        for _ in range(workers):
            submit_next()
        while running:
            fut = next(as_completed(list(running)))
            code = running.pop(fut)
            try:
                rows = parse_member(fut.result())
                _store(conn, day, code, rows)
                stats["asked"] += 1
                stats["empty"] += not rows
                streak = 0
            except LicenceNeeded:
                stats["aborted"], stats["licence"] = True, True
                log.error("akd %s: the source wants a licence for this session; stopping", day)
            except Exception as exc:  # noqa: BLE001 - one bad reply must not lose the run
                stats["failed"] += 1
                streak += 1
                log.warning("akd %s %s failed: %s", day, code, str(exc)[:160])
                if streak >= max_consecutive_failures:
                    stats["aborted"] = True
                    log.error("akd: %d failures in a row, stopping", streak)
            if not stats["aborted"]:
                submit_next()
    conn.commit()


def unbalanced(conn: sqlite3.Connection, day: date) -> list[tuple[str, float]]:
    """Stocks whose buy lots do not equal their sell lots that day, largest gap first."""
    return conn.execute("""SELECT symbol, SUM(buy_lots) - SUM(sell_lots) AS gap FROM trade WHERE date = ?
                            GROUP BY symbol HAVING ABS(gap) > 0.5 ORDER BY ABS(gap) DESC""", (day.isoformat(),)).fetchall()


def fetch_day(settings: Settings, day: date, feed=None) -> dict:
    """Take one session's table: every member's dealings, then the check that each stock balances.
    Safe to stop and run again: members already answered are not asked twice."""
    feed = feed or takas.TakasFeed(settings)
    workers = max(1, min(settings.takas_workers, 2))
    d = day.isoformat()
    stats: dict = {"date": d, "asked": 0, "empty": 0, "failed": 0, "aborted": False}
    conn = connect(settings)
    try:
        done = {b for (b,) in conn.execute("SELECT broker FROM asked WHERE date = ?", (d,))}
        seen: set[str] = set()
        if not done:                                    # a first visit: was there a session at all?
            try:
                for sym in takas.PROBE_SYMBOLS:
                    seen = set(parse_stock(feed.ask(f"akdh,{sym},{_span(day)}")))
                    if seen:
                        break
            except LicenceNeeded:
                log.error("akd %s: the source wants a licence for this session; stopping", day)
                return {**stats, "aborted": True, "licence": True}
            if not seen:
                if day < date.today() - timedelta(days=2):          # old enough: not "not published yet"
                    conn.execute("INSERT OR REPLACE INTO closed VALUES (?,?)", (d, datetime.now().isoformat(timespec="seconds")))
                    conn.commit()
                return {**stats, "published": False}
        _ask(conn, feed, day, [c for c in _members(conn, seen) if c not in done], stats, workers)
        for _ in range(BALANCE_ROUNDS):                 # a stock that does not balance: a member is missing, or one miscounted it
            gaps = unbalanced(conn, day)
            if stats["aborted"] or not gaps:
                break
            done = {b for (b,) in conn.execute("SELECT broker FROM asked WHERE date = ?", (d,))}
            missing: set[str] = set()
            fixed = 0
            try:
                for sym, _gap in gaps[:BALANCE_STOCKS]:
                    table = parse_stock(feed.ask(f"akdh,{sym},{_span(day)}"))
                    missing |= set(table) - done
                    if table and abs(sum(v[0] - v[1] for v in table.values())) <= 0.5:     # the stock's own table balances: it stands
                        conn.execute("DELETE FROM trade WHERE date = ? AND symbol = ?", (d, sym))
                        conn.executemany("INSERT INTO trade VALUES (?,?,?,?,?,?,?)",
                                         [(d, sym, member, *v) for member, v in table.items() if v[0] or v[1]])
                        fixed += 1
                if fixed:
                    stats["repaired"] = stats.get("repaired", 0) + fixed
                conn.commit()
            except LicenceNeeded:
                stats["aborted"], stats["licence"] = True, True
                break
            except Exception as exc:  # noqa: BLE001 - the check could not be finished: the session stays marked as not balanced
                log.warning("akd %s: the members of an unbalanced stock could not be asked: %s", day, str(exc)[:160])
                break
            if missing:
                log.info("akd %s: %d stocks do not balance, asking %d more members", day, len(gaps), len(missing))
                _ask(conn, feed, day, sorted(missing), stats, workers)
            elif not fixed:
                break
        if stats["failed"] and not stats["aborted"]:    # a member could not be reached: the session is not whole, the next run asks again
            stats.update(published=True, incomplete=True)
        elif not stats["aborted"]:
            brokers, symbols, lots, value = conn.execute(
                "SELECT COUNT(DISTINCT broker), COUNT(DISTINCT symbol), SUM(buy_lots), SUM(buy_value) FROM trade WHERE date = ?", (d,)).fetchone()
            gaps = unbalanced(conn, day)
            conn.execute("INSERT OR REPLACE INTO day VALUES (?,?,?,?,?,?,?)",
                         (d, brokers or 0, symbols or 0, lots or 0.0, value or 0.0, len(gaps), datetime.now().isoformat(timespec="seconds")))
            stats.update(published=True, brokers=brokers or 0, symbols=symbols or 0, unbalanced=len(gaps))
            if gaps:
                log.warning("akd %s: %d stocks still do not balance (largest %s by %.0f lots)", day, len(gaps), gaps[0][0], gaps[0][1])
        conn.commit()
    finally:
        conn.close()
    return stats


# --------------------------------------------------------------------------- which sessions
def ready(day: date, now: datetime | None = None) -> bool:
    """Whether a session is over. Its table is asked only then: during the day it is live data."""
    now = now or datetime.now(ISTANBUL)
    return day < now.date() or (day == now.date() and now.time() >= READY_AT)


def _weekdays(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1) if (start + timedelta(days=i)).weekday() < 5]


def _pending(settings: Settings, days: list[date]) -> list[date]:
    if not db_path(settings).exists():
        return days
    with connect(settings, readonly=True) as conn:
        # a session with a stock that does not balance is looked at again: the check may settle it this time
        have = {d for (d,) in conn.execute("SELECT date FROM day WHERE unbalanced = 0 UNION SELECT date FROM closed")}
    return [d for d in days if d.isoformat() not in have]


def _lock_path(settings: Settings) -> Path:
    return db_path(settings).with_suffix(".backfill.lock")


def backfill_running(settings: Settings, max_age_h: float = 12.0) -> bool:
    p = _lock_path(settings)
    return p.exists() and (time.time() - p.stat().st_mtime) < max_age_h * 3600


def _fetch_days(settings: Settings, days: list[date], feed=None) -> dict:
    out: dict = {"sessions": [], "not_published": [], "asked": 0, "failed": 0, "aborted": False}
    if not days:
        return out
    feed = feed or takas.TakasFeed(settings)
    t0 = time.time()
    for n, day in enumerate(days, 1):
        res = fetch_day(settings, day, feed)
        out["asked"] += res["asked"]
        out["failed"] += res["failed"]
        (out["sessions"] if res.get("published") else out["not_published"]).append(day.isoformat())
        if res.get("aborted"):
            out["aborted"] = True
            out["licence"] = bool(res.get("licence"))
            break
        if n % 5 == 0 or n == len(days):
            log.info("akd sessions %d/%d (%.0f s each) last %s: %s members, %s stocks, %s unbalanced", n, len(days),
                     (time.time() - t0) / n, day, res.get("brokers"), res.get("symbols"), res.get("unbalanced"))
    out["seconds"] = round(time.time() - t0, 1)
    return out


def update(settings: Settings, end: date | None = None, lookback_sessions: int = 5, now: datetime | None = None, feed=None) -> dict:
    """Daily job: the recent finished sessions that are not stored yet."""
    now = now or datetime.now(ISTANBUL)
    end = min(end or now.date(), now.date())
    days = [d for d in _weekdays(end - timedelta(days=lookback_sessions * 2 + 3), end) if ready(d, now)][-lookback_sessions:]
    return _fetch_days(settings, _pending(settings, days), feed)


def backfill(settings: Settings, start: date, end: date, now: datetime | None = None, feed=None) -> dict:
    """Every finished session of a range that is not stored yet, newest first. Resumable. While it
    runs, the daily jobs that use the same source (this one and custody) wait."""
    now = now or datetime.now(ISTANBUL)
    days = _pending(settings, [d for d in reversed(_weekdays(start, end)) if ready(d, now)])
    log.info("akd backfill %s..%s: %d sessions to ask", start, end, len(days))
    locks = [_lock_path(settings), takas._lock_path(settings)]      # one stream of requests to the source
    held = []
    for lock in locks:
        if not lock.exists():
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text(datetime.now().isoformat(timespec="seconds"))
            held.append(lock)
    try:
        return {"planned": len(days), **_fetch_days(settings, days, feed)}
    finally:
        for lock in held:
            lock.unlink(missing_ok=True)


# --------------------------------------------------------------------------- what the pages show
def window_days(conn: sqlite3.Connection, windows: tuple[int, ...] = WINDOWS) -> pd.DataFrame:
    """For each window: the stored sessions it covers (fewer than asked while the history is short)."""
    days = [d for (d,) in conn.execute("SELECT date FROM day ORDER BY date")]
    rows = []
    for w in windows:
        part = days[-w:]
        if part:
            rows.append({"window_days": w, "sessions": len(part), "first_date": part[0], "last_date": part[-1]})
    return pd.DataFrame(rows, columns=["window_days", "sessions", "first_date", "last_date"])


def flows(settings: Settings, windows: tuple[int, ...] = WINDOWS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per stock, window and member: lots and value bought and sold over the window's sessions,
    and the windows themselves. The newest stored session closes every window."""
    with connect(settings, readonly=True) as conn:
        meta = window_days(conn, windows)
        frames = []
        for w, first in zip(meta["window_days"], meta["first_date"]):
            f = pd.read_sql_query("""SELECT symbol, broker, SUM(buy_lots) AS buy_lots, SUM(sell_lots) AS sell_lots,
                                            SUM(buy_value) AS buy_value, SUM(sell_value) AS sell_value
                                       FROM trade WHERE date >= ? GROUP BY symbol, broker""", conn, params=[first])
            f.insert(1, "window_days", int(w))
            frames.append(f)
    cols = ["symbol", "window_days", "broker", "buy_lots", "sell_lots", "buy_value", "sell_value", "net_lots", "net_value"]
    if not frames:
        return pd.DataFrame(columns=cols), meta
    out = pd.concat(frames, ignore_index=True)
    out["net_lots"] = out["buy_lots"] - out["sell_lots"]
    out["net_value"] = out["buy_value"] - out["sell_value"]
    return out[cols], meta


def daily(settings: Settings, since: date | None = None) -> pd.DataFrame:
    """One row per stock and session: how much traded, how much of it changed hands between
    members (the sum of the net buyers' purchases), and who led each side."""
    cols = ["symbol", "trade_date", "lots", "value", "members", "net_lots", "top5_buy_value", "top5_sell_value",
            "top_buyer", "top_buyer_value", "top_seller", "top_seller_value"]
    with connect(settings, readonly=True) as conn:
        t = pd.read_sql_query("SELECT date, symbol, broker, buy_lots, sell_lots, buy_value, sell_value FROM trade WHERE date >= ?",
                              conn, params=[(since or date(2000, 1, 1)).isoformat()])
    if t.empty:
        return pd.DataFrame(columns=cols)
    t["net_lots"] = t["buy_lots"] - t["sell_lots"]
    t["net_value"] = t["buy_value"] - t["sell_value"]
    key = ["symbol", "date"]
    g = t.groupby(key)
    out = g.agg(lots=("buy_lots", "sum"), value=("buy_value", "sum"), members=("broker", "size")).reset_index()
    out = out.merge(t[t["net_lots"] > 0].groupby(key)["net_lots"].sum().reset_index(), on=key, how="left")
    ranked = t.sort_values("net_value", ascending=False)
    top, bottom = ranked.groupby(key).head(5), ranked.groupby(key).tail(5)
    out = out.merge(top[top["net_value"] > 0].groupby(key)["net_value"].sum().rename("top5_buy_value").reset_index(), on=key, how="left")
    out = out.merge(bottom[bottom["net_value"] < 0].groupby(key)["net_value"].sum().rename("top5_sell_value").reset_index(), on=key, how="left")
    first, last = ranked.groupby(key).head(1), ranked.groupby(key).tail(1)
    out = out.merge(first[first["net_value"] > 0][key + ["broker", "net_value"]].rename(columns={"broker": "top_buyer", "net_value": "top_buyer_value"}), on=key, how="left")
    out = out.merge(last[last["net_value"] < 0][key + ["broker", "net_value"]].rename(columns={"broker": "top_seller", "net_value": "top_seller_value"}), on=key, how="left")
    for c in ("net_lots", "top5_buy_value", "top5_sell_value"):
        out[c] = out[c].fillna(0.0)
    out["trade_date"] = pd.to_datetime(out["date"]).dt.date
    return out[cols].sort_values(["symbol", "trade_date"]).reset_index(drop=True)


def leaders(settings: Settings, top: int = LEADERS, sessions: int = WINDOWS[-1]) -> pd.DataFrame:
    """Per stock, the day-by-day net lots of the members that bought most and sold most over the
    widest window, as one JSON document a stock ("dates" and, per member, "net"): what the card's
    chart adds up to show who has been buying, and since when."""
    with connect(settings, readonly=True) as conn:
        days = [d for (d,) in conn.execute("SELECT date FROM day ORDER BY date")][-sessions:]
        if not days:
            return pd.DataFrame(columns=["symbol", "payload"])
        t = pd.read_sql_query("SELECT date, symbol, broker, buy_lots - sell_lots AS net FROM trade WHERE date >= ?", conn, params=[days[0]])
    rows = []
    for symbol, g in t.groupby("symbol"):
        total = g.groupby("broker")["net"].sum().sort_values(ascending=False)
        picked = [b for b in total.index[:top] if total[b] > 0] + [b for b in total.index[::-1][:top] if total[b] < 0]
        wide = g[g["broker"].isin(picked)].pivot_table(index="date", columns="broker", values="net", aggfunc="sum").reindex(days).fillna(0.0)
        rows.append({"symbol": symbol, "payload": json.dumps(
            {"dates": days, "members": [{"broker": b, "net": [round(float(v)) for v in wide[b]]} for b in picked]}, separators=(",", ":"))})
    return pd.DataFrame(rows, columns=["symbol", "payload"])


# --------------------------------------------------------------------------- serving DB
# Mirrors backend/sql/schema.sql (which only runs on a fresh database).
SERVING_DDL = (
    takas.SERVING_DDL[0],        # brokers: the names of the members, shared with the custody pages
    """CREATE TABLE IF NOT EXISTS akd_windows (
        window_days INT NOT NULL PRIMARY KEY, sessions INT NOT NULL, first_date DATE NOT NULL, last_date DATE NOT NULL
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS akd_flows (
        symbol VARCHAR(12) NOT NULL, window_days INT NOT NULL, broker VARCHAR(8) NOT NULL,
        buy_lots DOUBLE NOT NULL, sell_lots DOUBLE NOT NULL, buy_value DOUBLE NOT NULL, sell_value DOUBLE NOT NULL,
        net_lots DOUBLE NOT NULL, net_value DOUBLE NOT NULL,
        PRIMARY KEY (symbol, window_days, broker), KEY idx_akd_broker (broker, window_days),
        KEY idx_akd_net (window_days, net_value)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS akd_daily (
        symbol VARCHAR(12) NOT NULL, trade_date DATE NOT NULL, lots DOUBLE NOT NULL, value DOUBLE NOT NULL,
        members INT NOT NULL, net_lots DOUBLE NOT NULL, top5_buy_value DOUBLE NOT NULL, top5_sell_value DOUBLE NOT NULL,
        top_buyer VARCHAR(8) NULL, top_buyer_value DOUBLE NULL, top_seller VARCHAR(8) NULL, top_seller_value DOUBLE NULL,
        PRIMARY KEY (symbol, trade_date), KEY idx_akd_date (trade_date)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS akd_leaders (
        symbol VARCHAR(12) NOT NULL PRIMARY KEY, payload MEDIUMTEXT NOT NULL
    ) ENGINE=InnoDB""",
)
FLOW_COLS = ["symbol", "window_days", "broker", "buy_lots", "sell_lots", "buy_value", "sell_value", "net_lots", "net_value"]
DAILY_COLS = ["symbol", "trade_date", "lots", "value", "members", "net_lots", "top5_buy_value", "top5_sell_value",
              "top_buyer", "top_buyer_value", "top_seller", "top_seller_value"]
WINDOW_COLS = ["window_days", "sessions", "first_date", "last_date"]
DAILY_KEEP_DAYS = 200            # the per-session rows the pages chart; the local store keeps everything


def load_serving_db(settings: Settings) -> dict:
    """Rebuild the three tables as a copy of what the local store gives, in one transaction."""
    from . import mysql_sink

    if not db_path(settings).exists():
        return {"akd_flows": 0}
    flow, meta = flows(settings)
    if flow.empty:
        return {"akd_flows": 0}
    last = date.fromisoformat(meta["last_date"].max())
    days = daily(settings, since=last - timedelta(days=DAILY_KEEP_DAYS))
    lead = leaders(settings)
    brokers = pd.DataFrame([{"code": c, "name": v["name"], "kind": v.get("kind", "broker")} for c, v in takas.load_brokers().items()])
    unnamed = sorted(set(flow["broker"]) - set(brokers["code"]))        # a member the broker list does not know yet: shown by its code
    brokers = pd.concat([brokers, pd.DataFrame([{"code": c, "name": c, "kind": "broker"} for c in unnamed])], ignore_index=True)
    with mysql_sink.connect(settings) as conn:
        with conn.cursor() as cur:
            for ddl in SERVING_DDL:
                cur.execute(ddl)
            for table in ("akd_flows", "akd_daily", "akd_windows", "akd_leaders"):
                cur.execute(f"DELETE FROM {table}")
        mysql_sink.upsert(conn, "brokers", brokers, ["code", "name", "kind"])
        return {"akd_windows": mysql_sink.upsert(conn, "akd_windows", meta, WINDOW_COLS),
                "akd_flows": mysql_sink.upsert(conn, "akd_flows", flow, FLOW_COLS),
                "akd_daily": mysql_sink.upsert(conn, "akd_daily", days, DAILY_COLS),
                "akd_leaders": mysql_sink.upsert(conn, "akd_leaders", lead, ["symbol", "payload"]), "unnamed_members": unnamed}


def status(settings: Settings) -> dict:
    if not db_path(settings).exists():
        return {"exists": False}
    with connect(settings, readonly=True) as conn:
        n, d0, d1, unbal = conn.execute("SELECT COUNT(*), MIN(date), MAX(date), SUM(unbalanced > 0) FROM day").fetchone()
        rows, members, symbols = conn.execute("SELECT COUNT(*), COUNT(DISTINCT broker), COUNT(DISTINCT symbol) FROM trade").fetchone()
        asked = conn.execute("SELECT COUNT(*) FROM asked").fetchone()[0]
        closed = conn.execute("SELECT COUNT(*) FROM closed").fetchone()[0]
    return {"exists": True, "sessions": n, "from": d0, "to": d1, "sessions_not_balanced": unbal or 0, "rows": rows,
            "members": members, "symbols": symbols, "requests_answered": asked, "closed_days": closed,
            "size_mb": round(db_path(settings).stat().st_size / 1e6, 1)}


def run(settings: Settings | None = None, end: date | None = None) -> dict:
    """DAG entry point: the sessions that are missing, then the serving tables."""
    settings = settings or get_settings()
    if backfill_running(settings) or takas.backfill_running(settings):
        return {"skipped": "a backfill is using the source; the daily update waits for it"}
    stats = update(settings, end)
    try:
        stats["serving"] = load_serving_db(settings)
    except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; serving can be reloaded
        log.warning("akd serving load failed: %s", exc)
        stats["serving_error"] = str(exc)[:200]
    return stats
