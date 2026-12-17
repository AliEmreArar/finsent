"""The watch job (finsent.host_watch): the rules that say whether a data set is current, waiting
or late, counted in sessions, and the one object left for the app's system page."""
import json
from datetime import date, datetime, time, timedelta

from finsent import host, host_watch as hw
from finsent import mysql_sink
from finsent.config import Settings

from .serving import Serving

MON, TUE, WED, THU, FRI = (date(2026, 11, 30) + timedelta(days=n) for n in range(5))      # a week without holidays
SAT, SUN, MON2, TUE2 = (FRI + timedelta(days=n) for n in range(1, 5))
EVERY = [MON - timedelta(days=7) + timedelta(days=n) for n in range(16)]                    # to TUE2
WEEKDAYS = [d for d in EVERY if d.weekday() < 5]


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute))


def upto(days: list[date], day: date) -> list[date]:
    return [d for d in days if d <= day]


BIST = hw.Daily("session", time(18, 50), time(21, 30), runs=hw.MON_FRI)
TAKAS = hw.Daily("session", time(8, 45), time(12, 0), lag=1, runs=hw.TUE_SAT)
US = next(r for k, *_, r in hw.SETS if k == "us")


def test_a_day_is_due_when_its_job_starts():
    assert hw.due_at(FRI, BIST) == at(FRI, 18, 50)
    assert hw.due_at(FRI, TAKAS) == at(SAT, 8, 45)                    # the session before, on the morning after
    assert hw.due_at(FRI, hw.Daily("weekday", time(11, 20), time(20, 30), lag=1, runs=hw.MON_FRI)) == at(MON2, 11, 20)
    assert hw.due_at(SUN, hw.Daily("every", time(3, 20), time(6, 0), lag=1)) == at(MON2, 3, 20)


def test_a_session_set_is_current_then_awaited_then_late():
    sessions = upto(WEEKDAYS, FRI)
    assert hw.daily_state(THU, at(FRI, 14, 0), sessions, BIST) == (hw.OK, THU)            # today's bars are not due before the evening
    assert hw.daily_state(THU, at(FRI, 19, 5), sessions, BIST) == (hw.WAITING, FRI)       # the job is running, or its second try is still to come
    assert hw.daily_state(FRI, at(FRI, 19, 5), sessions, BIST) == (hw.OK, FRI)
    assert hw.daily_state(THU, at(FRI, 22, 5), sessions, BIST) == (hw.LATE, FRI)
    assert hw.daily_state(WED, at(FRI, 19, 5), sessions, BIST) == (hw.LATE, FRI)          # yesterday is missing too: waiting explains one day only
    assert hw.daily_state(None, at(FRI, 14, 0), sessions, BIST) == (hw.LATE, THU)         # nothing at all


def test_a_weekend_or_a_holiday_is_never_late():
    sessions = upto(WEEKDAYS, SUN)
    for when in (at(SAT, 9, 5), at(SUN, 22, 5), at(MON2, 9, 5), at(MON2, 18, 45)):
        assert hw.daily_state(FRI, when, upto(WEEKDAYS, when.date()), BIST)[0] == hw.OK, when
    assert hw.daily_state(FRI, at(MON2, 22, 5), upto(WEEKDAYS, MON2), BIST) == (hw.LATE, MON2)
    # Monday was a holiday (the data said so: it is not among the sessions): Friday is still the newest day on Tuesday afternoon
    holiday = [d for d in upto(WEEKDAYS, TUE2) if d != MON2]
    assert hw.daily_state(FRI, at(MON2, 22, 5), [d for d in holiday if d <= MON2], BIST) == (hw.OK, FRI)
    assert hw.daily_state(FRI, at(TUE2, 14, 0), holiday, BIST) == (hw.OK, FRI)
    assert sessions[-1] == FRI


