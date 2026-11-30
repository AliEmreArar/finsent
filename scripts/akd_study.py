"""Does the broker distribution (AKD) say anything about next month's returns?

"Who has been buying" is the most watched table among retail traders in Istanbul; the usual
reading is that a stock a few members are collecting is about to move. This puts that reading,
and eleven others, to the test.

Each finished calendar month of member-by-member dealings (finsent akd-months: a month as one sum
per member) is turned into twelve measures. The list and the definitions (finsent.akd.month_features)
were fixed and committed before any result was seen. Each is tested against the return of the
following week and month - measured, as everywhere in this project, from the close of the
session *after* the month's last one (a session's table is public that evening).

Universe: the 300 most traded stocks as of each month end (no survivorship bias). A stock that had
a split or a bonus issue in a month is left out of that month: its lots before and after are not
the same thing. The price data cannot say when that happened (its history is adjusted for it), so
the custody store does: the lots in custody at the two month-ends differ by more than a tenth.

    python scripts/akd_study.py [--out data/research/edge] [--end 2026-11-27] [--save]
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import akd, alpha, takas
from finsent.config import get_settings

# (signal, what it measures): fixed in advance; all twelve are reported, whatever they show
SIGNALS = [
    ("top5_buy", "net buying of the five largest net buyers, share of the month's volume"),
    ("top1_buy", "net buying of the largest net buyer, share of the volume"),
    ("top5_sell", "net selling of the five largest net sellers, share of the volume"),
    ("turn_between", "lots that ended the month with another member, share of the volume"),
    ("breadth", "net buyers minus net sellers, counting members"),
    ("buy_hhi", "concentration of the net buying (HHI)"),
    ("conc_gap", "the top five's share of net buying minus the top five's share of net selling"),
    ("bofa", "Bank of America's net, share of the volume"),
    ("foreign", "net of the foreign-owned members, share of the volume"),
    ("retail", "net of the retail-app broker (Midas), share of the volume"),
    ("persist", "what this month's five largest net buyers did the month before"),
    ("buy_price_gap", "the largest net buyers' buying price against the month's average price"),
]
UNIVERSE = 300
UNIT_CHANGE = 0.10                    # lots in custody up or down by more than this over a month: a split or a bonus issue
CONTROLS = ("ret_1m", "liq")          # the month's own return and the stock's liquidity
SPLIT = "2024-01-01"                  # the period's two halves: 2021-2023 and 2024-2026


def unit_changes(settings) -> pd.Series:
    """(month, stock) -> how much the lots in custody changed between the month before's last
    session and this month's. A split or a bonus issue multiplies them; so does a large placement.
    Month-ends without a snapshot the month before are not in it (nothing is known about them)."""
    with takas.connect(settings, readonly=True) as conn:
        snap = pd.read_sql_query("SELECT symbol, date, lots FROM snapshot", conn)
    snap["month"] = snap["date"].str[:7]
    ends = snap[snap["date"] == snap.groupby("month")["date"].transform("max")].copy()      # the month's last snapshot day
    ends["ym"] = ends["month"].str[:4].astype(int) * 12 + ends["month"].str[5:7].astype(int)
    before = ends.set_index(["symbol", "ym"])["lots"].reindex(pd.MultiIndex.from_arrays([ends["symbol"], ends["ym"] - 1])).to_numpy()
    ends["change"] = ends["lots"].to_numpy() / before - 1
    return ends.dropna(subset=["change"]).set_index(["month", "symbol"])["change"]


def build(settings, wide: dict, adj: dict) -> tuple[pd.DataFrame, dict, pd.DataFrame]:
    """One row per (month, stock) of the universe: the measures, the controls, the returns that followed."""
    flows = akd.month_flows(settings)
    f = akd.month_features(flows)
    info = {"months_stored": int(flows["month"].nunique()), "stock_months_stored": int(len(f))}
    sessions = wide["close"].index
    month_of = pd.Series(sessions.strftime("%Y-%m"), index=sessions)
    last = pd.Series(sessions, index=month_of.to_numpy()).groupby(level=0).max()      # each month's last session
    f["date"] = f["month"].map(last)
    f = f.dropna(subset=["date"])
    idx = pd.MultiIndex.from_frame(f[["date", "symbol"]])
    look = lambda w: w.stack().reindex(idx).to_numpy()  # noqa: E731
    liq = wide["volume_try"].rolling(60, min_periods=20).median()
    f["liq"] = look(liq)
    f["liq_rank"] = look(liq.rank(axis=1, ascending=False, method="first"))
    ends = adj["p"].loc[last.to_numpy()]
    f["ret_1m"] = look(ends / ends.shift(1) - 1)
    change = unit_changes(settings).reindex(pd.MultiIndex.from_frame(f[["month", "symbol"]])).to_numpy()
    f["split"] = np.abs(np.nan_to_num(change, nan=0.0)) > UNIT_CHANGE                # a split or bonus issue in the month
    f["custody_known"] = ~np.isnan(change)
    for name, h in (("f5", 5), ("f20", 20)):
        f[name] = look(alpha.forward_returns(adj, h, lag=1))
    f = f[f["liq_rank"] <= UNIVERSE]
    info["stock_months_universe"] = int(len(f))
    # the universe comes from the price data; the four renamed stocks are joined under one code (akd.rename_prices)
    info["universe_coverage"] = float(len(f) / (UNIVERSE * max(f["date"].nunique(), 1)))
    info["left_out_for_a_split"] = int(f["split"].sum())
    info["no_custody_month_before"] = int((~f["custody_known"]).sum())           # kept: nothing says their lots changed
    f = f[~f["split"]].copy()
    for name in ("f5", "f20"):
        f["x_" + name] = f[name] - f.groupby("date")[name].transform("mean")
    return f, info, flows


def member_following(flows: pd.DataFrame, f: pd.DataFrame, min_stocks: int = 20, min_months: int = 24) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Walk-forward: have some members' net positions been followed by returns, and does that carry on?

    Every month and member: the rank correlation, across the universe stocks it traded, between
    its net position (share of the stock's volume) and the stock's excess return over the next 20
    sessions. A member's *record* at the end of month t is the t value of those monthly
    correlations up to month t-2 (the last one whose 20 sessions were over by then), once it has
    ``min_months`` of them. The measure for a stock is the members' net positions in it that
    month, each weighted by its record (clipped to +-3). Nothing in a month's measure knows what
    happened after it, and there is nothing to tune: one definition, one test.

    Returns (month, symbol, member_following) and the records as of the last month."""
    u = f[["month", "symbol", "vol", "x_f20"]]
    x = flows.merge(u, on=["month", "symbol"], how="inner")
    x["x"] = (x["buy_lots"] - x["sell_lots"]) / x["vol"]
    x = x[x["x"] != 0]

    def monthly_ic(g: pd.DataFrame) -> float:
        g = g.dropna(subset=["x_f20"])
        return float(g["x"].rank().corr(g["x_f20"].rank())) if len(g) >= min_stocks else np.nan

    months = sorted(f["month"].unique())
    ics = x.groupby(["month", "broker"])[["x", "x_f20"]].apply(monthly_ic).unstack("broker").reindex(months)
    rows, record = [], pd.DataFrame()
    for i, month in enumerate(months):
        past = ics.iloc[: max(i - 1, 0)]                               # months up to t-2
        n = past.notna().sum()
        t = past.mean() / past.std(ddof=1) * np.sqrt(n)
        w = t.clip(-3, 3).where(n >= min_months).dropna()
        if len(w) < 10:
            continue
        g = x[(x["month"] == month) & x["broker"].isin(w.index)]
        score = (g["x"] * g["broker"].map(w)).groupby(g["symbol"]).sum()
        rows.append(pd.DataFrame({"month": month, "symbol": score.index, "member_following": score.to_numpy()}))
        record = pd.DataFrame({"t": t[w.index], "months": n[w.index], "mean_ic": past.mean()[w.index]})
    out = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["month", "symbol", "member_following"])
    return out, record


