"""Stock forecast v3: where each BIST stock stands today against the others, over 1 week and 1 month.

Why it replaced v2 (2026-12-16). The v2 card led with an absolute "▲ Yükseliş / ▼ Düşüş" arrow from a model whose
probabilities were calibrated on the previous year: in a falling year every stock came out "▼ Düşüş" (615 of 630 on
2026-12-15), the 20-day probability was one number for all stocks (0.4037), and the rank next to it came from a
second model, so a stock could be "en güçlü %10" and "▼ Düşüş %41" at once. Whether the whole market rises is close
to unforecastable (Welch & Goyal); what a model can do here is order the stocks (rank IC ~0.10, docs/forecast_v3.md).
So v3 says one thing, from one model per horizon: this stock's percentile among today's stocks, and what history says
of that percentile.

The model (chosen in scripts/forecast3_lab.py, results in docs/forecast_v3.md):
- Features: alpha.build_features (price, liquidity, volatility, momentum) and finsent.factors.price_extra (residual
  momentum, betas, lottery-ness, turnover, trend quality, seasonality); each raw value and its daily cross-sectional
  percentile. (fundamentals and ownership exist as blocks; they did not help: see BLOCKS.)
- Label: the gauss-ranked return from close t+1 over h sessions (h = 5, 20), among the 300 most traded stocks.
- Yearly walk-forward, as alpha: the model of year Y is trained on rows whose label ended before Y (with an embargo of
  h+5 sessions) and is never refitted; today's score comes from the current year's model. The scores every past
  year's model gave its own year are the evidence: the IC by year and, for each percentile, how often such stocks beat
  BIST 100 and by how much they beat the day's average. The page shows those, never a number fitted on the same rows.
- HistGradientBoosting (3 seeds) plus a ridge on the percentiles; the score per horizon is ``MODEL``.

What the payload says per horizon: ``rank_pct`` (0..1, 1 = best), ``bucket`` (the decile's past beat-the-index rate
and mean excess return, out of sample), ``p_beat`` (the same rate smoothed over 20 percentile bins, monotone),
``base_beat`` (all stocks), ``reliability`` from the out-of-sample rank IC of the last three years, and ``show``
false when that IC is not clearly positive (the page then says there is no reliable signal). ``drivers``: the
features that push the stock's score up and down most, by the ridge's coefficients (a linear reading of the model,
said so on the page).
"""
from __future__ import annotations

import gc
import json
import logging
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import alpha, f3lab
from .config import Settings

log = logging.getLogger(__name__)

VERSION = "v3"
# Fundamentals and ownership/KAP blocks (finsent.factors) were tested on 2023-2026 and did not raise the rank IC on
# top of these (20 days: 0.115 without, 0.110-0.112 with; their history starts 2021-22): docs/forecast_v3.md.
BLOCKS = ("price", "price_extra")
HORIZONS = (5, 20)
# per horizon: "hgb" (the trees) or "blend" (50/50 of the trees' and the ridge's daily percentiles); the best rank IC
# of the lab's 2023-2026 test: 5 days hgb 0.104, 20 days blend 0.115 (U300)
MODEL = {5: "hgb", 20: "blend"}
FIRST_YEAR = 2017                    # the first walk-forward year: the evidence starts here
TRAIN_START = "2010-01-01"
LAG = 1
THIN = {5: 2, 20: 5}
SEEDS = (7, 11, 23)
HGB = dict(max_iter=300, learning_rate=0.04, max_leaf_nodes=31, min_samples_leaf=2000, l2_regularization=1.0,
           early_stopping=False, max_features=0.7)
RIDGE_ALPHA = 10.0
TOP_N = 300
MIN_TRAIN = 20000                    # fewer training rows than this: no model for the year
P_BINS = 20
RECENT_YEARS = 3                     # reliability: the out-of-sample IC of the last three full or partial years
EVIDENCE_DAYS = 7                    # the evidence is recomputed when older than this (or when a model is new)
DISCLAIMER = ("Göreli bir sıralamadır: hissenin bugün diğer BIST hisseleri arasındaki yerini ve geçmişte bu "
              "sıradaki hisselerin ne yaptığını gösterir; fiyatın yükseleceğini ya da düşeceğini söylemez. "
              "Yatırım tavsiyesi değildir.")


