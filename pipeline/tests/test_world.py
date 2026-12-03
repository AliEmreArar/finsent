"""Crypto and US stocks: reading the sources' replies, taking the bars, what the studies get.

The ``Http`` below answers like the sources do; the pairs, tickers and prices are made up.
No test reaches Binance, Yahoo or Wikipedia.
"""
import json
import urllib.error
from dataclasses import replace
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from finsent import world
from finsent.config import get_settings

DAY = 86_400_000
T0 = int(datetime(2026, 11, 20, tzinfo=timezone.utc).timestamp() * 1000)
NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)                   # the bar of the 25th is still open


def kline(day: int, close: float, volume: float = 10.0, taker: float = 0.6) -> list:
    """Binance's kline row for ``day`` days after 20 Nov 2026."""
    start = T0 + day * DAY
    value = close * volume
    return [start, str(close * 0.99), str(close * 1.02), str(close * 0.98), str(close), str(volume), start + DAY - 1,
            str(value), 100, str(volume * taker), str(value * taker), "0"]


class FakeHttp:
    """Answers by URL. ``calls`` keeps what was asked."""

    def __init__(self, pairs=None, klines=None, charts=None, wiki="", limited=()):
        self.pairs, self.klines, self.charts, self.wiki, self.limited, self.calls = pairs or [], klines or {}, charts or {}, wiki, set(limited), []

    def get(self, url, timeout=30.0, tries=3):
        self.calls.append(url)
        if "exchangeInfo" in url:
            return json.dumps({"symbols": self.pairs}).encode()
        if "klines" in url:
            q = dict(p.split("=") for p in url.split("?")[1].split("&"))
            if q["symbol"] in self.limited:
                raise world.RateLimited("slow down")
            rows = [k for k in self.klines.get(q["symbol"], []) if k[0] >= int(q["startTime"])]
            return json.dumps(rows[:1000]).encode()
        if "wikipedia" in url:
            return json.dumps({"parse": {"wikitext": {"*": self.wiki}}}).encode()
        code = url.split("/chart/")[1].split("?")[0]
        if code not in self.charts:
            raise urllib.error.HTTPError(url, 404, "not found", None, None)
        return json.dumps(self.charts[code](url)).encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to reach a real source")
    monkeypatch.setattr(world.urllib.request, "urlopen", refuse)


@pytest.fixture
def settings(tmp_path):
    return replace(get_settings(), world_db_path=str(tmp_path / "world.db"))


def pair(symbol: str, base: str, status: str = "TRADING", quote: str = "USDT") -> dict:
    return {"symbol": symbol, "baseAsset": base, "quoteAsset": quote, "status": status}


def many_pairs(extra: list[dict]) -> list[dict]:
    return extra + [pair(f"C{i:03d}USDT", f"C{i:03d}") for i in range(120)]


def test_the_pairs_worth_ranking_leave_out_stablecoins_pegged_and_leveraged_tokens():
    info = {"symbols": [pair("BTCUSDT", "BTC"), pair("ETHBTC", "ETH", quote="BTC"), pair("USDCUSDT", "USDC"), pair("EURUSDT", "EUR"),
                        pair("WBTCUSDT", "WBTC"), pair("BTCUPUSDT", "BTCUP", "BREAK"), pair("BTCDOWNUSDT", "BTCDOWN", "BREAK"),
                        pair("JUPUSDT", "JUP"), pair("ETHBULLUSDT", "ETHBULL", "BREAK"), pair("ETHBEARUSDT", "ETHBEAR", "BREAK"),
                        pair("LUNAUSDT", "LUNA", "BREAK"), pair("牛USDT", "牛")]}
    got = {p["symbol"]: p["status"] for p in world.crypto_pairs(info)}
    # JUP ends in "UP" but has no "JDOWN" twin: a coin, not a leveraged token. A delisted pair is kept.
    assert got == {"BTCUSDT": "listed", "JUPUSDT": "listed", "LUNAUSDT": "delisted"}