def daily_pilot(settings, wide: dict, adj: dict, min_sessions: int = 40) -> dict | None:
    """The same measures on single sessions (finsent akd-update stores every finished one), against
    the next session and the next five - from the close of the session after the table's day, as
    above. A pilot: the store holds a few months of sessions, all from one stretch of the market.
    What stands out here is a reason to fetch more history and test there, not a result."""
    flows = akd.day_flows(settings)
    if flows["month"].nunique() < min_sessions:
        return None
    f = akd.month_features(flows)
    f["date"] = pd.to_datetime(f["month"])
    idx = pd.MultiIndex.from_frame(f[["date", "symbol"]])
    look = lambda w: w.stack().reindex(idx).to_numpy()  # noqa: E731
    liq = wide["volume_try"].rolling(60, min_periods=20).median()
    f["liq_rank"] = look(liq.rank(axis=1, ascending=False, method="first"))
    for name, h in (("f1", 1), ("f5", 5)):
        f[name] = look(alpha.forward_returns(adj, h, lag=1))
    f = f[f["liq_rank"] <= UNIVERSE].copy()
    for name in ("f1", "f5"):
        f["x_" + name] = f[name] - f.groupby("date")[name].transform("mean")
    days = f.groupby("date")["symbol"].size()
    out = {"sessions": int(len(days)), "from": str(days.index.min().date()), "to": str(days.index.max().date()),
           "stock_days": int(len(f)), "signals": []}
    print(f"\n== a pilot on single sessions: {len(days)} sessions {out['from']}..{out['to']}, {len(f):,} stock-days ==")
    print(f"{'signal':14} | {'IC next day':>11} {'t':>5} {'days':>5} | {'Q5-Q1 1d':>9} {'t':>5} | {'IC 5d':>7} {'t':>5} {'n':>3}  (5d: every fifth session)")
    for sig, label in SIGNALS:
        ic1, qs1 = alpha.information_coefficient(f, sig, "f1"), alpha.quantile_spread(f, sig, "f1")
        ic5 = alpha.information_coefficient(f, sig, "f5", step=5)
        row = {"signal": sig, "label": label,
               "f1": {"ic": ic1.get("ic"), "t": ic1.get("t"), "n": ic1.get("n_days"), "positive_share": ic1.get("positive_share"),
                      "q5_minus_q1": qs1["top_minus_bottom"], "spread_t": qs1["t"], "buckets": qs1["buckets"]},
               "f5": {"ic": ic5.get("ic"), "t": ic5.get("t"), "n": ic5.get("n_days")}}
        out["signals"].append(row)
        if None not in (ic1.get("ic"), ic1.get("t"), qs1["t"], ic5.get("ic"), ic5.get("t")):
            print(f"{sig:14} | {ic1['ic']:+11.4f} {ic1['t']:+5.1f} {ic1['n_days']:5d} | {qs1['top_minus_bottom'] * 100:+8.3f}% {qs1['t']:+5.1f} | "
                  f"{ic5['ic']:+.4f} {ic5['t']:+5.1f} {ic5['n_days']:3d}")
    return out


