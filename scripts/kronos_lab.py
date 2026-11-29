"""Zero-shot test of Kronos (a foundation model pre-trained on candlestick data, arXiv 2508.02739)
on BIST: does its forecast rank next week's winners among the most traded stocks?

Same rules as scripts/edge_lab.py: top-N liquid universe as of each day, position opened at the
close of the session after the signal, cross-sectional rank IC against the realised return.

    git clone https://github.com/shiyu-coder/Kronos data/research/kronos_src      # model code (MIT)
    python scripts/kronos_lab.py --kronos-src data/research/kronos_src --model NeoQuasar/Kronos-small
    python scripts/kronos_lab.py --model NeoQuasar/Kronos-small --reuse           # report again, no inference

The weights are public from August 2025, so only signal days after ``--clean-from`` are certainly
outside whatever the model was trained on; earlier days are reported separately.

Inference is the slow part (about 20 s per signal day for Kronos-small on an 8 GB card), so the
forecasts are stored and ``--reuse`` re-runs only the comparison.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha
from finsent.config import get_settings

BASKET = 20


def infer(a, adj: dict, wide: dict, uni: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Kronos forecasts for every universe member on every ``--step``-th session."""
    import torch

    if not a.kronos_src:
        raise SystemExit("--kronos-src is required unless --reuse finds stored forecasts")
    sys.path.insert(0, str(Path(a.kronos_src).resolve()))
    from model import Kronos, KronosPredictor, KronosTokenizer   # noqa: E402 - the cloned repository

    p = adj["p"]
    sessions = p.index
    h, lag = a.horizon, 1
    # adjusted OHLC: the history has no opening price before the Yahoo era, so open = previous close,
    # kept inside the day's range so that every candle is one the model could have seen
    close = p
    high, low = p * adj["hi"], p * adj["lo"]
    opn = np.minimum(np.maximum(p.shift(1), low), high)
    amount = wide["volume_try"].astype("float64")
    volume = amount / wide["close"].astype("float64")

    tok = KronosTokenizer.from_pretrained(a.tokenizer).eval()      # eval: dropout off, as in the authors' own test script
    model = Kronos.from_pretrained(a.model).eval()
    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    predictor = KronosPredictor(model, tok, device=device, max_context=512)
    n_par = sum(x.numel() for x in model.parameters())
    print(f"{a.model}: {n_par / 1e6:.1f}M parameters on {device}")

    first = max(sessions.searchsorted(pd.Timestamp(a.start)), a.lookback + 1)
    signal_idx = list(range(first, len(sessions) - (lag + h), a.step))
    pred_len = lag + h
    stamp = lambda idx: np.stack([np.zeros(len(idx)), np.zeros(len(idx)), idx.day_of_week, idx.day, idx.month], axis=1).astype("float32")  # noqa: E731
    rows = []
    t0 = time.time()
    for n, i in enumerate(signal_idx):
        day = sessions[i]
        members = uni.columns[uni.iloc[i].to_numpy()]
        lo_i = i - a.lookback + 1
        feats, keep = [], []
        for sym in members:
            x = np.stack([opn[sym].to_numpy()[lo_i:i + 1], high[sym].to_numpy()[lo_i:i + 1], low[sym].to_numpy()[lo_i:i + 1],
                          close[sym].to_numpy()[lo_i:i + 1], volume[sym].to_numpy()[lo_i:i + 1],
                          amount[sym].to_numpy()[lo_i:i + 1]], axis=1)
            if np.isfinite(x).all():
                feats.append(x.astype("float32"))
                keep.append(sym)
        if not keep:
            continue
        x_stamp = stamp(sessions[lo_i:i + 1])
        y_stamp = stamp(sessions[i + 1:i + 1 + pred_len])
        for b in range(0, len(keep), a.batch):
            x = np.stack(feats[b:b + a.batch])
            mean, std = x.mean(axis=1, keepdims=True), x.std(axis=1, keepdims=True)
            xn = np.clip((x - mean) / (std + 1e-5), -5, 5)
            k = len(xn)
            out = predictor.generate(xn, np.repeat(x_stamp[None], k, 0), np.repeat(y_stamp[None], k, 0), pred_len,
                                     T=1.0, top_k=0, top_p=0.9, sample_count=a.samples, verbose=False)
            pc = out[:, :, 3] * (std[:, 0, 3:4] + 1e-5) + mean[:, 0, 3:4]          # predicted closes, sessions t+1 .. t+1+h
            last = x[:, -1, 3]
            for j, sym in enumerate(keep[b:b + a.batch]):
                rows.append((day, sym, pc[j, -1] / pc[j, 0] - 1, pc[j, h - 1] / last[j] - 1))
        if n % 10 == 0:
            done = n + 1
            print(f"  {day.date()} {done}/{len(signal_idx)} days, {len(rows)} forecasts, "
                  f"{(time.time() - t0) / done * (len(signal_idx) - done) / 60:.1f} min left", flush=True)

    infer_min = (time.time() - t0) / 60
    gpu_gib = torch.cuda.max_memory_allocated() / 2 ** 30 if device.startswith("cuda") else 0.0
    print(f"inference: {len(rows)} forecasts in {infer_min:.1f} min, peak GPU memory {gpu_gib:.1f} GiB", flush=True)
    meta = {"parameters_m": round(n_par / 1e6, 1), "device": device, "inference_min": round(infer_min, 1), "peak_gpu_gib": round(gpu_gib, 1)}
    return pd.DataFrame(rows, columns=["date", "symbol", "kronos", "kronos_nolag"]), meta


