"""Follow-up to akd_study.py. Of the twelve measures, the four that say how much of a month's
volume passed from one member to another (rather than being bought and sold inside the same
members) lined up with the next month's return in every year 2021-2026; the measures that say
*who* was buying did not. Before believing it:

1. Is it something already known under another name?   How much of the volume changes members is
   bound to depend on how hectic the trading is. Month by month regressions on ranks
   (Fama-MacBeth) next to liquidity, volatility, lottery-like jumps and momentum; next to turnover
   (the month's lots against the lots in custody) and unusual volume; next to the share funds
   hold (the custody study's finding); next to the price model.
2. Is it everywhere?   Inside each liquidity third, in the two halves of the period, and without
   the months of the autumn 2026 sell-off.
3. Does it help a basket one can actually trade?   The project's simulator (signal at the close,
   trade at the next close, costs, limit locks, 20 start-day tranches) on the 200 most traded
   stocks: the model basket, the same basket without the stocks whose volume stayed inside the
   same members, a blended rank, and the measure alone.
4. Is there a level below which it matters?   Bands of the measure itself (not ranks): the mean of
   the next 20 sessions and how often a month ended more than 30 % down, before and during the
   autumn 2026 sell-off. The stock card uses these bands.
5. The pilot on single sessions pointed the other way. Is that the limit-down queues of the
   sell-off?   The same pilot without the stock-days that closed at a price limit on the
   table's day (known that evening). Leaving out the days that were at a limit *afterwards*
   as well turns the sign around, but that conditions on the future and is shown only to say so.

The variable (``turn_between``) was picked after seeing akd_study.py on the same months, so this
checks a hypothesis; it is not an out-of-sample test.

    python scripts/akd_overlay_lab.py [--end 2026-11-27] [--save]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import akd, alpha, takas
from finsent.config import get_settings

sys.path.insert(0, str(Path(__file__).parent))
import akd_study  # noqa: E402 - the study this follows: same universe, same months, same returns

SIGNAL = "turn_between"
CONTROLS = ("log_liq", "vol_60", "max_20", "mom_12_1")        # as in takas_overlay_lab.py
HOLD, TOP, START = 20, 20, "2021-03-01"
BANDS = ([0.0, 0.02, 0.03, 0.05, 0.08, 1.0], ["under 2%", "2-3%", "3-5%", "5-8%", "over 8%"])      # of the month's volume
CRASH_FROM = "2026-08-01"                                     # month-ends whose following 20 sessions fall in the autumn 2026 sell-off


def fama_macbeth(d: pd.DataFrame, y: str, xs: list[str], min_n: int = 40) -> pd.DataFrame:
    """Per-date OLS of ``y`` on the centred percentile ranks of ``xs``: one row of slopes per date.
    A slope is the return gap between the top and the bottom of that variable, the others held equal."""
    rows = {}
    for day, g in d.dropna(subset=[y, *xs]).groupby("date"):
        if len(g) < min_n:
            continue
        X = np.column_stack([np.ones(len(g))] + [g[x].rank(pct=True) - 0.5 for x in xs])
        beta, *_ = np.linalg.lstsq(X, g[y].to_numpy(), rcond=None)
        rows[day] = beta[1:]
    return pd.DataFrame.from_dict(rows, orient="index", columns=xs)


def summary(c: pd.DataFrame) -> dict:
    t = c.mean() / c.std(ddof=1) * np.sqrt(len(c))
    return {x: {"coef": float(c[x].mean()), "t": float(t[x])} for x in c.columns} | {"months": int(len(c))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--end", default=None)
    ap.add_argument("--save", action="store_true", help="also store the result in the serving DB (research_results)")
    a = ap.parse_args()
    s = get_settings()
    out_dir = Path(a.out)
    end = date.fromisoformat(a.end) if a.end else date.today()

    wide = akd.rename_prices(alpha.load_wide(s, date(2019, 6, 1), end))
    adj = alpha.adjust(wide)
    f, info, _ = akd_study.build(s, wide, adj)
    feats = alpha.build_features(wide, adj)
    uni = alpha.universe(wide, adj, top_n=200)
    sessions, symbols = adj["p"].index, adj["p"].columns
    idx = pd.MultiIndex.from_frame(f[["date", "symbol"]])
    look = lambda w: w.stack().reindex(idx).to_numpy()  # noqa: E731
    for c in CONTROLS:
        f[c] = look(feats[c])
    # custody at the same month-ends: the share funds hold, and the lots the month's trading is measured against
    tk = takas.features(s)
    tk["date"] = pd.to_datetime(tk["date"])
    f = f.merge(tk[["date", "symbol", "fund", "lots_sum"]], on=["date", "symbol"], how="left")
    f["turnover"] = f["vol"] / f["lots_sum"]                  # how many times the lots in custody changed hands in the month
    month_sessions = pd.Series(sessions.strftime("%Y-%m")).value_counts()
    liq = wide["volume_try"].rolling(60, min_periods=20).median()
    ends = pd.Series(sessions, index=sessions.strftime("%Y-%m")).groupby(level=0).max()
    liq_before = liq.loc[ends.to_numpy()].shift(1)             # the 60-session median as of the month-end before
    f["unusual_volume"] = (f["value"] / f["month"].map(month_sessions)) / liq_before.stack().reindex(pd.MultiIndex.from_frame(f[["date", "symbol"]])).to_numpy()
    sc = pd.read_parquet(out_dir / "scores.parquet", columns=["date", "symbol", "score_f20"])
    sc["date"] = pd.to_datetime(sc["date"])
    f = f.merge(sc.rename(columns={"score_f20": "model"}), on=["date", "symbol"], how="left")
    res: dict = {"signal": SIGNAL, "from": str(f["date"].min().date()), "to": str(f["date"].max().date()), "stock_months": int(len(f)),
                 "month_ends": int(f["date"].nunique())}

    # ---- 0. what does it go with?
    print(f"== {SIGNAL} against the other characteristics (mean monthly rank correlation) ==")
    res["correlation"] = {}
    for c in ("turnover", "unusual_volume", "members", "log_liq", "vol_60", "max_20", "mom_12_1", "ret_1m", "fund", "model"):
        d = f.dropna(subset=[SIGNAL, c])
        rk = d.groupby("date")[[SIGNAL, c]].rank()
        rho = rk[SIGNAL].groupby(d["date"]).corr(rk[c]).mean()
        res["correlation"][c] = float(rho)
        print(f"  {c:15} {rho:+.2f}")
    q = np.ceil(f.groupby("date")[SIGNAL].rank(pct=True) * 5).clip(1, 5).astype(int)
    res["levels"] = [{"fifth": int(k), "median": float(f.loc[q == k, SIGNAL].median()), "median_turnover": float(f.loc[q == k, "turnover"].median()),
                      "median_members": float(f.loc[q == k, "members"].median())} for k in range(1, 6)]
    print("  by fifth, lowest first: " + ", ".join(f"{r['median']:.1%} (turnover {r['median_turnover']:.2f}x, {r['median_members']:.0f} members)" for r in res["levels"]))

    # ---- 1. regressions with controls
    print("\n== 1. return of the next 20 sessions on ranks, month by month (slope = top minus bottom of the rank, %) ==")
    specs = [
        ("alone", "alone", [SIGNAL]),
        ("liquidity", "+ liquidity", [SIGNAL, "log_liq"]),
        ("controls", "+ liquidity, volatility, lottery, momentum", [SIGNAL, *CONTROLS]),
        ("turnover", "+ turnover and unusual volume", [SIGNAL, "turnover", "unusual_volume"]),
        ("controls_turnover", "+ the controls, turnover and unusual volume", [SIGNAL, "turnover", "unusual_volume", *CONTROLS]),
        ("controls_fund", "+ the controls and the fund share", [SIGNAL, "fund", *CONTROLS]),
        ("everything", "+ all of the above", [SIGNAL, "turnover", "unusual_volume", "fund", "ret_1m", *CONTROLS]),
        ("everything_model", "+ all of the above and the price model (top 200 only)", [SIGNAL, "model", "turnover", "unusual_volume", "fund", "ret_1m", *CONTROLS]),
        ("turnover_alone", "turnover instead, with the controls", ["turnover", *CONTROLS]),
    ]
    res["regressions"] = []
    for key, label, xs in specs:
        c = fama_macbeth(f, "x_f20", xs)
        sm = summary(c)
        halves = {name: summary(c[(c.index.year >= lo) & (c.index.year <= hi)])[xs[0]]
                  for name, lo, hi in (("2021-2023", 2021, 2023), ("2024-2026", 2024, 2026))}
        calm = summary(c[c.index < pd.Timestamp(CRASH_FROM)])[xs[0]]
        res["regressions"].append({"key": key, "label": label, "variables": xs, "result": sm, "first_variable_by_period": halves,
                                   "first_variable_before_the_selloff": calm})
        print(f"  {label}  ({sm['months']} months)")
        print("     " + "   ".join(f"{x} {sm[x]['coef'] * 100:+.2f} (t {sm[x]['t']:+.1f})" for x in xs))
        print("     " + xs[0] + ": " + ", ".join(f"{k} {v['coef'] * 100:+.2f} (t {v['t']:+.1f})" for k, v in halves.items())
              + f", before the sell-off {calm['coef'] * 100:+.2f} (t {calm['t']:+.1f})")

    # ---- 2. inside each liquidity third; tenths of the measure
    print(f"\n== 2. {SIGNAL} fifths inside each liquidity third (20-session return, relative to the third's mean) ==")
    d = f.dropna(subset=[SIGNAL, "log_liq", "f20"]).copy()
    d["liq3"] = np.ceil(d.groupby("date")["log_liq"].rank(pct=True) * 3).clip(1, 3).astype(int)
    res["by_liquidity"] = []
    for k, name in ((1, "least traded third"), (2, "middle third"), (3, "most traded third")):
        part = d[d["liq3"] == k].copy()
        part["x_f20"] = part["f20"] - part.groupby("date")["f20"].transform("mean")
        ic = alpha.information_coefficient(part, SIGNAL, "f20")
        qs = alpha.quantile_spread(part, SIGNAL, "f20")
        res["by_liquidity"].append({"third": name, "ic": ic["ic"], "ic_t": ic["t"], "q5_minus_q1": qs["top_minus_bottom"],
                                    "spread_t": qs["t"], "buckets": qs["buckets"], "stocks": int(part.groupby("date").size().median())})
        print(f"  {name:19} IC {ic['ic']:+.3f} (t {ic['t']:+.1f})  Q5-Q1 {qs['top_minus_bottom'] * 100:+.2f}% (t {qs['t']:+.1f})  "
              f"buckets {[round(v * 100, 2) for v in qs['buckets']]}")
    tenths = alpha.quantile_spread(f, SIGNAL, "f20", q=10)
    dd = f.dropna(subset=[SIGNAL, "x_f20"]).copy()
    dd["b"] = np.ceil(dd.groupby("date")[SIGNAL].rank(pct=True) * 10).clip(1, 10).astype(int)
    per = dd.groupby(["date", "b"])["x_f20"].mean().unstack()
    tt = lambda v: float(v.mean() / v.std(ddof=1) * np.sqrt(v.notna().sum())) if v.notna().sum() > 2 else float("nan")  # noqa: E731
    res["tenths"] = [{"tenth": int(b), "mean": float(per[b].mean()), "t": tt(per[b]), "months_below_average": float((per[b] < 0).mean()),
                      "median_level": float(dd.loc[dd["b"] == b, SIGNAL].median())} for b in range(1, 11)]
    print("  tenths, lowest first (mean vs the month's average, t, level): "
          + "  ".join(f"{r['mean'] * 100:+.2f}% ({r['t']:+.1f}; {r['median_level']:.1%})" for r in res["tenths"]))
    res["tenths_spread"] = {"top_minus_bottom": tenths["top_minus_bottom"], "t": tenths["t"]}

    # ---- 3. baskets
    piv = f.pivot(index="date", columns="symbol", values=SIGNAL)
    sig_w = piv.reindex(piv.index.union(sessions)).ffill(limit=25).reindex(index=sessions, columns=symbols)
    sig_u = sig_w.where(uni)
    score_w = alpha.to_wide(sc, "score_f20", sessions, symbols).where(uni)
    covered = float((sig_u.notna() & score_w.notna()).loc[START:].sum(axis=1).div(score_w.notna().loc[START:].sum(axis=1)).mean())
    sr = sig_u.rank(axis=1, pct=True)
    variants = [
        ("model", "model basket", score_w),
        ("drop_bottom_fifth", "model basket, bottom fifth by the measure left out", score_w.where(sr >= 0.2)),
        ("above_median", "model basket, the measure above its median only", score_w.where(sr >= 0.5)),
        ("blend", "blend: average of the model rank and the measure's rank", (score_w.rank(axis=1, pct=True) + sr) / 2),
        ("alone", "the measure alone (highest 20)", sig_u.where(score_w.notna())),
        ("alone_bottom", "the measure alone, turned over (lowest 20)", (-sig_u).where(score_w.notna())),
    ]
    print(f"\n== 3. baskets of {TOP}, rebuilt every {HOLD} sessions, {START} .. {sessions[-1].date()} "
          f"(the measure covers {covered:.0%} of the universe) ==")
    res["baskets"] = {"start": START, "end": str(sessions[-1].date()), "coverage": covered, "rows": []}
    for cost in (15.0, 30.0):
        bench = alpha.simulate_tranches(uni.astype(float).where(uni), adj, hold=HOLD, top=None, cost_bps=cost, start=START)["ret"]
        base = None
        print(f"  cost {cost / 100:.2f}% per side; equal-weight universe {alpha.performance(bench)['cagr']:+.1%} a year")
        for key, name, score in variants:
            run = alpha.simulate_tranches(score, adj, hold=HOLD, top=TOP, cost_bps=cost, start=START)
            perf = alpha.performance(run["ret"], bench)
            row = {"key": key, "name": name, "cost_bps": cost, "cagr": perf["cagr"], "bench_cagr": perf["bench_cagr"], "excess": perf["excess"],
                   "t": perf["t"], "max_drawdown": perf["max_drawdown"], "years_ahead": f"{perf['years_ahead']}/{perf['years_total']}",
                   "turnover_per_year": float(run["turnover"].mean() * 252), "by_year": perf["by_year"]}
            if base is None:
                base = run["ret"]
            else:
                vs = alpha.performance(run["ret"], base)
                row["vs_model"] = {"excess": vs["excess"], "t": vs["t"], "years_ahead": f"{vs['years_ahead']}/{vs['years_total']}"}
            res["baskets"]["rows"].append(row)
            extra = f"   vs model basket {row['vs_model']['excess']:+.1%} (t {row['vs_model']['t']:+.1f}, {row['vs_model']['years_ahead']} yrs)" if "vs_model" in row else ""
            print(f"    {name:57} {perf['cagr']:+7.1%}  excess {perf['excess']:+6.1%} (t {perf['t']:+.1f}, {row['years_ahead']})  "
                  f"drawdown {perf['max_drawdown']:.0%}  turnover {row['turnover_per_year']:.1f}x{extra}")

    # ---- 4. by the level itself
    crash_from = pd.Timestamp(CRASH_FROM)
    d = f.dropna(subset=[SIGNAL, "x_f20"]).copy()
    d["band"] = pd.cut(d[SIGNAL], BANDS[0], labels=BANDS[1], include_lowest=True)
    late = d["date"] >= crash_from
    lost = lambda p: float((p["f20"] < -0.30).mean()) if len(p) else None  # noqa: E731
    tm = lambda v: float(v.mean() / v.std(ddof=1) * np.sqrt(len(v))) if len(v) > 2 else float("nan")  # noqa: E731
    print(f"\n== 4. by the level of {SIGNAL}: next 20 sessions relative to the month's average; share of stock-months that lost over 30% ==")
    print(f"  {'level':9} {'stock-months':>12} | {'all: mean':>9} {'t':>5} {'lost':>6} | {'before Aug 2026: mean':>21} {'t':>5} {'lost':>6} | {'from Aug 2026: mean':>19} {'lost':>6}")
    res["by_level"] = []
    for i, name in enumerate(BANDS[1]):
        part = d[d["band"] == name]
        pre, post = part[~late[part.index]], part[late[part.index]]
        per, per_pre = part.groupby("date")["x_f20"].mean(), pre.groupby("date")["x_f20"].mean()
        row = {"band": name, "upper": None if i == len(BANDS[1]) - 1 else BANDS[0][i + 1], "stock_months": int(len(part)),
               "share": float(len(part) / len(d)), "mean": float(per.mean()), "t": tm(per), "median": float(part["x_f20"].median()),
               "months_below_average": float((per < 0).mean()), "lost_30": lost(part),
               "mean_before": float(per_pre.mean()), "t_before": tm(per_pre), "lost_30_before": lost(pre),
               "mean_crash": float(post["x_f20"].mean()) if len(post) else None, "lost_30_crash": lost(post), "n_crash": int(len(post))}
        res["by_level"].append(row)
        tail = f"{row['mean_crash'] * 100:+18.1f}% {row['lost_30_crash']:6.1%}" if len(post) else ""
        print(f"  {name:9} {len(part):12,} | {row['mean'] * 100:+8.2f}% {row['t']:+5.1f} {row['lost_30']:6.1%} | "
              f"{row['mean_before'] * 100:+20.2f}% {row['t_before']:+5.1f} {row['lost_30_before']:6.1%} | {tail}")

    # ---- 5. the pilot on single sessions, without the stock-days at a price limit
    flows = akd.day_flows(s)
    if flows["month"].nunique() >= 40:
        g = akd.month_features(flows)
        g["date"] = pd.to_datetime(g["month"])
        gi = pd.MultiIndex.from_frame(g[["date", "symbol"]])
        glook = lambda w: w.stack().reindex(gi).to_numpy()  # noqa: E731
        g["liq_rank"] = glook(liq.rank(axis=1, ascending=False, method="first"))
        g["f1"] = glook(alpha.forward_returns(adj, 1, lag=1))
        locked = adj["lim_up"] | adj["lim_dn"]
        at = lambda k: pd.Series(glook(locked.shift(-k).astype(float))).fillna(0).to_numpy() > 0  # noqa: E731
        g["locked_today"] = at(0)                                   # known when the table is: the stock closed at a limit that day
        g["locked_after"] = at(1) | at(2)                           # the day one would trade, and the day after: not known in advance
        g = g[g["liq_rank"] <= akd_study.UNIVERSE].copy()
        print(f"\n== 5. the pilot on single sessions: {g['date'].nunique()} sessions, {len(g):,} stock-days; at a price limit on the table's day "
              f"{g['locked_today'].mean():.1%}, on that day or the two after {(g['locked_today'] | g['locked_after']).mean():.1%} ==")
        res["daily_pilot"] = {"sessions": int(g["date"].nunique()), "stock_days": int(len(g)), "locked_today_share": float(g["locked_today"].mean()),
                              "locked_any_share": float((g["locked_today"] | g["locked_after"]).mean()), "signals": []}
        for name, part in (("all", g), ("free", g[~g["locked_today"]]), ("free_look_ahead", g[~(g["locked_today"] | g["locked_after"])])):
            part = part.copy()
            part["x_f1"] = part["f1"] - part.groupby("date")["f1"].transform("mean")
            for sig, _ in akd_study.SIGNALS:
                ic, qs = alpha.information_coefficient(part, sig, "f1"), alpha.quantile_spread(part, sig, "f1")
                res["daily_pilot"]["signals"].append({"sample": name, "signal": sig, "ic": ic.get("ic"), "t": ic.get("t"), "n": ic.get("n_days"),
                                                      "q5_minus_q1": qs["top_minus_bottom"], "spread_t": qs["t"]})
        rows = {(r["sample"], r["signal"]): r for r in res["daily_pilot"]["signals"]}
        print(f"  {'signal':14} | {'all: IC':>8} {'t':>5} {'Q5-Q1':>8} | {'not at a limit that day: IC':>27} {'t':>5} {'Q5-Q1':>8} {'t':>5} | {'nor the two days after (looks ahead): IC':>40} {'t':>5}")
        for sig, _ in akd_study.SIGNALS:
            x, y, z = rows[("all", sig)], rows[("free", sig)], rows[("free_look_ahead", sig)]
            print(f"  {sig:14} | {x['ic']:+8.4f} {x['t']:+5.1f} {x['q5_minus_q1'] * 100:+7.3f}% | {y['ic']:+27.4f} {y['t']:+5.1f} {y['q5_minus_q1'] * 100:+7.3f}% {y['spread_t']:+5.1f} | "
                  f"{z['ic']:+40.4f} {z['t']:+5.1f}")

    (out_dir / "akd_overlay.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {out_dir / 'akd_overlay.json'}")
    if a.save:
        from finsent import mysql_sink
        with mysql_sink.connect(s) as conn, conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)",
                        ("akd_overlay", json.dumps(res, ensure_ascii=False, default=float)))
        print("saved to research_results['akd_overlay']")


if __name__ == "__main__":
    main()
