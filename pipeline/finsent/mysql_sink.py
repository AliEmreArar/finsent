"""Idempotent upserts into the MySQL serving database used by the PHP app."""
from __future__ import annotations

import json
import logging
import math
import os
import time
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pymysql

from .config import Settings

log = logging.getLogger(__name__)


APP_TIME_ZONE = "+03:00"         # the app's clock (Istanbul): what NOW() and TIMESTAMP columns mean everywhere in it


def connect_options(settings: Settings) -> tuple[dict, str | None]:
    """What ``connect`` adds for a serving database that is not on this machine, and the time zone
    it sets for the session (None: the server's own is kept). Pure: tested without a database.

    With MYSQL_TLS=1, or a CA file named in MYSQL_SSL_CA, the connection is encrypted and the
    server's certificate and host name are checked (certifi's bundle unless a file is named), the
    way ``cloud.connect_target`` reaches the cloud database. Such a server keeps its clock in UTC,
    so the session is put on the app's clock: a TIMESTAMP written through it reads the same on the
    always-on copy as at home. MYSQL_TIME_ZONE names another offset, and sets one without TLS too.
    With none of the three set nothing changes: a plain connection in the server's own zone."""
    tls = settings.mysql_tls or bool(settings.mysql_ssl_ca)
    extra: dict = {}
    if tls:
        ca = settings.mysql_ssl_ca
        if not ca:
            import certifi
            ca = certifi.where()
        extra = {"ssl_ca": ca, "ssl_verify_cert": True, "ssl_verify_identity": True,
                 "connect_timeout": 20, "read_timeout": 600, "write_timeout": 600}
    zone = settings.mysql_time_zone or (APP_TIME_ZONE if tls else None)
    return extra, zone


class NotLocal(RuntimeError):
    """A command that empties tables was pointed at a serving database that is not this machine's
    own (the always-on copy's): refused before any connection was opened."""


def remote_target(settings: Settings, env: dict | None = None) -> str | None:
    """Why the serving database the settings name is not a local one, or None when it is one.
    Pure: tested without a database.

    On the always-on host ``scripts/server/env.sh`` points MYSQL_* at the cloud database itself
    (FINSENT_TARGET=cloud, MYSQL_TLS=1), so a command typed in such a shell acts on the data every
    visitor sees. Any one sign is enough: the target's name, TLS, or the cloud database's own address."""
    env = os.environ if env is None else env
    if (env.get("FINSENT_TARGET") or "").strip().lower() == "cloud":
        return "FINSENT_TARGET=cloud: this shell's MYSQL_* name the cloud database (scripts/server/env.sh)"
    if settings.mysql_tls or settings.mysql_ssl_ca:
        return "the serving database is reached over TLS (MYSQL_TLS / MYSQL_SSL_CA): it is not on this machine"

    def host(name) -> str:
        name = str(name or "").strip().lower().rstrip(".")
        return "127.0.0.1" if name in ("localhost", "::1") else name

    cloud_host = host(env.get("FINSENT_CLOUD_DB_HOST"))
    if cloud_host and cloud_host == host(settings.mysql_host) and int(env.get("FINSENT_CLOUD_DB_PORT") or 4000) == int(settings.mysql_port):
        return "MYSQL_HOST and MYSQL_PORT are the cloud database's own (FINSENT_CLOUD_DB_HOST)"
    return None


def require_local(settings: Settings, what: str, allow_remote: bool = False, env: dict | None = None) -> None:
    """Called first by the commands that empty serving tables (``seed``, ``reset-disclosures``):
    raises ``NotLocal`` when the settings name the always-on copy's database, unless the caller
    said in so many words that this is meant (``--allow-remote``)."""
    reason = None if allow_remote else remote_target(settings, env)
    if reason:
        raise NotLocal(f"{what} empties tables of the serving database, and {reason}. Nothing was done. "
                       "Run it in a shell whose MYSQL_* name the local database; to empty the remote one on purpose, add --allow-remote.")


CONNECT_TRIES = 3                # a serving database across the internet: a connection that fails to open is tried again
CONNECT_PAUSE_S = 5.0
REFUSED_LOGIN = (1044, 1045, 1049)       # no right to the database, a wrong password, no such database: trying again cannot help


