"""The jobs of a small always-on host: the writer of everything the app shows, on a machine
without Airflow, Docker or an object store (``scripts/server/finsent-job.sh``).

The owner's desktop used to make a day's data in one evening run and push whole parts to the
always-on copy's database; when it was off the copy stood still. This host is the other way in
(see ``daily.py`` and ``live.py`` for prices): it writes straight into the serving database it is
pointed at (``MYSQL_*``: the cloud database itself, over TLS), adding and correcting rows, and
never runs ``cloud-push``. It leaves its name in that database as the writer (``claim_writer``),
and a push from any other machine is refused while that mark is fresh (``cloud.other_writer``).
The lake is a folder (``FINSENT_LAKE_DIR``, ``storage.py``).

    finsent kap-now                     # today's KAP list -> what is new -> Grok score -> serving DB
    finsent kap-day --day 2026-12-04    # the complete pass of a day (texts, patterns, a week reloaded)
    finsent kap-day --start 2026-11-30 --end 2026-12-04    # missed days: one window, list only
    finsent social-now [--symbols A,B]  # what X says about the day's watchlist (10 stocks)
    finsent brief-now                   # the day's market brief (one call)
    finsent host evening | morning | bootstrap | status | check | <a job of scripts/server>

What runs when (the crontab is scripts/server/crontab.txt):

kap-now     every 15 minutes from 07:00 to midnight and once an hour in the night, on all seven
            days: the day's list (one request; the day before as well in the first look after
            midnight), what is new in it, its text, its Grok reading, the serving database. Only
            the new rows are written, and no data version is left: the app's pages read what is
            newer than their kept answers from /api/kap-live. That a version is owed is noted
            (``mark_pending``); the next job that leaves one anyway pays it.
evening     after the day's bars are in: the day's KAP pass (the notice texts too), the
            sessions of the last week that had no complete one (one window, list only, scored in
            bulk: yesterday is always among them, for what was published after its own pass),
            patterns for the days that lack them, the last days' disclosures loaded again (their
            price reaction fills in as the days pass, and a row another writer's month-sized push
            removed comes back), broker distribution, X (``host_social.evening``), the brief;
            then ONE new data version, for this run and for everything that waited for one, and,
            when the target is the cloud database, the warm-up. The KAP lock goes back as soon
            as the KAP pass is done (``release_lock``), so kap-now is not held up by X and the brief.
morning     custody for the previous session (its file is published late in the evening), broker
            distribution once more; when something was written or waited, ONE new data version
            and, when the target is the cloud database, the warm-up.
bootstrap   once on a new target: the target must already hold data; the tables schema.sql has
            and the database lacks are created (``ensure_schema``); the lake's dedup index and
            the last month of disclosures are written from the target, so that nothing already
            there is fetched or scored again; the local store of crypto and US bars is built
            when missing; and this host's name is left as the database's writer.
research, research-weekly, gold, funds-returns, funds-reports, financials, viop, x-now, follow, watch
            each lives in a module of its own (``MODULE_JOBS``; one function ``(settings, now)``
            that answers with a flat result) and is imported when it is started, so one that is
            missing or broken fails alone. Before the watch module looks at the data, the watch
            job renews the writer mark and creates new tables (``housekeeping``).

The data version. Each new version makes the copy compute its kept answers again, which the cloud
database counts against the month's request units, so only five jobs leave one: daily-bist (a
stored session is shown at once), evening, daily-world, morning, and viop when it wrote a new
session (its bulletin appears at 20:00, after the evening's version). Every other job that writes
rows people see calls ``mark_pending`` after its rows are committed; the next of those leaves one
version for all of them (``announce``) and warms the copy.

Time. This machine's clock is not exact (131 s fast when this was written; ``timecheck`` measures
it from the answers a job receives anyway and says so in the job's result when it is off by more
than half a minute). No rule here hinges on less than five minutes: the hours of the crontab keep
that distance from every "is it finished yet" threshold, nothing that asks for today's date starts
within five minutes of midnight, and a job waits for the job that feeds it (AFTER in the wrapper)
instead of trusting the minutes between their hours.

Whether a day is a trading day is asked of the data where it can be: the bars in the local
stores for a past day, the delayed quotes (``live.py``) for today; the holiday list only when
neither can say yet. What stays on the owner's machine: the lakehouse and its experiment
tracking, and following a strategy's signals (it needs the strategy runner).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from . import jobs, mysql_sink, quality
from .config import Settings, get_settings
from .dedup import DEDUP_INDEX_KEY
from .storage import Lake

log = logging.getLogger(__name__)

JOBS = ("live-bist", "live-us", "live-crypto", "live-instrument", "daily-bist", "daily-world", "daily-instrument", "kap-now",
        "research", "evening", "follow", "bots", "funds-returns", "funds-reports", "financials", "viop", "x-now", "gold", "morning", "research-weekly",
        "watch", "bootstrap")
# The jobs that live in a module of their own: job -> (module, function). Each is one function
# (settings, now) -> a flat dict with "ok" and a few short facts. The module is imported when the
# job is started, so a job whose module is missing or broken fails alone (``run_job``).
MODULE_JOBS = {
    "research":        ("host_research", "nightly"),     # the direction forecast with its ranges, the model basket (predict only)
    "research-weekly": ("host_research", "weekly"),      # the weekly retrain and the studies
    "gold":            ("host_research", "gold"),        # the gold and silver forecast
    "funds-returns":   ("host_funds", "returns"),        # the funds' return table
    "funds-reports":   ("host_funds", "reports"),        # newly filed fund reports
    "financials":      ("host_financials", "run"),       # companies' newly filed financial statements (İş Yatırım, SEC)
    "viop":            ("host_viop", "run"),             # Borsa İstanbul futures and options: the evening bulletin
    "x-now":           ("host_social", "discover"),      # which stocks X talks about most (one call)
    "follow":          ("host_follow", "run"),           # the copy trades the portfolios that follow the model basket
    "bots":            ("host_bots", "run"),             # people's strategies trade their own Binance accounts (run here in a sandbox, traded by the copy)
    "watch":           ("host_watch", "run"),            # freshness and job results into app_settings; no outside request
}
STATE_KEY = "state/host.json"     # what this host remembers: the target it was primed for, the days with a complete pass, a pending mark
PENDING_PREFIX = "state/pending/" # one small object for each job that wrote rows and left no data version of its own (mark_pending)
SCHEMA_STATE_KEY = "state/schema.json"     # the schema.sql this host last compared the serving database with, and on which day
PRIME_DAYS = 30                   # the disclosures of this many days are written into the lake from the serving database
RELOAD_DAYS = 10                  # the evening pass loads this many days again (5 sessions of price reaction, and a long weekend)
FILL_DAYS = 7                     # how far back the evening pass looks for sessions that had no complete pass
LIVE_KNOWN = clock(10, 25)        # quotes fetched after this hour without a bar of today: no session today (the source is 15 minutes behind)
NEW_YORK = ZoneInfo("America/New_York")
# The quotes job runs in the session and once after the close (the closing price): the 16:30 run.
# It may start minutes late (it waits up to two for the source's lock, and the machine's clock is
# not exact), so the last minute it still counts is 16:40, not 16:31; the 16:45 run stays out.
US_OPEN, US_LAST = clock(9, 30), clock(16, 40)
KEEP_STATE_DAYS = 90


# --------------------------------------------------------------------------- pure pieces (tested)
def run_id(kind: str, now: datetime | None = None) -> str:
    """Fixed width: the lake finds a run's files by the string its id starts with."""
    return f"{kind[:3]:_<3}__{(now or datetime.now()):%Y%m%dT%H%M%S}"


def us_open(now: datetime) -> bool:
    """Whether New York is in its regular session, or just out of it (``now`` aware, any zone).
    Daylight saving is the zone database's business; a holiday is found by the quotes job itself."""
    ny = now.astimezone(NEW_YORK)
    return ny.weekday() < 5 and US_OPEN <= ny.time() <= US_LAST


def session_today(live_day: str | None, fetched: datetime | None, now: datetime) -> bool | None:
    """Whether Borsa İstanbul trades today, as the delayed quotes know it: True when bars of
    today have arrived, False when the quotes were fetched today well after the open and the
    newest bars are still an earlier day's, None when they cannot say yet (before the open, or
    the quotes job has not run)."""
    today = now.date()
    if live_day == today.isoformat():
        return True
    if fetched is not None and fetched.date() == today and fetched.time() >= LIVE_KNOWN:
        return False
    return None


def session_past(day: date, sessions: set[date]) -> bool | None:
    """Whether a past day was a session, as the stored bars know it: None when the stores do not reach it yet."""
    if day in sessions:
        return True
    return False if sessions and max(sessions) > day else None


def calendar_day(day: date) -> bool:
    return bool(quality.expected_trading_days(day, day))


