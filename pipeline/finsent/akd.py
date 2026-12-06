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

A month can be had the way a day is: asked as a range, a member's reply is the month's sum.
``months`` keeps those sums in tables of their own (for the study in scripts/akd_study.py), with
the same check, so years of history cost one request per member and month instead of twenty.

    finsent akd-backfill --start 2026-09-01 --end 2026-11-27
    finsent akd-update           # the recent sessions that are missing, then the serving tables
    finsent akd-months --start 2021-01 --end 2026-10     # each month as one sum per member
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
FOREIGN = ("MLB", "HSY", "UBS", "RBS", "REN", "RJS", "SAX", "UCI", "ICT", "GNI")     # members owned by foreign banks and brokers
RETAIL = "MDS"                   # the retail-app broker (Midas)
READY_AT = clock(18, 45)         # Istanbul: the closing session is over; before it the day's table is live data
ISTANBUL = ZoneInfo("Europe/Istanbul")
IDLE_AFTER = 5                   # a member without a single share trade in this many asked sessions is not asked first
BALANCE_ROUNDS, BALANCE_STOCKS = 3, 8
# Stocks whose ticker changed. The source keeps three of them under today's code for their whole
# history while the price data has the old code up to the change; the fourth is the other way
# round. Joined under today's code (``rename_prices``, ``month_flows``), a stock is one series.
PRICE_RENAMES = {"KOZAL": "TRALT", "KOZAA": "TRMET", "IPEKE": "TRENJ"}      # the price data's old code -> today's
SOURCE_RENAMES = {"PEHOL": "TEHOL"}                                          # the source's old code -> today's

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
-- The same three tables for calendar months taken as one sum ("date" holds the month, "2026-10").
CREATE TABLE IF NOT EXISTS month_trade (
    date TEXT NOT NULL, symbol TEXT NOT NULL, broker TEXT NOT NULL,
    buy_lots REAL NOT NULL, sell_lots REAL NOT NULL, buy_value REAL NOT NULL, sell_value REAL NOT NULL,
    PRIMARY KEY (date, symbol, broker)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS month_asked (
    date TEXT NOT NULL, broker TEXT NOT NULL, rows INTEGER NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (date, broker)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS month (
    date TEXT PRIMARY KEY, brokers INTEGER NOT NULL, symbols INTEGER NOT NULL, lots REAL NOT NULL,
    value REAL NOT NULL, unbalanced INTEGER NOT NULL, checked_at TEXT NOT NULL);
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


class _Span:
    """What is asked in one go, and where it is kept: a session ("2026-11-27", the daily tables) or
    a calendar month taken as one sum ("2026-10", the monthly tables). The source adds a range up
    itself, so a month costs what a day costs."""

    def __init__(self, key: str, start: date, end: date, monthly: bool = False):
        self.key, self.start, self.end, self.monthly = key, start, end, monthly
        self.trade, self.asked, self.whole = ("month_trade", "month_asked", "month") if monthly else ("trade", "asked", "day")
        self.text = f"{start:%Y%m%d}/to/{end:%Y%m%d}"

    @classmethod
    def day(cls, day: date) -> "_Span":
        return cls(day.isoformat(), day, day)

    @classmethod
    def month(cls, year: int, month: int) -> "_Span":
        last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        return cls(f"{year}-{month:02d}", date(year, month, 1), last, monthly=True)


# --------------------------------------------------------------------------- fetching a session (or a month as one sum)
def _members(conn: sqlite3.Connection, span: _Span, seen: set[str]) -> list[str]:
    """Whom to ask: the brokerage houses of the broker list, every member that has ever traded
    here, and the ones seen in the span's liquid stocks. A member that showed no share trade in
    its last spans of this kind is not asked up front; if it did trade, a stock will not balance
    and it is found."""
    known = {code for code, info in takas.load_brokers().items() if info.get("kind", "broker") == "broker"}
    traded = {b for (b,) in conn.execute("SELECT DISTINCT broker FROM trade UNION SELECT DISTINCT broker FROM month_trade")}
    idle = {b for b, n, rows in conn.execute(f"SELECT broker, COUNT(*), SUM(rows) FROM {span.asked} GROUP BY broker")
            if n >= IDLE_AFTER and not rows}
    return sorted((known | traded | seen) - (idle - seen))


def _store(conn: sqlite3.Connection, span: _Span, broker: str, rows: list[tuple]) -> None:
    conn.execute(f"DELETE FROM {span.trade} WHERE date = ? AND broker = ?", (span.key, broker))
    conn.executemany(f"INSERT INTO {span.trade} VALUES (?,?,?,?,?,?,?)", [(span.key, sym, broker, *rest) for sym, *rest in rows])
    conn.execute(f"INSERT OR REPLACE INTO {span.asked} VALUES (?,?,?,?)",
                 (span.key, broker, len(rows), datetime.now().isoformat(timespec="seconds")))


def _ask(conn: sqlite3.Connection, feed, span: _Span, codes: list[str], stats: dict, workers: int,
         max_consecutive_failures: int = 15) -> None:
    """Ask the given members for a span, a few at a time; replies are stored as they come."""
    if not codes or stats["aborted"]:
        return
    streak = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending, running = iter(codes), {}

        def submit_next() -> None:
            code = next(pending, None)
            if code is not None:
                running[pool.submit(feed.ask, f"akdk,{code},{span.text}")] = code

        for _ in range(workers):
            submit_next()
        while running:
            fut = next(as_completed(list(running)))
            code = running.pop(fut)
            try:
                rows = parse_member(fut.result())
                _store(conn, span, code, rows)
                stats["asked"] += 1
                stats["empty"] += not rows
                streak = 0
            except LicenceNeeded:
                stats["aborted"], stats["licence"] = True, True
                log.error("akd %s: the source wants a licence for this; stopping", span.key)
            except Exception as exc:  # noqa: BLE001 - one bad reply must not lose the run
                stats["failed"] += 1
                streak += 1
                log.warning("akd %s %s failed: %s", span.key, code, str(exc)[:160])
                if streak >= max_consecutive_failures:
                    stats["aborted"] = True
                    log.error("akd: %d failures in a row, stopping", streak)
            if not stats["aborted"]:
                submit_next()
    conn.commit()


def _gaps(conn: sqlite3.Connection, span: _Span) -> list[tuple[str, float]]:
    return conn.execute(f"""SELECT symbol, SUM(buy_lots) - SUM(sell_lots) AS gap FROM {span.trade} WHERE date = ?
                             GROUP BY symbol HAVING ABS(gap) > 0.5 ORDER BY ABS(gap) DESC""", (span.key,)).fetchall()


def unbalanced(conn: sqlite3.Connection, day: date) -> list[tuple[str, float]]:
    """Stocks whose buy lots do not equal their sell lots that day, largest gap first."""
    return _gaps(conn, _Span.day(day))


def _fetch(settings: Settings, span: _Span, feed=None) -> dict:
    """Take one span's table: every member's dealings, then the check that each stock balances.
    Safe to stop and run again: members already answered are not asked twice."""
    feed = feed or takas.TakasFeed(settings)
    workers = max(1, min(settings.takas_workers, 2))
    d = span.key
    stats: dict = {"date": d, "asked": 0, "empty": 0, "failed": 0, "aborted": False}
    conn = connect(settings)
    try:
        done = {b for (b,) in conn.execute(f"SELECT broker FROM {span.asked} WHERE date = ?", (d,))}
        seen: set[str] = set()
        if not done:                                    # a first visit: was there trading at all?
            try:
                for sym in takas.PROBE_SYMBOLS:
                    seen = set(parse_stock(feed.ask(f"akdh,{sym},{span.text}")))
                    if seen:
                        break
            except LicenceNeeded:
                log.error("akd %s: the source wants a licence for this; stopping", d)
                return {**stats, "aborted": True, "licence": True}
            if not seen:
                if not span.monthly and span.end < date.today() - timedelta(days=2):       # old enough: not "not published yet"
                    conn.execute("INSERT OR REPLACE INTO closed VALUES (?,?)", (d, datetime.now().isoformat(timespec="seconds")))
                    conn.commit()
                return {**stats, "published": False}
        _ask(conn, feed, span, [c for c in _members(conn, span, seen) if c not in done], stats, workers)
        for _ in range(BALANCE_ROUNDS):                 # a stock that does not balance: a member is missing, or one miscounted it
            gaps = _gaps(conn, span)
            if stats["aborted"] or not gaps:
                break
            done = {b for (b,) in conn.execute(f"SELECT broker FROM {span.asked} WHERE date = ?", (d,))}
            missing: set[str] = set()
            fixed = 0
            try:
                for sym, _gap in gaps[:BALANCE_STOCKS]:
                    table = parse_stock(feed.ask(f"akdh,{sym},{span.text}"))
                    missing |= set(table) - done
                    if table and abs(sum(v[0] - v[1] for v in table.values())) <= 0.5:     # the stock's own table balances: it stands
                        conn.execute(f"DELETE FROM {span.trade} WHERE date = ? AND symbol = ?", (d, sym))
                        conn.executemany(f"INSERT INTO {span.trade} VALUES (?,?,?,?,?,?,?)",
                                         [(d, sym, member, *v) for member, v in table.items() if v[0] or v[1]])
                        fixed += 1
                if fixed:
                    stats["repaired"] = stats.get("repaired", 0) + fixed
                conn.commit()
            except LicenceNeeded:
                stats["aborted"], stats["licence"] = True, True
                break
            except Exception as exc:  # noqa: BLE001 - the check could not be finished: the span stays marked as not balanced
                log.warning("akd %s: the members of an unbalanced stock could not be asked: %s", d, str(exc)[:160])
                break
            if missing:
                log.info("akd %s: %d stocks do not balance, asking %d more members", d, len(gaps), len(missing))
                _ask(conn, feed, span, sorted(missing), stats, workers)
            elif not fixed:
                break
        if stats["failed"] and not stats["aborted"]:    # a member could not be reached: the span is not whole, the next run asks again
            stats.update(published=True, incomplete=True)
        elif not stats["aborted"]:
            brokers, symbols, lots, value = conn.execute(
                f"SELECT COUNT(DISTINCT broker), COUNT(DISTINCT symbol), SUM(buy_lots), SUM(buy_value) FROM {span.trade} WHERE date = ?", (d,)).fetchone()
            gaps = _gaps(conn, span)
            conn.execute(f"INSERT OR REPLACE INTO {span.whole} VALUES (?,?,?,?,?,?,?)",
                         (d, brokers or 0, symbols or 0, lots or 0.0, value or 0.0, len(gaps), datetime.now().isoformat(timespec="seconds")))
            stats.update(published=True, brokers=brokers or 0, symbols=symbols or 0, unbalanced=len(gaps))
            if gaps:
                log.warning("akd %s: %d stocks still do not balance (largest %s by %.0f lots)", d, len(gaps), gaps[0][0], gaps[0][1])
        conn.commit()
    finally:
        conn.close()
    return stats


def fetch_day(settings: Settings, day: date, feed=None) -> dict:
    """One session's table (see ``_fetch``)."""
    return _fetch(settings, _Span.day(day), feed)


def fetch_month(settings: Settings, year: int, month: int, feed=None) -> dict:
    """One calendar month as one sum per member, into the monthly tables (see ``_fetch``)."""
    return _fetch(settings, _Span.month(year, month), feed)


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


def _month_keys(start: str, end: str) -> list[tuple[int, int]]:
    (y, m), (y1, m1) = (int(x) for x in start.split("-")), (int(x) for x in end.split("-"))
    out = []
    while (y, m) <= (y1, m1):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def months(settings: Settings, start: str, end: str, now: datetime | None = None, feed=None) -> dict:
    """Every finished calendar month of a range ("2021-01" .. "2026-10") as one sum per member,
    newest first. Resumable; like a backfill it holds the source while it runs."""
    now = now or datetime.now(ISTANBUL)
    spans = [_Span.month(y, m) for y, m in reversed(_month_keys(start, end))]
    spans = [sp for sp in spans if sp.end < now.date()]              # the month is over: none of its sessions is live
    if db_path(settings).exists():
        with connect(settings) as conn:
            have = {d for (d,) in conn.execute("SELECT date FROM month WHERE unbalanced = 0")}
        spans = [sp for sp in spans if sp.key not in have]
    log.info("akd months %s..%s: %d months to ask", start, end, len(spans))
    out: dict = {"planned": len(spans), "months": [], "asked": 0, "failed": 0, "aborted": False}
    if not spans:
        return out
    feed = feed or takas.TakasFeed(settings)
    locks = [_lock_path(settings), takas._lock_path(settings)]      # one stream of requests to the source
    held = []
    for lock in locks:
        if not lock.exists():
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text(datetime.now().isoformat(timespec="seconds"))
            held.append(lock)
    t0 = time.time()
    try:
        for n, sp in enumerate(spans, 1):
            res = _fetch(settings, sp, feed)
            out["asked"] += res["asked"]
            out["failed"] += res["failed"]
            if res.get("published"):
                out["months"].append(sp.key)
            if res.get("aborted"):
                out["aborted"], out["licence"] = True, bool(res.get("licence"))
                break
            log.info("akd months %d/%d (%.0f s each) %s: %s requests, %s members, %s stocks, %s unbalanced", n, len(spans),
                     (time.time() - t0) / n, sp.key, res["asked"], res.get("brokers"), res.get("symbols"), res.get("unbalanced"))
    finally:
        for lock in held:
            lock.unlink(missing_ok=True)
    out["seconds"] = round(time.time() - t0, 1)
    return out


def month_from_sessions(settings: Settings, year: int, month: int, now: datetime | None = None) -> dict:
    """Write a calendar month from the sessions already stored: nothing is asked of the source.

    The source's own month is the sum of its sessions (October 2026 taken both ways is equal in
    every row), so once each weekday of a month is stored and balanced, or known to be a holiday,
    the month is their sum. Returns what was written, or why nothing was."""
    now = now or datetime.now(ISTANBUL)
    span = _Span.month(year, month)
    days = _weekdays(span.start, span.end)
    if not days or not ready(days[-1], now):
        return {"date": span.key, "built": False, "reason": "the month is not over"}
    first, last = span.start.isoformat(), span.end.isoformat()
    conn = connect(settings)
    try:
        whole = {d for (d,) in conn.execute("SELECT date FROM day WHERE unbalanced = 0 AND date BETWEEN ? AND ?", (first, last))}
        closed = {d for (d,) in conn.execute("SELECT date FROM closed WHERE date BETWEEN ? AND ?", (first, last))}
        missing = [d.isoformat() for d in days if d.isoformat() not in whole | closed]
        if missing or not whole:
            return {"date": span.key, "built": False, "reason": "sessions are missing", "missing": missing[:10]}
        stamp = datetime.now().isoformat(timespec="seconds")
        conn.execute(f"DELETE FROM {span.trade} WHERE date = ?", (span.key,))
        conn.execute(f"DELETE FROM {span.asked} WHERE date = ?", (span.key,))
        conn.execute(f"""INSERT INTO {span.trade}
                         SELECT ?, symbol, broker, SUM(buy_lots), SUM(sell_lots), SUM(buy_value), SUM(sell_value)
                           FROM trade WHERE date BETWEEN ? AND ? GROUP BY symbol, broker""", (span.key, first, last))
        conn.execute(f"INSERT INTO {span.asked} SELECT ?, broker, COUNT(*), ? FROM {span.trade} WHERE date = ? GROUP BY broker",
                     (span.key, stamp, span.key))
        brokers, symbols, lots, value = conn.execute(
            f"SELECT COUNT(DISTINCT broker), COUNT(DISTINCT symbol), SUM(buy_lots), SUM(buy_value) FROM {span.trade} WHERE date = ?",
            (span.key,)).fetchone()
        gaps = _gaps(conn, span)
        conn.execute(f"INSERT OR REPLACE INTO {span.whole} VALUES (?,?,?,?,?,?,?)",
                     (span.key, brokers or 0, symbols or 0, lots or 0.0, value or 0.0, len(gaps), stamp))
        conn.commit()
    finally:
        conn.close()
    return {"date": span.key, "built": True, "sessions": len(whole), "brokers": brokers or 0, "symbols": symbols or 0,
            "unbalanced": len(gaps)}


def complete_months(settings: Settings, now: datetime | None = None) -> list[str]:
    """The months the stored sessions cover from first to last weekday and the monthly tables do
    not hold yet, written from those sessions. This is how the months after the history taken with
    ``months`` arrive: the daily job stores the sessions, and a month completes itself."""
    if not db_path(settings).exists():
        return []
    with connect(settings) as conn:
        covered = {d[:7] for (d,) in conn.execute("SELECT date FROM day")}
        have = {d for (d,) in conn.execute("SELECT date FROM month WHERE unbalanced = 0")}
    built = []
    for key in sorted(covered - have):
        if month_from_sessions(settings, int(key[:4]), int(key[5:7]), now).get("built"):
            built.append(key)
    if built:
        log.info("akd: months written from their sessions: %s", ", ".join(built))
    return built


def rename_prices(wide: dict) -> dict:
    """A price panel (``alpha.load_wide``) with each renamed stock under today's code: the old
    code's column continues in the new one's. Frames that are not sessions x symbols pass through."""
    out = {}
    for name, frame in wide.items():
        if isinstance(frame, pd.DataFrame):
            frame = frame.copy()
            for old, new in PRICE_RENAMES.items():
                if old in frame.columns:
                    frame[new] = frame[new].combine_first(frame[old]) if new in frame.columns else frame[old]
                    frame = frame.drop(columns=old)
            frame = frame.sort_index(axis=1)
        out[name] = frame
    return out


def _today_codes(f: pd.DataFrame) -> pd.DataFrame:
    """Flows with a renamed stock's old code replaced by today's (the two never share a period)."""
    if not f["symbol"].isin(list(SOURCE_RENAMES)).any():
        return f
    f["symbol"] = f["symbol"].replace(SOURCE_RENAMES)
    return f.groupby(["month", "symbol", "broker"], as_index=False, sort=False)[["buy_lots", "sell_lots", "buy_value", "sell_value"]].sum()


def month_flows(settings: Settings) -> pd.DataFrame:
    """Every stored month: per stock and member the lots and value bought and sold in it. A stock
    the source knew under another code is given under today's."""
    with connect(settings, readonly=True) as conn:
        whole = {d for (d,) in conn.execute("SELECT date FROM month")}
        f = pd.read_sql_query("SELECT date AS month, symbol, broker, buy_lots, sell_lots, buy_value, sell_value FROM month_trade", conn)
    return _today_codes(f[f["month"].isin(whole)].reset_index(drop=True))


def day_flows(settings: Settings) -> pd.DataFrame:
    """Every stored session in the shape of ``month_flows``: the ``month`` column holds the day."""
    with connect(settings, readonly=True) as conn:
        whole = {d for (d,) in conn.execute("SELECT date FROM day")}
        f = pd.read_sql_query("SELECT date AS month, symbol, broker, buy_lots, sell_lots, buy_value, sell_value FROM trade", conn)
    return _today_codes(f[f["month"].isin(whole)].reset_index(drop=True))


def month_features(flows: pd.DataFrame, top: int = 5) -> pd.DataFrame:
    """One row per (month, stock): how the month's trading was spread over the members.

    Everything is a share of the lots traded in the month (``vol``, each lot counted once), so
    stocks of any size compare. A member's *net* is what it bought minus what it sold; the lots
    it bought and sold within the month cancel out.

    turn_between     lots that ended the month with another member / vol
    top5_buy, top1_buy   net of the five (one) largest net buyers / vol
    top5_sell        net sales of the five largest net sellers / vol
    breadth          (net buyers - net sellers) / (net buyers + net sellers), counting members
    buy_hhi          concentration of the net buying (sum of squared shares of it)
    conc_gap         the top five's share of the net buying minus the top five's share of the net selling
    bofa, foreign, retail   net of Bank of America / of the foreign-owned members / of Midas, / vol
    buy_price_gap    the five largest net buyers' average buying price against the month's average price - 1
    persist          the net, a month earlier, of this month's five largest net buyers / that month's vol

    A stock whose buy lots do not equal its sell lots in a month is left out of that month.

    The ``month`` column may hold sessions instead (``day_flows``): the measures are then a
    session's, and "a month earlier" is the session stored before it."""
    f = flows[["month", "symbol", "broker", "buy_lots", "sell_lots", "buy_value", "sell_value"]].copy()
    f["net"] = f["buy_lots"] - f["sell_lots"]
    key = ["month", "symbol"]
    g = f.groupby(key, sort=False)
    out = g.agg(vol=("buy_lots", "sum"), sold=("sell_lots", "sum"), value=("buy_value", "sum"), members=("broker", "size"))
    f["rank_buy"] = g["net"].rank(method="first", ascending=False)
    f["rank_sell"] = g["net"].rank(method="first", ascending=True)
    buyers, sellers = f[f["net"] > 0], f[f["net"] < 0]
    top_b, top_s = buyers[buyers["rank_buy"] <= top], sellers[sellers["rank_sell"] <= top]
    out["moved"] = buyers.groupby(key)["net"].sum()
    out["net_buyers"] = buyers.groupby(key).size()
    out["net_sellers"] = sellers.groupby(key).size()
    out["top_buy"] = top_b.groupby(key)["net"].sum()
    out["top1"] = buyers[buyers["rank_buy"] <= 1].groupby(key)["net"].sum()
    out["top_sell"] = -top_s.groupby(key)["net"].sum()
    out["sq"] = (buyers["net"] ** 2).groupby([buyers["month"], buyers["symbol"]]).sum()
    out["top_buy_lots"] = top_b.groupby(key)["buy_lots"].sum()
    out["top_buy_value"] = top_b.groupby(key)["buy_value"].sum()
    out["n_bofa"] = f[f["broker"] == "MLB"].groupby(key)["net"].sum()
    out["n_foreign"] = f[f["broker"].isin(FOREIGN)].groupby(key)["net"].sum()
    out["n_retail"] = f[f["broker"] == RETAIL].groupby(key)["net"].sum()
    fill = ["moved", "net_buyers", "net_sellers", "top_buy", "top1", "top_sell", "sq", "n_bofa", "n_foreign", "n_retail"]
    out[fill] = out[fill].fillna(0.0)
    out = out[((out["vol"] - out["sold"]).abs() <= 0.5) & (out["vol"] > 0)].copy()
    vol, moved = out["vol"], out["moved"].where(out["moved"] > 0)
    res = pd.DataFrame({
        "vol": vol, "value": out["value"], "members": out["members"],
        "turn_between": out["moved"] / vol,
        "top5_buy": out["top_buy"] / vol, "top1_buy": out["top1"] / vol, "top5_sell": out["top_sell"] / vol,
        "breadth": (out["net_buyers"] - out["net_sellers"]) / (out["net_buyers"] + out["net_sellers"]).where(lambda x: x > 0),
        "buy_hhi": out["sq"] / moved ** 2,
        "conc_gap": (out["top_buy"] - out["top_sell"]) / moved,
        "bofa": out["n_bofa"] / vol, "foreign": out["n_foreign"] / vol, "retail": out["n_retail"] / vol,
        "buy_price_gap": (out["top_buy_value"] / out["top_buy_lots"]) / (out["value"] / vol) - 1,
    })
    # the month before: what this month's largest net buyers did then
    periods = sorted(f["month"].unique())
    if all(len(k) == 7 for k in periods):       # calendar months: the month before, also when one is missing from the store
        pos = {k: int(k[:4]) * 12 + int(k[5:7]) for k in periods}
    else:                                       # sessions: the one stored before it
        pos = {k: i for i, k in enumerate(periods)}
    ym = lambda col: col.map(pos)  # noqa: E731
    f["ym"] = ym(f["month"])
    before = f[["ym", "symbol", "broker", "net"]].rename(columns={"net": "net_before"})
    lead = top_b[["month", "symbol", "broker"]].assign(ym=ym(top_b["month"]) - 1)
    lead = lead.merge(before, on=["ym", "symbol", "broker"], how="left")
    net_before = lead.groupby(key)["net_before"].sum()            # a leader that did not trade the stock then counts as nothing
    res = res.reset_index()
    res["ym"] = ym(res["month"])
    vol_before = res.set_index(["ym", "symbol"])["vol"]
    res["vol_before"] = vol_before.reindex(pd.MultiIndex.from_arrays([res["ym"] - 1, res["symbol"]])).to_numpy()
    res["persist"] = net_before.reindex(pd.MultiIndex.from_frame(res[key])).to_numpy() / res["vol_before"]
    res.loc[res["vol_before"].isna(), "persist"] = float("nan")
    return res.drop(columns=["ym", "vol_before"])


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


WHOLE_DAY = "date IN (SELECT date FROM day)"     # a session taken whole: one that is only partly asked is in ``trade`` too


def flows(settings: Settings, windows: tuple[int, ...] = WINDOWS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per stock, window and member: lots and value bought and sold over the window's sessions,
    and the windows themselves. The newest session taken whole closes every window; a session of
    which only some members answered (a run that stopped halfway) is in none of them."""
    with connect(settings, readonly=True) as conn:
        meta = window_days(conn, windows)
        frames = []
        for w, first, last in zip(meta["window_days"], meta["first_date"], meta["last_date"]):
            f = pd.read_sql_query(f"""SELECT symbol, broker, SUM(buy_lots) AS buy_lots, SUM(sell_lots) AS sell_lots,
                                             SUM(buy_value) AS buy_value, SUM(sell_value) AS sell_value
                                        FROM trade WHERE date BETWEEN ? AND ? AND {WHOLE_DAY} GROUP BY symbol, broker""",
                                  conn, params=[first, last])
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
    members (the sum of the net buyers' purchases), and who led each side. Only sessions taken
    whole: the figures of a partly asked one would be those of the members that happened to answer."""
    cols = ["symbol", "trade_date", "lots", "value", "members", "net_lots", "top5_buy_value", "top5_sell_value",
            "top_buyer", "top_buyer_value", "top_seller", "top_seller_value"]
    with connect(settings, readonly=True) as conn:
        t = pd.read_sql_query(f"SELECT date, symbol, broker, buy_lots, sell_lots, buy_value, sell_value FROM trade WHERE date >= ? AND {WHOLE_DAY}",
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
        t = pd.read_sql_query(f"SELECT date, symbol, broker, buy_lots - sell_lots AS net FROM trade WHERE date BETWEEN ? AND ? AND {WHOLE_DAY}",
                              conn, params=[days[0], days[-1]])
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


def windows_to_load(store: dict[int, tuple[int, str]], serving: dict[int, tuple[int, str]],
                    windows: tuple[int, ...] = WINDOWS) -> tuple[list[int], dict[int, str]]:
    """Which windows the serving database gets from the local store, and why the others are left
    as they are. Both sides as {window: (sessions it covers, its last day)}.

    A window is a sum over the newest sessions, so it can only be written whole. A store that is
    younger than the window (a new machine: it starts with a week of sessions) cannot rebuild the
    three months another machine's store put there, and must not replace them with its week. A
    window is written when the store holds all of its sessions, or at least as many as the serving
    rows cover (nothing is lost), or when there is nothing there yet; never when the serving rows
    reach a later day than the store does."""
    load, kept = [], {}
    for w in windows:
        if w not in store:
            continue
        n, last = store[w]
        if w not in serving:
            load.append(w)
            continue
        have_n, have_last = serving[w]
        if str(last) < str(have_last):
            kept[w] = f"the serving rows reach {have_last}, the local store only {last}"
        elif n >= w or n >= have_n:
            load.append(w)
        else:
            kept[w] = f"the local store holds {n} of the window's {w} sessions and the serving rows cover {have_n}: left as they are until the store is long enough"
    return load, kept


def _serving_state(conn, since: date) -> tuple[dict[int, tuple[int, str]], dict[str, int], dict[int, str]]:
    """What the serving database holds: its windows, its per-day row counts from ``since`` on, and each window's first day."""
    with conn.cursor() as cur:
        cur.execute("SELECT window_days, sessions, first_date, last_date FROM akd_windows")
        rows = cur.fetchall()
        cur.execute("SELECT trade_date, COUNT(*) FROM akd_daily WHERE trade_date >= %s GROUP BY trade_date", (since,))
        per_day = {str(d)[:10]: int(n) for d, n in cur.fetchall()}
    return {int(w): (int(n), str(last)[:10]) for w, n, _first, last in rows}, per_day, {int(w): str(first)[:10] for w, _n, first, _last in rows}


def load_serving_db(settings: Settings, force: bool = True, everything: bool = False) -> dict:
    """The serving tables from the local store, without taking away what the store cannot rebuild
    (the serving database may have been filled from another machine's longer store, and this one
    may be weeks old). One transaction per unit, the way ``cloud.push`` sends these tables: each
    window with its ``akd_windows`` row (the widest with the leaders), then the day rows. A window
    is replaced whole or not at all, which is what a page needs, and no transaction is larger
    than what the cloud database has already taken (a distributed database bounds their size; all
    four windows, the days and the leaders in one would be the largest write this project makes).
    A run that stops halfway leaves the remaining windows as they were, under their own dates;
    the next run sees that they differ and writes them.

    * ``akd_daily`` (a row per stock and session): only days the store holds are written, and of
      those only the ones that differ and the newest few (a session is asked again while a stock
      in it does not balance, so its rows can change). Days older than the table's window
      (``DAILY_KEEP_DAYS`` before the store's newest session) are removed, as they always were.
    * ``akd_flows`` / ``akd_windows`` (sums over 1, 5, 21 and 63 sessions): a window is replaced
      only when the store can rebuild it (``windows_to_load``); the others stay, with the dates
      they were computed for, and the result names them under ``kept``.
    * ``akd_leaders`` (day by day over the widest window): replaced only together with that window.

    ``force`` false leaves alone a window whose sessions and dates are already the serving ones
    (a run that fetched nothing new). ``everything`` writes every day the store holds in the
    table's window again, not only the ones that differ (``finsent akd-load``)."""
    from . import mysql_sink

    if not db_path(settings).exists():
        return {"akd_flows": 0}
    flow, meta = flows(settings)
    if flow.empty:
        return {"akd_flows": 0}
    last = date.fromisoformat(meta["last_date"].max())
    since = last - timedelta(days=DAILY_KEEP_DAYS)
    days = daily(settings, since=since)
    brokers = pd.DataFrame([{"code": c, "name": v["name"], "kind": v.get("kind", "broker")} for c, v in takas.load_brokers().items()])
    unnamed = sorted(set(flow["broker"]) - set(brokers["code"]))        # a member the broker list does not know yet: shown by its code
    brokers = pd.concat([brokers, pd.DataFrame([{"code": c, "name": c, "kind": "broker"} for c in unnamed])], ignore_index=True)
    store = {int(r.window_days): (int(r.sessions), str(r.last_date)) for r in meta.itertuples()}
    first = {int(r.window_days): str(r.first_date) for r in meta.itertuples()}
    with mysql_sink.connect(settings) as conn:
        with conn.cursor() as cur:
            for ddl in SERVING_DDL:
                cur.execute(ddl)
        serving, per_day, serving_first = _serving_state(conn, since)
        load, kept = windows_to_load(store, serving)
        if not force:                          # nothing new was fetched: a window that already says the same is not written again
            load = [w for w in load if serving.get(w) != store[w] or serving_first.get(w) != first[w]]
        days["_day"] = days["trade_date"].astype(str)
        mine_days = days.groupby("_day").size().to_dict()
        send = set(mine_days) if everything else set(takas.days_to_send(mine_days, per_day, tail=5 if force else 0))
        differ = takas.days_to_send(mine_days, per_day, tail=0)
        part = days[days["_day"].isin(send)].drop(columns="_day")
        out: dict = {"akd_windows": 0, "akd_flows": 0, "akd_daily": 0, "akd_leaders": 0}
        lead = leaders(settings) if WINDOWS[-1] in load else None      # computed before anything is taken away
        conn.commit()                          # the reads end here; each unit below is a transaction of its own
        mysql_sink.upsert(conn, "brokers", brokers, ["code", "name", "kind"])
        conn.commit()
        for w in load:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM akd_flows WHERE window_days = %s", (w,))
            out["akd_flows"] += mysql_sink.upsert(conn, "akd_flows", flow[flow["window_days"] == w], FLOW_COLS)
            out["akd_windows"] += mysql_sink.upsert(conn, "akd_windows", meta[meta["window_days"] == w], WINDOW_COLS)
            if w == WINDOWS[-1]:               # the card's day-by-day chart spans the widest window: it goes with it
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM akd_leaders")
                out["akd_leaders"] = mysql_sink.upsert(conn, "akd_leaders", lead, ["symbol", "payload"])
            conn.commit()
        if WINDOWS[-1] not in load and WINDOWS[-1] in kept:
            kept["leaders"] = "the day-by-day chart spans the widest window: left as it is with it"
        with conn.cursor() as cur:
            # the table's own window: sessions older than it are not charted. Never when the serving rows are the newer ones.
            if not per_day or max(per_day) <= last.isoformat():
                cur.execute("DELETE FROM akd_daily WHERE trade_date < %s", (since,))
        out["akd_daily"] = mysql_sink.upsert(conn, "akd_daily", part, DAILY_COLS)          # committed when the connection closes
    out |= {"windows": load, "days": sorted(send), "unnamed_members": unnamed, "changed": bool(load or differ)}
    if kept:
        out["kept"] = {str(k): v for k, v in kept.items()}
        log.warning("akd serving load: left as they are: %s", out["kept"])
    return out


def status(settings: Settings) -> dict:
    if not db_path(settings).exists():
        return {"exists": False}
    with connect(settings, readonly=True) as conn:
        n, d0, d1, unbal = conn.execute("SELECT COUNT(*), MIN(date), MAX(date), SUM(unbalanced > 0) FROM day").fetchone()
        rows, members, symbols = conn.execute("SELECT COUNT(*), COUNT(DISTINCT broker), COUNT(DISTINCT symbol) FROM trade").fetchone()
        asked = conn.execute("SELECT COUNT(*) FROM asked").fetchone()[0]
        closed = conn.execute("SELECT COUNT(*) FROM closed").fetchone()[0]
        try:
            mn, m0, m1, munbal = conn.execute("SELECT COUNT(*), MIN(date), MAX(date), SUM(unbalanced > 0) FROM month").fetchone()
            mrows = conn.execute("SELECT COUNT(*) FROM month_trade").fetchone()[0]
        except sqlite3.OperationalError:                # a store from before the monthly tables, opened read-only
            mn, m0, m1, munbal, mrows = 0, None, None, 0, 0
    return {"exists": True, "sessions": n, "from": d0, "to": d1, "sessions_not_balanced": unbal or 0, "rows": rows,
            "months": mn, "months_from": m0, "months_to": m1, "months_not_balanced": munbal or 0, "month_rows": mrows,
            "members": members, "symbols": symbols, "requests_answered": asked, "closed_days": closed,
            "size_mb": round(db_path(settings).stat().st_size / 1e6, 1)}


def run(settings: Settings | None = None, end: date | None = None) -> dict:
    """DAG entry point: the sessions that are missing, then the serving tables."""
    settings = settings or get_settings()
    if backfill_running(settings) or takas.backfill_running(settings):
        return {"skipped": "a backfill is using the source; the daily update waits for it"}
    stats = update(settings, end)
    try:
        stats["months_built"] = complete_months(settings)       # a month whose last session has just been stored
    except Exception as exc:  # noqa: BLE001 - the sessions are stored; the month is written on the next run
        log.warning("akd: a month could not be written from its sessions: %s", exc)
    try:                                       # a run that fetched no session writes only what the serving database lacks
        stats["serving"] = load_serving_db(settings, force=bool(stats.get("sessions")))
    except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; serving can be reloaded
        log.warning("akd serving load failed: %s", exc)
        stats["serving_error"] = str(exc)[:200]
    return stats
