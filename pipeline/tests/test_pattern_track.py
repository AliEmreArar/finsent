"""The technical signals' track record (finsent.pattern_track) on synthetic prices: excess over the same day's average
stock, the side of the median, the verdict, corporate-action windows left out, the t-statistic's overlapping windows."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from finsent import pattern_track as pt


def _market(days: int = 300, stocks: int = 40, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2025-06-02", periods=days)
    common = rng.normal(-0.001, 0.01, days)                       # the market drifts down: every stock shares it
    rows = []
    for i in range(stocks):
        r = common + rng.normal(0, 0.015, days)
        px = 10 * np.cumprod(1 + r)
        rows.append(pd.DataFrame({"symbol": f"S{i:02d}", "trade_date": dates, "close": px}))
    return pd.concat(rows, ignore_index=True)


def _push(m: pd.DataFrame, symbol: str, day, k: int, move: float) -> None:
    """Make ``symbol`` move by ``move`` over the k sessions after ``day`` (on top of what it did)."""
    s = m.index[(m["symbol"] == symbol)]
    dates = m.loc[s, "trade_date"].reset_index(drop=True)
    at = int(dates.searchsorted(pd.Timestamp(day)))
    for j in range(1, len(s) - at):
        m.loc[s[at + j], "close"] *= (1 + move) ** (min(j, k) / k)


def test_excess_is_against_the_days_average_stock_not_the_index():
    m = _market()
    f = pt.forward(m)
    day = f.groupby("trade_date")["excess_5"].mean().dropna()
    assert day.abs().max() < 1e-12                                 # the day's average stock has none
    med = f.groupby("trade_date")["above_5"].mean().dropna()
    assert med.between(0.4, 0.6).all()                             # about half are above the day's median
    assert f["ret_5"].notna().sum() > 0 and f.groupby("symbol").tail(5)["ret_5"].isna().all()   # no window past the data


def test_a_split_inside_the_window_leaves_it_out():
    m = _market(days=60, stocks=5)
    rows = m.index[m["symbol"] == "S00"]
    m.loc[rows[30:], "close"] /= 2                                  # a 2-for-1 split on day 30
    s0 = pt.forward(m).query("symbol == 'S00'").reset_index(drop=True)
    assert s0.loc[25:29, "ret_5"].isna().all()                      # every window that holds day 30
    assert s0.loc[[24, 30], "ret_5"].notna().all()                  # the one before it and the one from its close


def test_a_label_the_record_backs_agrees_one_it_contradicts_is_reversed_noise_has_none():
    m = _market(days=320, stocks=40, seed=3)
    rng = np.random.default_rng(7)
    dates = sorted(m["trade_date"].unique())[20:280]
    sig = []
    for d in dates[::2]:
        for sym in rng.choice(m["symbol"].unique(), 3, replace=False):
            sig.append({"symbol": sym, "trade_date": d, "pattern": "good", "direction": "bearish"})
    for d in dates[1::2]:
        for sym in rng.choice(m["symbol"].unique(), 3, replace=False):
            sig.append({"symbol": sym, "trade_date": d, "pattern": "bad", "direction": "bullish"})
    for d in dates[::3]:
        sig.append({"symbol": str(rng.choice(m["symbol"].unique())), "trade_date": d, "pattern": "noise", "direction": "bullish"})
    sig = pd.DataFrame(sig)
    m = m.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
    for r in sig.itertuples():
        if r.pattern in ("good", "bad"):
            _push(m, r.symbol, r.trade_date, 5, -0.03)              # both fall 3 % more than the rest over the next week
    res = pt.study(sig, m)
    by = {(r["pattern"], r["direction"]): r for r in res["rows"]}
    good, bad, noise = by[("good", "bearish")], by[("bad", "bullish")], by[("noise", "bullish")]
    assert good["verdict"] == "agrees" and good["ex5"] < -0.015 and good["right5"] > 0.6 and good["t5"] < -2
    assert bad["verdict"] == "reversed" and bad["right5"] < 0.4                    # labelled up, went down
    assert noise["verdict"] == "none"
    assert res["n_signals"] == len(sig) - sig["trade_date"].isin(sorted(m["trade_date"].unique())[-5:]).sum()
    assert res["rows"][0]["n5"] >= res["rows"][-1]["n5"] and res["horizons"] == [5, 20]


def test_overlapping_windows_widen_the_error():
    # the same signal repeated on consecutive days shares most of its window: counted as independent its t would be
    # about sqrt(5) larger than the Newey-West one
    rng = np.random.default_rng(11)
    sessions = pd.Index(pd.bdate_range("2025-01-01", periods=400))
    shocks = rng.normal(0.002, 0.01, len(sessions) + 5)
    x = pd.Series([shocks[i:i + 5].sum() for i in range(len(sessions))])              # a 5-day sum of daily shocks
    days = pd.Series(sessions)
    naive = x.mean() / (x.std(ddof=0) / np.sqrt(len(x)))
    nw = pt.nw_t(x, days, sessions, 5)
    assert 0 < nw < naive / 1.6
    assert pt.nw_t(x, days, sessions, 0) == pytest.approx(naive, rel=1e-6)


def test_verdict_needs_enough_signals_and_a_clear_t():
    assert pt.verdict("bullish", 0.01, 3.0, 100) == "agrees"
    assert pt.verdict("bearish", 0.01, 3.0, 100) == "reversed"
    assert pt.verdict("bearish", -0.01, -1.5, 100) == "none"
    assert pt.verdict("bullish", 0.01, 3.0, 10) == "none"                         # too few
    assert pt.verdict("neutral", 0.01, 3.0, 100) == "none"
    assert pt.verdict("bullish", None, None, 100) == "none"


def test_an_edge_smaller_than_a_round_trip_gets_no_verdict_however_clear_its_t():
    # an upper-band breakout of +0.3 % over 5 days on 7,000 signals has a large t, and is still below what a trade costs
    assert pt.verdict("bullish", 0.003, 4.0, 7000) == "none"
    assert pt.verdict("bearish", 0.004, 3.0, 7000) == "none"                       # nor is a small edge the wrong way "reversed"
    assert pt.verdict("bullish", pt.MIN_EDGE, 2.5, 7000) == "agrees"
    assert pt.verdict("bearish", -0.036, -7.5, 756) == "agrees"
