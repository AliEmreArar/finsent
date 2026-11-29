"""Does the model-basket result hinge on one particular model?

The variants below were written down before any of them was run; all are reported.

    python scripts/edge_sensitivity.py [--out data/research/edge]

  seeds        the same model with other random seeds
  smaller      shallower trees, more regularisation
  larger       more and deeper trees
  ranks only   without the raw (non-stationary) feature levels, cross-sectional percentiles only
  linear       ridge regression on the percentiles: is the non-linearity needed?
  no vol       without every volatility / lottery feature: is that the only thing it knows?
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha
from finsent.config import get_settings

VOL_FEATURES = {"vol_20", "vol_60", "vol_ratio", "max_20", "min_20", "skew_60", "ivol_60", "range_20", "limup_20", "limdn_20", "beta_60"}


class Ridge:
    """Ridge regression on median-filled inputs, with the fit/predict shape walk_forward expects."""

    def __init__(self, alpha_: float = 10.0):
        self.alpha_ = alpha_

    def fit(self, X, y):
        from sklearn.linear_model import Ridge as SkRidge

        self.fill = X.median()
        self.model = SkRidge(alpha=self.alpha_).fit(X.fillna(self.fill), y)
        return self

    def predict(self, X):
        return self.model.predict(X.fillna(self.fill)).astype("float32")


def walk_forward_with(panel, cols, make_model, first_year, horizon=20, thin=2):
    """alpha.walk_forward with any estimator (same training cut)."""
    sessions = np.sort(panel["date"].unique())
    pos = pd.Series(np.arange(len(sessions)), index=sessions)
    day_no = panel["date"].map(pos).to_numpy()
    years = panel["date"].dt.year.to_numpy()
    y = panel["y_f20"].to_numpy()
    usable = ~np.isnan(y) & (day_no % thin == 0)
    scores = np.full(len(panel), np.nan, dtype="float32")
    for year in range(first_year, int(years.max()) + 1):
        test = years == year
        train = usable & (day_no < day_no[test].min() - (horizon + 2))
        scores[test] = make_model().fit(panel.loc[train, cols], y[train]).predict(panel.loc[test, cols])
    return pd.Series(scores, index=panel.index)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--end", default=None)
    ap.add_argument("--first-year", type=int, default=2017)
    a = ap.parse_args()
    from sklearn.ensemble import HistGradientBoostingRegressor as GB

    s = get_settings()
    end = date.fromisoformat(a.end) if a.end else date.today()
    t0 = time.time()
    data = alpha.prepare(s, end)
    panel, cols, adj, uni, wide = data["panel"], data["cols"], data["adj"], data["uni"], data["wide"]
    sessions, symbols = wide["close"].index, wide["close"].columns
    start = f"{a.first_year}-01-01"
    bench = alpha.simulate_tranches(uni.astype(float).where(uni), adj, hold=20, top=None, cost_bps=15, start=start)
    ranks = [c for c in cols if c.startswith("cs_")]
    no_vol = [c for c in cols if c.removeprefix("cs_") not in VOL_FEATURES]
    gb = lambda **kw: (lambda: GB(**{**alpha.PARAMS, **kw}))  # noqa: E731
    variants = {
        "baseline (seed 7)": (cols, gb()),
        "seed 1": (cols, gb(random_state=1)),
        "seed 2": (cols, gb(random_state=2)),
        "seed 3": (cols, gb(random_state=3)),
        "smaller (7 leaves, min leaf 1000)": (cols, gb(max_leaf_nodes=7, min_samples_leaf=1000)),
        "larger (600 trees, 31 leaves)": (cols, gb(max_iter=600, learning_rate=0.02, max_leaf_nodes=31, min_samples_leaf=200)),
        "ranks only": (ranks, gb()),
        "linear (ridge on ranks)": (ranks, lambda: Ridge()),
        "no volatility features": (no_vol, gb()),
    }
    res = {}
    print(f"prepared in {time.time() - t0:.0f}s; panel {len(panel):,} rows")
    print(f"{'variant':36} {'IC':>7} {'t':>5} | {'excess':>7} {'t':>5} {'yrs':>6} | {'top fifth':>9} {'bottom':>8}")
    for name, (use, make) in variants.items():
        t1 = time.time()
        score = walk_forward_with(panel, use, make, a.first_year)
        test = score.notna()
        ic = alpha.information_coefficient(panel[test], score[test], "f20", step=20)
        qs = alpha.quantile_spread(panel[test], score[test], "f20", step=20)
        sim = alpha.simulate_tranches(alpha.to_wide(panel, score, sessions, symbols), adj, hold=20, top=20, cost_bps=15, start=start)
        p = alpha.performance(sim["ret"], bench["ret"])
        res[name] = {"features": len(use), "ic": ic["ic"], "ic_t": ic["t"], "excess": p["excess"], "excess_t": p["t"],
                     "years_ahead": p["years_ahead"], "years_total": p["years_total"], "buckets": qs["buckets"]}
        print(f"{name:36} {ic['ic']:+.4f} {ic['t']:+5.1f} | {p['excess'] * 100:+6.1f}% {p['t']:+5.1f} {p['years_ahead']:>3}/{p['years_total']:<2} | "
              f"{qs['buckets'][-1] * 100:+8.2f}% {qs['buckets'][0] * 100:+7.2f}%   ({time.time() - t1:.0f}s)", flush=True)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "edge_sensitivity.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {Path(a.out) / 'edge_sensitivity.json'} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
