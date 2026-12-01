"""The same simple measures, tested the same way, in three markets.

Borsa İstanbul, US stocks (today's S&P 500 members) and crypto (Binance spot, USDT pairs, the
delisted ones included). The question is the one this project keeps asking - is there a rule that
could have been followed with real orders and still beat simply holding the same assets? - put to
the two markets that were added in November 2026, with Borsa İstanbul next to them as the yardstick.

Everything below was fixed, and this file committed, before a single result was looked at:

1. **Measures.** Fourteen price-and-volume measures taken from the literature
   (``finsent.alpha.build_features``), each with the sign the literature expects; three more that
   only crypto bars carry (who was the impatient side, how large the trades were); one that only
   the US data carries (dividend yield). All are reported, whatever they show.
2. **Test.** A measure known at the close of day t against the return of the next 5 and 20 bars
   *from the close of day t+1*, over the excess of the universe's mean: the rank correlation on
   days a holding period apart (no overlap), the top fifth minus the bottom fifth, the top fifth
   alone (a spot account cannot sell short), the same on each half of the period. Then a long-only
   basket of the fifth the literature favours, rebuilt every 20 bars, after costs, against the
   whole universe in equal weights with the same costs.
3. **Universe**, as of each day, never with hindsight: BIST the 200 most traded stocks; US every
   member with a year of history; crypto the 50 most traded pairs with half a year of history.
4. **Costs** per side: BIST 0.15 %, US 0.05 %, crypto 0.15 % (0.10 % fee, the rest for the spread).
5. **What counts.** |t| >= 3. There are about fifty tests a market; at |t| 2 a few pass by chance.
6. **The model.** The walk-forward ranking model behind the BIST model basket (same features, same
   settings, the 20-bar target), fitted in each market on its own past and tested on the years
   after: rank correlation, fifths, and a basket of the best tenth (crypto: fifth) after costs.
7. **The market filter.** The four standard one-parameter trend rules (``alpha.MARKET_FILTER``) on
   each market's benchmark in dollars - BIST 100, the S&P 500, Bitcoin - against holding it.

Added after the first results (30 Nov 2026), and marked as such wherever it is shown:

8. **The model basket behind the market filter.** The first run showed the model ranking coins as
   consistently as it ranks BIST stocks, and a long-only basket that still fell 86 % from its peak.
   So one more question, with nothing to tune: the same basket, with the fraction of the capital
   that the four trend rules of point 7 allow (decided at a close, applied at the next), the rest
   in cash without interest. It is one path of one benchmark per market: an observation, not a test.

Known limits, stated wherever the results are shown: the US universe is today's members only
(the stocks that fell out of the index are missing, so US levels are flattered; rank correlations
less so); crypto history is short (2019-2026) and its universe small; a delisted pair's last bar
is its last price here, although whoever held it lost more.

    python scripts/world_scan.py [--out data/research/world] [--markets bist,us,crypto] [--no-model] [--save]
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha, world
from finsent.config import get_settings

# (measure, the sign the literature expects: +1 high is good, -1 low is good, 0 no prior; what it is)
SIGNALS = [
    ("rev_5", -1, "return of the last 5 bars (short-term reversal)"),
    ("ret_20", -1, "return of the last 20 bars"),
    ("ret_60", +1, "return of the last 60 bars"),
    ("mom_12_1", +1, "return from 250 to 20 bars ago (momentum)"),
    ("vol_20", -1, "volatility of the last 20 bars"),
    ("max_20", -1, "largest one-day gain in 20 bars (lottery)"),
    ("ivol_60", -1, "volatility the market does not explain, 60 bars"),
    ("beta_60", -1, "beta to the benchmark, 60 bars"),
    ("skew_60", -1, "skewness of daily returns, 60 bars"),
    ("amihud_20", +1, "price move per unit traded (illiquidity)"),
    ("log_liq", -1, "traded value, 60-bar median (size)"),
    ("vol_surge", 0, "today's traded value against its 20-bar average"),
    ("dist_hi", +1, "distance below the 252-bar high"),
    ("d_sma200", +1, "distance from the 200-bar average"),
]
EXTRA = {
    "crypto": [("taker_20", 0, "share of the value where the buyer crossed the spread, 20 bars"),
               ("taker_5", 0, "the same over 5 bars"),
               ("trade_size", 0, "average trade size against its own 120-bar level")],
    "us": [("div_yield", +1, "cash dividends of the last 250 bars over the price")],
}
HORIZONS = (5, 20)
HOLD = 20
THRESHOLD_T = 3.0
MARKETS = {
    "bist": dict(name="BIST", start=date(2010, 1, 1), test_from="2012-01-01", top=200, min_history=250, cost_bps=15.0, year=252,
                 step=1, thin=2, first_year=2017, basket=20, survivors_only=False),
    "us": dict(name="ABD", start=date(2003, 1, 1), test_from="2005-01-01", top=500, min_history=250, cost_bps=5.0, year=252,
               step=5, thin=1, first_year=2010, basket=50, survivors_only=True),
    "crypto": dict(name="Kripto", start=None, test_from="2019-09-01", top=50, min_history=180, cost_bps=15.0, year=365,
                   step=1, thin=1, first_year=2021, basket=10, survivors_only=False),
}


def load(settings, market: str, cfg: dict, end: date) -> tuple[dict, dict, dict]:
    """Price panel, returns and features of one market, in the shapes ``finsent.alpha`` works on."""
    if market == "bist":
        wide = alpha.load_wide(settings, cfg["start"], end)
        adj = alpha.adjust(wide)
    else:
        wide = world.wide(settings, market, cfg["start"])
        adj = world.returns(wide, market)
    feats = alpha.build_features(wide, adj)
    if market == "crypto":
        feats |= world.flow_features(wide)
    if market == "us":
        feats["div_yield"] = world.dividend_yield(wide)
    return wide, adj, feats


def _f(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else (float(v) if isinstance(v, (float, np.floating)) else v)


def test_signal(panel: pd.DataFrame, sig: str, cfg: dict) -> dict:
    """Rank correlation and fifths of one measure for both horizons, on days a holding period apart."""
    out = {}
    days = np.sort(panel["date"].unique())
    half = days[len(days) // 2]
    for h in HORIZONS:
        tgt, step = f"f{h}", max(1, h // cfg["step"])
        ic = alpha.information_coefficient(panel, sig, tgt, step=step)
        if not ic.get("n_days"):
            out[tgt] = None
            continue
        qs = alpha.quantile_spread(panel, sig, tgt, step=step)
        yrs = list(ic.get("by_year", {}).values())
        halves = [alpha.information_coefficient(part, sig, tgt, step=step).get("t") for part in (panel[panel["date"] < half], panel[panel["date"] >= half])]
        out[tgt] = {"ic": _f(ic["ic"]), "t": _f(ic["t"]), "n": ic["n_days"], "by_year": ic["by_year"],
                    "years_same_sign": f"{sum(1 for v in yrs if np.sign(v) == np.sign(ic['ic']))}/{len(yrs)}",
                    "q5_minus_q1": _f(qs["top_minus_bottom"]), "spread_t": _f(qs["t"]), "top_excess": _f(qs["top_excess"]),
                    "top_t": _f(qs["top_t"]), "bottom_excess": _f(qs["buckets"][0]), "buckets": qs["buckets"], "halves_t": [_f(x) for x in halves]}
    return out


def tranches(score: pd.DataFrame, adj: dict, cfg: dict, top, start: str) -> pd.DataFrame:
    """Long-only basket rebuilt every HOLD bars, averaged over start days ``step`` apart."""
    runs = [alpha.simulate(score, adj, hold=HOLD, top=top, cost_bps=cfg["cost_bps"], offset=o, start=start) for o in range(0, HOLD, max(cfg["step"], 5))]
    return pd.DataFrame({"ret": np.mean([x["ret"].to_numpy() for x in runs], axis=0),
                         "turnover": np.mean([x["turnover"].to_numpy() for x in runs], axis=0)}, index=runs[0].index)


def basket_row(sim: pd.DataFrame, bench: pd.DataFrame, cfg: dict) -> dict:
    p = alpha.performance(sim["ret"], bench["ret"], year=cfg["year"])
    return {"cagr": _f(p.get("cagr")), "bench_cagr": _f(p.get("bench_cagr")), "excess": _f(p.get("excess")), "t": _f(p.get("t")),
            "max_drawdown": _f(p.get("max_drawdown")), "years_ahead": f"{p.get('years_ahead')}/{p.get('years_total')}",
            "turnover_per_year": _f(sim["turnover"].sum() / max(len(sim) / cfg["year"], 1e-9)), "by_year": p.get("by_year")}


def trend_filter(wide: dict, cfg: dict, market: str) -> dict:
    """The four standard trend rules on the benchmark in dollars, against holding it. The rules'
    answer at the close of day t is traded at the close of day t+1."""
    idx = (wide["index"] / wide["usd"]).dropna()
    idx = idx.loc[cfg["test_from"]:]
    r = idx.pct_change().fillna(0.0)
    exposure = alpha.trend_exposure(idx.to_frame("x"))["x"].fillna(0.0)
    pos = exposure.shift(2).fillna(0.0)                     # decided at t, traded at t+1, earns from t+2
    cost = cfg["cost_bps"] / 1e4 * pos.diff().abs().fillna(0.0)
    strat = pos * r - cost

    def stats(x: pd.Series) -> dict:
        eq = (1 + x).cumprod()
        years = len(x) / cfg["year"]
        vol = float(x.std() * np.sqrt(cfg["year"]))
        cagr = float(eq.iloc[-1] ** (1 / years) - 1)
        return {"cagr": cagr, "vol": vol, "max_drawdown": float((eq / eq.cummax() - 1).min()),
                "return_per_risk": cagr / vol if vol > 0 else None}

    by_year = pd.DataFrame({"s": np.log1p(strat), "b": np.log1p(r)}).groupby(idx.index.year).sum()
    return {"benchmark": {"bist": "BIST 100 (USD)", "us": "S&P 500", "crypto": "Bitcoin"}[market], "from": str(idx.index[0].date()),
            "to": str(idx.index[-1].date()), "rules": [f"{name} {n}" for name, n in alpha.MARKET_FILTER],
            "filter": stats(strat), "hold": stats(r), "time_in_market": float(pos.mean()),
            "switches_per_year": float(pos.diff().abs().sum() / (len(pos) / cfg["year"])),
            "by_year": {int(y): {"filter": round(float(np.expm1(v.s)), 4), "hold": round(float(np.expm1(v.b)), 4)} for y, v in by_year.iterrows()}}


def path_stats(x: pd.Series, year: float) -> dict:
    eq = (1 + x).cumprod()
    years = len(x) / year
    vol = float(x.std() * np.sqrt(year))
    cagr = float(eq.iloc[-1] ** (1 / years) - 1)
    by_year = np.log1p(x).groupby(x.index.year).sum()
    return {"cagr": cagr, "vol": vol, "max_drawdown": float((eq / eq.cummax() - 1).min()), "return_per_risk": cagr / vol if vol > 0 else None,
            "by_year": {int(y): round(float(np.expm1(v)), 4) for y, v in by_year.items()}}


def filtered_basket(sim: pd.DataFrame, bench: pd.DataFrame, wide: dict, cfg: dict) -> dict:
    """Follow-up (point 8): the basket's daily returns scaled by the trend rules' exposure on the
    benchmark, known two closes earlier; changing the exposure costs what trading costs."""
    idx = wide["index"].dropna()
    exposure = alpha.trend_exposure(idx.to_frame("x"))["x"].fillna(0.0)
    pos = exposure.shift(2).reindex(sim.index).fillna(0.0)
    r = pos * sim["ret"] - cfg["cost_bps"] / 1e4 * pos.diff().abs().fillna(0.0)
    hold = idx.pct_change().reindex(sim.index).fillna(0.0)
    return {"filtered": path_stats(r, cfg["year"]), "basket": path_stats(sim["ret"], cfg["year"]), "universe": path_stats(bench["ret"], cfg["year"]),
            "benchmark": path_stats(hold, cfg["year"]), "time_in_market": float(pos.mean())}


def run_market(settings, market: str, end: date, with_model: bool = True) -> dict:
    cfg = MARKETS[market]
    t0 = time.time()
    wide, adj, feats = load(settings, market, cfg, end)
    mask = alpha.universe(wide, adj, cfg["top"], cfg["min_history"])
    sessions = wide["close"].index
    i0 = int(sessions.searchsorted(pd.Timestamp(cfg["test_from"])))
    keep = np.zeros(len(sessions), dtype=bool)
    keep[i0::cfg["step"]] = True
    targets = {f"f{h}": alpha.forward_returns(adj, h, lag=1) for h in HORIZONS}
    on_grid = mask.copy()
    on_grid.loc[~keep] = False                              # the test days: every ``step``-th day from the first
    panel = alpha.make_panel(feats, on_grid, targets, start=cfg["test_from"])
    per_day = panel.groupby("date")["symbol"].size()
    signals = SIGNALS + EXTRA.get(market, [])
    res: dict = {"name": cfg["name"], "from": str(per_day.index.min().date()), "to": str(per_day.index.max().date()),
                 "days": int(len(per_day)), "assets_median": int(per_day.median()), "assets_first": int(per_day.iloc[0]),
                 "universe": cfg["top"], "cost_bps": cfg["cost_bps"], "year": cfg["year"], "survivors_only": cfg["survivors_only"],
                 "tests": {}}
    print(f"\n=== {market}: {res['from']}..{res['to']}, {res['days']} test days, median {res['assets_median']} assets ({time.time() - t0:.0f} s to load)")

    start = cfg["test_from"]
    bench = tranches(mask.astype("float64").where(mask), adj, cfg, None, start)        # the whole universe, equal weights, same costs
    print(f"{'measure':12} | {'IC 5':>7} {'t':>5} | {'IC 20':>7} {'t':>5} {'yrs':>5} | {'Q5-Q1 20':>8} {'t':>5} | {'top 20':>7} {'t':>5} | {'basket vs all':>13} {'t':>5} {'yrs':>5}")
    for sig, sign, label in signals:
        row = test_signal(panel, sig, cfg)
        row["baskets"] = {}
        for side in ([sign] if sign else [1, -1]):
            score = (feats[sig] * side).where(mask)
            row["baskets"]["high" if side > 0 else "low"] = basket_row(tranches(score, adj, cfg, 0.2, start), bench, cfg)
        res["tests"][sig] = row
        a, b = row.get("f5") or {}, row.get("f20") or {}
        bk = next(iter(row["baskets"].values()))
        fmt = lambda v, k=1: "  n/a" if v is None else f"{v:+.{k}f}"  # noqa: E731
        print(f"{sig:12} | {fmt(a.get('ic'), 3):>7} {fmt(a.get('t')):>5} | {fmt(b.get('ic'), 3):>7} {fmt(b.get('t')):>5} {b.get('years_same_sign', ''):>5} | "
              f"{fmt((b.get('q5_minus_q1') or 0) * 100, 2):>7}% {fmt(b.get('spread_t')):>5} | {fmt((b.get('top_excess') or 0) * 100, 2):>6}% {fmt(b.get('top_t')):>5} | "
              f"{fmt((bk['excess'] or 0) * 100, 1):>12}% {fmt(bk['t']):>5} {bk['years_ahead']:>5}")
    res["universe_cagr"] = _f(alpha.performance(bench["ret"], year=cfg["year"]).get("cagr"))

    if with_model:
        t1 = time.time()
        # the model sees what the BIST model sees: the standard features, not the ones only this market has
        cols = alpha.feature_columns({k: v for k, v in feats.items() if k not in {s for s, *_ in EXTRA.get(market, [])}})
        h_days = max(1, HOLD // cfg["step"])
        score = alpha.walk_forward(panel, cols, "f20", horizon=h_days, first_year=cfg["first_year"], train_start=cfg["test_from"], thin=cfg["thin"])
        tested = panel[score.notna()]
        if len(tested):
            ic = alpha.information_coefficient(tested, score[score.notna()], "f20", step=h_days)
            qs = alpha.quantile_spread(tested, score[score.notna()], "f20", step=h_days)
            first = str(tested["date"].min().date())
            sw = alpha.to_wide(panel, score, sessions, wide["close"].columns)
            mbench = tranches(sw.notna().astype(float).where(sw.notna()), adj, cfg, None, first)
            msim = tranches(sw, adj, cfg, cfg["basket"], first)
            yrs = list(ic.get("by_year", {}).values())
            res["model"] = {"from": first, "to": str(tested["date"].max().date()), "basket_size": cfg["basket"],
                            "ic": _f(ic["ic"]), "t": _f(ic["t"]), "n": ic["n_days"], "by_year": ic["by_year"],
                            "years_same_sign": f"{sum(1 for v in yrs if np.sign(v) == np.sign(ic['ic']))}/{len(yrs)}",
                            "q5_minus_q1": _f(qs["top_minus_bottom"]), "spread_t": _f(qs["t"]), "top_excess": _f(qs["top_excess"]),
                            "top_t": _f(qs["top_t"]), "bottom_excess": _f(qs["buckets"][0]), "buckets": qs["buckets"],
                            "basket": basket_row(msim, mbench, cfg), "with_filter": filtered_basket(msim, mbench, wide, cfg)}
            m = res["model"]
            print(f"model ({first}..): IC {m['ic']:+.3f} t {m['t']:+.1f} ({m['years_same_sign']}), Q5-Q1 {m['q5_minus_q1']:+.2%} t {m['spread_t']:+.1f}, "
                  f"basket of {cfg['basket']}: {m['basket']['cagr']:+.1%} a year vs {m['basket']['bench_cagr']:+.1%}, excess {m['basket']['excess']:+.1%} "
                  f"t {m['basket']['t']:+.1f}, ahead in {m['basket']['years_ahead']} years ({time.time() - t1:.0f} s)")
            wf = m["with_filter"]
            print("   follow-up, a year / worst fall: " + ", ".join(f"{k} {wf[k]['cagr']:+.1%} / {wf[k]['max_drawdown']:.0%}" for k in ("filtered", "basket", "universe", "benchmark"))
                  + f"; in the market {wf['time_in_market']:.0%} of the time")
        else:
            res["model"] = None
    res["trend"] = trend_filter(wide, cfg, market)
    tr = res["trend"]
    print(f"trend filter on {tr['benchmark']}: {tr['filter']['cagr']:+.1%} a year, worst fall {tr['filter']['max_drawdown']:.0%}; "
          f"holding it: {tr['hold']['cagr']:+.1%}, worst fall {tr['hold']['max_drawdown']:.0%}; in the market {tr['time_in_market']:.0%} of the time")
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research/world")
    ap.add_argument("--end", default=None)
    ap.add_argument("--markets", default="bist,us,crypto")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--save", action="store_true", help="also store the result in the serving DB for the scan page")
    a = ap.parse_args()
    s = get_settings()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    end = date.fromisoformat(a.end) if a.end else date.today()
    path = out_dir / "world_scan.json"
    res = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    res.update({"horizons": list(HORIZONS), "hold": HOLD, "threshold_t": THRESHOLD_T, "prices_to": str(end),
                "signals": [{"key": k, "expected": sign, "label": label, "only": None} for k, sign, label in SIGNALS]
                + [{"key": k, "expected": sign, "label": label, "only": m} for m, rows in EXTRA.items() for k, sign, label in rows]})
    res.setdefault("markets", {})
    for market in a.markets.split(","):
        res["markets"][market] = run_market(s, market, end, with_model=not a.no_model)
        path.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")       # each market as it finishes
    print(f"\nwrote {path}")
    if a.save:
        from finsent import mysql_sink

        with mysql_sink.connect(s) as conn, conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)", ("world_scan", json.dumps(res, default=float)))
        print("saved to research_results['world_scan']")


if __name__ == "__main__":
    main()
