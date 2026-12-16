"""The pure helpers of the v3 walk-forward lab, on synthetic numbers."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from finsent import f3lab


def _frame(values, n_days=None):
    a = np.asarray(values, dtype="float64")
    idx = pd.bdate_range("2024-01-01", periods=a.shape[0])
    return pd.DataFrame(a, index=idx, columns=[f"S{i}" for i in range(a.shape[1])])


def test_gauss_rank_is_symmetric_and_masked():
    f = _frame([[1.0, 5.0, 3.0, np.nan], [10.0, -1.0, 2.0, 7.0]])
    mask = f.notna()
    mask.iloc[1, 3] = False                       # S3 outside the universe on day 2
    g = f3lab.gauss_rank(f, mask)
    assert g.dtypes.unique().tolist() == [np.dtype("float32")]
    # day 1: three values -> ranks 1,3,2 -> u = (r-0.5)/3
    assert g.iloc[0, 0] == pytest.approx(norm.ppf(0.5 / 3), abs=1e-6)
    assert g.iloc[0, 1] == pytest.approx(norm.ppf(2.5 / 3), abs=1e-6)
    assert g.iloc[0, 2] == pytest.approx(0.0, abs=1e-6)
    assert np.isnan(g.iloc[0, 3]) and np.isnan(g.iloc[1, 3])
    assert g.iloc[1, :3].sum() == pytest.approx(0.0, abs=1e-6)


def test_gauss_rank_ties_share_a_value():
    g = f3lab.gauss_rank(_frame([[2.0, 2.0, 1.0]]))
    assert g.iloc[0, 0] == g.iloc[0, 1]


def test_last_train_day_leaves_label_and_embargo_before_the_test():
    first_test, h, lag = 1000, 20, 1
    cut = f3lab.last_train_day(first_test, h, lag)
    assert cut + lag + h < first_test - (h + 5)                 # the label of the last row ends before the embargo
    assert (cut + 1) + lag + h >= first_test - (h + 5)          # and the next row would not
    assert f3lab.last_train_day(100, 5, 1, embargo=0) == 100 - 0 - 1 - 5 - 1


def test_train_mask_thins_and_cuts():
    day_no = np.repeat(np.arange(200), 3)
    ok = np.ones(len(day_no), dtype=bool)
    ok[::7] = False
    m = f3lab.train_mask(day_no, ok, first_test=150, horizon=5, thin=2, first_day=10)
    used = day_no[m]
    assert used.min() >= 10 and used.max() <= f3lab.last_train_day(150, 5)
    assert (used % 2 == 0).all()
    assert not (m & ~ok).any()


def test_newey_west_equals_plain_t_without_lags_and_grows_wider_with_autocorrelation():
    rng = np.random.default_rng(0)
    x = rng.normal(0.05, 1.0, 5000)
    plain = x.mean() / (x.std(ddof=0) / np.sqrt(len(x)))
    assert f3lab.newey_west_t(x, 0) == pytest.approx(plain, rel=1e-9)
    # a moving sum of 20 white-noise draws: autocorrelated, so the NW t must be much smaller than the naive one
    y = pd.Series(rng.normal(0.02, 1.0, 20000)).rolling(20).sum().dropna().to_numpy()
    naive = f3lab.newey_west_t(y, 0)
    nw = f3lab.newey_west_t(y, 20)
    assert abs(nw) < abs(naive) / 2.5
    assert f3lab.newey_west_t([1.0, np.nan], 3) is None


def test_daily_rank_ic_perfect_and_reversed():
    rng = np.random.default_rng(1)
    y = _frame(rng.normal(size=(30, 40)))
    mask = y.notna()
    ic = f3lab.daily_rank_ic(y * 2 + 1, y, mask)
    assert len(ic) == 30 and np.allclose(ic, 1.0)
    assert np.allclose(f3lab.daily_rank_ic(-y, y, mask), -1.0)
    small = mask.copy()
    small.iloc[:, 10:] = False                    # only 10 stocks: below min_n
    assert f3lab.daily_rank_ic(y, y, small).empty


def test_ic_summary_months_and_years():
    idx = pd.bdate_range("2024-01-01", "2025-12-31")
    ic = pd.Series(np.where(idx.month == 3, -0.1, 0.1), index=idx)
    s = f3lab.ic_summary(ic, 5)
    assert s["pos_months"] == pytest.approx(22 / 24)
    assert set(s["by_year"]) == {2024, 2025}


def test_decile_table_on_a_perfect_score():
    rng = np.random.default_rng(2)
    fwd = _frame(rng.normal(0, 0.05, size=(50, 100)))
    idx_fwd = pd.Series(0.0, index=fwd.index)
    beat = (fwd.gt(idx_fwd, axis=0)).astype("float64").where(fwd.notna())
    t = f3lab.decile_table(fwd, fwd, beat, fwd.notna(), q=10, horizon=1)
    ex = [b["excess"] for b in t["buckets"]]
    assert all(a < b for a, b in zip(ex, ex[1:]))
    assert sum(ex) == pytest.approx(0.0, abs=1e-9)      # equal-sized deciles: the excesses add up to zero
    assert t["buckets"][-1]["beat_index"] == pytest.approx(1.0)
    assert t["buckets"][0]["beat_index"] == pytest.approx(0.0)
    assert t["top_minus_bottom"] > 0 and t["t_nw"] > 10
    rnd = f3lab.decile_table(_frame(rng.normal(size=(50, 100))), fwd, beat, fwd.notna(), q=10, horizon=1)
    assert abs(rnd["top_minus_bottom"]) < 0.02


def test_cs_rank_and_to_wide_round_trip():
    f = _frame([[3.0, 1.0, 2.0], [1.0, np.nan, 5.0]])
    m = f.notna()
    m.iloc[0, 0] = False
    r = f3lab.cs_rank(f, m)
    assert np.isnan(r.iloc[0, 0]) and r.iloc[0, 2] == pytest.approx(1.0) and r.iloc[0, 1] == pytest.approx(0.5)
    rows, cols = np.nonzero(m.to_numpy())
    w = f3lab.to_wide(f.to_numpy()[rows, cols], rows, cols, f.index, f.columns)
    assert w.where(m).equals(f.where(m).astype("float32"))


def test_day_ranks_and_index_forward():
    day = np.array([0, 0, 0, 1, 1])
    r = f3lab.day_ranks(np.array([3.0, 1.0, 2.0, np.nan, 4.0]), day)
    assert r[0] == pytest.approx(1.0) and r[1] == pytest.approx(1 / 3) and np.isnan(r[3]) and r[4] == 1.0
    idx = pd.Series([100.0, 110.0, 121.0, 133.1], index=pd.bdate_range("2024-01-01", periods=4))
    f = f3lab.index_forward(idx, 1, lag=1)
    assert f.iloc[0] == pytest.approx(0.1) and np.isnan(f.iloc[2])


def test_panel_ic_matches_the_wide_version():
    rng = np.random.default_rng(3)
    y = _frame(rng.normal(size=(10, 30)))
    s = y + _frame(rng.normal(size=(10, 30)))
    wide_ic = f3lab.daily_rank_ic(s, y, y.notna()).mean()
    rows, cols = np.nonzero(np.ones(y.shape, dtype=bool))
    long_ic = f3lab.panel_ic(s.to_numpy()[rows, cols], y.to_numpy()[rows, cols], rows)
    assert long_ic == pytest.approx(wide_ic, abs=1e-9)
    assert np.isnan(f3lab.panel_ic(np.ones(5), np.ones(5), np.zeros(5)))   # under min_n stocks
