"""Price and indicator alerts checked on the always-on host: ``finsent alerts-check``.

The app checks a person's alerts only while one of their pages is open (POST /api/alerts/check,
once a minute). A level crossed while every tab was closed, and left again before the next visit,
was never told. This job looks at every active alert after the live prices were written
(``market_live``; RSI from the newest daily bar), with exactly the comparisons of
AlertController::check(), and records each alert that fired as one row of ``alert_events``.

It only adds rows: ``INSERT IGNORE`` keyed by the alert, so running it again, or two runs side by
side, record an alert once, and nothing of ``alerts`` itself is changed here. The app settles an
event into its alert (``active = 0``, ``triggered_at``) when the owner's page next checks, and
shows it then: the bell's badge, the toast and the browser notification.

    finsent alerts-check             # check and record
    finsent alerts-check --dry-run   # what would fire; nothing is written

The host runs it after each live-price job when ``FINSENT_HOST_ALERTS=1`` (host.run_job); off by
default, so turning it on is the owner's decision.
"""
from __future__ import annotations

import logging
from datetime import date, datetime

import pymysql

from . import mysql_sink
from .config import Settings, get_settings
from .live import ISTANBUL

log = logging.getLogger(__name__)

TABLE = "alert_events"
DDL = """CREATE TABLE IF NOT EXISTS alert_events (
    alert_id    BIGINT      NOT NULL PRIMARY KEY,
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    value       DOUBLE      NOT NULL,
    fired_at    TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_alert_events_owner (owner)
) ENGINE=InnoDB"""


def hit(kind: str, level: float, current: float) -> bool:
    """Whether an alert of ``kind`` set at ``level`` fires at ``current`` (as AlertController::check()).
    A day's move is compared by its size: rows stored with a sign before the app dropped it read the same."""
    if kind in ("price_above", "rsi_above"):
        return current > level
    if kind in ("price_below", "rsi_below"):
        return current < level
    if kind == "change_above":
        return current >= abs(level)
    if kind == "change_below":
        return current <= -abs(level)
    return False


def current_value(kind: str, live: dict | None, rsi: float | None, today: date) -> float | None:
    """The number an alert is compared with, or None when there is none to trust.

    A price is the symbol's live price, however old: the last price is the price. A day's change
    is only today's: before the session opens the live row still carries yesterday's move, and an
    alert set this morning for "a fall of 5% today" must not fire on it. RSI is the newest daily value."""
    if kind.startswith("rsi"):
        return float(rsi) if rsi is not None else None
    if not live or live.get("price") is None:
        return None
    if kind.startswith("price"):
        return float(live["price"])
    bar = live.get("bar_time")
    if live.get("change_pct") is None or bar is None or str(bar)[:10] != today.isoformat():     # a DATETIME, or its text
        return None
    return float(live["change_pct"])


def evaluate(alerts: list[dict], live: dict[str, dict], rsi: dict[str, float | None], today: date) -> list[dict]:
    """The alerts that fire now, each with the value that crossed its level (pure; tested)."""
    out = []
    for a in alerts:
        cur = current_value(str(a["kind"]), live.get(a["symbol"]), rsi.get(a["symbol"]), today)
        if cur is not None and hit(str(a["kind"]), float(a["value"]), cur):
            out.append({"alert_id": int(a["id"]), "owner": a["owner"] or "", "symbol": a["symbol"], "kind": a["kind"],
                        "level": float(a["value"]), "value": round(cur, 6)})
    return out


def _rows(cur) -> list[dict]:
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _missing(exc: Exception) -> bool:
    return isinstance(exc, pymysql.err.ProgrammingError) and bool(exc.args) and exc.args[0] == 1146


def check(conn, today: date, dry_run: bool = False) -> dict:
    """Every active alert without a recorded event, against the latest prices; the hits recorded."""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT a.id, a.owner, a.symbol, a.kind, a.value FROM alerts a "
                        "LEFT JOIN alert_events e ON e.alert_id = a.id WHERE a.active = 1 AND e.alert_id IS NULL")
            alerts = _rows(cur)
    except Exception as exc:  # noqa: BLE001 - a database without the events table yet: every active alert is a candidate
        if not _missing(exc):
            raise
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT id, owner, symbol, kind, value FROM alerts WHERE active = 1")
            alerts = _rows(cur)
    if not alerts:
        conn.commit()
        return {"active": 0, "fired": 0}
    symbols = sorted({a["symbol"] for a in alerts})
    marks = ",".join(["%s"] * len(symbols))
    with conn.cursor() as cur:
        cur.execute(f"SELECT symbol, price, change_pct, bar_time FROM market_live WHERE symbol IN ({marks})", symbols)
        live = {r["symbol"]: r for r in _rows(cur)}
        rsi: dict[str, float | None] = {}
        for s in sorted({a["symbol"] for a in alerts if str(a["kind"]).startswith("rsi")}):
            cur.execute("SELECT rsi_14 FROM market_daily WHERE symbol = %s ORDER BY trade_date DESC LIMIT 1", (s,))
            row = cur.fetchone()
            rsi[s] = row[0] if row else None
    conn.commit()                              # the reads' snapshot ends before the write
    fired = evaluate(alerts, live, rsi, today)
    out = {"active": len(alerts), "fired": len(fired)}
    if dry_run:
        return out | {"dry_run": True, "would_fire": [{k: f[k] for k in ("alert_id", "symbol", "kind", "level", "value")} for f in fired]}
    if fired:
        ensure_table(conn)
        with conn.cursor() as cur:
            cur.executemany(f"INSERT IGNORE INTO {TABLE} (alert_id, owner, value) VALUES (%s, %s, %s)",
                            [(f["alert_id"], f["owner"], f["value"]) for f in fired])
        conn.commit()
    return out


def ensure_table(conn) -> None:
    """``alert_events`` where the database does not have it yet (the host's schema step makes it too). Asked with a read first."""
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT 1 FROM {TABLE} LIMIT 1")
            cur.fetchall()
    except Exception as exc:  # noqa: BLE001 - only a missing table is made here
        if not _missing(exc):
            raise
        with conn.cursor() as cur:
            cur.execute(DDL)
    conn.commit()


def run(settings: Settings | None = None, dry_run: bool = False, now: datetime | None = None) -> dict:
    """CLI entry point. The answer is one small object for a log line."""
    settings = settings or get_settings()
    today = (now or datetime.now(ISTANBUL)).date()
    with mysql_sink.connect(settings) as conn:
        try:
            return {"ok": True} | check(conn, today, dry_run)
        except Exception as exc:  # noqa: BLE001 - a database without alerts (never set up) is no failure of the live job
            if _missing(exc):
                return {"ok": True, "active": 0, "fired": 0, "note": "no alerts table"}
            raise
