"""Do custody (takas) changes say anything about next month's returns?

Month-end snapshots of who holds each stock (finsent takas-backfill) are turned into a handful
of signals fixed in advance, and each is tested against the return of the following week and
month - measured, as everywhere in this project, from the close of the session *after* the
snapshot date (the file of day D is public before the session of D+1 opens).

Changes are computed between consecutive month-end *shares* of the lots in custody, so a bonus
issue (which raises everyone's lots in the same proportion) does not look like buying.

    python scripts/takas_study.py [--out data/research/edge]
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha, takas
from finsent.config import get_settings

# (signal, what it measures)
SIGNALS = [
    ("d_foreign_1m", "foreign custody share, 1-month change"),
    ("d_foreign_3m", "foreign custody share, 3-month change"),
    ("foreign", "foreign custody share, level"),
    ("d_fund_1m", "fund (pension + mutual) share, 1-month change"),
    ("fund", "fund share, level"),
    ("d_inst_1m", "foreign + fund share, 1-month change"),
    ("d_top5_1m", "share of the five largest holders, 1-month change"),
    ("d_hhi_1m", "concentration (HHI), 1-month change"),
    ("hhi", "concentration (HHI), level"),
    ("breadth_1m", "share of brokers that added over the month (buyers - sellers)"),
    ("d_mlb_1m", "Bank of America share, 1-month change"),
    ("d_retail_1m", "retail-app broker (Midas) share, 1-month change"),
]


def build(settings) -> pd.DataFrame:
    f = takas.features(settings)
    f["date"] = pd.to_datetime(f["date"])
    with takas.connect(settings, readonly=True) as conn:
        named = pd.read_sql_query("SELECT symbol, date, broker, lots FROM holding WHERE broker IN ('MLB', 'MDS')", conn)
    named["date"] = pd.to_datetime(named["date"])
    named = named.pivot_table(index=["symbol", "date"], columns="broker", values="lots", aggfunc="sum").reset_index()
    f = f.merge(named, on=["symbol", "date"], how="left")
    for code in ("MLB", "MDS"):
        f[code.lower()] = (f.get(code, 0.0) / f["lots_sum"]).fillna(0.0)
    f["inst"] = f["foreign"] + f["fund"]
    f["breadth_1m"] = (f["buyers_m1"] - f["sellers_m1"]) / (f["buyers_m1"] + f["sellers_m1"]).replace(0, np.nan)
    # month key: one cross-section per month, taken on the month's last snapshot day (the store also
    # collects daily snapshots from late 2026 on); each is compared with the one / three months before
    f["ym"] = f["date"].dt.year * 12 + f["date"].dt.month
    f = f[f["date"] == f.groupby("ym")["date"].transform("max")]
    f = f.sort_values(["symbol", "ym"]).drop_duplicates(["symbol", "ym"], keep="last")
    key = f.set_index(["symbol", "ym"])
    def prev(col: str, k: int) -> np.ndarray:
        idx = pd.MultiIndex.from_arrays([f["symbol"], f["ym"] - k])
        return key[col].reindex(idx).to_numpy()
    for col, name in (("foreign", "d_foreign"), ("fund", "d_fund"), ("inst", "d_inst"), ("top5", "d_top5"),
                      ("hhi", "d_hhi"), ("mlb", "d_mlb"), ("mds", "d_retail")):
        f[name + "_1m"] = f[col] - prev(col, 1)
        if name == "d_foreign":
            f[name + "_3m"] = f[col] - prev(col, 3)
    # a capital change makes the source's own lot deltas (used by breadth) meaningless that month
    tot_prev = prev("lots_sum", 1)
    changed = (f["lots_sum"] / tot_prev - 1).abs() > 0.03
    f.loc[changed | np.isnan(tot_prev), "breadth_1m"] = np.nan
    return f


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--end", default=None)
    ap.add_argument("--save", action="store_true", help="also store the result in the serving DB for the Takas page")
    a = ap.parse_args()
    s = get_settings()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    f = build(s)
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = alpha.load_wide(s, date(2019, 6, 1), end)
    adj = alpha.adjust(wide)
    look = lambda w, name: w.stack().rename(name)  # noqa: E731
    idx = pd.MultiIndex.from_frame(f[["date", "symbol"]])
    for name, h in (("f5", 5), ("f20", 20)):
        f[name] = look(alpha.forward_returns(adj, h, lag=1), name).reindex(idx).to_numpy()
        f["x_" + name] = f[name] - f.groupby("date")[name].transform("mean")
    months = f.groupby("date")["symbol"].size()
    print(f"snapshots: {len(f):,} stock-months, {len(months)} month-ends {months.index.min().date()}..{months.index.max().date()}, "
          f"median {int(months.median())} stocks per month")
    res: dict = {"stock_months": int(len(f)), "month_ends": int(len(months)), "from": str(months.index.min().date()),
                 "to": str(months.index.max().date()), "signals": []}

    print(f"\n{'signal':14} | {'IC 5d':>7} {'t':>5} | {'IC 20d':>7} {'t':>5} {'yrs':>5} | {'Q5-Q1 20d':>9} {'t':>5} | {'top quintile vs all, 20d':>10} {'t':>5}")
    for sig, label in SIGNALS:
        row = {"signal": sig, "label": label}
        for tgt in ("f5", "f20"):
            ic = alpha.information_coefficient(f, sig, tgt)
            qs = alpha.quantile_spread(f, sig, tgt)
            yrs = list(ic.get("by_year", {}).values())
            row[tgt] = {"ic": ic.get("ic"), "t": ic.get("t"), "n": ic.get("n_days"), "by_year": ic.get("by_year"),
                        "years_same_sign": f"{sum(1 for v in yrs if np.sign(v) == np.sign(ic.get('ic') or 0))}/{len(yrs)}",
                        "q5_minus_q1": qs["top_minus_bottom"], "spread_t": qs["t"], "top_excess": qs["top_excess"],
                        "top_t": qs["top_t"], "buckets": qs["buckets"]}
        res["signals"].append(row)
        r5, r20 = row["f5"], row["f20"]
        print(f"{sig:14} | {r5['ic']:+.4f} {r5['t']:+5.1f} | {r20['ic']:+.4f} {r20['t']:+5.1f} {r20['years_same_sign']:>5} | "
              f"{r20['q5_minus_q1'] * 100:+8.2f}% {r20['spread_t']:+5.1f} | {r20['top_excess'] * 100:+9.2f}% {r20['top_t']:+5.1f}")

    # ---- does it add anything to the price model? (Fama-MacBeth on ranks, per month)
    scores = out_dir / "scores.parquet"
    if scores.exists():
        sc = pd.read_parquet(scores)
        sc["date"] = pd.to_datetime(sc["date"])
        m = f.merge(sc[["date", "symbol", "score_f20"]], on=["date", "symbol"], how="inner").dropna(subset=["score_f20", "x_f20"])
        print(f"\n== next to the price model ({len(m):,} stock-months with a model score) ==")
        res["with_model"] = []
        for sig, _ in SIGNALS:
            coefs = []
            for _, g in m.dropna(subset=[sig]).groupby("date"):
                if len(g) < 40:
                    continue
                X = np.column_stack([np.ones(len(g)), g["score_f20"].rank(pct=True) - 0.5, g[sig].rank(pct=True) - 0.5])
                beta, *_ = np.linalg.lstsq(X, g["x_f20"].to_numpy(), rcond=None)
                coefs.append(beta[1:])
            if len(coefs) < 12:
                continue
            c = np.array(coefs)
            t = c.mean(axis=0) / c.std(axis=0, ddof=1) * np.sqrt(len(c))
            res["with_model"].append({"signal": sig, "model_coef": float(c[:, 0].mean()), "model_t": float(t[0]),
                                      "takas_coef": float(c[:, 1].mean()), "takas_t": float(t[1]), "months": int(len(c))})
            print(f"{sig:14} model {c[:, 0].mean() * 100:+.2f}% (t {t[0]:+.1f})   takas {c[:, 1].mean() * 100:+.2f}% (t {t[1]:+.1f})   months {len(c)}")
    (out_dir / "takas_study.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {out_dir / 'takas_study.json'}")
    if a.save:      # shown on the Takas page (GET /api/takas-study)
        from finsent import mysql_sink
        with mysql_sink.connect(s) as conn, conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)",
                        ("takas_study", json.dumps(res, ensure_ascii=False, default=float)))
        print("saved to research_results['takas_study']")


if __name__ == "__main__":
    main()
