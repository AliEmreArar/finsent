"""The extra price / liquidity / risk block: shape, no look-ahead, and the arithmetic of the
regressions and the lottery feature on series whose answer is known."""
import numpy as np
import pandas as pd

from finsent import alpha
from finsent.factors import price_extra


def _wide(n_sym=12, n=700, seed=3, betas=None, usd_betas=None, noise=0.01):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2014-01-01", periods=n)
    cols = [f"S{k:02d}" for k in range(n_sym)]
    m = rng.normal(0.0004, 0.012, n)
    fx = rng.normal(0.0008, 0.008, n)
    b = np.ones(n_sym) if betas is None else np.asarray(betas)
    c = np.zeros(n_sym) if usd_betas is None else np.asarray(usd_betas)
    r = np.outer(m, b) + np.outer(fx, c) + rng.normal(0.0, noise, (n, n_sym))
    m[0] = fx[0] = r[0] = 0.0
    close = pd.DataFrame(20 * np.cumprod(1 + r, axis=0), index=days, columns=cols)
    vol = pd.DataFrame(rng.uniform(5e7, 6e7, (n, n_sym)), index=days, columns=cols)
    return {"close": close.astype("float32"), "high": (close * 1.01).astype("float32"),
            "low": (close * 0.99).astype("float32"), "volume_try": vol.astype("float32"),
            "index": pd.Series(1000 * np.cumprod(1 + m), index=days),
            "usd": pd.Series(5 * np.exp(np.cumsum(fx)), index=days)}


def _build(w):
    return price_extra.build(None, w, alpha.adjust(w))


def test_shape_names_and_dtype():
    w = _wide(n=1000)                                       # seasonality needs three earlier years
    w["close"].iloc[:300, 0] = np.nan                       # listed later
    f = _build(w)
    assert tuple(f) == price_extra.NAMES
    for name, frame in f.items():
        assert frame.index.equals(w["close"].index) and frame.columns.equals(w["close"].columns), name
        assert frame.dtypes.eq(np.float32).all(), name
        assert frame.iloc[:250, 0].isna().all(), name      # nothing before a stock exists
        assert frame.iloc[-1].notna().sum() >= 11, name


def test_changing_the_future_never_changes_the_past():
    w = _wide()
    base = _build(w)
    cut = 520
    w2 = {k: v.copy() for k, v in w.items()}
    rng = np.random.default_rng(99)
    for k in ("close", "high", "low", "volume_try"):
        w2[k].iloc[cut + 1:] = w2[k].iloc[cut + 1:] * rng.uniform(0.5, 1.5, w2[k].iloc[cut + 1:].shape).astype("float32")
    w2["close"].iloc[cut + 5:, 3] = np.nan
    w2["index"].iloc[cut + 1:] *= 1.3
    w2["usd"].iloc[cut + 1:] *= 0.7
    moved = _build(w2)
    trunc = _build({k: v.iloc[:cut + 1] for k, v in w.items()})
    for name in price_extra.NAMES:
        pd.testing.assert_frame_equal(base[name].iloc[:cut + 1], moved[name].iloc[:cut + 1], obj=name)
        pd.testing.assert_frame_equal(base[name].iloc[:cut + 1], trunc[name], obj=name)


def test_known_betas_are_recovered():
    betas = np.linspace(0.3, 1.8, 6)
    usd = np.linspace(-1.0, 1.0, 6)
    w = _wide(n_sym=6, n=900, betas=betas, usd_betas=usd, noise=0.005)
    f = _build(w)
    last = f["dimson_beta_252"].iloc[-1].to_numpy()
    assert np.allclose(last, betas, atol=0.08)
    assert np.allclose(f["down_beta_252"].iloc[-1].to_numpy(), betas, atol=0.15)
    assert np.allclose(f["usd_beta_252"].iloc[-1].to_numpy(), usd, atol=0.1)


def test_lagged_reaction_enters_the_dimson_beta():
    """A stock that reacts to the index one session late has a same-day beta near zero but a
    Dimson beta near one."""
    w = _wide(n_sym=2, n=600, betas=[0.0, 0.0])
    m = w["index"].pct_change().fillna(0.0).to_numpy()
    r = np.r_[0.0, m[:-1]] + np.random.default_rng(1).normal(0, 0.002, len(m))
    w["close"]["S00"] = (20 * np.cumprod(1 + r)).astype("float32")
    f = _build(w)
    assert abs(f["dimson_beta_252"]["S00"].iloc[-1] - 1.0) < 0.1


def test_max5_mean_of_the_five_largest():
    r = np.random.default_rng(4).normal(0, 0.02, (60, 3))
    r[10, 1] = np.nan
    got = price_extra._max_k_mean(r, 21, 5, min_obs=15)
    assert np.isnan(got[:20]).all()
    for t in (20, 33, 59):
        for j in range(3):
            win = r[t - 20:t + 1, j]
            win = win[~np.isnan(win)]
            assert np.isclose(got[t, j], np.sort(win)[-5:].mean(), atol=1e-6)


def test_residual_momentum_sign_and_skip():
    """A stock with steady abnormal return gets a positive score; a jump inside the skipped last
    month does not move it."""
    w = _wide(n_sym=3, n=600)
    c = w["close"].astype("float64")
    c["S00"] = c["S00"] * np.exp(0.002 * np.arange(len(c)))
    c.iloc[-10:, 1] = c.iloc[-10:, 1] * 1.08
    w["close"] = c.astype("float32")
    f = _build(w)
    base = _build(_wide(n_sym=3, n=600))
    assert f["resid_mom"]["S00"].iloc[-1] > 3
    assert np.isclose(f["resid_mom"]["S01"].iloc[-1], base["resid_mom"]["S01"].iloc[-1], atol=1e-5)


def test_liquidity_and_path_features():
    w = _wide(n_sym=3, n=400)
    w["close"].iloc[-30:, 0] = np.where(np.arange(30) % 3 == 0, np.nan, w["close"].iloc[-30:, 0])
    w["volume_try"].iloc[-21:, 1] *= 4
    c = w["close"].astype("float64")
    c.iloc[-20:, 2] = 20 * np.exp(0.01 * np.arange(20))
    w["close"] = c.astype("float32")
    f = _build(w)
    assert np.isclose(f["zero_vol_63"]["S00"].iloc[-1], 10 / 63, atol=1e-6)
    assert f["zero_vol_63"]["S01"].iloc[-1] == 0
    assert f["turn_ratio"]["S01"].iloc[-1] > 1.0 > f["turn_ratio"]["S02"].iloc[-1]
    assert f["rsqr_20"]["S02"].iloc[-1] > 0.999


def test_seasonality_uses_earlier_years_of_the_coming_month():
    days = pd.bdate_range("2010-01-01", "2016-12-31")
    month = days.month.to_numpy()
    step = np.where(month == 3, 0.01, 0.0)                     # every March rises
    p = pd.DataFrame({"A": np.exp(np.cumsum(step))}, index=days)
    s = price_extra._seasonality(p)
    assert np.isnan(s.loc["2012-02-20", "A"])                   # two earlier Marches only
    assert s.loc["2015-02-20", "A"] > 0.2                       # mid-Feb looks at March
    assert s.loc["2015-02-02", "A"] == 0.0                      # early Feb looks at February
