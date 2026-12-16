"""Small pure helpers of the v3 walk-forward lab (scripts/forecast3_lab.py).

Everything here works on wide frames (sessions x symbols) or plain arrays and touches no data
store, so each piece can be checked on synthetic numbers (tests/test_forecast3_lab.py). The lab
itself does the loading, the model fits and the reporting.

Conventions shared with ``alpha``: a signal is known at the close of session t, the position is
opened at the close of t+``lag`` and the return runs ``h`` sessions from there, so the label of
row t is complete at the close of session t+lag+h.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm


# --------------------------------------------------------------------------- labels
def gauss_rank(frame: pd.DataFrame, mask: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per-day rank of each value mapped onto the standard normal: (rank - 0.5) / n -> norm.ppf.

    Only cells inside ``mask`` (and not NaN) take part; the rest stay NaN. Ranks rather than raw
    returns keep a few +-100 % days from steering the fit, and the normal shape (instead of a
    flat percentile) still lets the tails count a little more than the middle."""
    x = frame if mask is None else frame.where(mask)
    r = x.rank(axis=1, method="average")
    n = r.notna().sum(axis=1)
    u = (r - 0.5).div(n.where(n > 0), axis=0)
    return pd.DataFrame(norm.ppf(u.to_numpy(dtype="float64")), index=frame.index,
                        columns=frame.columns).astype("float32")


def cs_rank(frame: pd.DataFrame, mask: pd.DataFrame) -> pd.DataFrame:
    """Daily cross-sectional percentile (0..1] among the cells of ``mask``, NaN elsewhere."""
    return frame.where(mask).rank(axis=1, pct=True).astype("float32")


def index_forward(index: pd.Series, horizon: int, lag: int = 1) -> pd.Series:
    """The index return over the same window as ``alpha.forward_returns``: close t+lag to t+lag+h."""
    return (index.shift(-(lag + horizon)) / index.shift(-lag) - 1).astype("float64")


# --------------------------------------------------------------------------- walk-forward split
def last_train_day(first_test: int, horizon: int, lag: int = 1, embargo: int | None = None) -> int:
    """Position of the last session whose row may train the model of a test period starting at
    session position ``first_test``.

    Row t's label ends at session t+lag+h. It must end before ``first_test - embargo`` (embargo
    defaults to h+5 sessions, de Prado's purge plus a margin), i.e.
    t + lag + h < first_test - embargo  <=>  t <= first_test - embargo - lag - h - 1."""
    emb = horizon + 5 if embargo is None else embargo
    return first_test - emb - lag - horizon - 1


def train_mask(day_no: np.ndarray, label_ok: np.ndarray, first_test: int, horizon: int, thin: int,
               lag: int = 1, embargo: int | None = None, first_day: int = 0) -> np.ndarray:
    """Rows usable to train the model of a test period: label known, inside [first_day, cut-off],
    and on every ``thin``-th session (thinning overlapping labels; the same sessions for every symbol)."""
    cut = last_train_day(first_test, horizon, lag, embargo)
    return label_ok & (day_no >= first_day) & (day_no <= cut) & (day_no % thin == 0)


# --------------------------------------------------------------------------- statistics
def newey_west_t(x: pd.Series | np.ndarray, lag: int) -> float | None:
    """t value of the mean of a series whose neighbours overlap (daily IC of an h-day return):
    the variance of the mean uses Bartlett-weighted autocovariances up to ``lag``."""
    v = np.asarray(x, dtype="float64")
    v = v[~np.isnan(v)]
    n = len(v)
    if n < 3:
        return None
    e = v - v.mean()
    s = e @ e / n
    for k in range(1, min(lag, n - 1) + 1):
        s += 2.0 * (1.0 - k / (lag + 1.0)) * (e[k:] @ e[:-k]) / n
    if s <= 0:
        return None
    return float(v.mean() / np.sqrt(s / n))


