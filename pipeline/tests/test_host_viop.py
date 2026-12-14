"""The viop job of the always-on host: the evening's bulletin and the sessions the store lacks, one
Yahoo request for BIST 30's close, the write of what changed, one data version of its own when a
new session was written (else a version owed), and what makes a second try the same evening."""
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from finsent import host, host_viop, market_refresh, mysql_sink, viop, world
from finsent.config import Settings, get_settings

from .serving import Serving
from .test_viop import D09, D10, D11, SERVING_DDL, Site, bulletin, edit_row

NOW = datetime(2026, 12, 10, 20, 25)
LATER = datetime(2026, 12, 10, 21, 55)
PRICES = """
INSERT INTO market_daily VALUES ('THYAO', '2026-12-10', 314.0, 51.0929, 'yahoo'), ('AKBNK', '2026-12-10', 60.0, 51.0929, 'yahoo'),
                                ('GARAN', '2026-12-10', 120.0, 51.0929, 'yahoo');
"""


def paths(settings: Settings, tmp_path) -> Settings:
    return replace(settings, viop_db_path=str(tmp_path / "market" / "viop.db"), viop_interval_s=0.0, viop_since="", viop_history_days=20,
                   lake_dir=str(tmp_path / "lake"))


@pytest.fixture
def box(tmp_path, monkeypatch):
    """The exchange's site and Yahoo behind the module's own clients, the serving database, the host's version calls."""
    monkeypatch.setattr(viop, "MIN_ROWS", 2)
    monkeypatch.setattr(viop, "MIN_FUTURES", 1)
    monkeypatch.delenv("FINSENT_LOCK_FDS", raising=False)
    monkeypatch.delenv("FINSENT_CLOUD_DB_HOST", raising=False)
    db = Serving(SERVING_DDL)
    db.db.executescript(PRICES)
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    b = SimpleNamespace(settings=paths(replace(get_settings(), viop_announce=True), tmp_path), db=db, site=Site(), yahoo=[],
                        bars=[(D10.isoformat(), 13600.0, 13700.0, 13550.0, 13660.0, 1000, None)], yahoo_error=None,
                        sessions={D10}, announced=[], warmed=[], owed=[])
    real = viop.Http

    def http(user_agent, interval, session=None):
        client = real(user_agent, interval, session=b.site)
        client.interval = 0.0
        return client

    def bars(client, ticker, start, now, open_session):
        b.yahoo.append((ticker, start))
        if b.yahoo_error:
            raise b.yahoo_error
        return b.bars

    monkeypatch.setattr(viop, "Http", http)
    monkeypatch.setattr(market_refresh, "_bars", bars)
    monkeypatch.setattr(host, "is_session", lambda s, day, now, conn=None: (True, "the stored bars") if day.weekday() < 5 else (False, "a weekend"))
    monkeypatch.setattr(host, "stored_sessions", lambda s, since: set(b.sessions))
    monkeypatch.setattr(host, "mark_now", lambda s, lake=None: b.announced.append(1) or "20261210202641")
    monkeypatch.setattr(host, "warm_copy", lambda: b.warmed.append(1) or {"stored": 27, "already": 0})
    monkeypatch.setattr(host, "mark_pending", lambda where, reason, now=None: b.owed.append(reason) or "state/pending/x.json")
    return b


def second_try_due(out: dict, day: date = D10) -> bool:
    """What ``finsent-job.sh viop --if-not-done`` asks after a run that ended with ``out``."""
    code = 0 if out.get("ok") is not False and not out.get("errors") else 2
    return not host.finished_today({"start": f"{day} 20:25:01", "result": "ok" if code == 0 else "failed", "exit": code, "summary": out}, day)


