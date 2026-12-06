"""The always-on host's jobs (finsent.host): asking the data what day it is, the data version
that changes at most once an hour, and the KAP passes against a folder lake and a stand-in
serving database, with the sample disclosures and the offline scorer (no network)."""
from dataclasses import replace
from datetime import date, datetime, timezone
from unittest import mock

import pytest

from finsent import cloud, host, jobs, kap, lake_rebuild, mysql_sink
from finsent.config import Settings
from finsent.storage import Lake

from .conftest import make_market
from .serving import Serving

DDL = """
CREATE TABLE app_settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE api_cache (k TEXT PRIMARY KEY, stamp TEXT, body TEXT);
CREATE TABLE market_daily (symbol TEXT, trade_date TEXT, source TEXT, PRIMARY KEY (symbol, trade_date));
CREATE TABLE companies (symbol TEXT PRIMARY KEY, title TEXT);
CREATE TABLE disclosures (disclosure_id TEXT PRIMARY KEY, disclosure_index INT, symbol TEXT, company_title TEXT, published_at TEXT,
                          disclosure_class TEXT, subject TEXT, summary TEXT, body TEXT, url TEXT, source TEXT, content_hash TEXT UNIQUE);
CREATE TABLE disclosure_sentiment (disclosure_id TEXT, provider TEXT, model TEXT, label TEXT, score REAL, confidence REAL, event_type TEXT,
                                   key_points TEXT, rationale TEXT, PRIMARY KEY (disclosure_id, provider));
CREATE TABLE event_returns (disclosure_id TEXT PRIMARY KEY, symbol TEXT, event_date TEXT, ret_1d REAL, ret_3d REAL, ret_5d REAL,
                            car_1d REAL, car_3d REAL, car_5d REAL, pre_car_5d REAL);
CREATE TABLE patterns (symbol TEXT, trade_date TEXT, pattern TEXT, category TEXT, direction TEXT, strength REAL, detail TEXT,
                       PRIMARY KEY (symbol, trade_date, pattern, direction));
CREATE TABLE pipeline_runs (run_id TEXT, task TEXT, window_start TEXT, window_end TEXT, status TEXT, stats TEXT, PRIMARY KEY (run_id, task));
CREATE TABLE dq_reports (run_id TEXT, dataset TEXT, window_start TEXT, window_end TEXT, status TEXT, rows_checked INT, report TEXT,
                         PRIMARY KEY (run_id, dataset));
"""
D1, D2, D3 = date(2025, 11, 18), date(2025, 11, 19), date(2025, 11, 20)        # Tuesday to Thursday, with sample disclosures
NOW = datetime(2025, 11, 20, 19, 10)


# --------------------------------------------------------------------------- pure pieces
def test_run_ids_are_fixed_width_and_never_start_one_another():
    ids = [host.run_id(k, NOW) for k in ("now", "eve", "gap", "soc", "brf")]
    assert len({len(i) for i in ids}) == 1 and len(set(ids)) == 5
    assert host.run_id("now", NOW) == "now__20251120T191000"


def test_new_york_is_asked_in_its_own_time_summer_and_winter():
    utc = lambda *a: datetime(*a, tzinfo=timezone.utc)  # noqa: E731
    assert host.us_open(utc(2026, 12, 7, 14, 30)) and not host.us_open(utc(2026, 12, 7, 14, 29))      # winter: 09:30 is 14:30 UTC
    assert host.us_open(utc(2026, 12, 7, 21, 30)) and not host.us_open(utc(2026, 12, 7, 21, 45))      # once after the 16:00 close
    assert host.us_open(utc(2026, 7, 6, 13, 30)) and not host.us_open(utc(2026, 7, 6, 20, 45))        # summer: an hour earlier
    assert not host.us_open(utc(2026, 12, 5, 16, 0)) and not host.us_open(utc(2026, 12, 6, 16, 0))    # a weekend
    assert host.us_open(utc(2026, 12, 4, 20, 59)) and not host.us_open(utc(2026, 12, 5, 0, 30))


def test_the_quotes_say_whether_today_is_a_session():
    at = lambda h, m: datetime(2026, 12, 7, h, m)  # noqa: E731
    assert host.session_today("2026-12-07", at(10, 31), at(10, 45)) is True
    # fetched today, well after the open, and the newest bars are Friday's: no session today
    assert host.session_today("2026-12-04", at(10, 30), at(10, 45)) is False
    # too early to tell, or the quotes job has not run today: unknown
    assert host.session_today("2026-12-04", at(10, 0), at(10, 5)) is None
    assert host.session_today("2026-12-04", datetime(2026, 12, 4, 18, 30), at(12, 0)) is None
    assert host.session_today(None, None, at(12, 0)) is None