def status_path(settings: Settings) -> Path:
    """A small JSON beside the model file (the evidence's day and IC): read without loading the models."""
    return model_path(settings).with_suffix(".json")


def model_path(settings: Settings) -> Path:
    from . import forecast

    return Path(forecast.model_path(settings)).parent / "forecast_v3.joblib"


# --------------------------------------------------------------------------- data
def load_block(name: str, settings, wide: dict, adj: dict) -> dict[str, pd.DataFrame]:
    if name == "price":
        return alpha.build_features(wide, adj)
    import importlib

    mod = importlib.import_module(f"finsent.factors.{name}")
    feats = mod.build(settings, wide, adj)
    idx, cols = wide["close"].index, wide["close"].columns
    out = {}
    for k, f in feats.items():
        if not f.index.equals(idx) or not f.columns.equals(cols):
            f = f.reindex(index=idx, columns=cols)
        out[k] = f.astype("float32").replace([np.inf, -np.inf], np.nan)
    return out


def prepare(settings: Settings, end: date, blocks=BLOCKS) -> dict:
    """Prices, universes, the feature matrix of every (session, stock) row in the 300 most traded or in every stock
    with a year of history (since TRAIN_START), and the labels. A block that fails is left out (and said)."""
    wide = alpha.load_wide(settings, alpha.DATA_START, end)
    adj = alpha.adjust(wide)
    sessions, symbols = wide["close"].index, wide["close"].columns
    u300 = alpha.universe(wide, adj, top_n=TOP_N)
    close_ok = wide["close"].notna()
    uall = (close_ok.cumsum() >= 250) & (wide["volume_try"] > 0) & close_ok
    since = np.asarray(sessions >= pd.Timestamp(TRAIN_START))
    pmask = (u300 | uall) & pd.DataFrame(np.broadcast_to(since[:, None], u300.shape).copy(), index=sessions, columns=symbols)
    rows, cols = np.nonzero(pmask.to_numpy())
    columns, raw_of, chunks, used, failed = [], {}, [], [], {}
    for b in blocks:
        try:
            feats = load_block(b, settings, wide, adj)
        except Exception as e:  # noqa: BLE001 - one block down (a database away) must not stop the forecast
            log.warning("forecast3: block %s left out: %s: %s", b, type(e).__name__, e)
            failed[b] = f"{type(e).__name__}: {str(e)[:200]}"
            continue
        used.append(b)
        for k, f in feats.items():
            name = k if k not in raw_of else f"{b}.{k}"
            columns.append(name)
            raw_of[name] = name
            chunks.append(f.to_numpy()[rows, cols].astype("float32"))
            market = k in alpha.MARKET_FEATURES or float(np.nan_to_num(f.where(pmask).std(axis=1).to_numpy(), nan=0.0).max()) < 1e-9
            if not market:
                columns.append("cs_" + name)
                raw_of["cs_" + name] = name
                chunks.append(f3lab.cs_rank(f, pmask).to_numpy()[rows, cols])
        del feats
        gc.collect()
    X = np.empty((len(rows), len(columns)), dtype="float32")
    for j, c in enumerate(chunks):
        X[:, j] = c
    del chunks
    gc.collect()
    targets = {}
    for h in HORIZONS:
        fwd = alpha.forward_returns(adj, h, lag=LAG)
        idx_fwd = f3lab.index_forward(wide["index"], h, lag=LAG)
        beat = fwd.gt(idx_fwd, axis=0).astype("float32").where(fwd.notna())
        label = f3lab.gauss_rank(fwd, u300 & pmask)
        excess = fwd.where(pmask)
        excess = excess.sub(excess.mean(axis=1), axis=0)
        targets[h] = {"label": label.to_numpy()[rows, cols], "fwd": fwd.to_numpy()[rows, cols].astype("float32"),
                      "excess": excess.to_numpy()[rows, cols].astype("float32"),
                      "beat": beat.to_numpy()[rows, cols].astype("float32")}
    log.info("forecast3: %d rows x %d columns, blocks %s", len(rows), len(columns), used)
    return {"wide": wide, "adj": adj, "rows": rows, "cols": cols, "X": X, "columns": columns, "raw_of": raw_of,
            "blocks": used, "failed": failed, "sessions": sessions, "symbols": symbols,
            "in300": u300.to_numpy()[rows, cols], "targets": targets}