def test_klines_are_read_without_the_open_bar_and_without_days_that_did_not_trade():
    rows = [kline(0, 100.0), kline(1, 110.0, volume=0.0), kline(2, 120.0), kline(5, 130.0)]       # day 5 = the 25th, still open
    got = world.parse_klines(rows, int(NOW.timestamp() * 1000))
    assert [r[0] for r in got] == ["2026-11-20", "2026-11-22"]
    d, o, h, lo, c, vol, value, trades, taker = got[0]
    assert (c, vol, value, trades) == (100.0, 10.0, 1000.0, 100) and taker == pytest.approx(600.0)


def test_crypto_update_takes_new_bars_only_and_a_delisted_pair_once(settings):
    pairs = many_pairs([pair("BTCUSDT", "BTC"), pair("OLDUSDT", "OLD", "BREAK")])
    klines = {"BTCUSDT": [kline(d, 100.0 + d) for d in range(6)], "OLDUSDT": [kline(0, 5.0), kline(1, 4.0)]}
    http = FakeHttp(pairs, klines)
    first = world.update_crypto(settings, http=http, now=NOW)
    assert first["pairs"] == 122 and not first["aborted"] and first["last_bar"] == "2026-11-24"
    with world.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM bar WHERE symbol = 'BTCUSDT'").fetchone()[0] == 5      # the open bar is not stored
        assert conn.execute("SELECT status, first_date, last_date FROM asset WHERE symbol = 'OLDUSDT'").fetchone() == ("delisted", "2026-11-20", "2026-11-21")
    http.calls.clear()
    later = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
    klines["BTCUSDT"] += [kline(6, 111.0), kline(7, 112.0)]
    world.update_crypto(settings, http=http, now=later)
    asked = [u for u in http.calls if "klines" in u]
    assert not any("OLDUSDT" in u for u in asked)                                                  # its history is over
    btc = next(u for u in asked if "BTCUSDT" in u)
    assert int(btc.split("startTime=")[1]) == T0 + 2 * DAY                                           # two days before the last stored bar
    with world.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT MAX(date), COUNT(*) FROM bar WHERE symbol = 'BTCUSDT'").fetchone() == ("2026-11-26", 7)


def test_a_slow_down_answer_stops_the_run(settings):
    pairs = many_pairs([pair("BTCUSDT", "BTC")])
    http = FakeHttp(pairs, {"BTCUSDT": [kline(0, 100.0)]}, limited={p["symbol"] for p in pairs})
    out = world.update_crypto(settings, http=http, now=NOW, workers=1)
    assert out["aborted"] and out["fetched"] == 0
    assert len([u for u in http.calls if "klines" in u]) < len(pairs)                                # the rest were never asked


def test_a_pair_list_that_looks_wrong_changes_nothing(settings):
    with pytest.raises(RuntimeError, match="looks wrong"):
        world.update_crypto(settings, http=FakeHttp([pair("BTCUSDT", "BTC")]), now=NOW)


WIKI = """{| class="wikitable sortable" id="constituents"
|-
![[Ticker symbol|Symbol]]
! Security !! [[GICS]] Sector !! GICS Sub-Industry !! Headquarters Location !! Date added !! CIK !! Founded
|-
|| {{NyseSymbol|MMM}}
|| [[3M]]
|| Industrials
|| Industrial Conglomerates
|| [[Saint Paul, Minnesota]]
|| 1957-03-04
|| 0000066740
|| 1902
|-
| {{NyseSymbol|BRK.B}} || [[Berkshire Hathaway]] || Financials || Multi-Sector Holdings || [[Omaha, Nebraska]] || 2010-02-16 || 0001067983 || 1839
|-
|| {{NasdaqSymbol|GOOGL}}
|| [[Alphabet Inc.|Alphabet Inc. (Class A)]]
|| Communication Services
|| Interactive Media & Services
|| [[Mountain View, California]]
|| 2014-04-03<ref>a note</ref>
|| 0001652044
|| 1998
|}"""


def test_the_member_list_is_read_from_the_wiki_table():
    got = world.parse_members(WIKI)
    assert [(m["ticker"], m["symbol"], m["code"]) for m in got] == [("MMM", "MMM", "MMM"), ("BRK.B", "BRKB", "BRK-B"), ("GOOGL", "GOOGL", "GOOGL")]
    assert got[2] == {"ticker": "GOOGL", "symbol": "GOOGL", "code": "GOOGL", "name": "Alphabet Inc. (Class A)",
                      "sector": "Communication Services", "added": "2014-04-03"}