def fama_macbeth(d: pd.DataFrame, y: str, xs: list[str], min_n: int = 40) -> dict:
    """Per-day OLS of ``y`` on the centred percentile ranks of ``xs``; mean slope and its t over days."""
    rows = []
    for _, g in d.dropna(subset=[y, *xs]).groupby("date"):
        if len(g) >= min_n:
            X = np.column_stack([np.ones(len(g))] + [g[x].rank(pct=True) - 0.5 for x in xs])
            rows.append(np.linalg.lstsq(X, g[y].to_numpy(), rcond=None)[0][1:])
    if len(rows) < 3:
        return {}
    c = np.array(rows)
    t = c.mean(axis=0) / c.std(axis=0, ddof=1) * np.sqrt(len(c))
    return {x: {"coef": float(c[:, i].mean()), "t": float(t[i])} for i, x in enumerate(xs)} | {"days": int(len(c))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kronos-src", default=None)
    ap.add_argument("--model", default="NeoQuasar/Kronos-small")
    ap.add_argument("--tokenizer", default="NeoQuasar/Kronos-Tokenizer-base")
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--clean-from", default="2025-09-01")
    ap.add_argument("--lookback", type=int, default=400)
    ap.add_argument("--horizon", type=int, default=5)
    ap.add_argument("--step", type=int, default=5, help="signal every N sessions")
    ap.add_argument("--top", type=int, default=200)
    ap.add_argument("--samples", type=int, default=5)
    ap.add_argument("--batch", type=int, default=25,
                    help="series per GPU batch; each is repeated --samples times (100 x 5 overflows an 8 GB card)")
    ap.add_argument("--out", default="data/research/edge")
    ap.add_argument("--reuse", action="store_true", help="report on the forecasts an earlier run stored; no inference")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = Path(a.model).name.lower()               # "NeoQuasar/Kronos-small" and a local folder path both give "kronos-small"
    pred_file, json_file = out / f"kronos_{tag}.parquet", out / f"kronos_{tag}.json"

    s = get_settings()
    end = date.fromisoformat(a.end) if a.end else date.today()
    wide = alpha.load_wide(s, date(2019, 1, 1), end)
    adj = alpha.adjust(wide)
    uni = alpha.universe(wide, adj, top_n=a.top)
    sessions, symbols = adj["p"].index, adj["p"].columns
    h = a.horizon
    t0 = time.time()

    if a.reuse and pred_file.exists():
        pred = pd.read_parquet(pred_file, columns=["date", "symbol", "kronos", "kronos_nolag"])
        pred["date"] = pd.to_datetime(pred["date"])
        old = json.loads(json_file.read_text(encoding="utf-8")) if json_file.exists() else {}
        meta = {k: old.get(k) for k in ("parameters_m", "device", "inference_min", "peak_gpu_gib")}
        print(f"reusing {len(pred):,} stored forecasts from {pred_file}")
    else:
        pred, meta = infer(a, adj, wide, uni)

    # realised returns and the comparison signals on the same stock-days
    f_lag = alpha.forward_returns(adj, h, lag=1)
    f_now = alpha.forward_returns(adj, h, lag=0)
    feats_w = alpha.build_features(wide, adj)
    look = lambda w: w.stack().rename("v")  # noqa: E731
    idx = pd.MultiIndex.from_frame(pred[["date", "symbol"]])
    pred["f5"] = look(f_lag).reindex(idx).to_numpy()
    pred["f5_nolag"] = look(f_now).reindex(idx).to_numpy()
    simple = ("rev_5", "ret_20", "max_20", "vol_20")
    for name in simple:
        pred[name] = look(feats_w[name]).reindex(idx).to_numpy()
    for t in ("f5", "f5_nolag"):
        pred["x_" + t] = pred[t] - pred.groupby("date")[t].transform("mean")
    scores_file = out / "scores.parquet"
    if scores_file.exists():
        gb = pd.read_parquet(scores_file)
        gb["date"] = pd.to_datetime(gb["date"])
        pred = pred.merge(gb[["date", "symbol", "score_f5"]].rename(columns={"score_f5": "gbm"}), on=["date", "symbol"], how="left")

    res = {"model": a.model, **meta, "lookback": a.lookback, "horizon": h, "samples": a.samples, "universe_top": a.top,
           "clean_from": a.clean_from, "from": str(pred["date"].min().date()), "to": str(pred["date"].max().date()), "periods": {}}
    cut = pd.Timestamp(a.clean_from)
    parts = (("after_release", pred[pred["date"] >= cut]), ("before_release", pred[pred["date"] < cut]), ("all", pred))
    for label, part in parts:
        if part.empty:
            continue
        block = {"days": int(part["date"].nunique()), "forecasts": int(len(part)), "from": str(part["date"].min().date()), "to": str(part["date"].max().date())}
        print(f"\n== {label}: {block['days']} signal days {block['from']} .. {block['to']}, {block['forecasts']} forecasts ==")
        for sig, tgt in (("kronos", "f5"), ("kronos_nolag", "f5_nolag"), ("gbm", "f5"), *((x, "f5") for x in simple)):
            if sig not in part or part[sig].notna().sum() < 500:
                continue
            ic = alpha.information_coefficient(part, sig, tgt)
            qs = alpha.quantile_spread(part, sig, tgt)
            block[sig] = {"target": tgt, "ic": ic, "quintiles": qs}
            print(f"  {sig:13} vs {tgt:9} IC {ic['ic']:+.4f} (t {ic['t']:+.1f}, {ic['positive_share']:.0%} > 0)  "
                  f"Q5-Q1 {qs['top_minus_bottom'] * 100:+.2f}% (t {qs['t']:+.1f})  buckets {[round(v * 100, 2) for v in qs['buckets']]}")
        # what the forecast resembles, and whether it adds anything next to the tree model
        others = [x for x in ("gbm", *simple) if x in part]
        rk = part.groupby("date")[["kronos", *others]].rank()
        block["rank_correlation"] = {x: float(rk["kronos"].groupby(part["date"]).corr(rk[x]).mean()) for x in others}
        print("  rank correlation of the Kronos forecast with: " + ", ".join(f"{k} {v:+.2f}" for k, v in block["rank_correlation"].items()))
        if "gbm" in part:
            fm = fama_macbeth(part, "x_f5", ["gbm", "kronos"])
            block["next_to_tree_model"] = fm
            if fm:
                print(f"  both in one regression ({fm['days']} days): tree model {fm['gbm']['coef'] * 100:+.2f}% (t {fm['gbm']['t']:+.1f}), "
                      f"Kronos {fm['kronos']['coef'] * 100:+.2f}% (t {fm['kronos']['t']:+.1f})")
        res["periods"][label] = block

    # ---- baskets: the stocks that got a forecast, top 20 by each score, rebuilt every signal day
    pred["member"] = 1.0
    frames = {"universe": alpha.to_wide(pred, "member", sessions, symbols), "kronos": alpha.to_wide(pred, "kronos", sessions, symbols)}
    if "gbm" in pred:
        frames["gbm"] = alpha.to_wide(pred, "gbm", sessions, symbols).where(frames["kronos"].notna())
    days = np.sort(pred["date"].unique())
    res["baskets"] = []
    print(f"\n== baskets of {BASKET}, rebuilt every {a.step} sessions, traded at the close after the signal ==")
    for label, start in (("after_release", pd.Timestamp(days[days >= np.datetime64(cut)][0]) if (days >= np.datetime64(cut)).any() else None),
                         ("all", pd.Timestamp(days[0]))):
        if start is None:
            continue
        for cost in (0.0, 15.0):
            run = lambda score, top: alpha.simulate(score, adj, hold=a.step, top=top, cost_bps=cost, offset=0, start=str(start.date()))  # noqa: E731
            bench = run(frames["universe"], None)["ret"]
            for name in ("kronos", "gbm"):
                if name not in frames:
                    continue
                r = run(frames[name], BASKET)
                perf = alpha.performance(r["ret"], bench)
                row = {"period": label, "from": str(start.date()), "score": name, "cost_bps": cost, "cagr": perf["cagr"], "bench_cagr": perf["bench_cagr"],
                       "excess": perf["excess"], "t": perf["t"], "max_drawdown": perf["max_drawdown"], "turnover_per_year": float(r["turnover"].mean() * 252)}
                res["baskets"].append(row)
                print(f"  {label:13} from {row['from']}  cost {cost / 100:.2f}%  {name:6} {perf['cagr']:+7.1%}  universe {perf['bench_cagr']:+7.1%}  "
                      f"excess {perf['excess']:+6.1%} (t {perf['t']:+.1f})  turnover {row['turnover_per_year']:.0f}x")

    pred.drop(columns=["member"]).to_parquet(pred_file, index=False)
    json_file.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {json_file} in {(time.time() - t0) / 60:.1f} min")


if __name__ == "__main__":
    main()