# --------------------------------------------------------------------------- models
def usable(X: np.ndarray, idx: list[int]) -> list[int]:
    """The columns with values in these rows (a block that starts later is empty in early years: trees cannot bin it)."""
    return [j for j in idx if np.isfinite(X[:, j]).sum() >= 1000 and float(np.nanstd(X[:, j])) > 0]


def fit_year(P: dict, year: int, h: int) -> dict | None:
    """The models of ``year`` at horizon ``h``: trained on rows whose label ended before the year (embargo h+5)."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge

    sessions = P["sessions"]
    first_test = int(sessions.searchsorted(pd.Timestamp(f"{year}-01-01")))
    first_day = int(sessions.searchsorted(pd.Timestamp(TRAIN_START)))
    y = P["targets"][h]["label"]
    ok = ~np.isnan(y) & P["in300"]
    tr = f3lab.train_mask(P["rows"], ok, first_test, h, THIN[h], lag=LAG, first_day=first_day)
    if tr.sum() < MIN_TRAIN:
        return None
    Xtr, ytr = P["X"][tr], y[tr]
    cols = usable(Xtr, list(range(len(P["columns"]))))
    trees = [HistGradientBoostingRegressor(**HGB, random_state=s).fit(Xtr[:, cols], ytr) for s in SEEDS]
    rcols = [j for j in cols if P["columns"][j].startswith("cs_")]
    ridge = Ridge(alpha=RIDGE_ALPHA).fit(np.where(np.isnan(Xtr[:, rcols]), np.float32(0.5), Xtr[:, rcols]), ytr)
    last = sessions[min(len(sessions) - 1, f3lab.last_train_day(first_test, h, LAG))]
    log.info("forecast3: model %d h=%d: %d rows to %s, %d columns", year, h, int(tr.sum()), last.date(), len(cols))
    return {"year": year, "h": h, "columns": [P["columns"][j] for j in cols], "trees": trees,
            "ridge_columns": [P["columns"][j] for j in rcols], "ridge": ridge, "rows": int(tr.sum()),
            "trained_to": str(last.date())}


def predict(m: dict, P: dict, sel: np.ndarray) -> np.ndarray:
    """``MODEL``'s score for the rows ``sel`` (a boolean mask) with the year model ``m``: the tree average, or the
    50/50 blend of its and the ridge's percentiles within each day."""
    pos = {c: j for j, c in enumerate(P["columns"])}
    X = P["X"][sel]
    t = np.mean([tr.predict(X[:, [pos[c] for c in m["columns"]]]) for tr in m["trees"]], axis=0)
    if MODEL[m["h"]] == "hgb":
        return t.astype("float32")
    R = X[:, [pos[c] for c in m["ridge_columns"]]]
    r = m["ridge"].predict(np.where(np.isnan(R), np.float32(0.5), R))
    day = P["rows"][sel]
    return ((f3lab.day_ranks(t, day) + f3lab.day_ranks(r, day)) / 2).astype("float32")


def ensure_models(saved: dict | None, P: dict, end: date) -> tuple[dict, bool]:
    """Every walk-forward year's models from FIRST_YEAR to ``end``'s year; a year already trained is kept (its rows
    and its evidence do not change), a missing one is trained. Models trained on another feature list are dropped."""
    models = dict((saved or {}).get("models") or {})
    if saved and saved.get("columns") != P["columns"]:
        log.info("forecast3: the feature list changed: every year is trained again")
        models = {}
    new = False
    for year in range(FIRST_YEAR, end.year + 1):
        for h in HORIZONS:
            if (year, h) not in models:
                m = fit_year(P, year, h)
                if m is not None:
                    models[(year, h)] = m
                    new = True
                gc.collect()
    return models, new


# --------------------------------------------------------------------------- evidence
def out_of_sample(models: dict, P: dict, h: int) -> np.ndarray:
    """Every row from FIRST_YEAR on scored by its own year's model (NaN where there is none)."""
    yr = P["sessions"].year.to_numpy()[P["rows"]]
    out = np.full(len(P["rows"]), np.nan, dtype="float32")
    for (year, hh), m in models.items():
        if hh != h:
            continue
        sel = yr == year
        if sel.any():
            out[sel] = predict(m, P, sel)
    return out


