"""Follow-up to takas_study.py. The share of a stock's custody that sits with funds (pension +
mutual) lined up with the next month's return in every year 2021-2026. Before believing it:

1. Is it more than liquidity, volatility and the price model?   Month by month regressions on
   ranks (Fama-MacBeth), and the fund-share spread inside each liquidity third.
2. Does it help a basket one can actually trade?   The project's simulator (signal at the close,
   trade at the next close, costs, limit locks, 20 start-day tranches) on the 200 most traded
   stocks: the model basket, the same basket without the stocks funds do not hold, a blended rank,
   and fund share alone.
3. Is more fund ownership always better?   Bands of the share itself, for all funds and for the two
   lines the source reports (investment funds, pension funds): the mean of the next 20 sessions and
   how often a month ended more than 30 % down, before and during the autumn 2026 sell-off.

The variable was picked after seeing takas_study.py on the same months, so this checks a
hypothesis; it is not an out-of-sample test.

    python scripts/takas_overlay_lab.py [--end 2026-11-27] [--save]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha, takas
from finsent.config import get_settings

CONTROLS = ("log_liq", "vol_60", "max_20", "mom_12_1")
HOLD, TOP, START = 20, 20, "2021-03-01"      # first snapshot is 2021-01-29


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

    f = takas.features(s)
    f["date"] = pd.to_datetime(f["date"])
    # one cross-section per month, on the month's last snapshot day (as in takas_study.py)
    ym = f["date"].dt.year * 12 + f["date"].dt.month
    f = f[f["date"] == f.groupby(ym)["date"].transform("max")].reset_index(drop=True)
    # the two fund lines the source reports separately: pension funds (XEM) and investment funds (XYA)
    with takas.connect(s, readonly=True) as conn:
        lines = pd.read_sql_query("SELECT symbol, date, broker, lots FROM holding WHERE broker IN ('XEM', 'XYA')", conn)
    lines["date"] = pd.to_datetime(lines["date"])
    lines = lines.pivot_table(index=["symbol", "date"], columns="broker", values="lots", aggfunc="sum").reset_index()
    f = f.merge(lines, on=["symbol", "date"], how="left")
    f["pension"] = (f["XEM"] / f["lots_sum"]).fillna(0.0)
    f["investment"] = (f["XYA"] / f["lots_sum"]).fillna(0.0)
    wide = alpha.load_wide(s, date(2019, 6, 1), end)
    adj = alpha.adjust(wide)
    feats = alpha.build_features(wide, adj)
    uni = alpha.universe(wide, adj, top_n=200)
    sessions, symbols = adj["p"].index, adj["p"].columns
    look = lambda w: w.stack().rename("v")  # noqa: E731
    idx = pd.MultiIndex.from_frame(f[["date", "symbol"]])
    f["f20"] = look(alpha.forward_returns(adj, HOLD, lag=1)).reindex(idx).to_numpy()
    f["x_f20"] = f["f20"] - f.groupby("date")["f20"].transform("mean")
    for c in CONTROLS:
        f[c] = look(feats[c]).reindex(idx).to_numpy()
    sc = pd.read_parquet(out_dir / "scores.parquet", columns=["date", "symbol", "score_f20"])
    sc["date"] = pd.to_datetime(sc["date"])
    f = f.merge(sc.rename(columns={"score_f20": "model"}), on=["date", "symbol"], how="left")
    res: dict = {"from": str(f["date"].min().date()), "to": str(f["date"].max().date()), "stock_months": int(len(f))}

    # ---- 0. what is fund share correlated with?
    print("== fund share against the other characteristics (mean monthly rank correlation) ==")
    res["correlation"] = {}
    for c in ("foreign", "log_liq", "vol_60", "max_20", "mom_12_1", "model"):
        d = f.dropna(subset=["fund", c])
        rk = d.groupby("date")[["fund", c]].rank()
        rho = rk["fund"].groupby(d["date"]).corr(rk[c]).mean()
        res["correlation"][c] = float(rho)
        print(f"  {c:9} {rho:+.2f}")
    zero = f.groupby("date")["fund"].apply(lambda v: float((v <= 0).mean())).mean()
    res["zero_fund_share"] = float(zero)
    print(f"  stocks with no fund holder at all: {zero:.0%} of a typical month")

    # ---- 1. regressions with controls
    print("\n== 1. return of the next 20 sessions on ranks, month by month (slope = top minus bottom of the rank, %) ==")
    specs = [
        ("alone", "fund alone", ["fund"]),
        ("liquidity", "+ liquidity", ["fund", "log_liq"]),
        ("controls", "+ liquidity, volatility, lottery, momentum", ["fund", *CONTROLS]),
        ("controls_foreign", "+ foreign share", ["fund", "foreign", *CONTROLS]),
        ("controls_model", "+ price model (top 200 only)", ["fund", "model", *CONTROLS]),
        ("foreign_controls", "foreign share with the same controls", ["foreign", *CONTROLS]),
        ("lines", "investment funds and pension funds as two variables", ["investment", "pension", *CONTROLS]),
    ]
    res["regressions"] = []
    for key, label, xs in specs:
        c = fama_macbeth(f, "x_f20", xs)
        sm = summary(c)
        halves = {name: summary(c[(c.index.year >= lo) & (c.index.year <= hi)])[xs[0]]
                  for name, lo, hi in (("2021-2023", 2021, 2023), ("2024-2026", 2024, 2026))}
        res["regressions"].append({"key": key, "label": label, "variables": xs, "result": sm, "first_variable_by_period": halves})
        print(f"  {label}  ({sm['months']} months)")
        print("     " + "   ".join(f"{x} {sm[x]['coef'] * 100:+.2f} (t {sm[x]['t']:+.1f})" for x in xs))
        print("     " + xs[0] + ": " + ", ".join(f"{k} {v['coef'] * 100:+.2f} (t {v['t']:+.1f})" for k, v in halves.items()))

    # ---- 1b. size, free float and listing age (market value only exists in the original history file)
    print("\n== 1b. is it company size, free float or new listings? ==")
    res["size_and_age"] = []
    try:
        days = sorted(f["date"].dt.strftime("%Y-%m-%d").unique())
        with sqlite3.connect(f"file:{Path(s.market_sqlite_path).as_posix()}?mode=ro", uri=True, timeout=120) as conn:
            cap = pd.read_sql_query(
                "SELECT symbol, substr(date, 1, 10) AS date, market_cap_try AS mcap, market_cap_tl_halka_acik AS mcap_float FROM model_data "
                f"WHERE substr(date, 1, 10) IN ({','.join('?' * len(days))})", conn, params=days)
        cap["date"] = pd.to_datetime(cap["date"])
        for c in ("mcap", "mcap_float"):
            cap[c] = pd.to_numeric(cap[c], errors="coerce")
        g = f.merge(cap, on=["symbol", "date"], how="left")
        g["free_float"] = (g["mcap_float"] / g["mcap"]).where(lambda v: (v > 0) & (v <= 1.0))
        g["log_mcap"] = np.log(g["mcap"].where(g["mcap"] > 0))
        g["fund_of_float"] = (g["fund"] / g["free_float"]).clip(upper=1.0)        # funds' share of the shares that actually trade
        g["age"] = look(adj["p"].notna().cumsum()).reindex(pd.MultiIndex.from_frame(g[["date", "symbol"]])).to_numpy()
        checks = [
            ("size_float", "+ market value and free float", g, ["fund", "log_mcap", "free_float"], 40),
            ("size_float_controls", "+ market value, free float and the price controls", g, ["fund", "log_mcap", "free_float", *CONTROLS], 40),
            ("of_float", "fund share measured against the free float", g, ["fund_of_float", "log_mcap", *CONTROLS], 40),
            ("seasoned", "only stocks listed for 500 sessions or more", g[g["age"] >= 500], ["fund"], 40),
            ("young", "only stocks listed for under 500 sessions", g[g["age"] < 500], ["fund"], 20),
        ]
        for key, label, frame, xs, min_n in checks:
            sm = summary(fama_macbeth(frame, "x_f20", xs, min_n=min_n))
            res["size_and_age"].append({"key": key, "label": label, "variables": xs, "result": sm})
            print(f"  {label}  ({sm['months']} months)")
            print("     " + "   ".join(f"{x} {sm[x]['coef'] * 100:+.2f} (t {sm[x]['t']:+.1f})" for x in xs))
        res["young_share"] = float((g["age"] < 500).mean())
        print(f"  market value known for {g['mcap'].notna().mean():.0%} of the stock-months; {res['young_share']:.0%} are under 500 sessions old")
    except Exception as exc:  # noqa: BLE001 - the market-value columns are an extra of one data file
        print(f"  skipped: {exc!r}")

    # ---- 2. inside each liquidity third
    print("\n== 2. fund-share quintiles inside each liquidity third (20-session return, relative to the third's mean) ==")
    d = f.dropna(subset=["fund", "log_liq", "f20"]).copy()
    d["liq3"] = np.ceil(d.groupby("date")["log_liq"].rank(pct=True) * 3).clip(1, 3).astype(int)
    res["by_liquidity"] = []
    for k, name in ((1, "least traded third"), (2, "middle third"), (3, "most traded third")):
        part = d[d["liq3"] == k].copy()
        part["x_f20"] = part["f20"] - part.groupby("date")["f20"].transform("mean")
        ic = alpha.information_coefficient(part, "fund", "f20")
        qs = alpha.quantile_spread(part, "fund", "f20")
        res["by_liquidity"].append({"third": name, "ic": ic["ic"], "ic_t": ic["t"], "q5_minus_q1": qs["top_minus_bottom"],
                                    "spread_t": qs["t"], "buckets": qs["buckets"], "stocks": int(part.groupby("date").size().median())})
        print(f"  {name:19} IC {ic['ic']:+.3f} (t {ic['t']:+.1f})  Q5-Q1 {qs['top_minus_bottom'] * 100:+.2f}% (t {qs['t']:+.1f})  "
              f"buckets {[round(v * 100, 2) for v in qs['buckets']]}")

    # ---- 3. baskets
    piv = f.pivot(index="date", columns="symbol", values="fund")
    fund_w = piv.reindex(piv.index.union(sessions)).ffill(limit=25).reindex(index=sessions, columns=symbols)
    fund_u = fund_w.where(uni)
    score_w = alpha.to_wide(sc, "score_f20", sessions, symbols).where(uni)
    covered = float((fund_u.notna() & score_w.notna()).loc[START:].sum(axis=1).div(score_w.notna().loc[START:].sum(axis=1)).mean())
    fr = fund_u.rank(axis=1, pct=True)
    variants = [
        ("model", "model basket", score_w),
        ("drop_bottom_fifth", "model basket, bottom fifth by fund share left out", score_w.where(fr >= 0.2)),
        ("above_median", "model basket, fund share above the median only", score_w.where(fr >= 0.5)),
        ("blend", "blend: average of the model rank and the fund-share rank", (score_w.rank(axis=1, pct=True) + fr) / 2),
        ("fund_only", "fund share alone", fund_u.where(score_w.notna())),
    ]
    print(f"\n== 3. baskets of {TOP}, rebuilt every {HOLD} sessions, {START} .. {sessions[-1].date()} "
          f"(custody data covers {covered:.0%} of the universe) ==")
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

    fund_alone = [r for r in res["baskets"]["rows"] if r["key"] == "fund_only" and r["cost_bps"] == 15.0][0]
    print("  fund share alone, by year (basket / universe):",
          {y: f"{v['strategy']:+.0%} / {v['bench']:+.0%}" for y, v in fund_alone["by_year"].items()})

    # ---- 4. by the level itself and by the kind of fund: is "more fund ownership" always better?
    crash_from = pd.Timestamp("2026-08-01")          # month-ends whose following 20 sessions fall in the autumn 2026 sell-off
    tt = lambda v: float(v.mean() / v.std(ddof=1) * np.sqrt(len(v))) if len(v) > 2 else float("nan")  # noqa: E731

    def by_band(col: str, edges: list[float], names: list[str], title: str) -> list[dict]:
        d = f.dropna(subset=[col, "x_f20"]).copy()
        d["band"] = pd.cut(d[col], edges, labels=names)
        late = d["date"] >= crash_from
        print(f"\n== 4. by {title}: next 20 sessions relative to the month's average; share of stock-months that lost over 30% ==")
        print(f"  {'share':9} {'stock-months':>12} | {'all: mean':>9} {'t':>5} {'lost':>6} | {'before Aug 2026: mean':>21} {'t':>5} {'lost':>6} | {'from Aug 2026: mean':>19} {'lost':>6}")
        rows = []
        for i, name in enumerate(names):
            part = d[d["band"] == name]
            pre, post = part[~late[part.index]], part[late[part.index]]
            per, per_pre = part.groupby("date")["x_f20"].mean(), pre.groupby("date")["x_f20"].mean()
            lost = lambda p: float((p["f20"] < -0.30).mean()) if len(p) else None  # noqa: E731
            row = {"band": name, "upper": None if i == len(names) - 1 else edges[i + 1], "stock_months": int(len(part)),
                   "mean": float(per.mean()), "t": tt(per), "median": float(part["x_f20"].median()), "lost_30": lost(part),
                   "mean_before": float(per_pre.mean()), "t_before": tt(per_pre), "lost_30_before": lost(pre),
                   "mean_crash": float(post["x_f20"].mean()) if len(post) else None, "lost_30_crash": lost(post), "n_crash": int(len(post))}
            rows.append(row)
            tail = f"{row['mean_crash'] * 100:+18.1f}% {row['lost_30_crash']:6.1%}" if len(post) else ""
            print(f"  {name:9} {len(part):12,} | {row['mean'] * 100:+8.2f}% {row['t']:+5.1f} {row['lost_30']:6.1%} | "
                  f"{row['mean_before'] * 100:+20.2f}% {row['t_before']:+5.1f} {row['lost_30_before']:6.1%} | {tail}")
        return rows

    seven = ([-1.0, 0.0, 0.01, 0.03, 0.07, 0.15, 0.30, 1.0], ["none", "0-1%", "1-3%", "3-7%", "7-15%", "15-30%", "over 30%"])
    res["by_level"] = by_band("fund", *seven, "fund share of custody (pension + investment funds)")
    res["by_investment"] = by_band("investment", *seven, "investment-fund share (XYA)")
    res["by_pension"] = by_band("pension", [-1.0, 0.0, 0.005, 0.02, 0.05, 1.0], ["none", "0-0.5%", "0.5-2%", "2-5%", "over 5%"],
                                "pension-fund share (XEM)")

    (out_dir / "takas_overlay.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {out_dir / 'takas_overlay.json'}")
    if a.save:
        from finsent import mysql_sink
        with mysql_sink.connect(s) as conn, conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)",
                        ("takas_overlay", json.dumps(res, ensure_ascii=False, default=float)))
        print("saved to research_results['takas_overlay']")


if __name__ == "__main__":
    main()