def test_a_set_that_comes_the_morning_after():
    sessions = upto(WEEKDAYS, SAT)
    assert hw.daily_state(THU, at(FRI, 23, 5), upto(WEEKDAYS, FRI), TAKAS) == (hw.OK, THU)       # Friday's custody is due on Saturday morning
    assert hw.daily_state(THU, at(SAT, 9, 5), sessions, TAKAS) == (hw.WAITING, FRI)
    assert hw.daily_state(THU, at(SAT, 12, 5), sessions, TAKAS) == (hw.LATE, FRI)
    assert hw.daily_state(FRI, at(MON2, 9, 5), upto(WEEKDAYS, MON2), TAKAS) == (hw.OK, FRI)      # Monday's is due on Tuesday


def test_a_source_whose_holidays_are_unknown_gets_a_day_of_slack():
    metals = next(r for k, *_, r in hw.SETS if k == "metals")
    days = upto(WEEKDAYS, TUE2)
    assert hw.daily_state(FRI, at(TUE2, 14, 0), days, metals) == (hw.WAITING, MON2)       # the exchange may have been closed on Monday
    assert hw.daily_state(THU, at(TUE2, 14, 0), days, metals) == (hw.LATE, MON2)
    assert hw.daily_state(MON2, at(TUE2, 14, 0), days, metals) == (hw.OK, MON2)


def test_a_missed_new_york_session_is_late_the_next_morning():
    """16 Dec 2026 was skipped by the US daily run; with a day of slack (New York's holidays were
    not known here) the status page said "waiting" all of the 17th."""
    from finsent import world
    assert US.days == "nyse" and US.slack == 0
    every = [date(2026, 12, 1) + timedelta(days=n) for n in range(30)]
    nyse = [d for d in every if world.us_session(d)]
    assert hw.daily_state(date(2026, 12, 15), at(date(2026, 12, 17), 7, 0), upto(nyse, date(2026, 12, 17)), US) == (hw.LATE, date(2026, 12, 16))
    assert hw.daily_state(date(2026, 12, 15), at(date(2026, 12, 17), 4, 0), upto(nyse, date(2026, 12, 17)), US) == (hw.WAITING, date(2026, 12, 16))
    # Christmas is New York's holiday: on the 26th (03:20 brings the 25th's day, which was none) the 24th is current
    assert hw.daily_state(date(2026, 12, 24), at(date(2026, 12, 26), 7, 0), upto(nyse, date(2026, 12, 26)), US) == (hw.OK, date(2026, 12, 24))


def test_quotes_are_current_while_their_market_trades():
    sessions = upto(WEEKDAYS, FRI)
    assert hw.quotes_floor("bist", at(FRI, 14, 0), sessions) == at(FRI, 13, 15)
    assert hw.quotes_floor("bist", at(FRI, 21, 5), sessions) == at(FRI, 18, 20)           # the closing price must have been taken
    assert hw.quotes_floor("bist", at(SUN, 12, 5), sessions) == at(FRI, 18, 20)
    assert hw.quotes_floor("bist", at(FRI, 9, 5), sessions) == at(THU, 18, 20)
    assert hw.quotes_floor("crypto", at(SUN, 4, 5), sessions) == at(SUN, 3, 20)
    assert hw.quotes_floor("instrument", at(SUN, 12, 5), sessions) == at(SUN, 10, 25)     # hourly at the weekend
    assert hw.quotes_floor("us", at(FRI, 12, 5), sessions) is None                        # New York is closed: nothing is asked
    assert hw.quotes_floor("us", at(FRI, 19, 5), sessions) == at(FRI, 18, 20)             # 11:05 in New York
    assert hw.since_state(at(FRI, 13, 45), at(FRI, 13, 15)) == hw.OK
    assert hw.since_state(at(FRI, 11, 0), at(FRI, 13, 15)) == hw.LATE
    assert hw.since_state(None, at(FRI, 13, 15)) == hw.LATE and hw.since_state(None, None) == hw.OK
    assert hw.kap_floor(at(FRI, 14, 5)) == at(FRI, 13, 20) and hw.kap_floor(at(FRI, 3, 5)) == at(FRI, 1, 25)