def evidence(models: dict, P: dict, end: date) -> dict:
    """Per horizon, from out-of-sample scores only: the rank IC by year and of the last RECENT_YEARS years (with its
    Newey-West t), the decile table among all stocks ranked (beat-the-index rate, mean excess over the day's
    average), the beat rate over P_BINS percentile bins made monotone, and the base beat rate."""
    from sklearn.isotonic import IsotonicRegression

    day = P["rows"]
    yr = P["sessions"].year.to_numpy()[day]
    out = {}
    for h in HORIZONS:
        s = out_of_sample(models, P, h)
        t = P["targets"][h]
        have = ~np.isnan(s)
        pct = pd.Series(s).groupby(day).rank(pct=True).to_numpy()
        known = have & ~np.isnan(t["fwd"])
        d = pd.DataFrame({"day": day[known], "year": yr[known], "s": s[known], "fwd": t["fwd"][known],
                          "excess": t["excess"][known], "beat": t["beat"][known], "pct": pct[known],
                          "in300": P["in300"][known]})
        u = d[d["in300"]]
        rk = u.groupby("day")[["s", "fwd"]].rank()
        ic_day = rk["s"].groupby(u["day"]).corr(rk["fwd"]).dropna()
        ic_year = ic_day.groupby(P["sessions"][ic_day.index.to_numpy()].year).mean()
        recent = ic_day[P["sessions"][ic_day.index.to_numpy()].year >= end.year - RECENT_YEARS + 1]
        d["dec"] = np.ceil(d["pct"] * 10).clip(1, 10).astype(int)
        dec = d.groupby(["day", "dec"])[["excess", "beat"]].mean().groupby("dec").mean()
        bins = np.ceil(d["pct"] * P_BINS).clip(1, P_BINS).astype(int)
        b = d.groupby(bins)["beat"].mean()
        n = d.groupby(bins).size()
        iso = IsotonicRegression(out_of_bounds="clip").fit((b.index.to_numpy() - 0.5) / P_BINS, b.to_numpy(), sample_weight=n.to_numpy())
        out[h] = {
            "ic_by_year": {int(k): round(float(v), 4) for k, v in ic_year.items()},
            "ic_recent": round(float(recent.mean()), 4) if len(recent) else None,
            "ic_recent_t": _r(f3lab.newey_west_t(recent, h)), "recent_from": end.year - RECENT_YEARS + 1,
            "ic_all": round(float(ic_day.mean()), 4), "ic_all_t": _r(f3lab.newey_west_t(ic_day, h)),
            "years": f"{int(d['year'].min())}–{int(d['year'].max())}", "days": int(d["day"].nunique()),
            "deciles": [{"decile": int(k), "excess": round(float(r["excess"]), 5), "beat": round(float(r["beat"]), 4)}
                        for k, r in dec.iterrows()],
            "p_bins": [round(float(v), 4) for v in iso.predict((np.arange(1, P_BINS + 1) - 0.5) / P_BINS)],
            "base_beat": round(float(d.groupby("day")["beat"].mean().mean()), 4),
        }
        log.info("forecast3: evidence h=%d: IC %s (t %s) recent %s (t %s)", h, out[h]["ic_all"], out[h]["ic_all_t"],
                 out[h]["ic_recent"], out[h]["ic_recent_t"])
    return out


def _r(v, nd: int = 2):
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(float(v), nd)


def reliability(ev: dict) -> tuple[str, bool]:
    """('güçlü' | 'orta' | 'zayıf', show): from the recent out-of-sample IC and its t."""
    ic, t = ev.get("ic_recent"), ev.get("ic_recent_t")
    if ic is None or t is None or ic <= 0.02 or t < 2:
        return "zayıf", False
    if ic >= 0.07 and t >= 3:
        return "güçlü", True
    return "orta", True


