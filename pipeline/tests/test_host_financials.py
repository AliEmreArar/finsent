"""The financials job of the always-on host: it plans from what kap-now stored and what the local
store holds, asks only that, writes what changed, says a version is owed only when it wrote, and
asks nothing (and writes nothing) on an evening without new filings."""
import json
from dataclasses import replace
from datetime import date, datetime

import pytest

from finsent import financials as fin, host, host_financials, mysql_sink
from finsent.config import get_settings

from .serving import Serving
from .test_financials import SERVING_DDL, FakeIsy, Resp, quarters

NOW = datetime(2026, 12, 6, 22, 20)
DISCLOSURES = """
CREATE TABLE disclosures (disclosure_id TEXT PRIMARY KEY, symbol TEXT, published_at TEXT, disclosure_class TEXT, subject TEXT);
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    settings = replace(get_settings(), financials_db_path=str(tmp_path / "financials.db"), financials_interval_s=0.0, sec_interval_s=0.0)
    db = Serving(SERVING_DDL + DISCLOSURES)
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    marks = []
    monkeypatch.setattr(host, "mark_pending", lambda where, reason, now=None: marks.append(reason))
    return settings, db, marks


def sources(monkeypatch, isy_companies: dict, sec_status: int = 200, **isy_kw):
    """İş Yatırım and SEC as sessions behind the module's own clients."""
    isy = FakeIsy(isy_companies, **isy_kw)
    sec_urls = []

    class FakeSec:
        headers = {}

        def get(self, url, params=None, timeout=None):
            sec_urls.append(url)
            if sec_status != 200:
                return Resp(sec_status)
            if url == fin.SEC_TICKERS_URL:
                return Resp(200, json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}))
            return Resp(200, (__import__("pathlib").Path(__file__).parent / "fixtures" / "financials" / "sec_aapl.json").read_text())

    real_isy, real_sec = fin.IsYatirim, fin.Sec
    monkeypatch.setattr(fin, "IsYatirim", lambda settings: real_isy(settings, session=isy))
    monkeypatch.setattr(fin, "Sec", lambda settings: real_sec(settings, session=FakeSec()))
    return isy, sec_urls


def test_the_universe_and_the_filers_come_from_the_serving_database(box, monkeypatch):
    settings, db, _ = box
    from finsent import live
    monkeypatch.setattr(live, "universe", lambda conn, market: ["THYAO", "AKBNK", "X1", "XU100Q7"] if market == "bist" else ["AAPL", "SPX"])
    db.db.executescript("""
        INSERT INTO disclosures VALUES ('kap:1', 'THYAO', '2026-11-10 18:40:00', 'FR', 'Finansal Rapor'),
                                       ('kap:2', 'THYAO', '2026-12-01 18:40:00', 'FR', 'Finansal Rapor'),
                                       ('kap:3', 'AKBNK', '2026-12-02 09:00:00', 'ODA', 'Özel Durum Açıklaması (Genel)'),
                                       ('kap:4', 'MANAS', '2026-12-03 17:00:00', '', 'Finansal Rapor');
    """)
    bist, us, filers = host_financials.serving_inputs(settings, NOW.date())
    assert bist == ["THYAO", "AKBNK"] and us == ["AAPL"]                       # not an index, not a code that is not a stock's
    assert filers == {"THYAO": date(2026, 12, 1), "MANAS": date(2026, 12, 3)}    # the last ten days, a financial report only


def test_an_evening_asks_the_filers_and_the_new_writes_and_the_next_evening_asks_nothing(box, monkeypatch):
    settings, db, marks = box
    isy, sec_urls = sources(monkeypatch, {"THYAO": ("XI_29", quarters("2026-09", 20)), "AKBNK": ("UFRS_K", quarters("2026-09", 20))})
    monkeypatch.setattr(host_financials, "serving_inputs", lambda s, today: (["AKBNK", "THYAO"], ["AAPL"], {"THYAO": date(2026, 12, 5)}))
    monkeypatch.setenv("FINSENT_FINANCIALS_BUDGET", "40")
    out = host_financials.run(settings, NOW)
    assert out["ok"] is True and out["filed"] == 1 and out["us_planned"] == 1 and out["wrote"] is True and marks == ["financials"]
    assert isy.calls[0] == ("THYAO", "XI_29", fin.chunk("2026-09"))           # the company that filed, first
    assert out["requests"] == len(isy.calls) and out["us_requests"] == 2 and len(sec_urls) == 2
    assert out["companies"] == 2 and out["us_companies"] == 1 and out["newest"] == "2026-09" and out["version"].startswith("owed")
    assert db.rows("SELECT COUNT(DISTINCT symbol) FROM financial_summary") == [(3,)]
    assert db.rows("SELECT COUNT(*) FROM financial_periods WHERE symbol = 'THYAO'") == [(20,)]    # five years, filled the first evening
    calls, marks[:] = len(isy.calls), []
    again = host_financials.run(settings, NOW.replace(day=7))
    assert again["ok"] is True and again["planned"] == again["us_planned"] == 0 and len(isy.calls) == calls and marks == []
    assert "requests" not in again and "wrote" not in again and "version" not in again