def days_without_pass(sessions: set[date], complete: set[str], day: date, back: int) -> list[date]:
    """The sessions of the ``back`` days before ``day`` that had no complete KAP pass."""
    return sorted(d for d in sessions if day - timedelta(days=back) <= d < day and d.isoformat() not in complete)


def passes_done(sessions: set[date], first: date, day: date, today: date) -> set[str]:
    """The sessions from ``first`` to ``day`` that a pass run on ``today`` has finished for good:
    the ones that had ended by then. The pass on the evening of its own day does not finish it (a
    fifth of a day's disclosures are published after 19:00, when that pass has run): the day stays
    without a complete pass, and the next evening's look back asks its list once more. What is
    known already is skipped there, so only the late ones are scored."""
    return {d.isoformat() for d in sessions | {day} if first <= d <= day and d < today}


def patterns_to_send(local: dict[str, int], serving: dict[str, int]) -> list[str]:
    """The days whose patterns are written: those of which the serving database holds fewer rows than were detected."""
    return sorted(d for d, n in local.items() if serving.get(d, 0) < n)


def brief(value, limit: int = 160):
    """A result small enough for one log line: long texts cut, long lists counted, reports dropped."""
    if isinstance(value, dict):
        return {str(k): brief(v, limit) for k, v in value.items() if k not in ("dq_report", "missing_symbols", "ms", "sample")}
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        return [brief(v, limit) for v in items] if len(items) <= 12 else {"n": len(items), "first": brief(items[0], limit), "last": brief(items[-1], limit)}
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    if isinstance(value, (date, datetime)):
        return str(value)
    return value


# --------------------------------------------------------------------------- what this host remembers
def target_id(settings: Settings) -> str:
    """Which serving database this is, without saying where it is (a hash: the state file is not a secret, a host name may be)."""
    return hashlib.sha256(f"{settings.mysql_host}:{settings.mysql_port}/{settings.mysql_database}".encode()).hexdigest()[:12]


def load_state(lake: Lake) -> dict:
    state = lake.get_json(STATE_KEY, default=None) or {}
    state.setdefault("complete", {})
    return state


def save_state(lake: Lake, state: dict, today: date | None = None) -> None:
    oldest = ((today or date.today()) - timedelta(days=KEEP_STATE_DAYS)).isoformat()
    state["complete"] = {d: r for d, r in sorted(state.get("complete", {}).items()) if d >= oldest}
    lake.put_json(STATE_KEY, state)


class NotPrimed(RuntimeError):
    """The lake does not know this serving database: `finsent host bootstrap` first."""


def primed(settings: Settings, lake: Lake) -> dict:
    """The state, once the lake was primed from the serving database the settings name. Without
    that, every disclosure already there would count as new: fetched, scored and paid for again."""
    state = load_state(lake)
    if state.get("target") != target_id(settings) or lake.get_bytes(DEDUP_INDEX_KEY) is None:
        raise NotPrimed("the lake was not primed from this serving database: run `finsent host bootstrap` "
                        "(scripts/server/finsent-job.sh bootstrap) once, then this job")
    return state


# --------------------------------------------------------------------------- asking the data
def stored_sessions(settings: Settings, since: date) -> set[date]:
    """The days from ``since`` on of which the local stores hold a whole session's bars."""
    from . import daily

    try:
        return {d for d, n in daily.local_days(settings, since).items() if n >= settings.dq_min_symbols_per_day}
    except Exception as exc:  # noqa: BLE001 - no history file here: the calendar is asked instead
        log.warning("host: the local price stores were not read: %s", exc)
        return set()


def live_state(conn) -> tuple[str | None, datetime | None]:
    """(the trading day of the delayed BIST quotes, when they were last fetched), None where unknown."""
    from . import cloud, live

    day, fetched = None, None
    try:
        state = json.loads(cloud.setting(conn, live.SETTINGS_KEY) or "{}")
        day = (state.get("bist") or {}).get("day")
        with conn.cursor() as cur:
            cur.execute(f"SELECT MAX(fetched_at) FROM `{live.TABLE}` WHERE market = 'bist'")
            fetched = cur.fetchone()[0]
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - no quotes table yet: unknown
        mysql_sink.quiet_rollback(conn)
        log.info("host: the delayed quotes could not be asked: %s", str(exc)[:120])
    return day, fetched if isinstance(fetched, datetime) else None


def is_session(settings: Settings, day: date, now: datetime, conn=None) -> tuple[bool, str]:
    """Whether ``day`` is a Borsa İstanbul trading day, and who said so."""
    if day.weekday() >= 5:
        return False, "a weekend"
    known = session_past(day, stored_sessions(settings, day - timedelta(days=10)))
    if known is not None:
        return known, "the stored bars"
    if day == now.date() and conn is not None:
        known = session_today(*live_state(conn), now)
        if known is not None:
            return known, "the delayed quotes"
    return calendar_day(day), "the calendar"


def target_state(conn) -> dict:
    """What the serving database holds, each figure one index lookup (never a count over a table)."""
    from . import cloud, live, world

    out: dict = {}

    def one(sql: str, args: tuple = ()):
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                row = cur.fetchone()
            return row[0] if row else None
        except Exception as exc:  # noqa: BLE001 - a table that is not there yet
            mysql_sink.quiet_rollback(conn)
            log.info("host: %s: %s", sql[:60], str(exc)[:100])
            return None

    try:
        sources = world.serving_sources(conn)
    except Exception:  # noqa: BLE001
        mysql_sink.quiet_rollback(conn)
        sources = []
    newest = [d for d in (one("SELECT MAX(trade_date) FROM market_daily WHERE source = %s", (s,))
                          for s in sources if s not in ("instrument", *world.MARKETS)) if d]
    out["bist"] = max(newest) if newest else None
    if out["bist"]:
        out["bist_rows"] = sum(int(one("SELECT COUNT(*) FROM market_daily WHERE source = %s AND trade_date = %s", (s, out["bist"])) or 0)
                               for s in sources if s not in ("instrument", *world.MARKETS))
    for source in ("us", "crypto", "instrument"):
        out[source] = one("SELECT MAX(trade_date) FROM market_daily WHERE source = %s", (source,)) if source in sources else None
    out["disclosures"] = one("SELECT published_at FROM disclosures ORDER BY published_at DESC LIMIT 1")
    if out["disclosures"]:
        day = out["disclosures"].date() if isinstance(out["disclosures"], datetime) else out["disclosures"]
        out["disclosures_that_day"] = one("SELECT COUNT(*) FROM disclosures WHERE published_at >= %s AND published_at < %s + INTERVAL 1 DAY", (day, day))
    out["patterns"] = one("SELECT MAX(trade_date) FROM patterns")
    out["takas"] = one("SELECT MAX(trade_date) FROM takas_daily")
    out["akd"] = one("SELECT MAX(last_date) FROM akd_windows")
    out["social"] = one("SELECT MAX(as_of) FROM social_sentiment")
    out["brief"] = one("SELECT MAX(as_of) FROM market_briefs")
    try:
        out["data_version"] = cloud.setting(conn, cloud.VERSION_KEY)
        out["live"] = {m: {k: v.get(k) for k in ("as_of", "session", "n")} for m, v in json.loads(cloud.setting(conn, live.SETTINGS_KEY) or "{}").items()
                       if m in live.MARKETS and isinstance(v, dict)}
    except Exception:  # noqa: BLE001
        mysql_sink.quiet_rollback(conn)
    return out


# --------------------------------------------------------------------------- the data version
def mark_pending(where: Lake | Settings | None, reason: str, now: datetime | None = None) -> str:
    """Says that a data version is owed: what a job calls that wrote rows people see but leaves no
    version of its own (research, gold, funds-*, x-now, daily-instrument). Call it AFTER the rows
    are committed. The next of evening / morning / daily-world (and daily-bist, when it stored a
    day, and viop, when it wrote a new session) leaves ONE version for everything that waited and
    warms the copy: each version makes the copy compute its kept answers again, which costs request
    units, so a weekday has a handful.

    ``where``: the lake (or the settings to open it from; None = this process's settings).
    ``reason``: the job's name; it is shown in the result of the job that leaves the version.

    Each call is one small lake object of its own (``state/pending/…``): nothing is read and
    written back, so two jobs that finish in the same second cannot lose each other's mark, and
    the job that leaves the version removes exactly the marks it saw before it."""
    lake = where if isinstance(where, Lake) else Lake(where or get_settings())
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("mark_pending needs the job's name as the reason")
    now = now or datetime.now()
    name = "".join(c if c.isalnum() or c in "-_" else "-" for c in reason.strip().lower())[:40]
    key = f"{PENDING_PREFIX}{now:%Y%m%dT%H%M%S}-{os.getpid()}-{name}.json"
    lake.put_json(key, {"reason": reason.strip(), "at": f"{now:%Y-%m-%d %H:%M:%S}"})
    return key


