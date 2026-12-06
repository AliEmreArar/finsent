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

from finsent import daily, instruments, market_refresh, world
from finsent.config import get_settings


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

    index = lambda days: Http({"^GSPC": chart(days, "2026-12-07", zone="America/New_York", offset=-18000, at="14:30", period=("14:30", "21:00"))})  # noqa: E731
    weekend = index([("2026-12-03", 7000.0), ("2026-12-04", 7100.0)])
    assert daily.nothing_new(s, "us", utc("2026-12-06 09:00"), weekend) is True and weekend.calls == ["^GSPC"]     # one request, not five hundred
    monday = [("2026-12-04", 7100.0), ("2026-12-07", 7150.0)]
    assert daily.nothing_new(s, "us", utc("2026-12-07 22:00"), index(monday)) is False                            # a session has closed since
    assert daily.nothing_new(s, "us", utc("2026-12-07 20:00"), index(monday)) is True                             # it is still open: nothing finished

    with world.connect(s) as conn:                                                 # a run that was stopped: three symbols have the 5th
        conn.executemany("INSERT INTO bar (market, symbol, date, close) VALUES ('crypto', ?, '2026-12-05', 1.0)", [(f"C{i}USDT",) for i in range(3)])
    assert daily.nothing_new(s, "crypto", utc("2026-12-06 12:00")) is False        # the newest day is not whole: the update runs
