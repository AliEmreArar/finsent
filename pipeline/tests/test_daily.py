"""Finished daily bars written straight into the serving database (daily.py), and the two
downloads it rests on (market_refresh, instruments): a session that has not closed is never
stored, which days are written, an instrument's tail. The sources' answers are made up; no test
reaches Yahoo or a database.
"""
import json
import sqlite3
import urllib.error
import urllib.parse
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from finsent import adjustments, daily, instruments, market, market_refresh, world
from finsent import mysql_sink
from finsent.config import get_settings
from finsent.market import load_auto

from .serving import Serving


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def chart(days: list[tuple], today: str | None = None, zone: str = "Europe/Istanbul", offset: int = 10800, at: str = "06:30",
          period: tuple[str, str] = ("06:30", "15:00")) -> dict:
    """A daily chart answer. days: (date, close). ``today``: the day the source reports the trading period of."""
    stamp = lambda d, hm: int(utc(f"{d} {hm}").timestamp())  # noqa: E731
    meta = {"gmtoffset": offset, "exchangeTimezoneName": zone}
    if today:
        meta["currentTradingPeriod"] = {"regular": {"start": stamp(today, period[0]), "end": stamp(today, period[1])}}
    closes = [c for _, c in days]
    return {"chart": {"result": [{"meta": meta, "timestamp": [stamp(d, at) for d, _ in days],
                                  "indicators": {"quote": [{"open": closes, "high": [c * 1.01 for c in closes], "low": [c * 0.99 for c in closes],
                                                            "close": closes, "volume": [1000] * len(days)}]}}]}}


class Http:
    """Answers a chart request by its code; anything else is not a ticker there (HTTP 404)."""

    def __init__(self, charts: dict):
        self.charts, self.calls = charts, []

    def get(self, url, timeout=30.0, tries=3):
        code = urllib.parse.unquote(url.split("/chart/")[1].split("?")[0])
        self.calls.append(code)
        if code not in self.charts:
            raise urllib.error.HTTPError(url, 404, "not found", None, None)
        return json.dumps(self.charts[code]).encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to reach a real source")
    monkeypatch.setattr(world.urllib.request, "urlopen", refuse)


@pytest.fixture
def settings(tmp_path):
    """A history that ends on 20 Nov 2026 with two stocks, and no updates store yet."""
    history = tmp_path / "bist_model_ready.db"
    with sqlite3.connect(history) as conn:
        conn.execute("CREATE TABLE model_data (symbol TEXT, date TEXT, close REAL)")
        conn.executemany("INSERT INTO model_data VALUES (?, ?, ?)", [(s, d, 10.0) for s in ("AAA", "BBB") for d in ("2026-11-19", "2026-11-20")])
    return replace(get_settings(), market_sqlite_path=str(history), market_updates_path=str(tmp_path / "bist_updates.db"))


def stored(settings) -> dict:
    with sqlite3.connect(settings.market_updates_path) as conn:
        return {(s, d): (c, usd) for s, d, c, usd in conn.execute("SELECT symbol, date, close, usd_kur_price FROM model_data")}


DAYS = [("2026-11-23", 10.0), ("2026-11-24", 11.0), ("2026-11-25", 12.0)]


def bist_http(today: str = "2026-11-25") -> Http:
    stocks = {f"{s}.IS": chart(DAYS, today) for s in ("AAA", "BBB", "XU100")}
    # the dollar trades around the clock: its bar of today is never finished while Borsa İstanbul's is
    rate = chart([(d, 50.0 + i) for i, (d, _) in enumerate(DAYS)], today, zone="Europe/London", offset=0, at="00:00", period=("00:00", "23:59"))
    return Http(stocks | {"USDTRY=X": rate})


def test_a_session_that_has_not_closed_is_never_stored(settings):
    end = date(2026, 11, 25)
    # three in the afternoon in Istanbul: the 25th is still trading
    out = market_refresh.refresh(settings, end=end, http=bist_http(), now=utc("2026-11-25 12:00"))
    assert out["last_bar"] == "2026-11-24" and out["rows"] == 4
    assert {d for _, d in stored(settings)} == {"2026-11-23", "2026-11-24"}
    assert market_refresh.updates_last_date(settings) == date(2026, 11, 24)       # so the 25th is asked for again, not taken as done

    # ten past six: the continuous session is over, the closing auction's price is not at the source yet
    http = bist_http()
    out = market_refresh.refresh(settings, end=end, http=http, now=utc("2026-11-25 15:10"))
    assert out["rows"] == 0 and {d for _, d in stored(settings)} == {"2026-11-23", "2026-11-24"}
    assert http.calls == ["XU100.IS"] and "no finished session" in out["note"]   # the index was asked, not six hundred stocks

    # half an hour after the close the day's bar is the day's bar
    out = market_refresh.refresh(settings, end=end, http=bist_http(), now=utc("2026-11-25 15:31"))
    assert out["last_bar"] == "2026-11-25" and out["rows"] == 2
    got = stored(settings)
    assert got[("AAA", "2026-11-25")] == (12.0, 52.0)                             # with the dollar as of the run: that bar is still open, by design
    assert got[("AAA", "2026-11-24")] == (11.0, 51.0)
    assert market_refresh.refresh(settings, end=end, http=bist_http(), now=utc("2026-11-25 16:00"))["note"] == "already up to date"


def test_the_day_after_a_session_its_bar_is_stored_whatever_the_hour(settings):
    # Saturday: the source still reports Friday's period, which is over
    http = Http({f"{s}.IS": chart(DAYS, "2026-11-25") for s in ("AAA", "BBB", "XU100")} | {"USDTRY=X": chart(DAYS, "2026-11-25", zone="Europe/London", offset=0, at="00:00")})
    out = market_refresh.refresh(settings, end=date(2026, 11, 28), http=http, now=utc("2026-11-28 09:00"))
    assert out["last_bar"] == "2026-11-25" and out["symbols"] == 2 and out["failed"] == 0


