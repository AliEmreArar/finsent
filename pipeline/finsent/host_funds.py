"""The fund jobs of the always-on host (``host.MODULE_JOBS``, scripts/server/finsent-job.sh).

The owner's desktop rebuilt the five fund tables from a store that held every report since the
first one. This host's store starts in November 2026, so it writes what it holds and leaves the
rest of the serving database as it is (``funds.load_returns``, ``funds.load_months``):

funds-returns   weekdays 11:20 and 19:40. One request for the public TEFAS returns table, then
                the returns columns of ``funds`` and the peer medians: only the rows whose
                figures moved, so a second run on the same table writes nothing.
funds-reports   Tuesday to Saturday 00:30, when the day before is over and KAP is quiet (the job
                holds the KAP lock, and ``kap-now`` would wait for it by day). The listing of
                the days not listed yet (one request a day, only inside a month's filing
                window), the reports not stored yet at KAP's pace, OCR for the files that are
                pictures of pages, the period end's custody snapshot of the held stocks, then
                the report months from ``funds.HOST_FROM`` on, fund by fund, and last a dry run
                of the lot restatement (``adj``) of older months a later bonus issue or split
                changed (``funds.restate_serving``): it only says which rows it would change
                (``restate_owed``). An event is read from custody and prices, so it is not
                written into history unreviewed every night; ``finsent funds-restate`` writes
                it by hand once its events are checked. Fetching stops when its time is up;
                what is left is fetched the next night.

Neither leaves a data version: a job that wrote says so (``host.mark_pending``) and the next of
evening / morning / daily-world leaves one for everything that waited.

A result is one flat object. ``ok`` is false when a part failed (``*_error``), when a source said
to slow down (``stopped``) and when the serving database was left as it is because this store may
not replace what is there (``kept``): a job that wrote nothing must not read as fine.
"""
from __future__ import annotations

import logging
import os
import time
from collections import Counter
from datetime import date, datetime, timedelta

from . import funds, host
from .config import Settings
from .kap_live import KapRateLimited

log = logging.getLogger(__name__)

FETCH_MINUTES = 100               # reports are fetched for this long (FINSENT_FUNDS_MINUTES); the wrapper's limit is 150 minutes
OCR_MINUTES = 25                  # ... and pictures are read for this long after that
OCR_SECONDS = 40                  # what a picture file takes one process (six pages at most, about five seconds a page here)
OCR_WORKERS = 2                   # FINSENT_FUNDS_OCR_WORKERS
MONTHS_BACK = 2                   # a month's reports that were listed and not fetched are still asked for this many months later
LIST_GRACE_DAYS = 31              # a day of a filing window the host missed is still listed this long after the window closed


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


def _month(day: date, back: int = 0) -> str:
    y, m = day.year, day.month - back
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y}-{m:02d}"


def _since() -> str:
    return (os.environ.get("FINSENT_FUNDS_FROM") or "").strip() or funds.HOST_FROM


# --------------------------------------------------------------------------- funds-returns
def returns(settings: Settings, now: datetime) -> dict:
    """The TEFAS returns table (one request) and its write into the serving database."""
    out: dict = {"ok": True}
    try:
        table = funds.refresh_tefas(settings, today=now.date())
    except Exception as exc:  # noqa: BLE001 - the page's layout may change; yesterday's table stays in use
        log.warning("fund returns: the table was not fetched: %s", exc)
        return {"ok": False, "tefas_error": _error(exc)}
    out |= {"funds": table["funds"], "as_of": table["as_of"]}
    try:
        res = funds.load_returns(settings)
    except Exception as exc:  # noqa: BLE001 - the table is stored; the next run writes it
        log.exception("fund returns: the serving write failed")
        return out | {"ok": False, "serving_error": _error(exc)}
    out |= {k: res[k] for k in ("changed", "new", "gone", "fund_peers", "wrote") if k in res}
    if res.get("kept"):
        out |= {"ok": False, "kept": res["kept"]}
    if res.get("wrote"):
        host.mark_pending(settings, "funds-returns")
    return out


# --------------------------------------------------------------------------- funds-reports
def periods_to_list(today: date, since: str = funds.HOST_FROM) -> list[str]:
    """The report months whose filing window (``funds.listing_window``) has days that are over:
    this month once its last Friday has passed (the weekly filers' closing week), the month before
    until the 14th, and a while longer for the days a host that was off did not list. Never a
    month before ``since``: its reports were another machine's to fetch, and listing them here
    would have every one of them downloaded again. Oldest first."""
    last = today - timedelta(days=1)
    out = []
    for back in range(MONTHS_BACK, -1, -1):
        period = _month(today, back)
        start, end = funds.listing_window(period)
        if period >= since and start <= last <= end + timedelta(days=LIST_GRACE_DAYS):
            out.append(period)
    return out


def list_and_plan(settings: Settings, kap, today: date, since: str = funds.HOST_FROM) -> tuple[int, list[tuple[int, str]]]:
    """(disclosures newly listed, the reports to fetch). Every day of an open filing window that
    is over and was not listed yet is asked once; today is not asked, it is tomorrow's run's. The
    plan takes what the last months listed and this store has not stored: a run that ran out of
    time, or a night the host was off, is made up here."""
    conn = funds.connect(settings)
    try:
        listed = 0
        for period in periods_to_list(today, since):
            start, end = funds.listing_window(period)
            listed += funds.list_days(conn, kap, start, min(end, today - timedelta(days=1)), today)
        tasks: list[tuple[int, str]] = []
        for period in (_month(today, back) for back in range(MONTHS_BACK, -1, -1)):
            if period >= since:
                tasks += [t for t in funds.plan(conn, period, everything=True) if t not in tasks]
        return listed, tasks
    finally:
        conn.close()