def test_fund_reports_follow_the_month():
    assert hw.month_state("2026-11", date(2026, 12, 6)) == (hw.OK, "2026-11")
    assert hw.month_state("2026-10", date(2026, 12, 3)) == (hw.WAITING, "2026-11")        # November's reports are being filed
    assert hw.month_state("2026-10", date(2026, 12, 6)) == (hw.LATE, "2026-11")
    assert hw.month_state("2026-12", date(2027, 1, 2)) == (hw.OK, "2026-12")
    assert hw.month_state(None, date(2026, 12, 3)) == (hw.LATE, "2026-11")


def test_a_weekly_run_that_rightly_skipped_a_young_study_is_not_late():
    """The study made by hand on Saturday 6 Dec afternoon was skipped by the next Saturday's run
    (134 hours old): its date alone made the weekly set "late" from the 15th on."""
    now = at(date(2026, 12, 16), 12, 0)
    calendars = {"every": upto(EVERY, FRI), "weekday": upto(WEEKDAYS, FRI), "session": upto(WEEKDAYS, FRI), "nyse": upto(WEEKDAYS, FRI)}
    facts = {"weekly": datetime(2026, 12, 6, 14, 44)}
    weekly = lambda jobs: {s["key"]: s for s in hw.data_sets(facts, jobs, calendars, now, "cloud")}["weekly"]  # noqa: E731
    assert weekly({})["state"] == hw.LATE
    ran = {"research-weekly": {"job": "research-weekly", "start": "2026-12-13 04:30:01", "result": "ok"}}
    assert weekly(ran)["state"] == hw.OK and weekly(ran)["newest"] == "2026-12-06 14:44"           # the newest is still the study's own date
    assert weekly({"research-weekly": ran["research-weekly"] | {"result": "failed"}})["state"] == hw.LATE


def test_a_weekly_study_and_the_followers():
    week = timedelta(days=7, hours=12)
    assert hw.age_state(at(SAT, 4, 40), at(FRI + timedelta(days=7), 12, 0), week, timedelta(days=1)) == hw.OK
    assert hw.age_state(at(SAT, 4, 40), at(SAT + timedelta(days=7), 20, 0), week, timedelta(days=1)) == hw.WAITING
    assert hw.age_state(at(SAT, 4, 40), at(SAT + timedelta(days=9), 5, 0), week, timedelta(days=1)) == hw.LATE
    assert hw.age_state(None, at(SAT, 5, 0), week, timedelta(days=1)) == hw.LATE
    basket = {"date": "2026-11-26", "tradable": True}
    assert hw.follow_state(basket, {"signal": "2026-11-26"}, at(FRI, 22, 0)) == (hw.OK, "2026-11-26")
    assert hw.follow_state(basket, {"signal": "2026-10-28"}, at(FRI, 19, 5)) == (hw.WAITING, "2026-10-28")       # tonight's 20:15 run
    assert hw.follow_state(basket, {"signal": "2026-10-28"}, at(FRI, 22, 5)) == (hw.LATE, "2026-10-28")
    assert hw.follow_state({"date": "2026-12-24", "tradable": False}, {"signal": "2026-11-26"}, at(FRI, 22, 5))[0] == hw.OK     # the signal day itself
    assert hw.follow_state(None, None, at(FRI, 22, 5)) == (hw.LATE, None)
    assert hw.worst([hw.OK, hw.WAITING]) == hw.WAITING and hw.worst([hw.OK, hw.LATE, hw.WAITING]) == hw.LATE and hw.worst([]) == hw.OK


