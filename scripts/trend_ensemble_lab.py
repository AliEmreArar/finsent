"""Several simple one-parameter rules at once, the capital split between them.

The recipe many retail algo-traders describe: a handful of one-parameter trend rules ("long while
the price is above EMA 20", ...), each running its own slice of the capital, so the position is
0, 1/K ... K/K of full. Tested here like everything else in this project:

  * a signal exists after the close of day t and is traded at the close of day t+1;
  * every change of position costs money; long or cash only (no short selling in the spot market);
  * the yardstick is not buy-and-hold alone but *holding the same average exposure all the time*
    ("always 55 % invested"). Being out of the market half of the time lowers the drawdown of any
    rule; only what beats the constant mix is timing skill;
  * cash is shown twice: earning nothing, and earning roughly the policy rate of the year
    (approximate figures, see CASH_RATE): in Turkey sitting in cash has paid 40-50 % a year lately;
  * no parameter is tuned: standard values, plus a grid to show how much the choice matters.

    python scripts/trend_ensemble_lab.py [--out data/research/edge] [--top 100]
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

# Approximate average TL policy / overnight rate per year, in percent. Hand-entered from memory of
# the CBRT one-week repo and funding rates; good enough to show the size of the effect, not exact.
CASH_RATE = {2010: 6.5, 2011: 6.0, 2012: 7.0, 2013: 5.5, 2014: 9.0, 2015: 8.5, 2016: 8.0, 2017: 11.5, 2018: 17.0,
             2019: 20.0, 2020: 10.5, 2021: 17.5, 2022: 12.0, 2023: 19.0, 2024: 49.0, 2025: 43.0, 2026: 38.0}
COST = 0.0015       # per side, on the traded fraction


RULES = alpha.TREND_RULES          # one-parameter rules: 1 = long, 0 = cash (pipeline/finsent/alpha.py)
GRID = {"EMA": (10, 20, 50, 100, 200), "SMA": (10, 20, 50, 100, 200), "ROC": (10, 20, 60, 120, 250),
        "Donchian": (10, 20, 50, 100, 200), "RSI": (7, 14, 21, 50)}
ENSEMBLES = {
    "EMA 20 (tek kural)": [("EMA", 20)],
    "4 hız: EMA 20/50/100/200": [("EMA", 20), ("EMA", 50), ("EMA", 100), ("EMA", 200)],
    "4 farklı kural: EMA 20, ROC 60, Donchian 50, RSI 14": [("EMA", 20), ("ROC", 60), ("Donchian", 50), ("RSI", 14)],
    "5 kural: üsttekiler + SMA 200": [("EMA", 20), ("ROC", 60), ("Donchian", 50), ("RSI", 14), ("SMA", 200)],
}


def exposure(p: pd.DataFrame, rules: list[tuple[str, int]]) -> pd.DataFrame:
    """Fraction of the capital that is long: the average of the rules' positions."""
    return sum(RULES[name](p, n) for name, n in rules) / len(rules)


def run(w: pd.DataFrame, r: pd.DataFrame, cash: pd.Series, members: pd.DataFrame | None = None) -> pd.DataFrame:
    """Daily return of holding exposure ``w`` (decided at the close of day t, traded at the close
    of t+1, so it earns the return of day t+2 onwards). With ``members`` the result is the equal-
    weight average over the stocks that were in the universe when the signal was made."""
    held = w.shift(2)
    traded = (held - w.shift(3)).abs()
    gross = held * r + (1 - held).mul(cash, axis=0) - traded * COST
    flat = held * r - traded * COST
    if members is not None:
        m = members.shift(2).fillna(False).astype(bool) & held.notna() & r.notna()
        gross, flat, held, traded = gross.where(m), flat.where(m), held.where(m), traded.where(m)
    return pd.DataFrame({"with_cash": gross.mean(axis=1), "no_cash": flat.mean(axis=1), "exposure": held.mean(axis=1),
                         "traded": traded.mean(axis=1)})


def stats(ret: pd.Series) -> dict:
    ret = ret.dropna()
    eq = (1 + ret).cumprod()
    years = len(ret) / 252
    return {"cagr": float(eq.iloc[-1] ** (1 / years) - 1), "vol": float(ret.std() * np.sqrt(252)),
            "max_drawdown": float((eq / eq.cummax() - 1).min())}


