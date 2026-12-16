"""Point-in-time rules of the fundamentals block on tiny synthetic statements and filings."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from finsent.factors import fundamentals as fu

SESSIONS = pd.bdate_range("2023-01-02", "2025-06-30")
SYMBOLS = pd.Index(["AAA", "BBB"])
BASE = {"ta": 1000.0, "eq": 400.0, "cap": 10.0, "ni": 0.0, "rev": 0.0, "gp": 0.0, "op": 0.0, "da": 0.0, "cfo": 0.0,
        "issue": 0.0, "cash": 50.0, "ca": 300.0, "cl": 200.0, "debt": 100.0}


def period(symbol: str, fy: int, months: int, grp: str = "XI_29", **figs) -> dict:
    end = pd.Timestamp(year=fy, month=months, day=1) + pd.offsets.MonthEnd(0)
    return {"symbol": symbol, "grp": grp, "months": months, "fy": fy, "period_end": end, **{**BASE, **figs}}


def run(periods: list[dict], filings: list[tuple[str, str]], r: pd.DataFrame | None = None,
        idx: pd.Series | None = None) -> dict[str, pd.DataFrame]:
    p = pd.DataFrame(periods)
    f = pd.DataFrame(filings, columns=["symbol", "published_at"]).assign(published_at=lambda d: pd.to_datetime(d["published_at"]))
    mcap = pd.DataFrame(1000.0, index=SESSIONS, columns=SYMBOLS)
    close = pd.DataFrame(100.0, index=SESSIONS, columns=SYMBOLS)
    r = r if r is not None else pd.DataFrame(0.0, index=SESSIONS, columns=SYMBOLS)
    idx = idx if idx is not None else pd.Series(0.0, index=SESSIONS)
    return fu.build_from(p, f, SESSIONS, SYMBOLS, mcap, close, close, r, idx)


def first_valid(frame: pd.DataFrame, symbol: str = "AAA") -> pd.Timestamp | None:
    return frame[symbol].first_valid_index()


def test_shape_and_names():
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2024-05-02 10:00")])
    assert tuple(out) == fu.NAMES
    for k, v in out.items():
        assert v.index.equals(SESSIONS) and v.columns.equals(SYMBOLS) and v.dtypes.eq("float32").all(), k


def test_after_cutoff_counts_next_session():
    # published Thursday 2024-05-02 at 18:30: not visible at that close, visible at Friday's close
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2024-05-02 18:30")])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-05-03")
    assert np.isnan(out["bm"].loc["2024-05-02", "AAA"])
    # one minute before the cutoff it counts the same day
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2024-05-02 17:59")])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-05-02")
    # on a Saturday morning: the next session (Monday)
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2024-05-04 09:00")])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-05-06")


def test_nothing_before_availability():
    reports = [period("AAA", fy, m, ni=10.0 * m, rev=100.0 * m, gp=30.0 * m, op=20.0 * m, da=5.0 * m, cfo=12.0 * m)
               for fy in (2023, 2024) for m in (3, 6, 9, 12)]
    filings = [("AAA", "2023-05-10 09:00"), ("AAA", "2023-08-10 19:00"), ("AAA", "2023-11-08 10:00"),
               ("AAA", "2024-03-01 18:00"), ("AAA", "2024-05-09 08:00"), ("AAA", "2024-08-08 20:00"),
               ("AAA", "2024-11-07 11:00"), ("AAA", "2025-03-03 18:10")]
    out = run(reports, filings)
    first = fu.session_of(pd.Series(pd.to_datetime([f[1] for f in filings])), SESSIONS)
    for name, frame in out.items():
        col = frame["AAA"].to_numpy()
        assert np.isnan(col[:first[0]]).all(), name
        assert frame["BBB"].isna().all(), name                      # no statements, nothing at all
    # year-on-year figures need last year's same period: not before the 2024 Q1 report
    q1_2024 = SESSIONS[first[4]]
    for name in ("asset_growth", "sales_growth_yoy", "ni_growth_yoy", "sue", "fscore"):
        assert first_valid(out[name]) == q1_2024, name
    # each report's value appears exactly at its session: the 2024 H1 sales growth is 0 (same YTD sales)
    assert out["sales_growth_yoy"].loc[q1_2024, "AAA"] == pytest.approx(0.0)
    # the value at the close before a report is still the previous one
    before = SESSIONS[first[5] - 1]
    assert out["days_since_report"].loc[before, "AAA"] == first[5] - 1 - first[4]


def test_ttm_from_ytd():
    reports = [period("AAA", 2023, 6, ni=20.0, rev=200.0), period("AAA", 2023, 12, ni=100.0, rev=1000.0),
               period("AAA", 2024, 6, ni=30.0, rev=260.0)]
    filings = [("AAA", "2023-08-10 10:00"), ("AAA", "2024-03-01 10:00"), ("AAA", "2024-08-09 10:00")]
    out = run(reports, filings)
    day = pd.Timestamp("2024-08-09")
    assert out["ep"].loc[day, "AAA"] == pytest.approx((30 + 100 - 20) / 1000.0)        # TTM / mcap
    assert out["sp"].loc[day, "AAA"] == pytest.approx((260 + 1000 - 200) / 1000.0)
    assert out["sales_growth_yoy"].loc[day, "AAA"] == pytest.approx(260 / 200 - 1)
    assert out["ni_growth_yoy"].loc[day, "AAA"] == pytest.approx((30 - 20) / 1000.0)
    # a year end is its own TTM
    assert out["ep"].loc["2024-03-01", "AAA"] == pytest.approx(100 / 1000.0)
    # single-quarter profit from YTD differences of the same fiscal year
    rep = pd.DataFrame([period("AAA", 2023, 3, ni=8.0), period("AAA", 2023, 6, ni=20.0),
                        period("AAA", 2024, 3, ni=10.0), period("AAA", 2024, 6, ni=30.0)]).assign(pos=1)
    met = fu.period_metrics(rep).set_index(["fy", "months"])
    assert met.loc[(2024, 6), "sue"] == pytest.approx(((30 - 10) - (20 - 8)) / 1000.0)
    assert met.loc[(2024, 3), "sue"] == pytest.approx((10 - 8) / 1000.0)


def test_fallback_lag():
    # no KAP notice: MATCH_DAYS after the period end, as if published after 18:00 that day (not the
    # legal deadline: in the IAS 29 transition most companies filed after it)
    out = run([period("AAA", 2024, 3, ni=5)], [])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-08-09")      # 2024-03-31 + 130 = 08-08 (Thu) -> Fri
    out = run([period("AAA", 2023, 12, ni=5)], [])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-05-10")      # + 130 = 05-09 (Thu) -> Fri
    # a notice after the window (but within LATE_DAYS) dates the report: it was not public before
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2024-09-02 10:00")])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-09-02")
    # a notice even later is not taken: the fallback date stands
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2025-03-01 10:00")])
    assert first_valid(out["bm"]) == pd.Timestamp("2024-08-09")


def test_late_year_end_does_not_date_next_quarter():
    # IHLAS in 2024: Q3 2023 on time, FY2023 filed 2024-05-20 (141 days, IAS 29 transition), Q1 2024
    # on 2024-06-21. The late year-end notice used to date FY2023 at the 75-day deadline (2024-03-18)
    # and Q1 2024 at 05-21, a month before its filing.
    reports = [period("AAA", 2023, 9, eq=400.0), period("AAA", 2023, 12, eq=500.0), period("AAA", 2024, 3, eq=600.0)]
    filings = [("AAA", "2023-11-09 19:35"), ("AAA", "2024-05-20 22:37"), ("AAA", "2024-06-21 23:57")]
    m = fu.match_filings(pd.DataFrame(reports), pd.DataFrame(filings, columns=["symbol", "published_at"]).assign(
        published_at=lambda d: pd.to_datetime(d["published_at"])))
    assert list(m["published_at"]) == [pd.Timestamp(f[1]) for f in filings]
    bm = run(reports, filings)["bm"]["AAA"]
    assert bm.loc["2024-05-20"] == pytest.approx(0.4)                 # still Q3 2023
    assert bm.loc["2024-05-21"] == pytest.approx(0.5)                 # FY2023 from the next session
    assert bm.loc["2024-06-21"] == pytest.approx(0.5)
    assert bm.loc["2024-06-24"] == pytest.approx(0.6)                 # Q1 2024 only after its own filing
    # a year end and the next quarter filed close together are told apart: the later notice is the quarter's
    reports = [period("AAA", 2023, 9), period("AAA", 2023, 12), period("AAA", 2024, 3)]
    filings = [("AAA", "2023-10-30 18:28"), ("AAA", "2024-05-24 18:30"), ("AAA", "2024-06-12 20:54")]
    m = fu.match_filings(pd.DataFrame(reports), pd.DataFrame(filings, columns=["symbol", "published_at"]).assign(
        published_at=lambda d: pd.to_datetime(d["published_at"])))
    assert list(m["published_at"]) == [pd.Timestamp(f[1]) for f in filings]


def test_fscore_waits_for_every_report():
    # Q1 2024 is out (session 5) before the FY2023 report its TTM needs (session 9): no F-score yet
    rep = pd.DataFrame([period("AAA", 2022, 12, ni=40.0, cfo=30.0), period("AAA", 2023, 3, ni=8.0, cfo=5.0),
                        period("AAA", 2023, 12, ni=50.0, cfo=60.0), period("AAA", 2024, 3, ni=12.0, cfo=9.0)])
    rep["pos"] = [0, 1, 9, 5]
    met = fu.period_metrics(rep).set_index(["fy", "months"])
    assert met.loc[(2024, 3), "yoy_pos"] == 5 and met.loc[(2024, 3), "ttm_pos"] == 9
    assert met.loc[(2024, 3), "fscore_pos"] == 9
    assert np.isfinite(met.loc[(2024, 3), "fscore"])


def test_matching_rules():
    p = pd.DataFrame([period("AAA", 2023, 12), period("AAA", 2024, 3)])
    f = pd.DataFrame({"symbol": "AAA", "published_at": pd.to_datetime(
        ["2023-12-20 10:00", "2024-01-03 10:00", "2024-03-01 10:00", "2024-03-08 10:00", "2024-05-02 10:00"])})
    m = fu.match_filings(p, f)
    # a notice before the period end or within MIN_LAG_DAYS after it is ignored; the second notice
    # within CLUSTER_DAYS wins
    assert list(m["published_at"]) == [pd.Timestamp("2024-03-08 10:00"), pd.Timestamp("2024-05-02 10:00")]
    assert m["matched"].all()
    # one filing serves one period: with the Q1 notice missing, the year end's is not reused
    f2 = f.iloc[:4]
    m2 = fu.match_filings(p, f2)
    assert not m2["matched"].iloc[1]


def test_staleness_and_late_old_report():
    out = run([period("AAA", 2024, 3, ni=5)], [("AAA", "2024-05-02 10:00")])
    s = out["bm"]["AAA"]
    assert s.loc["2024-11-18"] == pytest.approx(0.4)                 # 200 days after 05-02
    assert np.isnan(s.loc["2024-11-19"])
    # an older period that becomes available after a newer one does not replace it
    pos = np.array([5, 3, 8])                                         # sessions: row 0 old, row 1 new, row 2 newest
    end = pd.to_datetime(["2023-12-31", "2024-03-31", "2024-06-30"]).to_numpy().astype("int64")
    ids = fu.latest_report(pos, np.zeros(3, dtype=int), end, 10)[:, 0]
    assert list(ids) == [-1, -1, -1, 1, 1, 1, 1, 1, 2, 2]


def test_ear_window():
    rng = np.random.default_rng(0)
    r = pd.DataFrame(rng.normal(0, 0.02, (len(SESSIONS), 2)), index=SESSIONS, columns=SYMBOLS)
    idx = pd.Series(rng.normal(0, 0.01, len(SESSIONS)), index=SESSIONS)
    rep, fil = [period("AAA", 2024, 3, ni=5)], [("AAA", "2024-05-02 18:30")]        # tau = 2024-05-03
    out = run(rep, fil, r, idx)
    tau = SESSIONS.get_loc(pd.Timestamp("2024-05-03"))
    e = out["ear"]["AAA"]
    assert np.isnan(e.iloc[:tau + 1]).all()                            # not known at the close of tau
    want = float((r["AAA"] - idx).iloc[tau - 1:tau + 2].sum())
    assert e.iloc[tau + 1] == pytest.approx(want, rel=1e-5)
    assert e.iloc[tau + fu.EAR_VALID] == pytest.approx(want, rel=1e-5)
    assert np.isnan(e.iloc[tau + fu.EAR_VALID + 1])
    # returns after tau+1 or before tau-1 do not move it
    r2 = r.copy()
    r2.iloc[tau + 2:, 0] = 0.5
    r2.iloc[:tau - 1, 0] = -0.5
    e2 = run(rep, fil, r2, idx)["ear"]["AAA"]
    assert e2.iloc[tau + 1] == pytest.approx(want, rel=1e-5)


def test_banks():
    rep = [period("BBB", 2023, 12, grp="UFRS_K", ni=50.0, rev=np.nan, gp=np.nan, op=np.nan, da=np.nan, cfo=np.nan,
                  issue=np.nan, cash=np.nan, ca=np.nan, cl=np.nan, debt=np.nan)]
    out = run(rep, [("BBB", "2024-02-05 10:00")])
    d = pd.Timestamp("2024-02-05")
    assert out["is_financial"].loc[d, "BBB"] == 1.0
    assert out["ep"].loc[d, "BBB"] == pytest.approx(0.05)
    for name in ("gp_a", "ebitda_ev", "leverage", "sp", "cfp"):
        assert np.isnan(out[name].loc[d, "BBB"]), name


def test_market_cap_sources():
    days = SESSIONS[:6]
    stored = pd.DataFrame({"AAA": [100.0, 110.0, np.nan, np.nan, np.nan, np.nan], "BBB": np.nan}, index=days)
    p = pd.DataFrame({"AAA": [1.0, 1.1, 1.21, 1.21, 2.42, 2.42], "BBB": 1.0}, index=days)
    close = pd.DataFrame({"AAA": [5.0, 5.5, 6.05, 3.0, 6.0, 6.0], "BBB": 2.0}, index=days)   # a bonus issue on day 3
    cap = np.full((6, 2), 50.0)
    m = fu.market_cap(stored, p, close, cap)
    assert m[:, 0] == pytest.approx([100.0, 110.0, 121.0, 121.0, 242.0, 242.0])   # moves with p, not with the close
    assert m[:, 1] == pytest.approx(100.0)                                          # never stored: close x capital


def test_figures_from_items():
    items = {"1BL": 1000.0, "2O": 0.0, "2N": 400.0, "2OA": 10.0, "3Z": 0.0, "3L": 7.0, "3C": 100.0, "4C": 9.0,
             "2AA": 5.0, "2BA": 6.0, "1AA": 3.0}
    f = fu.figures("XI_29", items)
    assert f["eq"] == 400.0 and f["ni"] == 7.0 and f["debt"] == 11.0 and f["cfo"] == 9.0 and f["cap"] == 10.0
    b = fu.figures("UFRS_K", {"1Z": 2000.0, "2O": 300.0, "3ZA": 20.0, "2OA": 5.0})
    assert b["ta"] == 2000.0 and b["ni"] == 20.0 and np.isnan(b["rev"])