def test_the_stored_bars_say_whether_a_past_day_was_a_session():
    sessions = {date(2026, 12, 2), date(2026, 12, 4)}
    assert host.session_past(date(2026, 12, 4), sessions) is True
    assert host.session_past(date(2026, 12, 3), sessions) is False             # later bars are there, this day's are not
    assert host.session_past(date(2026, 12, 7), sessions) is None and host.session_past(date(2026, 12, 7), set()) is None


def test_a_day_is_a_session_by_the_data_first_and_the_calendar_last(monkeypatch):
    monkeypatch.setattr(host, "stored_sessions", lambda s, since: {date(2026, 10, 28), date(2026, 10, 30)})
    s = Settings()
    assert host.is_session(s, date(2026, 10, 31), NOW) == (False, "a weekend")
    assert host.is_session(s, date(2026, 10, 30), NOW) == (True, "the stored bars")
    assert host.is_session(s, date(2026, 10, 29), NOW) == (False, "the stored bars")
    assert host.is_session(s, date(2026, 11, 2), NOW) == (True, "the calendar")
    monkeypatch.setattr(host, "stored_sessions", lambda s, since: set())
    assert host.is_session(s, date(2026, 10, 29), NOW) == (False, "the calendar")          # Republic Day, from the list
    monkeypatch.setattr(host, "live_state", lambda conn: ("2026-12-04", datetime(2026, 12, 7, 11, 0)))
    assert host.is_session(s, date(2026, 12, 7), datetime(2026, 12, 7, 11, 15), conn=object()) == (False, "the delayed quotes")
    monkeypatch.setattr(host, "live_state", lambda conn: ("2026-12-07", datetime(2026, 12, 7, 11, 0)))
    assert host.is_session(s, date(2026, 12, 7), datetime(2026, 12, 7, 11, 15), conn=object()) == (True, "the delayed quotes")


def test_sessions_without_a_complete_pass_are_found_a_week_back():
    sessions = {date(2026, 11, 20), date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)}
    done = {"2026-11-30", "2026-12-02"}
    assert host.days_without_pass(sessions, done, date(2026, 12, 4), 7) == [date(2026, 11, 27), date(2026, 12, 1), date(2026, 12, 3)]
    assert host.days_without_pass(sessions, done, date(2026, 12, 4), 1) == [date(2026, 12, 3)]
    assert host.days_without_pass(sessions, done | {"2026-11-27", "2026-12-01", "2026-12-03"}, date(2026, 12, 4), 7) == []


def test_a_day_has_its_complete_pass_only_once_a_pass_ran_after_it_ended():
    """The 19:10 pass of a day used to record the day as done, so what was published later that
    evening (a fifth of a weekday's disclosures) was never asked for again."""
    mon, tue, wed = date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9)
    sessions = {date(2026, 12, 4), mon, tue}
    assert host.passes_done(sessions, mon, mon, today=mon) == set()                          # Monday evening: Monday is not over
    assert host.days_without_pass(sessions, {"2026-12-04"}, tue, host.FILL_DAYS) == [mon]    # so Tuesday's pass looks back at it
    assert host.passes_done(sessions, mon, tue, today=tue) == {"2026-12-07"}                 # and then it is done; Tuesday is not yet
    assert host.days_without_pass(sessions | {wed}, {"2026-12-04", "2026-12-07"}, wed, host.FILL_DAYS) == [tue]
    assert host.passes_done(sessions, date(2026, 12, 4), tue, today=date(2026, 12, 12)) == {"2026-12-04", "2026-12-07", "2026-12-08"}     # days from the past, asked later
    assert host.passes_done(set(), mon, mon, today=tue) == {"2026-12-07"}                    # a day the stores do not know as a session yet


def test_a_new_data_version_at_most_once_an_hour_and_never_forgotten():
    now = datetime(2026, 12, 7, 8, 0, 0)                                       # UTC, as the version is
    assert host.mark_due(False, False, "20261207073000", now) == (False, False)            # nothing arrived
    assert host.mark_due(True, False, "20261207065900", now) == (True, False)              # the last one is an hour old
    assert host.mark_due(True, False, "20261207073000", now) == (False, True)              # too soon: owed
    assert host.mark_due(False, True, "20261207073000", now) == (False, True)              # still owed
    assert host.mark_due(False, True, "20261207070000", now) == (True, False)              # paid, an hour after the last
    assert host.mark_due(True, False, None, now) == (True, False) and host.mark_due(True, False, "not a time", now) == (True, False)
    assert host.mark_due(True, False, "20261207073000", now, minutes=0) == (True, False)