# --------------------------------------------------------------------------- words
# Plain Turkish for the features a person can read; the others still count in the model but are not named.
LABELS = {
    "rev_1": "son günün getirisi", "rev_5": "son 1 haftanın getirisi", "ret_20": "son 1 ayın getirisi", "ret_60": "son 3 ayın getirisi",
    "ret_120": "son 6 ayın getirisi", "ret_250": "son 1 yılın getirisi", "mom_12_1": "12 aylık momentum",
    "dist_hi": "52 haftalık zirveye yakınlık", "vol_20": "1 aylık oynaklık", "vol_60": "3 aylık oynaklık",
    "ivol_60": "hisseye özgü oynaklık", "range_20": "günlük fiyat aralığı", "rsi_14": "RSI",
    "log_liq": "işlem hacmi", "limup_20": "son ayki tavan sayısı", "limdn_20": "son ayki taban sayısı",
    "max_20": "son aydaki en büyük günlük yükseliş", "min_20": "son aydaki en büyük günlük düşüş",
    "vol_surge": "hacim artışı", "bb_pos": "Bollinger bandındaki yeri",
    "resid_mom": "endeksten bağımsız momentum", "max5_21": "piyango benzeri sıçramalar",
    "dimson_beta_252": "piyasa betası", "down_beta_252": "düşüşte piyasa betası", "usd_beta_252": "dolara duyarlılık",
    "turn_ratio": "hacmin yıllık ortalamaya oranı", "rsqr_20": "trendin düzgünlüğü", "seasonality": "mevsimsellik",
    "zero_vol_63": "işlem görmeyen gün oranı",
    "bm": "defter değeri / piyasa değeri (ucuzluk)", "ep": "kâr / piyasa değeri (ucuzluk)",
    "sp": "satışlar / piyasa değeri", "cfp": "nakit akışı / piyasa değeri", "ebitda_ev": "FAVÖK / firma değeri",
    "gp_a": "brüt kârlılık", "roe": "özsermaye kârlılığı", "accruals": "tahakkuklar (kârın nakde dönmeyen kısmı)",
    "asset_growth": "varlık büyümesi", "sales_growth_yoy": "satış büyümesi", "ni_growth_yoy": "kâr büyümesi",
    "leverage": "finansal borç oranı", "fscore": "Piotroski F-skoru", "sue": "son bilançodaki kâr sürprizi",
    "ear": "son bilanço açıklamasındaki fiyat tepkisi",
    "fund_pct": "yatırım fonlarının payı (takas)", "foreign_pct": "yabancı payı (takas)",
    "top5_pct": "ilk 5 saklamacının payı", "n_disclosures_20": "son ayki KAP bildirimi sayısı",
}


# Features that measure one thing over neighbouring windows. The ridge is fitted on all of them, and on such
# collinear inputs it splits one effect into a large positive and a large negative weight (12-month momentum up,
# the last year's return down: momentum less the last month's reversal). Named one by one, the two read as a
# contradiction; their pulls are summed and named once. Price-position indicators go with the returns of their own
# window: the 52-week high with the 3-12 month returns, RSI(14) and the Bollinger position (both 14-20 days) with the
# last month's return. The short and the 3-12 month groups stay apart: their windows barely overlap (mom_12_1 skips
# the last month on purpose) and a past month's reversal against a longer trend is a real, separate effect.
GROUPS = {
    "momentum": (("ret_60", "ret_120", "ret_250", "mom_12_1", "resid_mom", "dist_hi"), "orta-uzun vadeli momentum (3-12 ay)"),
    "short": (("rev_1", "rev_5", "ret_20", "rsi_14", "bb_pos"), "kısa vadeli getiri (son 1 günden 1 aya)"),
    "vol": (("vol_20", "vol_60", "ivol_60", "range_20"), "oynaklık"),
    "value": (("bm", "ep", "sp", "cfp", "ebitda_ev"), "ucuzluk (değerleme oranları)"),
}
GROUP_OF = {f: g for g, (members, _) in GROUPS.items() for f in members}


def drivers(m: dict, x: dict, k_up: int = 3, k_down: int = 2) -> dict:
    """The named features that raise and lower the stock's score most in the ridge (coefficient x (percentile − ½)),
    with the stock's percentile in each. ``x``: {column: value} of the stock's row. The members of a group (GROUPS)
    count as one driver: their pulls summed, their mean percentile; a group with one member present keeps that
    member's own name. So no group can be on both sides."""
    coef = dict(zip(m["ridge_columns"], m["ridge"].coef_))
    acc: dict[str, list] = {}           # key -> [summed pull, [percentiles], [raw features]]
    for c, w in coef.items():
        raw = c[3:]
        if raw not in LABELS:
            continue
        v = x.get(c)
        if v is None or not math.isfinite(v):
            continue
        a = acc.setdefault(GROUP_OF.get(raw, raw), [0.0, [], []])
        a[0] += float(w) * (v - 0.5)
        a[1].append(float(v))
        a[2].append(raw)
    parts = []
    for key, (pull, vs, raws) in acc.items():
        if len(raws) == 1:
            parts.append((pull, raws[0], LABELS[raws[0]], vs[0]))
        else:
            parts.append((pull, key, GROUPS[key][1], sum(vs) / len(vs)))
    parts.sort(key=lambda p: p[0])
    pick = lambda items: [{"key": k, "label": lab, "pct": round(v, 3)} for _, k, lab, v in items]  # noqa: E731
    return {"up": pick([p for p in reversed(parts) if p[0] > 0][:k_up]), "down": pick([p for p in parts if p[0] < 0][:k_down])}