def daily_rank_ic(score: pd.DataFrame, target: pd.DataFrame, mask: pd.DataFrame, min_n: int = 20) -> pd.Series:
    """Spearman correlation across the stocks of ``mask`` on each day (days with fewer than
    ``min_n`` scored stocks with a known target are left out)."""
    ok = mask & score.notna() & target.notna()
    s = score.where(ok).rank(axis=1)
    y = target.where(ok).rank(axis=1)
    s = s.sub(s.mean(axis=1), axis=0)
    y = y.sub(y.mean(axis=1), axis=0)
    num = (s * y).sum(axis=1)
    den = np.sqrt((s * s).sum(axis=1) * (y * y).sum(axis=1))
    ic = num / den.replace(0, np.nan)
    return ic[ok.sum(axis=1) >= min_n].dropna()


def ic_summary(ic: pd.Series, horizon: int) -> dict:
    """Mean, std, Newey-West t (lag = horizon), ICIR, share of positive months and the yearly means."""
    if ic.empty:
        return {"n_days": 0}
    monthly = ic.groupby(ic.index.to_period("M")).mean()
    return {"ic": float(ic.mean()), "std": float(ic.std(ddof=1)), "t_nw": newey_west_t(ic, horizon),
            "icir_annual": float(ic.mean() / ic.std(ddof=1) * np.sqrt(252 / horizon)) if ic.std(ddof=1) > 0 else None,
            "pos_months": float((monthly > 0).mean()), "n_days": int(len(ic)), "n_months": int(len(monthly)),
            "by_year": {int(y): round(float(v), 4) for y, v in ic.groupby(ic.index.year).mean().items()}}


def decile_table(score: pd.DataFrame, fwd: pd.DataFrame, beat: pd.DataFrame, mask: pd.DataFrame,
                 q: int = 10, horizon: int = 20) -> dict:
    """Per score bucket: the mean excess return over the day's universe mean and the share of
    stocks that beat the index over the same window; plus top minus bottom with its Newey-West t.

    Every day is a cross-section; the averages are over days (each day weighs the same)."""
    ok = mask & score.notna() & fwd.notna()
    pct = score.where(ok).rank(axis=1, pct=True)
    bucket = np.ceil(pct * q).clip(1, q)
    x = fwd.where(ok)
    excess = x.sub(x.mean(axis=1), axis=0)
    b = beat.astype("float64").where(ok)
    rows, per_day = [], {}
    for k in range(1, q + 1):
        sel = bucket == k
        ex = excess.where(sel).mean(axis=1)
        hr = b.where(sel).mean(axis=1)
        per_day[k] = ex
        rows.append({"bucket": k, "excess": float(ex.mean()), "beat_index": float(hr.mean()),
                     "n_days": int(ex.notna().sum())})
    ls = (per_day[q] - per_day[1]).dropna()
    return {"buckets": rows, "top_minus_bottom": float(ls.mean()) if len(ls) else None,
            "t_nw": newey_west_t(ls, horizon), "n_days": int(len(ls))}


def day_ranks(score: np.ndarray, day: np.ndarray) -> np.ndarray:
    """Percentile of each score within its day (NaN stays NaN): the blend averages these."""
    s = pd.Series(score)
    return s.groupby(day).rank(pct=True).to_numpy(dtype="float32")


def to_wide(values: np.ndarray, rows: np.ndarray, cols: np.ndarray, index: pd.Index, columns: pd.Index) -> pd.DataFrame:
    """Scatter panel values (row / column positions) back into a sessions x symbols frame."""
    out = np.full((len(index), len(columns)), np.nan, dtype="float32")
    out[rows, cols] = values
    return pd.DataFrame(out, index=index, columns=columns)


def panel_ic(score: np.ndarray, target: np.ndarray, day: np.ndarray, min_n: int = 20) -> float:
    """Mean over days of the Spearman correlation between score and target, on long arrays
    (used for permutation importance on a sample, where building wide frames would be wasteful)."""
    d = pd.DataFrame({"d": day, "s": score, "y": target}).dropna()
    d = d[d.groupby("d")["s"].transform("size") >= min_n]
    if d.empty:
        return float("nan")
    rk = d.groupby("d")[["s", "y"]].rank()
    return float(rk["s"].groupby(d["d"]).corr(rk["y"]).mean())