def test_patterns_are_sent_for_the_days_the_serving_database_lacks():
    assert host.patterns_to_send({"2026-12-03": 70, "2026-12-04": 64}, {"2026-12-03": 70}) == ["2026-12-04"]
    assert host.patterns_to_send({"2026-12-03": 70}, {"2026-12-03": 12}) == ["2026-12-03"]
    assert host.patterns_to_send({"2026-12-03": 70}, {"2026-12-03": 71, "2026-12-02": 5}) == []


def test_a_result_fits_one_log_line():
    out = host.brief({"ok": True, "kap": {"dq_report": {"big": 1}, "new": 3}, "days": [str(i) for i in range(40)], "note": "x" * 500, "day": D1})
    assert out["kap"] == {"new": 3} and out["days"] == {"n": 40, "first": "0", "last": "39"} and len(out["note"]) == 161 and out["day"] == "2025-11-18"


# --------------------------------------------------------------------------- the KAP passes
@pytest.fixture
def world(tmp_path, monkeypatch):
    """A host: a folder lake, a stand-in serving database that already holds D1's disclosures, the
    sample KAP source, a made-up market."""
    for name in ("history.db", "updates.db", "world.db"):
        (tmp_path / name).write_bytes(b"")
    settings = replace(Settings(), lake_dir=str(tmp_path / "lake"), kap_mode="sample", market_sqlite_path=str(tmp_path / "history.db"),
                       market_updates_path=str(tmp_path / "updates.db"), world_db_path=str(tmp_path / "world.db"), dq_min_symbols_per_day=1)
    db = Serving(DDL)
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    monkeypatch.setattr(lake_rebuild, "connect", db.connect)
    mk = make_market(symbols=("ASELS", "THYAO", "GARAN"), start="2025-06-02", days=140)
    monkeypatch.setattr("finsent.market.extract_market", lambda s, a, b, symbols=None: mk[(mk.trade_date >= a) & (mk.trade_date <= b)])
    monkeypatch.setattr("finsent.market.list_symbols", lambda s: None)
    monkeypatch.setattr(host, "stored_sessions", lambda s, since: {d for d in (D1, D2, D3) if d >= since})
    first = kap.extract_disclosures(settings, D1, D1)
    mysql_sink.upsert(db, "disclosures", first, mysql_sink.DISCLOSURE_COLS)
    db.db.execute("INSERT INTO market_daily VALUES ('THYAO', '2025-11-20', 'yahoo')")
    db.commit()
    return settings, db, len(first)


def test_bootstrap_refuses_an_empty_target_and_primes_the_lake_once(world):
    settings, db, n = world
    empty = Serving(DDL)
    with mock.patch.object(mysql_sink, "connect", empty.connect):
        out = host.bootstrap(settings, now=NOW)
    assert out["ok"] is False and "no price rows" in out["error"] and Lake(settings).list_keys("") == []

    with pytest.raises(host.NotPrimed):
        host.kap_now(settings, D1, now=NOW, force=True)        # a job before the bootstrap would score what is already there: refused
    out = host.bootstrap(settings, now=NOW)
    assert out["ok"] and out["lake"]["index_ids"] == n and out["lake"]["disclosures"] == n and out["world"] == {"store": "there"}
    assert out["lake"]["kept_from_lake"] == 0
    lake = Lake(settings)
    assert len(lake.get_json("state/kap_dedup_index.json")["ids"]) == n
    state = host.load_state(lake)
    assert state["target"] == host.target_id(settings) and state["complete"] == {str(D1): "primed"}
    assert host.bootstrap(settings, now=NOW)["lake"]["primed"] == "already"                # again: nothing is rewritten
    # another serving database: the lake is not its, and a job says so
    with pytest.raises(host.NotPrimed):
        host.kap_now(replace(settings, mysql_host="elsewhere"), D1, now=NOW, force=True)