def compare(name: str, out: pd.DataFrame, asset: pd.Series, cash: pd.Series) -> dict:
    """The rule against buy-and-hold and against always holding its own average exposure."""
    d = pd.DataFrame({"s": out["with_cash"], "s0": out["no_cash"], "e": out["exposure"], "a": asset, "c": cash,
                      "t": out["traded"]}).dropna()
    e = float(d["e"].mean())
    const = e * d["a"] + (1 - e) * d["c"]                      # same average exposure, no timing
    ex = np.log1p(d["s"]) - np.log1p(const)
    wk = ex.groupby(np.arange(len(ex)) // 5).sum()
    yr = (np.log1p(d["s"]) - np.log1p(const)).groupby(d.index.year).sum()
    s, s0, bh, cm = stats(d["s"]), stats(d["s0"]), stats(d["a"]), stats(const)
    res = {"name": name, "exposure": e, "switches_per_year": float(d["t"].sum() / (len(d) / 252)),
           "cagr": s["cagr"], "cagr_no_cash": s0["cagr"], "max_drawdown": s["max_drawdown"], "vol": s["vol"],
           "buy_hold_cagr": bh["cagr"], "buy_hold_drawdown": bh["max_drawdown"],
           "constant_mix_cagr": cm["cagr"], "constant_mix_drawdown": cm["max_drawdown"],
           "timing_excess": float(np.expm1(ex.mean() * 252)), "timing_t": float(wk.mean() / wk.std(ddof=1) * np.sqrt(len(wk))),
           "years_ahead": int((yr > 0).sum()), "years_total": int(len(yr)), "from": str(d.index[0].date()), "to": str(d.index[-1].date())}
    return res


def line(r: dict) -> str:
    return (f"{r['name'][:52]:52} {r['exposure'] * 100:5.0f}% {r['cagr'] * 100:+7.1f}% {r['cagr_no_cash'] * 100:+7.1f}% {r['max_drawdown'] * 100:+6.0f}% | "
            f"{r['buy_hold_cagr'] * 100:+7.1f}% {r['buy_hold_drawdown'] * 100:+5.0f}% | {r['constant_mix_cagr'] * 100:+7.1f}% {r['constant_mix_drawdown'] * 100:+5.0f}% | "
            f"{r['timing_excess'] * 100:+6.1f}% {r['timing_t']:+5.1f} {r['years_ahead']:>2}/{r['years_total']:<2} {r['switches_per_year']:5.1f}")


HEAD = (f"{'':52} {'expo':>6} {'CAGR':>8} {'cash=0':>8} {'maxDD':>7} | {'buy&hold':>8} {'DD':>6} | {'const.mix':>8} {'DD':>6} | "
        f"{'timing':>7} {'t':>5} {'yrs':>5} {'trades':>5}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--top", type=int, default=100)
    ap.add_argument("--end", default=None)
    ap.add_argument("--start", default="2011-01-01")
    ap.add_argument("--cost", type=float, default=COST, help="cost per side on the traded fraction (default 0.0015)")
    ap.add_argument("--tag", default="", help="suffix for the output file, e.g. cost30")
    a = ap.parse_args()
    globals()["COST"] = a.cost
    t0 = time.time()
    s = get_settings()
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = alpha.load_wide(s, date(2009, 6, 1), end)
    adj = alpha.adjust(wide)
    p, r = adj["p"], adj["r"].astype("float64")
    sessions = p.index
    cash = pd.Series([(1 + CASH_RATE.get(d.year, 0) / 100) ** (1 / 252) - 1 for d in sessions], index=sessions)
    idx = wide["index"].to_frame("XU100")
    idx_r = idx.pct_change()
    res: dict = {"as_of": str(sessions[-1].date()), "cost_per_side": COST, "cash_rate_pct": CASH_RATE}
    win = slice(a.start, None)

    # ---- 1. BIST 100, every rule and parameter
    print(f"\n== BIST 100, {a.start} -> {sessions[-1].date()}: every rule on its own ==\n{HEAD}")
    res["index_grid"] = []
    for rule, ns in GRID.items():
        for n in ns:
            out = run(RULES[rule](idx, n), idx_r, cash).loc[win]
            c = compare(f"{rule} {n}", out, idx_r["XU100"].loc[win], cash.loc[win])
            res["index_grid"].append({**c, "rule": rule, "n": n})
            print(line(c))
    g = pd.DataFrame(res["index_grid"])
    print(f"-> {int((g['timing_excess'] > 0).sum())} of {len(g)} rule/parameter pairs beat their constant mix; "
          f"median timing excess {g['timing_excess'].median() * 100:+.1f}%/yr; {int((g['timing_t'] > 2).sum())} with t > 2")
    res["index_grid_summary"] = {"n": int(len(g)), "positive": int((g["timing_excess"] > 0).sum()), "t_above_2": int((g["timing_t"] > 2).sum()),
                                 "median_excess": float(g["timing_excess"].median())}

    # ---- 2. BIST 100, the ensembles
    print(f"\n== BIST 100: several rules at once, capital split equally ==\n{HEAD}")
    res["index_ensembles"] = []
    for name, rules in ENSEMBLES.items():
        c = compare(name, run(exposure(idx, rules), idx_r, cash).loc[win], idx_r["XU100"].loc[win], cash.loc[win])
        res["index_ensembles"].append(c)
        print(line(c))

    # ---- 3. the same ensembles on single stocks (most traded, equal weight)
    uni = alpha.universe(wide, adj, top_n=a.top)
    asset = r.where(uni.shift(2).fillna(False).astype(bool)).mean(axis=1)          # buy and hold, same members, same lag
    print(f"\n== the {a.top} most traded stocks, each run by the rules, equal weight ==\n{HEAD}")
    res["stock_ensembles"] = []
    for name, rules in ENSEMBLES.items():
        w = exposure(p, rules)
        c = compare(name, run(w, r, cash, uni).loc[win], asset.loc[win], cash.loc[win])
        # how many single stocks did the rules help? (stocks with at least three years in the universe)
        held = w.shift(2).where(uni.shift(2).fillna(False).astype(bool))
        per = pd.DataFrame({"s": np.log1p(held * r - (held - w.shift(3)).abs() * COST).loc[win].sum(),
                            "b": np.log1p(r.where(held.notna())).loc[win].sum(), "e": held.loc[win].mean(), "n": held.loc[win].notna().sum()})
        per = per[per["n"] >= 750]
        c["stocks"] = int(len(per))
        c["stocks_better_than_same_exposure"] = float((per["s"] > per["e"] * per["b"]).mean())
        c["stocks_better_than_buy_hold"] = float((per["s"] > per["b"]).mean())
        res["stock_ensembles"].append(c)
        print(line(c) + f"   | cash aside, beat own exposure in {c['stocks_better_than_same_exposure']:.0%} of {c['stocks']} stocks, buy&hold in {c['stocks_better_than_buy_hold']:.0%}")

    # ---- 3b. is it the rule or the parameter? every rule and parameter on the stocks
    print(f"\n== the {a.top} most traded stocks: every rule on its own ==\n{HEAD}")
    res["stock_grid"] = []
    for rule, ns in GRID.items():
        for n in ns:
            c = compare(f"{rule} {n}", run(RULES[rule](p, n), r, cash, uni).loc[win], asset.loc[win], cash.loc[win])
            res["stock_grid"].append({**c, "rule": rule, "n": n})
            print(line(c))
    g = pd.DataFrame(res["stock_grid"])
    print(f"-> {int((g['timing_excess'] > 0).sum())} of {len(g)} rule/parameter pairs beat their constant mix; "
          f"median timing excess {g['timing_excess'].median() * 100:+.1f}%/yr; {int((g['timing_t'] > 2).sum())} with t > 2")
    res["stock_grid_summary"] = {"n": int(len(g)), "positive": int((g["timing_excess"] > 0).sum()), "t_above_2": int((g["timing_t"] > 2).sum()),
                                 "median_excess": float(g["timing_excess"].median()), "min_excess": float(g["timing_excess"].min()),
                                 "max_excess": float(g["timing_excess"].max())}

    # ---- 4. as a market filter on the model basket
    scores = Path(a.out) / "scores.parquet"
    if scores.exists():
        sc = pd.read_parquet(scores)
        sc["date"] = pd.to_datetime(sc["date"])
        w20 = sc.pivot(index="date", columns="symbol", values="score_f20").reindex(index=sessions, columns=p.columns)
        basket = alpha.simulate_tranches(w20, adj, hold=20, top=20, cost_bps=15, start="2017-01-01")["ret"]
        b_frame = basket.to_frame("B")
        print(f"\n== model basket (2017-) with the BIST 100 rules as a market filter: invested fraction = rules that are long ==\n{HEAD}")
        res["basket_overlay"] = []
        for name, rules in ENSEMBLES.items():
            w = exposure(idx, rules).rename(columns={"XU100": "B"}).reindex(b_frame.index)
            c = compare(name, run(w, b_frame, cash.reindex(b_frame.index)).iloc[3:], basket.iloc[3:], cash.reindex(b_frame.index).iloc[3:])
            res["basket_overlay"].append(c)
            print(line(c))
    Path(a.out).mkdir(parents=True, exist_ok=True)
    name = f"trend_ensemble{('_' + a.tag) if a.tag else ''}.json"
    (Path(a.out) / name).write_text(json.dumps(res, indent=1, default=float, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote {Path(a.out) / name} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