def fama_macbeth(m: pd.DataFrame, cols: list[str], target: str = "x_f20", min_stocks: int = 40) -> dict | None:
    """Month by month: the target on the ranks of ``cols`` (each from -0.5 to +0.5), then the mean
    and t of the monthly coefficients. A coefficient is the return gap between the top and the bottom."""
    coefs = []
    for _, g in m.dropna(subset=[*cols, target]).groupby("date"):
        if len(g) < min_stocks:
            continue
        X = np.column_stack([np.ones(len(g))] + [g[c].rank(pct=True) - 0.5 for c in cols])
        if np.linalg.matrix_rank(X) < X.shape[1]:        # a measure that is the same for every stock that month
            continue
        beta, *_ = np.linalg.lstsq(X, g[target].to_numpy(), rcond=None)
        coefs.append(beta[1:])
    if len(coefs) < 12:
        return None
    c = np.array(coefs)
    t = c.mean(axis=0) / c.std(axis=0, ddof=1) * np.sqrt(len(c))
    return {"months": int(len(c)), **{col: {"coef": float(c[:, i].mean()), "t": float(t[i])} for i, col in enumerate(cols)}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--end", default=None)
    ap.add_argument("--save", action="store_true", help="also store the result in the serving DB for the AKD page")
    a = ap.parse_args()
    s = get_settings()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = akd.rename_prices(alpha.load_wide(s, date(2020, 6, 1), end))      # a renamed stock is one series
    adj = alpha.adjust(wide)
    f, info, flows = build(s, wide, adj)
    months = f.groupby("date")["symbol"].size()
    print(f"stored: {info['months_stored']} months, {info['stock_months_stored']:,} stock-months; in the universe {info['stock_months_universe']:,} "
          f"({info['universe_coverage']:.1%} of it), {info['left_out_for_a_split']} left out for a split or bonus issue "
          f"({info['no_custody_month_before']} without a custody snapshot the month before, kept)")
    print(f"tested: {len(f):,} stock-months, {len(months)} month-ends {months.index.min().date()}..{months.index.max().date()}, "
          f"median {int(months.median())} stocks per month")
    res: dict = {**info, "stock_months": int(len(f)), "month_ends": int(len(months)), "from": str(months.index.min().date()),
                 "to": str(months.index.max().date()), "universe": UNIVERSE, "prices_to": str(end), "signals": []}

    print(f"\n{'signal':14} | {'IC 5d':>7} {'t':>5} | {'IC 20d':>7} {'t':>5} {'yrs':>5} | {'Q5-Q1 20d':>9} {'t':>5} | {'top quintile vs all, 20d':>10} {'t':>5}")
    for sig, label in SIGNALS:
        row = {"signal": sig, "label": label, "coverage": float(f[sig].notna().mean())}
        for tgt in ("f5", "f20"):
            ic = alpha.information_coefficient(f, sig, tgt)
            qs = alpha.quantile_spread(f, sig, tgt)
            yrs = list(ic.get("by_year", {}).values())
            row[tgt] = {"ic": ic.get("ic"), "t": ic.get("t"), "n": ic.get("n_days"), "by_year": ic.get("by_year"),
                        "years_same_sign": f"{sum(1 for v in yrs if np.sign(v) == np.sign(ic.get('ic') or 0))}/{len(yrs)}",
                        "q5_minus_q1": qs["top_minus_bottom"], "spread_t": qs["t"], "top_excess": qs["top_excess"],
                        "top_t": qs["top_t"], "buckets": qs["buckets"]}
        # the same test on the two halves of the period and on the more and the less traded half of the universe
        split_day = pd.Timestamp(SPLIT)
        for name, part in (("first_half", f[f["date"] < split_day]), ("second_half", f[f["date"] >= split_day]),
                           ("most_traded", f[f["liq_rank"] <= UNIVERSE // 2]), ("less_traded", f[f["liq_rank"] > UNIVERSE // 2])):
            ic = alpha.information_coefficient(part, sig, "f20")
            row[name] = {"ic": ic.get("ic"), "t": ic.get("t"), "n": ic.get("n_days")}
        res["signals"].append(row)
        r5, r20 = row["f5"], row["f20"]
        if None in (r5["ic"], r5["t"], r20["ic"], r20["t"], r20["spread_t"]):      # too few months for this measure
            print(f"{sig:14} | too few months")
            continue
        print(f"{sig:14} | {r5['ic']:+.4f} {r5['t']:+5.1f} | {r20['ic']:+.4f} {r20['t']:+5.1f} {r20['years_same_sign']:>5} | "
              f"{r20['q5_minus_q1'] * 100:+8.2f}% {r20['spread_t']:+5.1f} | {r20['top_excess'] * 100:+9.2f}% {r20['top_t']:+5.1f}")

    print(f"\n{'signal':14} | {'2021-23':>8} {'t':>5} | {'2024-26':>8} {'t':>5} | {'top 150':>8} {'t':>5} | {'the rest':>8} {'t':>5}   (IC 20d)")
    for row in res["signals"]:
        parts = [row[k] for k in ("first_half", "second_half", "most_traded", "less_traded")]
        if any(p["ic"] is None or p["t"] is None for p in parts):
            continue
        print(f"{row['signal']:14} | " + " | ".join(f"{p['ic']:+8.4f} {p['t']:+5.1f}" for p in parts))

    # ---- is it the month's own return, or the stock's liquidity, in another form?
    print(f"\n== next to the month's own return and liquidity ({', '.join(CONTROLS)}) ==")
    res["with_controls"] = []
    for sig, _ in SIGNALS:
        fm = fama_macbeth(f, [sig, *CONTROLS])
        if fm is None:
            continue
        res["with_controls"].append({"signal": sig, "months": fm["months"], "coef": fm[sig]["coef"], "t": fm[sig]["t"],
                                     "ret_1m_coef": fm["ret_1m"]["coef"], "ret_1m_t": fm["ret_1m"]["t"]})
        print(f"{sig:14} {fm[sig]['coef'] * 100:+.2f}% (t {fm[sig]['t']:+.1f})   month's return {fm['ret_1m']['coef'] * 100:+.2f}% (t {fm['ret_1m']['t']:+.1f})   months {fm['months']}")

    # ---- the thirteenth test: following the members whose net buying has been followed by returns (walk-forward)
    mf, record = member_following(flows, f)
    f = f.merge(mf, on=["month", "symbol"], how="left")
    if f["member_following"].notna().any():
        sig = "member_following"
        tested = f.dropna(subset=[sig])
        row = {"signal": sig, "label": "net positions of the members, each weighted by its record so far (walk-forward)",
               "months": int(tested["date"].nunique()), "from": str(tested["date"].min().date()), "to": str(tested["date"].max().date()),
               "members_with_a_record": int(len(record))}
        for tgt in ("f5", "f20"):
            ic = alpha.information_coefficient(f, sig, tgt)
            qs = alpha.quantile_spread(f, sig, tgt)
            yrs = list(ic.get("by_year", {}).values())
            row[tgt] = {"ic": ic.get("ic"), "t": ic.get("t"), "n": ic.get("n_days"), "by_year": ic.get("by_year"),
                        "years_same_sign": f"{sum(1 for v in yrs if np.sign(v) == np.sign(ic.get('ic') or 0))}/{len(yrs)}",
                        "q5_minus_q1": qs["top_minus_bottom"], "spread_t": qs["t"], "top_excess": qs["top_excess"],
                        "top_t": qs["top_t"], "buckets": qs["buckets"]}
        fm = fama_macbeth(f, [sig, *CONTROLS])
        row["with_controls"] = None if fm is None else {"months": fm["months"], "coef": fm[sig]["coef"], "t": fm[sig]["t"]}
        rec = record.sort_values("t")
        row["records"] = [{"member": b, "t": float(r["t"]), "months": int(r["months"]), "mean_ic": float(r["mean_ic"])} for b, r in rec.iterrows()]
        res["member_following"] = row
        r20 = row["f20"]
        print(f"\n== following the members by their record (walk-forward, {row['months']} months {row['from']}..{row['to']}, {len(record)} members) ==")
        if None not in (r20["ic"], r20["t"], r20["spread_t"]):
            print(f"IC 5d {row['f5']['ic']:+.4f} (t {row['f5']['t']:+.1f})   IC 20d {r20['ic']:+.4f} (t {r20['t']:+.1f}, years {r20['years_same_sign']})   "
                  f"Q5-Q1 {r20['q5_minus_q1'] * 100:+.2f}% (t {r20['spread_t']:+.1f})"
                  + ("" if fm is None else f"   with controls {fm[sig]['coef'] * 100:+.2f}% (t {fm[sig]['t']:+.1f})"))
            print("records, lowest and highest t: " + ", ".join(f"{b} {r['t']:+.1f}" for b, r in pd.concat([rec.head(5), rec.tail(5)]).iterrows()))

    # ---- does it add anything to the price model? (the model scores the 200 most traded stocks)
    scores = out_dir / "scores.parquet"
    if scores.exists():
        sc = pd.read_parquet(scores)
        sc["date"] = pd.to_datetime(sc["date"])
        m = f.merge(sc[["date", "symbol", "score_f20"]], on=["date", "symbol"], how="inner").dropna(subset=["score_f20", "x_f20"])
        print(f"\n== next to the price model ({len(m):,} stock-months with a model score) ==")
        res["with_model"] = []
        for sig in [x for x, _ in SIGNALS] + (["member_following"] if "member_following" in res else []):
            fm = fama_macbeth(m, ["score_f20", sig])
            if fm is None:
                continue
            res["with_model"].append({"signal": sig, "months": fm["months"], "model_coef": fm["score_f20"]["coef"], "model_t": fm["score_f20"]["t"],
                                      "akd_coef": fm[sig]["coef"], "akd_t": fm[sig]["t"]})
            print(f"{sig:14} model {fm['score_f20']['coef'] * 100:+.2f}% (t {fm['score_f20']['t']:+.1f})   akd {fm[sig]['coef'] * 100:+.2f}% (t {fm[sig]['t']:+.1f})   months {fm['months']}")
    pilot = daily_pilot(s, wide, adj)
    if pilot:
        res["daily_pilot"] = pilot
    (out_dir / "akd_study.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {out_dir / 'akd_study.json'}")
    if a.save:      # shown on the AKD page (GET /api/akd-study)
        from finsent import mysql_sink
        with mysql_sink.connect(s) as conn, conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)",
                        ("akd_study", json.dumps(res, ensure_ascii=False, default=float)))
        print("saved to research_results['akd_study']")


if __name__ == "__main__":
    main()
