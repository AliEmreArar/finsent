"""Is every stored fund report dated the day its prices are of?   python scripts/fund_date_check.py

For each report with three or more priced BIST lines: the share of lines whose unit value is the
market's close (within 0.5 %) on the report's day, and on each session of the weeks around it.
Prints the reports that fit another day clearly better, the reports that fit no day, and the
stocks whose report price is a multiple of today's adjusted close (a bonus issue or split since).
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from finsent import alpha, funds
from finsent.config import get_settings

s = get_settings()
close = alpha.load_wide(s, date.today() - timedelta(days=400), date.today())["close"].astype("float64").ffill(limit=5)
with funds.connect(s, readonly=True) as conn:
    h = pd.read_sql_query("""SELECT h.code, h.period, r.period_end, r.period_kind, r.idx, h.symbol, h.nominal, h.value FROM holding h
                               JOIN report r ON r.code = h.code AND r.period = h.period WHERE h.kind = 'tr' AND h.nominal >= 1 AND h.value > 0""", conn)
    disc = pd.read_sql_query("SELECT idx, kind AS listed, period_no, substr(published_at,1,10) AS published FROM disclosure", conn).set_index("idx")
h["unit"] = h["value"] / h["nominal"]
h = h[h["symbol"].isin(close.columns)]
sessions = close.index
rows = []
for (code, period, end, kind, idx), g in h.groupby(["code", "period", "period_end", "period_kind", "idx"]):
    if len(g) < 3:
        continue
    units = g.groupby("symbol")["unit"].first()
    at = sessions.searchsorted(pd.Timestamp(end), side="right") - 1            # the last session up to the report's day
    if at < 0:
        continue
    window = close.iloc[max(0, at - 12):at + 13][units.index]
    ratio = units / window                                                      # sessions x symbols
    ok = (ratio.sub(1).abs() <= 0.005)
    seen = window.notna().sum(axis=1).clip(lower=1)
    fit = ok.sum(axis=1) / seen
    own = float(fit.loc[sessions[at]])
    best_day = fit.idxmax()
    rows.append({"code": code, "period": period, "end": end, "kind": kind, "idx": idx, "n": len(units), "own": round(own, 2),
                 "best": str(best_day.date()), "best_fit": round(float(fit.max()), 2)})
r = pd.DataFrame(rows).join(disc, on="idx")
print(len(r), "reports with three or more priced lines; share of lines at the close of the report's own day:",
      r["own"].quantile([0.01, 0.05, 0.25, 0.5]).round(2).to_dict())
moved = r[(r["best_fit"] - r["own"] >= 0.2) & (r["best_fit"] >= 0.6)]
print(len(moved), "reports whose prices fit ANOTHER day clearly better:")
if len(moved):
    print(moved.sort_values(["end", "code"]).to_string(index=False))
nowhere = r[(r["best_fit"] < 0.6)]
print(len(nowhere), "reports whose prices fit no day (within 12 sessions) for 60 % of the lines:")
if len(nowhere):
    print(nowhere.sort_values(["end", "code"]).head(40).to_string(index=False))
print("by listing kind and period kind:", r.groupby(["listed", "kind"]).size().to_dict())

# capital actions since: report price over today's adjusted close
ends = pd.to_datetime(h["period_end"])
pos = sessions.searchsorted(ends.values, side="right") - 1
col = close.columns.get_indexer(h["symbol"])
h["close"] = close.to_numpy()[np.clip(pos, 0, None), col]
h["ratio"] = h["unit"] / h["close"]
priced = h.dropna(subset=["ratio"])
off = priced[(priced["ratio"] - 1).abs() > funds.SPLIT_GAP]
allh = priced.groupby(["symbol", "period_end"]).size().rename("holders")
t = off.groupby(["symbol", "period_end"])["ratio"].agg(["median", "min", "max", "count"]).round(3).join(allh)
t = t[t["count"] >= 0.6 * t["holders"]]                                          # most holders agree: a capital action, not a misread line
print(len(off), "lines more than 10 % from the adjusted close;", t.index.get_level_values(0).nunique(), "stocks where most holders' lines agree on it:")
print(t.sort_values("median", ascending=False).to_string())
stray = off.groupby(["symbol", "period_end"]).size().rename("n").to_frame().join(allh)
stray = stray[stray["n"] < 0.6 * stray["holders"]]
print(len(stray), "stock-days where only some holders' lines are off (a wrong day, or a misread line):")
print(off.merge(stray.reset_index()[["symbol", "period_end"]], on=["symbol", "period_end"])[["code", "period_end", "symbol", "unit", "close", "ratio"]].round(4).head(40).to_string(index=False))

# weekly-listed reports: the day each is of, and how many of them the prices confirm
w = r[r["listed"] == "week"].copy()
w["confirmed"] = w["own"] >= 0.6
print("\nweekly-listed reports with three or more priced lines, by listed week and day (reports, of which the prices confirm the day):")
print(w.groupby(["period_no", "end"]).agg(reports=("code", "size"), confirmed=("confirmed", "sum")).to_string())
m = r[r["listed"] == "month"]
print("monthly-listed:", len(m), "reports, confirmed", int((m["own"] >= 0.6).sum()))
