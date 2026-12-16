"""Walk-forward lab of the v3 stock model: which feature blocks and which model rank BIST stocks best?

    python scripts/forecast3_lab.py --blocks price,price_extra --horizons 5,20 --protocol full \
        --name <run> [--models hgb,ridge,blend] [--sets "price;price+price_extra"] [--quick]

What is measured, and why it is set up this way:

* **Blocks.** ``price`` is ``alpha.build_features``; every other block is a module
  ``finsent.factors.<name>`` with ``NAMES`` and ``build(settings, wide, adj)`` returning sessions x
  symbols float32 frames whose row t is known at the close of t. A block that is missing or
  fails is reported and left out, so the lab runs with whichever blocks exist. Each block's
  output is cached (``--cache``) under a key of the last session and the source of the block,
  so a rerun skips the feature build and a changed block is rebuilt.
* **Block sets.** By default the cumulative prefixes of ``--blocks`` (price; price+price_extra;
  ...), so each added block is an ablation step. All sets are trained and scored on the same
  rows, which is what makes them comparable.
* **Features.** Every raw value plus its daily percentile among the panel's stocks (as
  ``alpha.feature_columns``; market-wide series, the same for every stock, get no percentile).
  The trees take NaN as it is; the ridge sees only percentiles, NaN filled with 0.5 (the middle).
* **Targets.** For h in --horizons: the return from close t+1 to close t+1+h (one-session entry
  lag), minus the day's universe mean, as a per-day gauss rank over the top-300 universe.
  ``beat`` (did the stock beat the BIST 100 over the same window) is kept for hit rates.
* **Universes.** U300 (top 300 by 60-day median traded value as of each day) trains every model
  and is the main evaluation; U200 is alpha's (and the basket's); UALL is every stock with 250
  sessions of history that traded that day: what the stock page shows.
* **Walk-forward.** The model of test year Y sees only rows whose label window ends before the
  first session of Y minus an embargo of h+5 sessions; training starts in 2010 and grows every
  year; training rows are thinned to every 5th (h=20) or 2nd (h=5) session. ``--protocol full``
  tests 2017..2026, ``recent`` 2023..2026 (fundamentals start in 2022 and ownership in 2021, so
  only the recent years can show what those blocks add).
* **Metrics.** Daily rank IC with a Newey-West t (lag h), by year, share of positive months;
  decile table (excess return, beat-the-index rate); top minus bottom decile; a top-20 basket on
  U200 held h sessions after 15 bp per side against the U200 equal-weight basket (alpha.simulate,
  averaged over the h possible start days); permutation importance on one test year and the
  univariate IC of every feature. For h=20 the existing production model (MySQL model_scores,
  read only) is evaluated the same way as the baseline to beat.

Results go to ~/finsent-data/models/research/forecast3/<name>/ (results.json, summary.md and
the out-of-sample scores as scores.parquet).
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import importlib
import inspect
import json
import logging
import os
import resource
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from finsent import alpha, f3lab
from finsent.config import get_settings

log = logging.getLogger("forecast3_lab")

OUT_ROOT = Path.home() / "finsent-data" / "models" / "research" / "forecast3"
DEFAULT_CACHE = Path(os.environ.get("FINSENT_F3_CACHE", Path(tempfile.gettempdir()) / "forecast3_cache"))
TRAIN_START = "2010-01-01"
LAG = 1
THIN = {5: 2, 20: 5}
PROTOCOLS = {"full": (2017, 2026), "recent": (2023, 2026)}
QUICK_YEARS = (2024, 2026)
SEEDS = (7, 11, 23)
# alpha-like trees, a little larger, with a strong leaf floor; max_features gives the seeds
# something to differ in (LightGBM's feature_fraction), otherwise three seeds fit one model
HGB = dict(max_iter=300, learning_rate=0.04, max_leaf_nodes=31, min_samples_leaf=2000,
           l2_regularization=1.0, early_stopping=False, max_features=0.7)
RIDGE_ALPHA = 10.0
BASKET, COST_BPS = 20, 15.0
PERM_SAMPLE_STEP = 3          # permutation importance: every 3rd session of the chosen year, U300 rows


def rss_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2


# --------------------------------------------------------------------------- feature blocks
def _block_source(name: str) -> str:
    """Text the cache key depends on: the block's module (alpha for price)."""
    mod = alpha if name == "price" else importlib.import_module(f"finsent.factors.{name}")
    return inspect.getsource(mod)