def pending(lake: Lake) -> dict[str, str]:
    """What waits for a data version: lake key -> the reason given (``mark_pending``), oldest first.
    The flag an earlier form of kap-now kept in the state file counts too (key ``STATE_KEY``)."""
    out: dict[str, str] = {}
    for key in lake.list_keys(PENDING_PREFIX):
        note = lake.get_json(key, default=None)
        out[key] = str(note.get("reason") or "?") if isinstance(note, dict) else "?"
    if load_state(lake).get("mark_pending"):
        out[STATE_KEY] = "kap-now"
    return out


def waiting(lake: Lake) -> list[str]:
    """The reasons of ``pending``, each once; empty when nothing waits. A lake that cannot be
    read counts as nothing waiting (said in the log)."""
    try:
        return sorted(set(pending(lake).values()))
    except Exception as exc:  # noqa: BLE001 - the job's own work is still announced
        log.warning("host: the pending marks were not read: %s", exc)
        return []


def mark_now(settings: Settings, lake: Lake | None = None) -> str:
    """Leaves a new data version now, and takes away the marks of what waited for one: those that
    were there BEFORE the version was left. A mark that arrives while this runs stays for the next."""
    from . import cloud

    seen: dict[str, str] = {}
    if lake is not None:
        try:
            seen = pending(lake)
        except Exception as exc:  # noqa: BLE001 - the version is still left; the marks stay and cost one version more
            log.warning("host: the pending marks were not read: %s", exc)
    with mysql_sink.connect(settings) as conn:
        version = cloud.mark_changed(conn, finished=False)
    if seen:
        if seen.pop(STATE_KEY, None):
            state = load_state(lake)
            state["mark_pending"] = False
            save_state(lake, state)
        lake.delete_keys(list(seen))
    return version


def announce(out: dict, settings: Settings, lake: Lake, wrote: bool) -> None:
    """The end of a job that leaves data versions (evening, morning, daily-world): ONE version when
    this run wrote something or another job's rows waited for one, then the warm-up (a new version
    empties the kept answers: the copy computes them once, here, not under the day's first visitor).
    Neither when there is nothing to announce."""
    owed = waiting(lake)
    if not (wrote or owed):
        return
    mark = _step(out, "mark", lambda: {"data_version": mark_now(settings, lake)} | ({"also_for": owed} if owed else {}))
    if mark.get("data_version"):
        _step(out, "warm", warm_copy)


# --------------------------------------------------------------------------- the source locks
def lock_fds(text: str | None) -> dict[str, int]:
    """FINSENT_LOCK_FDS ("kap:10 feed:11") -> {"kap": 10, "feed": 11}: the source locks the wrapper
    took for this job, and the descriptors it left open for it."""
    out: dict[str, int] = {}
    for item in (text or "").split():
        name, _, fd = item.partition(":")
        if name and fd.isdigit():
            out[name] = int(fd)
    return out


def release_lock(name: str) -> bool:
    """Gives a source lock back before the job ends: for a job that is done with a source long
    before it finishes (the evening job's KAP pass takes minutes, X and the brief after it much
    longer; kap-now would be skipped all that time). The wrapper took the lock on a descriptor
    this process inherited; unlocking it here frees it for everybody. True when a lock was freed;
    False when this job does not hold one of that name (run by hand, in a test)."""
    import fcntl

    held = lock_fds(os.environ.get("FINSENT_LOCK_FDS"))
    fd = held.pop(name, None)
    if fd is None:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError as exc:
        log.warning("host: the %s lock was not given back: %s", name, exc)
        return False
    os.environ["FINSENT_LOCK_FDS"] = " ".join(f"{n}:{f}" for n, f in held.items())
    log.info("host: the %s lock is given back", name)
    return True


# --------------------------------------------------------------------------- the writer and the schema
def claim_writer(conn, takeover: bool = False) -> dict:
    """Leaves this machine's name in the serving database as its writer, or renews when it was
    last seen (``cloud.WRITER_KEY``; the times are the database's own clock). ``finsent cloud-push``
    from any other machine is refused while the mark is fresh. A fresh mark of ANOTHER machine is
    left alone unless ``takeover`` (bootstrap, which the owner starts by hand): two hosts that both
    add rows would each score and pay for the same disclosures."""
    from . import cloud

    me = cloud.machine_name()
    previous = cloud.read_writer(cloud.setting(conn, cloud.WRITER_KEY))
    with conn.cursor() as cur:
        cur.execute("SELECT UTC_TIMESTAMP()")
        now = cur.fetchone()[0]
    now = now if isinstance(now, datetime) else datetime.strptime(str(now)[:19], "%Y-%m-%d %H:%M:%S")
    if not takeover and cloud.other_writer(previous, me, now):
        return {"ok": False, "writer": previous["host"], "seen": previous.get("seen"),
                "error": f"another machine is the writer of this database ({previous['host']}): this host's mark was not left. "
                         "Run `finsent host bootstrap` here if this host is to take over."}
    value = cloud.writer_value(me, now, previous)
    cloud.set_setting(conn, cloud.WRITER_KEY, value)
    mark = json.loads(value)
    return {"ok": True, "writer": me, "since": mark["since"], "seen": mark["seen"]} | (
        {"before": previous["host"]} if previous and previous["host"] != me else {})


def missing_tables(statements: list[str], have: set[str]) -> list[tuple[str, str]]:
    """(table, its statement) for every ``CREATE TABLE IF NOT EXISTS`` of schema.sql whose table the
    database does not list. Names compare without case. Nothing else is ever selected: no ALTER,
    no statement without IF NOT EXISTS, no table that is there in an older shape."""
    import re

    known = {t.lower() for t in have}
    out = []
    for stmt in statements:
        m = re.match(r"(?is)\s*CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`?([A-Za-z0-9_]+)`?", stmt)
        if m and m.group(1).lower() not in known:
            out.append((m.group(1), stmt))
            known.add(m.group(1).lower())
    return out


def ensure_schema(conn, schema_path: Path | None = None) -> dict:
    """Creates the tables of backend/sql/schema.sql that the serving database does not have yet: a
    table added by a new version of the code must not wait for a push from the owner's desktop,
    which no longer comes. One question (the table names) and one CREATE TABLE IF NOT EXISTS for
    each missing table; a table that exists is never touched, whatever its columns."""
    import re

    from . import cloud

    stmts = cloud.statements((schema_path or cloud.schema_file()).read_text(encoding="utf-8"))
    with conn.cursor() as cur:
        cur.execute("SELECT table_name, VERSION() FROM information_schema.tables WHERE table_schema = DATABASE()")
        rows = cur.fetchall()
    conn.commit()
    have = {str(r[0]) for r in rows}
    tidb = any("tidb" in str(r[1]).lower() for r in rows[:1])
    created = []
    for table, stmt in missing_tables(stmts, have):
        if not tidb:                           # "AUTO_ID_CACHE 1" is the distributed database's own option (cloud.statements adds it)
            stmt = re.sub(r"(?i)\s+AUTO_ID_CACHE\s+1\s*$", "", stmt)
        with conn.cursor() as cur:
            cur.execute(stmt)
        conn.commit()
        created.append(table)
        log.info("host: the table %s was created (it is in schema.sql and was not in the database)", table)
    return {"tables": len(have) + len(created), "created": created}


def housekeeping(settings: Settings, now: datetime, lake: Lake | None = None) -> dict:
    """What the hourly watch job does for the host itself before it looks at the data: renews the
    writer mark (every run), and creates the tables schema.sql has gained (once a day, and at once
    when the file changed: its hash is kept in the lake).

    The mark is left only by a host that was bootstrapped for this database (its lake is primed
    from it): a machine that is merely pointed at a database does not lock the desktop's push out
    before its owner has run the bootstrap, which is the step that says "this host writes here"."""
    from . import cloud

    lake = lake or Lake(settings)
    out: dict = {}
    with mysql_sink.connect(settings) as conn:
        if load_state(lake).get("target") == target_id(settings):
            mark = claim_writer(conn)
            out["writer"] = mark["writer"] if mark["ok"] else f"NOT this host: {mark['writer']}"
        else:
            mark = {"ok": True}
            out["writer"] = "no mark left: bootstrap has not run for this database"
        try:
            digest = hashlib.sha256(cloud.schema_file().read_bytes()).hexdigest()
        except (RuntimeError, OSError) as exc:
            log.warning("host: the schema was not checked: %s", exc)
            return out | {"ok": mark["ok"], "schema": "schema.sql was not found"}
        last = lake.get_json(SCHEMA_STATE_KEY, default=None) or {}
        if last.get("hash") != digest or last.get("day") != now.date().isoformat() or last.get("target") != target_id(settings):
            res = ensure_schema(conn)
            lake.put_json(SCHEMA_STATE_KEY, {"hash": digest, "day": now.date().isoformat(), "target": target_id(settings)})
            if res["created"]:
                out["tables_created"] = res["created"]
    return out | {"ok": mark["ok"]}