def test_every_data_set_gets_a_turkish_row_with_a_state():
    now = at(FRI, 23, 5)
    calendars = {"every": upto(EVERY, FRI), "weekday": upto(WEEKDAYS, FRI), "session": upto(WEEKDAYS, FRI), "nyse": upto(WEEKDAYS, FRI)}
    facts = {"bist": FRI, "us": THU, "crypto": THU, "metals": THU, "patterns": FRI, "takas": THU, "akd": THU, "social": FRI, "brief": FRI,
             "trending": FRI, "forecasts": FRI, "basket": "2026-12-04", "gold": THU, "kap": at(FRI, 21, 58), "fund_returns": FRI,
             "fund_reports": "2026-11", "weekly": at(MON - timedelta(days=2), 4, 41), "live_bist": at(FRI, 18, 46), "live_crypto": at(FRI, 23, 0),
             "live_us": at(FRI, 23, 0), "live_instrument": at(FRI, 20, 0), "basket_signal": {"date": "2026-11-26", "tradable": True},
             "followed": {"signal": "2026-11-26", "status": "applied"}, "financials": "2026-09", "viop": FRI}
    jobs = {"kap-now": {"job": "kap-now", "start": "2026-12-04 23:00:01", "result": "ok"},
            "financials": {"job": "financials", "start": "2026-12-04 22:20:01", "result": "ok"}}
    sets = hw.data_sets(facts, jobs, calendars, now, "cloud")
    by = {s["key"]: s for s in sets}
    assert [s["key"] for s in sets] == [k for k, *_ in hw.SETS] and len(sets) == 24
    late = sorted(k for k, s in by.items() if s["state"] == hw.LATE)
    assert late == ["akd", "live_instrument"], late                                        # Thursday's broker distribution at 23:05 on Friday; quotes three hours old
    assert by["akd"]["note"] == "beklenen gün: 04.12.2026" and by["bist"] == {
        "key": "bist", "group": "Fiyatlar", "name": "BIST günlük fiyatlar", "newest": "2026-12-04", "state": "ok",
        "when": "iş günleri 18:50'den sonra", "job": "daily-bist"}
    assert by["kap"]["newest"] == "2026-12-04 21:58" and by["kap"]["note"] == "son bakış: 23:00" and by["follow"]["newest"] == "2026-11-26"
    assert (by["viop"]["state"], by["viop"]["group"], by["viop"]["name"], by["viop"]["job"]) == (hw.OK, "Fiyatlar", "VİOP vadeli ve opsiyon (gün sonu)", "viop")
    assert all(s["state"] in hw.LABELS and s["name"] and s["when"] and s["group"] for s in sets)
    # financial statements: the evening look is what must be regular (most evenings it asks nothing)
    assert (by["financials"]["state"], by["financials"]["newest"], by["financials"]["note"]) == (hw.OK, "2026-09", "son bakış: 04.12 22:20")
    assert {s["key"]: s for s in hw.data_sets(facts, jobs, calendars, at(FRI + timedelta(days=3), 23, 5), "cloud")}["financials"]["state"] == hw.LATE
    # a failed look at KAP is late whatever the newest disclosure; an empty table says so; at home the follower row is left out
    jobs["kap-now"]["result"] = "failed"
    facts |= {"takas": None, "followed": None}
    by = {s["key"]: s for s in hw.data_sets(facts, jobs, calendars, now, "local")}
    assert by["kap"]["state"] == hw.LATE and by["takas"] == by["takas"] | {"state": hw.LATE, "newest": None, "note": "veri yok"}
    assert "follow" not in by


DDL = """
CREATE TABLE app_settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE market_daily (symbol TEXT, trade_date TEXT, source TEXT, PRIMARY KEY (symbol, trade_date));
CREATE TABLE forecasts (symbol TEXT, as_of TEXT, payload TEXT, PRIMARY KEY (symbol, as_of));
CREATE TABLE research_results (rkey TEXT PRIMARY KEY, payload TEXT, updated_at TEXT);
CREATE TABLE funds (code TEXT PRIMARY KEY, returns_as_of TEXT, period TEXT);
"""