def _build_block(name: str, settings, wide: dict, adj: dict) -> dict[str, pd.DataFrame]:
    if name == "price":
        return alpha.build_features(wide, adj)
    mod = importlib.import_module(f"finsent.factors.{name}")
    out = mod.build(settings, wide, adj)
    names = tuple(getattr(mod, "NAMES", ()))
    if names and set(names) != set(out):
        log.warning("block %s: NAMES %s differ from the frames returned %s", name, sorted(names), sorted(out))
    return out


def _check(name: str, feats: dict, index: pd.Index, columns: pd.Index) -> dict[str, pd.DataFrame]:
    """The block interface: every frame on the price grid, float32. Misaligned frames are realigned
    with a warning rather than dropped, so one sloppy frame does not cost the run."""
    out = {}
    for k, f in feats.items():
        if not isinstance(f, pd.DataFrame):
            log.warning("block %s: %s is not a DataFrame, skipped", name, k)
            continue
        if not (f.index.equals(index) and f.columns.equals(columns)):
            log.warning("block %s: %s is not on the price grid, realigned", name, k)
            f = f.reindex(index=index, columns=columns)
        if f.dtypes.nunique() != 1 or f.dtypes.iloc[0] != np.float32:
            f = f.astype("float32")
        out[k] = f.replace([np.inf, -np.inf], np.nan)
    return out


def load_block(name: str, settings, wide: dict, adj: dict, cache: Path) -> dict[str, pd.DataFrame]:
    """A block's frames, from the cache when its key (last session, grid size, source hash) matches."""
    index, columns = wide["close"].index, wide["close"].columns
    key = {"block": name, "last_session": str(index[-1].date()), "n_sessions": len(index),
           "n_symbols": len(columns), "source": hashlib.sha1(_block_source(name).encode()).hexdigest()}
    pq, meta = cache / f"{name}.parquet", cache / f"{name}.json"
    if pq.exists() and meta.exists():
        try:
            if json.loads(meta.read_text()) == key:
                long = pd.read_parquet(pq)
                ri = index.get_indexer(pd.to_datetime(long["date"]))
                ci = columns.get_indexer(long["symbol"].astype(str))
                ok = (ri >= 0) & (ci >= 0)
                feats = {}
                for k in long.columns.drop(["date", "symbol"]):
                    a = np.full((len(index), len(columns)), np.nan, dtype="float32")
                    a[ri[ok], ci[ok]] = long[k].to_numpy(dtype="float32")[ok]
                    feats[k] = pd.DataFrame(a, index=index, columns=columns)
                log.info("block %s: %d features from the cache", name, len(feats))
                return feats
        except Exception as e:  # noqa: BLE001 - an unreadable cache is simply rebuilt
            log.warning("block %s: cache unreadable (%s), rebuilding", name, e)
    t0 = time.time()
    feats = _check(name, _build_block(name, settings, wide, adj), index, columns)
    log.info("block %s: %d features built in %.0f s (rss %.2f GB)", name, len(feats), time.time() - t0, rss_gb())
    names = list(feats)
    stack = np.stack([feats[k].to_numpy().ravel() for k in names], axis=1)
    keep = ~np.isnan(stack).all(axis=1)
    ri, ci = np.divmod(np.nonzero(keep)[0], len(columns))
    long = pd.DataFrame(stack[keep], columns=names)
    del stack
    long.insert(0, "symbol", pd.Categorical(columns.to_numpy()[ci].astype(str)))
    long.insert(0, "date", index.to_numpy()[ri])
    cache.mkdir(parents=True, exist_ok=True)
    tmp = pq.with_suffix(".parquet.tmp")
    long.to_parquet(tmp, index=False)
    os.replace(tmp, pq)
    meta.write_text(json.dumps(key))
    return feats


