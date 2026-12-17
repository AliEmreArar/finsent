"""The latest quotes (live.py): reading the sources' answers, which session they belong to, the
gram prices. The answers below have the shape the sources give; the numbers are made up. No test
reaches Yahoo, Binance or a database.
"""
import json
from datetime import datetime, timezone

import pytest

from finsent import live, world
from finsent.instruments import OZ_TO_GRAM


def ts(text: str) -> int:
    """A UTC time, "2026-12-07 11:45", as Unix seconds."""
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())


def spark(code: str, day: str, closes: list, prev: float, first: str = "06:55", start: str = "06:30", end: str = "15:00", step: int = 300) -> dict:
    """One symbol of a spark answer: 5-minute closes of ``day`` from ``first`` (UTC), a trading period."""
    t0 = ts(f"{day} {first}")
    return {code: {"symbol": code, "timestamp": [t0 + i * step for i in range(len(closes))], "close": closes, "dataGranularity": 300,
                   "start": ts(f"{day} {start}"), "end": ts(f"{day} {end}"), "previousClose": prev, "chartPreviousClose": prev}}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to reach a real source")
    monkeypatch.setattr(world.urllib.request, "urlopen", refuse)


def test_a_spark_answer_gives_the_last_close_that_has_a_value_and_the_previous_close():
    payload = spark("THYAO.IS", "2026-12-07", [319.75, 319.0, 317.75, 318.5, None], 315.0) | spark("EMPTY.IS", "2026-12-07", [None, None], 10.0)
    payload |= {"error": "not a symbol"}                                       # anything that is not a symbol's object is passed over
    got = live.parse_spark(payload)
    assert set(got) == {"THYAO.IS"}                                            # no close at all: not a quote
    q = got["THYAO.IS"]
    assert q["price"] == 318.5 and q["ts"] == ts("2026-12-07 07:10") and q["prev_close"] == 315.0
    assert (q["high"], q["low"]) == (319.75, 317.75) and len(q["points"]) == 4
    assert live.change_pct(318.5, 315.0) == 1.1111 and live.change_pct(318.5, None) is None and live.change_pct(1.0, 0.0) is None
    assert live.parse_spark({}) == {} and live.parse_spark(None) == {}


def test_times_are_istanbul_wall_clock_and_days_are_the_exchanges():
    assert live.istanbul(ts("2026-12-07 11:45")) == datetime(2026, 12, 7, 14, 45)
    late = ts("2026-12-07 21:55")                                               # five to five in New York, almost one at night in Istanbul
    assert live.istanbul(late) == datetime(2026, 12, 8, 0, 55)
    assert str(live.local_day(late, "America/New_York")) == "2026-12-07"       # the trading day is New York's
    assert str(live.local_day(late, "Europe/Istanbul")) == "2026-12-08"


def test_a_session_is_open_inside_the_reported_period_once_its_bars_arrive():
    start, end = ts("2026-12-07 06:30"), ts("2026-12-07 15:00")
    assert live.session(ts("2026-12-07 11:50"), start, end, ts("2026-12-07 11:35")) == "open"
    assert live.session(ts("2026-12-07 15:05"), start, end, ts("2026-12-07 15:00")) == "closed"          # after the close
    # a holiday or a weekend: the source still reports the last session's period, which is over
    assert live.session(ts("2026-12-12 11:50"), ts("2026-12-11 06:30"), ts("2026-12-11 15:00"), ts("2026-12-11 15:00")) == "closed"
    # a period that has begun but none of its bars is here yet (the first delayed minutes; a holiday reported as a day)
    assert live.session(ts("2026-12-07 06:40"), start, end, ts("2026-12-04 15:00")) == "closed"
    assert live.session(ts("2026-12-07 11:50"), None, None, ts("2026-12-07 11:35")) == "closed"


