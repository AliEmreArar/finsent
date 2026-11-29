import json
from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from finsent import takas
from finsent.config import get_settings


def reply(holders: dict[str, tuple], price=10.0, total=None) -> str:
    """holders: code -> (lots, d1, w1, m1, q3)"""
    items = [{"rc": f"{c}.B", "a": v[0], "dd": v[1], "wd": v[2], "md": v[3], "qd": v[4], "sd": 0} for c, v in holders.items()]
    return json.dumps({"p": price, "t": total or sum(v[0] for v in holders.values()), "d": 0, "i": items})


@pytest.fixture
def settings(tmp_path):
    return replace(get_settings(), takas_db_path=str(tmp_path / "takas.db"), takas_interval_s=0.1)


def store(settings, symbol, day, raw):
    conn = takas.connect(settings)
    takas._store(conn, symbol, day, raw, takas.parse(raw))
    conn.commit()
    conn.close()


def test_parse_reads_holders_and_treats_an_empty_reply_as_no_data():
    p = takas.parse(reply({"CIY": (600, 1, 2, 3, 4), "IYM": (400, 0, 0, -3, 0)}, price=12.5))
    assert p["price"] == 12.5 and p["rows"][0] == ("CIY", 600.0, 1.0, 2.0, 3.0, 4.0)
    assert takas.parse("{}") is None and takas.parse('{"p": 1, "i": []}') is None


def test_features_are_shares_of_the_lots_in_custody(settings):
    store(settings, "AAA", date(2026, 10, 30), reply({"CIY": (500, 0, 0, 20, 30), "DBY": (100, 0, 0, 0, 0), "XEM": (100, 0, 0, 5, 0),
                                                        "IYM": (200, 0, 0, -15, -20), "MDS": (100, 0, 0, -10, -10)}))
    f = takas.features(settings).iloc[0]
    assert f["foreign"] == pytest.approx(0.6) and f["fund"] == pytest.approx(0.1)
    assert f["top1"] == pytest.approx(0.5) and f["top5"] == pytest.approx(1.0) and f["holders"] == 5
    assert f["foreign_m1"] == pytest.approx(0.02) and f["fund_m1"] == pytest.approx(0.005)
    assert (f["buyers_m1"], f["sellers_m1"]) == (0, 2)       # brokers and banks only; custody and fund lines are not "buyers"
    h = takas.latest_holdings(settings)
    assert h.loc[h["broker"] == "CIY", "share"].iloc[0] == pytest.approx(0.5)


def test_a_capital_change_blanks_the_change_figures(settings):
    # a 1:1 bonus issue a week ago: every holder's lots doubled, nobody traded
    store(settings, "BBB", date(2026, 10, 30), reply({"CIY": (400, 0, 0, 200, 200), "IYM": (600, 0, 0, 300, 300)}))
    f = takas.features(settings).iloc[0]
    assert pd.isna(f["foreign_m1"]) and pd.isna(f["top5_m1"]) and pd.isna(f["buyers_m1"])
    assert f["foreign"] == pytest.approx(0.4)                # levels are still fine
    assert f["foreign_d1"] == 0.0                            # the day itself had no capital change


class FakeFeed:
    calls: list = []
    fail: set = set()

    def __init__(self, settings):
        pass

    def holdings(self, symbol, day):
        FakeFeed.calls.append((symbol, day))
        if symbol in FakeFeed.fail:
            raise takas.TakasError("boom")
        return "{}" if symbol == "NONE" else reply({"CIY": (10, 0, 0, 0, 0), "IYM": (90, 0, 0, 0, 0)})


def test_fetch_stores_once_and_stops_after_repeated_failures(settings, monkeypatch):
    monkeypatch.setattr(takas, "TakasFeed", FakeFeed)
    FakeFeed.calls, FakeFeed.fail = [], set()
    day = date(2026, 11, 27)
    out = takas.fetch_many(settings, [("AAA", day), ("NONE", day), ("AAA", day)])
    assert (out["fetched"], out["empty"], out["failed"]) == (1, 1, 0)
    again = takas.fetch_many(settings, [("AAA", day), ("NONE", day)])
    assert again["already"] == 2 and len(FakeFeed.calls) == 2          # nothing is requested twice
    assert takas.status(settings)["snapshots"] == 1
    FakeFeed.fail = {f"F{k}" for k in range(40)}
    bad = takas.fetch_many(settings, [(f"F{k}", day) for k in range(40)], workers=1, max_consecutive_failures=5)
    assert bad["aborted"] and bad["failed"] < 40


def test_plan_takes_the_most_traded_stocks_as_of_each_month_end(settings, monkeypatch):
    days = pd.bdate_range("2026-09-01", "2026-11-27").date
    liq = pd.DataFrame({"BIG": 9e8, "MID": 5e8, "NEW": 0.0, "SML": 1e8}, index=days)
    liq.loc[liq.index >= date(2026, 11, 1), "NEW"] = 7e8                # becomes liquid only in November
    monkeypatch.setattr(takas, "_liquidity", lambda s, a, b: liq)
    pairs = takas.plan(settings, date(2026, 9, 1), date(2026, 11, 27), freq="M", top_n=2)
    assert pairs[:2] == [("BIG", date(2026, 11, 27)), ("NEW", date(2026, 11, 27))]      # newest month first
    assert ("NEW", date(2026, 10, 30)) not in pairs and ("MID", date(2026, 10, 30)) in pairs
    assert len(pairs) == 6


def test_update_leaves_an_unpublished_day_for_the_next_run(settings, monkeypatch):
    days = pd.bdate_range("2026-11-02", "2026-11-27").date
    liq = pd.DataFrame({"THYAO": 9e8, "AAA": 5e8}, index=days)
    monkeypatch.setattr(takas, "_liquidity", lambda s, a, b: liq)

    class Feed(FakeFeed):
        def holdings(self, symbol, day):
            FakeFeed.calls.append((symbol, day))
            return "{}" if day == date(2026, 11, 27) else reply({"CIY": (10, 0, 0, 0, 0)})

    monkeypatch.setattr(takas, "TakasFeed", Feed)
    FakeFeed.calls = []
    out = takas.update(settings, date(2026, 11, 27), lookback_sessions=2)
    assert out["not_published"] == ["2026-11-27"] and out["sessions"] == ["2026-11-26"]
    conn = takas.connect(settings, readonly=True)
    assert conn.execute("SELECT COUNT(*) FROM empty").fetchone()[0] == 0        # "not yet" is not recorded as "no data"
    assert conn.execute("SELECT COUNT(*) FROM snapshot WHERE date = '2026-11-26'").fetchone()[0] == 2
    conn.close()


def test_daily_run_waits_while_a_backfill_owns_the_store(settings):
    takas._lock_path(settings).parent.mkdir(parents=True, exist_ok=True)
    takas._lock_path(settings).write_text("now")
    assert takas.backfill_running(settings)
    assert "skipped" in takas.run(settings, date(2026, 11, 27))


def test_every_listed_broker_has_a_name_and_a_known_kind():
    brokers = takas.load_brokers()
    assert {"CIY", "DBY", "XEM", "MLB"} <= set(brokers)
    assert all(b["name"] and b["kind"] in {"foreign", "fund", "bank", "broker", "other"} for b in brokers.values())