# --------------------------------------------------------------------------- panel
def by_session(flags: np.ndarray, like: pd.DataFrame) -> pd.DataFrame:
    """A per-session boolean spread over every symbol of ``like``."""
    return pd.DataFrame(np.broadcast_to(np.asarray(flags, dtype=bool)[:, None], like.shape).copy(),
                        index=like.index, columns=like.columns)


def build_panel(blocks: list[str], settings, wide: dict, adj: dict, cache: Path, horizons: list[int]) -> dict:
    """Universes, the feature matrix of every (day, stock) row in U300 or UALL since TRAIN_START,
    and the targets. Wide feature frames are dropped as soon as their columns are in the matrix."""
    sessions, symbols = wide["close"].index, wide["close"].columns
    u200 = alpha.universe(wide, adj, top_n=200)
    u300 = alpha.universe(wide, adj, top_n=300)
    close_ok = wide["close"].notna()
    uall = (close_ok.cumsum() >= 250) & (wide["volume_try"] > 0) & close_ok
    pmask = (u300 | uall) & by_session(np.asarray(sessions >= pd.Timestamp(TRAIN_START)), u300)
    rows, cols = np.nonzero(pmask.to_numpy())
    log.info("panel: %d rows (%d sessions x up to %d stocks)", len(rows), len(sessions), len(symbols))

    columns, block_of, raw_of, market = [], {}, {}, set()
    chunks: list[np.ndarray] = []
    used_blocks = []
    for b in blocks:
        try:
            feats = load_block(b, settings, wide, adj, cache)
        except Exception as e:  # noqa: BLE001 - another agent's block may be half written: report and go on
            log.warning("block %s left out: %s: %s", b, type(e).__name__, e)
            continue
        used_blocks.append(b)
        for k, f in feats.items():
            name = k if k not in raw_of else f"{b}.{k}"
            vals = f.to_numpy()[rows, cols]
            is_market = k in alpha.MARKET_FEATURES or float(np.nan_to_num(
                f.where(pmask).std(axis=1).to_numpy(), nan=0.0).max()) < 1e-9
            columns.append(name)
            chunks.append(vals.astype("float32"))
            block_of[name], raw_of[name] = b, name
            if is_market:
                market.add(name)
            else:
                cs = "cs_" + name
                columns.append(cs)
                chunks.append(f3lab.cs_rank(f, pmask).to_numpy()[rows, cols])
                block_of[cs], raw_of[cs] = b, name
        del feats
        gc.collect()
        log.info("block %s in the matrix: %d columns so far (rss %.2f GB)", b, len(columns), rss_gb())
    X = np.empty((len(rows), len(columns)), dtype="float32")
    for j, c in enumerate(chunks):
        X[:, j] = c
    del chunks
    gc.collect()

    targets = {}
    for h in horizons:
        fwd = alpha.forward_returns(adj, h, lag=LAG)
        idx_fwd = f3lab.index_forward(wide["index"], h, lag=LAG)
        beat = fwd.gt(idx_fwd, axis=0).astype("float32").where(fwd.notna())
        label = f3lab.gauss_rank(fwd, u300 & pmask)
        targets[h] = {"fwd": fwd, "beat": beat, "label": label.to_numpy()[rows, cols]}
    return {"rows": rows, "cols": cols, "X": X, "columns": columns, "block_of": block_of, "raw_of": raw_of,
            "market": market, "blocks": used_blocks, "sessions": sessions, "symbols": symbols,
            "u200": u200, "u300": u300, "uall": uall & pmask, "pmask": pmask, "targets": targets}


