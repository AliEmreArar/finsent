"""The latest known price of every symbol, between two daily closes: ``finsent live-prices``.

``market_daily`` holds finished days only, and the always-on copy keeps its answers until the
data version changes, which is right for a day's bars and useless for "what is it now". So the
present has a small table of its own, ``market_live``: one row a symbol, written over every few
minutes by this job on an always-on host, read by ``GET /api/live`` (never kept), laid over the
daily numbers by the pages. Nothing here touches ``market_daily`` or the data version.

    finsent live-prices --market bist          # 600 stocks: about thirty requests, fifteen seconds
    finsent live-prices --market all           # bist, us, crypto, instrument
    finsent live-prices --market us --dry-run  # fetch and print, write nothing

Sources (public, no key, no login; this project's own User-Agent; request starts spaced out; a
"slow down" answer, HTTP 418 / 429, ends the run for that source and nothing is asked again):

bist, us    Yahoo's ``spark`` endpoint: today's 5-minute closes of twenty symbols a request, and
            the previous session's close. No volume, and no high / low of its own: ``day_high`` /
            ``day_low`` are the range of the day's 5-minute closes (the true extremes can lie a
            little outside), ``volume`` stays NULL. Borsa İstanbul is 15 minutes behind there.
            The symbols are the ones the serving database has daily bars for.
instrument  the same endpoint, one request: gold, silver, platinum and palladium futures, the
            dollar, the euro, BIST 100. Gram prices in TL are derived (ounce x USD/TRY / 31.1035),
            and so is their previous close (previous ounce close x *previous* USD/TRY close): the
            day's change of gram gold includes the dollar's move.
crypto      Binance's 24-hour ticker, every pair in one request. ``prev_close`` is the price 24
            hours before, ``change_pct`` the 24-hour change, ``day_high`` / ``day_low`` the range
            and ``volume`` the traded value (USDT) of those 24 hours: the numbers every exchange
            shows, not the UTC day's that ``market_daily`` holds.

A symbol whose newest bar is not from the session the others are in (halted, not traded today)
is left as it was. Whether a session is open is read from the data: the trading period the
source reports for the day of the newest bars, and whether bars of that day have arrived; no
holiday list is kept here. ``app_settings.live_prices`` says, per market, what was written last:
``{"bist": {"as_of", "day", "session", "delay_min", "n"}, ...}``. Times are Istanbul wall-clock
time, as everywhere in the app; ``day`` is the trading day the prices belong to (the exchange's
own date; the UTC date for crypto).
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pymysql

from . import mysql_sink, world
from .config import Settings, get_settings
from .instruments import INSTRUMENTS, OZ_TO_GRAM

log = logging.getLogger(__name__)

MARKETS = ("bist", "us", "crypto", "instrument")
YAHOO_MARKETS = ("bist", "us", "instrument")
TABLE = "market_live"
SETTINGS_KEY = "live_prices"
SPARK = "https://query1.finance.yahoo.com/v8/finance/spark"
SPARK_BATCH = 20                  # the endpoint answers HTTP 400 to 25 symbols
TICKER = f"{world.BINANCE}/api/v3/ticker/24hr?type=MINI"
ISTANBUL = timezone(timedelta(hours=3))      # the app's clock: no daylight saving since 2016
ZONES = {"bist": "Europe/Istanbul", "us": "America/New_York"}
# How far behind the source says it is, in minutes; not measured here. US prices on Yahoo are
# usually current: 15 is the cautious figure until a session has been watched (``lag_min``).
DELAY_MIN = {"bist": 15, "us": 15, "crypto": 0, "instrument": 15}
US_YAHOO = {"BRKB": "BRK-B", "BFB": "BF-B"}  # backend/src/Markets.php: class letters are stored without the dash
UNIVERSE_DAYS = 10                # a symbol with a daily bar this recently is asked about
FRESH_S = 45 * 60                 # instruments trade at different hours: "open" = a bar this fresh
KEEP_DAYS = 7                     # a row nothing has written for this long (a delisted symbol) is removed
# A crypto pair whose last trade is older than this is not trading (halted, delisted): Binance's
# ticker still lists such a pair, with its last 24 hours frozen (PNUTUSDT: -58 % for days).
STALE_S = 2 * 3600
# Instruments whose previous close is taken from the serving database's daily bars instead of the
# source's: Yahoo's previous close of BIST 100 can be a session or two old (17 Dec 2026: the 14th's,
# so the day's +1.7 % read +0.03 %). Only where the bar's day is the exchange's own calendar day.
DB_PREV = {"XU100": "Europe/Istanbul"}
PREV_GAP = 0.005                  # a source's previous close this far from the stored one is logged
COLS = ["symbol", "market", "price", "prev_close", "change_pct", "day_high", "day_low", "volume", "bar_time", "fetched_at"]
DDL = f"""CREATE TABLE IF NOT EXISTS {TABLE} (
    symbol     VARCHAR(12)    NOT NULL PRIMARY KEY,
    market     VARCHAR(16)    NOT NULL,
    price      DECIMAL(28,12) NOT NULL,
    prev_close DECIMAL(28,12) NULL,
    change_pct DOUBLE         NULL,
    day_high   DECIMAL(28,12) NULL,
    day_low    DECIMAL(28,12) NULL,
    volume     DOUBLE         NULL,
    bar_time   DATETIME       NOT NULL,
    fetched_at DATETIME       NOT NULL,
    KEY idx_live_market (market)
) ENGINE=InnoDB"""                # the same statement as backend/sql/schema.sql and LiveController.php
SETTINGS_DDL = """CREATE TABLE IF NOT EXISTS app_settings (
    k          VARCHAR(64) NOT NULL PRIMARY KEY,
    v          TEXT        NOT NULL,
    updated_at TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB"""                # as backend/src/Settings.php makes it


# --------------------------------------------------------------------------- pure pieces (tested)
def istanbul(ts: float) -> datetime:
    """A Unix time as Istanbul wall-clock time (naive: what a DATETIME column of the app holds)."""
    return datetime.fromtimestamp(float(ts), ISTANBUL).replace(tzinfo=None, microsecond=0)


def local_day(ts: float, zone: str | None) -> date:
    """The calendar day of a Unix time at an exchange (UTC without a zone, or without a zone database)."""
    tz = world._zone(zone) or timezone.utc
    return datetime.fromtimestamp(float(ts), tz).date()


def change_pct(price: float | None, prev: float | None) -> float | None:
    """In percent: 1.25 = +1.25 %. None without a previous close."""
    if price is None or not prev or prev <= 0:
        return None
    return round((float(price) / float(prev) - 1.0) * 100.0, 4)


def parse_spark(payload: dict) -> dict[str, dict]:
    """Yahoo's spark answer -> {code: quote}. A quote: ``price`` (the last 5-minute close that has
    a value), ``ts`` (its time), ``prev_close`` (the previous session's close), ``high`` / ``low``
    (of the day's closes), ``start`` / ``end`` (the trading period of that day) and ``points``
    (time, close). A code the source does not know, or without a single close, is not in it."""
    out: dict[str, dict] = {}
    for code, body in (payload or {}).items():
        if not isinstance(body, dict):
            continue
        points = [(int(t), float(c)) for t, c in zip(body.get("timestamp") or [], body.get("close") or []) if c is not None]
        if not points:
            continue
        prev = body.get("chartPreviousClose")
        prev = body.get("previousClose") if prev is None else prev
        closes = [c for _, c in points]
        out[str(body.get("symbol") or code)] = {
            "price": points[-1][1], "ts": points[-1][0], "prev_close": float(prev) if prev else None,
            "high": max(closes), "low": min(closes), "start": body.get("start"), "end": body.get("end"), "points": points}
    return out


def session(now: float, start: float | None, end: float | None, newest: float | None) -> str:
    """"open" when the exchange is in the trading period the source reports and bars of that
    period have arrived; "closed" otherwise (after the close, a weekend, a holiday: on those the
    period is an older day's, or today's has no bar)."""
    if not start or not end or newest is None:
        return "closed"
    return "open" if float(start) <= now < float(end) and float(newest) >= float(start) else "closed"


def stock_rows(market: str, quotes: dict[str, dict], now: float) -> tuple[list[dict], dict]:
    """The rows of a stock market from its quotes ({symbol: quote}), and what the run says about
    them. The session day is the newest day any symbol has a bar of; a symbol whose newest bar is
    from an earlier day is left out (``stale``). Pure."""
    zone = ZONES.get(market)
    days = {s: local_day(q["ts"], zone) for s, q in quotes.items()}
    if not days:
        return [], {"n": 0, "stale": 0}
    day = max(days.values())
    kept = {s: q for s, q in quotes.items() if days[s] == day}
    fetched = istanbul(now)
    rows = [{"symbol": s, "market": market, "price": q["price"], "prev_close": q["prev_close"],
             "change_pct": change_pct(q["price"], q["prev_close"]), "day_high": q["high"], "day_low": q["low"], "volume": None,
             "bar_time": istanbul(q["ts"]), "fetched_at": fetched} for s, q in sorted(kept.items())]
    newest = max(q["ts"] for q in kept.values())
    periods = Counter((q["start"], q["end"]) for q in kept.values() if q.get("start") and q.get("end"))
    start, end = periods.most_common(1)[0][0] if periods else (None, None)
    state = session(now, start, end, newest)
    info = {"as_of": str(istanbul(newest)), "day": str(day), "session": state, "delay_min": DELAY_MIN[market], "n": len(rows),
            "stale": len(quotes) - len(kept)}
    if state == "open":
        info["lag_min"] = max(0, int((now - newest) // 60))      # how old the newest 5-minute bar was when fetched
    return rows, info


def gram(ounce: dict, rate: dict) -> dict:
    """A gram price in TL from an ounce quote in USD and the USD/TRY quote: ounce x rate / 31.1035.
    The previous close is the previous ounce close at the *previous* rate, so the change carries
    the currency's move too (at today's rate it would show the metal's move alone). High and low
    are those of the product over the day, each side holding its last value between its bars; the
    time is the newer of the two."""
    prev = ounce["prev_close"] * rate["prev_close"] / OZ_TO_GRAM if ounce.get("prev_close") and rate.get("prev_close") else None
    events = sorted([(t, 0, c) for t, c in ounce.get("points") or []] + [(t, 1, c) for t, c in rate.get("points") or []])
    last: list[float | None] = [None, None]
    values = []
    for _, side, close in events:
        last[side] = close
        if last[0] is not None and last[1] is not None:
            values.append(last[0] * last[1] / OZ_TO_GRAM)
    price = ounce["price"] * rate["price"] / OZ_TO_GRAM
    values.append(price)
    return {"price": price, "prev_close": prev, "ts": max(ounce["ts"], rate["ts"]), "high": max(values), "low": min(values),
            "start": None, "end": None, "points": []}


def instrument_rows(quotes: dict[str, dict], now: float, prev: dict[str, float] | None = None) -> tuple[list[dict], dict]:
    """The rows of the instruments from the quotes of the sourced ones ({symbol: quote}); the gram
    prices are derived. Every instrument keeps its own time: they trade at different hours, so
    none is left out for being older than another. ``prev``: previous closes that replace the
    source's ({symbol: close}, ``stored_prev``). Pure."""
    quotes = {s: (q | {"prev_close": prev[s]} if prev and s in prev else q) for s, q in quotes.items()}
    for sym, spec in INSTRUMENTS.items():
        if "derived" in spec:
            oz, fx = spec["derived"]
            if oz in quotes and fx in quotes:
                quotes[sym] = gram(quotes[oz], quotes[fx])
    fetched = istanbul(now)
    rows = [{"symbol": s, "market": "instrument", "price": q["price"], "prev_close": q["prev_close"],
             "change_pct": change_pct(q["price"], q["prev_close"]), "day_high": q["high"], "day_low": q["low"], "volume": None,
             "bar_time": istanbul(q["ts"]), "fetched_at": fetched} for s, q in quotes.items() if s in INSTRUMENTS]
    if not rows:
        return [], {"n": 0}
    newest = max(q["ts"] for s, q in quotes.items() if s in INSTRUMENTS)
    return rows, {"as_of": str(istanbul(newest)), "day": str(istanbul(newest).date()),
                  "session": "open" if now - newest <= FRESH_S else "closed", "delay_min": DELAY_MIN["instrument"], "n": len(rows)}


def crypto_rows(tickers: list, pairs: set[str], now: float) -> tuple[list[dict], dict]:
    """The rows of the pairs the app carries from Binance's 24-hour ticker (every pair of the
    exchange). All numbers are of the last 24 hours: ``prev_close`` the price 24 hours before.
    A pair without a trade in that time, or whose last trade is older than ``STALE_S`` (the
    exchange keeps a halted pair's frozen numbers in the ticker), is left out. Pure."""
    fetched = istanbul(now)
    rows, newest = [], 0
    for t in tickers or []:
        if not isinstance(t, dict) or t.get("symbol") not in pairs:
            continue
        try:
            price, before = float(t["lastPrice"]), float(t["openPrice"])
            high, low, value, at = float(t["highPrice"]), float(t["lowPrice"]), float(t["quoteVolume"]), int(t["closeTime"]) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        if price <= 0 or not int(t.get("count") or 0) or now - at > STALE_S:
            continue
        newest = max(newest, at)
        rows.append({"symbol": t["symbol"], "market": "crypto", "price": price, "prev_close": before or None,
                     "change_pct": change_pct(price, before), "day_high": high, "day_low": low, "volume": value,
                     "bar_time": istanbul(at), "fetched_at": fetched})
    if not rows:
        return [], {"n": 0}
    rows.sort(key=lambda r: r["symbol"])
    return rows, {"as_of": str(istanbul(newest)), "day": str(datetime.fromtimestamp(newest, timezone.utc).date()),
                  "session": "open", "delay_min": DELAY_MIN["crypto"], "n": len(rows)}


def pick_prev(symbol: str, source: float | None, stored: tuple[date, float] | None, last_session: date | None) -> float | None:
    """The previous close to measure a day's change from: the stored daily close when it is of the
    newest session before the quote's day (``last_session``, from the stocks' daily rows), else the
    source's (a stored day that is behind would be worse than the source). Pure."""
    if not stored or not stored[1] or last_session is None or stored[0] < last_session:
        return source
    if source and abs(source / stored[1] - 1) > PREV_GAP:
        log.info("live: %s previous close %.4f at the source, %.4f stored for %s: the stored one is used", symbol, source, stored[1], stored[0])
    return stored[1]


def stored_prev(conn, quotes: dict[str, dict]) -> dict[str, float]:
    """{symbol: previous close} for the ``DB_PREV`` instruments among ``quotes``, from
    ``market_daily``: each a short range of the (symbol, trade_date) key, the stocks' newest
    session before that day a range of the (source, trade_date) index per BIST source."""
    out: dict[str, float] = {}
    with conn.cursor() as cur:
        for sym, zone in DB_PREV.items():
            q = quotes.get(sym)
            if not q:
                continue
            day = local_day(q["ts"], zone)
            cur.execute("SELECT trade_date, close FROM market_daily WHERE symbol = %s AND trade_date < %s ORDER BY trade_date DESC LIMIT 1", (sym, day))
            row = cur.fetchone()
            sessions = []
            for source in world.bist_sources(conn):
                cur.execute("SELECT MAX(trade_date) FROM market_daily WHERE source = %s AND trade_date < %s", (source, day))
                sessions += [r[0] for r in cur.fetchall() if r[0] is not None]
            stored = (row[0], float(row[1])) if row and row[1] is not None else None
            picked = pick_prev(sym, q.get("prev_close"), stored, max(sessions) if sessions else None)
            if picked is not None:
                out[sym] = picked
    return out


def yahoo_codes(market: str, symbols: list[str]) -> dict[str, str]:
    """{the source's code: our symbol} for a stock market's symbols."""
    if market == "bist":
        return {f"{s}.IS": s for s in symbols}
    return {world.US_INDEX[s][0] if s in world.US_INDEX else US_YAHOO.get(s, s): s for s in symbols}


# --------------------------------------------------------------------------- the serving database
def ensure_tables(conn) -> None:
    """Makes ``market_live`` (and ``app_settings``) where a database does not have them yet. Asked
    with a read first: a CREATE statement every few minutes is not something to send a shared database."""
    for table, ddl in ((TABLE, DDL), ("app_settings", SETTINGS_DDL)):
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT 1 FROM `{table}` LIMIT 1")
                cur.fetchall()
        except pymysql.err.ProgrammingError as exc:
            if not exc.args or exc.args[0] != 1146:
                raise
            with conn.cursor() as cur:
                cur.execute(ddl)
    conn.commit()


def universe(conn, market: str) -> list[str]:
    """The symbols of a market the serving database has daily bars for in the last days before
    its newest one. Borsa İstanbul = every source that is not another market's (Markets::BIST_ROWS);
    each read is a range of the (source, trade_date) index. The US market brings its index along."""
    sources = world.bist_sources(conn) if market == "bist" else [market]
    last: dict[str, date] = {}
    with conn.cursor() as cur:
        for source in sources:
            cur.execute("SELECT MAX(trade_date) FROM market_daily WHERE source = %s", (source,))
            newest = cur.fetchone()[0]
            if newest is not None:
                last[source] = newest
        if not last:
            return []
        since = max(last.values()) - timedelta(days=UNIVERSE_DAYS)
        symbols: set[str] = set()
        for source, newest in last.items():
            if newest >= since:
                cur.execute("SELECT DISTINCT symbol FROM market_daily WHERE source = %s AND trade_date >= %s", (source, since))
                symbols |= {str(r[0]) for r in cur.fetchall()}
    if market == "us" and symbols:
        symbols |= set(world.US_INDEX)
    return sorted(symbols)


def write(conn, market: str, rows: list[dict], info: dict, now: float) -> int:
    """One transaction: the market's rows written over, rows nothing has written for a week
    removed (crypto: every pair this run did not write, since the ticker answers for every pair at
    once: a pair missing from it, or left out as stale, is not trading), and the market's entry of ``app_settings.live_prices`` (the other markets' entries
    are kept: the row is locked while it is read and written, two markets may run side by side)."""
    n = mysql_sink.upsert(conn, TABLE, pd.DataFrame(rows, columns=COLS), COLS)
    with conn.cursor() as cur:
        keep = istanbul(now) if market == "crypto" else istanbul(now) - timedelta(days=KEEP_DAYS)
        cur.execute(f"DELETE FROM `{TABLE}` WHERE market = %s AND fetched_at < %s", (market, keep))
        cur.execute("INSERT IGNORE INTO app_settings (k, v) VALUES (%s, '{}')", (SETTINGS_KEY,))
        cur.execute("SELECT v FROM app_settings WHERE k = %s FOR UPDATE", (SETTINGS_KEY,))
        row = cur.fetchone()
        try:
            state = json.loads(row[0]) if row else {}
        except (TypeError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state[market] = {k: info[k] for k in ("as_of", "day", "session", "delay_min", "n", "lag_min") if k in info}
        cur.execute("UPDATE app_settings SET v = %s WHERE k = %s", (json.dumps(state, separators=(",", ":")), SETTINGS_KEY))
    conn.commit()
    return n


# --------------------------------------------------------------------------- fetching
def fetch_spark(http: world.Http, codes: list[str]) -> tuple[dict[str, dict], dict]:
    """The quotes of these codes, ``SPARK_BATCH`` a request, and how the asking went. A "slow down"
    answer ends it: what had arrived is returned with ``stopped`` set, and the caller asks this
    source for nothing more. Three requests failing in a row end it too (the source is not there)."""
    quotes: dict[str, dict] = {}
    stats: dict = {"calls": 0, "failed_calls": 0}
    failed_in_a_row = 0
    for i in range(0, len(codes), SPARK_BATCH):
        chunk = codes[i:i + SPARK_BATCH]
        url = f"{SPARK}?symbols={urllib.parse.quote(','.join(chunk), safe=',')}&range=1d&interval=5m"
        stats["calls"] += 1
        try:
            quotes |= parse_spark(json.loads(http.get(url, timeout=20.0, tries=2)))
            failed_in_a_row = 0
        except world.RateLimited as exc:
            stats["stopped"] = str(exc)
            break
        except (urllib.error.HTTPError, RuntimeError, ValueError) as exc:
            stats["failed_calls"] += 1
            failed_in_a_row += 1
            log.warning("live: a request for %d symbols failed: %s", len(chunk), str(exc)[:160])
            if failed_in_a_row >= 3:
                stats["stopped"] = "three requests in a row failed"
                break
    return quotes, stats


def fetch(conn, market: str, yahoo: world.Http, binance: world.Http, now: float | None = None) -> tuple[list[dict], dict]:
    """A market's rows and what the run says about them (``n`` = 0: the source gave nothing)."""
    now = time.time() if now is None else now
    if market == "crypto":
        pairs = set(universe(conn, market))
        if not pairs:
            return [], {"n": 0, "asked": 0, "note": "the serving database has no crypto bars"}
        rows, info = crypto_rows(json.loads(binance.get(TICKER, timeout=20.0, tries=2)), pairs, now)
        return rows, info | {"asked": len(pairs), "calls": 1}
    if market == "instrument":
        codes = {spec["yahoo"]: sym for sym, spec in INSTRUMENTS.items() if "yahoo" in spec}
        quotes, stats = fetch_spark(yahoo, list(codes))
        mine = {codes[c]: q for c, q in quotes.items() if c in codes}
        try:
            prev = stored_prev(conn, mine)
        except Exception as exc:  # noqa: BLE001 - the source's previous close is still there
            mysql_sink.quiet_rollback(conn)
            log.warning("live: stored previous closes were not read: %s", str(exc)[:160])
            prev = {}
        rows, info = instrument_rows(mine, now, prev)
        return rows, info | stats | {"asked": len(codes)}
    symbols = universe(conn, market)
    if not symbols:
        return [], {"n": 0, "asked": 0, "note": f"the serving database has no {market} bars"}
    codes = yahoo_codes(market, symbols)
    quotes, stats = fetch_spark(yahoo, list(codes))
    rows, info = stock_rows(market, {codes[c]: q for c, q in quotes.items() if c in codes}, now)
    return rows, info | stats | {"asked": len(codes)}


def run(settings: Settings | None = None, markets: tuple[str, ...] = MARKETS, dry_run: bool = False) -> dict:
    """CLI entry point: each market's latest quotes into ``market_live``. Safe to repeat; a market
    whose source gave nothing writes nothing. ``ok`` false when a source said to slow down or a
    market failed (the others are still done). The answer is one small object for a log line."""
    settings = settings or get_settings()
    yahoo = world.Http(settings.world_user_agent, world.YAHOO_INTERVAL_S)
    binance = world.Http(settings.world_user_agent, world.BINANCE_INTERVAL_S)
    out: dict = {"ok": True, "at": str(istanbul(time.time())), "markets": {}}
    if dry_run:
        out["dry_run"] = True
    limited = False
    conn = mysql_sink.open_connection(settings)
    try:
        if not dry_run:
            ensure_tables(conn)
        for market in markets:
            if limited and market in YAHOO_MARKETS:
                out["markets"][market] = {"skipped": "the source said to slow down earlier in this run"}
                continue
            started = time.monotonic()
            try:
                now = time.time()
                rows, info = fetch(conn, market, yahoo, binance, now)
                conn.commit()                  # ends the reads' snapshot before the write
                if rows and not dry_run:
                    write(conn, market, rows, info, now)
                if dry_run and rows:
                    info["sample"] = [{k: (str(v) if isinstance(v, datetime) else v) for k, v in r.items()} for r in rows[:3]]
            except world.RateLimited as exc:
                info = {"n": 0, "stopped": str(exc)}
            except Exception as exc:  # noqa: BLE001 - the other markets are still done
                mysql_sink.quiet_rollback(conn)        # on a dropped connection the rollback fails too: the first error is the one to report
                log.exception("live %s failed", market)
                info = {"n": 0, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
                if getattr(conn, "open", True) is False and market != markets[-1]:      # the server dropped it: the markets left get a new one
                    try:
                        conn = mysql_sink.open_connection(settings)
                    except Exception as again:  # noqa: BLE001 - they will say so themselves
                        log.warning("live: the connection was lost and did not open again: %s", str(again)[:120])
            if "stopped" in info or "error" in info:
                out["ok"] = False
                limited = limited or ("stopped" in info and market in YAHOO_MARKETS)
            info["seconds"] = round(time.monotonic() - started, 1)
            out["markets"][market] = info
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - a connection that is gone already
            pass
    return out