def warm_copy() -> dict:
    """The always-on copy computes its heavy pages again, when this host writes to the cloud database (else a note)."""
    from . import cloud

    if not (os.environ.get("FINSENT_CLOUD_DB_HOST") or "").strip():
        return {"skipped": "the target is not the cloud database"}
    try:
        out = cloud.warm()
    except Exception as exc:  # noqa: BLE001 - the data is there; a copy that is asleep or unreachable is a note
        log.warning("host: the warm-up did not run: %s", exc)
        return {"skipped": f"{type(exc).__name__}: {str(exc)[:160]}"}
    return {k: (len(v) if k == "failed" else v) for k, v in out.items() if k in ("stored", "already", "failed", "seconds", "stopped", "skipped")}


# --------------------------------------------------------------------------- KAP
KAP_STATE_KEY = "state/kap_now.json"      # kap-now's own notes: its last look, a pause KAP asked for, rows scored but not yet written
KAP_BACK_DAYS = 2                 # kap-now never asks further back than this many days before today (a host that was off)
KAP_LOOK_MARGIN = timedelta(minutes=5)     # a look this soon after midnight does not count as one that saw the day before whole
KAP_PAUSE_MINUTES = 60            # after KAP said "too many requests": no look for this long


def _when(text) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def kap_days(now: datetime, looked: datetime | None, back: int = KAP_BACK_DAYS) -> list[date]:
    """The days whose list kap-now asks: today, and every day since its last look that had not
    ended when it was looked at. That is yesterday in the first look after midnight (what was
    published in the day's last minutes came after the look before), and more after a host that
    was off or a pause. A new host asks yesterday too. Never more than ``back`` days before today."""
    today = now.date()
    first = (looked - KAP_LOOK_MARGIN).date() if looked else today - timedelta(days=1)
    first = max(min(first, today), today - timedelta(days=back))
    return [first + timedelta(days=i) for i in range((today - first).days + 1)]


def kap_now(settings: Settings | None = None, day: date | None = None, now: datetime | None = None, force: bool = False) -> dict:
    """The look at KAP that runs every few minutes, on any day and at any hour: the day's list
    (one request a day asked), what is new in it, the texts worth having, the Grok reading, the
    serving database. ``day`` asks that one day instead; ``force`` looks during a pause too.

    What it does not do: it rewrites nothing (only the rows of this run are written, in one
    transaction opened after the fetching and the scoring), it leaves no data version (the pages
    read new rows from /api/kap-live; a version is only noted as owed), it neither reads nor
    writes the big dedup file (the day's own raw files say what is known, see dedup.py), and it
    writes no notice text to the serving database (the text stays in the lake).

    What it repairs: rows an earlier run fetched but did not score (ended by the time limit),
    rows only the offline lexicon scored although a model is configured (the model did not
    answer; tried three times in all), rows scored but not written (the database was away).
    When KAP answers "too many requests" the run stops and no look is made for an hour."""
    from .kap_live import KapRateLimited

    settings = settings or get_settings()
    now = now or datetime.now()
    lake = Lake(settings)
    primed(settings, lake)
    mine = lake.get_json(KAP_STATE_KEY, default=None) or {}
    days = [day] if day else kap_days(now, _when(mine.get("looked")))
    first, last = days[0], days[-1]
    out: dict = {"ok": True, "day": str(last)} | ({"from": str(first)} if first != last else {})
    pause = _when(mine.get("pause_until"))
    if pause and now < pause and not force:
        return out | {"skipped": f"KAP asked for a pause: no look before {pause:%H:%M}"}

    def paused(why: str) -> dict:
        lake.put_json(KAP_STATE_KEY, mine | {"pause_until": f"{now + timedelta(minutes=KAP_PAUSE_MINUTES):%Y-%m-%dT%H:%M:%S}"})
        return {"ok": False, "stopped": why[:160]}

    rid = run_id("now", now)
    try:
        # texts for today and yesterday; a day further back is a gap, filled from the list alone
        k = jobs.ingest_disclosures(settings, first, last, rid, index="days", texts_from=last - timedelta(days=1))
    except KapRateLimited as exc:              # KAP said to slow down: nothing is asked again in this run, nor in the next hour
        return out | paused(str(exc))
    out |= {"new": k["new"], "fetched": k["fetched"]} | ({"texts": k["bodies_downloaded"]} if k["new"] else {})

    # the new rows, and the rows of the last two days that an earlier run left without a (model's) reading
    since = min(first, last - timedelta(days=1))
    todo = jobs.unscored_disclosures(lake, since, last, llm=llm_wanted(settings))
    write = {str(i): str(d) for i, d in (mine.get("unloaded") or {}).items() if str(d) >= str(now.date() - timedelta(days=RELOAD_DAYS))}
    if not todo.empty:
        scored = jobs.score_frame(settings, lake, todo, rid)
        stats = jobs.score_stats(scored)
        out |= {"scored": stats["scored"], "provider": stats.get("provider"), "labels": stats.get("labels")}
        if len(todo) > k["new"]:
            out["scored_late"] = len(todo) - k["new"]
        lost = int((scored["provider"] == "lexicon").sum()) if llm_wanted(settings) else 0
        if lost:                               # scored offline although a model is configured: said, not hidden; the next look tries again
            out |= {"ok": False, "lexicon_fallbacks": lost}
        write |= {str(i): str(d) for i, d in zip(scored["disclosure_id"], scored["published_date"])}
    if write:
        # noted before the write: a run that ends inside it, or a database that is away, leaves the rows owed to the next look
        lake.put_json(KAP_STATE_KEY, mine | {"unloaded": write})
        span = [date.fromisoformat(d) for d in write.values()] + [last]
        frames = jobs._prepare_disclosures(lake, settings, min(span), max(span), ids=set(write))
        with mysql_sink.connect(settings) as conn:
            counts = jobs._write_disclosures(conn, frames, body=False)
        out["loaded"] = counts.get("disclosures", 0)
        if out["loaded"]:
            mark_pending(lake, "kap-now", now)
    mine = {"looked": f"{now:%Y-%m-%dT%H:%M:%S}"}
    if k.get("rate_limited"):                  # the list was read, a text request was refused: the rows are in, scored from the list
        out |= paused("KAP rate limit while fetching notice texts: the rest was scored from the list")
    else:
        lake.put_json(KAP_STATE_KEY, mine)
    return out


def llm_wanted(settings: Settings) -> bool:
    """Whether the disclosure scorer is set to use a model (not the offline lexicon by choice)."""
    from .sentiment import active_provider

    return active_provider(settings) != "lexicon"


def fallbacks(settings: Settings, lake: Lake, start: date, end: date, rid: str) -> int:
    """How many of a run's disclosures were scored by the offline lexicon although an LLM is
    configured: the model did not answer (no key, an error, a limit), and the scorer falls back
    without a word. Such rows are repaired by ``python -m finsent.rescore``."""
    if not llm_wanted(settings):
        return 0
    frames = [lake.read_parquet_prefix(f"curated/sentiment/published_date={d}/{rid}") for d in jobs._days(start, end)]
    return sum(int((f["provider"] == "lexicon").sum()) for f in frames if not f.empty)


def _disclosures_in(conn, start: date, end: date) -> int:
    """How many disclosures the serving database holds for a window (a range of the time index)."""
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM disclosures WHERE published_at >= %s AND published_at < %s + INTERVAL 1 DAY", (start, end))
        return int(cur.fetchone()[0])


def _patterns(settings: Settings, conn, lake: Lake, start: date, end: date, rid: str) -> dict:
    """Patterns of the window's sessions, detected from the local price stores; the days the serving database lacks are written (adding only)."""
    res = jobs.detect_patterns(settings, start, end, rid)
    frames = [lake.read_parquet(f"curated/patterns/trade_date={d}/patterns.parquet") for d in jobs._days(start, end)]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return {"detected": res["patterns"], "days": [], "rows": 0}
    pats = pd.concat(frames, ignore_index=True)
    pats["_day"] = pd.to_datetime(pats["trade_date"]).dt.date.astype(str)
    with conn.cursor() as cur:
        cur.execute("SELECT trade_date, COUNT(*) FROM patterns WHERE trade_date BETWEEN %s AND %s GROUP BY trade_date", (start, end))
        have = {str(d)[:10]: int(n) for d, n in cur.fetchall()}
    send = patterns_to_send(pats.groupby("_day").size().to_dict(), have)
    rows = mysql_sink.upsert(conn, "patterns", pats[pats["_day"].isin(send)].drop(columns="_day"), mysql_sink.PATTERN_COLS)
    return {"detected": res["patterns"], "days": send, "rows": rows}