def test_stocks_of_the_session_are_written_and_a_symbol_that_did_not_trade_today_is_left_out():
    now = ts("2026-12-07 11:50")
    quotes = live.parse_spark(spark("AAA.IS", "2026-12-07", [10.0, 10.2, 10.1], 10.0) | spark("BBB.IS", "2026-12-07", [5.0, 4.9], 5.0)
                              | spark("HALT.IS", "2026-12-04", [7.0, 7.1], 6.9))
    codes = live.yahoo_codes("bist", ["AAA", "BBB", "HALT"])
    assert codes == {"AAA.IS": "AAA", "BBB.IS": "BBB", "HALT.IS": "HALT"}
    rows, info = live.stock_rows("bist", {codes[c]: q for c, q in quotes.items()}, now)
    assert [r["symbol"] for r in rows] == ["AAA", "BBB"] and info["stale"] == 1
    a = rows[0]
    assert a["market"] == "bist" and a["price"] == 10.1 and a["prev_close"] == 10.0 and a["change_pct"] == 1.0
    assert (a["day_high"], a["day_low"], a["volume"]) == (10.2, 10.0, None)                     # volume is not in the answer: never made up
    assert a["bar_time"] == datetime(2026, 12, 7, 10, 5) and a["fetched_at"] == datetime(2026, 12, 7, 14, 50)
    assert info | {"lag_min": 0} == {"as_of": "2026-12-07 10:05:00", "day": "2026-12-07", "session": "open", "delay_min": 15, "n": 2,
                                    "stale": 1, "lag_min": 0}
    assert info["lag_min"] == 285                                                               # the newest bar was that old: the reader can see it
    # on a weekend the newest session is Friday's: every symbol is from it, and it is closed
    friday = live.parse_spark(spark("AAA.IS", "2026-12-04", [10.0], 9.9, first="15:00"))
    rows, info = live.stock_rows("bist", {"AAA": friday["AAA.IS"]}, ts("2026-12-05 23:00"))
    assert len(rows) == 1 and (info["day"], info["session"], info["as_of"]) == ("2026-12-04", "closed", "2026-12-04 18:00:00") and "lag_min" not in info
    assert live.stock_rows("bist", {}, now) == ([], {"n": 0, "stale": 0})


def test_us_symbols_go_out_under_the_sources_codes_and_the_day_is_new_yorks():
    assert live.yahoo_codes("us", ["AAPL", "BRKB", "BFB", "SPX"]) == {"AAPL": "AAPL", "BRK-B": "BRKB", "BF-B": "BFB", "^GSPC": "SPX"}
    q = live.parse_spark(spark("AAPL", "2026-12-07", [345.0, 346.0], 340.0, first="20:50", start="14:30", end="21:00"))["AAPL"]
    rows, info = live.stock_rows("us", {"AAPL": q}, ts("2026-12-07 20:58"))
    assert info["day"] == "2026-12-07" and info["session"] == "open" and rows[0]["bar_time"] == datetime(2026, 12, 7, 23, 55)


def test_a_gram_price_changes_with_the_metal_and_with_the_dollar():
    gold = live.parse_spark(spark("GC=F", "2026-12-07", [4000.0, 4040.0], 4000.0, first="10:00"))["GC=F"]              # +1 %
    usd = live.parse_spark(spark("USDTRY=X", "2026-12-07", [50.0, 51.0], 50.0, first="10:00"))["USDTRY=X"]            # +2 %
    g = live.gram(gold, usd)
    assert g["price"] == pytest.approx(4040.0 * 51.0 / OZ_TO_GRAM)
    assert g["prev_close"] == pytest.approx(4000.0 * 50.0 / OZ_TO_GRAM)          # yesterday's ounce at yesterday's rate
    assert live.change_pct(g["price"], g["prev_close"]) == pytest.approx(3.02, abs=1e-4)         # 1.01 x 1.02: not the metal's 1 % alone
    assert g["low"] == pytest.approx(4000.0 * 50.0 / OZ_TO_GRAM) and g["high"] == pytest.approx(g["price"]) and g["ts"] == usd["ts"]
    rows, info = live.instrument_rows({"XAUUSD": gold, "USDTRY": usd}, ts("2026-12-07 10:20"))
    by = {r["symbol"]: r for r in rows}
    assert set(by) == {"XAUUSD", "USDTRY", "ALTIN"}                               # no silver quote: no gram silver, nothing invented
    assert by["ALTIN"]["change_pct"] == pytest.approx(3.02, abs=1e-4) and by["XAUUSD"]["change_pct"] == 1.0 and by["USDTRY"]["change_pct"] == 2.0
    assert info["session"] == "open" and info["day"] == "2026-12-07" and info["n"] == 3
    assert live.instrument_rows({"XAUUSD": gold, "USDTRY": usd}, ts("2026-12-07 12:00"))[1]["session"] == "closed"     # nothing fresher than 45 minutes
    assert live.instrument_rows({}, 0.0) == ([], {"n": 0})