def test_a_code_from_kap_that_is_not_a_stock_is_asked_about_once(settings):
    end, now = date(2026, 11, 25), utc("2026-11-25 16:00")
    http = bist_http()
    out = market_refresh.refresh(settings, end=end, extra_symbols={"NEWCO", "FON", "bad!"}, http=http, now=now)
    assert "NEWCO.IS" in http.calls and "FON.IS" not in http.calls                # three letters is a fund's code; odd text is no code
    assert "NEWCO" in out["missing_symbols"] and market_refresh.absent_symbols(settings) == {"NEWCO"}
    assert "NEWCO" not in market_refresh.symbol_universe(settings, {"NEWCO"})     # not asked again for a week
    assert "OTHER" in market_refresh.symbol_universe(settings, {"NEWCO", "OTHER"})               # a code not asked about yet still is
    with sqlite3.connect(settings.market_updates_path) as conn:
        conn.execute("UPDATE absent SET asked = ?", ((date.today() - timedelta(days=8)).isoformat(),))
    assert "NEWCO" in market_refresh.symbol_universe(settings, {"NEWCO"})         # after it, once more: a listing may have begun


def test_a_slow_down_answer_stores_nothing(settings):
    class Limited(Http):
        def get(self, url, timeout=30.0, tries=3):
            if "BBB.IS" in url:
                raise world.RateLimited("chart: HTTP 429")
            return super().get(url, timeout, tries)

    with pytest.raises(world.RateLimited):
        market_refresh.refresh(settings, end=date(2026, 11, 25), http=Limited(bist_http().charts), now=utc("2026-11-25 16:00"))
    assert not sqlite3.connect(settings.market_updates_path).execute("SELECT name FROM sqlite_master WHERE name = 'model_data'").fetchall()


class Flaky(Http):
    """The codes in ``failing`` time out (what world.Http raises once its own retries are used up)."""

    def __init__(self, charts: dict, failing=()):
        super().__init__(charts)
        self.failing = set(failing)

    def get(self, url, timeout=30.0, tries=3):
        code = urllib.parse.unquote(url.split("/chart/")[1].split("?")[0])
        if code in self.failing:
            self.calls.append(code)
            raise RuntimeError("chart: TimeoutError: timed out")
        return super().get(url, timeout, tries)


def test_a_symbol_whose_request_failed_is_asked_again_from_the_day_it_lacks(settings):
    """The store's last day moves on with the symbols that answered; the one that did not used to
    keep a hole on that day for good, and the run said nothing."""
    two = DAYS[:2]
    charts = lambda days, today: bist_http(today).charts | {f"{s}.IS": chart(days, today) for s in ("AAA", "BBB", "XU100")}  # noqa: E731
    evening = utc("2026-11-24 16:00")
    out = market_refresh.refresh(settings, end=date(2026, 11, 24), http=Flaky(charts(two, "2026-11-24"), {"BBB.IS"}), now=evening)
    assert out["failed"] == 1 and out["owed"] == ["BBB"] and out["symbols"] == 1
    assert {k for k in stored(settings)} == {("AAA", "2026-11-23"), ("AAA", "2026-11-24")}
    assert market_refresh.owed_symbols(settings) == {"BBB": date(2026, 11, 21)}       # from the first day of the window it was asked for
    assert market_refresh.updates_last_date(settings) == date(2026, 11, 24)       # the day counts as stored: the window alone would never ask it again

    # a second run the same evening: the market has nothing new, so only the symbol that is owed its days is asked
    http = Flaky(charts(two, "2026-11-24"), {"BBB.IS"})
    out = market_refresh.refresh(settings, end=date(2026, 11, 24), http=http, now=evening)
    assert sorted(http.calls) == ["BBB.IS", "USDTRY=X", "XU100.IS"] and out["rows"] == 0 and out["failed"] == 1      # still down: still owed
    assert market_refresh.owed_symbols(settings) == {"BBB": date(2026, 11, 21)}
    http = Flaky(charts(two, "2026-11-24"))
    out = market_refresh.refresh(settings, end=date(2026, 11, 24), http=http, now=evening)
    assert sorted(http.calls) == ["BBB.IS", "USDTRY=X", "XU100.IS"] and out["failed"] == 0 and "asked again" in out["note"]
    assert {k for k in stored(settings)} == {(s, d) for s in ("AAA", "BBB") for d in ("2026-11-23", "2026-11-24")}
    assert stored(settings)[("BBB", "2026-11-24")] == (11.0, 51.0) and market_refresh.owed_symbols(settings) == {}
    assert market_refresh.refresh(settings, end=date(2026, 11, 24), http=Flaky({}), now=evening)["note"] == "already up to date"


def test_a_symbol_owed_days_gets_them_with_the_next_session(settings):
    charts = lambda days, today: bist_http(today).charts | {f"{s}.IS": chart(days, today) for s in ("AAA", "BBB", "XU100")}  # noqa: E731
    market_refresh.refresh(settings, end=date(2026, 11, 24), http=Flaky(charts(DAYS[:2], "2026-11-24"), {"BBB.IS"}), now=utc("2026-11-24 16:00"))
    out = market_refresh.refresh(settings, end=date(2026, 11, 25), http=Flaky(charts(DAYS, "2026-11-25")), now=utc("2026-11-25 16:00"))
    assert out["failed"] == 0 and out["rows"] == 4 and "note" not in out            # AAA's new day, BBB's three
    got = stored(settings)
    assert {k for k in got} == {(s, d) for s in ("AAA", "BBB") for d, _ in DAYS} and market_refresh.owed_symbols(settings) == {}
    # every local day is whole again, so the serving database, which holds one row of the first two days, gets them written
    local = daily.local_days(settings, date(2026, 11, 21))
    assert daily.days_to_load(local, {date(2026, 11, 23): 1, date(2026, 11, 24): 1, date(2026, 11, 25): 2}) == [date(2026, 11, 23), date(2026, 11, 24)]


def test_a_run_that_could_not_fetch_some_symbols_is_not_ok(monkeypatch):
    answer = {"refresh": {"rows": 600, "failed": 3}, "failed": 3, "days": ["2026-11-24"], "rows": 600, "changed": True}
    monkeypatch.setattr(daily, "bist", lambda settings: dict(answer))
    out = daily.run(get_settings(), ("bist",), mark=False)
    assert out["ok"] is False and out["changed"] and out["bist"]["rows"] == 600      # the day is written all the same
    monkeypatch.setattr(daily, "bist", lambda settings: dict(answer) | {"failed": 0})
    assert daily.run(get_settings(), ("bist",), mark=False)["ok"] is True