def rank_words(p: float) -> str:
    if p >= 0.9:
        return "en üst %10"
    if p >= 0.75:
        return "üst çeyrek"
    if p <= 0.1:
        return "en alt %10"
    if p <= 0.25:
        return "alt çeyrek"
    return "orta bölge"


def rank_where(p: float) -> str:
    """rank_words in the locative ("üst çeyrekte")."""
    return {"en üst %10": "en üst %10'luk dilimde", "üst çeyrek": "üst çeyrekte", "en alt %10": "en alt %10'luk dilimde",
            "alt çeyrek": "alt çeyrekte", "orta bölge": "orta bölgede"}[rank_words(p)]


def side(d: dict) -> str:
    """A driver with the side the stock is on: a low value can be what lifts the score (a past loser's reversal)."""
    return f"{d['label']} ({'yüksek' if d['pct'] >= 0.5 else 'düşük'})"


def explain(hz: list[dict], drv: dict) -> str:
    main = next((h for h in hz if h["days"] == 20 and h["show"]), None) or next((h for h in hz if h["show"]), None)
    if main is None:
        return "Bu hisse için güvenilir bir sıralama sinyali yok."
    when = "1 aylık" if main["days"] == 20 else "1 haftalık"
    s = f"Model bugün hisseyi {when} görünümde tüm hisseler arasında {rank_where(main['rank_pct'])} görüyor."
    # the drivers are read off the 20-day model's linear part: they explain that rank, not the 5-day one (another model)
    if main["days"] != 20:
        return s
    if drv.get("up"):
        s += " 1 aylık sırasını yukarı çekenler: " + ", ".join(side(d) for d in drv["up"]) + "."
    if drv.get("down"):
        s += " Aşağı çekenler: " + ", ".join(side(d) for d in drv["down"]) + "."
    return s


# --------------------------------------------------------------------------- the day's forecast
def payloads(models: dict, ev: dict, P: dict, end: date) -> tuple[list[tuple[str, dict]], str]:
    """One payload per stock ranked on the last session (every stock with a year of history that traded)."""
    sessions, symbols = P["sessions"], P["symbols"]
    last = len(sessions) - 1
    day = sessions[last]
    sel = P["rows"] == last
    syms = symbols[P["cols"][sel]]
    close = P["wide"]["close"].iloc[last]
    per_h = {}
    for h in HORIZONS:
        m = models.get((day.year, h)) or max((v for (y, hh), v in models.items() if hh == h), key=lambda v: v["year"])
        s = predict(m, P, sel)
        per_h[h] = (pd.Series(s, index=syms).rank(pct=True), m)
    m20 = per_h[20][1]
    Xs = P["X"][sel]
    pos = {c: j for j, c in enumerate(P["columns"])}
    rc = [c for c in m20["ridge_columns"] if c[3:] in LABELS]
    out = []
    for i, sym in enumerate(syms):
        hz = []
        for h in HORIZONS:
            rk, _ = per_h[h]
            p = float(rk[sym])
            e = ev[h]
            label, show = reliability(e)
            dec = min(10, max(1, math.ceil(p * 10)))
            dd = next((r for r in e["deciles"] if r["decile"] == dec), None)
            hz.append({"days": h, "rank_pct": round(p, 4), "n_ranked": int(len(rk)), "decile": dec,
                       "p_beat": e["p_bins"][min(P_BINS, max(1, math.ceil(p * P_BINS))) - 1],
                       "bucket": {"beat": dd["beat"], "excess": dd["excess"]} if dd else None,
                       "base_beat": e["base_beat"], "ic": e["ic_recent"], "ic_t": e["ic_recent_t"],
                       "ic_years": e["recent_from"], "reliability": label, "show": show,
                       "top_decile_beat": e["deciles"][-1]["beat"], "bottom_decile_beat": e["deciles"][0]["beat"]})
        drv = drivers(m20, {c: float(Xs[i, pos[c]]) for c in rc})
        out.append((str(sym), {
            "version": VERSION, "as_of": str(day.date()), "close": _r(float(close.get(sym, np.nan)), 4),
            "horizons": hz, "drivers": drv, "explanation": explain(hz, drv),
            "model": {"name": "v3", "score": {str(k): v for k, v in MODEL.items()}, "blocks": P["blocks"], "trained_to": m20["trained_to"],
                      "evidence_years": ev[20]["years"], "ic_by_year": {str(h): ev[h]["ic_by_year"] for h in HORIZONS}},
            "disclaimer": DISCLAIMER}))
    return out, str(day.date())