def test_a_run_leaves_one_compact_object_and_no_data_version(tmp_path, monkeypatch):
    db = Serving(DDL)
    db.db.executescript("""
        INSERT INTO market_daily VALUES ('THYAO', '2026-12-04', 'yahoo'), ('XAUUSD', '2026-12-03', 'instrument');
        INSERT INTO forecasts VALUES ('THYAO', '2026-12-04', '{}'), ('XAUUSD', '2026-12-03', '{}');
        INSERT INTO funds VALUES ('AAA', '2026-12-04', '2026-11'), ('BBB', '2026-12-03', '2026-10');
        INSERT INTO research_results VALUES ('kap_topics', '{}', '2026-11-28 04:41:00');
        INSERT INTO app_settings VALUES ('data_version', '20261204161500'),
            ('writer', '{"host": "sunucu", "since": "2026-12-01 05:00:00", "seen": "2026-12-04 19:05:02"}');
    """)
    db.db.execute("INSERT INTO research_results VALUES ('model_basket', ?, '2026-12-04 19:00:00')",
                  (json.dumps({"as_of": "2026-12-04", "signal": {"date": "2026-11-26", "tradable_from": "2026-11-27"}, "basket": [{"symbol": "A"}]}),))
    db.db.commit()
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    monkeypatch.setenv("FINSENT_TARGET", "cloud")
    monkeypatch.setenv("FINSENT_STATUS_DIR", str(tmp_path))
    (tmp_path / "daily-bist.json").write_text('{"job": "daily-bist", "start": "2026-12-04 18:50:02", "seconds": 95, "result": "ok", '
                                              '"summary": {"ok": true, "changed": true}}', encoding="utf-8")
    (tmp_path / "follow.json").write_text('{"job": "follow", "start": "2026-12-04 20:15:01", "seconds": 1, "result": "ok", "summary": '
                                          '{"ok": true, "skipped": "every following portfolio is at the basket of 2026-11-26"}}', encoding="utf-8")
    settings = Settings()
    out = hw.run(settings, at(FRI, 22, 5))
    assert out["ok"] is True and out["sets"] == 24 and out["late"] >= 1 and "takas" in out["late_sets"]
    text = db.db.execute("SELECT v FROM app_settings WHERE k = 'host_status'").fetchone()[0]
    st = json.loads(text)
    assert len(text.encode()) < 12_000 and ": " not in text[:40]                            # compact: it is read on every visit of the system page
    assert st["at"] == "2026-12-04 22:05:00" and st["target"] == "cloud" and st["host"] == "sunucu" and st["state"] == "late"
    assert st["writer"] == {"host": "sunucu", "since": "2026-12-01 08:00", "seen": "2026-12-04 22:05"}       # shown on the app's clock
    by = {s["key"]: s for s in st["sets"]}
    assert (by["bist"]["newest"], by["bist"]["state"]) == ("2026-12-04", "ok")
    assert (by["forecasts"]["state"], by["basket"]["state"], by["fund_reports"]["newest"], by["fund_returns"]["newest"]) == ("ok", "ok", "2026-11", "2026-12-04")
    assert by["metals"]["state"] == "ok" and by["weekly"]["state"] == "ok" and by["takas"]["note"] == "veri yok"
    jobs = {j["job"]: j for j in st["jobs"]}
    assert list(jobs) == list(host.JOBS)
    assert jobs["daily-bist"] == {"job": "daily-bist", "start": "2026-12-04 18:50", "result": "ok", "seconds": 95, "note": "yeni veri yazıldı"}
    assert jobs["evening"] == {"job": "evening"} and "{" not in json.dumps([j.get("note") for j in st["jobs"]])
    # nothing a kept answer shows has changed: the data version is as it was, and nothing else was written
    assert db.db.execute("SELECT v FROM app_settings WHERE k = 'data_version'").fetchone()[0] == "20261204161500"
    writes = [s for s in db.statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "REPLACE"))]
    assert len(writes) == 1 and "app_settings" in writes[0]
    assert not [s for s in db.statements if "COUNT(*)" in s.upper() and ("model_scores" in s or "forecasts" in s)]