def test_a_metals_day_is_finished_when_new_york_has_begun_the_next_one():
    """The source counts a future's day from midnight to midnight in New York, 08:00 to 07:59 in
    Istanbul in winter. The 03:20 run therefore never saw yesterday's bar as finished and stored
    every metal a day late; the instruments have their own slot in the morning (crontab.txt)."""
    days = [("2026-12-04", 100.0), ("2026-12-07", 110.0), ("2026-12-08", 111.0)]
    monday, tuesday = chart(days[:2], zone="America/New_York", offset=-18000, at="05:00"), chart(days, zone="America/New_York", offset=-18000, at="05:00")
    period = lambda d0, d1: {"regular": {"start": int(utc(f"{d0} 05:00").timestamp()), "end": int(utc(f"{d1} 04:59").timestamp())}}  # noqa: E731
    monday["chart"]["result"][0]["meta"]["currentTradingPeriod"] = period("2026-12-07", "2026-12-08")
    tuesday["chart"]["result"][0]["meta"]["currentTradingPeriod"] = period("2026-12-08", "2026-12-09")
    last = lambda payload, now: world.parse_chart(payload, utc(now), settle_s=market_refresh.SETTLE_S)[0][-1][0]  # noqa: E731
    assert last(monday, "2026-12-08 00:20") == "2026-12-04"                        # Tuesday 03:20 in Istanbul: Monday is still "open"
    assert last(monday, "2026-12-08 05:20") == "2026-12-04"                        # 08:20, the source still on Monday's period: settling
    assert last(monday, "2026-12-08 05:35") == "2026-12-07"                        # 08:35: Monday's bar is the day's bar
    assert last(tuesday, "2026-12-08 05:35") == "2026-12-07"                       # the same once the source has moved on to Tuesday
    assert last(tuesday, "2026-12-08 15:50") == "2026-12-07"                       # 18:50, with the BIST bars: nothing new of the metals, by design


def test_a_bar_is_dated_by_the_exchanges_calendar_in_summer_and_in_winter():
    """A future's or a currency's daily bar is stamped at local midnight. With the offset the source
    reports today (winter) every summer bar would fall on the evening before: Mondays on Sundays."""
    payload = chart([("2026-07-13", 1.0), ("2026-12-07", 2.0)], zone="America/New_York", offset=-18000)
    stamps = payload["chart"]["result"][0]["timestamp"]
    stamps[0] = int(utc("2026-07-13 04:00").timestamp())                          # midnight in New York, daylight time
    stamps[1] = int(utc("2026-12-07 05:00").timestamp())                          # midnight in New York, standard time
    rows, _ = world.parse_chart(payload, utc("2026-12-08 12:00"))
    assert [r[0] for r in rows] == ["2026-07-13", "2026-12-07"]
    del payload["chart"]["result"][0]["meta"]["exchangeTimezoneName"]             # an answer without the zone's name: the offset, as before
    assert [r[0] for r in world.parse_chart(payload, utc("2026-12-08 12:00"))[0]] == ["2026-07-12", "2026-12-07"]


def test_an_open_session_is_left_out_until_it_has_settled_unless_asked_for():
    payload = chart(DAYS, "2026-11-25")
    last = lambda **kw: world.parse_chart(payload, **kw)[0][-1][0]  # noqa: E731
    assert last(now=utc("2026-11-25 14:59")) == "2026-11-24"
    assert last(now=utc("2026-11-25 15:01")) == "2026-11-25"                      # as the US bars are taken: closed is closed
    assert last(now=utc("2026-11-25 15:01"), settle_s=1800) == "2026-11-24"
    assert last(now=utc("2026-11-25 15:30"), settle_s=1800) == "2026-11-25"
    assert last(now=utc("2026-11-25 12:00"), open_session=True) == "2026-11-25"


def test_only_whole_local_days_the_serving_database_lacks_are_written():
    d = lambda n: date(2026, 12, n)  # noqa: E731
    local = {d(1): 628, d(2): 628, d(3): 627, d(4): 630, d(7): 40}               # the 7th: a download that stopped early
    assert daily.days_to_load(local, {d(1): 628, d(2): 400, d(3): 640}) == [d(2), d(4)]         # held in part; not held at all
    assert daily.days_to_load(local, {k: v for k, v in local.items()}) == []                    # nothing to do: nothing is written
    assert daily.days_to_load({}, {d(1): 5}) == []


def metal_http(now_day: str = "2026-12-07") -> Http:
    days = [("2026-12-03", 100.0), ("2026-12-04", 110.0), ("2026-12-05", 111.0)]                # the 5th is a Saturday: not a session
    ny = dict(zone="America/New_York", offset=-18000, at="05:00")
    charts = {code: chart(days, now_day, **ny) for code in ("GC=F", "SI=F", "PL=F", "PA=F")}
    charts["USDTRY=X"] = chart([("2026-12-03", 50.0), ("2026-12-04", 51.0)], now_day, zone="Europe/London", offset=0, at="00:00")
    charts["EURTRY=X"] = chart([("2026-12-03", 55.0), ("2026-12-04", 56.0)], now_day, zone="Europe/London", offset=0, at="00:00")
    charts["XU100.IS"] = chart([("2026-12-03", 10000.0), ("2026-12-04", 10100.0)], now_day)
    return Http(charts)


def test_instruments_are_built_from_direct_answers_and_gram_prices_derived():
    http = metal_http()
    df = instruments.build(http, utc("2026-12-06 09:00"))
    assert sorted(http.calls) == sorted(["GC=F", "SI=F", "PL=F", "PA=F", "USDTRY=X", "EURTRY=X", "XU100.IS"])    # one request each
    assert set(df["symbol"]) == set(instruments.INSTRUMENTS) and set(df["source"]) == {"instrument"}
    assert set(df["trade_date"]) == {date(2026, 12, 3), date(2026, 12, 4)}       # no weekend bar
    close = df.set_index(["symbol", "trade_date"])["close"]
    for gram, ounce in (("ALTIN", "XAUUSD"), ("GUMUS", "XAGUSD"), ("PLATIN", "XPTUSD"), ("PALADYUM", "XPDUSD")):
        assert close[(gram, date(2026, 12, 4))] == pytest.approx(close[(ounce, date(2026, 12, 4))] * 51.0 / instruments.OZ_TO_GRAM)
    assert float(df[df["symbol"] == "XU100"]["volume_try"].iloc[-1]) > 0 and float(df[df["symbol"] == "ALTIN"]["volume_try"].iloc[-1]) == 0

    del http.charts["PA=F"]                                                        # one of them missing: nothing is built from the rest
    with pytest.raises(RuntimeError, match="PA=F"):
        instruments.build(http, utc("2026-12-06 09:00"))


