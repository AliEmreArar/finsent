"""The financial statements job of the always-on host (``host.MODULE_JOBS``, scripts/server/finsent-job.sh).

financials   every evening at 22:20. Reports arrive in filing windows (a quarter's within 40 to 70
             days after it ends, banks' sooner, a few late filers after that), so most evenings
             there is nothing to ask and the job makes no request at all. What it asks, at most
             ``FINSENT_FINANCIALS_BUDGET`` requests to İş Yatırım (300 by default, three seconds
             apart: a quarter of an hour on the busiest evening of a season):

             - the companies that filed a financial report with KAP in the last ten days (the
               ``disclosures`` table kap-now fills all day: no KAP request of its own) and whose
               newest quarter the store lacks;
             - the known companies that still lack the quarter whose deadlines have all passed;
             - companies never asked yet (a new listing, or the first evenings on a new host), then
               the older quarters of the last five years a company lacks, a few at a time, so the
               history fills in over the first evenings without a backfill by hand.

             A company whose request failed is not asked again that evening (nor after three
             failures in a week: ``financials.resting``); the budget and the deadline are looked at
             before every request. İş Yatırım stops ten minutes before ``FINSENT_FINANCIALS_MINUTES``
             are over and SEC at the end, so the load always has time before the wrapper's hour.

             Then up to ``FINSENT_FINANCIALS_US_PER_RUN`` US companies whose next 10-Q or 10-K is due
             (SEC company facts, one request each, a second apart), and the store into the serving
             database: what is new or changed only (``financials.load_serving``).

It leaves no data version: a job that wrote says so (``host.mark_pending``) and the next of evening
/ morning / daily-world leaves one for everything that waited.

A result is one flat object. ``ok`` is false when a part failed (``*_error``) and when a source said
to slow down (``stopped``) or kept failing (``aborted``): that source is not asked again before
tomorrow's run.
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import date, datetime, timedelta

from . import financials, host
from .config import Settings

log = logging.getLogger(__name__)

BUDGET = 300                 # İş Yatırım requests per run (FINSENT_FINANCIALS_BUDGET)
US_PER_RUN = 40              # SEC requests per run (FINSENT_FINANCIALS_US_PER_RUN)
MINUTES = 40                 # fetching stops after this long (FINSENT_FINANCIALS_MINUTES); the wrapper's limit is an hour
SEC_SHARE = 600              # ... İş Yatırım's part ends this many seconds before (at most a quarter of it): SEC's time is inside it
ROUNDS = 4                   # plan-and-fetch rounds per run (a company's layout is found in one, its history asked in the next)
FILED_SUBJECT = "Finansal Rapor"
STOCK = re.compile(r"[A-Z0-9]{3,6}")
SOURCES = {"bist": "İş Yatırım", "us": "SEC"}


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


def _int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name) or default))
    except ValueError:
        return default


def serving_inputs(settings: Settings, today: date) -> tuple[list[str], list[str], dict[str, date]]:
    """(Borsa İstanbul symbols, US symbols, the companies that filed a financial report with KAP
    lately and the day of the newest one), from the serving database: the symbols with daily bars
    in the last days (``live.universe``), and the ``disclosures`` rows of the last
    ``financials.FILED_DAYS`` days whose class is a financial report (a range of the published_at index)."""
    from . import live, mysql_sink, world

    with mysql_sink.connect(settings) as conn:
        bist = [s for s in live.universe(conn, "bist") if STOCK.fullmatch(s)]
        us = [s for s in live.universe(conn, "us") if s not in world.US_INDEX]
        with conn.cursor() as cur:
            cur.execute("""SELECT symbol, MAX(published_at) FROM disclosures
                            WHERE published_at >= %s AND (disclosure_class = 'FR' OR subject = %s) GROUP BY symbol""",
                        (today - timedelta(days=financials.FILED_DAYS), FILED_SUBJECT))
            filers = {}
            for symbol, at in cur.fetchall():
                day = at.date() if isinstance(at, datetime) else date.fromisoformat(str(at)[:10])
                filers[str(symbol).upper()] = day
        conn.commit()
    return bist, us, filers


def plan(settings: Settings, today: date, bist: list[str], us: list[str], filers: dict[str, date],
         budget: int = BUDGET, us_per_run: int = US_PER_RUN) -> tuple[list[financials.Task], list[financials.Task]]:
    """The requests of one round: ``financials.plan_bist`` and ``financials.plan_us`` on what the store holds."""
    with financials.connect(settings) as conn:
        held_bist, held_us = financials.holdings(conn, "bist"), financials.holdings(conn, "us")
    return (financials.plan_bist(today, bist, filers, held_bist, budget=budget),
            financials.plan_us(today, us, held_us, per_run=us_per_run))


def _said(out: dict, res: dict, market: str) -> None:
    """A source's "stop" or "kept failing" into the result, under the two names ``host.finished_today`` reads."""
    for k in ("stopped", "aborted"):
        if res.get(k):
            said = f"{SOURCES[market]}: {res[k]}"
            out |= {"ok": False, k: f"{out[k]}; {said}" if out.get(k) else said}


