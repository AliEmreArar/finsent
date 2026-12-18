"""Alerts checked on the always-on host (finsent/alerts.py): the comparisons of AlertController::check(),
a day's change only from today's bar, and events that are only ever added, once per alert."""
from datetime import date, datetime

from finsent import alerts, host

from .serving import Serving

DDL = """
CREATE TABLE alerts (id INTEGER PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', symbol TEXT, kind TEXT, value REAL,
                     note TEXT, active INTEGER NOT NULL DEFAULT 1, triggered_at TEXT, triggered_value REAL);
CREATE TABLE alert_events (alert_id INTEGER PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', value REAL NOT NULL,
                           fired_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE market_live (symbol TEXT PRIMARY KEY, market TEXT, price REAL, change_pct REAL, bar_time TEXT);
CREATE TABLE market_daily (symbol TEXT, trade_date TEXT, rsi_14 REAL, PRIMARY KEY (symbol, trade_date));
"""
TODAY = date(2026, 12, 18)


def test_the_comparisons_are_the_apps():
    assert alerts.hit("price_above", 300, 300.5) and not alerts.hit("price_above", 300, 300)
    assert alerts.hit("price_below", 300, 299.9) and not alerts.hit("price_below", 300, 300)
    assert alerts.hit("rsi_above", 70, 71) and alerts.hit("rsi_below", 30, 29)
    assert alerts.hit("change_above", 5, 5.0) and not alerts.hit("change_above", 5, 4.9)
    assert alerts.hit("change_below", 5, -5.0) and alerts.hit("change_below", -5, -6)        # a row stored with a sign reads the same
    assert not alerts.hit("change_below", 5, 5.0)
    assert not alerts.hit("unknown", 1, 2)


def test_a_days_change_counts_only_from_todays_bar_a_price_from_any():
    yesterday = {"price": 290, "change_pct": -6.0, "bar_time": datetime(2026, 12, 17, 18, 5)}
    today = {"price": 290, "change_pct": -6.0, "bar_time": datetime(2026, 12, 18, 10, 15)}
    assert alerts.current_value("change_below", yesterday, None, TODAY) is None       # before the session: yesterday's move
    assert alerts.current_value("change_below", today, None, TODAY) == -6.0
    assert alerts.current_value("price_below", yesterday, None, TODAY) == 290.0
    assert alerts.current_value("price_below", None, None, TODAY) is None
    assert alerts.current_value("rsi_above", None, 72.5, TODAY) == 72.5
    assert alerts.current_value("rsi_above", today, None, TODAY) is None


def _db():
    db = Serving(DDL)
    db.db.executescript("""
        INSERT INTO alerts (id, owner, symbol, kind, value) VALUES
            (1, 'ayse@example.test', 'THYAO', 'price_above', 300),
            (2, 'ayse@example.test', 'THYAO', 'price_below', 250),
            (3, '', 'BTCUSDT', 'change_below', 5),
            (4, 'can@example.test', 'GARAN', 'rsi_above', 70),
            (5, 'can@example.test', 'ASELS', 'price_above', 10);
        INSERT INTO alerts (id, owner, symbol, kind, value, active) VALUES (6, '', 'THYAO', 'price_above', 100, 0);
        INSERT INTO market_live VALUES ('THYAO', 'bist', 310.25, 1.2, '2026-12-18 11:00:00'),
                                       ('BTCUSDT', 'crypto', 90000, -7.5, '2026-12-18 11:02:00');
        INSERT INTO market_daily VALUES ('GARAN', '2026-12-16', 80), ('GARAN', '2026-12-17', 71.5);
    """)
    return db


def test_a_dry_run_says_what_would_fire_and_writes_nothing():
    db = _db()
    out = alerts.check(db, TODAY, dry_run=True)
    assert out["active"] == 5 and out["fired"] == 3
    assert [f["alert_id"] for f in out["would_fire"]] == [1, 3, 4]     # ASELS has no live row; the inactive alert 6 is not looked at
    assert db.rows("SELECT COUNT(*) FROM alert_events") == [(0,)]


def test_hits_are_added_once_and_the_alerts_themselves_are_never_changed():
    db = _db()
    before = db.rows("SELECT * FROM alerts ORDER BY id")
    assert alerts.check(db, TODAY) == {"active": 5, "fired": 3}
    assert db.rows("SELECT alert_id, owner, value FROM alert_events ORDER BY alert_id") == [
        (1, "ayse@example.test", 310.25), (3, "", -7.5), (4, "can@example.test", 71.5)]
    assert db.rows("SELECT * FROM alerts ORDER BY id") == before
    # again: the recorded ones are not candidates any more, and nothing is written twice
    assert alerts.check(db, TODAY) == {"active": 2, "fired": 0}
    assert db.rows("SELECT COUNT(*) FROM alert_events") == [(3,)]
    assert not [s for s in db.statements if s.lstrip().upper().startswith(("UPDATE", "DELETE", "REPLACE"))]


def test_the_live_jobs_check_alerts_only_when_the_owner_turned_it_on():
    assert host.host_alerts({}) is False
    assert host.host_alerts({"FINSENT_HOST_ALERTS": "0"}) is False
    assert host.host_alerts({"FINSENT_HOST_ALERTS": " 1 "}) is True


def test_a_live_job_runs_the_check_after_writing_prices(monkeypatch):
    from finsent import live

    calls = []
    monkeypatch.setattr(live, "run", lambda settings, markets: {"ok": True, "markets": {markets[0]: {"n": 12}}})
    monkeypatch.setattr(host, "alerts_check", lambda settings: calls.append(1) or {"ok": True, "active": 2, "fired": 1})
    monkeypatch.setenv("FINSENT_HOST_ALERTS", "1")
    out = host.run_job("live-crypto", settings=object())
    assert calls == [1] and out["ok"] and out["alerts"]["fired"] == 1
    monkeypatch.setenv("FINSENT_HOST_ALERTS", "")
    out = host.run_job("live-crypto", settings=object())
    assert calls == [1] and "alerts" not in out
