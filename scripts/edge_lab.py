"""Is there a tradable edge in BIST price/volume data? Walk-forward, with a one-day execution lag,
a liquid universe and turnover costs (see pipeline/finsent/alpha.py for the rules).

    python scripts/edge_lab.py [--out data/research/edge] [--top 200] [--first-year 2017]

Writes edge_lab.json (all tables) and scores.parquet (out-of-sample model scores per stock-day).
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha
from finsent.config import get_settings

# (feature, sign the literature expects for the next-period return)
FACTORS = [("rev_1", -1), ("rev_5", -1), ("ret_20", -1), ("ret_60", 0), ("ret_120", 1), ("mom_12_1", 1),
           ("vol_20", -1), ("ivol_60", -1), ("max_20", -1), ("skew_60", -1), ("beta_60", -1),
           ("amihud_20", 1), ("log_liq", -1), ("vol_surge", 0), ("dist_hi", 1), ("pos_52w", 1),
           ("d_sma200", 1), ("rsi_14", -1), ("limup_20", -1), ("range_20", -1)]


def fmt(x, pct=False, nd=3):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "   -  "
    return f"{x * 100:+6.1f}%" if pct else f"{x:+.{nd}f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--top", type=int, default=200)
    ap.add_argument("--first-year", type=int, default=2017)
    ap.add_argument("--start", default="2009-06-01")
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    s = get_settings()
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = alpha.load_wide(s, date.fromisoformat(a.start), end)
    adj = alpha.adjust(wide)
    uni = alpha.universe(wide, adj, top_n=a.top)
    feats = alpha.build_features(wide, adj)
    targets = {"f5": alpha.forward_returns(adj, 5), "f20": alpha.forward_returns(adj, 20),
               "f5_nolag": alpha.forward_returns(adj, 5, lag=0)}
    panel = alpha.make_panel(feats, uni, targets, start="2011-01-01")
    cols = alpha.feature_columns(feats)
    sessions = wide["close"].index
    print(f"sessions {sessions[0].date()}..{sessions[-1].date()} ({len(sessions)}), symbols {wide['close'].shape[1]}, "
          f"panel {len(panel):,} rows, {len(cols)} features, {time.time() - t0:.0f}s")
    res: dict = {"as_of": str(sessions[-1].date()), "universe_top": a.top, "first_test_year": a.first_year,
                 "rules": {"lag_sessions": 1, "jump": alpha.JUMP, "limit": alpha.LIMIT}}

    # ---- 1. single factors (whole 2011-2026 sample; these are descriptive, nothing is fitted)
    rows = []
    for name, sign in FACTORS:
        for tgt, h in (("f5", 5), ("f20", 20)):
            ic = alpha.information_coefficient(panel, name, tgt, step=h)
            qs = alpha.quantile_spread(panel, name, tgt, q=5, step=h)
            yrs = [v for v in ic["by_year"].values()]
            same = sum(1 for v in yrs if np.sign(v) == np.sign(ic["ic"]))
            rows.append({"factor": name, "expected": sign, "h": h, "ic": ic["ic"], "t": ic["t"],
                         "years_same_sign": f"{same}/{len(yrs)}", "q5_minus_q1": qs["top_minus_bottom"],
                         "spread_t": qs["t"], "buckets": qs["buckets"]})
    res["factors"] = rows
    print("\n== single factors: rank IC with the next 5 / 20 sessions (entry one day later) ==")
    print(f"{'factor':10} {'exp':>3} | {'IC5':>7} {'t':>6} {'yrs':>6} {'Q5-Q1':>7} | {'IC20':>7} {'t':>6} {'yrs':>6} {'Q5-Q1':>7}")
    for name, sign in FACTORS:
        r5 = next(r for r in rows if r["factor"] == name and r["h"] == 5)
        r20 = next(r for r in rows if r["factor"] == name and r["h"] == 20)
        print(f"{name:10} {sign:+3d} | {fmt(r5['ic'])} {r5['t']:+6.1f} {r5['years_same_sign']:>6} {fmt(r5['q5_minus_q1'], True)} | "
              f"{fmt(r20['ic'])} {r20['t']:+6.1f} {r20['years_same_sign']:>6} {fmt(r20['q5_minus_q1'], True)}")

    # ---- 2. walk-forward gradient boosting
    idx_ret = wide["index"].pct_change().fillna(0.0)
    scores = pd.DataFrame({"date": panel["date"], "symbol": panel["symbol"]})
    res["models"] = {}
    for tgt, h in (("f5", 5), ("f20", 20), ("f5_nolag", 5)):
        sc = alpha.walk_forward(panel, cols, tgt, h, first_year=a.first_year)
        scores["score_" + tgt] = sc
        test = sc.notna()
        ic = alpha.information_coefficient(panel[test], sc[test], tgt, step=h)
        qs = alpha.quantile_spread(panel[test], sc[test], tgt, q=5, step=h)
        res["models"][tgt] = {"ic": ic, "quintiles": qs}
        print(f"\n== model {tgt}: OOS rank IC {ic['ic']:+.4f} (t {ic['t']:+.1f}, {ic['positive_share']:.0%} of periods > 0), "
              f"quintile excess per period {[round(b * 100, 2) for b in qs['buckets']]} , Q5-Q1 t {qs['t']:+.1f}")
        print("   IC by year:", ic["by_year"])
    scores.to_parquet(out_dir / "scores.parquet", index=False)

    # ---- 3. portfolios from the lagged models
    start = f"{a.first_year}-01-01"
    bench_uni = alpha.simulate_tranches(uni.astype(float).where(uni), adj, hold=20, top=None, cost_bps=15, start=start)
    res["portfolios"] = {}
    print("\n== portfolios (long-only, equal weight, costs per side as shown; benchmark = the whole universe in equal weights) ==")
    print(f"{'variant':34} {'CAGR':>7} {'univ':>7} {'excess':>7} {'t':>5} {'IR':>5} {'maxDD':>7} {'turn/yr':>7} {'yrs+':>5} | {'vs XU100':>8}")
    for tgt, h in (("f5", 5), ("f20", 20)):
        w = alpha.to_wide(panel, scores["score_" + tgt], sessions, wide["close"].columns)
        for top in (20, 0.2):
            for cost in (0, 15, 30):
                sim = alpha.simulate_tranches(w, adj, hold=h, top=top, cost_bps=cost, start=start)
                perf = alpha.performance(sim["ret"], bench_uni["ret"])
                vs_idx = alpha.performance(sim["ret"], idx_ret)
                key = f"{tgt}_top{top}_cost{cost}"
                res["portfolios"][key] = {"vs_universe": perf, "vs_index": {k: vs_idx[k] for k in ("excess", "t", "bench_cagr")},
                                          "turnover_per_year": float(sim["turnover"].sum() / perf["years"])}
                print(f"{key:34} {fmt(perf['cagr'], True)} {fmt(perf['bench_cagr'], True)} {fmt(perf['excess'], True)} "
                      f"{perf['t']:+5.1f} {perf['ir']:+5.2f} {fmt(perf['max_drawdown'], True)} "
                      f"{sim['turnover'].sum() / perf['years']:7.1f} {perf['years_ahead']}/{perf['years_total']:<3} | {fmt(vs_idx['excess'], True)}")
        best = alpha.simulate_tranches(w, adj, hold=h, top=20, cost_bps=15, start=start)
        perf = alpha.performance(best["ret"], bench_uni["ret"])
        print(f"   {tgt} top20 @15bp by year:", {y: (v["strategy"], v["bench"], v["excess"]) for y, v in perf["by_year"].items()})
        res["portfolios"][f"{tgt}_curve"] = {"dates": [str(d.date()) for d in best.index[::5]],
                                             "strategy": [round(float(x), 4) for x in (1 + best["ret"]).cumprod().iloc[::5]],
                                             "universe": [round(float(x), 4) for x in (1 + bench_uni["ret"].reindex(best.index)).cumprod().iloc[::5]],
                                             "index": [round(float(x), 4) for x in (1 + idx_ret.reindex(best.index)).cumprod().iloc[::5]]}
    uni_perf = alpha.performance(bench_uni["ret"], idx_ret)
    res["universe_vs_index"] = uni_perf
    print(f"\nuniverse (equal weight, top {a.top}) CAGR {uni_perf['cagr']:+.1%} vs BIST 100 {uni_perf['bench_cagr']:+.1%}")
    (out_dir / "edge_lab.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {out_dir / 'edge_lab.json'} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
