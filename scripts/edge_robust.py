"""Try to break the model-basket result from scripts/edge_lab.py.

Each block answers one way the result could be an artefact:

  placebo        random baskets through the same simulator must show no excess
  simple rules   is the model more than "calm stocks near their highs"?
  variants       basket size, holding period, costs, a narrower universe
  usd            nominal lira returns are mostly inflation
  attribution    how much of the model's excess a two-factor rule explains
  yahoo-adjusted the same trades valued with split- and dividend-adjusted prices
                 (the project history is unadjusted: a rights issue or a small bonus issue
                 shows up as a loss that never happened)

    python scripts/edge_robust.py [--out data/research/edge] [--skip-yahoo]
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

START = "2017-01-01"


def fmt(x):
    return "   -  " if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * 100:+6.1f}%"


def yahoo_adjusted(symbols: list[str], start: str, end: str, cache: Path) -> pd.DataFrame:
    """Split- and dividend-adjusted closes from Yahoo (sessions x symbols), cached."""
    if cache.exists():
        return pd.read_parquet(cache)
    import yfinance as yf

    frames = {}
    for i in range(0, len(symbols), 100):
        chunk = [f"{s}.IS" for s in symbols[i:i + 100]]
        data = yf.download(chunk, start=start, end=end, auto_adjust=True, group_by="ticker", progress=False, threads=True)
        for t in chunk:
            if t in data.columns.get_level_values(0):
                c = data[t]["Close"].dropna()
                if len(c) > 50:
                    frames[t[:-3]] = c
    out = pd.DataFrame(frames)
    out.index = pd.to_datetime(out.index).tz_localize(None).normalize()
    out.to_parquet(cache)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--top", type=int, default=200)
    ap.add_argument("--end", default=None)
    ap.add_argument("--skip-yahoo", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    out_dir = Path(a.out)
    t0 = time.time()
    s = get_settings()
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = alpha.load_wide(s, date(2009, 6, 1), end)
    adj = alpha.adjust(wide)
    uni = alpha.universe(wide, adj, top_n=a.top)
    feats = alpha.build_features(wide, adj)
    sessions, symbols = wide["close"].index, wide["close"].columns
    sc = pd.read_parquet(out_dir / "scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    w20 = sc.pivot(index="date", columns="symbol", values="score_f20").reindex(index=sessions, columns=symbols)
    w5 = sc.pivot(index="date", columns="symbol", values="score_f5").reindex(index=sessions, columns=symbols)
    idx_ret = wide["index"].pct_change().fillna(0.0)
    usd_ret = wide["usd"].pct_change().fillna(0.0)
    uni_score = uni.astype(float).where(uni)
    res: dict = {"as_of": str(sessions[-1].date()), "universe_top": a.top}
    print(f"loaded in {time.time() - t0:.0f}s; sessions to {sessions[-1].date()}")

    def bench(start=START, cost=15, hold=20, mask=uni_score, adj_=adj):
        return alpha.simulate_tranches(mask, adj_, hold=hold, top=None, cost_bps=cost, start=start)

    b20 = bench()

    def line(name, score, hold=20, top=20, cost=15, start=START, b=None, adj_=adj):
        sim = alpha.simulate_tranches(score, adj_, hold=hold, top=top, cost_bps=cost, start=start)
        b = b20 if b is None else b
        p = alpha.performance(sim["ret"], b["ret"])
        p["turnover_per_year"] = float(sim["turnover"].sum() / p["years"])
        print(f"{name:44} {fmt(p['cagr'])} {fmt(p['bench_cagr'])} {fmt(p['excess'])} t {p['t']:+5.1f} IR {p['ir']:+5.2f} "
              f"DD {fmt(p['max_drawdown'])} turn {p['turnover_per_year']:5.1f} yrs {p['years_ahead']}/{p['years_total']}")
        return sim, p

    head = f"{'variant':44} {'CAGR':>7} {'bench':>7} {'excess':>7}"

    # ---- placebo: random scores, same simulator
    print("\n== placebo: 20 random baskets of 20 (should centre on zero) ==")
    rng = np.random.default_rng(11)
    ex = []
    for k in range(20):
        rnd = pd.DataFrame(rng.random(uni.shape), index=sessions, columns=symbols).where(uni)
        sim = alpha.simulate_tranches(rnd, adj, hold=20, top=20, cost_bps=15, start=START)
        ex.append(alpha.performance(sim["ret"], b20["ret"])["excess"])
    res["placebo"] = {"mean_excess": float(np.mean(ex)), "sd": float(np.std(ex, ddof=1)), "min": float(np.min(ex)), "max": float(np.max(ex))}
    print(f"random baskets: mean excess {np.mean(ex):+.2%}, sd {np.std(ex, ddof=1):.2%}, range {np.min(ex):+.2%} .. {np.max(ex):+.2%}")

    # ---- simple transparent rules
    print("\n== simple rules vs the model (hold 20 sessions, 20 stocks, 15 bp per side) ==")
    print(head)
    rank = lambda f, asc=True: feats[f].where(uni).rank(axis=1, pct=True, ascending=asc)  # noqa: E731
    rules = {
        "low volatility (ivol_60)": rank("ivol_60", False),
        "low volatility (vol_20)": rank("vol_20", False),
        "near 52-week high (dist_hi)": rank("dist_hi"),
        "no lottery days (max_20 low)": rank("max_20", False),
        "6-month momentum (ret_120)": rank("ret_120"),
        "calm + near high": rank("ivol_60", False) + rank("dist_hi"),
        "calm + near high + no lottery": rank("ivol_60", False) + rank("dist_hi") + rank("max_20", False),
    }
    res["rules"] = {}
    sims = {}
    for name, score in rules.items():
        sims[name], res["rules"][name] = line(name, score)
    sims["model"], res["model_h20_top20_15bp"] = line("MODEL (gradient boosting, 20d target)", w20)
    print("-- the same rules over 2011-2026 (nothing is fitted, so the whole history is out of sample) --")
    b_long = bench(start="2011-01-03")
    res["rules_2011"] = {}
    for name in ("low volatility (ivol_60)", "near 52-week high (dist_hi)", "calm + near high", "calm + near high + no lottery"):
        _, res["rules_2011"][name] = line(name + " 2011-", rules[name], start="2011-01-03", b=b_long)

    # ---- attribution: model excess explained by the two-factor rule
    e_model = np.log1p(sims["model"]["ret"]) - np.log1p(b20["ret"])
    e_rule = np.log1p(sims["calm + near high"]["ret"]) - np.log1p(b20["ret"])
    wk = pd.DataFrame({"m": e_model, "r": e_rule}).groupby(np.arange(len(e_model)) // 5).sum()
    beta = float(np.cov(wk["m"], wk["r"])[0, 1] / wk["r"].var())
    resid = wk["m"] - beta * wk["r"]
    alpha_ann = float(resid.mean() * 52)
    alpha_t = float(resid.mean() / resid.std(ddof=1) * np.sqrt(len(resid)))
    res["attribution"] = {"beta_to_rule": beta, "corr": float(wk["m"].corr(wk["r"])), "residual_excess_per_year": alpha_ann, "residual_t": alpha_t}
    print(f"\nattribution: model excess = {beta:.2f} x rule excess + {alpha_ann:+.1%}/yr (t {alpha_t:+.1f}); corr {wk['m'].corr(wk['r']):.2f}")

    # ---- variants
    print("\n== model variants ==")
    print(head)
    res["variants"] = {}
    for top in (10, 20, 30, 50):
        for cost in (15, 30):
            _, res["variants"][f"top{top}_c{cost}"] = line(f"model top {top}, {cost} bp", w20, top=top, cost=cost)
    for hold in (10, 40):
        bh = bench(hold=hold)
        _, res["variants"][f"hold{hold}"] = line(f"model top 20, rebalance every {hold} sessions", w20, hold=hold, b=bh)
    liq_rank = wide["volume_try"].rolling(60, min_periods=30).median().where(uni).rank(axis=1, ascending=False)
    top100 = liq_rank <= 100
    b100 = bench(mask=top100.astype(float).where(top100))
    _, res["variants"]["universe_top100"] = line("model top 20 within the 100 most traded", w20.where(top100), b=b100)
    _, res["variants"]["universe_top100_top10"] = line("model top 10 within the 100 most traded", w20.where(top100), top=10, b=b100)
    for name, (lo, hi) in {"2017-2019": ("2017-01-01", "2019-12-31"), "2020-2022": ("2020-01-01", "2022-12-31"),
                           "2023-2026": ("2023-01-01", None)}.items():
        sim = sims["model"]["ret"].loc[lo:hi]
        p = alpha.performance(sim, b20["ret"])
        res["variants"]["period_" + name] = p
        print(f"{'model, ' + name:44} {fmt(p['cagr'])} {fmt(p['bench_cagr'])} {fmt(p['excess'])} t {p['t']:+5.1f}")

    # ---- USD
    to_usd = lambda r: (1 + r) / (1 + usd_ret.reindex(r.index)) - 1  # noqa: E731
    usd = {k: alpha.performance(to_usd(v))["cagr"] for k, v in
           {"model": sims["model"]["ret"], "universe": b20["ret"], "bist100": idx_ret.loc[START:]}.items()}
    res["usd_cagr"] = usd
    print(f"\n== in USD (2017-2026): model {usd['model']:+.1%}/yr, universe {usd['universe']:+.1%}/yr, BIST 100 {usd['bist100']:+.1%}/yr ==")

    # ---- Yahoo-adjusted returns
    if not a.skip_yahoo:
        print("\n== the same trades valued with Yahoo split/dividend-adjusted prices ==")
        ya = yahoo_adjusted(list(symbols), "2016-06-01", str(end), out_dir / "yahoo_adj.parquet")
        ya = ya.reindex(index=sessions, columns=symbols)
        r_y = ya.ffill(limit=10).pct_change(fill_method=None)
        r_y = r_y.mask(r_y.abs() > alpha.JUMP, 0.0)
        r_raw = adj["r"].astype("float64")
        both = r_y.notna() & r_raw.notna() & uni
        diff = (r_y - r_raw).where(both)
        big = diff.abs() > 0.03
        covered = float(r_y.where(uni).loc[START:].notna().sum().sum() / uni.loc[START:].sum().sum())
        print(f"Yahoo covers {covered:.0%} of universe stock-days; {int(big.loc[START:].sum().sum())} stock-days differ by more than 3 points "
              f"(mean difference on those days {diff.where(big).loc[START:].stack().mean():+.1%})")
        adj_y = dict(adj)
        adj_y["r"] = r_y.where(r_y.notna(), r_raw).astype("float32")
        by = bench(adj_=adj_y)
        print(head)
        _, res["yahoo_model"] = line("MODEL, adjusted prices", w20, b=by, adj_=adj_y)
        _, res["yahoo_model_30bp"] = line("MODEL, adjusted prices, 30 bp", w20, cost=30, b=by, adj_=adj_y)
        _, res["yahoo_rule"] = line("calm + near high, adjusted prices", rules["calm + near high"], b=by, adj_=adj_y)
        _, res["yahoo_f5"] = line("5-day MODEL, adjusted prices", w5, hold=5, b=bench(hold=5, adj_=adj_y), adj_=adj_y)
        res["yahoo"] = {"coverage": covered, "days_differing_3pt": int(big.loc[START:].sum().sum()),
                        "universe_cagr_adjusted": alpha.performance(by["ret"])["cagr"], "universe_cagr_raw": alpha.performance(b20["ret"])["cagr"]}
        print(f"universe CAGR: raw {res['yahoo']['universe_cagr_raw']:+.1%}, adjusted {res['yahoo']['universe_cagr_adjusted']:+.1%}")

    (out_dir / "edge_robust.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {out_dir / 'edge_robust.json'} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