def test_a_company_listed_two_years_ago_costs_nothing_on_the_next_evenings(box, monkeypatch):
    settings, _, _ = box
    # the real source answers no lines at all for the quarters before a listing, as for a wrong layout
    isy, _ = sources(monkeypatch, {"NEWCO": ("XI_29", quarters("2026-09", 8))}, listed_only=True)
    monkeypatch.setattr(host_financials, "serving_inputs", lambda s, today: (["NEWCO"], [], {}))
    made = []
    real = fin.IsYatirim
    monkeypatch.setattr(fin, "IsYatirim", lambda s: made.append(1) or real(s))
    out = host_financials.run(settings, NOW)
    assert out["ok"] is True and out["requests"] == len(isy.calls) and made == [1]       # one client for every round
    with fin.connect(settings) as conn:
        assert fin.holdings(conn, "bist")["NEWCO"].group == "XI_29"
    calls = len(isy.calls)
    assert host_financials.run(settings, NOW)["planned"] == 0 and len(isy.calls) == calls
    assert host_financials.run(settings, NOW.replace(day=7))["planned"] == 0 and len(isy.calls) == calls


def test_a_company_whose_answer_is_broken_is_asked_once_an_evening(box, monkeypatch):
    settings, _, _ = box
    isy, _ = sources(monkeypatch, {"THYAO": ("XI_29", quarters("2026-09", 20))}, broken=("BAD",))
    monkeypatch.setattr(host_financials, "serving_inputs", lambda s, today: (["BAD", "THYAO"], [], {}))
    out = host_financials.run(settings, NOW)
    assert out["failed"] == 1 and [c[0] for c in isy.calls].count("BAD") == 1             # not again in the later rounds
    calls = len(isy.calls)
    assert host_financials.run(settings, NOW)["planned"] == 0 and len(isy.calls) == calls
    host_financials.run(settings, NOW.replace(day=7))
    assert [c[0] for c in isy.calls].count("BAD") == 2                                    # tomorrow it is asked again


def test_a_source_that_says_stop_is_reported_and_the_store_is_still_loaded(box, monkeypatch):
    settings, db, marks = box
    sources(monkeypatch, {"THYAO": ("XI_29", quarters("2026-09", 4))}, sec_status=429)
    monkeypatch.setattr(host_financials, "serving_inputs", lambda s, today: (["THYAO"], ["AAPL"], {}))
    out = host_financials.run(settings, NOW)
    assert out["ok"] is False and out["stopped"] == "SEC: HTTP 429 from www.sec.gov" and out["wrote"] is True and marks == ["financials"]
    assert host.finished_today({"start": "2026-12-06 22:20:01", "result": "failed", "exit": 2, "summary": out}, NOW.date())   # not asked again today


def test_without_the_serving_database_nothing_is_planned(box, monkeypatch):
    settings, _, marks = box

    def down(s, today):
        raise ConnectionError("the database did not answer")
    monkeypatch.setattr(host_financials, "serving_inputs", down)
    assert host_financials.run(settings, NOW) == {"ok": False, "serving_error": "ConnectionError: the database did not answer"} and marks == []


def test_the_dispatcher_starts_the_job_from_its_module(monkeypatch):
    seen = []
    monkeypatch.setattr(host_financials, "run", lambda settings, now: seen.append(now) or {"ok": True, "planned": 0})
    assert host.MODULE_JOBS["financials"] == ("host_financials", "run")
    assert host.run_job("financials", get_settings(), NOW) == {"ok": True, "planned": 0} and seen == [NOW]