def test_a_first_evening_fetches_writes_and_announces_and_the_next_asks_nothing(box):
    box.site.answers[D10] = bulletin(D10)
    out = host_viop.run(box.settings, NOW)
    assert out["ok"] is True and out["bulletin"] == "stored" and (out["asked"], out["stored"], out["closed"], out["failed"]) == (1, 1, [], [])
    assert box.site.urls == ["https://www.borsaistanbul.com/data/vadeli/viop_20261210.csv"] and box.yahoo == [("XU030.IS", D10 - timedelta(days=7))]
    assert box.site.headers["User-Agent"] == "finsent/1.0 (personal research project)"
    assert (out["written"], out["newest"], out["futures"], out["options"], out["assets"]) == (1, "2026-12-10", 60, 141, 14)
    assert out["spots"] == {"XU030": "yahoo", "USDTRY": "usd_try", "stocks": 1, "rejected": 0} and out["history_left"] == 0
    assert box.announced == [1] and box.warmed == [1] and box.owed == [] and out["mark"]["data_version"] == "20261210202641"
    assert out["warm"]["stored"] == 27 and "version" not in out and not {"n", "new", "session", "changed"} & set(out)
    assert box.db.rows("SELECT basis FROM viop_assets WHERE asset = 'XU030' AND trade_date = '2026-12-10'") == [(pytest.approx(0.017057, abs=1e-6),)]
    note = host._note(out)
    assert "bülten alındı" in note and "1 gün yazıldı" in note and "sürüm yenilendi" in note
    assert not second_try_due(out)
    again = host_viop.run(box.settings, LATER)
    assert again["ok"] is True and again["bulletin"] == "held" and (again["asked"], again["stored"], again["written"]) == (0, 0, 0)
    assert len(box.site.urls) == 1 and len(box.yahoo) == 1 and box.announced == [1] and box.owed == [] and "mark" not in again


def test_a_bulletin_not_there_yet_is_owed_and_tried_again(box):
    out = host_viop.run(box.settings, NOW)
    assert out["ok"] is False and out["owed"] == ["2026-12-10"] and out["bulletin"] == "not published" and (out["asked"], out["stored"]) == (1, 0)
    assert host.finished_today({"start": "2026-12-10 20:25:01", "result": "failed", "exit": 2, "summary": out}, D10) is False
    assert "bülten henüz yayımlanmadı" in host._note(out) and box.announced == []
    box.site.answers[D10] = bulletin(D10)
    again = host_viop.run(box.settings, LATER)
    assert again["ok"] is True and again["bulletin"] == "stored" and again["written"] == 1 and box.announced == [1] and not second_try_due(again)
    assert len(box.yahoo) == 1                                                              # the first try kept the spot


def test_a_refusal_stops_the_day(box):
    box.sessions = {date(2026, 12, 8), D09, D10}
    box.site.answers = {D10: 429, D09: bulletin(D09)}
    out = host_viop.run(box.settings, NOW)
    assert out["ok"] is False and out["bulletin"] == "refused" and out["asked"] == 1 and len(box.site.urls) == 1
    assert out["stopped"] == "Borsa İstanbul HTTP 429 yanıtı verdi; bugün başka istek yapılmadı"
    assert host.finished_today({"start": "2026-12-10 20:25:01", "result": "failed", "exit": 2, "summary": out}, D10) is True
    assert host._note(out).startswith("durdu: Borsa İstanbul HTTP 429")
    box.sessions |= {D11}
    box.site.answers = {D09: bulletin(D09), D10: bulletin(D10)}
    later = host_viop.run(box.settings, datetime(2026, 12, 11, 20, 25))                     # within the pause: today's file only
    assert box.site.urls[1:] == ["https://www.borsaistanbul.com/data/vadeli/viop_20261211.csv"] and later["owed"] == ["2026-12-11"]
    week = host_viop.run(box.settings, datetime(2026, 12, 18, 20, 25))                     # a week later: the missing days again
    assert {u[-12:-4] for u in box.site.urls[2:]} >= {"20261210", "20261209", "20261208"} and week["stored"] == 2


def test_not_a_trading_day_asks_nothing(box):
    out = host_viop.run(box.settings, datetime(2026, 12, 12, 20, 25))
    assert out == {"ok": True, "skipped": "not a trading day (a weekend)"}
    assert box.site.urls == [] and box.yahoo == [] and not (box.announced or box.owed)
    assert host._note(out) == "atlandı: hafta sonu, işlem günü değil"


