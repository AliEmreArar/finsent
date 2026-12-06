"""Direction forecasts (v2): relate each stock's current set-up to the history of the
whole market and estimate where it is more likely to go over 1 / 5 / 20 trading days.

What is predicted, per horizon h:

* ``p_up``     - P(close in h days > close today)                     ("absolute")
* ``p_beat``   - P(stock return over h days > BIST 100 return)        ("relative")
* ``rank_pct`` - where today's ``p_beat`` sits among all stocks today (0 = worst, 1 = best)

Models: gradient-boosted trees (``HistGradientBoostingClassifier``) on ~40
features - momentum and short-term reversal at several lengths, volatility,
liquidity (Amihud, turnover), size, 60-day beta and residual momentum, distance
to highs/averages, RSI/Bollinger/MACD, market regime (index momentum and
volatility, USD/TRY) - plus each feature's cross-sectional percentile on the
day. Probabilities are calibrated with isotonic regression fitted on the year
that precedes the model's use (time-respecting, no look-ahead).

Research (walk-forward over 2022-2026, four yearly folds; see
docs/forecast_research.md) chose this set-up: versus v1 it raised the daily rank
IC from ~0.05-0.08 to ~0.10-0.11, and showed that nearest-past-day "analogs" have
no out-of-sample skill (AUC ~0.50-0.52) - they are therefore shown as context
only and never enter the probabilities.

Days within reach of a corporate action (|daily move| > 25 %, i.e. splits / bonus
issues in the unadjusted history) are excluded from targets and analogs.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date

import numpy as np
import pandas as pd

from . import market, model_files
from .config import Settings

log = logging.getLogger(__name__)

VERSION = "v2"
HORIZONS = (1, 5, 20)
PATH_DAYS = 20
N_ANALOGS = 20
TRAIN_START = "2008-01-01"
BASE = ["ret_5", "ret_20", "ret_60", "rel_20", "vol_20", "rsi_14", "macd_n", "bb_pos",
        "d_sma50", "d_sma200", "vol_ratio", "pos_52w", "idx_ret_5", "idx_ret_20"]
EXT = BASE + ["ret_1", "ret_3", "ret_120", "ret_250", "mom_12_1", "max_ret_20", "min_ret_20",
              "vol_60", "vol_ratio_20_60", "amihud_20", "turnover_20", "log_mcap", "log_price",
              "idx_vol_20", "idx_ret_60", "usd_ret_5", "usd_ret_20", "beta_60", "resid_ret_20",
              "dist_hi_252", "up_days_20", "dow"]
CS = ["ret_1", "ret_5", "ret_20", "ret_60", "ret_250", "mom_12_1", "vol_20", "vol_60", "rsi_14",
      "bb_pos", "d_sma50", "d_sma200", "vol_ratio", "pos_52w", "max_ret_20", "amihud_20",
      "turnover_20", "log_mcap", "beta_60", "resid_ret_20", "dist_hi_252"]
FEATURES = EXT + [f"cs_{f}" for f in CS]
ANALOG_FEATURES = ["ret_5", "ret_20", "ret_60", "rel_20", "rsi_14", "bb_pos", "d_sma50",
                   "d_sma200", "vol_ratio", "vol_20"]
PARAMS = dict(max_iter=200, learning_rate=0.03, max_leaf_nodes=15, min_samples_leaf=3000,
              l2_regularization=5.0, early_stopping=False, random_state=7)
TARGETS = {"abs": "fwd_{h}", "beat": "xs_{h}"}
DISCLAIMER = ("Olasılıksal bir tahmindir: tüm BIST hisselerinin 2008'den bu yana verisiyle eğitilmiş "
              "bir model kullanılır ve isabeti sınırlıdır. Yatırım tavsiyesi değildir.")
RETRAIN_DAYS = 7       # the models are trained again once the saved ones were trained on a day this far back
AUC_SLACK = 0.02       # a new model whose mean holdout AUC is this much under the saved one's does not replace it
HOLDOUT_SHARE = 0.5    # ... nor one whose holdout has under this share of the saved one's rows (a history cut short)


# --------------------------------------------------------------------------- features
def _roll(g, col: str, w: int, fn: str, mp: int | None = None):
    return g[col].transform(lambda s: getattr(s.rolling(w, min_periods=mp or max(2, w // 2)), fn)())


def _market_days(df: pd.DataFrame) -> pd.DataFrame:
    """Market-wide features per day (index and USD/TRY), the same for every stock."""
    idx = df.groupby("trade_date")["bist100"].median().sort_index()
    usd = df.groupby("trade_date")["usd_try"].median().sort_index().ffill()
    idx_r = idx.pct_change()
    day = pd.DataFrame({
        "idx_ret_5": idx / idx.shift(5) - 1, "idx_ret_20": idx / idx.shift(20) - 1,
        "idx_ret_60": idx / idx.shift(60) - 1, "idx_vol_20": idx_r.rolling(20).std(),
        "usd_ret_5": usd / usd.shift(5) - 1, "usd_ret_20": usd / usd.shift(20) - 1, "idx_r1": idx_r,
    })
    for h in HORIZONS:
        day[f"idx_fwd_{h}"] = idx.shift(-h) / idx - 1
    return day


def build_features(df: pd.DataFrame, chunk_symbols: int | None = None, dtype: str = "float64") -> pd.DataFrame:
    """Features, forward returns and excess returns per (symbol, day).

    Everything except the cross-sectional percentiles is computed per stock, so with
    ``chunk_symbols`` the stocks are processed that many at a time and each piece is stored as
    ``dtype`` before the next one starts. The full history at float64 width does not fit next to
    itself in the pipeline container (5 GB); in pieces of 80 stocks as float32 it needs about half."""
    df = df.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
    for c in df.columns:
        if c not in ("symbol", "trade_date", "source", "open_is_estimated"):
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    day = _market_days(df)
    if not chunk_symbols:
        out = _symbol_features(df, day)
    else:
        symbols = df["symbol"].drop_duplicates().to_list()
        bounds = df.groupby("symbol", sort=False).size().cumsum().to_numpy()
        parts, lo = [], 0
        for k in range(chunk_symbols, len(symbols) + chunk_symbols, chunk_symbols):
            hi = int(bounds[min(k, len(symbols)) - 1])
            part = _symbol_features(df.iloc[lo:hi].copy(), day)
            num = part.select_dtypes("float64").columns
            parts.append(part.astype({c: dtype for c in num}))
            lo = hi
        del df
        out = pd.concat(parts, ignore_index=True)
        del parts
    for f in CS:
        out[f"cs_{f}"] = out.groupby("trade_date")[f].rank(pct=True).astype(dtype)
    for h in HORIZONS:
        out[f"xs_{h}"] = out[f"fwd_{h}"] - out[f"idx_fwd_{h}"]
    return out


def _symbol_features(df: pd.DataFrame, day: pd.DataFrame) -> pd.DataFrame:
    """The per-stock part of ``build_features`` for rows sorted by (symbol, day)."""
    g = df.groupby("symbol", sort=False)
    c = df["close"]
    df["ret_1"] = c / g["close"].shift(1) - 1
    for k in (3, 5, 20, 60, 120, 250):
        df[f"ret_{k}"] = c / g["close"].shift(k) - 1
    df["mom_12_1"] = g["close"].shift(20) / g["close"].shift(250) - 1
    for h in HORIZONS:
        df[f"fwd_{h}"] = g["close"].shift(-h) / c - 1
    df = df.join(day, on="trade_date")
    c = df["close"]
    df["rel_20"] = df["ret_20"] - df["idx_ret_20"]
    g = df.groupby("symbol", sort=False)

    df["vol_20"] = _roll(g, "ret_1", 20, "std", 15)
    df["vol_60"] = _roll(g, "ret_1", 60, "std", 40)
    df["vol_ratio_20_60"] = df["vol_20"] / df["vol_60"]
    df["max_ret_20"] = _roll(g, "ret_1", 20, "max", 15)
    df["min_ret_20"] = _roll(g, "ret_1", 20, "min", 15)
    df["up_days_20"] = g["ret_1"].transform(lambda s: (s > 0).astype(float).rolling(20, min_periods=15).mean())
    avg_vol = g["volume_try"].transform(lambda s: s.rolling(20, min_periods=10).mean().shift(1))
    df["vol_ratio"] = np.log1p(df["volume_try"] / avg_vol.replace(0, np.nan))
    df["amihud_20"] = np.log1p(1e9 * (df["ret_1"].abs() / df["volume_try"].replace(0, np.nan))
                               .groupby(df["symbol"]).transform(lambda s: s.rolling(20, min_periods=10).mean()))
    df["turnover_20"] = np.log((avg_vol / df["market_cap_try"]).replace(0, np.nan))
    df["log_mcap"] = np.log(df["market_cap_try"].replace(0, np.nan))
    df["log_price"] = np.log(c)
    hi = _roll(g, "high", 252, "max", 60)
    lo = _roll(g, "low", 252, "min", 60)
    df["pos_52w"] = (c - lo) / (hi - lo).replace(0, np.nan)
    df["dist_hi_252"] = c / hi - 1
    df["macd_n"] = df["macd_hist"] / c
    df["bb_pos"] = (c - df["bb_lower"]) / (df["bb_upper"] - df["bb_lower"]).replace(0, np.nan)
    df["d_sma50"] = c / df["sma_50"] - 1
    df["d_sma200"] = c / df["sma_200"] - 1
    m_ri = df.groupby("symbol")["idx_r1"].transform(lambda s: s.rolling(60, min_periods=40).mean())
    cov = (df["ret_1"] * df["idx_r1"]).groupby(df["symbol"]).transform(
        lambda s: s.rolling(60, min_periods=40).mean()) - _roll(g, "ret_1", 60, "mean", 40) * m_ri
    var = df.groupby("symbol")["idx_r1"].transform(lambda s: s.rolling(60, min_periods=40).var())
    df["beta_60"] = (cov / var).clip(-3, 5)
    df["resid_ret_20"] = df["ret_20"] - df["beta_60"] * df["idx_ret_20"]
    df["dow"] = df["trade_date"].dt.dayofweek.astype(float)

    jump = (df["ret_1"].abs() > 0.25).astype(float)
    back = jump.groupby(df["symbol"]).transform(lambda s: s.rolling(60, min_periods=1).max())
    ahead = jump.groupby(df["symbol"]).transform(lambda s: s[::-1].rolling(PATH_DAYS + 1, min_periods=1).max()[::-1])
    df["clean"] = (back == 0) & (ahead == 0)
    df[EXT] = df[EXT].replace([np.inf, -np.inf], np.nan)
    return df


# --------------------------------------------------------------------------- models
class CalibratedModel:
    """Gradient-boosted classifier + isotonic calibration fitted on a later, disjoint period."""

    def __init__(self, clf, iso):
        self.clf, self.iso = clf, iso

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        raw = self.clf.predict_proba(X)[:, 1]
        # isotonic output is a step function; a tiny raw term keeps the ranking within steps
        return np.clip(self.iso.predict(raw) + (raw - 0.5) * 1e-3, 0.0, 1.0)


# The saved models name this class by its module. Run as ``python -m finsent.forecast`` the module
# is "__main__", and a file written that way could not be read by the DAG (the forecast task of
# 30 Nov 2026 failed on it). The class always gives the package path, and ``_load_models`` reads a
# file written under the other name.
CalibratedModel.__module__ = "finsent.forecast"


def _load_models(path):
    import sys

    import joblib

    main = sys.modules.get("__main__")
    if main is not None and not hasattr(main, "CalibratedModel"):
        main.CalibratedModel = CalibratedModel
    return joblib.load(path)


def complete(trained) -> bool:
    """Whether a set of models holds what a forecast needs: per target and horizon a model and its holdout figures, and the day it was trained on."""
    try:
        return bool(trained["as_of"]) and all(h in trained["models"][t] and "auc" in trained["metrics"][t][h] for t in TARGETS for h in HORIZONS)
    except (KeyError, TypeError):
        return False


def load_models(path) -> dict | None:
    """The saved models, or None when there are none to forecast with: no file, a file that cannot
    be read (a save that was cut short left two bytes once), or one that lacks a model."""
    trained = model_files.load(path, _load_models)
    if trained is not None and not complete(trained):
        log.warning("%s lacks a model or its figures: it counts as missing", getattr(path, "name", path))
        return None
    return trained


def model_age_days(trained: dict, today: date) -> int:
    """Days since the day the models were trained on (what they know), not since their file was written."""
    return (today - date.fromisoformat(str(trained["as_of"])[:10])).days


def _mean_auc(trained: dict) -> float:
    return float(np.mean([trained["metrics"][t][h]["auc"] for t in TARGETS for h in HORIZONS]))


def worse(new, old: dict | None) -> str | None:
    """Why ``new`` must not take the place of the saved models ``old``; None when it may. A set
    that is not whole never does. Beside a saved one: not one trained on an earlier day, not one
    whose holdout is far smaller (the price history was cut short), not one that tells up from
    down clearly worse on its holdout (a week more of data does not move the figure that far)."""
    if not complete(new):
        return "the new models are not complete"
    if old is None:
        return None
    if str(new["as_of"])[:10] < str(old["as_of"])[:10]:
        return f"trained on {new['as_of']}, the saved models on {old['as_of']}"
    for t in TARGETS:
        for h in HORIZONS:
            n, had = new["metrics"][t][h].get("n_test") or 0, old["metrics"][t][h].get("n_test") or 0
            if n < HOLDOUT_SHARE * had:
                return f"the holdout of {t} {h} has {n} rows, the saved models' had {had}: the price history looks cut short"
    a, b = _mean_auc(new), _mean_auc(old)
    if not np.isfinite(a) or a < b - AUC_SLACK:
        return f"mean holdout AUC {a:.3f}, the saved models' {b:.3f}"
    return None


def save_models(trained: dict, path, old: dict | None = None, force: bool = False) -> str | None:
    """Writes the models (whole or not at all) unless they are ``worse`` than the saved ones
    ``old``; ``force`` writes a complete set anyway. Returns why they were not written, or None."""
    why = worse(trained, old)
    if why and (not force or not complete(trained)):
        log.warning("forecast: the new models were not saved: %s", why)
        return why
    model_files.dump(trained, path)
    return None


def _fit_calibrated(fit: pd.DataFrame, cal: pd.DataFrame, ycol: str) -> CalibratedModel:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.isotonic import IsotonicRegression

    clf = HistGradientBoostingClassifier(**PARAMS).fit(fit[FEATURES], fit[ycol])
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.02, y_max=0.98).fit(
        clf.predict_proba(cal[FEATURES])[:, 1], cal[ycol])
    return CalibratedModel(clf, iso)


def _metrics(y: np.ndarray, p: np.ndarray, base_train: float, dates: pd.Series, ret: np.ndarray) -> dict:
    from sklearn.metrics import roc_auc_score

    brier = float(np.mean((p - y) ** 2))
    tmp = pd.DataFrame({"d": dates.to_numpy(), "p": p, "r": ret, "y": y})
    ic = tmp.groupby("d").apply(lambda x: x["p"].corr(x["r"], method="spearman") if len(x) > 20 else np.nan).dropna()
    q = tmp.groupby("d")["p"].rank(pct=True)
    return {"auc": float(roc_auc_score(y, p)), "accuracy": float(((p > 0.5) == y).mean()),
            "base_rate": float(y.mean()), "brier": brier,
            "brier_skill": float(1 - brier / np.mean((base_train - y) ** 2)),
            "rank_ic": float(ic.mean()) if len(ic) else None,
            "top_decile_hit": float(tmp.loc[q >= 0.9, "y"].mean()),
            "bottom_decile_hit": float(tmp.loc[q <= 0.1, "y"].mean()),
            "n_test": int(len(y))}


def train_models(feat: pd.DataFrame, as_of: pd.Timestamp | None = None, mlflow_log: bool = True) -> dict:
    """Per target and horizon: a holdout evaluation on the last year, then the production model.

    holdout:    fit < T-2y-gap  | calibrate [T-2y, T-1y-gap) | test [T-1y, T)
    production: fit < T-1y-gap  | calibrate [T-1y, T)
    """
    as_of = as_of or feat["trade_date"].max()
    # one slim float32 frame (features + targets only) instead of copying the wide frame per model
    tcols = [t.format(h=h) for t in TARGETS.values() for h in HORIZONS]
    keep = feat["clean"] & (feat["trade_date"] >= TRAIN_START)
    base = feat.loc[keep, ["symbol", "trade_date"]].join(feat.loc[keep, FEATURES + tcols].astype("float32"))
    models, metrics = {}, {}
    for tgt, tmpl in TARGETS.items():
        for h in HORIZONS:
            rcol, ycol = tmpl.format(h=h), f"y_{tgt}_{h}"
            d = base[base[rcol].notna()]
            d = d.assign(**{ycol: (d[rcol] > 0).astype("float32")})
            gap = pd.Timedelta(days=int(h * 1.5) + 2)
            year = pd.Timedelta(days=365)
            last = d["trade_date"].max()
            thin = lambda x: x[x.groupby("symbol").cumcount() % 3 == 0]  # noqa: E731 - less overlap
            ev = _fit_calibrated(thin(d[d["trade_date"] < last - 2 * year - gap]),
                                 d[(d["trade_date"] >= last - 2 * year) & (d["trade_date"] < last - year - gap)], ycol)
            te = d[d["trade_date"] >= last - year]
            p = ev.predict(te[FEATURES])
            m = _metrics(te[ycol].to_numpy(), p, float(d[d["trade_date"] < last - year][ycol].mean()),
                         te["trade_date"], te[rcol].to_numpy())
            metrics.setdefault(tgt, {})[h] = m
            log.info("forecast %s h=%d holdout %s", tgt, h, {k: round(v, 4) if isinstance(v, float) else v for k, v in m.items()})
            models.setdefault(tgt, {})[h] = _fit_calibrated(
                thin(d[d["trade_date"] < last - year - gap]), d[d["trade_date"] >= last - year], ycol)
    out = {"models": models, "metrics": metrics, "as_of": str(as_of.date() if hasattr(as_of, "date") else as_of)}
    if mlflow_log and os.environ.get("MLFLOW_TRACKING_URI"):
        try:
            import mlflow
            mlflow.set_experiment(os.environ.get("FINSENT_FORECAST_EXPERIMENT", "finsent-forecast"))
            with mlflow.start_run(run_name=f"direction_{VERSION}_{date.today()}"):
                mlflow.log_params({"version": VERSION, "n_features": len(FEATURES), "train_start": TRAIN_START,
                                   "horizons": ",".join(map(str, HORIZONS)), **{f"gb_{k}": v for k, v in PARAMS.items()},
                                   "calibration": "isotonic, previous year", "holdout": "last 365 days"})
                for tgt, by_h in metrics.items():
                    for h, m in by_h.items():
                        mlflow.log_metrics({f"{tgt}_h{h}_{k}": v for k, v in m.items() if isinstance(v, (int, float))})
        except Exception as e:  # noqa: BLE001 - tracking must never break forecasting
            log.warning("mlflow logging failed: %s", e)
    return out


# --------------------------------------------------------------------------- analogs (context only)
def find_analogs(sym_feat: pd.DataFrame, k: int = N_ANALOGS, gap: int = 10) -> pd.DataFrame | None:
    """Nearest past days of the same stock. Shown for context; not used in the probabilities."""
    s = sym_feat.reset_index(drop=True)
    today = s.iloc[-1][ANALOG_FEATURES].astype(float)
    if today.isna().any():
        return None
    hist = s.iloc[: max(0, len(s) - 60)]
    hist = hist[hist["clean"]].dropna(subset=ANALOG_FEATURES + [f"fwd_{PATH_DAYS}"])
    if len(hist) < 200:
        return None
    mu, sd = hist[ANALOG_FEATURES].mean(), hist[ANALOG_FEATURES].std().replace(0, 1)
    dist = np.sqrt((((hist[ANALOG_FEATURES] - mu) / sd - (today - mu) / sd) ** 2).sum(axis=1))
    picked: list[int] = []
    for i in dist.sort_values().index:
        if all(abs(i - j) >= gap for j in picked):
            picked.append(i)
        if len(picked) == k:
            break
    out = hist.loc[picked].copy()
    out["distance"] = dist.loc[picked]
    closes = s["close"].to_numpy()
    out["path"] = [list(closes[i: i + PATH_DAYS + 1] / closes[i] - 1) for i in out.index]
    return out


# --------------------------------------------------------------------------- assembly
def _pct(v: float) -> str:
    return f"%{v * 100:+.1f}".replace(".", ",")


def _explain(today: pd.Series, horizons: list[dict]) -> str:
    bits = []
    if pd.notna(today.get("ret_20")):
        bits.append(f"son 20 günde {_pct(today['ret_20'])}")
    if pd.notna(today.get("rsi_14")):
        r = today["rsi_14"]
        bits.append(f"RSI {r:.0f} ({'aşırı satım' if r < 30 else 'aşırı alım' if r > 70 else 'nötr'})")
    if pd.notna(today.get("d_sma200")):
        bits.append("200 günlük ortalamanın " + ("üzerinde" if today["d_sma200"] > 0 else "altında"))
    text = ("Hisse şu an " + ", ".join(bits) + ".") if bits else ""
    h5 = next((h for h in horizons if h["days"] == 5), None)
    if h5 and h5.get("rank_pct") is not None:
        r = h5["rank_pct"]
        where = ("en güçlü %10'luk dilimde" if r >= 0.9 else "üst çeyrekte" if r >= 0.75 else
                 "en zayıf %10'luk dilimde" if r <= 0.1 else "alt çeyrekte" if r <= 0.25 else "ortalarda")
        text += f" Model bugün 1 haftalık görünümde hisseyi tüm BIST hisseleri arasında {where} sıralıyor."
    return text.strip()


def forecast_frame(today_rows: pd.DataFrame, models: dict) -> pd.DataFrame:
    """Probabilities for every symbol on its latest day, plus the cross-sectional rank."""
    out = today_rows[["symbol"]].copy()
    for tgt in TARGETS:
        for h in HORIZONS:
            out[f"p_{tgt}_{h}"] = models[tgt][h].predict(today_rows[FEATURES])
    for h in HORIZONS:
        out[f"rank_{h}"] = out[f"p_beat_{h}"].rank(pct=True)
    return out


def forecast_symbol(sym_feat: pd.DataFrame, probs: pd.Series, metrics: dict) -> dict:
    s = sym_feat.sort_values("trade_date")
    today = s.iloc[-1]
    analogs = find_analogs(s)
    horizons = []
    for h in HORIZONS:
        ma, mb = metrics["abs"][h], metrics["beat"][h]
        rec = {"days": h, "p_up": float(probs[f"p_abs_{h}"]), "p_beat": float(probs[f"p_beat_{h}"]),
               "rank_pct": float(probs[f"rank_{h}"]),
               "model_auc": ma["auc"], "beat_auc": mb["auc"],
               "top_decile_hit": mb["top_decile_hit"], "bottom_decile_hit": mb["bottom_decile_hit"]}
        if analogs is not None:
            fwd = analogs[f"fwd_{h}"].dropna()
            rec.update({"analog_up_share": float((fwd > 0).mean()), "analog_median": float(fwd.median()),
                        "analog_n": int(len(fwd))})
        rec["median_return"] = rec.get("analog_median")
        rec["basis"] = (f"Endeksi geçme olasılığı %{rec['p_beat'] * 100:.0f} · bugün hisselerin "
                        f"%{rec['rank_pct'] * 100:.0f}'inden daha iyi sıralanıyor")
        horizons.append(rec)
    payload = {
        "version": VERSION,
        "as_of": str(pd.Timestamp(today["trade_date"]).date()),
        "close": float(today["close"]),
        "horizons": horizons,
        "explanation": _explain(today, horizons),
        "model": {"name": "HistGradientBoosting + isotonic (mutlak ve endekse göre)",
                  "metrics": {t: {str(h): m for h, m in by.items()} for t, by in metrics.items()}},
        "analogs_note": "Benzer geçmiş durumlar yalnızca bağlam içindir; geriye dönük testte tahmin gücü gösteremedi.",
        "disclaimer": DISCLAIMER,
    }
    if analogs is not None:
        paths = np.array(list(analogs["path"]))
        payload["analogs"] = [{"date": str(pd.Timestamp(d).date()), "distance": round(float(x), 3),
                               "path": [round(v, 4) for v in p]}
                              for d, x, p in zip(analogs["trade_date"], analogs["distance"], analogs["path"])]
        payload["analog_median"] = [round(float(v), 4) for v in np.median(paths, axis=0)]
    return payload


def stock_ranges(raw: pd.DataFrame, settings: Settings, refresh_study: bool = True) -> dict:
    """Volatility bands per symbol (``stock_range``). The walk-forward coverage study is redone when
    the direction model retrains (weekly) or is missing. Failures only drop the bands."""
    from . import stock_range

    study_file = range_study_path(settings)
    try:
        d = stock_range.stock_rows(raw)
        study = model_files.read_json(study_file)
        if refresh_study or not study:
            study = _range_study(d, study_file)
        return stock_range.compute(d, study)
    except Exception as e:  # noqa: BLE001 - bands are optional; never block the direction forecast
        log.warning("stock ranges failed: %s", e)
        return {}


def range_study_path(settings: Settings):
    return model_path(settings).parent / "stock_range_study.json"


def _range_study(d: pd.DataFrame, study_file) -> dict:
    """The walk-forward coverage study over a ``stock_range`` frame, kept in its file with the day it reaches."""
    from . import stock_range

    study = stock_range.walk_forward(d)
    study["as_of"] = str(d["trade_date"].max().date())
    model_files.write_json(study_file, study, indent=1)
    log.info("stock range study: %s", {h: round(r["coverage_90"], 3) for h, r in study.items() if isinstance(r, dict)})
    return study


def range_study(settings: Settings, as_of: date | None = None) -> dict:
    """The coverage study alone (the weekly job): prices from the local stores, the study file, nothing else."""
    from . import stock_range

    raw = market.extract_market(settings, date(2004, 1, 1), as_of or date.today())
    study = _range_study(stock_range.stock_rows(raw[["symbol", "trade_date", "close", "bist100", "source"]]), range_study_path(settings))
    return {"as_of": study["as_of"], "coverage_90": {h: round(r["coverage_90"], 3) for h, r in study.items() if isinstance(r, dict)}}


def _release_memory() -> None:
    """Free what was just dropped and hand it back to the OS (glibc keeps freed arenas otherwise, so
    the next large allocation is added on top of memory the process no longer uses)."""
    import gc

    gc.collect()
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):      # not glibc (Windows, macOS, musl): nothing to do
        pass


def model_path(settings: Settings):
    from pathlib import Path

    return Path(settings.market_updates_path).parent.parent / "models" / f"forecast_{VERSION}.joblib"


def run(settings: Settings, as_of: date | None = None, symbols: list[str] | None = None,
        predict_only: bool = False, retrain_after_days: int | None = None, write: bool = True,
        force_save: bool = False) -> dict:
    """Train (or load), evaluate and write one forecast per active symbol to MySQL (``forecasts``).

    ``predict_only`` uses the saved models; without usable ones (none, or a file that cannot be
    read) the models are trained here all the same, so a forecast is never lost to a missing
    file. ``retrain_after_days`` decides instead: train when the saved models were trained on a
    day that far back. New models take the saved ones' place only when they are not ``worse``
    (``force_save``: also then); otherwise the saved ones stay and make the forecast.
    ``write`` false trains and saves without making or writing a forecast (``train``)."""
    import gc

    from . import mysql_sink

    end = as_of or date.today()
    path = model_path(settings)
    saved = load_models(path)
    if saved is None:
        predict_only = False
    elif retrain_after_days is not None:
        predict_only = model_age_days(saved, end) < retrain_after_days
    raw = market.extract_market(settings, date(2004, 1, 1), end)
    refresh_study = not predict_only
    # The price ranges need four columns. They are computed further down, once the wide feature
    # frame has been slimmed: doing both at full width pushed the job past the container's 5 GB.
    slim = raw[["symbol", "trade_date", "close", "bist100", "source"]].copy()
    raw = raw.drop(columns=[c for c in ("bb_mid", "macd", "macd_signal", "pct_change", "source") if c in raw])
    _release_memory()
    feat = build_features(raw, chunk_symbols=80, dtype="float32")
    del raw
    _release_memory()
    kept = None
    if predict_only:
        trained = saved
        log.info("loaded models from %s (trained %s)", path, trained.get("as_of"))
    else:
        trained = train_models(feat)
        kept = save_models(trained, path, saved, force=force_save)
        if kept:                               # the new ones are not used either: the forecast comes from the saved models
            if saved is None:
                raise RuntimeError(f"no models to forecast with: {kept}")
            trained = saved
    made = {"trained": not predict_only and not kept, "model_as_of": str(trained["as_of"])[:10], **({"model_kept": kept} if kept else {})}
    if not write:
        summary = {"version": VERSION, **made,
                   "holdout": {t: {str(h): {k: round(v, 4) for k, v in m.items() if isinstance(v, float)}
                                   for h, m in by.items()} for t, by in trained["metrics"].items()}}
        log.info("forecast models: %s", summary)
        return summary
    # keep only what prediction and analogs need (the wide frame is ~2 GB)
    need = list(dict.fromkeys(["symbol", "trade_date", "close", "clean", *FEATURES, *ANALOG_FEATURES,
                               *[f"fwd_{h}" for h in HORIZONS]]))
    feat = feat[need]
    gc.collect()
    num_cols = [c for c in need if c not in ("symbol", "trade_date", "clean")]
    feat[num_cols] = feat[num_cols].astype("float32")
    _release_memory()
    ranges = stock_ranges(slim, settings, refresh_study=refresh_study)
    del slim
    _release_memory()
    last_day = feat["trade_date"].max()
    latest = feat[feat["trade_date"] == feat.groupby("symbol")["trade_date"].transform("max")]
    latest = latest[latest["trade_date"] >= last_day - pd.Timedelta(days=7)]
    probs = forecast_frame(latest, trained["models"]).set_index("symbol")
    wanted = set(symbols) if symbols else set(probs.index)
    rows = []
    for sym, g in feat[feat["symbol"].isin(wanted & set(probs.index))].groupby("symbol"):
        try:
            p = forecast_symbol(g, probs.loc[sym], trained["metrics"])
            if sym in ranges:
                p["ranges"] = ranges[sym]
            rows.append((sym, p))
        except Exception as e:  # noqa: BLE001 - one bad symbol must not stop the batch
            log.warning("forecast %s failed: %s", sym, e)
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.executemany("REPLACE INTO forecasts (symbol, as_of, payload) VALUES (%s, %s, %s)",
                        [(s, p["as_of"], json.dumps(p, ensure_ascii=False, default=float)) for s, p in rows])
    summary = {"version": VERSION, "symbols": len(rows), "as_of": str(last_day.date()),
               "ranges": sum("ranges" in p for _, p in rows), **made,
               "holdout": {t: {str(h): {k: round(v, 4) for k, v in m.items() if isinstance(v, float)}
                               for h, m in by.items()} for t, by in trained["metrics"].items()}}
    log.info("forecast run: %s", summary)
    summary["written"] = [s for s, _ in rows]
    return summary


def prune(settings: Settings, symbols: list[str], before: date, batch: int = 100, limit: int = 500) -> int:
    """Removes the forecasts of ``symbols`` made on a day before ``before``; returns how many rows.

    Every page and tool reads a symbol's newest forecast only, and a day's rows are 8.6 MB: left
    alone the table would fill a small database in two years. Only symbols that were just given a
    new forecast are named, so a symbol's last forecast is never the one removed. The rows are
    found by primary key (symbol, then the day): no scan of the table. Small transactions, a few
    megabytes each: a distributed database bounds the size of one."""
    from . import mysql_sink

    removed = 0
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        for i in range(0, len(symbols), batch):
            part = symbols[i:i + batch]
            marks = ", ".join(["%s"] * len(part))
            while True:
                got = cur.execute(f"DELETE FROM forecasts WHERE symbol IN ({marks}) AND as_of < %s LIMIT {int(limit)}", (*part, before))
                conn.commit()
                removed += got
                if got < limit:
                    break
    return removed


def train(settings: Settings, as_of: date | None = None, force_save: bool = False) -> dict:
    """Train the models on the history up to ``as_of`` and save them; no forecast is made or
    written (the weekly job: the next evening's forecast uses them)."""
    return run(settings, as_of=as_of, predict_only=False, write=False, force_save=force_save)


def _main() -> None:
    import argparse

    from .config import get_settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols")
    ap.add_argument("--predict-only", action="store_true", help="reuse the saved models instead of retraining")
    a = ap.parse_args()
    out = run(get_settings(), symbols=a.symbols.split(",") if a.symbols else None, predict_only=a.predict_only)
    out.pop("written", None)               # 628 codes: the count is in "symbols"
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    # Run as ``python -m finsent.forecast`` this file is the module "__main__", a second copy beside
    # the package's own: models trained in it could not be saved (pickle looks ``CalibratedModel`` up
    # under its package name and finds another class object). The work is done by the package's copy.
    # (``finsent forecast-now`` is the command to use.)
    from finsent import forecast as _package

    _package._main()