def block_sets(spec: str | None, blocks: list[str]) -> dict[str, list[str]]:
    """``--sets "price;price+fundamentals"`` or, by default, the cumulative prefixes of the blocks."""
    if spec:
        out = {}
        for s in spec.split(";"):
            parts = [p for p in s.strip().split("+") if p in blocks]
            if parts:
                out["+".join(parts)] = parts
        return out
    return {"+".join(blocks[:i + 1]): blocks[:i + 1] for i in range(len(blocks))}


# --------------------------------------------------------------------------- models
def fit_hgb(X, y, seed: int):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(**HGB, random_state=seed).fit(X, y)


def ridge_matrix(X: np.ndarray) -> np.ndarray:
    return np.where(np.isnan(X), np.float32(0.5), X)


def walk_forward(P: dict, sets: dict, horizons: list[int], years: range, models: list[str], seeds: tuple,
                 perm_year: int | None) -> tuple[dict, dict]:
    """Out-of-sample scores {(set, h, model): array over panel rows} and the models kept for the
    permutation test (first seed of each set and horizon, in ``perm_year``)."""
    from sklearn.linear_model import Ridge

    rows, X, columns = P["rows"], P["X"], P["columns"]
    sessions = P["sessions"]
    yr = sessions.year.to_numpy()[rows]
    in300 = P["u300"].to_numpy()[rows, P["cols"]]
    first_day = int(sessions.searchsorted(pd.Timestamp(TRAIN_START)))
    col_idx = {s: [j for j, c in enumerate(columns) if P["block_of"][c] in bl] for s, bl in sets.items()}
    rcol_idx = {s: [j for j in idx if columns[j].startswith("cs_")] for s, idx in col_idx.items()}
    need_hgb = "hgb" in models or "blend" in models
    need_ridge = "ridge" in models or "blend" in models
    scores, kept = {}, {}
    for h in horizons:
        y = P["targets"][h]["label"]
        ok = ~np.isnan(y) & in300
        for s in sets:
            for m in ("hgb", "ridge"):
                scores[(s, h, m)] = np.full(len(rows), np.nan, dtype="float32")
        for year in years:
            test = yr == year
            if not test.any():
                continue
            first_test = int(sessions.searchsorted(pd.Timestamp(f"{year}-01-01")))
            tr = f3lab.train_mask(rows, ok, first_test, h, THIN[h], lag=LAG, first_day=first_day)
            if tr.sum() < 20000:
                log.warning("h=%d %d: only %d training rows, skipped", h, year, tr.sum())
                continue
            Xtr, ytr, Xte = X[tr], y[tr], X[test]
            for s in sets:
                t0 = time.time()
                if need_hgb:
                    # a column with (almost) no values in this year's training rows (a block that starts later) is left
                    # out: the trees cannot bin it (sklearn raises on an all-NaN column)
                    ci = [j for j in col_idx[s] if np.isfinite(Xtr[:, j]).sum() >= 1000 and np.nanstd(Xtr[:, j]) > 0]
                    pred = np.zeros(int(test.sum()))
                    for k, seed in enumerate(seeds):
                        mdl = fit_hgb(Xtr[:, ci], ytr, seed)
                        pred += mdl.predict(Xte[:, ci]) / len(seeds)
                        if k == 0 and year == perm_year:
                            kept[(s, h)] = mdl
                    scores[(s, h, "hgb")][test] = pred
                if need_ridge and rcol_idx[s]:
                    rc = rcol_idx[s]
                    rm = Ridge(alpha=RIDGE_ALPHA).fit(ridge_matrix(Xtr[:, rc]), ytr)
                    scores[(s, h, "ridge")][test] = rm.predict(ridge_matrix(Xte[:, rc]))
                    if year == perm_year:
                        kept[(s, h, "ridge_coef")] = dict(zip([columns[j] for j in rc], rm.coef_.round(5).tolist()))
                log.info("h=%d %d %s: train %d rows (to %s), test %d rows, %.0f s (rss %.2f GB)", h, year, s,
                         int(tr.sum()), sessions[f3lab.last_train_day(first_test, h, LAG)].date(),
                         int(test.sum()), time.time() - t0, rss_gb())
            del Xtr, ytr, Xte
            gc.collect()
        for s in sets:
            if "blend" in models:
                a = f3lab.day_ranks(scores[(s, h, "hgb")], rows)
                b = f3lab.day_ranks(scores[(s, h, "ridge")], rows)
                scores[(s, h, "blend")] = (0.5 * a + 0.5 * b).astype("float32")
            for m in ("hgb", "ridge"):
                if m not in models:
                    scores.pop((s, h, m), None)
    return scores, kept


