"""What does the model basket look like, and where in the universe does its excess come from?

    python scripts/edge_profile.py [--out data/research/edge]

1. Profile: average cross-sectional percentile of every feature inside the basket (top 20 by
   model score), in the bottom quintile and the correlation of the score with each feature.
2. Liquidity bands: the model's quintile spread among the 1-100, 101-200 (and, with a wider
   universe, 201-300) most traded stocks.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha
from finsent.config import get_settings


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    out_dir = Path(a.out)
    s = get_settings()
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = alpha.load_wide(s, date(2009, 6, 1), end)
    adj = alpha.adjust(wide)
    uni = alpha.universe(wide, adj, top_n=200)
    feats = alpha.build_features(wide, adj)
    targets = {"f20": alpha.forward_returns(adj, 20)}
    panel = alpha.make_panel(feats, uni, targets, start="2017-01-01")
    sc = pd.read_parquet(out_dir / "scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    panel = panel.merge(sc[["date", "symbol", "score_f20"]], on=["date", "symbol"], how="left").dropna(subset=["score_f20"])
    liq = wide["volume_try"].rolling(60, min_periods=30).median().where(uni).rank(axis=1, ascending=False)
    panel["liq_rank"] = liq.stack().reindex(pd.MultiIndex.from_frame(panel[["date", "symbol"]])).to_numpy()
    by_day = panel.groupby("date")
    panel["score_rank"] = by_day["score_f20"].rank(ascending=False)
    panel["score_pct"] = by_day["score_f20"].rank(pct=True)
    basket = panel[panel["score_rank"] <= 20]
    bottom = panel[panel["score_pct"] <= 0.2]
    res: dict = {"profile": [], "bands": {}}

    print(f"{'feature':12} {'basket pct':>10} {'bottom pct':>10} {'corr with score':>15}")
    names = [n for n in feats if n not in alpha.MARKET_FEATURES]
    for n in names:
        row = {"feature": n, "basket": float(basket["cs_" + n].mean()), "bottom": float(bottom["cs_" + n].mean()),
               "corr": float(panel["cs_" + n].corr(panel["score_pct"], method="spearman"))}
        res["profile"].append(row)
    for row in sorted(res["profile"], key=lambda r: -abs(r["corr"])):
        print(f"{row['feature']:12} {row['basket']:10.2f} {row['bottom']:10.2f} {row['corr']:+15.2f}")
    print(f"\nbasket: mean liquidity rank {basket['liq_rank'].mean():.0f} of 200 (bottom quintile {bottom['liq_rank'].mean():.0f}); "
          f"share of basket in the 100 most traded {float((basket['liq_rank'] <= 100).mean()):.0%}")
    res["basket_liq_rank"] = float(basket["liq_rank"].mean())
    res["basket_share_top100"] = float((basket["liq_rank"] <= 100).mean())
    med_val = wide["volume_try"].rolling(60, min_periods=30).median()
    last = med_val.iloc[-1].where(uni.iloc[-1]).dropna().sort_values(ascending=False)
    res["traded_value_today"] = {"rank_50": float(last.iloc[49]), "rank_100": float(last.iloc[99]), "rank_150": float(last.iloc[149]),
                                 "rank_200": float(last.iloc[-1])}
    print("median daily traded value today (mn TL): " + ", ".join(f"{k} {v / 1e6:,.0f}" for k, v in res["traded_value_today"].items()))

    print("\n== model quintiles by liquidity band (20-session excess over the band, non-overlapping) ==")
    for name, lo, hi in (("1-100", 1, 100), ("101-200", 101, 200), ("1-50", 1, 50), ("51-100", 51, 100), ("151-200", 151, 200)):
        part = panel[(panel["liq_rank"] >= lo) & (panel["liq_rank"] <= hi)].copy()
        part["x_f20"] = part["f20"] - part.groupby("date")["f20"].transform("mean")
        ic = alpha.information_coefficient(part, "score_f20", "f20", step=20)
        qs = alpha.quantile_spread(part, "score_f20", "f20", step=20)
        res["bands"][name] = {"ic": ic["ic"], "ic_t": ic["t"], "buckets": qs["buckets"], "spread": qs["top_minus_bottom"],
                              "spread_t": qs["t"], "top_excess": qs["top_excess"], "top_t": qs["top_t"]}
        print(f"  {name:8} IC {ic['ic']:+.3f} (t {ic['t']:+.1f})  quintiles {[round(b * 100, 2) for b in qs['buckets']]}  "
              f"top quintile {qs['top_excess'] * 100:+.2f}% (t {qs['top_t']:+.1f})")
    (out_dir / "edge_profile.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()