def open_connection(settings: Settings, wait=time.sleep):
    """A connection to the serving database, not committed or closed for the caller (``connect`` does both).

    To a database reached over TLS the opening is tried ``CONNECT_TRIES`` times, a few seconds
    apart: a gateway that drops one handshake would otherwise cost a once-a-day job its day. A
    refused login is not tried again, and a local database fails at once, as before."""
    extra, zone = connect_options(settings)
    tries = CONNECT_TRIES if extra else 1
    for attempt in range(1, tries + 1):
        try:
            conn = pymysql.connect(
                host=settings.mysql_host, port=settings.mysql_port, user=settings.mysql_user,
                password=settings.mysql_password, database=settings.mysql_database,
                charset="utf8mb4", autocommit=False, **extra,
            )
            break
        except pymysql.err.OperationalError as exc:
            if attempt == tries or (exc.args and exc.args[0] in REFUSED_LOGIN):
                raise
            log.warning("serving database: the connection did not open (%s), try %d of %d", str(exc)[:120], attempt, tries)
            wait(CONNECT_PAUSE_S * attempt)
    if zone:
        with conn.cursor() as cur:
            cur.execute("SET time_zone = %s", (zone,))
    return conn


def quiet_rollback(conn) -> None:
    """A rollback in an error handler. On a connection the server has dropped the rollback itself
    raises (``InterfaceError (0, '')``), which would replace the error that says what happened;
    there is nothing to roll back on a dead connection anyway."""
    try:
        conn.rollback()
    except pymysql.err.Error as exc:
        log.info("serving database: rollback on a lost connection (%s)", str(exc)[:80])


@contextmanager
def connect(settings: Settings):
    conn = open_connection(settings)
    try:
        yield conn
        conn.commit()
    except Exception:
        quiet_rollback(conn)
        raise
    finally:
        try:
            conn.close()
        except pymysql.err.Error:              # already closed by the failure above: the error on its way out is the one to show
            pass


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, np.ndarray):  # list columns come back from parquet as arrays
        v = v.tolist()
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime().replace(tzinfo=None)
    if v is pd.NaT:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):  # numpy scalar
        return v.item()
    return v


def upsert(conn, table: str, df: pd.DataFrame, columns: list[str], batch: int = 2000) -> int:
    if df.empty:
        return 0
    cols = ", ".join(f"`{c}`" for c in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    updates = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in columns)
    sql = f"INSERT INTO `{table}` ({cols}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {updates}"
    rows = [tuple(_clean(v) for v in rec) for rec in df[columns].itertuples(index=False, name=None)]
    with conn.cursor() as cur:
        for i in range(0, len(rows), batch):
            cur.executemany(sql, rows[i:i + batch])
    log.info("upserted %d rows into %s", len(rows), table)
    return len(rows)


MARKET_COLS = ["symbol", "trade_date", "open", "high", "low", "close", "volume_try",
               "market_cap_try", "bist100", "usd_try", "pct_change", "rsi_14", "macd",
               "macd_signal", "macd_hist", "sma_50", "sma_200", "bb_lower", "bb_mid",
               "bb_upper", "open_is_estimated", "source"]
DISCLOSURE_COLS = ["disclosure_id", "disclosure_index", "symbol", "company_title", "published_at",
                   "disclosure_class", "subject", "summary", "body", "url", "source", "content_hash"]
SENTIMENT_COLS = ["disclosure_id", "provider", "model", "label", "score", "confidence",
                  "event_type", "key_points", "rationale"]
EVENT_COLS = ["disclosure_id", "symbol", "event_date", "ret_1d", "ret_3d", "ret_5d",
              "car_1d", "car_3d", "car_5d", "pre_car_5d"]
PATTERN_COLS = ["symbol", "trade_date", "pattern", "category", "direction", "strength", "detail"]


def record_run(conn, run_id: str, task: str, start, end, status: str, stats: dict) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "REPLACE INTO pipeline_runs (run_id, task, window_start, window_end, status, stats) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (run_id, task, start, end, status, json.dumps(stats, default=str)),
        )


def record_dq(conn, run_id: str, report: dict) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "REPLACE INTO dq_reports (run_id, dataset, window_start, window_end, status, rows_checked, report) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (run_id, report["dataset"], report["window_start"], report["window_end"],
             report["status"], report["rows"], json.dumps(report, default=str)),
        )
SOCIAL_COLS = ["symbol", "as_of", "window_start", "window_end", "label", "score", "bullish_share",
               "bearish_share", "post_volume", "summary", "themes", "notable_posts", "citations",
               "provider", "model", "posts_fetched", "cost_usd"]
