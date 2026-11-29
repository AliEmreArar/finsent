"""FinSent live KAP feed.

Every 15 minutes while Borsa Istanbul is open: ask KAP for today's disclosure list (one request),
keep what has not been seen, score it with the LLM and load it into the serving DB, so news shows
up in the app during the day instead of after the close.

The evening DAG (``finsent_ingest``, 19:30) remains the complete daily run: prices, patterns,
forecasts, the model basket, custody data. This one stops at 18:45 so the two never ask KAP or
write the dedup index at the same time.

The DAG is created paused: it calls the LLM during the day, so switching it on is the user's
decision (Airflow UI, or ``airflow dags unpause finsent_live``). Left off, nothing is lost: the
evening run picks up the same disclosures.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowSkipException

TZ = pendulum.timezone("Europe/Istanbul")


@dag(
    dag_id="finsent_live",
    description="KAP disclosures during the session: list -> dedup -> sentiment -> MySQL, every 15 minutes",
    schedule="*/15 9-18 * * 1-5",
    start_date=datetime(2026, 11, 1, tzinfo=TZ),
    catchup=False,
    max_active_runs=1,
    is_paused_upon_creation=True,       # opt-in: it calls the LLM during the day; switch it on in the Airflow UI
    default_args={"owner": "finsent", "retries": 0, "execution_timeout": timedelta(minutes=10)},
    tags=["finsent", "live"],
)
def finsent_live():

    @task
    def kap_now(**context) -> dict:
        from finsent import jobs
        from finsent.config import get_settings
        from finsent.quality import expected_trading_days

        day = context["data_interval_end"].in_timezone(TZ).date()
        if not expected_trading_days(day, day):
            raise AirflowSkipException(f"{day} is not a BIST trading day")
        run_id = context["run_id"].replace(":", "_").replace("+", "_")
        return jobs.live_kap(get_settings(), day, run_id)

    kap_now()


finsent_live()