def test_a_yahoo_failure_still_loads_the_bulletin(box):
    box.site.answers[D10] = bulletin(D10)
    box.yahoo_error = world.RateLimited("HTTP 429")
    out = host_viop.run(box.settings, NOW)
    assert out["ok"] is True and out["spot_error"] == "Yahoo yavaşla dedi (XU030)" and out["written"] == 1 and out["spots"]["XU030"] is None
    row = box.db.rows("SELECT spot, basis, cal_carry FROM viop_assets WHERE asset = 'XU030' AND trade_date = '2026-12-10'")[0]
    assert row[:2] == (None, None) and row[2] == pytest.approx(0.311579, abs=1e-6)        # the calendar spread is still there
    assert not second_try_due(out)
    box.yahoo_error, box.bars = None, []
    again = host_viop.run(box.settings, LATER)                                              # it asks again for the day that lacks it
    assert again["spot_error"] == "XU030.IS: Yahoo bu kodu tanımadı" and len(box.yahoo) == 2


def test_history_within_its_budget_newest_first(box):
    box.settings = replace(box.settings, viop_history_days=2)
    box.sessions = {date(2026, 11, 2) + timedelta(days=n) for n in range(39) if (date(2026, 11, 2) + timedelta(days=n)).weekday() < 5}
    box.site.answers = {D10: bulletin(D10), D09: bulletin(D09)}
    out = host_viop.run(box.settings, NOW)
    asked = [date(int(u[-12:-8]), int(u[-8:-6]), int(u[-6:-4])) for u in box.site.urls]
    recent = sorted((d for d in box.sessions if D10 - timedelta(days=10) <= d), reverse=True)
    older = sorted((d for d in box.sessions if d < D10 - timedelta(days=10)), reverse=True)
    assert asked == recent + older[:2] and asked[0] == D10                                 # today, the last ten days, then two older ones
    assert out["stored"] == 2 and len(out["closed"]) == len(asked) - 2 and out["ok"] is True       # 404 with a later file held: no session
    assert out["history_left"] == len(older) - 2 and out["written"] == 2
    assert box.announced == [1] and box.owed == []


def test_history_only_writes_leave_the_version_owed(box):
    box.site.answers = {D10: bulletin(D10), D09: bulletin(D09)}
    host_viop.run(box.settings, NOW)
    box.announced.clear()
    box.sessions = {D09, D10}                                                               # the price stores now know the day before
    out = host_viop.run(box.settings, LATER)
    assert out["bulletin"] == "held" and out["stored"] == 1 and out["written"] == 1 and out["newest"] == "2026-12-10"
    assert box.owed == ["viop"] and box.announced == [] and out["version"].startswith("owed: the next evening / viop")
    assert "sürümü sıradaki iş bırakır" in host._note(out)


def test_announce_off_leaves_the_version_owed(box, monkeypatch, tmp_path):
    monkeypatch.setenv("FINSENT_VIOP_ANNOUNCE", "0")
    settings = paths(Settings(), tmp_path)
    assert settings.viop_announce is False
    box.site.answers[D10] = bulletin(D10)
    out = host_viop.run(settings, NOW)
    assert out["ok"] is True and out["written"] == 1 and box.owed == ["viop"] and box.announced == [] and "mark" not in out


def test_a_serving_error_keeps_the_store_and_the_next_run_loads_without_asking(box, monkeypatch):
    box.site.answers[D10] = bulletin(D10)
    good = mysql_sink.connect

    def unreachable(settings):
        raise RuntimeError("(2013, 'Lost connection to MySQL server during query')")

    monkeypatch.setattr(mysql_sink, "connect", unreachable)
    out = host_viop.run(box.settings, NOW)
    assert out["ok"] is False and out["serving_error"].startswith("RuntimeError: (2013") and out["bulletin"] == "stored"
    assert second_try_due(out) and box.announced == [] and "written" not in out
    conn = viop.connect(box.settings)
    assert viop.held_days(conn) == [D10]
    conn.close()
    monkeypatch.setattr(mysql_sink, "connect", good)
    again = host_viop.run(box.settings, LATER)
    assert again["ok"] is True and again["asked"] == 0 and again["bulletin"] == "held" and again["written"] == 1
    assert len(box.site.urls) == 1 and box.announced == [1]