def kap_day(settings: Settings | None = None, day: date | None = None, start: date | None = None, now: datetime | None = None,
            fill_days: int = FILL_DAYS, texts: bool = True) -> dict:
    """The complete pass of ``day``: its KAP list with the notice texts, the Grok scores, patterns,
    and the last ``RELOAD_DAYS`` days loaded into the serving database again from the lake.
    Run on the evening of ``day`` itself it is complete up to that hour only: the day counts as
    done once a pass has run after it ended (``passes_done``), which the next evening's does.

    Missed days are filled in bulk, never one by one with text downloads: the sessions before
    ``day`` that had no complete pass (looked for ``fill_days`` back; or everything from ``start``
    when that is given) are asked as ONE window, list data only, and scored in one go. ``texts``
    false asks the day itself that way too (a day from the past)."""
    from .kap_live import KapRateLimited

    settings = settings or get_settings()
    now = now or datetime.now()
    day = day or now.date()
    lake = Lake(settings)
    state = primed(settings, lake)
    since = min(start or day, day - timedelta(days=max(fill_days, RELOAD_DAYS)))
    sessions = stored_sessions(settings, since)
    out: dict = {"ok": True, "day": str(day)}
    kap_reports = []
    lost = 0

    # 1. the days before: one window, list only
    if start and start < day:
        gap = [start, day - timedelta(days=1)]
    else:
        missing = days_without_pass(sessions, set(state["complete"]), day, fill_days) if fill_days > 0 else []
        gap = [missing[0], missing[-1]] if missing else None
    try:
        if gap:
            fast = replace(settings, kap_fetch_body="none")
            rid = run_id("gap", now)
            k = jobs.ingest_disclosures(fast, gap[0], gap[1], rid)
            scored = jobs.score_sentiment(fast, gap[0], gap[1], rid) if k["new"] else {"scored": 0}
            out["gap"] = {"window": f"{gap[0]}..{gap[1]}", "fetched": k["fetched"], "new": k["new"], "scored": scored.get("scored", 0),
                          "provider": scored.get("provider")}
            kap_reports.append((rid, k["dq_report"]))
            lost += fallbacks(settings, lake, gap[0], gap[1], rid) if k["new"] else 0
        # 2. the day itself
        mine = settings if texts else replace(settings, kap_fetch_body="none")
        rid = run_id("eve", now)
        k = jobs.ingest_disclosures(mine, day, day, rid)
        scored = jobs.score_sentiment(mine, day, day, rid) if k["new"] else {"scored": 0}
        out["kap"] = {"fetched": k["fetched"], "new": k["new"], "texts": k["bodies_downloaded"], "scored": scored.get("scored", 0),
                      "provider": scored.get("provider")}
        kap_reports.append((rid, k["dq_report"]))
        lost += fallbacks(settings, lake, day, day, rid) if k["new"] else 0
    except KapRateLimited as exc:              # what was taken so far is still loaded below; the rest waits for the next pass
        out["ok"] = False
        out["stopped"] = str(exc)[:160]
        rid = run_id("eve", now)

    if lost:                                   # scored offline although an LLM is configured: said, not hidden
        out |= {"ok": False, "lexicon_fallbacks": lost}

    # 3. patterns, and the last days loaded again
    first = min(gap[0], day - timedelta(days=RELOAD_DAYS)) if gap else day - timedelta(days=RELOAD_DAYS)
    with mysql_sink.connect(settings) as conn:
        try:
            out["patterns"] = _patterns(settings, conn, lake, first, day, rid)
        except Exception as exc:  # noqa: BLE001 - the disclosures are still loaded
            log.exception("host: patterns failed")
            out["ok"] = False
            out["patterns"] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        before = _disclosures_in(conn, first, day)
        counts = jobs._load_disclosures(conn, lake, settings, first, day, body=False)      # the notice texts stay in the lake
        # "added": rows the serving database did not have (new ones, and ones another writer's push had removed)
        out["loaded"] = {"window": f"{first}..{day}", **counts, "added": _disclosures_in(conn, first, day) - before}
        for report_run, report in kap_reports:
            mysql_sink.record_dq(conn, report_run, report)
        mysql_sink.record_run(conn, rid, "load_serving_db", first, day, "success" if out["ok"] else "partial",
                              {**counts, "patterns": (out.get("patterns") or {}).get("rows", 0)})
    if "stopped" not in out:                   # every session of the window that had ended has had its whole pass now
        done = passes_done(sessions, gap[0] if gap else day, day, now.date())
        state = load_state(lake)
        state["complete"] |= {d: rid for d in done}
        save_state(lake, state, now.date())
    out["changed"] = bool(out.get("kap", {}).get("new") or out.get("gap", {}).get("new") or (out.get("patterns") or {}).get("rows")
                          or out["loaded"]["added"])
    return out


# --------------------------------------------------------------------------- X and the brief
def social_now(settings: Settings | None = None, day: date | None = None, symbols: str | None = None, force: bool = False) -> dict:
    """``jobs.social_sentiment`` for a day: the watchlist of FINSENT_SOCIAL_TOP_N stocks (or the
    ones named), one Grok X search each. A day that has its rows already is not asked again."""
    settings = settings or get_settings()
    day = day or date.today()
    if symbols:
        settings = replace(settings, social_symbols=symbols)
    elif not force:
        with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM social_sentiment WHERE as_of = %s", (day,))
            have = int(cur.fetchone()[0])
        if have >= settings.social_top_n:
            return {"skipped": f"{day} has its {have} rows already"}
    return jobs.social_sentiment(settings, day, day, run_id("soc"))


def social_evening(settings: Settings, day: date, now: datetime) -> dict:
    """The evening job's X step: ``host_social.evening`` (which stocks X talks about most, then a
    detailed read of the first few, under a daily spending cap) when that module is on this host;
    the fixed watchlist of ``social_now`` otherwise."""
    import importlib

    try:
        module = importlib.import_module(f"{__package__}.host_social")
    except ModuleNotFoundError as exc:
        if exc.name != f"{__package__}.host_social":
            raise
        return social_now(settings, day)
    return module.evening(settings, now)


def brief_now(settings: Settings | None = None, day: date | None = None, force: bool = False) -> dict:
    """``jobs.market_brief`` for a day: one Grok call with web and X search. The brief is dated by
    the last session up to ``day``; a session that has its brief already is not asked again."""
    settings = settings or get_settings()
    day = day or date.today()
    if not force:
        sessions = stored_sessions(settings, day - timedelta(days=10))
        last = max((d for d in sessions if d <= day), default=day)
        with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM market_briefs WHERE as_of = %s", (last,))
            if int(cur.fetchone()[0]):
                return {"skipped": f"{last} has its brief already"}
    return jobs.market_brief(settings, day, day, run_id("brf"))


# --------------------------------------------------------------------------- the composite jobs
def _step(out: dict, name: str, fn, *args, **kwargs):
    """One part of a composite job: its result under its name with the seconds it took; a failure is recorded and the others still run."""
    started = time.monotonic()
    try:
        res = fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - the other parts are still done
        log.exception("host: %s failed", name)
        res = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        out["ok"] = False
    if isinstance(res, dict):
        if res.get("ok") is False or res.get("aborted") or res.get("serving_error"):
            out["ok"] = False
        res = {k: v for k, v in res.items() if k != "ok"} | {"seconds": round(time.monotonic() - started, 1)}
    out[name] = res
    return res


def evening(settings: Settings | None = None, day: date | None = None, now: datetime | None = None) -> dict:
    from . import akd

    settings = settings or get_settings()
    now = now or datetime.now()
    day = day or now.date()
    lake = Lake(settings)
    out: dict = {"ok": True, "day": str(day)}
    primed(settings, lake)
    with mysql_sink.connect(settings) as conn:
        ok, who = is_session(settings, day, now, conn)
    if not ok:
        return out | {"skipped": f"not a trading day ({who})"}
    kap = _step(out, "kap", kap_day, settings, day, now=now)
    # KAP is done with for this run; X and the brief below take much longer. The lock goes back now,
    # so that the 19:15 and 19:30 looks of kap-now are not skipped (each waits a minute for it).
    release_lock("kap")
    feed = _step(out, "akd", akd.run, settings, day)
    release_lock("feed")                       # and the custody and broker feed, the same way
    social = _step(out, "social", social_evening, settings, day, now)
    news = _step(out, "brief", brief_now, settings, day)
    # kap["changed"]: something new reached the serving database. (kap["loaded"] is the reload's row counts, there on every run.)
    changed = bool(kap.get("changed") or (feed.get("serving") or {}).get("changed")
                   or social.get("symbols") or social.get("changed") or news.get("as_of"))
    announce(out, settings, lake, changed)     # ONE version: for this run and for what waited (research, the funds' returns, X at midday)
    return out