def test_an_instrument_gets_its_new_days_and_a_short_tail_a_new_one_its_whole_history():
    days = pd.date_range("2026-10-01", "2026-12-04", freq="B").date
    df = pd.DataFrame([{"symbol": s, "trade_date": d, "close": 1.0} for s in ("XAUUSD", "XPTUSD") for d in days])
    part, new_rows = instruments.tail(df, {"XAUUSD": date(2026, 12, 2)})
    gold, platinum = part[part["symbol"] == "XAUUSD"], part[part["symbol"] == "XPTUSD"]
    assert gold["trade_date"].min() == date(2026, 11, 23) and gold["trade_date"].max() == date(2026, 12, 4)     # ten days back, for corrections
    assert len(platinum) == len(days)                                              # never seen: everything
    assert new_rows == 2 + len(days)                                               # the 3rd and the 4th of gold, all of platinum
    assert instruments.tail(df, {"XAUUSD": date(2026, 12, 4), "XPTUSD": date(2026, 12, 4)})[1] == 0              # nothing a visitor could see changed
    assert len(instruments.tail(df, {"XAUUSD": date(2026, 12, 4)}, full=True)[0]) == len(df)


def test_a_market_whose_last_finished_day_is_stored_is_not_asked_about_again(tmp_path):
    s = replace(get_settings(), world_db_path=str(tmp_path / "world.db"))
    assert daily.nothing_new(s, "crypto", utc("2026-12-05 23:00")) is False       # no store yet: the first run builds it
    with world.connect(s) as conn:
        for market, symbols in (("crypto", [f"C{i}USDT" for i in range(10)]), ("us", [f"U{i}" for i in range(10)])):
            conn.executemany("INSERT INTO bar (market, symbol, date, close) VALUES (?, ?, ?, 1.0)",
                             [(market, sym, d) for sym in symbols for d in ("2026-12-03", "2026-12-04")])
    assert daily.nothing_new(s, "crypto", utc("2026-12-05 23:00")) is True         # the 5th (UTC) is not over: the 4th is the last finished day
    assert daily.nothing_new(s, "crypto", utc("2026-12-06 00:10")) is False        # now it is

    # New York by the exchange's calendar, no request at all: the store's last day is Friday the 4th
    assert daily.nothing_new(s, "us", utc("2026-12-06 09:00")) is True                                  # the weekend
    assert daily.nothing_new(s, "us", utc("2026-12-07 20:00")) is True                                  # Monday's session is still open
    assert daily.nothing_new(s, "us", utc("2026-12-07 21:20")) is True                                  # 16:20 in New York: not settled yet
    assert daily.nothing_new(s, "us", utc("2026-12-08 00:20")) is False                                 # the 03:20 run: Monday has closed

    with world.connect(s) as conn:                                                 # a run that was stopped: three symbols have the 5th
        conn.executemany("INSERT INTO bar (market, symbol, date, close) VALUES ('crypto', ?, '2026-12-05', 1.0)", [(f"C{i}USDT",) for i in range(3)])
    assert daily.nothing_new(s, "crypto", utc("2026-12-06 12:00")) is False        # the newest day is not whole: the update runs


def test_a_us_day_is_not_skipped_because_the_index_bar_lacks_its_close(tmp_path):
    """17 Dec 2026: the store's last day was the 15th, Yahoo's ^GSPC bar of the 16th had no close
    yet, and the one-request probe read that as "nothing new": the 16th was skipped without a word.
    The calendar needs no answer from the source."""
    s = replace(get_settings(), world_db_path=str(tmp_path / "world.db"))
    with world.connect(s) as conn:
        conn.executemany("INSERT INTO bar (market, symbol, date, close) VALUES ('us', ?, ?, 1.0)",
                         [(f"U{i}", d) for i in range(10) for d in ("2026-12-14", "2026-12-15")])
    assert daily.nothing_new(s, "us", utc("2026-12-17 00:20")) is False             # Wednesday the 16th has closed
    assert daily.nothing_new(s, "us", utc("2026-12-16 00:20")) is True              # on the 16th at 03:20 the 15th is the newest


def test_new_yorks_calendar_knows_the_exchanges_holidays():
    assert sorted(world.us_holidays(2026)) == [date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
                                              date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25)]
    assert date(2027, 12, 31) not in world.us_holidays(2027) and date(2028, 1, 1) not in world.us_holidays(2028)   # New Year on a Saturday is not moved back
    assert date(2027, 12, 24) in world.us_holidays(2027) and date(2027, 7, 5) in world.us_holidays(2027)          # Christmas on a Saturday: the Friday
    assert world.last_us_session(utc("2026-11-27 12:00")) == date(2026, 11, 25)     # Thanksgiving is no session, Friday's is open
    assert world.last_us_session(utc("2026-12-28 03:00")) == date(2026, 12, 24)     # Christmas, then the weekend
    assert world.last_us_session(utc("2026-04-04 00:20")) == date(2026, 4, 2)       # Good Friday


# --------------------------------------------------------------------------- splits, bonus issues, filler bars
def bars_chart(days: list[tuple], today: str) -> dict:
    """A daily chart answer with volumes: days are (date, close, volume). A day without volume is a
    filler bar (no range), unless its volume is None: a real bar whose volume the source lacks."""
    out = chart([(d, c) for d, c, _ in days], today)
    q = out["chart"]["result"][0]["indicators"]["quote"][0]
    q["volume"] = [v or 0 for _, _, v in days]
    for i, (_, c, v) in enumerate(days):
        if v == 0:
            q["open"][i] = q["high"][i] = q["low"][i] = c
    return out


