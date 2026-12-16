"""Extra price, liquidity and risk features that ``alpha.build_features`` does not already have.

``alpha.build_features`` covers reversal, total momentum, volatility, a 60-session market beta and
idiosyncratic volatility, MAX over one day, the 20-session Amihud ratio, limit-up/-down counts and
the distance to the 52-week high. This block adds what the literature uses beside those and what
is not a near copy of them (checked on the top-300 universe: no feature here has a pooled rank
correlation above 0.95 with any alpha feature). Left out for that reason: 12-1 momentum, the
52-week-high distance and the 21-session limit-up count (alpha has them), idiosyncratic volatility
from a 63-session market + FX model (0.99 with ``ivol_60``) and 21/63-session Amihud ratios (0.999 /
0.95 with ``amihud_20``):

* **Residual momentum** (Blitz, Huij & Martens 2011): momentum that is left after the market and
  the lira are taken out, scaled by its own noise. Total momentum reverses in Turkey; the residual
  part is the version that survives elsewhere.
* **Risk shape**: Dimson beta (thin trading makes a stock react to the index a day late, so the
  same-day beta understates it), downside beta and the USD/TRY beta (exporters and FX debtors).
* **Lottery**: the mean of the five largest daily returns of the last month (Bali, Cakici &
  Whitelaw) and limit-up closes over a quarter.
* **Liquidity**: the share of sessions with no trade, and traded value now against its yearly level.
* **Path**: how straight the last 20 sessions' price path is (R² of log price on time) and whether
  volume rises on up days (Qlib's RSQR20 and CORD20).
* **Seasonality** (Heston & Sadka): the stock's average return in the same calendar month over the
  five previous years.

Every value in row t uses closes up to and including t only. Rolling sums are taken from a running
total from the first row, so adding later rows can never change an earlier value. Regressions use
only sessions on which the stock actually traded (a forward-filled price is no observation).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

NAMES = ("resid_mom", "max5_21", "limit_up_63", "dimson_beta_252", "down_beta_252", "usd_beta_252",
         "zero_vol_63", "turn_ratio", "rsqr_20", "cord_20", "seasonality")

SKIP = 21              # residual momentum leaves out the last month (short-term reversal lives there)
RESID_WINDOW = 232     # sessions t-252 .. t-21
YEAR = 252


# --------------------------------------------------------------------------- rolling moments
def _rsum(a: np.ndarray, w: int) -> np.ndarray:
    """Trailing sum over ``w`` rows from a running total (NaN must already be 0)."""
    c = np.cumsum(a, axis=0)
    out = c.copy()
    out[w:] -= c[:-w]
    return out


def _col(x: np.ndarray, shape) -> np.ndarray:
    return np.broadcast_to(x[:, None], shape) if x.ndim == 1 else x


def _ols(y: np.ndarray, xs: list[np.ndarray], w: int, min_obs: int, keep: np.ndarray | None = None) -> dict:
    """Rolling least squares of ``y`` on one or two regressors with an intercept, from trailing
    sums of cross products. Each window uses only the rows where y, every x and ``keep`` exist.
    Returns per-row ``n``, intercept ``a``, slopes ``b`` and the residual variance (divided by n)."""
    ok = ~np.isnan(y)
    for x in xs:
        ok &= ~np.isnan(_col(x, y.shape))
    if keep is not None:
        ok &= _col(keep, y.shape)
    n = _rsum(ok.astype("float64"), w)
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = np.where(n >= max(min_obs, len(xs) + 2), 1.0 / n, np.nan)
        Y = np.where(ok, y, 0.0)
        X = [np.where(ok, _col(x, y.shape), 0.0) for x in xs]
        mean = lambda a: _rsum(a, w) * inv           # noqa: E731
        my = mean(Y)
        mx = [mean(xi) for xi in X]
        cyy = mean(Y * Y) - my * my
        cxy = [mean(xi * Y) - m * my for xi, m in zip(X, mx)]
        c00 = mean(X[0] * X[0]) - mx[0] ** 2
        if len(xs) == 1:
            b = [np.where(c00 > 1e-12, cxy[0] / c00, np.nan)]
        else:
            c11 = mean(X[1] * X[1]) - mx[1] ** 2
            c01 = mean(X[0] * X[1]) - mx[0] * mx[1]
            det = c00 * c11 - c01 * c01
            det = np.where(det > 1e-14 * np.maximum(c00 * c11, 1e-300), det, np.nan)
            b = [(cxy[0] * c11 - cxy[1] * c01) / det, (cxy[1] * c00 - cxy[0] * c01) / det]
        a = my - sum(bi * m for bi, m in zip(b, mx))
        resvar = np.clip(cyy - sum(bi * c for bi, c in zip(b, cxy)), 0.0, None)
    return {"n": n, "a": a, "b": b, "resvar": resvar, "cxy": cxy, "cxx": c00, "cyy": cyy}


def _max_k_mean(r: np.ndarray, w: int, k: int, min_obs: int, chunk: int = 64) -> np.ndarray:
    """Mean of the ``k`` largest values in each trailing window of ``w`` rows (symbols in chunks)."""
    t_len, n_sym = r.shape
    out = np.full((t_len, n_sym), np.nan, dtype="float32")
    if t_len < w:
        return out
    for j in range(0, n_sym, chunk):
        block = r[:, j:j + chunk].astype("float32")
        win = np.lib.stride_tricks.sliding_window_view(block, w, axis=0)      # (T-w+1, c, w)
        cnt = (~np.isnan(win)).sum(axis=-1)
        top = np.partition(np.where(np.isnan(win), -np.inf, win), w - k, axis=-1)[..., w - k:]
        with np.errstate(invalid="ignore"):
            val = top.mean(axis=-1)
        out[w - 1:, j:j + chunk] = np.where(cnt >= min_obs, val, np.nan)
    return out


def _seasonality(p: pd.DataFrame, years: int = 5, min_years: int = 3, lead_days: int = 14) -> pd.DataFrame:
    """Average return of the coming calendar month in the previous ``years`` years.

    The month is the one that contains t + ``lead_days`` calendar days, i.e. the middle of the next
    20 sessions that the target spans. Only returns of earlier years are averaged: that month of an
    earlier year ended before t whatever t is, so nothing unknown at t enters."""
    month_end = p.groupby(p.index.to_period("M")).last()
    mret = month_end / month_end.shift(1) - 1                        # periods are consecutive months
    # one month past the data, so the last sessions of a month already see next month's history
    mret = mret.reindex(pd.period_range(mret.index.min(), mret.index.max() + 1, freq="M"))
    by_month = mret.groupby(mret.index.month)
    past = by_month.transform(lambda s: s.shift(1).rolling(years, min_periods=min_years).mean())
    target = (p.index + pd.Timedelta(days=lead_days)).to_period("M")
    return past.reindex(target).set_axis(p.index)


# --------------------------------------------------------------------------- block
def build(settings, wide: dict, adj: dict) -> dict[str, pd.DataFrame]:
    """The features of ``NAMES`` as sessions x symbols float32 frames aligned with ``wide['close']``."""
    close = wide["close"]
    index, columns = close.index, close.columns
    traded = close.notna().to_numpy()
    listed = close.notna().cummax().to_numpy()                       # from the first close on
    r_all = adj["r"].astype("float64").to_numpy()
    r = np.where(traded, r_all, np.nan)                              # a carried-forward price is no observation
    m = wide["index"].astype("float64").pct_change().to_numpy()
    fx = np.log(wide["usd"].astype("float64")).diff().to_numpy()
    v = wide["volume_try"].astype("float64").to_numpy()
    v = np.where(listed, np.nan_to_num(v, nan=0.0), np.nan)        # no row at all while listed = nothing traded
    f: dict[str, np.ndarray] = {}

    # residual momentum: r = a + b*mkt + c*fx over t-252..t-21; the abnormal part sum(r - b*mkt - c*fx)
    # is n*a (the fitted residuals themselves sum to zero by construction), divided by the residual std
    fit = _ols(r, [m, fx], RESID_WINDOW, min_obs=150)
    with np.errstate(invalid="ignore", divide="ignore"):
        sd = np.sqrt(fit["resvar"] * fit["n"] / (fit["n"] - 3))
        rm = np.where(sd > 1e-6, fit["n"] * fit["a"] / sd, np.nan)
    f["resid_mom"] = np.vstack([np.full((SKIP, rm.shape[1]), np.nan), rm[:-SKIP]])

    f["max5_21"] = _max_k_mean(r_all, 21, 5, min_obs=15)
    lim = np.where(listed, adj["lim_up"].to_numpy().astype("float64"), 0.0)
    f["limit_up_63"] = np.where(_rsum(listed.astype("float64"), 63) >= 40, _rsum(lim, 63), np.nan)

    m_lag = np.concatenate([[np.nan], m[:-1]])
    f["dimson_beta_252"] = np.clip(sum(_ols(r, [m, m_lag], YEAR, min_obs=150)["b"]), -3, 5)
    f["down_beta_252"] = np.clip(_ols(r, [m], YEAR, min_obs=60, keep=np.nan_to_num(m, nan=0.0) < 0)["b"][0], -3, 5)
    f["usd_beta_252"] = np.clip(_ols(r, [m, fx], YEAR, min_obs=150)["b"][1], -5, 5)

    # liquidity
    with np.errstate(invalid="ignore", divide="ignore"):
        idle = np.where(listed, (~traded | ~(v > 0)).astype("float64"), 0.0)
        n63 = _rsum(listed.astype("float64"), 63)
        f["zero_vol_63"] = np.where(n63 >= 40, _rsum(idle, 63) / n63, np.nan)
        vv = np.nan_to_num(v)
        n21, n252 = _rsum(listed.astype("float64"), 21), _rsum(listed.astype("float64"), YEAR)
        short, long_ = _rsum(vv, 21) / n21, _rsum(vv, YEAR) / n252
        f["turn_ratio"] = np.where((n21 >= 15) & (n252 >= 150) & (long_ > 0) & (short > 0),
                                   np.log(short / long_), np.nan)

    # path shape
    lp = np.log(adj["p"].astype("float64").to_numpy())
    lp = np.where(traded, lp, np.nan)
    t = np.arange(len(index), dtype="float64")
    fit = _ols(lp, [t], 20, min_obs=15)
    with np.errstate(invalid="ignore", divide="ignore"):
        f["rsqr_20"] = np.where(fit["cyy"] > 1e-12, fit["cxy"][0] ** 2 / (fit["cxx"] * fit["cyy"]), np.nan)
        dlv = np.diff(np.log(np.where(v > 0, v, np.nan)), axis=0, prepend=np.nan)
        fit = _ols(r, [dlv], 20, min_obs=15)
        den = np.sqrt(fit["cxx"] * fit["cyy"])
        f["cord_20"] = np.where(den > 1e-12, fit["cxy"][0] / den, np.nan)

    seas = _seasonality(adj["p"].astype("float64"))
    out = {k: pd.DataFrame(np.asarray(a, dtype="float64"), index=index, columns=columns) for k, a in f.items()}
    out["seasonality"] = seas.where(pd.DataFrame(listed, index=index, columns=columns))
    return {k: out[k].replace([np.inf, -np.inf], np.nan).astype("float32") for k in NAMES}
