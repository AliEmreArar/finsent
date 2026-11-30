"""Broker distribution: reading the source's replies, taking a session whole, what the pages get.

The feed below answers like the source does; the members and figures are made up.
"""
import json
from dataclasses import replace
from datetime import date, datetime

import pytest

from finsent import akd, takas
from finsent.config import get_settings

DAY = date(2026, 11, 27)                                    # a Friday


def member_reply(deals: dict[str, tuple]) -> str:
    """deals: instrument code -> (lots bought, lots sold, average price)"""
    items = [{"code": code, "tba": b, "tsa": s, "tbv": b * p, "tsv": s * p, "ta": b + s, "na": b - s, "tv": (b + s) * p, "nv": (b - s) * p,
              "bp": p, "sp": p, "c": p, "tsuv": 0, "tbuv": 0} for code, (b, s, p) in deals.items()]
    return json.dumps({"gba": sum(v[0] for v in deals.values()), "gsa": sum(v[1] for v in deals.values()), "i": items})


def stock_reply(deals: dict[str, tuple]) -> str:
    """deals: member -> (lots bought, lots sold, average price)"""
    return json.dumps({"i": [{"code": f"{m}.B", "tba": b, "tsa": s, "tbv": b * p, "tsv": s * p} for m, (b, s, p) in deals.items()]})