def morning(settings: Settings | None = None, day: date | None = None) -> dict:
    from . import akd, takas

    settings = settings or get_settings()
    day = day or date.today()
    out: dict = {"ok": True, "day": str(day)}
    custody = _step(out, "takas", takas.run, settings, day)
    feed = _step(out, "akd", akd.run, settings, day)
    # ONE version: for what this run wrote and for what waited (metals' bars, the gold forecast, the night's fund reports)
    announce(out, settings, Lake(settings), bool((custody.get("serving") or {}).get("changed") or (feed.get("serving") or {}).get("changed")))
    return out


def bootstrap(settings: Settings | None = None, now: datetime | None = None, reprime: bool = False) -> dict:
    """First run against a serving database; safe to run again (a lake already primed from this
    target is left as it is unless ``reprime``). It also makes this host the database's writer:
    the tables schema.sql has and the database lacks are created, and the writer mark is left
    (``claim_writer``), from which moment a ``cloud-push`` from another machine is refused."""
    from . import lake_rebuild, world

    settings = settings or get_settings()
    now = now or datetime.now()
    out: dict = {"ok": True}
    with mysql_sink.connect(settings) as conn:
        target = target_state(conn)
    out["target"] = {k: target.get(k) for k in ("bist", "bist_rows", "us", "crypto", "instrument", "disclosures", "patterns", "takas", "akd")}
    if not target.get("bist") or not target.get("disclosures"):
        # this host only adds to a database that is filled: an empty one is the wrong address, or one to fill from the owner's machine first
        return out | {"ok": False, "error": "the serving database holds no price rows or no disclosures: nothing was done. "
                                              "Fill it first (cloud-push from the machine that holds the data), then run this again."}
    # the database is the right one and is filled: the tables this version of the code needs and it lacks
    with mysql_sink.connect(settings) as conn:
        schema = _step(out, "schema", ensure_schema, conn)
    if schema.get("error"):
        return out
    files = {"history": Path(settings.market_sqlite_path).exists(), "updates": Path(settings.market_updates_path).exists()}
    out["price_files"] = files
    if not files["history"]:
        out["ok"] = False
        out["error"] = ("the BIST history file is not on this host (FINSENT_MARKET_SQLITE): event returns, patterns and the watchlist "
                        "need it. Put the files of a data release under the market folder, then run this again.")
    lake = Lake(settings)
    lake.ensure_bucket()
    state = load_state(lake)
    if reprime or state.get("target") != target_id(settings) or lake.get_bytes(DEDUP_INDEX_KEY) is None:
        newest = target["disclosures"].date() if isinstance(target["disclosures"], datetime) else now.date()
        start = min(newest, now.date()) - timedelta(days=PRIME_DAYS)
        started = time.monotonic()
        res = lake_rebuild.rebuild(settings, start, now.date(), parts=("kap", "index"))
        # the days the serving database already holds disclosures of had their complete pass where they came from;
        # today is this host's to finish
        with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT DISTINCT DATE(published_at) FROM disclosures WHERE published_at >= %s", (start,))
            have = {str(r[0])[:10] for r in cur.fetchall()}
        # What this host fetched and scored itself in the last days stays known (a lake that served
        # another target before, or a load that did not finish): it is not paid for twice, and the
        # next pass loads it into this target with the days it reloads.
        recent = now.date() - timedelta(days=RELOAD_DAYS)
        carried = _keep_known(lake, recent, now.date())
        mine = {d: r for d, r in state.get("complete", {}).items() if r != "primed" and d >= recent.isoformat()
                and any(not k.endswith("/rebuild.jsonl") for k in lake.list_keys(f"raw/kap/published_date={d}/"))}
        state = {"target": target_id(settings), "primed_at": f"{now:%Y-%m-%d %H:%M:%S}",
                 "complete": {d: "primed" for d in have if d < now.date().isoformat()} | mine, "mark_pending": False}
        save_state(lake, state, now.date())
        out["lake"] = {"primed": f"{start}..{now.date()}", "disclosures": res.get("disclosures", 0), "sentiment_rows": res.get("sentiment_rows", 0),
                       "index_ids": res.get("dedup_index_ids", 0), "kept_from_lake": carried, "seconds": round(time.monotonic() - started, 1)}
    else:
        out["lake"] = {"primed": "already", "at": state.get("primed_at")}
    if world.db_path(settings).exists():
        out["world"] = {"store": "there"}
    else:                                      # minutes: every pair's and every member's history, politely spaced
        started = time.monotonic()
        res = world.run(settings, world.MARKETS, serving=False)
        out["world"] = {"built": res, "seconds": round(time.monotonic() - started, 1)}
        if any(isinstance(r, dict) and r.get("error") for r in res.values()):
            out["ok"] = False
    if out["ok"]:
        # This host is ready to write: its name goes into the database (taking over from a mark
        # another machine left: bootstrap is started by the owner, by hand). A bootstrap that
        # could not finish leaves no mark, and the desktop's push keeps working until it can.
        with mysql_sink.connect(settings) as conn:
            mark = claim_writer(conn, takeover=True)
        out["writer"] = {k: mark[k] for k in ("writer", "since", "before") if k in mark}
    return out


def _keep_known(lake: Lake, start: date, end: date) -> int:
    """Adds to the dedup index the disclosures of the window that this host's own runs left in the
    lake (every raw file but the ones written from the serving database). Returns how many the index lacked."""
    index = lake.get_json(DEDUP_INDEX_KEY, default=None) or {"ids": [], "hashes": {}}
    ids, hashes, added = set(index["ids"]), dict(index["hashes"]), 0
    for day in jobs._days(start, end):
        for key in lake.list_keys(f"raw/kap/published_date={day}/"):
            if key.endswith("/rebuild.jsonl"):
                continue
            for rec in lake.read_jsonl_prefix(key):
                if rec["disclosure_id"] not in ids and rec["content_hash"] not in hashes:
                    ids.add(rec["disclosure_id"])
                    hashes[rec["content_hash"]] = rec["disclosure_id"]
                    added += 1
    if added:
        lake.put_json(DEDUP_INDEX_KEY, {"ids": sorted(ids), "hashes": hashes})
    return added


# --------------------------------------------------------------------------- one entry for the scheduler
def run_job(job: str, settings: Settings | None = None, now: datetime | None = None) -> dict:
    """What scripts/server/finsent-job.sh runs. The answer is one small object (a log line, a
    status file); ``ok`` false when a part failed or a source said to slow down."""
    from . import daily, live

    settings = settings or get_settings()
    if job.startswith("live-"):
        market = job.removeprefix("live-")
        if market == "us" and not us_open(now or datetime.now(timezone.utc)):
            return {"ok": True, "skipped": "closed: New York is not in session"}      # no request is made
        out = live.run(settings, (market,))
        info = out["markets"].get(market, {})
        res = {"ok": out["ok"], "market": market, **info}
        if host_alerts() and info.get("n"):
            # the prices just written are the ones a closed tab never compared with its alerts
            _step(res, "alerts", alerts_check, settings)
        return res
    if job == "daily-bist":
        # with the stocks, the index's own bar of the day (an instrument row). Metals and currencies are
        # still trading at this hour: nothing of theirs is finished, so nothing of theirs is written.
        # A stored day is shown at once (a version of its own); the warm-up is the evening job's.
        out = daily.run(settings, ("bist", "instrument"), mark=False)
        if out.get("changed"):
            _step(out, "mark", lambda: {"data_version": mark_now(settings, Lake(settings))})
        return out
    if job == "daily-world":
        out = daily.run(settings, ("crypto", "us"), mark=False)
        # ONE version: for a new day of crypto or US bars and for what waited (the night's fund reports, a late run of another job)
        announce(out, settings, Lake(settings), bool(out.get("changed")))
        return out
    if job == "daily-instrument":
        # Metals and currencies, once their day is over at the source: a future's day runs from midnight
        # to midnight in New York (08:00 Istanbul in winter, 07:00 in summer), so the 03:20 run saw
        # yesterday's bar as unfinished every time and stored it a day late. No version and no warm-up
        # here: the morning job starts ten minutes later and leaves one for everything that waited.
        out = daily.run(settings, ("instrument",), mark=False)
        if out.get("changed"):
            mark_pending(Lake(settings), "daily-instrument")
            out["version"] = "owed: the morning job leaves it"
        return out
    if job == "kap-now":
        return kap_now(settings, now=now)
    if job == "evening":
        return evening(settings, now=now)
    if job == "morning":
        return morning(settings)
    if job == "bootstrap":
        return bootstrap(settings, now=now)
    if job == "watch":
        # first the host's own upkeep (the writer's heartbeat, new tables), which must not depend on
        # the watch module being there; then the look at the data
        now = now or datetime.now()
        try:
            kept = housekeeping(settings, now)
        except Exception as exc:  # noqa: BLE001 - the look at the data is still worth having
            log.exception("host: housekeeping failed")
            kept = {"ok": False, "housekeeping": f"{type(exc).__name__}: {str(exc)[:160]}"}
        out = module_job(job, settings, now)
        return {**{k: v for k, v in kept.items() if k != "ok"}, **out, "ok": bool(out.get("ok", True)) and kept["ok"]}
    if job in MODULE_JOBS:
        return module_job(job, settings, now or datetime.now())
    raise ValueError(f"unknown job: {job}")