# --------------------------------------------------------------------------- evaluation
def period_mask(mask: pd.DataFrame, y0: int, y1: int) -> pd.DataFrame:
    yrs = mask.index.year
    return mask & by_session(np.asarray((yrs >= y0) & (yrs <= y1)), mask)


def evaluate(score_w: pd.DataFrame, P: dict, h: int, y0: int, y1: int, adj: dict, basket: bool = True) -> dict:
    """IC, deciles per universe and the U200 top-20 basket of one score frame."""
    fwd, beat = P["targets"][h]["fwd"], P["targets"][h]["beat"]
    out = {}
    for uname in ("u300", "u200", "uall"):
        m = period_mask(P[uname], y0, y1)
        ic = f3lab.daily_rank_ic(score_w, fwd, m)
        out[uname] = {"ic": f3lab.ic_summary(ic, h), "deciles": f3lab.decile_table(score_w, fwd, beat, m, 10, h)}
    if basket:
        start = f"{y0}-01-01"
        u = P["u200"]
        sc = score_w.where(u)
        main = alpha.simulate_tranches(sc, adj, hold=h, top=BASKET, cost_bps=COST_BPS, start=start)
        bench = P.setdefault("_bench", {}).get((h, y0))
        if bench is None:
            bench = alpha.simulate_tranches(u.astype(float).where(u), adj, hold=h, top=None, cost_bps=COST_BPS, start=start)
            P["_bench"][(h, y0)] = bench
        perf = alpha.performance(main["ret"], bench["ret"])
        out["basket_u200"] = {k: perf.get(k) for k in ("cagr", "bench_cagr", "excess", "t", "ir", "max_drawdown",
                                                         "years_ahead", "years_total", "by_year")}
        out["basket_u200"]["turnover_per_year"] = float(main["turnover"].sum() / perf["years"]) if perf else None
    return out


def univariate(P: dict, h: int, y0: int, y1: int) -> dict:
    """Daily rank IC (every 5th session) of each raw feature against the h-day return on U300."""
    fwd = P["targets"][h]["fwd"]
    m = period_mask(P["u300"], y0, y1)
    keep = np.zeros(len(m), dtype=bool)
    keep[::5] = True
    m = m & by_session(keep, m)
    out = {}
    for j, c in enumerate(P["columns"]):
        if c.startswith("cs_") or c in P["market"]:
            continue
        w = f3lab.to_wide(P["X"][:, j], P["rows"], P["cols"], P["sessions"], P["symbols"])
        ic = f3lab.daily_rank_ic(w, fwd, m)
        if ic.empty:
            out[c] = {"block": P["block_of"][c], "ic": None, "n_days": 0}
            continue
        out[c] = {"block": P["block_of"][c], "ic": round(float(ic.mean()), 4),
                  "t": round(float(ic.mean() / ic.std(ddof=1) * np.sqrt(len(ic))), 2) if len(ic) > 2 else None,
                  "n_days": int(len(ic)),
                  "by_year": {int(y): round(float(v), 4) for y, v in ic.groupby(ic.index.year).mean().items()}}
    return out