def test_a_bulletin_the_parser_refuses_is_aborted(box):
    box.site.answers[D10] = edit_row(bulletin(D10), "F_XU0301226", "SETTLEMENT PRICE", "13.893,5")   # passes check, not parse
    out = host_viop.run(box.settings, NOW)
    assert out["ok"] is False and out["aborted"] == "bülten biçimi tanınmadı: 2026-12-10" and out["bulletin"] == "stored"
    assert not second_try_due(out) and out["written"] == 0                                 # fix the parser, then viop-load --all
    assert host._note(out) == "bülten biçimi tanınmadı: 2026-12-10 · bülten alındı"       # what the Sistem page and durum.sh show
    conn = viop.connect(box.settings)
    assert "not a number" in conn.execute("SELECT error FROM bulletin WHERE day = '2026-12-10'").fetchone()[0]
    conn.close()


@pytest.mark.parametrize("today", ["down", "late", "stored"])
def test_failures_in_a_row_end_the_day_only_once_todays_file_is_in(box, monkeypatch, today):
    """The history still filling (three older sessions planned), each of their requests fails: the
    run stops asking. While today's own file is owed (its request failed too, or it is not there
    yet) that must not end the day: the 21:55 try asks for it again."""
    monkeypatch.setattr(time, "sleep", lambda s: None)                                     # the client's pauses between retries
    older = [D09, date(2026, 12, 8), date(2026, 12, 7)]
    box.sessions = {D10, *older}
    box.site.answers = {d: 503 for d in older} | {D10: {"down": ConnectionError("reset"), "late": 404, "stored": bulletin(D10)}[today]}
    out = host_viop.run(box.settings, NOW)
    said = out.get("aborted") or out.get("cut_short")
    assert out["ok"] is False and said.startswith("3 istek üst üste başarısız: viop_2026120") and "HTTP 503" in said
    assert out["bulletin"] == {"down": "failed", "late": "not published", "stored": "stored"}[today]
    if today == "stored":                                                                  # nothing owed today: the older days wait for tomorrow
        assert "cut_short" not in out and not second_try_due(out)
        assert "3 istek üst üste başarısız · bülten alındı" in host._note(out) and out["written"] == 1
        return
    assert "aborted" not in out and second_try_due(out)
    assert out.get("owed") == ["2026-12-10"] if today == "late" else out["error"] == "viop_20261210.csv: ConnectionError: reset"
    box.site.answers[D10] = bulletin(D10)
    again = host_viop.run(box.settings, LATER)
    assert again["bulletin"] == "stored" and again["written"] == 1 and box.site.urls.count(viop.url(D10)) == {"down": 4, "late": 2}[today]
    assert box.announced == [1]


def test_a_busy_store_is_an_error_tried_again(box):
    box.site.answers[D10] = bulletin(D10)
    with viop.store_lock(box.settings):
        out = host_viop.run(box.settings, NOW)
    assert out == {"ok": False, "error": "another viop run is using the store (viop.db.lock)"}
    assert second_try_due(out) and box.site.urls == [] and box.yahoo == []
    assert host._note(out) == "hata: başka bir VİOP işi depoyu kullanıyor"
    assert host_viop.run(box.settings, LATER)["bulletin"] == "stored"


def test_the_job_is_dispatched(box):
    assert host.MODULE_JOBS["viop"] == ("host_viop", "run") and "viop" in host.JOBS
    assert host.run_job("viop", box.settings, datetime(2026, 12, 13, 20, 25)) == {"ok": True, "skipped": "not a trading day (a weekend)"}
    box.site.answers[D10] = bulletin(D10)
    assert host.run_job("viop", box.settings, NOW)["bulletin"] == "stored"