@pytest.fixture
def full(tmp_path):
    """A history with every column, ending on Friday 20 Nov 2026: 30 sessions of KKK at 82 and of FFF at 109.10."""
    history = tmp_path / "bist_model_ready.db"
    days = [d for d in (date(2026, 10, 1) + timedelta(days=n) for n in range(51)) if d.weekday() < 5][-30:]
    with sqlite3.connect(history) as conn:
        market_refresh._ensure_table(conn)
        conn.executemany('INSERT INTO model_data (symbol, date, close, volume_try, "BIST", usd_kur_price) VALUES (?, ?, ?, ?, 9000, 40)',
                         [(s, d.isoformat(), c, 1e6) for s, c in (("KKK", 82.0), ("FFF", 109.10)) for d in days])
    s = replace(get_settings(), market_sqlite_path=str(history), market_updates_path=str(tmp_path / "bist_updates.db"),
                takas_db_path=str(tmp_path / "takas.db"))
    return s, [d.isoformat() for d in days]


def store_rows(settings, symbol: str) -> dict:
    with sqlite3.connect(settings.market_updates_path) as conn:
        return {d: (c, p) for d, c, p in conn.execute("SELECT date, close, pct_change FROM model_data WHERE symbol = ? ORDER BY date", (symbol,))}


def store_indicators(settings, symbol: str, day: str) -> tuple:
    with sqlite3.connect(settings.market_updates_path) as conn:
        return conn.execute('SELECT pct_change, "RSI_14", "MACD_12_26_9", "BBM_20_2.0_2.0" FROM model_data WHERE symbol = ? AND date = ?', (symbol, day)).fetchone()


def world_charts(stocks: dict, today: str, index_days: tuple = ()) -> Http:
    rate = chart([("2026-11-23", 50.0), ("2026-11-24", 50.0)], today, zone="Europe/London", offset=0, at="00:00", period=("00:00", "23:59"))
    index = bars_chart([("2026-11-20", 9000.0, 1), ("2026-11-23", 9100.0, 1), ("2026-11-24", 9200.0, 1), *((d, 9300.0, 1) for d in index_days)], today)
    return Http({f"{s}.IS": bars_chart(d, today) for s, d in stocks.items()} | {"XU100.IS": index, "USDTRY=X": rate})


def test_a_filler_bar_is_neither_stored_nor_the_base_of_the_next_change(full):
    """DUNYH: Yahoo filled weeks of a code it had lost with 109.10 at volume 0, and every new day's
    change was measured from it (-87 % to -89 % daily, the top of the losers' list for two weeks)."""
    settings, hist = full
    filler = [(d, 109.10, 0) for d in hist[-5:]] + [("2026-11-23", 109.10, 0)]
    http = world_charts({"FFF": filler + [("2026-11-24", 110.0, 5000)],
                         "KKK": [(d, 82.0, 100) for d in hist[-5:]] + [("2026-11-23", 84.0, None), ("2026-11-24", 83.0, 100)]}, "2026-11-24")
    market_refresh.refresh(settings, end=date(2026, 11, 24), http=http, now=utc("2026-11-24 16:00"))
    got = store_rows(settings, "FFF")
    assert list(got) == ["2026-11-24"]                                             # the filler day is not a session of FFF
    assert got["2026-11-24"][1] == pytest.approx(110.0 / 109.10 - 1)               # from the last traded close in the store
    assert store_rows(settings, "KKK")["2026-11-23"][0] == 84.0                    # a bar with a range but no volume (SASA) is a session


def test_a_split_yahoo_has_adjusted_for_is_recorded_and_the_old_prices_read_on_the_new_scale(full):
    """ONCSM, BUCIM: Yahoo's series was split-adjusted, the store's older days were not; the
    new day's change came from Yahoo's series, the chart from the store's: -92 % on the page."""
    settings, hist = full
    http = world_charts({"KKK": [(d, 41.0, 200) for d in hist] + [("2026-11-23", 41.0, 200), ("2026-11-24", 41.82, 200)],
                         "FFF": [(d, 109.10, 10) for d in hist] + [("2026-11-23", 109.10, 10), ("2026-11-24", 109.10, 10)]}, "2026-11-24")
    out = market_refresh.refresh(settings, end=date(2026, 11, 24), http=http, now=utc("2026-11-24 16:00"))
    assert out["rows"] == 4
    adj = adjustments.load(settings.market_updates_path)
    assert adj[["symbol", "ex_date", "source"]].values.tolist() == [["KKK", date(2026, 11, 23), "yahoo"]]
    assert adj["factor"].iloc[0] == pytest.approx(2.0)
    got = store_rows(settings, "KKK")
    assert got["2026-11-23"][0] == 41.0 and got["2026-11-23"][1] == pytest.approx(0.0)        # the ex-day: 82 then, 41 on today's scale
    assert got["2026-11-24"][1] == pytest.approx(0.02)
    read = load_auto(settings, date(2026, 11, 19), date(2026, 11, 24), ["KKK"]).set_index("trade_date")["close"]
    assert read[date(2026, 11, 20)] == pytest.approx(41.0) and read[date(2026, 11, 24)] == pytest.approx(41.82)
    assert adjustments.pending(settings.market_updates_path) == {"KKK": date(2026, 11, 23)}          # the serving rows are due

    # the serving database gets KKK's whole history written over, and its patterns from the ex_date found again
    cols = ", ".join(f"{c}" for c in mysql_sink.MARKET_COLS)
    db = Serving(f"CREATE TABLE market_daily ({cols}, PRIMARY KEY (symbol, trade_date));"
                 "CREATE TABLE patterns (symbol, trade_date, pattern, category, direction, strength, detail, PRIMARY KEY (symbol, trade_date, pattern));")
    db.db.executemany("INSERT INTO market_daily (symbol, trade_date, close, source) VALUES (?, ?, 82.0, 'sqlite')", [("KKK", d) for d in hist])
    db.db.executemany("INSERT INTO patterns (symbol, trade_date, pattern) VALUES (?, '2026-11-23', 'rsi_oversold')", [("KKK",), ("FFF",)])
    out = daily.rewrite_adjusted(settings, db, date(2026, 11, 24))
    assert out["symbols"] == ["KKK"] and out["left"] == 0
    assert db.rows("SELECT close FROM market_daily WHERE symbol = 'KKK' AND trade_date = ?", (hist[-1],)) == [(41.0,)]
    assert db.rows("SELECT symbol FROM patterns WHERE pattern = 'rsi_oversold'") == [("FFF",)]     # KKK's is gone, another symbol's stays
    assert db.rows("SELECT COUNT(*) FROM patterns WHERE symbol = 'KKK'") == [(out["patterns"],)]
    assert adjustments.pending(settings.market_updates_path) == {} and daily.rewrite_adjusted(settings, db, date(2026, 11, 24)) == {}
    # the next day nothing more is found: the store, read on today's scale, and Yahoo agree
    again = world_charts({"KKK": [(d, 41.0, 200) for d in hist] + [("2026-11-23", 41.0, 200), ("2026-11-24", 41.82, 200), ("2026-11-25", 42.0, 200)],
                          "FFF": [(d, 109.10, 10) for d in hist] + [("2026-11-23", 109.10, 10), ("2026-11-24", 109.10, 10), ("2026-11-25", 109.10, 10)]}, "2026-11-25")
    market_refresh.refresh(settings, end=date(2026, 11, 25), http=again, now=utc("2026-11-25 16:00"))
    assert len(adjustments.load(settings.market_updates_path)) == 1