class Feed:
    """``book[day][member] = {instrument: (bought, sold, price)}``; a stock's reply lists the members that dealt in it."""

    def __init__(self, book, licence=(), stock_view=None):
        self.book, self.licence, self.calls = book, set(licence), []
        self.stock_view = stock_view or {}          # what a stock's own reply says where it differs from the members' replies

    def ask(self, command, timeout=30.0, tries=3):
        self.calls.append(command)
        kind, who, span = command.split(",")
        day = span.split("/")[0]
        if day in self.licence:
            return json.dumps({"needLicence": True})
        members = self.book.get(day, {})
        if kind == "akdk":
            return member_reply(members[who]) if who in members else "{}"
        dealt = {m: deals[f"{who}.E.BIST"] for m, deals in members.items() if f"{who}.E.BIST" in deals}
        dealt.update(self.stock_view.get((day, who), {}))
        return stock_reply(dealt) if dealt else "{}"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No test may reach the source: the real feed cannot even be built here."""
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to open the real feed")
    monkeypatch.setattr(takas, "TakasFeed", refuse)


@pytest.fixture
def settings(tmp_path):
    return replace(get_settings(), akd_db_path=str(tmp_path / "akd.db"), takas_db_path=str(tmp_path / "takas.db"))


def book_for(day: date, extra=None) -> dict:
    """Three known members trade two shares; whatever one buys another sells."""
    members = {
        "YKR": {"THYAO.E.BIST": (700, 100, 300.0), "ASELS.E.BIST": (0, 400, 320.0), "THYAO.V.BIST": (50, 0, 1.0)},     # a warrant: not a share
        "ZRY": {"THYAO.E.BIST": (100, 500, 300.0), "ASELS.E.BIST": (400, 0, 320.0)},
        "GRM": {"THYAO.E.BIST": (0, 200, 300.0)},
    }
    members.update(extra or {})
    return {f"{day:%Y%m%d}": members}


def test_replies_are_read_and_a_licence_request_is_an_error():
    rows = akd.parse_member(member_reply({"THYAO.E.BIST": (700, 100, 300.0), "XYZ.V.BIST": (5, 5, 1.0), "IDLE.E.BIST": (0, 0, 9.0)}))
    assert rows == [("THYAO", 700.0, 100.0, 210_000.0, 30_000.0)]                # shares only, and only where something traded
    assert akd.parse_member("{}") == [] and akd.parse_stock("{}") == {}
    assert akd.parse_stock(stock_reply({"YKR": (5, 1, 2.0), "ZRY": (1, 5, 2.0)})) == {"YKR": (5.0, 1.0, 10.0, 2.0), "ZRY": (1.0, 5.0, 2.0, 10.0)}
    for parse in (akd.parse_member, akd.parse_stock):
        with pytest.raises(akd.LicenceNeeded):
            parse('{"needLicence": true}')


def test_a_session_is_taken_member_by_member_and_every_stock_must_balance(settings):
    feed = Feed(book_for(DAY))
    out = akd.fetch_day(settings, DAY, feed)
    assert (out["published"], out["symbols"], out["brokers"], out["unbalanced"]) == (True, 2, 3, 0)
    with akd.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT buy_lots, sell_lots, buy_value FROM trade WHERE symbol = 'THYAO' AND broker = 'YKR'").fetchone() == (700.0, 100.0, 210_000.0)
        assert conn.execute("SELECT COUNT(*) FROM trade WHERE symbol LIKE '%.V%'").fetchone()[0] == 0
        assert conn.execute("SELECT brokers, symbols, lots, unbalanced FROM day").fetchone() == (3, 2, 1200.0, 0)
        asked = dict(conn.execute("SELECT broker, rows FROM asked"))
    assert asked["YKR"] == 2 and asked["GRM"] == 1 and sum(1 for n in asked.values() if n == 0) > 50        # the quiet members answered too
    assert feed.calls[0].startswith("akdh,") and all(c.endswith(",20261127/to/20261127") for c in feed.calls)  # one probe, then a day at a time
    # nothing is asked twice
    before = len(feed.calls)
    assert akd.fetch_day(settings, DAY, feed)["asked"] == 0 and len(feed.calls) == before


def test_a_member_the_list_does_not_know_is_found_through_the_stock_that_does_not_balance(settings):
    # "NEW" is in no broker list and trades a small stock only: the liquid probes do not show it
    extra = {"NEW": {"KUCUK.E.BIST": (0, 90, 5.0)}, "YKR": {"THYAO.E.BIST": (700, 100, 300.0), "ASELS.E.BIST": (0, 400, 320.0), "KUCUK.E.BIST": (90, 0, 5.0)}}
    feed = Feed(book_for(DAY, extra))
    assert "NEW" not in takas.load_brokers()
    out = akd.fetch_day(settings, DAY, feed)
    assert out["unbalanced"] == 0 and "akdh,KUCUK,20261127/to/20261127" in feed.calls and "akdk,NEW,20261127/to/20261127" in feed.calls
    with akd.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT sell_lots FROM trade WHERE broker = 'NEW'").fetchone() == (90.0,)
    # a gap nobody explains stays on record instead of being hidden, and the session is looked at again by the next run
    odd_day = date(2026, 11, 26)
    odd = book_for(odd_day, {"GRM": {"THYAO.E.BIST": (0, 150, 300.0)}})                     # 50 lots short on the sell side, in both views
    out = akd.fetch_day(settings, odd_day, Feed(odd))
    assert out["unbalanced"] == 1 and "repaired" not in out
    assert akd.status(settings)["sessions_not_balanced"] == 1 and akd._pending(settings, [odd_day, DAY]) == [odd_day]
    # one member's reply counts a stock twice (seen in the source); the stock's own table balances and replaces its rows
    twice = Feed(odd, stock_view={("20261126", "THYAO"): {"GRM": (0, 200, 300.0)}})
    out = akd.fetch_day(settings, odd_day, twice)
    assert (out["unbalanced"], out["repaired"], out["asked"]) == (0, 1, 0)                  # no member is asked again: one request for the stock
    with akd.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT sell_lots FROM trade WHERE date = '2026-11-26' AND symbol = 'THYAO' AND broker = 'GRM'").fetchone() == (200.0,)
        assert conn.execute("SELECT SUM(buy_lots) - SUM(sell_lots) FROM trade WHERE date = '2026-11-26'").fetchone() == (0.0,)
    assert akd.status(settings)["sessions_not_balanced"] == 0 and akd._pending(settings, [odd_day]) == []


def test_only_finished_sessions_are_asked_and_a_licence_answer_stops_the_run(settings):
    noon, evening = datetime(2026, 11, 27, 12, 0, tzinfo=akd.ISTANBUL), datetime(2026, 11, 27, 19, 0, tzinfo=akd.ISTANBUL)
    assert not akd.ready(DAY, noon) and akd.ready(DAY, evening) and akd.ready(date(2026, 11, 26), noon)
    book = {**book_for(DAY), **book_for(date(2026, 11, 26)), **book_for(date(2026, 11, 25))}
    feed = Feed(book)
    # with the session still open only the earlier days are taken; in the evening the day itself, and nothing a second time
    out = akd.update(settings, now=noon, lookback_sessions=2, feed=feed)
    assert sorted(out["sessions"]) == ["2026-11-25", "2026-11-26"] and not out["aborted"]
    out = akd.update(settings, now=evening, lookback_sessions=3, feed=feed)
    assert out["sessions"] == ["2026-11-27"]
    asked = len(feed.calls)
    assert akd.update(settings, now=evening, lookback_sessions=3, feed=feed)["sessions"] == [] and len(feed.calls) == asked
    assert akd.update(settings, now=evening, lookback_sessions=3)["asked"] == 0             # nothing to ask: the feed is not even opened
    # live data: the source says so, and the run stops there without another request for that day
    live = Feed(book_for(date(2026, 11, 30)), licence={"20261130"})
    out = akd.fetch_day(settings, date(2026, 11, 30), live)
    assert out["aborted"] and out["licence"] and len(live.calls) == 1
    with akd.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM day WHERE date = '2026-11-30'").fetchone()[0] == 0


def test_a_session_with_a_member_that_could_not_be_reached_is_not_counted_as_whole(settings):
    class Flaky(Feed):
        down = True

        def ask(self, command, timeout=30.0, tries=3):
            if self.down and command.startswith("akdk,ZRY,"):
                self.calls.append(command)
                raise takas.TakasError("timed out")
            return super().ask(command, timeout, tries)

    feed = Flaky(book_for(DAY))
    out = akd.fetch_day(settings, DAY, feed)
    assert out["failed"] >= 1 and out["incomplete"] and "unbalanced" not in out             # asked again through the stocks that did not balance
    assert akd.status(settings)["sessions"] == 0 and akd._pending(settings, [DAY]) == [DAY]       # no window is built on a partial table
    feed.down = False
    out = akd.fetch_day(settings, DAY, feed)                                                      # the next run asks only the member that failed
    assert (out["asked"], out["failed"], out["unbalanced"]) == (1, 0, 0) and akd.status(settings)["sessions"] == 1


def test_a_month_is_taken_as_one_sum_per_member_with_the_same_check(settings):
    # asked as a range, a member's reply is the range's sum: a month costs what a day costs
    october = {"20261001": book_for(date(2026, 10, 1))["20261001"]}
    feed = Feed(october)
    out = akd.fetch_month(settings, 2026, 10, feed)
    assert (out["date"], out["published"], out["symbols"], out["brokers"], out["unbalanced"]) == ("2026-10", True, 2, 3, 0)
    assert all(c.endswith(",20261001/to/20261031") for c in feed.calls)
    flows = akd.month_flows(settings)
    assert set(flows["month"]) == {"2026-10"} and len(flows) == 5 and akd.day_flows(settings).empty
    assert flows[(flows["symbol"] == "THYAO") & (flows["broker"] == "YKR")].iloc[0]["buy_lots"] == 700.0
    with akd.connect(settings, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM trade").fetchone()[0] == 0          # the sessions' tables are not touched
    st = akd.status(settings)
    assert (st["months"], st["months_from"], st["months_to"], st["sessions"]) == (1, "2026-10", "2026-10", 0)
    # the driver: finished months only, newest first, nothing twice
    feed = Feed({**october, "20260901": book_for(date(2026, 9, 1))["20260901"], "20261101": book_for(date(2026, 11, 1))["20261101"]})
    now = datetime(2026, 11, 30, 15, 0, tzinfo=akd.ISTANBUL)                       # November's last session is still open
    out = akd.months(settings, "2026-09", "2026-11", now=now, feed=feed)
    assert (out["planned"], out["months"]) == (1, ["2026-09"]) and not any(",20261101/" in c for c in feed.calls)
    assert akd.months(settings, "2026-09", "2026-10", now=now, feed=feed)["planned"] == 0
    assert akd._month_keys("2025-11", "2026-02") == [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]
    assert not akd.backfill_running(settings)                                      # the locks are let go


def test_month_features_measure_how_the_trading_was_spread_over_the_members():
    import pandas as pd
    import pytest

    def rows(month, symbol, book):          # {member: (bought, sold, average price bought, average price sold)}
        return [(month, symbol, m, b, s, b * pb, s * ps) for m, (b, s, pb, ps) in book.items()]

    cols = ["month", "symbol", "broker", "buy_lots", "sell_lots", "buy_value", "sell_value"]
    flows = pd.DataFrame(
        # September: MLB sold 300, three members bought
        rows("2026-09", "AAA", {"MLB": (100, 400, 10, 10), "YKR": (500, 300, 10, 10), "MDS": (200, 100, 10, 10), "ZRY": (0, 0, 10, 10)})
        # October: 1,000 lots traded; MLB bought 600 net at 11, YKR and MDS sold, AKM traded both ways for nothing
        + rows("2026-10", "AAA", {"MLB": (700, 100, 11, 10), "YKR": (100, 500, 10, 10), "MDS": (0, 200, 10, 10), "AKM": (200, 200, 10, 10)})
        + rows("2026-10", "BBB", {"MLB": (50, 0, 5, 5), "YKR": (0, 40, 5, 5)}),            # does not balance: left out
        columns=cols)
    f = akd.month_features(flows).set_index(["month", "symbol"])
    assert ("2026-10", "BBB") not in f.index and len(f) == 2
    o = f.loc[("2026-10", "AAA")]
    assert (o["vol"], o["members"]) == (1000, 4)
    assert o["turn_between"] == pytest.approx(0.6)                 # 600 of the 1,000 lots changed members
    assert o["top5_buy"] == pytest.approx(0.6) and o["top1_buy"] == pytest.approx(0.6) and o["top5_sell"] == pytest.approx(0.6)
    assert o["breadth"] == pytest.approx((1 - 2) / 3)              # one net buyer, two net sellers; AKM is neither
    assert o["buy_hhi"] == pytest.approx(1.0) and o["conc_gap"] == pytest.approx(0.0)
    assert o["bofa"] == pytest.approx(0.6) and o["foreign"] == pytest.approx(0.6) and o["retail"] == pytest.approx(-0.2)
    assert o["buy_price_gap"] == pytest.approx(11 / (10700 / 1000) - 1)      # the buyer paid 11 against a month's average of 10.70
    assert o["persist"] == pytest.approx(-300 / 800)               # October's buyer had sold 300 of September's 800 lots
    sep = f.loc[("2026-09", "AAA")]
    assert sep["turn_between"] == pytest.approx(300 / 800) and sep["breadth"] == pytest.approx((2 - 1) / 3)
    assert sep["buy_hhi"] == pytest.approx((200 ** 2 + 100 ** 2) / 300 ** 2) and pd.isna(sep["persist"])      # no month before it
    # a month missing from the store is not "the month before"; with sessions it is the one stored before
    gap = flows.assign(month=flows["month"].replace({"2026-09": "2026-08"}))
    assert pd.isna(akd.month_features(gap).set_index(["month", "symbol"]).loc[("2026-10", "AAA"), "persist"])
    days = flows.assign(month=flows["month"].replace({"2026-09": "2026-10-23", "2026-10": "2026-10-26"}))      # a Friday and the Monday after
    assert akd.month_features(days).set_index(["month", "symbol"]).loc[("2026-10-26", "AAA"), "persist"] == pytest.approx(-300 / 800)


def test_a_weekday_without_trading_is_remembered_once_it_is_old_enough(settings):
    feed = Feed({})
    out = akd.fetch_day(settings, date(2026, 10, 29), feed)                       # a public holiday
    assert out["published"] is False and len(feed.calls) == len(takas.PROBE_SYMBOLS)
    assert akd._pending(settings, [date(2026, 10, 29), date(2026, 10, 30)]) == [date(2026, 10, 30)]


def test_windows_and_daily_figures(settings):
    days = [date(2026, 11, 25), date(2026, 11, 26), DAY]
    book = {}
    for i, d in enumerate(days):
        book.update(book_for(d, {"GRM": {"THYAO.E.BIST": (0, 200 + 100 * i, 300.0)}, "YKR": {"THYAO.E.BIST": (700 + 100 * i, 100, 300.0), "ASELS.E.BIST": (0, 400, 320.0)}}))
    feed = Feed(book)
    for d in days:
        assert akd.fetch_day(settings, d, feed)["unbalanced"] == 0
    flow, meta = akd.flows(settings, windows=(1, 2, 21))
    assert meta.to_dict("records") == [
        {"window_days": 1, "sessions": 1, "first_date": "2026-11-27", "last_date": "2026-11-27"},
        {"window_days": 2, "sessions": 2, "first_date": "2026-11-26", "last_date": "2026-11-27"},
        {"window_days": 21, "sessions": 3, "first_date": "2026-11-25", "last_date": "2026-11-27"}]       # a short history: what there is
    pick = lambda w, b: flow[(flow["symbol"] == "THYAO") & (flow["window_days"] == w) & (flow["broker"] == b)].iloc[0]  # noqa: E731
    assert (pick(1, "YKR")["net_lots"], pick(2, "YKR")["net_lots"], pick(21, "YKR")["net_lots"]) == (800.0, 1500.0, 2100.0)
    assert pick(21, "GRM")["net_value"] == -(200 + 300 + 400) * 300.0
    assert flow.groupby(["symbol", "window_days"])["net_lots"].sum().abs().max() == 0          # every window balances as its days do
    d = akd.daily(settings)
    last = d[(d["symbol"] == "THYAO") & (d["trade_date"] == DAY)].iloc[0]
    assert (last["lots"], last["members"], last["net_lots"]) == (1000.0, 3, 800.0)            # 900 + 100 bought; 800 changed hands between members
    assert (last["top_buyer"], last["top_buyer_value"], last["top_seller"]) == ("YKR", 800 * 300.0, "ZRY")
    assert last["top5_buy_value"] == 800 * 300.0 and last["top5_sell_value"] == -800 * 300.0
    # the members charted on the card: the largest net buyers, then the largest net sellers, with their net lots day by day
    lead = {r["symbol"]: json.loads(r["payload"]) for r in akd.leaders(settings).to_dict("records")}
    assert lead["THYAO"]["dates"] == ["2026-11-25", "2026-11-26", "2026-11-27"]
    assert [(m["broker"], m["net"]) for m in lead["THYAO"]["members"]] == [("YKR", [600, 700, 800]), ("ZRY", [-400, -400, -400]), ("GRM", [-200, -300, -400])]
    assert [m["broker"] for m in akd.leaders(settings, top=1)["payload"].map(json.loads)[1]["members"]] == ["YKR", "ZRY"]
    st = akd.status(settings)
    assert (st["sessions"], st["from"], st["to"], st["sessions_not_balanced"]) == (3, "2026-11-25", "2026-11-27", 0)
    assert akd.SERVING_DDL[0] == takas.SERVING_DDL[0] and set(akd.FLOW_COLS) <= set(flow.columns)


def test_a_month_writes_itself_from_its_sessions_once_they_are_all_stored(settings):
    # February 2026: 20 weekdays. Every session is stored except a holiday, which the store knows as closed.
    days = akd._weekdays(date(2026, 2, 1), date(2026, 2, 28))
    holiday = days[7]
    book = {}
    for d in days:
        if d != holiday:
            book.update(book_for(d))
    feed = Feed(book)
    after = datetime(2026, 3, 2, 20, 0, tzinfo=akd.ISTANBUL)
    for d in days[:-1]:
        if d != holiday:
            akd.fetch_day(settings, d, feed)
    with akd.connect(settings) as conn:
        conn.execute("INSERT INTO closed VALUES (?, ?)", (holiday.isoformat(), "2026-02-20T20:00:00"))
    # the last session is not stored yet: nothing is written
    assert akd.month_from_sessions(settings, 2026, 2, after)["reason"] == "sessions are missing"
    assert akd.complete_months(settings, after) == []
    akd.fetch_day(settings, days[-1], feed)
    # ... and while the month's last session is still open nothing is written either
    during = datetime(2026, 2, 27, 15, 0, tzinfo=akd.ISTANBUL)
    assert akd.month_from_sessions(settings, 2026, 2, during)["reason"] == "the month is not over"
    asked = len(feed.calls)
    assert akd.complete_months(settings, after) == ["2026-02"]
    assert len(feed.calls) == asked                               # written from the store: the source was not asked
    with akd.connect(settings, readonly=True) as conn:
        whole = conn.execute("SELECT brokers, symbols, lots, unbalanced FROM month WHERE date = '2026-02'").fetchone()
        ykr = conn.execute("SELECT buy_lots, sell_lots, buy_value FROM month_trade WHERE date = '2026-02' AND symbol = 'THYAO' AND broker = 'YKR'").fetchone()
    n = len(days) - 1                                             # sessions with trading
    assert whole == (3, 2, 1200.0 * n, 0)
    assert ykr == (700.0 * n, 100.0 * n, 700.0 * n * 300.0)
    assert akd.complete_months(settings, after) == []             # a month is written once
    flows = akd.month_flows(settings)
    assert set(flows["month"]) == {"2026-02"} and len(flows) == 5


def test_a_renamed_stock_is_one_series_under_todays_code(settings):
    import pandas as pd

    # prices: the old code up to the change, the new one after it
    idx = pd.to_datetime(["2025-11-20", "2025-11-21", "2025-11-24"])
    close = pd.DataFrame({"KOZAL": [10.0, 11.0, None], "TRALT": [None, None, 12.0], "THYAO": [300.0, 301.0, 302.0]}, index=idx)
    wide = akd.rename_prices({"close": close, "index": close["THYAO"]})
    assert list(wide["close"].columns) == ["THYAO", "TRALT"]
    assert list(wide["close"]["TRALT"]) == [10.0, 11.0, 12.0]
    assert wide["index"].equals(close["THYAO"])                   # a series passes through
    # flows: the source's old code is given under today's
    with akd.connect(settings) as conn:
        conn.executemany("INSERT INTO month_trade VALUES (?,?,?,?,?,?,?)", [
            ("2025-07", "PEHOL", "YKR", 100, 0, 1000, 0), ("2025-07", "PEHOL", "ZRY", 0, 100, 0, 1000),
            ("2025-08", "TEHOL", "YKR", 0, 50, 0, 600), ("2025-08", "TEHOL", "ZRY", 50, 0, 600, 0)])
        conn.executemany("INSERT INTO month VALUES (?,?,?,?,?,?,?)", [("2025-07", 2, 1, 100, 1000, 0, "x"), ("2025-08", 2, 1, 50, 600, 0, "x")])
    flows = akd.month_flows(settings)
    assert set(flows["symbol"]) == {"TEHOL"} and len(flows) == 4
    feats = akd.month_features(flows)
    assert feats.set_index("month").loc["2025-08", "persist"] == pytest.approx(-1.0)     # August's buyer (ZRY) sold the stock in July