def chart(days: list[tuple], dividends=None, splits=None, open_until=None) -> dict:
    """days: (date, close, volume). The session of ``open_until`` (a date) is still open."""
    ts = lambda d, hour=14, minute=30: int(datetime.fromisoformat(d).replace(hour=hour, minute=minute, tzinfo=timezone.utc).timestamp())  # noqa: E731
    events = {}
    if dividends:
        events["dividends"] = {str(i): {"date": ts(d), "amount": a} for i, (d, a) in enumerate(dividends)}
    if splits:
        events["splits"] = {str(i): {"date": ts(d), "numerator": 2, "denominator": 1} for i, d in enumerate(splits)}
    meta = {"gmtoffset": -18000}
    if open_until:
        meta["currentTradingPeriod"] = {"regular": {"start": ts(open_until), "end": ts(open_until, 21, 0)}}
    return {"chart": {"result": [{"meta": meta, "timestamp": [ts(d) for d, *_ in days], "events": events,
                                  "indicators": {"quote": [{"open": [c for _, c, _ in days], "high": [c * 1.01 for _, c, _ in days],
                                                            "low": [c * 0.99 for _, c, _ in days], "close": [c for _, c, _ in days],
                                                            "volume": [v for *_, v in days]}]}}]}}


def test_a_chart_reply_gives_bars_with_dividends_and_not_the_open_session():
    now = datetime(2026, 11, 25, 16, 0, tzinfo=timezone.utc)               # the session of the 25th is open
    payload = chart([("2026-11-23", 100.0, 1000), ("2026-11-24", 101.0, 1100), ("2026-11-25", 102.0, 300)],
                    dividends=[("2026-11-24", 0.5)], splits=["2026-11-23"], open_until="2026-11-25")
    rows, splits = world.parse_chart(payload, now)
    assert [r[0] for r in rows] == ["2026-11-23", "2026-11-24"] and splits == ["2026-11-23"]
    assert rows[1][4:] == (101.0, 1100, 0.5) and rows[0][6] is None
    assert world.parse_chart({"chart": {"result": None}}, now) == ([], [])


def members_wiki(n: int = 400) -> str:
    rows = "".join(f"\n|-\n|| {{{{NyseSymbol|T{i:03d}}}}}\n|| [[Company {i}]]\n|| Industrials\n|| Machinery\n|| [[Town]]\n|| 2001-01-0{i % 9 + 1}\n|| 1\n|| 1900" for i in range(n))
    return '{| class="wikitable"\n|-\n! Symbol !! Security' + rows + "\n|}"


def test_us_update_takes_new_bars_and_the_whole_history_again_after_a_split(settings):
    now = datetime(2026, 11, 25, 23, 0, tzinfo=timezone.utc)
    state = {"split": False}

    def t000(url):
        whole = int(url.split("period1=")[1].split("&")[0]) <= 946684800                           # asked from 1 Jan 2000
        if state["split"]:                                                                          # after a 2-for-1 split every price is halved
            return chart([("2026-11-20", 50.0, 2000), ("2026-11-23", 50.5, 2000), ("2026-11-24", 51.0, 2000)] if whole else [("2026-11-24", 51.0, 2000)],
                         splits=["2026-11-24"])
        return chart([("2026-11-20", 100.0, 1000), ("2026-11-23", 101.0, 1000)], dividends=[("2026-11-23", 1.0)])

    charts = {f"T{i:03d}": (lambda url: chart([("2026-11-23", 10.0, 500)])) for i in range(1, 400)}
    charts |= {"T000": t000, "%5EGSPC": lambda url: chart([("2026-11-23", 7000.0, 0)])}
    http = FakeHttp(wiki=members_wiki(), charts=charts)
    first = world.update_us(settings, http=http, now=now, workers=1)
    assert first["members"] == 400 and first["failed"] == 0 and first["rewritten"] == []
    with world.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT date, close, value, dividend FROM bar WHERE symbol = 'T000' ORDER BY date").fetchall() == [
            ("2026-11-20", 100.0, 100000.0, None), ("2026-11-23", 101.0, 101000.0, 1.0)]
        assert conn.execute("SELECT status FROM asset WHERE symbol = 'SPX'").fetchone()[0] == "index"
    state["split"] = True
    second = world.update_us(settings, http=http, now=now, workers=1)
    assert second["rewritten"] == ["T000"]
    with world.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT date, close FROM bar WHERE symbol = 'T000' ORDER BY date").fetchall() == [
            ("2026-11-20", 50.0), ("2026-11-23", 50.5), ("2026-11-24", 51.0)]