def host_alerts(env: dict | None = None) -> bool:
    """Whether the live jobs check the alerts too (FINSENT_HOST_ALERTS=1). Off by default: it adds rows of a table of
    people's own data (alert_events) to the serving database, which the owner turns on knowingly."""
    return ((env if env is not None else os.environ).get("FINSENT_HOST_ALERTS") or "").strip() == "1"


def alerts_check(settings: Settings) -> dict:
    from . import alerts

    return alerts.run(settings)


def module_job(job: str, settings: Settings, now: datetime) -> dict:
    """A job that lives in its own module (``MODULE_JOBS``). The module is imported here, not at
    the top: one that is not on this host yet, or does not import, fails this job only and says
    which file is meant."""
    import importlib

    module, name = MODULE_JOBS[job]
    try:
        fn = getattr(importlib.import_module(f"{__package__}.{module}"), name, None)
    except ModuleNotFoundError as exc:
        if exc.name == f"{__package__}.{module}":
            return {"ok": False, "error": f"the job {job} is not on this host yet: pipeline/finsent/{module}.py is missing"}
        return {"ok": False, "error": f"the job {job} cannot start: the package {exc.name} is not installed in pipeline/.venv"}
    if fn is None:
        return {"ok": False, "error": f"the job {job} is not on this host yet: pipeline/finsent/{module}.py has no function {name}"}
    out = fn(settings, now)
    return out if isinstance(out, dict) else {"ok": False, "error": f"{module}.{name} returned {type(out).__name__}, not a result"}


# --------------------------------------------------------------------------- a second try the same day
def _says(summary, names: tuple[str, ...]) -> bool:
    """Whether a job's result carries one of ``names`` with a value, at any depth (the warm-up's own notes aside)."""
    if isinstance(summary, dict):
        return any((k in names and bool(v)) or (k != "warm" and _says(v, names)) for k, v in summary.items())
    if isinstance(summary, (list, tuple)):
        return any(_says(v, names) for v in summary)
    return False


def finished_today(status: dict | None, today: date) -> bool:
    """Whether a job's last run (its status file) leaves nothing for a second try the same day:
    what ``finsent-job.sh <job> --if-not-done`` asks, the second crontab line of a once-a-day job.
    Without it a failure on Friday evening would leave the day out of the copy until Monday.

    A second try is due when there was no run today (the host was off), when the run ended before
    or without doing its work (an error at the start such as a database that could not be reached,
    the time limit, a source lock that stayed busy), or when a part of it raised an error. It is
    not due after a run that ended fine or was skipped for a good reason (not a trading day), and
    never after a source said to slow down or stop: that source is not asked again the same day."""
    if not isinstance(status, dict) or str(status.get("start") or "")[:10] != today.isoformat():
        return False
    result, code, summary = status.get("result"), status.get("exit"), status.get("summary")
    if result in ("ok", "skipped"):            # skipped: the job is not for this target (finsent-job.sh)
        return True
    if result == "busy" or code != 2:          # 2 = the job ran and a part of it failed; anything else never got that far
        return False
    # "owed": Borsa İstanbul symbols whose request failed (market_refresh): the second try asks only them
    return _says(summary, ("stopped", "aborted", "licence")) or not _says(summary, ("error", "serving_error", "owed"))


# --------------------------------------------------------------------------- the status table (scripts/server/durum.sh)
RESULTS = {"ok": "tamam", "failed": "HATA", "timeout": "ZAMAN AŞIMI", "busy": "meşgul", "skipped": "atlandı"}
ROWS = (("bist", "BIST günlük"), ("us", "ABD günlük"), ("crypto", "Kripto günlük"), ("instrument", "Altın/döviz günlük"),
        ("disclosures", "KAP bildirimi"), ("patterns", "Formasyon"), ("takas", "Takas"), ("akd", "Aracı kurum dağılımı"),
        ("social", "X duygusu"), ("brief", "Günlük özet"))


WHY = {"closed: New York": "New York seansı kapalı", "not a trading day (a weekend)": "hafta sonu, işlem günü değil",
       "not a trading day": "işlem günü değil", "another job was using the same source": "aynı kaynağı başka bir iş kullanıyordu",
       "ended by the time limit": "süre sınırı doldu",
       "the target is the local development database": "hedef yerel veritabanı: bu iş yalnız bulut hedefinde çalışır",
       "another viop run": "başka bir VİOP işi depoyu kullanıyor",
       "the job": "bu iş henüz bu sunucuda yok (modülü eksik)", "another machine is the writer": "bu veritabanını başka bir makine yazıyor", "the lake was not primed": "önce bootstrap çalışmalı (KAP dizini bu veritabanı için hazır değil)",
       # the follow job (host_follow)
       "every following portfolio is at the basket": "izleyen portföylerin hepsi yürürlükteki sepette",
       "no portfolio follows the model basket": "model sepetini izleyen portföy yok", "no model basket yet": "model sepeti henüz hesaplanmadı",
       "traded from the next session on": "sinyal günü: sepet bir sonraki seansın akşamı uygulanır", "followed already": "bu sepet zaten uygulandı",
       "the target is not the cloud database": "hedef bulut veritabanı değil: portföyleri hep açık kopya işler",
       "the copy's address is not known": "kopyanın adresi bilinmiyor (FINSENT_CLOUD_URL)", "the copy refused the token": "kopya anahtarı kabul etmedi",
       "the copy does not know": "kopya bu isteği tanımıyor: yeni kod yayınlanmalı", "the copy did not answer": "kopya yanıt vermedi (uyuyor ya da yayında değil)",
       "the copy's job door is closed": "kopyanın iş kapısı bir saatliğine kapalı (çok sayıda reddedilen istek)"}


def _note(summary) -> str:
    """The few words of a job's result worth a table cell."""
    if not isinstance(summary, dict):
        return str(summary or "")[:60]
    for key, label in (("error", "hata"), ("stopped", "durdu"), ("skipped", "atlandı")):
        if summary.get(key):
            text = str(summary[key])
            for english, turkish in WHY.items():       # the reasons this module gives, in the owner's language
                if text.startswith(english):
                    text = turkish
            return f"{label}: {text[:70]}"
    bits = []
    if "session" in summary:
        bits.append("seans açık" if summary["session"] == "open" else "seans kapalı")
    if isinstance(summary.get("n"), int):
        bits.append(f"{summary['n']} sembol")
    if "as_of" in summary and "session" in summary:
        bits.append(f"fiyat {str(summary['as_of'])[5:16]}")
    kap = "new" in summary and any(k in summary for k in ("fetched", "loaded", "scored"))      # a look at KAP (other jobs count "new" things of their own)
    if kap:
        bits.append(f"{summary['new']} yeni bildirim" + (f", {summary.get('scored', 0)} puanlandı" if summary["new"] else ""))
    if "changed" in summary and not kap:
        bits.append("yeni veri yazıldı" if summary["changed"] else "yeni gün yok")
    for name, part in summary.items():         # the parts of a composite job, each by what it did
        if not isinstance(part, dict) or name in ("target", "price_files", "live"):
            continue
        if isinstance(part.get("kap"), dict):
            bits.append(f"KAP {part['kap'].get('new', 0)} yeni")
        if name == "bist" and part.get("failed"):          # their requests failed: the next run asks them again from the day they lack
            bits.append(f"{part['failed']} hisse alınamadı, yeniden sorulacak")
        if part.get("primed"):
            bits.append("dizin hazır")
        if name == "mark" and part.get("data_version"):
            bits.append("sürüm yenilendi")
        if name == "warm" and "stored" in part:
            bits.append(f"ısıtma {part['stored']}+{part.get('already', 0)}")
    if summary.get("version"):                 # rows written, no version of its own (mark_pending)
        bits.append("sürümü sıradaki iş bırakır")
    if summary.get("tables_created"):
        bits.append(f"{len(summary['tables_created'])} yeni tablo kuruldu")
    if summary.get("status") and "following" in summary:           # the follow job: what the copy did with the portfolios that follow the basket
        bits.append(f"sepet {str(summary.get('signal'))[5:10]}: {summary.get('applied', 0)} portföy sepete getirildi, {summary.get('orders', 0)} emir"
                    + (f", {summary['failed']} portföy başarısız" if summary.get("failed") else "")
                    + (" (kopyada günün kapanışı henüz yok)" if summary["status"] == "pending" else ""))
    if "sets" in summary and "current" in summary:                 # the watch job: how many data sets are in which state
        bits.append(f"{summary['sets']} veri kümesi: {summary['current']} güncel"
                    + (f", {summary['waiting']} bekleniyor" if summary.get("waiting") else "") + (f", {summary['late']} gecikmiş" if summary.get("late") else ""))
    if "bulletin" in summary:                       # the viop job: tonight's bulletin
        for key in ("aborted", "cut_short"):        # why it ended early (a file the parser refused, failures in a row) comes first
            if summary.get(key):                    # the last failure's own words stay in the result: the cell has room for the count
                bits.append("; ".join(p.split(": ", 1)[0] if "üst üste" in p else p for p in str(summary[key]).split("; "))[:60])
        bits.append({"stored": "bülten alındı", "held": "bülten zaten vardı", "not published": "bülten henüz yayımlanmadı, yeniden sorulacak",
                     "refused": "kaynak durdurdu", "failed": "bülten alınamadı", "not asked": "bülten sorulmadı"}.get(summary["bulletin"], str(summary["bulletin"])))
        if summary.get("written"):
            bits.append(f"{summary['written']} gün yazıldı")
    failed = [k for k, v in summary.items() if isinstance(v, dict) and (v.get("error") or v.get("stopped") or v.get("aborted") or v.get("serving_error"))]
    if failed:
        bits.append("sorunlu: " + ", ".join(failed))
    if isinstance(summary.get("clock_ahead_s"), (int, float)):      # finsent.timecheck: only there when the clock is off by more than half a minute
        bits.append(f"makine saati {abs(int(summary['clock_ahead_s']))} sn {'ileride' if summary['clock_ahead_s'] > 0 else 'geride'}")
    return " · ".join(bits)[:84]