def run(settings: Settings, now: datetime) -> dict:
    """Plan, fetch (İş Yatırım, then SEC), load what changed into the serving database."""
    started = time.time()
    today = now.date()
    budget, us_per_run = _int("FINSENT_FINANCIALS_BUDGET", BUDGET), _int("FINSENT_FINANCIALS_US_PER_RUN", US_PER_RUN)
    # Both sources fetch inside the job's minutes: İş Yatırım stops SEC_SHARE seconds before the end and
    # SEC at the end, so with a request that hangs to its last retry the load into the serving database
    # still has a quarter of an hour before the wrapper's limit (an hour) ends the job
    span = _int("FINSENT_FINANCIALS_MINUTES", MINUTES) * 60
    deadline = started + span
    bist_deadline = deadline - min(SEC_SHARE, span / 4)
    out: dict = {"ok": True}
    try:
        bist, us, filers = serving_inputs(settings, today)
    except Exception as exc:  # noqa: BLE001 - without the universe nothing can be planned; the store stays as it is
        log.exception("financials: the serving database could not be read")
        return {"ok": False, "serving_error": _error(exc)}
    out["filed"] = len(filers)
    # Borsa İstanbul in rounds: a company's layout is found in one round, its older quarters are planned
    # in the next; the budget, the deadline or a source that says stop end it
    us_tasks = plan(settings, today, [], us, {}, 0, us_per_run)[1]
    out["us_planned"] = len(us_tasks)
    used = planned = rounds = 0
    totals: dict[str, int] = {}
    isy = None                                         # one client for every round: it keeps the interval between them
    while used < budget and rounds < ROUNDS and time.time() < bist_deadline:
        tasks = plan(settings, today, bist, [], filers, budget - used, 0)[0]
        if not tasks:
            break
        planned += len(tasks)
        rounds += 1
        try:
            isy = isy or financials.IsYatirim(settings)
            res = financials.fetch(settings, tasks, isy=isy, budget=budget - used, deadline=bist_deadline, today=today)
        except Exception as exc:  # noqa: BLE001 - what is stored is stored; SEC and the load still run
            log.exception("financials: fetching from İş Yatırım failed")
            out |= {"ok": False, "bist_error": _error(exc)}
            break
        used += res["requests"]
        for k in ("requests", "stored", "none", "failed"):
            totals[k] = totals.get(k, 0) + res.get(k, 0)
        totals["left"] = res.get("left", 0)
        _said(out, res, "bist")
        if res.get("stopped") or res.get("aborted") or not res["requests"]:
            break
    out["planned"] = planned
    out |= {k: v for k, v in totals.items() if v}
    if us_tasks:
        try:                                           # SEC: the job's last minutes, forty requests a second apart
            res = financials.fetch(settings, us_tasks, sec=financials.Sec(settings), budget=us_per_run, deadline=deadline, today=today)
            out |= {f"us_{k}": res[k] for k in ("requests", "stored", "none", "failed", "left") if res.get(k)}
            _said(out, res, "us")
        except Exception as exc:  # noqa: BLE001 - what is stored is stored; the load still runs
            log.exception("financials: fetching from SEC failed")
            out |= {"ok": False, "us_error": _error(exc)}
    try:
        res = financials.load_serving(settings, today=today)
        out |= {k: res[k] for k in ("periods", "lines", "summaries", "wrote") if res.get(k)}
        if res.get("wrote"):
            host.mark_pending(settings, "financials")
    except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; the next run loads it
        log.exception("financials: the serving load failed")
        out |= {"ok": False, "serving_error": _error(exc)}
    try:
        st = financials.status(settings)
        out |= {"companies": st.get("bist", {}).get("companies", 0), "us_companies": st.get("us", {}).get("companies", 0),
                "newest": st.get("bist", {}).get("newest")}
    except Exception as exc:  # noqa: BLE001 - facts for the status line only
        log.warning("financials: the store could not be summed up: %s", exc)
    if out.get("wrote") or out.get("periods") or out.get("summaries"):
        out["version"] = "owed: the next evening / morning / daily-world job leaves it"
    return out