def test_a_bonus_issue_yahoo_has_not_adjusted_for_waits_for_the_custody_data(full):
    """PKART: 82.00, then 5.83 with Yahoo's history left as it was: a -93 % day. The custody
    totals show the 13.19-fold share count a few days later; until then the change is empty."""
    settings, hist = full
    stocks = lambda extra: {"KKK": [(d, 82.0, 200) for d in hist] + extra, "FFF": [(d, 109.10, 10) for d in hist] + [(e[0], 109.10, 10) for e in extra]}  # noqa: E731
    market_refresh.refresh(settings, end=date(2026, 11, 23), http=world_charts(stocks([("2026-11-23", 5.83, 9000)]), "2026-11-23"), now=utc("2026-11-23 16:00"))
    assert store_rows(settings, "KKK")["2026-11-23"] == (5.83, None)               # no -93 % day
    assert [j[:2] for j in adjustments.open_jumps(settings.market_updates_path, date(2026, 11, 23))] == [("KKK", date(2026, 11, 23))]

    with sqlite3.connect(settings.takas_db_path) as conn:                         # the custody data catches up two days later
        conn.execute("CREATE TABLE snapshot (symbol TEXT, date TEXT, price REAL, total REAL, lots REAL, holders INTEGER, fetched_at TEXT)")
        conn.executemany("INSERT INTO snapshot VALUES ('KKK', ?, 0, ?, ?, 1, '')", [("2026-11-19", 11048496.5, 0), ("2026-11-20", 11048496.5, 0),
                                                                                  ("2026-11-23", 11048496.5, 0), ("2026-11-25", 145694453.88, 0)])
    market_refresh.refresh(settings, end=date(2026, 11, 25), http=world_charts(stocks([("2026-11-23", 5.83, 9000), ("2026-11-24", 5.90, 9000), ("2026-11-25", 5.85, 9000)]), "2026-11-25"),
                           now=utc("2026-11-25 16:00"))
    adj = adjustments.load(settings.market_updates_path)
    assert adj[["symbol", "ex_date", "source"]].values.tolist() == [["KKK", date(2026, 11, 23), "takas"]]
    got = store_rows(settings, "KKK")
    assert got["2026-11-23"][1] == pytest.approx(5.83 * 145694453.88 / 11048496.5 / 82.0 - 1)     # the day's own move, stored again
    assert got["2026-11-24"][1] == pytest.approx(5.90 / 5.83 - 1)
    assert adjustments.open_jumps(settings.market_updates_path, date(2026, 11, 25)) == []
    # the new days of the run that found the explanation get their indicators too: they were
    # computed first with the jump still unexplained (empty), and are stored after the rebuild
    for day in ("2026-11-23", "2026-11-24", "2026-11-25"):
        assert None not in store_indicators(settings, "KKK", day), day


def test_custody_data_that_arrives_after_a_quiet_day_fills_that_runs_new_day(full):
    """Jump on one run, a quiet day on the next, the custody totals before the third: the third
    run's own day is computed on the adjusted series, not left empty for good."""
    settings, hist = full
    stocks = lambda extra: {"KKK": [(d, 82.0, 200) for d in hist] + extra, "FFF": [(d, 109.10, 10) for d in hist] + [(e[0], 109.10, 10) for e in extra]}  # noqa: E731
    days = [("2026-11-23", 5.83, 9000), ("2026-11-24", 5.90, 9000), ("2026-11-25", 5.85, 9000)]
    for n, day in enumerate(("2026-11-23", "2026-11-24")):
        market_refresh.refresh(settings, end=date.fromisoformat(day), http=world_charts(stocks(days[:n + 1]), day), now=utc(f"{day} 16:00"))
    assert None in store_indicators(settings, "KKK", "2026-11-24")                 # still unexplained
    with sqlite3.connect(settings.takas_db_path) as conn:
        conn.execute("CREATE TABLE snapshot (symbol TEXT, date TEXT, price REAL, total REAL, lots REAL, holders INTEGER, fetched_at TEXT)")
        conn.executemany("INSERT INTO snapshot VALUES ('KKK', ?, 0, ?, 0, 1, '')", [("2026-11-19", 11048496.5), ("2026-11-20", 11048496.5),
                                                                              ("2026-11-23", 11048496.5), ("2026-11-25", 145694453.88)])
    market_refresh.refresh(settings, end=date(2026, 11, 25), http=world_charts(stocks(days), "2026-11-25", ("2026-11-25",)), now=utc("2026-11-25 16:00"))
    assert adjustments.load(settings.market_updates_path)["symbol"].tolist() == ["KKK"]
    for day in ("2026-11-23", "2026-11-24", "2026-11-25"):
        assert None not in store_indicators(settings, "KKK", day), day


def test_a_step_in_the_ratio_of_closes_is_a_split_and_a_single_odd_close_is_not():
    d = [date(2026, 12, 1) + timedelta(days=n) for n in range(10)]
    assert adjustments.yahoo_breaks([(x, 13.0) for x in d[:7]] + [(x, 1.0) for x in d[7:9]], d[9]) == [(d[7], 13.0)]   # ONCSM: adjusted on a stored day
    assert adjustments.yahoo_breaks([(x, 2.0) for x in d[:9]], d[9]) == [(d[9], 2.0)]                                    # adjusted on the new day
    assert adjustments.yahoo_breaks([(x, 1.0) for x in d[:8]] + [(d[8], 1.04)], d[9]) == []                              # a corrected close
    assert adjustments.yahoo_breaks([(x, 1.0) for x in d[:4]] + [(d[4], 1.3)] + [(x, 1.0) for x in d[5:9]], d[9]) == []
    assert adjustments.yahoo_breaks([(x, 1.005) for x in d[:9]], d[9]) == []                                             # rounding
    assert adjustments.yahoo_breaks([], d[9]) == []
    assert adjustments.takas_factor([(d[0], 100.0), (d[4], 200.0)], d[2], 0.52) == pytest.approx(2.0)
    assert adjustments.takas_factor([(d[0], 100.0), (d[4], 100.0)], d[2], 0.52) is None                                 # the lots did not change (yet)
    assert adjustments.takas_factor([(d[0], 100.0), (d[4], 200.0)], d[2], 0.2) is None                                  # and do not explain the move