def month_facts(settings: Settings) -> dict:
    """The newest listed month in the store: how many funds' reports were read, and why the others were not."""
    conn = funds.connect(settings, readonly=True)
    try:
        periods = {r[0] for r in conn.execute("SELECT DISTINCT period FROM report")}
        month = funds.newest_month(conn, periods)
        if not month:
            return {}
        why = Counter((funds.report_status(conn, month) or {}).values())
        read = conn.execute("SELECT COUNT(*) FROM report WHERE period = ?", (month,)).fetchone()[0]
    finally:
        conn.close()
    why["pending"] += why.pop("skipped", 0)             # "skipped" is the default plan's word; this job fetches every fund type
    return {"month": month, "read": read, **{k: why[k] for k in ("unread", "pending", "exempt", "no_file") if why[k]}}


def reports(settings: Settings, now: datetime) -> dict:
    """Newly filed fund reports: list, fetch, read, custody, then the months this store holds."""
    started = time.time()
    minutes = float(os.environ.get("FINSENT_FUNDS_MINUTES") or FETCH_MINUTES)
    out: dict = {"ok": True}
    # 1. KAP: the listing and the files
    try:
        kap = funds.KapFunds(settings)
        listed, tasks = list_and_plan(settings, kap, now.date(), _since())
        out |= {"listed": listed, "to_fetch": len(tasks)}
        if tasks:
            res = funds.fetch_reports(settings, tasks, kap=kap, deadline=started + minutes * 60)
            out |= {"fetched": res["stored"], "not_read": res["failed"]} | {k: res[k] for k in ("left", "paused", "stopped") if k in res}
            if res.get("stopped"):
                out["ok"] = False
    except KapRateLimited as exc:
        log.warning("fund reports: KAP said to slow down: %s", exc)
        out |= {"ok": False, "stopped": "KAP said to slow down (rate limit)"}
    except Exception as exc:  # noqa: BLE001 - what is stored is stored; the other parts still run
        log.exception("fund reports: listing and fetching failed")
        out |= {"ok": False, "reports_error": _error(exc)}
    host.release_lock("kap")                           # the rest asks KAP nothing: kap-now need not wait for it
    # 2. the files that are pictures of pages
    try:
        workers = max(1, int(os.environ.get("FINSENT_FUNDS_OCR_WORKERS") or OCR_WORKERS))
        room = started + (minutes + OCR_MINUTES) * 60 - time.time()
        pictures = funds.ocr_scans(settings, workers=workers, limit=max(0, int(room / OCR_SECONDS)) * workers)
        if pictures.get("skipped"):
            out |= {"ok": False, "pictures_error": pictures["skipped"]}
        elif pictures.get("read"):
            out["pictures"] = pictures["read"]
            out["reread"] = funds.reparse(settings, only_unread=True)["parsed"]
    except Exception as exc:  # noqa: BLE001 - these few reports stay unread
        log.exception("fund reports: reading the picture files failed")
        out |= {"ok": False, "pictures_error": _error(exc)}
    # 3. the custody snapshot the look-through reads a period end against
    try:
        custody = funds.fill_custody(settings)
        if custody.get("skipped"):
            out["custody_skipped"] = custody["skipped"]
        elif custody.get("requested"):
            out["custody"] = custody.get("fetched", 0) + custody.get("empty", 0)
        if custody.get("aborted"):
            out |= {"ok": False, "custody_error": "the custody source stopped answering: the rest is asked by the next run"}
    except Exception as exc:  # noqa: BLE001 - without it the custody share of a holding stays blank
        log.exception("fund reports: the custody snapshots failed")
        out |= {"ok": False, "custody_error": _error(exc)}
    host.release_lock("feed")
    # 4. the serving database: the months this store holds, fund by fund
    try:
        load = funds.load_months(settings, _since(), today=now.date())
        out |= {k: load[k] for k in ("months", "replaced", "removed", "withdrawn", "fund_holdings", "funds", "statuses", "wrote") if k in load}
        if load.get("kept"):
            out |= {"ok": False, "kept": load["kept"]}
        if load.get("wrote"):
            host.mark_pending(settings, "funds-reports")
    except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; the next run loads it
        log.exception("fund reports: the serving load failed")
        out |= {"ok": False, "serving_error": _error(exc)}
    # 5. the older months' lot restatement, after a bonus issue or split since they were loaded: said, not
    # written. The events are inferred (custody lot steps against closes); one wrong one would multiply a
    # stock's lots in every older month, so an operator checks them and runs `finsent funds-restate`.
    try:
        restate = funds.restate_serving(settings, dry_run=True)
        if restate.get("to_update"):
            out["restate_owed"] = len(restate["to_update"])
            log.warning("fund reports: %d older holdings' adj would change (run `finsent funds-restate` after checking the events %s): %s",
                        len(restate["to_update"]), ", ".join(restate.get("events", [])[:20]), ", ".join(restate["to_update"][:20]))
        if restate.get("left"):
            out["restate_left"] = len(restate["left"])
    except Exception as exc:  # noqa: BLE001 - comparisons across a bonus issue stay off until the next run
        log.exception("fund reports: restating the older months' lots failed")
        out |= {"ok": False, "restate_error": _error(exc)}
    try:
        out |= month_facts(settings)
    except Exception as exc:  # noqa: BLE001 - facts for the status line only
        log.warning("fund reports: the store's month could not be summed up: %s", exc)
    return out