def status(settings: Settings | None = None, status_dir: Path | None = None) -> dict:
    settings = settings or get_settings()
    status_dir = status_dir or Path(os.environ.get("FINSENT_STATUS_DIR") or Path.home() / "finsent-data" / "status")
    runs = []
    for job in JOBS:
        try:
            runs.append(json.loads((status_dir / f"{job}.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            runs.append({"job": job})
    out: dict = {"target": os.environ.get("FINSENT_TARGET") or ("cloud" if settings.mysql_tls else "local"), "jobs": runs}
    try:
        with mysql_sink.connect(settings) as conn:
            out["data"] = target_state(conn)
            out["host"] = host_state(settings, conn, status_dir)
            out["sets"] = freshness(settings, conn, status_dir)
    except Exception as exc:  # noqa: BLE001 - the table of jobs is still worth showing
        out["data_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return out


def freshness(settings: Settings, conn, status_dir: Path) -> list[dict]:
    """Every data set with its state (ok, waiting, late) as the watch job sees it at this moment
    (``host_watch``); nothing when that module cannot be asked: the plain list of newest days is printed then."""
    try:
        from . import host_watch

        return host_watch.look(settings, datetime.now(), conn, status_dir)["sets"]
    except Exception as exc:  # noqa: BLE001 - a part of the table, not the table
        mysql_sink.quiet_rollback(conn)
        log.info("host: the freshness of the data sets was not computed: %s", str(exc)[:120])
        return []


STATES = {"ok": "güncel", "waiting": "bekleniyor", "late": "GECİKMİŞ"}


def freshness_lines(sets: list[dict]) -> list[str]:
    """The freshness table of the status text (Turkish): one line a data set, grouped as on the app's system page."""
    lines = ["", "Veri tazeliği (hedef veritabanında; iş günü takvimiyle)", "-" * 100]
    group = None
    for s in sets:
        if s.get("group") != group:
            group = s.get("group")
            lines.append(f"[{group}]")
        lines.append(f"  {str(s.get('name')):<38} {str(s.get('newest') or 'yok'):<17} {STATES.get(s.get('state'), str(s.get('state'))):<11} "
                     f"{s.get('note') or s.get('when') or ''}")
    late = sum(1 for s in sets if s.get("state") == "late")
    lines.append(f"Özet: {len(sets)} veri kümesinden {sum(1 for s in sets if s.get('state') == 'ok')} güncel"
                 + (f", {sum(1 for s in sets if s.get('state') == 'waiting')} bekleniyor" if any(s.get("state") == "waiting" for s in sets) else "")
                 + (f", {late} GECİKMİŞ" if late else ""))
    return lines


def host_state(settings: Settings, conn, status_dir: Path) -> dict:
    """The host itself: who the database's writer is, which jobs' rows wait for a data version, the clock."""
    from . import cloud, timecheck

    out: dict = {"name": cloud.machine_name()}
    try:
        out["writer"] = cloud.read_writer(cloud.setting(conn, cloud.WRITER_KEY))
    except Exception:  # noqa: BLE001 - a line of the table, not the table
        mysql_sink.quiet_rollback(conn)
    if settings.lake_dir:
        out["waiting"] = waiting(Lake(settings))
    out["clock"] = timecheck.last(status_dir)
    return out


def host_lines(host: dict | None) -> list[str]:
    """The lines of the status table about the host itself (Turkish)."""
    if not host:
        return []
    lines = ["", "Sunucunun kendisi", "-" * 100]
    writer = host.get("writer")
    if not writer:
        lines.append(f"{'Yazan makine':<24} işaret yok (bootstrap çalışınca bu sunucu yazılır; o zamana dek masaüstünün gönderimi engellenmez)")
    elif writer.get("host") == host.get("name"):
        lines.append(f"{'Yazan makine':<24} bu sunucu ({writer['host']}) · {str(writer.get('since'))[:10]} gününden beri · son işaret {str(writer.get('seen'))[5:16]} UTC")
    else:
        lines.append(f"{'Yazan makine':<24} BAŞKA BİR MAKİNE: {writer.get('host')} · son işaret {str(writer.get('seen'))[5:16]} UTC (bu sunucu: {host.get('name')})")
    if "waiting" in host:
        lines.append(f"{'Sürüm bekleyen':<24} {', '.join(host['waiting']) if host['waiting'] else 'yok'}"
                     + (" (sıradaki evening / viop / daily-world / morning tek sürüm bırakır)" if host["waiting"] else ""))
    clock = host.get("clock")
    if clock:
        ahead = float(clock["ahead_s"])
        how = "doğru" if abs(ahead) <= 30 else f"{abs(round(ahead))} sn {'ileride' if ahead > 0 else 'geride'}"
        lines.append(f"{'Makine saati':<24} {how} ({str(clock.get('at'))[5:16]} ölçümü, yanıtların tarih başlığından)")
    return lines


def status_text(st: dict) -> str:
    """The owner's status table (Turkish, plain text)."""
    where = "bulut veritabanı (TiDB)" if st["target"] == "cloud" else "yerel geliştirme veritabanı"
    lines = [f"FinSent sunucu işleri · hedef: {where}", "",
             f"{'İş':<16} {'Son çalışma':<17} {'Süre':>6}  {'Sonuç':<12} Not", "-" * 100]
    for r in st["jobs"]:
        if "start" not in r:
            lines.append(f"{r['job']:<16} {'hiç çalışmadı':<17}")
            continue
        took = f"{int(r.get('seconds') or 0)} sn"
        lines.append(f"{r['job']:<16} {str(r['start'])[5:16]:<17} {took:>6}  {RESULTS.get(r.get('result'), str(r.get('result'))):<12} {_note(r.get('summary'))}")
    if st.get("sets"):                         # each data set with its state; without the watch module, the plain list of newest days
        lines += freshness_lines(st["sets"])
    lines += ["", "Verinin son günü (hedef veritabanında)" if not st.get("sets") else "Anlık fiyatlar ve veri sürümü", "-" * 100]
    if "data" in st:
        data = st["data"]
        for key, label in ROWS if not st.get("sets") else ():
            value = data.get(key)
            lines.append(f"{label:<24} {str(value)[:16] if value else 'yok'}")
        for market, info in (data.get("live") or {}).items():
            lines.append(f"{'Anlık fiyat ' + market:<24} {info.get('as_of')}  ({'seans açık' if info.get('session') == 'open' else 'seans kapalı'}, {info.get('n')} sembol)")
        lines.append(f"{'Veri sürümü':<24} {data.get('data_version') or 'yok'}")
        lines += host_lines(st.get("host"))
    else:
        lines.append(f"Veritabanına bağlanılamadı: {st.get('data_error')}")
    return "\n".join(lines)