def test_indicators_that_still_reach_over_an_unexplained_jump_are_left_empty():
    """DUNYH after a year of filler bars: 114.80, then 14.36; its RSI stayed near 21 and its SMA 50 near 100 for weeks."""
    import numpy as np
    from finsent.market import compute_indicators
    days = [date(2026, 1, 1) + timedelta(days=n) for n in range(300)]
    close = np.r_[np.linspace(100, 115, 240), np.linspace(14.4, 12.0, 60)]
    out, jumps = market_refresh._blank_after_jumps(compute_indicators(pd.DataFrame({"symbol": "DDD", "trade_date": days, "close": close})))
    assert [(s, d) for s, d, _ in jumps] == [("DDD", days[240])] and jumps[0][2] == pytest.approx(14.4 / 115)
    row = lambda n: out.iloc[n]  # noqa: E731
    assert np.isnan(row(240)["pct_change"]) and row(241)["pct_change"] == pytest.approx(close[241] / close[240] - 1)
    assert np.isnan(row(259)["rsi_14"]) and np.isnan(row(270)["sma_50"]) and not np.isnan(row(265)["bb_mid"])
    assert np.isnan(row(299)["sma_200"]) and not np.isnan(row(239)["sma_200"])        # before the jump nothing changes
    calm = compute_indicators(pd.DataFrame({"symbol": "C", "trade_date": days, "close": np.linspace(10, 12, 300)}))
    assert market_refresh._blank_after_jumps(calm)[1] == []


REPAIR_DAYS = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"]