def permutation(P: dict, kept: dict, sets: dict, horizons: list[int], year: int, seed: int = 0) -> dict:
    """Drop in mean daily rank IC when one raw feature (with its percentile) is shuffled, for the
    first-seed tree model of ``year``, on U300 rows of every 3rd session of that year."""
    rows, cols, X = P["rows"], P["cols"], P["X"]
    sessions = P["sessions"]
    in300 = P["u300"].to_numpy()[rows, cols]
    pick = (sessions.year.to_numpy()[rows] == year) & in300 & (rows % PERM_SAMPLE_STEP == 0)
    out = {}
    rng = np.random.default_rng(seed)
    for h in horizons:
        fwd = P["targets"][h]["fwd"].to_numpy()[rows[pick], cols[pick]]
        day = rows[pick]
        for s, bl in sets.items():
            mdl = kept.get((s, h))
            if mdl is None:
                continue
            ci = [j for j, c in enumerate(P["columns"]) if P["block_of"][c] in bl]
            Xs = X[pick][:, ci].copy()
            names = [P["columns"][j] for j in ci]
            base = f3lab.panel_ic(mdl.predict(Xs), fwd, day)
            groups: dict[str, list[int]] = {}
            for k, n in enumerate(names):
                groups.setdefault(P["raw_of"][n], []).append(k)
            res = {}
            for g, ks in groups.items():
                Xp = Xs.copy()
                perm = rng.permutation(len(Xp))
                Xp[:, ks] = Xs[perm][:, ks]
                res[g] = round(base - f3lab.panel_ic(mdl.predict(Xp), fwd, day), 4)
            out[f"{s}|h{h}"] = {"year": year, "rows": int(pick.sum()), "base_ic": round(base, 4),
                                "drop": dict(sorted(res.items(), key=lambda kv: -kv[1]))}
    return out


def read_baseline(settings, sessions: pd.Index, symbols: pd.Index) -> pd.DataFrame | None:
    """alpha's production scores (MySQL model_scores, SELECT only) as a sessions x symbols frame."""
    try:
        from finsent import mysql_sink

        conn = mysql_sink.open_connection(settings)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT trade_date, symbol, score FROM model_scores")
                data = cur.fetchall()
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - the lab runs without the serving database too
        log.warning("baseline: model_scores not read (%s)", str(e)[:200])
        return None
    d = pd.DataFrame(list(data), columns=["date", "symbol", "score"])
    d["date"] = pd.to_datetime(d["date"])
    d["score"] = d["score"].astype("float32")
    w = d.pivot(index="date", columns="symbol", values="score").reindex(index=sessions, columns=symbols)
    log.info("baseline: %d model_scores rows, %s..%s", len(d), d["date"].min().date(), d["date"].max().date())
    return w.astype("float32")


# --------------------------------------------------------------------------- report
def _p(v, nd=3, pct=False):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "-"
    return f"{100 * v:.{max(nd - 2, 1)}f}%" if pct else f"{v:.{nd}f}"