def test_returns_count_the_dividend_and_do_not_count_the_move_after_a_break_in_trading():
    days = pd.date_range("2026-01-01", periods=6)
    # us: a 1.00 dividend on day 3; a spin-off on day 5 that the price history was already adjusted for
    close = pd.DataFrame({"A": [100.0, 100.0, 99.0, 99.0, 99.0, 99.0], "B": [50.0, 50.0, 50.0, 50.0, 55.0, 55.0]}, index=days)
    div = pd.DataFrame({"A": [np.nan, np.nan, 1.0, np.nan, np.nan, np.nan], "B": [np.nan, np.nan, np.nan, np.nan, 20.0, np.nan]}, index=days)
    us = world.returns({"close": close, "high": close, "low": close, "dividend": div}, "us")
    assert us["r"]["A"].iloc[2] == pytest.approx(0.0)                       # 99 + 1 = 100: nothing was lost
    assert us["r"]["B"].iloc[4] == 0.0 and bool(us["jump"]["B"].iloc[4])    # 55 + 20 against 50 does not add up: left out
    # crypto: a token swap (1 new for 1000 old) after two days without trading is not a -99.9 % day; a collapse on consecutive days is
    c = pd.DataFrame({"SWAP": [1000.0, 1100.0, np.nan, np.nan, 1.2, 1.3], "FELL": [10.0, 9.0, 1.0, 0.1, 0.1, 0.1]}, index=days)
    cr = world.returns({"close": c, "high": c, "low": c}, "crypto")
    assert np.isnan(cr["r"]["SWAP"].iloc[4]) and cr["r"]["SWAP"].iloc[5] == pytest.approx(1.3 / 1.2 - 1, rel=1e-5)
    assert cr["p"]["SWAP"].iloc[5] == pytest.approx(1.1 * 1.3 / 1.2)        # the series goes on from where it stood
    assert cr["r"]["FELL"].iloc[2] == pytest.approx(1 / 9 - 1, rel=1e-5)


def test_flow_features_and_dividend_yield():
    days = pd.date_range("2025-01-01", periods=300)
    value = pd.DataFrame({"X": np.full(300, 1000.0)}, index=days)
    taker = value * 0.5
    taker.iloc[-5:] = 800.0                                                 # the last five days buyers were the impatient side
    trades = pd.DataFrame({"X": np.full(300, 100.0)}, index=days)
    trades.iloc[-20:] = 50.0                                                # ... and trades were twice their usual size
    f = world.flow_features({"volume_try": value, "taker": taker, "trades": trades})
    assert f["taker_5"]["X"].iloc[-1] == pytest.approx(0.8) and f["taker_20"]["X"].iloc[-1] == pytest.approx((15 * 500 + 5 * 800) / 20000)
    assert f["trade_size"]["X"].iloc[-1] == pytest.approx(np.log(20.0 / (120000 / (100 * 100 + 20 * 50))), rel=1e-5)
    close = pd.DataFrame({"S": np.full(300, 100.0)}, index=days)
    div = pd.DataFrame({"S": np.nan}, index=days)
    div.iloc[[60, 120, 180, 240], 0] = 1.0
    div.iloc[200, 0] = 40.0                                                 # a spin-off: not part of the yield
    assert world.dividend_yield({"close": close, "dividend": div})["S"].iloc[-1] == pytest.approx(0.04)


