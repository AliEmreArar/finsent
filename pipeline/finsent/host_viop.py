"""The VİOP job of the always-on host (``host.MODULE_JOBS``, scripts/server/finsent-job.sh).

viop     weekdays at 20:25, a second try at 21:55 (``--if-not-done``). Borsa İstanbul publishes the
         day's futures and options bulletin at about 20:00 (``viop.py``). What one run asks for,
         one request each, three seconds apart (``viop.plan``):

         - today's file (from 20:05 on), then the sessions of the last ten days the store lacks;
         - ``FINSENT_VIOP_HISTORY_DAYS`` (20) older sessions of the last two years, newest first,
           so the history fills in over the first evenings without a backfill by hand.

         Before that one Yahoo request for BIST 30's close (the spot behind its basis), for the
         planned days and the newest stored ones that lack it; the yahoo lock is given back right
         after it (the quotes jobs share it). Then the store into the serving database: the new
         days, the five newest sessions again (a spot that came late moves their basis) and any
         stored session the serving database lacks (a run cut off before its load), only what
         changed (``viop.load_serving``).

The data version. The evening's version is left at about 19:15, before the bulletin: a run that
wrote a new session leaves ONE version of its own and warms the copy (``host.announce``), so the
session is shown the same evening. A run that wrote only older sessions or corrections says that
a version is owed (``host.mark_pending``). ``FINSENT_VIOP_ANNOUNCE=0`` makes every case the latter.

A result is one flat object. ``ok`` is false when today's file is not there yet (``owed``: the
second try asks again), when a part failed (``error``, ``serving_error``), when the source said to
stop (``stopped``: nothing more is asked that day, nor for a week but today's file) or kept failing
(``aborted``), and when a stored file could not be read (``aborted``: the file is kept; fix the
parser and run ``finsent viop-load --all``). ``aborted`` ends the day (``host.finished_today``), so
while today's own file is still owed (not published yet, or its request failed) the same words go
under ``cut_short`` instead: the second try at 21:55 asks for today's file again.
"""
from __future__ import annotations

import logging
from datetime import date, datetime

from . import host, viop
from .config import Settings
from .storage import Lake

log = logging.getLogger(__name__)


def _error(exc: Exception, limit: int = 160) -> str:
    return f"{type(exc).__name__}: {str(exc)[:limit]}"


def _days(days) -> list[str]:
    return [d.isoformat() for d in days]


def run(settings: Settings, now: datetime) -> dict:
    """Borsa İstanbul's VİOP bulletin of today, recent sessions it lacks and a few older ones; load what changed; one
    version of its own when a new session was written (the evening's version came before the bulletin)."""
    today = now.date()
    ok, who = host.is_session(settings, today, now)
    if not ok:
        return {"ok": True, "skipped": f"not a trading day ({who})"}            # no request is made
    try:
        with viop.store_lock(settings):
            return _run(settings, now)
    except viop.StoreBusy:
        return {"ok": False, "error": "another viop run is using the store (viop.db.lock)"}


def _bulletin(today: date, held: list[date], planned: list[date], res: dict) -> str:
    """What became of today's file: stored | held | not published | refused | failed | not asked."""
    if today in res["stored"]:
        return "stored"
    if today in held:
        return "held"
    if today in res["not_published"]:
        return "not published"
    if today in res["failed"]:
        return "failed"
    if res.get("stopped") and today in planned:
        return "refused"
    return "not asked"


def _run(settings: Settings, now: datetime) -> dict:
    today = now.date()
    out: dict = {"ok": True, "day": today.isoformat()}
    start = viop.since(settings, today)
    sessions = viop.sessions(settings, start, today)
    conn = viop.connect(settings)
    try:
        held = viop.held_days(conn)
        days = viop.plan(now, sessions, held, viop.asked(conn), viop.refused_at(conn), settings.viop_history_days, start)
        spots = viop.index_spots(settings, conn, sorted(set(days) | set(held[-viop.RELOAD_DAYS:])), now)
    finally:
        conn.close()
    host.release_lock("yahoo")                         # done with Yahoo: the quotes jobs need not wait for the bulletin
    res = viop.fetch(settings, days, today, now=now)
    out |= {"bulletin": _bulletin(today, held, days, res), "asked": res["asked"], "stored": len(res["stored"]),
            "closed": _days(res["closed"]), "failed": _days(res["failed"])}
    if spots.get("spot_error"):
        out["spot_error"] = spots["spot_error"]       # the run stays ok: the calendar spread is still there
    if today in res["not_published"]:
        out |= {"ok": False, "owed": [today.isoformat()]}
    if res["errors"]:
        out |= {"ok": False, "errors": res["errors"]}
        if today.isoformat() in res["errors"]:
            out["error"] = res["errors"][today.isoformat()]
    # "aborted" ends the day for the second try; while today's own file is owed it must not, so it is said as "cut_short"
    final = "cut_short" if today in res["failed"] or today in res["not_published"] else "aborted"
    if res.get("stopped"):
        out |= {"ok": False, "stopped": res["stopped"]}
    if res.get("aborted"):
        out |= {"ok": False, final: res["aborted"]}
    try:
        loaded = viop.load_serving(settings, days=res["stored"], now=now)
    except Exception as exc:  # noqa: BLE001 - the store keeps the files; the next run loads them without asking again
        log.exception("viop: the serving load failed")
        out |= {"ok": False, "serving_error": _error(exc)}
        return out
    out |= {"written": loaded["written"], "newest": loaded["newest"], **loaded["day"], "spots": loaded["spots"]}
    if loaded["refused_days"]:
        said = f"bülten biçimi tanınmadı: {', '.join(loaded['refused_days'])}"
        out |= {"ok": False, final: f"{out[final]}; {said}" if out.get(final) else said}
    try:                                               # the sessions of the history still to fetch
        conn = viop.connect(settings, readonly=True)
        try:
            have = set(viop.held_days(conn)) | {d for d, a in viop.asked(conn).items() if a["state"] == "closed"}
        finally:
            conn.close()
        out["history_left"] = sum(1 for d in sessions if start <= d < today and d not in have)
    except Exception as exc:  # noqa: BLE001 - a fact for the status line only
        log.warning("viop: the store could not be summed up: %s", exc)
    publish(out, settings, loaded)
    return out


def publish(out: dict, settings: Settings, res: dict) -> None:
    """res["advanced"] and settings.viop_announce: host.announce(out, settings, Lake(settings), True); elif res["written"]:
    host.mark_pending(settings, "viop"); out["version"] = "owed: the next evening / viop / daily-world / morning job leaves it"."""
    if res.get("advanced") and settings.viop_announce:
        host.announce(out, settings, Lake(settings), True)
    elif res.get("written"):
        host.mark_pending(settings, "viop")
        out["version"] = "owed: the next evening / viop / daily-world / morning job leaves it"
