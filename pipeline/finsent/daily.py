"""Finished daily bars, written straight into the serving database: ``finsent daily-prices``.

The evening DAG on the owner's machine makes a day's bars and then pushes whole months to the
always-on copy's database (``cloud.py``); when that machine is off the copy's prices stand still.
This module is the other way in: a small always-on host keeps the price rows of the serving
database it is pointed at (``MYSQL_*``: the cloud database itself, over TLS) up to date by adding
and correcting rows, never by replacing a part, and never runs ``cloud-push``.

    finsent daily-prices --market bist          # after the session: about 18:40 Istanbul
    finsent daily-prices --market us            # after New York's close
    finsent daily-prices --market crypto        # after the UTC day ends (03:00 Istanbul)
    finsent daily-prices --market instrument    # metals and rates: once their sessions have closed
    finsent daily-prices --market all [--no-mark]

``market_daily`` holds finished days only, here as everywhere: a session that has not closed is
not in what the sources are asked for (the latest price in between is ``live.py``).

bist        the local stores stay the source of truth for a day's row and its indicators (the
            history file and the updates store, ``market_refresh``): new sessions are added to
            the updates store, then every full day of the last weeks that the serving database
            lacks, or holds fewer rows of than the stores do, is written to it. So a day another
            writer's month-sized push removed comes back with the next run. A symbol whose
            request failed is asked again by the next run from the day it lacks, and the run
            that could not fetch it is not "ok" (``failed`` in its answer). A symbol for which
            the refresh recorded a split or bonus issue (``adjustments``) gets its whole history
            written over, on today's scale, and its patterns from the ex-date found again
            (``rewrite_adjusted``).
instrument  ``instruments.refresh``: new days and a short tail; a new instrument's whole history.
crypto, us  ``world.update_*`` into the local store, then ``world.load_serving_db`` in its
            add-only form.

A run that added a day ends by leaving a new data version (``cloud.mark_changed``), so the copy
computes its kept answers again; the warm-up is the caller's to ask for (``finsent cloud-warm``).
A "slow down" answer (HTTP 418 / 429) ends that source's markets for the run: nothing is retried.
Only prices travel this way: disclosures, signals, custody, funds and the models still come
from the full pipeline.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from . import adjustments, market, market_refresh, mysql_sink, patterns, world
from .config import Settings, get_settings
from .dedup import dedup_market

log = logging.getLogger(__name__)

MARKETS = ("bist", "instrument", "crypto", "us")
YAHOO_MARKETS = ("bist", "instrument", "us")       # one source: when it says "slow down", none of them goes on
HEAL_DAYS = 45                    # how far back a day the serving database lacks is still looked for (calendar days)
FULL_DAY = 0.5                    # a local day with at least this share of a typical day's rows is a whole session
KAP_DAYS = 30                     # codes seen in disclosures this recently may be new listings
WHOLE_DAY = 0.9                   # crypto / US: a newest local day with this share of the day before's rows is whole
REWRITE_SYMBOLS = 20              # BIST symbols whose whole history is written again in one run, after a split (a few thousand rows each)
PATTERN_DAYS = 400                # calendar days of bars before an ex_date that the patterns after it are detected on


# --------------------------------------------------------------------------- pure pieces (tested)
def days_to_load(local: dict[date, int], serving: dict[date, int]) -> list[date]:
    """The days to write: whole sessions of the local stores (``FULL_DAY`` of a typical day's rows:
    a thin day is a download that did not finish) of which the serving database holds fewer rows
    than the stores do, none at all included. {day: rows} on both sides."""
    if not local:
        return []
    typical = sorted(local.values())[len(local) // 2]
    return sorted(d for d, n in local.items() if n >= FULL_DAY * typical and serving.get(d, 0) < n)


# --------------------------------------------------------------------------- reading both sides
def local_days(settings: Settings, since: date) -> dict[date, int]:
    """{day: rows} of the local BIST stores from ``since`` on (the updates store, and the history file where the window reaches it)."""
    hist_end = market_refresh.history_last_date(settings)
    # as market.load_auto reads them: the history up to its last day, the updates after it
    stores = [(market_refresh.updates_path(settings), lambda d: not hist_end or d > hist_end)]
    if hist_end and since <= hist_end:
        stores.append((settings.market_sqlite_path, lambda d: d <= hist_end))
    out: dict[date, int] = {}
    for path, mine in stores:
        try:
            with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
                rows = conn.execute("SELECT substr(date, 1, 10), COUNT(*) FROM model_data WHERE date >= ? GROUP BY 1", (since.isoformat(),)).fetchall()
        except sqlite3.Error:                  # no updates store yet
            continue
        out |= {day: int(n) for day, n in ((date.fromisoformat(d), n) for d, n in rows) if mine(day)}
    return out


def serving_days(conn, since: date) -> dict[date, int]:
    """{day: rows of Borsa İstanbul stocks} in the serving database from ``since`` on: a range of
    the (source, trade_date) index per BIST source, never a count over the table."""
    out: dict[date, int] = {}
    with conn.cursor() as cur:
        for source in world.bist_sources(conn):
            cur.execute("SELECT trade_date, COUNT(*) FROM market_daily WHERE source = %s AND trade_date >= %s GROUP BY trade_date", (source, since))
            for d, n in cur.fetchall():
                out[d] = out.get(d, 0) + int(n)
    return out


def kap_codes(conn, today: date) -> set[str]:
    """Codes that filed a disclosure lately: among them the stocks that began trading after the history was made."""
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT symbol FROM disclosures WHERE published_at >= %s", (today - timedelta(days=KAP_DAYS),))
        return {str(r[0]) for r in cur.fetchall()}


def rewrite_symbols(settings: Settings, conn, since: dict[str, date], today: date,
                    done: Callable[[str], None] | None = None) -> dict:
    """Symbols whose stored rows changed after they were written to the serving database (a split
    or a bonus issue recorded, a repair): every row of their history written over the old one, on
    today's scale, and their patterns from ``since[symbol]`` on detected again (the old ones were
    found on the jump: "rsi_oversold", "bollinger_breakout_down" on a 1:13 bonus issue). Writing
    over, not replacing: this host is not the only writer; only these symbols' patterns rows from
    that day are removed first, because a pattern no longer found has no row to be written over.

    Each symbol is a transaction of its own (its rows, then its patterns, committed): the cloud
    database bounds a transaction's size, and a hundred whole histories in one (a repair) would go
    over it and roll back everything. ``done(symbol)`` is called after each commit, so a run that
    fails half-way leaves only the symbols it had not reached to the next one."""
    symbols = sorted(since)
    frame = market.load_auto(settings, date(1990, 1, 1), today, symbols)
    frame, _ = dedup_market(frame)
    rows = found = 0
    for sym, bars in frame.groupby("symbol", sort=True):
        if sym not in since:
            continue
        rows += mysql_sink.upsert(conn, "market_daily", bars, mysql_sink.MARKET_COLS, batch=2000)
        pats = patterns.detect_patterns(bars[bars["trade_date"] >= since[sym] - timedelta(days=PATTERN_DAYS)], only_from=since[sym])
        with conn.cursor() as cur:
            cur.execute("DELETE FROM patterns WHERE symbol = %s AND trade_date >= %s", (sym, since[sym]))
        found += mysql_sink.upsert(conn, "patterns", pats, mysql_sink.PATTERN_COLS)
        conn.commit()
        if done:
            done(sym)
    for sym in sorted(set(symbols) - set(frame["symbol"])):      # no rows left to write (every bar a filler): nothing more is due
        if done:
            done(sym)
    log.warning("daily bist: the history of %s was written again (%d rows, %d patterns)", ", ".join(symbols), rows, found)
    return {"symbols": symbols, "rows": rows, "patterns": found}


def rewrite_adjusted(settings: Settings, conn, today: date) -> dict:
    """The symbols with a split or bonus issue the serving database has not seen yet
    (``adjustments.pending``), at most ``REWRITE_SYMBOLS`` a run (the rest are still due for the
    next one): ``rewrite_symbols`` from their ex_date, each marked pushed once it is committed."""
    path = market_refresh.updates_path(settings)
    due = adjustments.pending(path)
    if not due:
        return {}
    symbols = sorted(due)[:REWRITE_SYMBOLS]
    out = rewrite_symbols(settings, conn, {s: due[s] for s in symbols}, today, done=lambda s: adjustments.mark_pushed(path, [s]))
    return out | {"left": len(due) - len(symbols)}


# --------------------------------------------------------------------------- the markets
def bist(settings: Settings, now: datetime | None = None, http: world.Http | None = None) -> dict:
    """Borsa İstanbul: new finished sessions into the updates store, then the days the serving
    database lacks or holds incompletely. Safe to run at any hour and to repeat."""
    today = (now or datetime.now()).date()
    since = today - timedelta(days=HEAL_DAYS)
    with mysql_sink.connect(settings) as conn:
        try:
            extra = kap_codes(conn, today)
        except Exception as exc:  # noqa: BLE001 - new listings are an extra
            log.warning("daily bist: recent KAP codes were not read: %s", exc)
            extra = set()
    refreshed = market_refresh.refresh(settings, extra_symbols=extra, http=http, now=now)
    out: dict = {"refresh": {k: v for k, v in refreshed.items() if k != "missing_symbols"}, "failed": int(refreshed.get("failed") or 0)}
    local = local_days(settings, since)
    with mysql_sink.connect(settings) as conn:
        have = serving_days(conn, since)
        days = days_to_load(local, have)
        out |= {"days": [str(d) for d in days], "rows": 0, "new_days": sum(1 for d in days if not have.get(d)),
                "last_local_day": str(max(local)) if local else None}
        if days:
            frame = market.load_auto(settings, days[0], days[-1])
            frame, _ = dedup_market(frame[frame["trade_date"].isin(set(days))])
            out["rows"] = mysql_sink.upsert(conn, "market_daily", frame, mysql_sink.MARKET_COLS, batch=5000)
            conn.commit()
        # the day's rows are committed above: a failed rewrite does not make the day's load a
        # failure; the symbols it did not reach stay pending and the next run takes them
        try:
            rewritten = rewrite_adjusted(settings, conn, today)
        except Exception as exc:  # noqa: BLE001
            mysql_sink.quiet_rollback(conn)
            log.warning("daily bist: rewriting the adjusted histories stopped: %s", exc)
            rewritten = {"error": str(exc)[:300]}
        if rewritten:
            out["rewritten"] = rewritten
    out["changed"] = out["rows"] > 0 or bool(rewritten.get("rows"))
    return out


def instrument(settings: Settings, now: datetime | None = None, http: world.Http | None = None) -> dict:
    from . import instruments

    with mysql_sink.connect(settings) as conn:
        out = instruments.refresh(settings, conn, http=http, now=now)
    out["changed"] = out["new_rows"] > 0
    return out


def nothing_new(settings: Settings, which: str, now: datetime | None = None) -> bool:
    """Whether the local store already holds a market's last finished day, found out without a
    request: an update asks the source about every symbol (hundreds of requests), which a second
    run of the day, a weekend or a holiday does not need. Crypto: the store's newest whole day is
    yesterday (UTC). US: it is the newest New York session that has ended (``world.last_us_session``:
    the exchange's calendar, holidays included). A newest day that only a part of the symbols have
    (a run that was stopped) is not whole: the update runs.

    The US answer used to be the index's own bars at the source: one request, but a reply in which
    the newest close was not filled in yet (or any failed request) read as "no new session", and
    the day was skipped without a word (16 Dec 2026). A calendar cannot be wrong that way; on an
    unforeseen closing the update runs and finds nothing, which costs one needless update."""
    if not world.db_path(settings).exists():
        return False
    with world.connect(settings, readonly=True) as conn:
        days = conn.execute("SELECT date, COUNT(*) FROM bar WHERE market = ? GROUP BY date ORDER BY date DESC LIMIT 2", (which,)).fetchall()
    if len(days) < 2 or days[0][1] < WHOLE_DAY * days[1][1]:
        return False
    last = date.fromisoformat(days[0][0])
    now = now or datetime.now(timezone.utc)
    if which == "crypto":
        return last >= now.astimezone(timezone.utc).date() - timedelta(days=1)
    return last >= world.last_us_session(now)


def world_market(settings: Settings, which: str, now: datetime | None = None) -> dict:
    """Crypto or US: new bars into the local store (built from nothing on a first run: minutes),
    then the serving rows, adding only. The serving rows are looked at even when the source had
    nothing new: a day another writer removed is written again."""
    out: dict = {}
    rewritten: set[str] = set()
    if nothing_new(settings, which, now):
        out["update"] = {"skipped": "the local store holds the last finished day"}
        log.info("daily %s: no update: the local store holds the last finished day", which)
    else:
        update = world.update_crypto if which == "crypto" else world.update_us
        res = update(settings)
        rewritten = set(res.pop("rewritten", []))
        out["update"] = res
        if res.get("aborted"):                 # the source said "slow down": a day held by a part of the symbols is not shown
            raise world.RateLimited(f"{which}: the source said to slow down; the serving rows were left as they are")
        if which == "crypto":
            try:
                older = world.update_prehistory(settings)       # a no-op once the older days are in
                rewritten |= set(older.pop("rewritten", []))
            except Exception as exc:  # noqa: BLE001 - older days are an extra
                log.warning("daily crypto: prehistory failed: %s", exc)
    with mysql_sink.connect(settings) as conn:
        out["serving"] = world.load_serving_db(settings, (which,), rewrite=rewritten, conn=conn, prune=False)
    serving = out["serving"].get(which) or {}
    out["changed"] = bool(serving.get("new_rows"))
    return out


def run(settings: Settings | None = None, markets: tuple[str, ...] = MARKETS, mark: bool = True) -> dict:
    """CLI entry point. One market failing does not stop the others; ``ok`` false when any did
    not finish, or when some Borsa İstanbul symbols could not be fetched (they are asked again by
    the next run). After a run that added a day the data version changes, unless ``mark`` is false."""
    settings = settings or get_settings()
    out: dict = {"ok": True}
    limited = False
    for which in markets:
        if limited and which in YAHOO_MARKETS:
            out[which] = {"skipped": "the source said to slow down earlier in this run"}
            out["ok"] = False
            continue
        try:
            if which == "bist":
                out[which] = bist(settings)
                if out[which]["failed"]:       # the rest of the day is written; these symbols lack it until the next run asks them again
                    out["ok"] = False
            elif which == "instrument":
                out[which] = instrument(settings)
            else:
                out[which] = world_market(settings, which)
        except world.RateLimited as exc:
            limited = limited or which in YAHOO_MARKETS
            out[which] = {"stopped": str(exc)[:200]}
            out["ok"] = False
            log.error("daily %s: %s; stopping", which, exc)
        except Exception as exc:  # noqa: BLE001 - the other markets still get their day
            out[which] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            out["ok"] = False
            log.exception("daily %s failed", which)
    out["changed"] = any(isinstance(v, dict) and v.get("changed") for v in out.values())
    if out["changed"] and mark:
        from . import cloud

        # finished=False: the mark of a push in progress is another machine's to remove
        with mysql_sink.connect(settings) as conn:
            out["data_version"] = cloud.mark_changed(conn, finished=False)
    return out