def test_the_serving_rows_carry_the_market_as_source_and_dollars(settings):
    with world.connect(settings) as conn:
        conn.executemany("INSERT INTO asset (market, symbol, code, name, sector, status, updated_at) VALUES (?,?,?,?,?,?,?)", [
            ("us", "AAA", "AAA", "Triple A", "Industrials", "member", "x"), ("us", "SPX", "^GSPC", "S&P 500 endeksi", None, "index", "x")])
        for i, d in enumerate(pd.date_range("2025-12-01", periods=30, freq="B")):
            conn.execute("INSERT INTO bar (market, symbol, date, open, high, low, close, volume, value) VALUES ('us','AAA',?,?,?,?,?,?,?)",
                         (d.date().isoformat(), 10 + i, 11 + i, 9 + i, 10.5 + i, 1000, 1000 * (10.5 + i)))
            conn.execute("INSERT INTO bar (market, symbol, date, open, high, low, close, volume, value) VALUES ('us','SPX',?,?,?,?,?,?,?)",
                         (d.date().isoformat(), 7000, 7010, 6990, 7000 + i, 5, 5 * 7000))
        conn.execute("UPDATE asset SET last_date = '2026-01-09'")
    assert world.serving_symbols(settings, "us") == ["AAA", "SPX"]
    fx = pd.Series({pd.Timestamp("2025-11-28"): 42.0, pd.Timestamp("2025-12-15"): 43.0})
    frame = world.serving_frame(settings, "us", ["AAA", "SPX"], fx)
    a = frame[frame["symbol"] == "AAA"].sort_values("trade_date")
    assert set(a["source"]) == {"us"} and set(frame[frame["symbol"] == "SPX"]["source"]) == {"instrument"}
    assert a["trade_date"].iloc[0] == date(2025, 12, 1) and a["usd_try"].iloc[0] == 42.0 and a["usd_try"].iloc[-1] == 43.0
    assert a["volume_try"].iloc[0] == pytest.approx(10500.0) and (frame[frame["symbol"] == "SPX"]["volume_try"] == 0).all()
    assert a["pct_change"].iloc[1] == pytest.approx(11.5 / 10.5 - 1) and a["macd"].notna().all()       # the indicators every chart uses


def test_stablecoins_and_stock_tokens_are_found_from_the_bars(settings):
    with world.connect(settings) as conn:
        assets = [("BTCUSDT", "2017-08-17"), ("NEWUSDUSDT", "2025-01-01"), ("ONEUSDT", "2020-01-01"), ("NVDABUSDT", "2026-07-01"),
                  ("ARBUSDT", "2023-03-23"), ("FRESHBUSDT", "2026-09-01")]
        conn.executemany("INSERT INTO asset (market, symbol, code, name, status, first_date, updated_at) VALUES ('crypto',?,?,?,'listed',?,'x')",
                         [(s, s, s, d) for s, d in assets])
        days = pd.date_range("2026-01-01", periods=40).strftime("%Y-%m-%d")
        closes = {"BTCUSDT": [60000.0 + i for i in range(40)], "NEWUSDUSDT": [1.0 + 0.001 * (i % 3) for i in range(40)],
                  "ONEUSDT": [1.0] * 30 + [1.5] * 10,           # a coin that happened to cost a dollar for a while: not pegged
                  "NVDABUSDT": [150.0 + i for i in range(40)], "ARBUSDT": [0.4] * 40, "FRESHBUSDT": [2.0] * 40}
        for sym, cs in closes.items():
            conn.executemany("INSERT INTO bar (market, symbol, date, close, value) VALUES ('crypto',?,?,?,1000)", [(sym, d, c) for d, c in zip(days, cs)])
        out = world.classify_crypto(conn)
        got = dict(conn.execute("SELECT symbol, status FROM asset"))
    assert out == {"pegged": 1, "stock_tokens": 2}
    # ARB ends in "B" and is a coin: it was listed long before the exchange began listing stock tokens
    assert got == {"BTCUSDT": "listed", "NEWUSDUSDT": "pegged", "ONEUSDT": "listed", "NVDABUSDT": "stock", "ARBUSDT": "listed", "FRESHBUSDT": "stock"}
    assert world.serving_symbols(settings, "crypto") == ["ARBUSDT", "BTCUSDT", "ONEUSDT"]
    assert list(world.wide(settings, "crypto")["close"].columns) == ["ARBUSDT", "BTCUSDT", "ONEUSDT"]