def run(settings: Settings, as_of: date | None = None, write: bool = True, refresh_evidence: bool = False,
        symbols: list[str] | None = None) -> dict:
    """Make sure every year's models exist (training the missing ones), refresh the evidence when old, and write one
    v3 forecast (with the price ranges of stock_range) per stock ranked on the last session to ``forecasts``."""
    import joblib

    from . import forecast, market, mysql_sink

    end = as_of or date.today()
    path = model_path(settings)
    saved = None
    if path.exists():
        try:
            saved = joblib.load(path)
        except Exception as e:  # noqa: BLE001 - an unreadable file: everything is trained again
            log.warning("forecast3: %s unreadable (%s): training again", path, e)
    P = prepare(settings, end)
    if P["failed"]:
        # a missing block would change the feature list and retrain every year without it: keep yesterday's forecast
        raise RuntimeError(f"feature blocks failed: {P['failed']}")
    models, new = ensure_models(saved, P, end)
    ev = (saved or {}).get("evidence")
    ev_day = (saved or {}).get("evidence_as_of")
    behind = ev_day is not None and end < date.fromisoformat(ev_day)    # a back-dated run: the kept evidence knows later days
    if new or refresh_evidence or not ev or not ev_day or behind or (end - date.fromisoformat(ev_day)).days >= EVIDENCE_DAYS:
        ev, ev_day = evidence(models, P, end), str(end)
    if (new or ev_day != (saved or {}).get("evidence_as_of")) and not behind:   # never replace newer evidence with older
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        joblib.dump({"version": VERSION, "columns": P["columns"], "blocks": P["blocks"], "models": models,
                     "evidence": ev, "evidence_as_of": ev_day}, tmp)
        tmp.replace(path)
        status_path(settings).write_text(json.dumps({"version": VERSION, "evidence_as_of": ev_day, "blocks": P["blocks"],
                                                     "years": sorted({y for y, _ in models}),
                                                     "ic": {str(h): {k: ev[h][k] for k in ("ic_all", "ic_all_t", "ic_recent", "ic_recent_t")}
                                                            for h in HORIZONS}}, indent=1), encoding="utf-8")
    rows, day = payloads(models, ev, P, end)
    if symbols:
        rows = [(s, p) for s, p in rows if s in set(symbols)]
    summary = {"version": VERSION, "as_of": day, "symbols": len(rows), "blocks": P["blocks"], "failed_blocks": P["failed"],
               "new_models": new, "evidence_as_of": ev_day,
               "ic": {str(h): {"recent": ev[h]["ic_recent"], "t": ev[h]["ic_recent_t"], "all": ev[h]["ic_all"]} for h in HORIZONS}}
    if not write:
        return summary | {"rows": rows}
    del P
    gc.collect()
    raw = market.extract_market(settings, date(2004, 1, 1), end)
    slim = raw[["symbol", "trade_date", "close", "bist100", "source"]].copy()
    del raw
    gc.collect()
    ranges = forecast.stock_ranges(slim, settings, refresh_study=new)
    del slim
    for sym, p in rows:
        if sym in ranges:
            p["ranges"] = ranges[sym]
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.executemany("REPLACE INTO forecasts (symbol, as_of, payload) VALUES (%s, %s, %s)",
                        [(s, p["as_of"], json.dumps(p, ensure_ascii=False, default=float)) for s, p in rows])
    summary["ranges"] = sum("ranges" in p for _, p in rows)
    summary["written"] = [s for s, _ in rows]
    log.info("forecast3 run: %s", {k: v for k, v in summary.items() if k != "written"})
    return summary
