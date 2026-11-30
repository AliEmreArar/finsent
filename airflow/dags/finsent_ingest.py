"""FinSent ingestion DAG.

Yahoo refresh -> market data + KAP disclosures -> S3 raw zone (dedup +
data-quality gates) -> LLM sentiment (Grok/Claude/lexicon) + pattern detection
-> MySQL serving DB -> Grok X-search social sentiment + daily market brief
-> lakehouse DAG.

Scheduled on weekdays after Borsa Istanbul closes. For backfills trigger it
manually with params, e.g. ``{"start": "2025-06-02", "end": "2025-11-21"}``.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowSkipException
from airflow.models.param import Param
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

TZ = pendulum.timezone("Europe/Istanbul")

DEFAULT_ARGS = {
    "owner": "finsent",
    "retries": 3,
    "retry_delay": timedelta(minutes=2),
    "retry_exponential_backoff": True,
    "max_retry_delay": timedelta(minutes=30),
    "execution_timeout": timedelta(hours=2),
}


def _window(context) -> tuple[date, date]:
    params = context["params"]
    if params.get("start") and params.get("end"):
        return date.fromisoformat(params["start"]), date.fromisoformat(params["end"])
    day = context["data_interval_end"].in_timezone(TZ).date()
    return day, day


def _run_id(context) -> str:
    return context["run_id"].replace(":", "_").replace("+", "_")


@dag(
    dag_id="finsent_ingest",
    description="Market data + KAP disclosures -> S3 -> sentiment/patterns -> MySQL",
    schedule="30 19 * * 1-5",
    start_date=datetime(2025, 1, 1, tzinfo=TZ),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    params={
        "start": Param(None, type=["null", "string"], format="date", description="window start (backfill)"),
        "end": Param(None, type=["null", "string"], format="date", description="window end (backfill)"),
        "trigger_lakehouse": Param(True, type="boolean"),
        "grok_search": Param(True, type="boolean",
                             description="run Grok X/web search tasks (only for windows ending in the last 3 days)"),
    },
    tags=["finsent", "ingestion"],
)
def finsent_ingest():

    @task
    def plan_window(**context) -> dict:
        from finsent.quality import expected_trading_days

        start, end = _window(context)
        if not expected_trading_days(start, end):
            raise AirflowSkipException(f"no BIST trading day in {start}..{end}")
        params = context["params"]
        return {"start": start.isoformat(), "end": end.isoformat(), "run_id": _run_id(context),
                "scheduled": not (params.get("start") and params.get("end"))}

    @task
    def refresh_market(win: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.refresh_market(get_settings(), date.fromisoformat(win["start"]),
                                   date.fromisoformat(win["end"]), win["run_id"])

    @task(retries=0, execution_timeout=timedelta(hours=5))
    def catch_up(win: dict, _refresh: dict) -> dict:
        # Days the schedule missed (the stack was switched off, a run failed) are loaded before
        # today's run, the whole gap as one window, so the serving DB has no holes (jobs.catch_up).
        # Explicit backfill windows skip it.
        from finsent import jobs
        from finsent.config import get_settings

        if not win.get("scheduled", True):
            return {"skipped": "explicit window"}
        return jobs.catch_up(get_settings(), date.fromisoformat(win["end"]), win["run_id"])

    @task(retries=1, execution_timeout=timedelta(hours=1), trigger_rule="all_done")
    def takas(win: dict) -> dict:
        # Custody holdings per broker. A session's file is published late in the evening, so a run
        # usually fills the previous session and leaves today's for tomorrow.
        from finsent import takas as tk
        from finsent.config import get_settings

        if date.fromisoformat(win["end"]) < date.today() - timedelta(days=7):
            return {"skipped": "backfill window"}
        return tk.run(get_settings(), date.fromisoformat(win["end"]))

    @task(retries=1, execution_timeout=timedelta(hours=2), trigger_rule="all_done")
    def funds(win: dict) -> dict:
        # Investment funds: the public returns table (one request) and the portfolio reports filed on
        # KAP since the last run (the first days of a month are busy, the rest of it is one listing
        # request). Runs after the custody task: KAP is asked by one task at a time, and the
        # look-through uses the month-end custody snapshot.
        from finsent import funds as fd
        from finsent.config import get_settings

        if date.fromisoformat(win["end"]) < date.today() - timedelta(days=7):
            return {"skipped": "backfill window"}
        return fd.run(get_settings(), date.fromisoformat(win["end"]))

    @task(retries=1, execution_timeout=timedelta(hours=1), trigger_rule="all_done")
    def akd(win: dict) -> dict:
        # Broker distribution: who bought and sold each stock. The finished sessions that are not
        # stored yet (about 60 spaced requests each), then the serving tables. Last in the chain:
        # it uses the feed the custody task uses, one stream of requests at a time. The DAG runs
        # after the close; a session that is still open is never asked.
        from finsent import akd as ak
        from finsent.config import get_settings

        if date.fromisoformat(win["end"]) < date.today() - timedelta(days=7):
            return {"skipped": "backfill window"}
        return ak.run(get_settings(), date.fromisoformat(win["end"]))

    @task
    def ingest_market(win: dict, _refresh: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.ingest_market(get_settings(), date.fromisoformat(win["start"]),
                                  date.fromisoformat(win["end"]), win["run_id"])

    @task
    def ingest_kap(win: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.ingest_disclosures(get_settings(), date.fromisoformat(win["start"]),
                                       date.fromisoformat(win["end"]), win["run_id"])

    @task(retries=2, execution_timeout=timedelta(hours=3))
    def score_sentiment(win: dict, kap_stats: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        # Scores whatever raw files this run_id wrote (a no-op when nothing new was ingested);
        # deciding from the lake rather than from XCom keeps task re-runs safe.
        return jobs.score_sentiment(get_settings(), date.fromisoformat(win["start"]),
                                    date.fromisoformat(win["end"]), win["run_id"])

    @task
    def detect_patterns(win: dict, market_stats: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.detect_patterns(get_settings(), date.fromisoformat(win["start"]),
                                    date.fromisoformat(win["end"]), win["run_id"])

    @task
    def load_serving_db(win: dict, market_stats: dict, kap_stats: dict, _s: dict, _p: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.load_serving_db(get_settings(), date.fromisoformat(win["start"]),
                                    date.fromisoformat(win["end"]), win["run_id"],
                                    {"market": market_stats, "kap": kap_stats})

    @task.short_circuit(ignore_downstream_trigger_rules=False)
    def grok_search_enabled(win: dict, **context) -> bool:
        import os

        recent = date.fromisoformat(win["end"]) >= date.today() - timedelta(days=3)
        return bool(context["params"].get("grok_search", True)) and recent and bool(os.environ.get("XAI_API_KEY"))

    @task(retries=1, execution_timeout=timedelta(hours=1))
    def social_sentiment(win: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.social_sentiment(get_settings(), date.fromisoformat(win["start"]),
                                     date.fromisoformat(win["end"]), win["run_id"])

    @task(retries=1, execution_timeout=timedelta(minutes=30))
    def market_brief(win: dict) -> dict:
        from finsent import jobs
        from finsent.config import get_settings

        return jobs.market_brief(get_settings(), date.fromisoformat(win["start"]),
                                 date.fromisoformat(win["end"]), win["run_id"])

    @task(retries=1, execution_timeout=timedelta(hours=1))
    def direction_forecast(win: dict) -> dict:
        from finsent import forecast
        from finsent.config import get_settings

        if date.fromisoformat(win["end"]) < date.today() - timedelta(days=7):
            return {"skipped": "backfill window - forecasts are for the latest day only"}
        # retrain weekly (about 10 min, ~3 GB); other days reuse the saved models
        return forecast.run(get_settings(), as_of=date.fromisoformat(win["end"]), retrain_after_days=7)

    @task(retries=2)
    def refresh_instruments() -> dict:
        from finsent import instruments

        return instruments.refresh()

    @task(retries=2, execution_timeout=timedelta(minutes=30))
    def gold_forecast(win: dict) -> dict:
        from finsent import gold_forecast as gf

        if date.fromisoformat(win["end"]) < date.today() - timedelta(days=7):
            return {"skipped": "backfill window"}
        path = gf._study_path()
        stale = not path.exists() or (date.today() - date.fromtimestamp(path.stat().st_mtime)).days >= 7
        if not stale:   # a newly added target (e.g. silver) gets its study right away
            stale = not set(gf.TARGETS) <= set(json.loads(path.read_text()))
        if stale:   # weekly walk-forward re-evaluation (a few minutes); daily runs only refit + forecast
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(gf.research(), indent=1, default=float))
        return gf.run()

    @task(retries=2)
    def collect_intraday() -> dict:
        from finsent import intraday
        from finsent.config import get_settings

        return intraday.collect(get_settings())

    @task(retries=2, trigger_rule="all_done")
    def jarvis_push() -> dict:
        # runs after the day's outputs even if a Grok-search step was skipped or failed
        from finsent import jarvis_push as jp
        from finsent.config import get_settings

        return jp.push(get_settings())

    @task(retries=1, execution_timeout=timedelta(minutes=30))
    def paper_follow() -> dict:
        # paper portfolios linked to a saved strategy: apply today's signals at the fresh closes.
        # Strategy code runs in the isolated strategy-runner container, not here.
        from finsent import paper_follow as pf

        return pf.run()

    @task(retries=1, execution_timeout=timedelta(minutes=30), trigger_rule="all_done")
    def kap_topics() -> dict:
        # weekly: which KAP topics move prices and whether anything drifts afterwards
        from finsent import kap_topics as kt
        from finsent import mysql_sink
        from finsent.config import get_settings

        settings = get_settings()
        with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT updated_at FROM research_results WHERE rkey = %s", (kt.RKEY,))
            row = cur.fetchone()
        if row and (date.today() - row[0].date()).days < 7:
            return {"skipped": "fresh", "updated_at": str(row[0])}
        return kt.run(settings)

    @task(retries=1, execution_timeout=timedelta(minutes=45), trigger_rule="all_done")
    def model_basket(win: dict) -> dict:
        # Walk-forward ranking model: today's scores, the basket in force and its evidence; then
        # the paper portfolios that follow the basket (orders only on a session after the signal day).
        from finsent import alpha, basket_follow
        from finsent.config import get_settings

        if date.fromisoformat(win["end"]) < date.today() - timedelta(days=7):
            return {"skipped": "backfill window"}
        out = alpha.run(get_settings(), as_of=date.fromisoformat(win["end"]))
        out["follow"] = basket_follow.run()
        return out

    @task.short_circuit
    def lakehouse_enabled(**context) -> bool:
        return bool(context["params"].get("trigger_lakehouse", True))

    win = plan_window()
    caught_up = catch_up(win, refresh_market(win))
    m = ingest_market(win, caught_up)
    k = ingest_kap(win)
    caught_up >> k          # KAP is asked by one task at a time
    s = score_sentiment(win, k)
    p = detect_patterns(win, m)
    loaded = load_serving_db(win, m, k, s, p)
    loaded >> takas(win) >> funds(win) >> akd(win)

    trigger = TriggerDagRunOperator(
        task_id="trigger_lakehouse",
        trigger_dag_id="finsent_lakehouse",
        conf={"source_run_id": "{{ run_id }}"},
        wait_for_completion=False,
    )
    loaded >> lakehouse_enabled() >> trigger
    fc = direction_forecast(win)
    loaded >> fc
    loaded >> paper_follow()
    # one after the other: each of these loads the full price history (memory)
    fc >> kap_topics() >> model_basket(win)
    win >> collect_intraday()
    gfc = gold_forecast(win)
    win >> refresh_instruments() >> gfc
    gate = grok_search_enabled(win)
    soc, brief = social_sentiment(win), market_brief(win)
    loaded >> gate >> [soc, brief]
    [fc, gfc, soc, brief] >> jarvis_push()


finsent_ingest()