def test_the_four_new_metals_are_instruments_like_the_old_ones():
    from finsent.instruments import INSTRUMENTS, USD_QUOTED

    assert {s: INSTRUMENTS[s]["yahoo"] for s in ("XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD")} == {"XAUUSD": "GC=F", "XAGUSD": "SI=F", "XPTUSD": "PL=F", "XPDUSD": "PA=F"}
    assert {s: INSTRUMENTS[s]["derived"] for s in ("ALTIN", "GUMUS", "PLATIN", "PALADYUM")} == {
        "ALTIN": ("XAUUSD", "USDTRY"), "GUMUS": ("XAGUSD", "USDTRY"), "PLATIN": ("XPTUSD", "USDTRY"), "PALADYUM": ("XPDUSD", "USDTRY")}
    assert USD_QUOTED == {"XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD"} and all(len(s) <= 12 for s in INSTRUMENTS)


def ticker(symbol: str, last: str, before: str, count: int = 10, close_ms: int | None = None) -> dict:
    return {"symbol": symbol, "openPrice": before, "highPrice": "110.0", "lowPrice": "90.0", "lastPrice": last, "volume": "5.0",
            "quoteVolume": "500.0", "openTime": 0, "closeTime": close_ms or ts("2026-12-06 22:30") * 1000, "firstId": 1, "lastId": 2, "count": count}


def test_the_ticker_gives_the_pairs_the_app_carries_with_their_24_hour_numbers():
    now = ts("2026-12-06 22:30")
    tickers = [ticker("BTCUSDT", "105.0", "100.0"), ticker("ETHUSDT", "0.00000123", "0.00000120"), ticker("OTHERUSDT", "1.0", "1.0"),
               ticker("DEADUSDT", "1.0", "1.0", count=0), {"symbol": "ODDUSDT"}, "noise"]
    rows, info = live.crypto_rows(tickers, {"BTCUSDT", "ETHUSDT", "DEADUSDT", "ODDUSDT", "GONEUSDT"}, now)
    assert [r["symbol"] for r in rows] == ["BTCUSDT", "ETHUSDT"]                 # not asked for, no trade in 24 hours, unreadable: left out
    b = rows[0]
    assert b["price"] == 105.0 and b["prev_close"] == 100.0 and b["change_pct"] == 5.0 and b["volume"] == 500.0
    assert (b["day_high"], b["day_low"]) == (110.0, 90.0) and b["bar_time"] == datetime(2026, 12, 7, 1, 30)
    assert rows[1]["price"] == 0.00000123                                         # a coin that costs a millionth of a dollar keeps its digits
    assert info == {"as_of": "2026-12-07 01:30:00", "day": "2026-12-06", "session": "open", "delay_min": 0, "n": 2}      # the day is UTC's
    assert live.crypto_rows([], {"BTCUSDT"}, now) == ([], {"n": 0})


class Http:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, timeout=30.0, tries=3):
        self.calls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer).encode()


def test_symbols_are_asked_twenty_at_a_time_and_a_slow_down_answer_ends_the_asking():
    codes = [f"S{i:02d}.IS" for i in range(45)]
    http = Http([spark("S00.IS", "2026-12-07", [1.0], 1.0), spark("S20.IS", "2026-12-07", [2.0], 2.0), spark("S40.IS", "2026-12-07", [3.0], 3.0)])
    quotes, stats = live.fetch_spark(http, codes)
    assert set(quotes) == {"S00.IS", "S20.IS", "S40.IS"} and stats == {"calls": 3, "failed_calls": 0}
    assert [u.split("symbols=")[1].split("&")[0].count(",") + 1 for u in http.calls] == [20, 20, 5]
    assert all("range=1d&interval=5m" in u for u in http.calls)
    escaped = Http([{}])                                                          # a code is escaped, the commas between codes are not
    live.fetch_spark(escaped, ["^GSPC", "GC=F"])
    assert "symbols=%5EGSPC,GC%3DF&" in escaped.calls[0]

    limited = Http([spark("S00.IS", "2026-12-07", [1.0], 1.0), world.RateLimited("spark: HTTP 429"), spark("S40.IS", "2026-12-07", [3.0], 3.0)])
    quotes, stats = live.fetch_spark(limited, codes)
    assert set(quotes) == {"S00.IS"} and stats["stopped"] == "spark: HTTP 429" and len(limited.calls) == 2      # the third request was never made

    down = Http([RuntimeError("no route")] * 3 + [spark("S60.IS", "2026-12-07", [1.0], 1.0)])
    quotes, stats = live.fetch_spark(down, [f"S{i:02d}.IS" for i in range(80)])
    assert quotes == {} and stats["failed_calls"] == 3 and "stopped" in stats and len(down.calls) == 3