def test_a_lake_that_served_another_target_keeps_what_it_paid_for(world, monkeypatch):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    first = host.kap_day(settings, D2, now=NOW, fill_days=0)                  # this host's own pass of D2: fetched, scored, loaded
    assert first["kap"]["new"] > 0 and first["loaded"]["added"] == first["kap"]["new"]
    # the cloud database arrives: it holds D1 only
    other = Serving(DDL)
    mysql_sink.upsert(other, "disclosures", kap.extract_disclosures(settings, D1, D1), mysql_sink.DISCLOSURE_COLS)
    other.db.execute("INSERT INTO market_daily VALUES ('THYAO', '2025-11-20', 'yahoo')")
    other.commit()
    monkeypatch.setattr(mysql_sink, "connect", other.connect)
    monkeypatch.setattr(lake_rebuild, "connect", other.connect)
    cloud_settings = replace(settings, mysql_host="gateway.example.com")
    out = host.bootstrap(cloud_settings, now=NOW)
    assert (out["lake"]["index_ids"], out["lake"]["kept_from_lake"]) == (n, first["kap"]["new"]), out
    assert host.load_state(Lake(settings))["complete"] == {str(D1): "primed", str(D2): first_run_id(Lake(settings), D2)}
    # the next pass scores only what is new that day, and D2 arrives in the new target from the lake, scores and all
    scored = []
    real = jobs.score_sentiment
    monkeypatch.setattr(jobs, "score_sentiment", lambda s, a, b, rid: scored.append((str(a), str(b))) or real(s, a, b, rid))
    out = host.kap_day(cloud_settings, D3, now=NOW)
    assert scored == [("2025-11-20", "2025-11-20")] and "gap" not in out
    assert out["loaded"]["added"] == first["kap"]["new"] + out["kap"]["new"] and out["changed"]
    assert other.rows("SELECT COUNT(*) FROM disclosures") == [(n + first["kap"]["new"] + out["kap"]["new"],)]
    assert other.rows("SELECT COUNT(*) FROM disclosure_sentiment") == [(first["kap"]["new"] + out["kap"]["new"],)]


def first_run_id(lake, day):
    return host.load_state(lake)["complete"][str(day)]