def test_days_before_the_exchange_come_from_an_older_one_once(settings):
    """Bitcoin traded for six years before Binance listed it: those days are taken from the older
    exchange, only the days before the first Binance bar, and only once."""
    conn = world.connect(settings)
    conn.execute("INSERT INTO asset (market, symbol, code, name, status, updated_at) VALUES ('crypto','BTCUSDT','BTCUSDT','Bitcoin','listed','x')")
    conn.executemany("INSERT INTO bar (market, symbol, date, open, high, low, close, volume, value, trades, taker_value) VALUES ('crypto','BTCUSDT',?,?,?,?,?,?,?,?,?)",
                     [("2017-08-17", 4261.0, 4485.0, 4200.0, 4285.0, 795.0, 3.4e6, 3427, 1.6e6), ("2017-08-18", 4285.0, 4371.0, 3938.0, 4108.0, 1199.0, 5.0e6, 5233, 2.2e6)])
    conn.commit()
    conn.close()

    day = 86400
    first = 1313625600                                           # 2011-08-18
    asked = []

    class OlderExchange:
        def get(self, url, timeout=30.0, tries=3):
            assert url.startswith(world.BITSTAMP + "btcusd/") and "step=86400" in url
            start = int(url.split("start=")[1])
            asked.append(start)
            if start == first:                                   # two old days, then the exchange's own bars of the listing days
                rows = [(first, "10.9", "11.0", "10.5", "10.9", "100"), (first + day, "10.9", "11.9", "10.8", "11.7", "50"),
                        (1502928000, "4200", "4400", "4100", "4300", "9"), (1503014400, "4300", "4350", "3900", "4100", "9")]
            else:
                rows = []
            return json.dumps({"data": {"pair": "BTC/USD", "ohlc": [dict(zip(("timestamp", "open", "high", "low", "close", "volume"), map(str, r))) for r in rows]}})

    out = world.update_prehistory(settings, http=OlderExchange())
    assert out == {"added": 2, "rewritten": ["BTCUSDT"]}
    with world.connect(settings, readonly=True) as conn:
        bars = conn.execute("SELECT date, close, value, trades FROM bar WHERE market='crypto' AND symbol='BTCUSDT' ORDER BY date").fetchall()
        assert conn.execute("SELECT first_date FROM asset WHERE symbol='BTCUSDT'").fetchone()[0] == "2011-08-18"
    assert [b[0] for b in bars] == ["2011-08-18", "2011-08-19", "2017-08-17", "2017-08-18"]
    assert bars[1][1:] == (11.7, pytest.approx(585.0), None)                  # dollars traded = coins x close; no trade count: not a Binance bar
    assert bars[2][1] == 4285.0 and bars[2][3] == 3427                        # the Binance days are left as they were
    # the store now begins at the older exchange's first day: nothing is asked again
    n = len(asked)
    assert world.update_prehistory(settings, http=OlderExchange()) == {"added": 0, "rewritten": []}
    assert len(asked) == n


def test_a_chart_that_begins_before_1970_is_read_on_every_platform():
    """The oldest listings begin in 1962 and the index in 1927: timestamps below zero."""
    first = -252322200                                        # 2 Jan 1962, 14:30 UTC
    payload = {"chart": {"result": [{"meta": {"gmtoffset": -18000}, "timestamp": [first, first + 86400, 86400 * 365],
                                     "indicators": {"quote": [{"open": [1.0, 1.1, 2.0], "high": [1.2, 1.2, 2.1], "low": [0.9, 1.0, 1.9],
                                                               "close": [1.1, 1.15, 2.05], "volume": [1000, 1200, 900]}]}}]}}
    rows, splits = world.parse_chart(payload, NOW)
    assert [r[0] for r in rows] == ["1962-01-02", "1962-01-03", "1970-12-31"] and splits == []
    assert world.utc_day(-1325635200) == "1927-12-30" and world.utc_day(0) == "1970-01-01"
