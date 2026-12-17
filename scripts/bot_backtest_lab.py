"""The Grok bot's written strategy, backtested on real Binance history, as written and in variants.

    cd pipeline && PYTHONPATH=$PWD ../pipeline/.venv/bin/python ../scripts/bot_backtest_lab.py [--out DIR] [--only NAME,...]

The history (15-minute bars of BTC, ETH, SOL, BNB, XRP from 2019-05) is read once into ~/finsent-dev/data/bt
(finsent/bot_backtest_data.py). Every variant runs three times from a fresh 10,000 USDT budget: 2020–2023 (where
variants are compared and chosen), 2024–now (out of sample: reported, never used to choose) and 2020–now. Results go
to DIR/results.json and DIR/tables.md. The rules are in finsent/bot_backtest.py.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))

from finsent import bot_backtest as bt          # noqa: E402
from finsent import bot_backtest_data as data   # noqa: E402

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]


def ms(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


PERIODS = {"is": (ms("2020-01-01"), ms("2024-01-01")), "oos": (ms("2024-01-01"), None), "full": (ms("2020-01-01"), None)}

B = bt.Params()
NOG5 = B.but(g5=False)
A4 = NOG5.but(stop_tf="4h")
D50 = A4.but(regime="d50b")
VARIANTS: list[tuple[str, bt.Params, str]] = [
    # (market: "lag" = the live host's one-bar-late longer timeframes, "fresh" = none late)
    ("base", B, "lag"),
    ("base_nolimits", B.but(bot_stop_pct=None, max_order=None), "lag"),
    ("base_fresh_htf", B, "fresh"),
    ("base_fee2x", B.but(fee=0.002, slip=0.001), "lag"),
    ("g5_only", B.but(g1=False, g2=False), "lag"),
    ("g1_only", B.but(g2=False, g5=False), "lag"),
    ("trend_only", NOG5, "lag"),
    ("trend_d50", NOG5.but(regime="d50"), "lag"),
    ("trend_d50b", NOG5.but(regime="d50b"), "lag"),
    ("base_h1", B.but(cadence=4), "fresh"),
    ("trend_h1", NOG5.but(cadence=4), "fresh"),
    ("trend_d50b_h1", NOG5.but(regime="d50b", cadence=4), "fresh"),
    ("trend_stop1.5", NOG5.but(stop_atr=1.5), "lag"),
    ("trend_stop3", NOG5.but(stop_atr=3.0), "lag"),
    ("trend_stop4", NOG5.but(stop_atr=4.0), "lag"),
    ("trend_trail2", NOG5.but(trail_atr=2.0), "lag"),
    ("trend_trail4", NOG5.but(trail_atr=4.0), "lag"),
    ("trend_trail5", NOG5.but(trail_atr=5.0), "lag"),
    ("trend_atr4h", NOG5.but(stop_tf="4h"), "lag"),
    ("trend_atr4h_s1.5_t2", NOG5.but(stop_tf="4h", stop_atr=1.5, trail_atr=2.0), "lag"),
    ("trend_brk1h55", NOG5.but(breakout_n=55), "lag"),
    ("trend_brk4h20", NOG5.but(breakout_tf="4h"), "lag"),
    ("trend_brk1d20", NOG5.but(breakout_tf="1d"), "lag"),
    ("trend_novol", NOG5.but(volume_min=0.0), "lag"),
    ("trend_nochase", NOG5.but(chase=False), "lag"),
    ("trend_noY2", NOG5.but(min_hold_h=0.0), "lag"),
    ("trend_noC4", NOG5.but(trend_exit=False), "lag"),
    ("trend_r4fixed", NOG5.but(r4="fixed"), "lag"),
    ("trend_r4off", NOG5.but(r4="off"), "lag"),
    ("trend_size2", NOG5.but(size_num=2.0), "lag"),
    ("trend_size4", NOG5.but(size_num=4.0), "lag"),
    ("trend_size6", NOG5.but(size_num=6.0, size_cap=2.0), "lag"),
    ("trend_fixed19", NOG5.but(size_fixed=0.19), "lag"),
    ("trend_neutral1", NOG5.but(neutral_mult=1.0), "lag"),
    # round 2 (built on what won 2020-2023 in round 1: stops in 4h ATR, wider trailing stop, no G5)
    ("trend_atr4h_h1", A4.but(cadence=4), "fresh"),
    ("trend_atr4h_trail4", A4.but(trail_atr=4.0), "lag"),
    ("trend_atr4h_trail2", A4.but(trail_atr=2.0), "lag"),
    ("trend_atr4h_stop3", A4.but(stop_atr=3.0), "lag"),
    ("g1_atr4h", A4.but(g2=False), "lag"),
    ("g1_atr4h_h1", A4.but(g2=False, cadence=4), "fresh"),
    ("trend_atr4h_d50b", A4.but(regime="d50b"), "lag"),
    ("trend_atr4h_r4fixed", A4.but(r4="fixed"), "lag"),
    ("trend_atr4h_size2", A4.but(size_num=2.0), "lag"),
    ("trend_atr4h_size4", A4.but(size_num=4.0), "lag"),
    ("trend_atr4h_novol", A4.but(volume_min=0.0), "lag"),
    ("trend_atr4h_brk1d", A4.but(breakout_tf="1d"), "lag"),
    ("trend_atr4h_noC4", A4.but(trend_exit=False), "lag"),
    ("trend_atr1d", NOG5.but(stop_tf="1d"), "lag"),
    ("trend_atr1d_s1_t2", NOG5.but(stop_tf="1d", stop_atr=1.0, trail_atr=2.0), "lag"),
    ("g1_brk1d_atr1d", NOG5.but(g2=False, breakout_tf="1d", stop_tf="1d", volume_min=0.0), "lag"),
    ("base_atr4h", B.but(stop_tf="4h"), "lag"),
    ("trend_atr4h_nolimits", A4.but(bot_stop_pct=None, max_order=None), "lag"),
    ("trend_atr4h_fee2x", A4.but(fee=0.002, slip=0.001), "lag"),
    # round 3 (around round 2's best of 2020-2023, trend_atr4h_d50b; and the same rules as a 1-hour bot)
    ("trend_atr4h_h1own", A4.but(cadence=4, own_tf="1h"), "fresh"),
    ("v2_d50b_h1", D50.but(cadence=4), "fresh"),
    ("v2_d50b_h1own", D50.but(cadence=4, own_tf="1h"), "fresh"),
    ("v2_d50b_trail4", D50.but(trail_atr=4.0), "lag"),
    ("v2_d50b_brk1d", D50.but(breakout_tf="1d"), "lag"),
    ("v2_d50b_r4fixed", D50.but(r4="fixed"), "lag"),
    ("v2_d50b_fee2x", D50.but(fee=0.002, slip=0.001), "lag"),
    ("v2_d50b_h1own_fee2x", D50.but(cadence=4, own_tf="1h", fee=0.002, slip=0.001), "fresh"),
]

MARKETS: dict[str, bt.Market] = {}


def one(item):
    name, p, mk = item
    m = MARKETS[mk]
    out = {"name": name, "market": mk, "params": {k: v for k, v in p.__dict__.items()}}
    for per, (a, b) in PERIODS.items():
        r = bt.run(m, p.but(name=name), a, b)
        out[per] = bt.summary(r)
        if per == "full":
            out["years"] = bt.per_year(r.t, r.equity)
            out["by_rule"] = {}
            for s, rule, i_in, i_out, g, why in r.trips:
                for key in (rule, f"{rule}>{why}"):
                    d = out["by_rule"].setdefault(key, {"n": 0, "sum": 0.0, "wins": 0, "bars": 0})
                    d["n"] += 1
                    d["sum"] += g
                    d["wins"] += int(g > 0)
                    d["bars"] += i_out - i_in
    return out


def benchmarks(m: bt.Market) -> dict:
    out = {}
    for label, syms in (("bh_equal", SYMBOLS), ("bh_btc", ["BTCUSDT"])):
        out[label] = {}
        for per, (a, b) in PERIODS.items():
            t, eq = bt.buy_hold(m, syms, a, b)
            out[label][per] = bt.stats(t, eq)
            if per == "full":
                out[label]["years"] = bt.per_year(t, eq)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / "finsent-dev" / "data" / "bt" / "out"))
    ap.add_argument("--only", default="")
    ap.add_argument("--extra", default="", help="a JSON list of [name, {param: value}, market] run after the list")
    args = ap.parse_args()
    t0 = time.time()
    raw = {s: data.load(s) for s in SYMBOLS}
    MARKETS["lag"] = bt.build_market(raw, htf_lag_ms=bt.M15)
    MARKETS["fresh"] = bt.build_market(raw, htf_lag_ms=0)
    print(f"market built in {time.time() - t0:.0f}s; bars {len(MARKETS['lag'].t)}", flush=True)
    todo = [v for v in VARIANTS if not args.only or v[0] in args.only.split(",")]
    if args.extra:
        for name, kw, mk in json.loads(args.extra):
            todo.append((name, B.but(**kw), mk))
    ctx = mp.get_context("fork")
    with ctx.Pool(min(16, len(todo))) as pool:
        results = pool.map(one, todo)
    bench = benchmarks(MARKETS["lag"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    prev = {}
    if (out / "results.json").exists() and args.only:
        prev = json.loads((out / "results.json").read_text())
    allres = {r["name"]: r for r in prev.get("variants", [])}
    allres.update({r["name"]: r for r in results})
    (out / "results.json").write_text(json.dumps({"variants": list(allres.values()), "bench": bench,
                                                   "made": datetime.now(timezone.utc).isoformat()}, indent=1, default=str))
    text = table(list(allres.values()), bench)
    gates = gate_study()
    (out / "gates.json").write_text(json.dumps(gates, indent=1))
    text += "\n\n| strategy | gate | every_new | decision bars | asked | calls/day | skipped % | violations |\n" + "|---" * 8 + "|\n"
    text += "\n".join(f"| {g['variant']} | {g['gate']} | {g['every_new']} | {g['decision_bars']} | {g['asked']} "
                      f"| {g['calls_per_day']:.1f} | {g['skipped_pct']:.1f} | {g['violations']} |" for g in gates)
    (out / "tables.md").write_text(text + "\n")
    print(text)
    print(f"done in {time.time() - t0:.0f}s")


GATE_FILES = {"v1": Path(__file__).resolve().parent / "server" / "ai-bot-gates.v1.json",
              "v2": Path(__file__).resolve().parent / "server" / "ai-bot-gates.v2.json"}


def gate_study() -> list[dict]:
    """The quiet-bar gate over 2020–now: how many of the bot's bars it keeps from Grok, and whether it ever kept one
    where the strategy opened a holding (a violation)."""
    from finsent import ai_trader

    named = {n: (p, mk) for n, p, mk in VARIANTS}
    out = []
    last30 = int(MARKETS["lag"].t[-1]) - 30 * bt.DAY_MS
    for variant, gname in (("base", "v1"), ("trend_atr4h_d50b", "v2")):  # (a 1-hour bot would need "bar." fields)
        p, mk = named[variant]
        cfg = json.loads(GATE_FILES[gname].read_text())["1"]
        for span, (a, b) in (("2020-now", PERIODS["full"]), ("last 30 days", (last30, None))):
            res = bt.run(MARKETS[mk], p.but(bot_stop_pct=None), a, b)       # a stopped bot would make the bars trivially quiet
            for every in ("1h", "4h", None):
                gate = ai_trader.clean_gate({**cfg, "every_new": every})
                r = bt.gate_replay(MARKETS[mk], res, gate, a, htf_lag_ms=bt.M15 if mk == "lag" else 0, cadence=p.cadence)
                out.append({"variant": f"{variant} ({span})", "gate": gname, "every_new": every, **r})
    return out


def fmt(x, d=1):
    return "–" if x is None else f"{x:.{d}f}"


def table(results: list[dict], bench: dict) -> str:
    rows = ["| variant | IS CAGR | IS MDD | IS Sharpe | OOS CAGR | OOS MDD | OOS Sharpe | full CAGR | full MDD | full Sharpe "
            "| trips | exposure | fee drag/yr | stopped |", "|" + "---|" * 14]
    for name, r in [(k, v) for k, v in bench.items()] + [(r["name"], r) for r in results]:
        i, o, f = r["is"], r["oos"], r["full"]
        rows.append(f"| {name} | {fmt(i['cagr_pct'])} | {fmt(i['maxdd_pct'])} | {fmt(i['sharpe'], 2)} | {fmt(o['cagr_pct'])} "
                    f"| {fmt(o['maxdd_pct'])} | {fmt(o['sharpe'], 2)} | {fmt(f['cagr_pct'])} | {fmt(f['maxdd_pct'])} "
                    f"| {fmt(f['sharpe'], 2)} | {f.get('trips', '–')} | {fmt(f.get('exposure_pct'))} "
                    f"| {fmt(f.get('fee_drag_pct_yr'), 2)} | {i.get('stopped') or ''} {o.get('stopped') or ''} {f.get('stopped') or ''} |")
    return "\n".join(rows)


if __name__ == "__main__":
    main()