def test_what_the_target_already_holds_is_not_fetched_or_scored_again(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    with mock.patch.object(jobs, "score_sentiment", side_effect=AssertionError("nothing is new: nothing to score")):
        out = host.kap_now(settings, D1, now=NOW, force=True)
    assert out["ok"] and out["new"] == 0 and out["fetched"] == n and "data_version" not in out
    assert db.rows("SELECT COUNT(*) FROM disclosure_sentiment") == [(0,)]


def test_kap_now_loads_what_is_new_and_marks_at_most_once_an_hour(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    out = host.kap_now(settings, D2, now=NOW, force=True)
    assert out["new"] > 0 and out["scored"] == out["new"] == out["loaded"] and out["provider"] == "lexicon"
    assert db.rows("SELECT COUNT(*) FROM disclosures WHERE published_at >= '2025-11-19'") == [(out["new"],)]
    assert db.rows("SELECT COUNT(*) FROM event_returns") == [(out["new"],)]
    first = out["data_version"]
    assert first == cloud.setting(db, cloud.VERSION_KEY)
    # a second arrival minutes later is loaded, but the version waits; nothing is forgotten
    out = host.kap_now(settings, D3, now=NOW, force=True)
    assert out["new"] > 0 and "data_version" not in out and cloud.setting(db, cloud.VERSION_KEY) == first
    assert host.load_state(Lake(settings))["mark_pending"] is True
    # the evening leaves the version that was owed
    host.mark_now(settings, Lake(settings))
    assert host.load_state(Lake(settings))["mark_pending"] is False
    # the same day again: all of it is known
    again = host.kap_now(settings, D3, now=NOW, force=True)
    assert again["new"] == 0


def test_a_silent_fall_back_to_the_offline_scorer_is_reported(world, monkeypatch):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    # an LLM is configured, yet the rows come back scored by the lexicon (what the analyzers do when the model does not answer)
    monkeypatch.setattr(host, "llm_wanted", lambda s: True)
    out = host.kap_now(settings, D2, now=NOW, force=True)
    assert out["ok"] is False and out["lexicon_fallbacks"] == out["new"] > 0 and out["loaded"] == out["new"]      # loaded all the same
    out = host.kap_day(settings, D3, now=NOW, fill_days=0)
    assert out["ok"] is False and out["lexicon_fallbacks"] == out["kap"]["new"] > 0
    monkeypatch.setattr(host, "llm_wanted", lambda s: False)                                                       # no LLM wanted: nothing to report
    assert "lexicon_fallbacks" not in host.kap_now(settings, D1, now=NOW, force=True)


def test_kap_now_leaves_a_day_that_is_not_a_session(world, monkeypatch):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    with mock.patch.object(jobs, "live_kap", side_effect=AssertionError("not asked")):
        out = host.kap_now(settings, date(2025, 11, 22), now=NOW)                          # a Saturday
        assert out == {"ok": True, "day": "2025-11-22", "skipped": "not a trading day (a weekend)"}
        monkeypatch.setattr(host, "stored_sessions", lambda s, since: {D1, D3})
        assert "the stored bars" in host.kap_now(settings, D2, now=NOW)["skipped"]


def test_the_evening_pass_fills_missed_sessions_as_one_list_only_window(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    seen = []
    real = jobs.ingest_disclosures

    def spy(s, a, b, rid):
        seen.append((str(a), str(b), s.kap_fetch_body, rid[:3]))
        return real(s, a, b, rid)

    with mock.patch.object(jobs, "ingest_disclosures", side_effect=spy):
        out = host.kap_day(settings, D3, now=NOW)
    # D2 had no pass: asked as a window of its own without texts; then the day itself, the normal way
    assert seen == [("2025-11-19", "2025-11-19", "none", "gap"), ("2025-11-20", "2025-11-20", settings.kap_fetch_body, "eve")]
    assert out["ok"] and out["gap"]["window"] == "2025-11-19..2025-11-19" and out["gap"]["new"] > 0 and out["kap"]["new"] > 0
    assert out["changed"] and out["loaded"]["window"] == "2025-11-10..2025-11-20"
    total = n + out["gap"]["new"] + out["kap"]["new"]
    assert db.rows("SELECT COUNT(*) FROM disclosures") == [(total,)]
    assert db.rows("SELECT COUNT(*) FROM disclosure_sentiment") == [(out["gap"]["new"] + out["kap"]["new"],)]
    # event returns are measured again for every day of the window, the primed one too
    assert db.rows("SELECT COUNT(*) FROM event_returns") == [(total,)]
    assert db.rows("SELECT COUNT(*) FROM patterns")[0][0] == out["patterns"]["rows"] > 0
    assert db.rows("SELECT task, status FROM pipeline_runs") == [("load_serving_db", "success")]
    assert set(host.load_state(Lake(settings))["complete"]) == {str(D1), str(D2)}       # D3 itself is not over: tomorrow's pass asks its list again

    # the next evening run of the same day: nothing is new, nothing is asked for the days that had their pass
    seen.clear()
    with mock.patch.object(jobs, "ingest_disclosures", side_effect=spy):
        again = host.kap_day(settings, D3, now=NOW)
    assert [s[:2] for s in seen] == [("2025-11-20", "2025-11-20")] and again["kap"]["new"] == 0 and "gap" not in again
    assert again["patterns"]["rows"] == 0 and not again["changed"]
    # a row another writer removed comes back with the reload
    db.db.execute("DELETE FROM disclosures WHERE published_at >= '2025-11-19' AND published_at < '2025-11-20'")
    host.kap_day(settings, D3, now=NOW)
    assert db.rows("SELECT COUNT(*) FROM disclosures") == [(total,)]
    # the pass of the next day: D3's list is asked once more, as a window without texts (what was published after 19:10)
    seen.clear()
    with mock.patch.object(jobs, "ingest_disclosures", side_effect=spy):
        nxt = host.kap_day(settings, date(2025, 11, 21), now=datetime(2025, 11, 21, 19, 10))
    assert seen[0] == ("2025-11-20", "2025-11-20", "none", "gap") and nxt["gap"]["new"] == 0          # nothing was late in the sample: nothing is scored
    assert str(D3) in host.load_state(Lake(settings))["complete"] and "2025-11-21" not in host.load_state(Lake(settings))["complete"]


def test_an_explicit_window_is_one_request_run_without_texts(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    seen = []
    real = jobs.ingest_disclosures
    with mock.patch.object(jobs, "ingest_disclosures", side_effect=lambda s, a, b, rid: (seen.append((str(a), str(b), s.kap_fetch_body)), real(s, a, b, rid))[1]):
        out = host.kap_day(settings, D3, start=date(2025, 11, 12), now=NOW, texts=False, fill_days=0)
    assert seen == [("2025-11-12", "2025-11-19", "none"), ("2025-11-20", "2025-11-20", "none")]
    assert out["gap"]["window"] == "2025-11-12..2025-11-19" and out["loaded"]["window"] == "2025-11-10..2025-11-20"


def test_x_and_the_brief_are_not_asked_twice_for_a_day(world, monkeypatch):
    settings, db, n = world
    db.db.executescript("CREATE TABLE social_sentiment (symbol TEXT, as_of TEXT); CREATE TABLE market_briefs (as_of TEXT PRIMARY KEY);")
    calls = []
    monkeypatch.setattr(jobs, "social_sentiment", lambda s, a, b, rid: calls.append(("social", s.social_symbols)) or {"symbols": 2})
    monkeypatch.setattr(jobs, "market_brief", lambda s, a, b, rid: calls.append(("brief", str(b))) or {"as_of": str(b)})
    assert host.social_now(settings, D3) == {"symbols": 2} and host.brief_now(settings, D3) == {"as_of": str(D3)}
    db.db.executemany("INSERT INTO social_sentiment VALUES (?, ?)", [(f"S{i}", str(D3)) for i in range(settings.social_top_n)])
    db.db.execute("INSERT INTO market_briefs VALUES (?)", (str(D3),))
    assert "already" in host.social_now(settings, D3)["skipped"] and "already" in host.brief_now(settings, D3)["skipped"]
    # named stocks are asked whatever is there (the owner's own choice), and so is --force
    assert host.social_now(settings, D3, symbols="THYAO,GARAN") == {"symbols": 2} and host.brief_now(settings, D3, force=True)
    assert calls == [("social", ""), ("brief", str(D3)), ("social", "THYAO,GARAN"), ("brief", str(D3))]


def test_live_us_makes_no_request_when_new_york_is_closed(monkeypatch):
    from finsent import live

    monkeypatch.setattr(live, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no request when closed")))
    out = host.run_job("live-us", Settings(), now=datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc))
    assert out == {"ok": True, "skipped": "closed: New York is not in session"}
    monkeypatch.setattr(live, "run", lambda s, markets: {"ok": True, "at": "x", "markets": {"us": {"n": 503, "session": "open"}}})
    assert host.run_job("live-us", Settings(), now=datetime(2026, 12, 7, 16, 0, tzinfo=timezone.utc)) == {"ok": True, "market": "us", "n": 503, "session": "open"}


def test_the_status_table_is_turkish_and_holds_no_json(tmp_path, monkeypatch):
    (tmp_path / "kap-now.json").write_text('{"job": "kap-now", "start": "2026-12-07 10:15:00", "seconds": 12, "result": "ok", '
                                           '"summary": {"ok": true, "day": "2026-12-07", "new": 4, "loaded": 31}}', encoding="utf-8")
    (tmp_path / "evening.json").write_text('{"job": "evening", "start": "2026-12-04 19:10:00", "seconds": 600, "result": "failed", '
                                           '"summary": {"ok": false, "akd": {"error": "x"}}}', encoding="utf-8")
    monkeypatch.setattr(mysql_sink, "connect", Serving(DDL).connect)
    monkeypatch.delenv("FINSENT_TARGET", raising=False)
    text = host.status_text(host.status(Settings(), tmp_path))
    assert "yerel geliştirme veritabanı" in text and "hiç çalışmadı" in text and "Aracı kurum dağılımı" in text
    assert "kap-now" in text and "tamam" in text and "4 yeni bildirim" in text and "HATA" in text and "sorunlu: akd" in text
    assert "{" not in text and "}" not in text


# --------------------------------------------------------------------------- the composite jobs
@pytest.fixture
def parts(world, monkeypatch):
    """The evening's and the morning's parts replaced by recorders: what ran, in which order."""
    from finsent import akd, takas

    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    ran = []

    def part(name, result):
        def fn(*a, **k):
            ran.append(name)
            if isinstance(result, Exception):
                raise result
            return dict(result)
        return fn

    answers = {"kap": {"ok": True, "kap": {"new": 3}, "changed": True}, "akd": {"sessions": ["2025-11-20"], "serving": {"changed": True}},
               "takas": {"fetched": 600, "serving": {"changed": True}}, "social": {"symbols": 10, "errors": {}}, "brief": {"as_of": "2025-11-20"}}

    def install(**override):
        a = answers | override
        monkeypatch.setattr(host, "kap_day", part("kap", a["kap"]))
        monkeypatch.setattr(akd, "run", part("akd", a["akd"]))
        monkeypatch.setattr(takas, "run", part("takas", a["takas"]))
        monkeypatch.setattr(host, "social_now", part("social", a["social"]))
        monkeypatch.setattr(host, "brief_now", part("brief", a["brief"]))
        monkeypatch.setattr(host, "mark_now", lambda s, lake=None: ran.append("mark") or "20251120161000")
        monkeypatch.setattr(cloud, "warm", lambda: ran.append("warm") or {"stored": 25, "already": 0, "failed": {}, "seconds": 80.0, "url": "https://x", "ms": {}})
        ran.clear()
    install()
    return settings, ran, install


def test_the_evening_runs_its_parts_in_order_marks_once_and_warms_only_the_cloud(parts, monkeypatch):
    settings, ran, install = parts
    monkeypatch.delenv("FINSENT_CLOUD_DB_HOST", raising=False)
    out = host.evening(settings, D3, now=NOW)
    assert ran == ["kap", "akd", "social", "brief", "mark"] and out["ok"]              # the local target: no warm-up request
    assert out["warm"]["skipped"] == "the target is not the cloud database" and out["mark"]["data_version"] == "20251120161000"
    assert all("seconds" in out[k] for k in ("kap", "akd", "social", "brief"))
    monkeypatch.setenv("FINSENT_CLOUD_DB_HOST", "gw.example.com")
    install()
    out = host.evening(settings, D3, now=NOW)
    assert ran == ["kap", "akd", "social", "brief", "mark", "warm"] and out["warm"]["stored"] == 25 and "url" not in out["warm"]


def test_a_part_that_fails_does_not_stop_the_evening(parts):
    settings, ran, install = parts
    install(akd=RuntimeError("the feed is down"), social={"symbols": 8, "errors": {"THYAO": "x"}})
    out = host.evening(settings, D3, now=NOW)
    assert ran[:4] == ["kap", "akd", "social", "brief"] and "mark" in ran
    assert out["ok"] is False and "the feed is down" in out["akd"]["error"] and out["brief"]["as_of"] == "2025-11-20"


def test_the_evening_leaves_a_day_without_a_session(parts, monkeypatch):
    settings, ran, install = parts
    out = host.evening(settings, date(2025, 11, 22), now=NOW)
    assert out == {"ok": True, "day": "2025-11-22", "skipped": "not a trading day (a weekend)"} and ran == []


def test_the_morning_marks_and_warms_only_when_something_was_written(parts, monkeypatch):
    settings, ran, install = parts
    monkeypatch.setenv("FINSENT_CLOUD_DB_HOST", "gw.example.com")
    out = host.morning(settings, D3)
    assert ran == ["takas", "akd", "mark", "warm"] and out["ok"] and out["warm"]["stored"] == 25      # the new version's pages, computed once
    install(takas={"fetched": 0, "serving": {"changed": False}}, akd={"sessions": [], "serving": {"changed": False}})
    assert host.morning(settings, D3)["ok"] and ran == ["takas", "akd"]                 # nothing written: no version, no warm-up
    install(takas={"fetched": 10, "aborted": True, "serving": {"changed": True}})
    out = host.morning(settings, D3)
    assert out["ok"] is False and ran == ["takas", "akd", "mark", "warm"]               # what was stored is still shown
    monkeypatch.delenv("FINSENT_CLOUD_DB_HOST")
    install()
    out = host.morning(settings, D3)                                                    # the local target: a version, no warm-up request
    assert ran == ["takas", "akd", "mark"] and out["warm"]["skipped"] == "the target is not the cloud database"

    def no_version(s, lake=None):
        raise RuntimeError("the database went away")
    install()
    monkeypatch.setattr(host, "mark_now", no_version)
    out = host.morning(settings, D3)                                                    # no new version: nothing to warm
    assert out["ok"] is False and "warm" not in out and "error" in out["mark"]


def test_a_second_try_the_same_day_only_when_the_first_did_not_do_its_work():
    """The second crontab line of a once-a-day job (finsent-job.sh <job> --if-not-done)."""
    today = date(2026, 12, 4)
    run = lambda **kw: {"job": "daily-bist", "start": "2026-12-04 18:50:01", "exit": 0, "result": "ok", "summary": {"ok": True}} | kw  # noqa: E731
    done = lambda status: host.finished_today(status, today)                                                                         # noqa: E731
    assert done(run()) and done(run(summary={"ok": True, "skipped": "not a trading day (a weekend)"}))
    assert done(run(result="skipped", summary={"ok": True, "skipped": "the target is the local development database: only the price jobs run there"}))
    assert not done(None) and not done({"job": "daily-bist"})                                   # never ran
    assert not done(run(start="2026-12-03 18:50:01"))                                           # yesterday's run: the host was off today
    assert not done(run(exit=1, result="failed", summary={"ok": False, "error": "OperationalError: (2003, \"Can't connect\")"}))
    assert not done(run(exit=124, result="timeout")) and not done(run(result="busy", summary={"ok": True, "skipped": "another job was using the same source"}))
    # a part raised an error (the database dropped the connection mid-way): once more
    assert not done(run(exit=2, result="failed", summary={"ok": False, "bist": {"error": "OperationalError: (2013, 'Lost connection')"}}))
    assert not done(run(exit=2, result="failed", summary={"ok": False, "kap": {"new": 3}, "akd": {"serving_error": "InterfaceError"}}))
    # some symbols' requests failed: the second try asks only them (market_refresh's owed table)
    assert not done(run(exit=2, result="failed", summary={"ok": False, "bist": {"refresh": {"failed": 2, "owed": ["AKBNK", "THYAO"]}, "failed": 2, "rows": 600}}))
    assert done(run(summary={"ok": True, "bist": {"refresh": {"failed": 0, "owed": []}, "failed": 0, "rows": 600}}))
    # a source said to slow down or stop: it is not asked again today, whatever else failed
    assert done(run(exit=2, result="failed", summary={"ok": False, "bist": {"stopped": "HTTP 429"}}))
    assert done(run(exit=2, result="failed", summary={"ok": False, "kap": {"stopped": "KAP 429"}, "akd": {"error": "x"}}))
    assert done(run(exit=2, result="failed", summary={"ok": False, "akd": {"update": {"aborted": True, "licence": True}}}))
    # scored offline because the model did not answer: a second evening would not score them again (rescore does)
    assert done(run(exit=2, result="failed", summary={"ok": False, "lexicon_fallbacks": 4, "kap": {"new": 4}}))
    # a copy that did not wake for the warm-up is no reason either way
    assert done(run(summary={"ok": True, "warm": {"stopped": "the copy did not answer"}}))
    assert not done(run(exit=2, result="failed", summary={"ok": False, "social": {"error": "x"}, "warm": {"stopped": "asleep"}}))


def test_the_daily_world_job_warms_after_a_new_day_only(monkeypatch):
    from finsent import daily

    warmed = []
    monkeypatch.setattr(host, "warm_copy", lambda: warmed.append(1) or {"stored": 25})
    monkeypatch.setattr(daily, "run", lambda s, markets: {"ok": True, "changed": False, "markets": markets})
    out = host.run_job("daily-world", Settings())
    assert out["markets"] == ("crypto", "us") and not warmed and "warm" not in out
    monkeypatch.setattr(daily, "run", lambda s, markets: {"ok": True, "changed": True, "data_version": "x"})
    assert host.run_job("daily-world", Settings())["warm"] == {"stored": 25} and warmed == [1]
    with pytest.raises(ValueError):
        host.run_job("cloud-push", Settings())                                              # not a job of this host, ever


def test_metals_have_their_own_slot_after_new_yorks_midnight_and_the_index_comes_with_the_stocks(monkeypatch):
    """A future's day at the source runs from midnight to midnight in New York: 08:00 Istanbul in
    winter. At 03:20, with crypto and the US bars, yesterday's metals bar is never finished."""
    import re
    from pathlib import Path

    from finsent import daily, market_refresh

    warmed = []
    monkeypatch.setattr(host, "warm_copy", lambda: warmed.append(1) or {"stored": 25})
    monkeypatch.setattr(daily, "run", lambda s, markets: {"ok": True, "changed": True, "markets": markets})
    assert host.run_job("daily-instrument", Settings())["markets"] == ("instrument",) and not warmed     # the morning job warms after it
    assert host.run_job("daily-bist", Settings())["markets"] == ("bist", "instrument")                   # the index's bar the same evening

    cron = (Path(__file__).resolve().parents[2] / "scripts" / "server" / "crontab.txt").read_text(encoding="utf-8")
    lines = [re.split(r"\s+", l.strip()) for l in cron.splitlines() if l.strip() and not l.startswith("#")]
    jobs_in_cron = {l[6] for l in lines}
    assert jobs_in_cron == set(host.JOBS) - {"bootstrap"}                                   # every job has its line; bootstrap is run by hand
    slot = {l[6]: l for l in lines if len(l) == 7}                                          # the once-a-day lines without an option
    minute, hour, dow = int(slot["daily-instrument"][0]), int(slot["daily-instrument"][1]), slot["daily-instrument"][4]
    # New York's midnight in winter is 08:00 in Istanbul; the bar is taken half an hour after the day's end
    assert hour * 60 + minute >= 8 * 60 + market_refresh.SETTLE_S // 60 and dow == "2-6"
    morning = int(slot["morning"][1]) * 60 + int(slot["morning"][0])
    assert hour * 60 + minute < morning                                                     # so that one warm-up, the morning's, covers both versions
    wrapper = (Path(__file__).resolve().parents[2] / "scripts" / "server" / "finsent-job.sh").read_text(encoding="utf-8")
    from finsent import cli

    ran = []
    monkeypatch.setattr(host, "run_job", lambda job, settings: ran.append(job) or {"ok": True})
    monkeypatch.setattr(host, "bootstrap", lambda settings, reprime=False: ran.append("bootstrap") or {"ok": True})
    for job in host.JOBS:
        assert re.search(rf"^\s+(\S+\|)*{re.escape(job)}(\|\S+)*\)\s+LOCKS=", wrapper, re.M), job      # and its locks and time limit in the wrapper
        cli.main(["host", job])                                                             # and the command line knows it (the wrapper runs `finsent host <job>`)
    assert ran == list(host.JOBS)