def summary_md(res: dict) -> str:
    L = [f"# forecast3 lab: {res['name']}", "",
         f"protocol {res['protocol']} (test years {res['test_years'][0]}..{res['test_years'][1]}), blocks used: "
         f"{', '.join(res['blocks_used'])}; sets: {', '.join(res['sets'])}; seeds {res['seeds']}; "
         f"run {res['run_seconds'] / 60:.1f} min, peak RSS {res['peak_rss_gb']:.2f} GB.", "",
         "Rank IC = daily Spearman vs the h-session return from close t+1; t = Newey-West (lag h). "
         "D10-D1 = top minus bottom decile excess return per h sessions. Basket = top 20 of U200, "
         "held h sessions, 15 bp per side, vs U200 equal weight (annual excess, weekly-block t). "
         "baseline_model_scores (alpha's production model) only scores its own top-200 universe, so its "
         "U300 / UALL columns are measured on those ~200 stocks: compare it on the U200 column.", ""]
    for h in res["horizons"]:
        L += [f"## h = {h}", "",
              "| set | model | IC U300 | t | pos. months | D10-D1 | D10 excess | D10 beat idx | D1 beat idx | IC U200 | IC UALL | basket excess | t | yrs ahead |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for key, r in res["results"].items():
            s, hh, m = key.split("|")
            if int(hh[1:]) != h:
                continue
            u = r["u300"]
            dec = u["deciles"]["buckets"]
            b = r.get("basket_u200") or {}
            L.append(f"| {s} | {m} | {_p(u['ic'].get('ic'))} | {_p(u['ic'].get('t_nw'), 1)} | "
                     f"{_p(u['ic'].get('pos_months'), 2)} | {_p(u['deciles']['top_minus_bottom'], 4, True)} | "
                     f"{_p(dec[-1]['excess'], 4, True)} | {_p(dec[-1]['beat_index'], 2)} | {_p(dec[0]['beat_index'], 2)} | "
                     f"{_p(r['u200']['ic'].get('ic'))} | {_p(r['uall']['ic'].get('ic'))} | "
                     f"{_p(b.get('excess'), 3, True)} | {_p(b.get('t'), 1)} | {b.get('years_ahead', '-')}/{b.get('years_total', '-')} |")
        L += ["", f"IC by year (U300), h = {h}:", ""]
        keys = [k for k in res["results"] if k.split("|")[1] == f"h{h}"]
        years = sorted({y for k in keys for y in res["results"][k]["u300"]["ic"].get("by_year", {})})
        L += ["| set / model | " + " | ".join(str(y) for y in years) + " |", "|---|" + "---|" * len(years)]
        for k in keys:
            by = res["results"][k]["u300"]["ic"].get("by_year", {})
            s, _, m = k.split("|")
            L.append(f"| {s} / {m} | " + " | ".join(_p(by.get(y)) for y in years) + " |")
        L.append("")
    if "perm" in res and res["perm"]:
        L += ["## Permutation importance (drop in mean daily IC, U300 sample)", ""]
        for k, p in res["perm"].items():
            top = list(p["drop"].items())[:15]
            L.append(f"- {k} ({p['year']}, {p['rows']} rows, base IC {p['base_ic']}): " +
                     ", ".join(f"{n} {v:+.4f}" for n, v in top))
        L.append("")
    if res.get("univariate"):
        for h, uv in res["univariate"].items():
            L += [f"## Univariate IC, h = {h} (U300, every 5th session, test years)", "",
                  "| feature | block | IC | t |", "|---|---|---|---|"]
            for n, v in sorted(uv.items(), key=lambda kv: -abs(kv[1].get("ic") or 0)):
                L.append(f"| {n} | {v['block']} | {_p(v.get('ic'))} | {_p(v.get('t'), 1)} |")
            L.append("")
    return "\n".join(L)


# --------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--blocks", default="price")
    ap.add_argument("--sets", default=None, help='e.g. "price;price+fundamentals" (default: cumulative prefixes)')
    ap.add_argument("--horizons", default="5,20")
    ap.add_argument("--protocol", choices=sorted(PROTOCOLS), default="full")
    ap.add_argument("--models", default="hgb,ridge,blend")
    ap.add_argument("--name", required=True)
    ap.add_argument("--quick", action="store_true", help="one seed, test years 2024..2026")
    ap.add_argument("--cache", default=str(DEFAULT_CACHE))
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--no-baseline", action="store_true")
    ap.add_argument("--no-scores", action="store_true", help="do not write scores.parquet")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    from threadpoolctl import threadpool_limits

    threadpool_limits(a.threads)
    t_start = time.time()
    blocks = [b.strip() for b in a.blocks.split(",") if b.strip()]
    horizons = [int(x) for x in a.horizons.split(",")]
    models = [m.strip() for m in a.models.split(",")]
    y0, y1 = QUICK_YEARS if a.quick else PROTOCOLS[a.protocol]
    if a.quick and a.protocol == "recent":
        y0 = max(y0, PROTOCOLS["recent"][0])
    seeds = SEEDS[:1] if a.quick else SEEDS
    out_dir = OUT_ROOT / a.name
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    wide = alpha.load_wide(settings, alpha.DATA_START, date.today())
    adj = alpha.adjust(wide)
    log.info("prices: %s x %s, last session %s (rss %.2f GB)", *wide["close"].shape, wide["close"].index[-1].date(), rss_gb())
    P = build_panel(blocks, settings, wide, adj, Path(a.cache), horizons)
    sets = block_sets(a.sets, P["blocks"])
    if not sets:
        log.error("no block could be loaded")
        return 1
    # permutation year: the last test year whose labels are all known (the current year's are not)
    perm_year = min(y1, P["sessions"][-1].year - 1)
    scores, kept = walk_forward(P, sets, horizons, range(y0, y1 + 1), models, seeds, perm_year)

    results = {}
    sessions, symbols = P["sessions"], P["symbols"]
    rows, cols = P["rows"], P["cols"]
    for (s, h, m), v in scores.items():
        w = f3lab.to_wide(v, rows, cols, sessions, symbols)
        results[f"{s}|h{h}|{m}"] = evaluate(w, P, h, y0, y1, adj)
        log.info("evaluated %s h=%d %s: IC U300 %.4f", s, h, m, results[f"{s}|h{h}|{m}"]["u300"]["ic"].get("ic", np.nan))
    if 20 in horizons and not a.no_baseline:
        base = read_baseline(settings, sessions, symbols)
        if base is not None:
            results["baseline_model_scores|h20|alpha"] = evaluate(base, P, 20, y0, y1, adj)
            del base
    perm = permutation(P, kept, sets, horizons, perm_year)
    uni = {h: univariate(P, h, y0, y1) for h in horizons}
    ridge_coef = {f"{k[0]}|h{k[1]}": v for k, v in kept.items() if len(k) == 3}

    if not a.no_scores:
        test = (sessions.year.to_numpy()[rows] >= y0) & (sessions.year.to_numpy()[rows] <= y1)
        df = pd.DataFrame({"date": sessions.to_numpy()[rows[test]],
                           "symbol": pd.Categorical(symbols.to_numpy()[cols[test]].astype(str)),
                           "u200": P["u200"].to_numpy()[rows[test], cols[test]],
                           "u300": P["u300"].to_numpy()[rows[test], cols[test]]})
        for (s, h, m), v in scores.items():
            df[f"{s}|h{h}|{m}"] = v[test]
        df.to_parquet(out_dir / "scores.parquet", index=False)
        del df

    res = {"name": a.name, "protocol": a.protocol, "quick": a.quick, "test_years": [y0, y1], "horizons": horizons,
           "blocks_requested": blocks, "blocks_used": P["blocks"], "sets": list(sets), "models": models,
           "seeds": list(seeds), "hgb_params": HGB, "ridge_alpha": RIDGE_ALPHA, "thin": THIN, "lag": LAG,
           "embargo": "h+5 sessions", "train_start": TRAIN_START,
           "last_session": str(sessions[-1].date()), "n_panel_rows": int(len(rows)),
           "features": {c: P["block_of"][c] for c in P["columns"]},
           "results": results, "perm": perm, "univariate": uni, "ridge_coef": ridge_coef,
           "run_seconds": round(time.time() - t_start, 1), "peak_rss_gb": round(rss_gb(), 2)}
    (out_dir / "results.json").write_text(json.dumps(res, indent=1, default=float))
    md = summary_md(res)
    (out_dir / "summary.md").write_text(md)
    print(md)
    log.info("done in %.1f min, peak RSS %.2f GB -> %s", res["run_seconds"] / 60, res["peak_rss_gb"], out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
