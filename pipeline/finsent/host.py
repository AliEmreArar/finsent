"""The jobs of a small always-on host: everything but prices that the evening DAG does and a
machine without Airflow, Docker or an object store can do (``scripts/server/finsent-job.sh``).

The owner's desktop makes a day's data in one evening run and pushes whole parts to the always-on
copy's database; when it is off the copy stands still. This host is the other way in (see
``daily.py`` and ``live.py`` for prices): it writes straight into the serving database it is
pointed at (``MYSQL_*``: the cloud database itself, over TLS), adding and correcting rows, and
never runs ``cloud-push``. The lake is a folder (``FINSENT_LAKE_DIR``, ``storage.py``).

    finsent kap-now                     # today's KAP list -> what is new -> Grok score -> serving DB
    finsent kap-day --day 2026-12-04    # the complete pass of a day (texts, patterns, a week reloaded)
    finsent kap-day --start 2026-11-30 --end 2026-12-04    # missed days: one window, list only
    finsent social-now [--symbols A,B]  # what X says about the day's watchlist (10 stocks)
    finsent brief-now                   # the day's market brief (one call)
    finsent host evening | morning | bootstrap | status | check | <a job of scripts/server>

What runs when (the crontab is scripts/server/crontab.txt):

kap-now     every 15 minutes in the session, and three times in the evening (a fifth of a day's
            disclosures are published after 19:00). The data version changes at most once an
            hour, and only when a disclosure arrived (``mark_if_due``): each change makes the
            copy compute its kept answers again.
evening     after the day's bars are in: the day's KAP pass (the notice texts too), the
            sessions of the last week that had no complete one (one window, list only, scored in
            bulk: yesterday is always among them, for what was published after its own pass),
            patterns for the days that lack them, the last days' disclosures loaded again (their
            price reaction fills in as the days pass, and a row another writer's month-sized push
            removed comes back), broker distribution, X, the brief; then one new data version
            and, when the target is the cloud database, the warm-up.
morning     custody for the previous session (its file is published late in the evening), broker
            distribution once more; when something was written, a new data version and, when the
            target is the cloud database, the warm-up.
bootstrap   once on a new target: the target must already hold data; the lake's dedup index and
            the last month of disclosures are written from it, so that nothing already there is
            fetched or scored again; the local store of crypto and US bars is built when missing.

Whether a day is a trading day is asked of the data where it can be: the bars in the local
stores for a past day, the delayed quotes (``live.py``) for today; the holiday list only when
neither can say yet. Heavy research (the direction forecast, the model basket, the gold forecast,
fund reports, the lakehouse) stays on the owner's machine.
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
        "evening", "morning", "bootstrap")
STATE_KEY = "state/host.json"     # what this host remembers: the target it was primed for, the days with a complete pass, a pending mark
PRIME_DAYS = 30                   # the disclosures of this many days are written into the lake from the serving database
RELOAD_DAYS = 10                  # the evening pass loads this many days again (5 sessions of price reaction, and a long weekend)
FILL_DAYS = 7                     # how far back the evening pass looks for sessions that had no complete pass
MARK_MINUTES = 60                 # kap-now: the least time between two data versions
LIVE_KNOWN = clock(10, 25)        # quotes fetched after this hour without a bar of today: no session today (the source is 15 minutes behind)
NEW_YORK = ZoneInfo("America/New_York")
US_OPEN, US_LAST = clock(9, 30), clock(16, 31)       # the quotes job runs in the session and once after the close (the closing price)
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


def mark_due(wrote: bool, pending: bool, version: str | None, now: datetime, minutes: int = MARK_MINUTES) -> tuple[bool, bool]:
    """(leave a new data version now, something is still waiting for one). A version is a UTC
    time (``cloud.new_version``); ``now`` is UTC too. Nothing to announce: neither. The last
    version is younger than ``minutes``: wait, whoever left it."""
    if not (wrote or pending):
        return False, False
    try:
        age = (now - datetime.strptime(version or "", "%Y%m%d%H%M%S")).total_seconds() / 60
    except ValueError:
        age = None                             # no version yet, or one in another form
    if age is None or age >= minutes or age < 0:
        return True, False
    return False, True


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
def mark_if_due(conn, lake: Lake, wrote: bool, now: datetime | None = None, minutes: int | None = None) -> str | None:
    """Leaves a new data version when something was written and the last one is old enough;
    otherwise remembers that one is owed (the next run, or the evening, leaves it). Returns the
    new version, or None."""
    from . import cloud

    minutes = int(os.environ.get("FINSENT_KAP_MARK_MINUTES") or MARK_MINUTES) if minutes is None else minutes
    state = load_state(lake)
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    mark, pending = mark_due(wrote, bool(state.get("mark_pending")), cloud.setting(conn, cloud.VERSION_KEY), now, minutes)
    version = cloud.mark_changed(conn, finished=False) if mark else None      # finished=False: the mark of a push in progress is another machine's
    if bool(state.get("mark_pending")) != pending:
        state["mark_pending"] = pending
        save_state(lake, state)
    return version


def mark_now(settings: Settings, lake: Lake | None = None) -> str:
    from . import cloud

    with mysql_sink.connect(settings) as conn:
        version = cloud.mark_changed(conn, finished=False)
    if lake is not None:
        state = load_state(lake)
        if state.get("mark_pending"):
            state["mark_pending"] = False
            save_state(lake, state)
    return version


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
def kap_now(settings: Settings | None = None, day: date | None = None, now: datetime | None = None, force: bool = False) -> dict:
    """What the ``finsent_live`` DAG task does: today's list (one request), what is new, its
    Grok score, the serving database. Then a new data version, at most once an hour."""
    from .kap_live import KapRateLimited

    settings = settings or get_settings()
    now = now or datetime.now()
    day = day or now.date()
    lake = Lake(settings)
    out: dict = {"ok": True, "day": str(day)}
    primed(settings, lake)
    if not force:
        with mysql_sink.connect(settings) as conn:
            ok, who = is_session(settings, day, now, conn)
        if not ok:
            return out | {"skipped": f"not a trading day ({who})"}
    rid = run_id("now", now)
    try:
        out |= jobs.live_kap(settings, day, rid)
    except KapRateLimited as exc:              # KAP said to slow down: nothing is asked again in this run
        return out | {"ok": False, "stopped": str(exc)[:160]}
    if out.get("scored") and (lost := fallbacks(settings, lake, day, day, rid)):
        out |= {"ok": False, "lexicon_fallbacks": lost}
    with mysql_sink.connect(settings) as conn:
        version = mark_if_due(conn, lake, bool(out.get("loaded")))
    if version:
        out["data_version"] = version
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
        counts = jobs._load_disclosures(conn, lake, settings, first, day)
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
    feed = _step(out, "akd", akd.run, settings, day)
    social = _step(out, "social", social_now, settings, day)
    news = _step(out, "brief", brief_now, settings, day)
    # kap["changed"]: something new reached the serving database. (kap["loaded"] is the reload's row counts, there on every run.)
    changed = bool(kap.get("changed") or (feed.get("serving") or {}).get("changed")
                   or social.get("symbols") or news.get("as_of") or load_state(lake).get("mark_pending"))
    if changed:
        _step(out, "mark", lambda: {"data_version": mark_now(settings, lake)})
        _step(out, "warm", warm_copy)
    return out


def morning(settings: Settings | None = None, day: date | None = None) -> dict:
    from . import akd, takas

    settings = settings or get_settings()
    day = day or date.today()
    out: dict = {"ok": True, "day": str(day)}
    custody = _step(out, "takas", takas.run, settings, day)
    feed = _step(out, "akd", akd.run, settings, day)
    if (custody.get("serving") or {}).get("changed") or (feed.get("serving") or {}).get("changed"):
        mark = _step(out, "mark", lambda: {"data_version": mark_now(settings)})
        if mark.get("data_version"):           # a new version empties the kept answers: the copy computes them once, here, not under the day's first visitor
            _step(out, "warm", warm_copy)
    return out


def bootstrap(settings: Settings | None = None, now: datetime | None = None, reprime: bool = False) -> dict:
    """First run against a serving database; safe to run again (a lake already primed from this
    target is left as it is unless ``reprime``)."""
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
        return {"ok": out["ok"], "market": market, **info}
    if job == "daily-bist":
        # with the stocks, the index's own bar of the day (an instrument row). Metals and currencies are
        # still trading at this hour: nothing of theirs is finished, so nothing of theirs is written
        return daily.run(settings, ("bist", "instrument"))
    if job == "daily-world":
        out = daily.run(settings, ("crypto", "us"))
        if out.get("changed"):
            out["warm"] = warm_copy()
        return out
    if job == "daily-instrument":
        # Metals and currencies, once their day is over at the source: a future's day runs from midnight
        # to midnight in New York (08:00 Istanbul in winter, 07:00 in summer), so the 03:20 run saw
        # yesterday's bar as unfinished every time and stored it a day late. No warm-up here: the
        # morning job starts a few minutes later and asks for one after its own new version.
        return daily.run(settings, ("instrument",))
    if job == "kap-now":
        return kap_now(settings, now=now)
    if job == "evening":
        return evening(settings, now=now)
    if job == "morning":
        return morning(settings)
    if job == "bootstrap":
        return bootstrap(settings, now=now)
    raise ValueError(f"unknown job: {job}")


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
       "the target is the local development database": "hedef yerel veritabanı: burada yalnız fiyat işleri çalışır", "the lake was not primed": "önce bootstrap çalışmalı (KAP dizini bu veritabanı için hazır değil)"}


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
    if "new" in summary:
        bits.append(f"{summary['new']} yeni bildirim" + (f", {summary.get('scored', 0)} puanlandı" if summary["new"] else ""))
    if "changed" in summary and "new" not in summary:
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
    failed = [k for k, v in summary.items() if isinstance(v, dict) and (v.get("error") or v.get("stopped") or v.get("aborted") or v.get("serving_error"))]
    if failed:
        bits.append("sorunlu: " + ", ".join(failed))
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
    except Exception as exc:  # noqa: BLE001 - the table of jobs is still worth showing
        out["data_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return out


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
    lines += ["", "Verinin son günü (hedef veritabanında)", "-" * 100]
    if "data" in st:
        data = st["data"]
        for key, label in ROWS:
            value = data.get(key)
            lines.append(f"{label:<24} {str(value)[:16] if value else 'yok'}")
        for market, info in (data.get("live") or {}).items():
            lines.append(f"{'Anlık fiyat ' + market:<24} {info.get('as_of')}  ({'seans açık' if info.get('session') == 'open' else 'seans kapalı'}, {info.get('n')} sembol)")
        lines.append(f"{'Veri sürümü':<24} {data.get('data_version') or 'yok'}")
    else:
        lines.append(f"Veritabanına bağlanılamadı: {st.get('data_error')}")
    return "\n".join(lines)