def repair_fixture(settings, hist, monkeypatch) -> Serving:
    """KKK: PKART's bonus issue the custody data explains; FFF: three filler bars, then a jump."""
    new = REPAIR_DAYS
    with sqlite3.connect(settings.market_updates_path) as conn:
        market_refresh._ensure_table(conn)
        rows = [("KKK", d, c, c, c * 1.01, c * 0.99, 100.0, 1e6, -0.93 if d == new[0] else 0.0) for d, c in zip(new, (5.83, 5.90, 5.85, 5.80))]
        rows += [("FFF", d, 109.10, 109.10, 109.10, 109.10, 0.0, 0.0, 0.0) for d in new[:3]] + [("FFF", new[3], 14.36, 14.36, 14.5, 14.2, 9e3, 1e5, -0.87)]
        conn.executemany("INSERT INTO model_data (symbol, date, close, open, high, low, volume, volume_try, pct_change) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    with sqlite3.connect(settings.takas_db_path) as conn:
        conn.execute("CREATE TABLE snapshot (symbol TEXT, date TEXT, price REAL, total REAL, lots REAL, holders INTEGER, fetched_at TEXT)")
        conn.executemany("INSERT INTO snapshot VALUES ('KKK', ?, 0, ?, 0, 1, '')", [(new[0], 11048496.5), (new[2], 145694453.88)])
    yahoo = Http({"KKK.IS": bars_chart([(d, 82.0, 100) for d in hist] + [(d, c, 100) for d, c in zip(new, (5.83, 5.90, 5.85, 5.80))], "2026-11-27"),
                  "FFF.IS": bars_chart([(d, 109.10, 100) for d in hist] + [(d, 109.10, 0) for d in new], "2026-11-27")})
    monkeypatch.setattr(world, "Http", lambda *a, **k: yahoo)
    cols = ", ".join(mysql_sink.MARKET_COLS)
    db = Serving(f"CREATE TABLE market_daily ({cols}, PRIMARY KEY (symbol, trade_date));"
                 "CREATE TABLE patterns (symbol, trade_date, pattern, category, direction, strength, detail, PRIMARY KEY (symbol, trade_date, pattern));")
    db.db.executemany("INSERT INTO market_daily (symbol, trade_date, close, volume_try, source) VALUES ('FFF', ?, 109.10, 0, 'yahoo')", [(d,) for d in new[:3]])
    db.db.execute("INSERT INTO patterns (symbol, trade_date, pattern) VALUES ('KKK', '2026-11-23', 'rsi_oversold')")
    monkeypatch.setattr(mysql_sink, "connect", db.connect)

    return db


def test_the_one_off_repair_reads_only_until_asked_and_then_mends_both_sides(full, monkeypatch):
    from finsent import bist_repair
    settings, hist = full
    db = repair_fixture(settings, hist, monkeypatch)

    dry = bist_repair.run(settings, None, [], apply=False)
    assert dry["actions"] == [["KKK", "2026-11-23", pytest.approx(13.1868, abs=1e-4), "takas"]]
    assert dry["unexplained"] == [["FFF", "2026-11-26", pytest.approx(round(14.36 / 109.10, 4))]] and dry["fillers"] == {"FFF": 3}
    assert dry["serving_now"] == {"filler_rows": 3, "patterns_after": 1}
    assert adjustments.load(settings.market_updates_path).empty and len(store_rows(settings, "FFF")) == 4          # nothing was written
    assert not [s for s in db.statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]

    out = bist_repair.run(settings, None, [], apply=True)
    assert out["local"] == {"actions": 1, "fillers_removed": 3, "rows_recomputed": 5}
    assert list(store_rows(settings, "FFF")) == ["2026-11-26"] and store_rows(settings, "FFF")["2026-11-26"][1] is None
    assert store_rows(settings, "KKK")["2026-11-23"][1] == pytest.approx(5.83 * 13.1868 / 82.0 - 1, abs=1e-4)
    assert db.rows("SELECT COUNT(*) FROM market_daily WHERE symbol = 'FFF' AND volume_try = 0") == [(0,)]
    assert db.rows("SELECT close FROM market_daily WHERE symbol = 'KKK' AND trade_date = ?", (hist[-1],))[0][0] == pytest.approx(82.0 / 13.1868, abs=1e-4)
    assert db.rows("SELECT COUNT(*) FROM patterns WHERE pattern = 'rsi_oversold'") == [(0,)]
    assert adjustments.pending(settings.market_updates_path) == {}
    again = bist_repair.run(settings, None, [], apply=False)                      # a second run finds nothing more to do
    assert again["actions"] == [] and again["fillers"] == {} and [u[0] for u in again["unexplained"]] == ["FFF"]
    assert again["due_from_earlier_run"] == {}


def test_a_repair_that_stops_half_way_is_finished_by_running_it_again(full, monkeypatch):
    """The serving step fails on KKK after FFF was committed (a lost connection, a refused write):
    the local step is done and the plan no longer finds KKK's action or FFF's fillers, but the
    filler rows are already gone from the serving side, and a second --apply writes KKK."""
    from finsent import bist_repair
    settings, hist = full
    db = repair_fixture(settings, hist, monkeypatch)
    real = mysql_sink.upsert

    def failing(conn, table, df, *a, **k):
        if table == "market_daily" and "KKK" in set(df["symbol"]):
            raise RuntimeError("Lost connection to MySQL server during query")
        return real(conn, table, df, *a, **k)

    monkeypatch.setattr(mysql_sink, "upsert", failing)
    with pytest.raises(RuntimeError):
        bist_repair.run(settings, None, [], apply=True)
    assert db.rows("SELECT COUNT(*) FROM market_daily WHERE symbol = 'FFF' AND volume_try = 0") == [(0,)]
    assert db.rows("SELECT COUNT(*) FROM market_daily WHERE symbol = 'KKK'") == [(0,)]            # rolled back, not half written
    assert db.rows("SELECT COUNT(*) FROM market_daily WHERE symbol = 'FFF'") != [(0,)]           # FFF's own transaction stays
    assert adjustments.pending(settings.market_updates_path) == {"KKK": date(2026, 11, 23)}

    monkeypatch.setattr(mysql_sink, "upsert", real)
    dry = bist_repair.run(settings, None, [], apply=False)
    assert dry["actions"] == [] and dry["fillers"] == {} and dry["due_from_earlier_run"] == {"KKK": "2026-11-23"}
    out = bist_repair.run(settings, None, [], apply=True)
    assert "KKK" in out["serving"]["symbols"]
    assert db.rows("SELECT close FROM market_daily WHERE symbol = 'KKK' AND trade_date = ?", (hist[-1],))[0][0] == pytest.approx(82.0 / 13.1868, abs=1e-4)
    assert db.rows("SELECT COUNT(*) FROM patterns WHERE pattern = 'rsi_oversold'") == [(0,)]
    assert adjustments.pending(settings.market_updates_path) == {} and bist_repair.due(settings) == {}


def test_each_rewritten_symbol_is_its_own_transaction(full, monkeypatch):
    settings, hist = full
    db = repair_fixture(settings, hist, monkeypatch)
    commits = []
    monkeypatch.setattr(db, "commit", lambda: (commits.append(db.db.execute("SELECT DISTINCT symbol FROM market_daily ORDER BY symbol").fetchall()), db.db.commit()))
    marked = []
    out = daily.rewrite_symbols(settings, db, {"FFF": date(2026, 11, 26), "KKK": date(2026, 11, 23), "ZZZ": date(2026, 11, 23)}, date(2026, 11, 27), done=marked.append)
    assert out["symbols"] == ["FFF", "KKK", "ZZZ"] and len(commits) == 2
    assert commits[0] == [("FFF",)] and commits[1] == [("FFF",), ("KKK",)]
    assert marked == ["FFF", "KKK", "ZZZ"]                     # ZZZ has no rows: nothing to write, nothing left due


def test_a_failed_rewrite_does_not_fail_the_days_load(full, monkeypatch):
    """The day's rows are committed before the rewrite: an error there is logged and reported, the
    symbols it did not reach stay pending for the next evening, and the run itself is not failed."""
    settings, _ = full
    db = Serving("CREATE TABLE market_daily (symbol, trade_date, PRIMARY KEY (symbol, trade_date));")
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    monkeypatch.setattr(daily, "kap_codes", lambda conn, today: set())
    monkeypatch.setattr(market_refresh, "refresh", lambda *a, **k: {"rows": 0})
    monkeypatch.setattr(daily, "local_days", lambda settings, since: {})
    monkeypatch.setattr(daily, "serving_days", lambda conn, since: {})

    def boom(*a, **k):
        raise RuntimeError("Transaction is too large")

    monkeypatch.setattr(daily, "rewrite_adjusted", boom)
    out = daily.bist(settings, now=datetime(2026, 11, 24, 19, 0))
    assert out["rewritten"] == {"error": "Transaction is too large"} and out["failed"] == 0 and out["changed"] is False


def test_every_extract_market_reader_gets_the_prices_on_todays_scale(full):
    """forecast, forecast3, kap_topics and the jobs read through extract_market: after a recorded
    action they get the days before it divided by its factor, in both stores' readers (by design:
    a 1:2 split is not a -50 % day for a model; the weekly retrain trains on the same series)."""
    settings, hist = full
    with sqlite3.connect(settings.market_updates_path) as conn:
        market_refresh._ensure_table(conn)
        conn.execute("INSERT INTO model_data (symbol, date, close, volume_try) VALUES ('KKK', '2026-11-23', 41.0, 1e6)")
        adjustments.record(conn, "KKK", date(2026, 11, 23), 2.0, "manual")
    for source in ("auto", "sqlite"):
        got = market.extract_market(replace(settings, market_source=source), date(2026, 11, 1), date(2026, 11, 23), ["KKK", "FFF"])
        kkk = got[got["symbol"] == "KKK"].set_index("trade_date")["close"]
        assert kkk[date.fromisoformat(hist[-1])] == pytest.approx(41.0), source              # 82 before the split, on today's scale
        assert (got.loc[got["symbol"] == "FFF", "close"] == 109.10).all(), source            # another symbol is left as it was
    assert market.extract_market(settings, date(2026, 11, 23), date(2026, 11, 23), ["KKK"])["close"].tolist() == [41.0]