def test_a_pair_whose_last_trade_is_hours_old_is_not_a_live_quote():
    """PNUTUSDT: halted on Binance, still in the 24-hour ticker with its frozen -58 %, written
    over every 15 minutes with a fresh fetched_at, so the week-old rule never removed it."""
    from finsent.live import STALE_S
    now = ts("2026-12-18 01:45")
    tickers = [ticker("BTCUSDT", "105.0", "100.0", close_ms=now * 1000), ticker("PNUTUSDT", "0.0082", "0.0195", close_ms=ts("2026-12-16 15:00") * 1000),
               ticker("SLOWUSDT", "1.0", "1.0", close_ms=(now - STALE_S + 60) * 1000)]
    rows, info = live.crypto_rows(tickers, {"BTCUSDT", "PNUTUSDT", "SLOWUSDT"}, now)
    assert [r["symbol"] for r in rows] == ["BTCUSDT", "SLOWUSDT"] and info["n"] == 2


class Cursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        self.log.append((sql, args))

    def executemany(self, sql, rows):
        self.log.append((sql, list(rows)))

    def fetchone(self):
        return ('{}',)


class Conn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return Cursor(self.log)

    def commit(self):
        pass


def test_a_crypto_run_removes_every_pair_it_did_not_write_and_the_others_keep_a_week():
    now = ts("2026-12-18 01:45")
    row = {"symbol": "BTCUSDT", "market": "crypto", "price": 1.0, "prev_close": 1.0, "change_pct": 0.0, "day_high": 1.0, "day_low": 1.0,
           "volume": 1.0, "bar_time": live.istanbul(now), "fetched_at": live.istanbul(now)}
    for market, keep in (("crypto", live.istanbul(now)), ("bist", live.istanbul(now) - live.timedelta(days=live.KEEP_DAYS))):
        conn = Conn()
        live.write(conn, market, [row | {"market": market}], {"n": 1}, now)
        deletes = [args for sql, args in conn.log if sql.startswith("DELETE")]
        assert deletes == [(market, keep)], market


def test_bist_100s_previous_close_is_the_stored_close_of_the_session_before():
    """17 Dec 2026: Yahoo's previous close of XU100.IS was the 14th's (10888.30), so the day's
    +1.72 % from the 16th's 10707.80 read +0.03 % in the hero and the tiles."""
    from datetime import date
    stale = spark("XU100.IS", "2026-12-17", [10850.0, 10891.46], 10888.30)
    quotes = live.parse_spark(stale)
    q = {"XU100": quotes["XU100.IS"]}
    rows, _ = live.instrument_rows(q, ts("2026-12-17 15:30"), {"XU100": 10707.80})
    assert rows[0]["prev_close"] == 10707.80 and rows[0]["change_pct"] == pytest.approx(1.7149, abs=1e-3)
    assert live.instrument_rows(q, ts("2026-12-17 15:30"))[0][0]["change_pct"] == pytest.approx(0.029, abs=1e-3)      # without it: the source's
    day = date(2026, 12, 16)
    assert live.pick_prev("XU100", 10888.30, (day, 10707.80), day) == 10707.80
    assert live.pick_prev("XU100", 10888.30, (date(2026, 12, 15), 10896.60), day) == 10888.30       # the stored day is behind: the source's
    assert live.pick_prev("XU100", 10888.30, None, day) == 10888.30 and live.pick_prev("XU100", None, (day, 10707.80), None) is None
