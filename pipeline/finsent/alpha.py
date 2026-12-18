"""Cross-sectional ranking of BIST stocks, tested the way it would have to be traded.

``forecast.py`` gives probabilities ("will this stock rise?"). This module asks a narrower and
harder question: *is there a rule that could have been followed with real orders and still beat
simply holding the same stocks?* What is different here:

* **Timing.** A signal exists only after the close of day t, so the position is opened at the
  close of day t+1 and returns are measured from there. Measured from the close of day t, a
  good part of any short-horizon signal is the bounce between bid and ask, which cannot be
  traded.
* **Universe.** Only the N most traded stocks *as of each day* - no thin stocks whose quoted
  price could not absorb an order, and no hindsight in the selection.
* **Corporate actions.** The history is unadjusted. Under the daily price limit a one-day move
  beyond +-25 % cannot be a real move, so it is treated as a split / bonus issue and its return
  is set to zero.
* **Fills.** A stock that closes locked at its upper limit cannot be bought at that close, one
  locked at the lower limit cannot be sold.
* **Evaluation.** Walk-forward: every model is fitted only on data that ends before the year it
  is tested on (minus a gap as long as the holding period). A portfolio is then simulated with
  turnover costs and compared with holding the whole universe in equal weights.

Wide frames (sessions x symbols, float32) keep 15 years of the market in a few hundred MB.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Settings

log = logging.getLogger(__name__)

JUMP = 0.25            # |daily move| beyond this is a corporate action, not a return
LIMIT = 0.095          # a close this far from the previous close, at the day's extreme, is a locked limit
MIN_SESSION_SYMBOLS = 50
MARKET_FEATURES = ["idx_ret_20", "idx_vol_20", "usd_ret_20"]
PARAMS = dict(max_iter=300, learning_rate=0.03, max_leaf_nodes=15, min_samples_leaf=300,
              l2_regularization=1.0, early_stopping=False, random_state=7)


# --------------------------------------------------------------------------- data
def load_wide(settings: Settings, start: date, end: date) -> dict:
    """Sessions x symbols frames for close / high / low / traded value, plus the index and USD/TRY."""
    q = ('SELECT symbol, date, close, high, low, volume_try, "BIST" AS bist100, usd_kur_price AS usd_try '
         "FROM model_data WHERE date >= ? AND date <= ?")
    hist = f"file:{settings.market_sqlite_path}?mode=ro"
    with sqlite3.connect(hist, uri=True) as conn:
        hist_end = date.fromisoformat(conn.execute("SELECT MAX(date) FROM model_data").fetchone()[0][:10])
        frames = [pd.read_sql_query(q, conn, params=[start.isoformat(), min(end, hist_end).isoformat() + "~"])]
    upd = Path(settings.market_updates_path)
    if end > hist_end and upd.exists():
        with sqlite3.connect(f"file:{upd}?mode=ro", uri=True) as conn:
            frames.append(pd.read_sql_query(
                q, conn, params=[(hist_end + timedelta(days=1)).isoformat(), end.isoformat() + "~"]))
    long = pd.concat(frames, ignore_index=True)
    long["date"] = pd.to_datetime(long["date"].astype(str).str[:10])
    long = long.drop_duplicates(["symbol", "date"], keep="last")
    out: dict = {}
    for col in ("close", "high", "low", "volume_try"):
        out[col] = long.pivot(index="date", columns="symbol", values=col).sort_index().astype("float32")
    sessions = out["close"].notna().sum(axis=1) >= MIN_SESSION_SYMBOLS
    for col in ("close", "high", "low", "volume_try"):
        out[col] = out[col].loc[sessions]
    by_day = long.groupby("date")
    out["index"] = by_day["bist100"].median().reindex(out["close"].index).ffill().astype("float64")
    out["usd"] = by_day["usd_try"].median().reindex(out["close"].index).ffill().astype("float64")
    return out


def adjust(wide: dict) -> dict:
    """Daily returns with corporate-action days zeroed, and an adjusted price index built from them."""
    px = wide["close"].ffill(limit=10)                 # short suspensions: flat, then the full move
    r = px / px.shift(1) - 1
    jump = r.abs() > JUMP
    r = r.mask(jump, 0.0)
    p = (1.0 + r.fillna(0.0)).cumprod().where(px.notna())
    hi = wide["high"] / wide["close"]
    lo = wide["low"] / wide["close"]
    lim_up = (r >= LIMIT) & (hi <= 1.0005)
    lim_dn = (r <= -LIMIT) & (lo >= 0.9995)
    return {"r": r.astype("float32"), "p": p.astype("float64"), "jump": jump, "lim_up": lim_up, "lim_dn": lim_dn,
            "hi": hi, "lo": lo}


def universe(wide: dict, adj: dict, top_n: int = 200, min_history: int = 250) -> pd.DataFrame:
    """Boolean frame: the ``top_n`` stocks by 60-session median traded value, known the same evening."""
    liq = wide["volume_try"].rolling(60, min_periods=30).median()
    seasoned = adj["p"].notna().rolling(min_history, min_periods=min_history).sum() >= min_history * 0.9
    liq = liq.where(seasoned & wide["close"].notna())
    rank = liq.rank(axis=1, ascending=False, method="first")
    return rank <= top_n


# --------------------------------------------------------------------------- features
def build_features(wide: dict, adj: dict) -> dict[str, pd.DataFrame]:
    """Price / volume features known at the close of each day. All are standard and chosen from the
    literature up front (reversal, momentum, volatility and lottery effects, liquidity, trend)."""
    r, p = adj["r"].astype("float64"), adj["p"]
    v = wide["volume_try"].astype("float64")
    idx, usd = wide["index"], wide["usd"]
    m = idx.pct_change()
    f: dict[str, pd.DataFrame] = {}
    f["rev_1"] = r
    for k in (5, 20, 60, 120, 250):
        f[("rev_5" if k == 5 else f"ret_{k}")] = p / p.shift(k) - 1
    f["mom_12_1"] = p.shift(20) / p.shift(250) - 1
    f["vol_20"] = r.rolling(20, min_periods=15).std()
    f["vol_60"] = r.rolling(60, min_periods=40).std()
    f["vol_ratio"] = f["vol_20"] / f["vol_60"]
    f["max_20"] = r.rolling(20, min_periods=15).max()
    f["min_20"] = r.rolling(20, min_periods=15).min()
    f["skew_60"] = r.rolling(60, min_periods=40).skew()
    f["up_days_20"] = (r > 0).astype("float64").where(r.notna()).rolling(20, min_periods=15).mean()
    mean_r = r.rolling(60, min_periods=40).mean()
    mean_m = m.rolling(60, min_periods=40).mean()
    cov = r.mul(m, axis=0).rolling(60, min_periods=40).mean() - mean_r.mul(mean_m, axis=0)
    var_m = m.rolling(60, min_periods=40).var()
    beta = cov.div(var_m, axis=0).clip(-3, 5)
    f["beta_60"] = beta
    f["ivol_60"] = np.sqrt((f["vol_60"] ** 2 - (beta ** 2).mul(var_m, axis=0)).clip(lower=0))
    idx_ret_20 = idx / idx.shift(20) - 1
    f["resid_20"] = f["ret_20"] - beta.mul(idx_ret_20, axis=0)
    avg_v = v.rolling(20, min_periods=10).mean()
    f["log_liq"] = np.log(v.rolling(60, min_periods=30).median().replace(0, np.nan))
    f["vol_surge"] = np.log1p(v / avg_v.shift(1).replace(0, np.nan))
    f["amihud_20"] = np.log1p(1e9 * (r.abs() / v.replace(0, np.nan)).rolling(20, min_periods=10).mean())
    hi = (p * adj["hi"]).rolling(252, min_periods=60).max()
    lo = (p * adj["lo"]).rolling(252, min_periods=60).min()
    f["dist_hi"] = p / hi - 1
    f["pos_52w"] = (p - lo) / (hi - lo).replace(0, np.nan)
    f["d_sma50"] = p / p.rolling(50, min_periods=40).mean() - 1
    f["d_sma200"] = p / p.rolling(200, min_periods=150).mean() - 1
    delta = p.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    f["rsi_14"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    mid = p.rolling(20, min_periods=15).mean()
    sd = p.rolling(20, min_periods=15).std(ddof=0)
    f["bb_pos"] = (p - (mid - 2 * sd)) / (4 * sd).replace(0, np.nan)
    macd = p.ewm(span=12, adjust=False, min_periods=12).mean() - p.ewm(span=26, adjust=False, min_periods=26).mean()
    f["macd_n"] = (macd - macd.ewm(span=9, adjust=False, min_periods=9).mean()) / p
    f["range_20"] = ((wide["high"] - wide["low"]) / wide["close"]).astype("float64").rolling(20, min_periods=10).mean()
    f["limup_20"] = adj["lim_up"].astype("float64").rolling(20, min_periods=10).sum()
    f["limdn_20"] = adj["lim_dn"].astype("float64").rolling(20, min_periods=10).sum()
    ones = pd.DataFrame(1.0, index=p.index, columns=p.columns)
    f["idx_ret_20"] = ones.mul(idx_ret_20, axis=0)
    f["idx_vol_20"] = ones.mul(m.rolling(20, min_periods=15).std(), axis=0)
    f["usd_ret_20"] = ones.mul(usd / usd.shift(20) - 1, axis=0)
    for k in list(f):
        f[k] = f[k].replace([np.inf, -np.inf], np.nan).astype("float32")
    return f


def forward_returns(adj: dict, horizon: int, lag: int = 1) -> pd.DataFrame:
    """Return over ``horizon`` sessions for a position opened at the close ``lag`` sessions after the signal."""
    p = adj["p"]
    return (p.shift(-(lag + horizon)) / p.shift(-lag) - 1).astype("float32")


def make_panel(features: dict[str, pd.DataFrame], mask: pd.DataFrame, targets: dict[str, pd.DataFrame],
               start: str | None = None, cs_rank: bool = True) -> pd.DataFrame:
    """Long frame with one row per (day, universe member): features, their cross-sectional
    percentiles (``cs_*``) and the targets with their cross-sectional percentiles (``y_*``)."""
    m = mask if start is None else mask.loc[start:]
    rows, cols = np.nonzero(m.to_numpy())
    off = mask.index.get_loc(m.index[0]) if len(m) else 0
    panel = pd.DataFrame({"date": m.index.to_numpy()[rows], "symbol": m.columns.to_numpy()[cols]})
    for name, frame in {**features, **targets}.items():
        panel[name] = frame.reindex(index=mask.index, columns=mask.columns).to_numpy()[rows + off, cols]
    by_day = panel.groupby("date", sort=False)
    if cs_rank:
        for name in features:
            if name not in MARKET_FEATURES:
                panel["cs_" + name] = by_day[name].rank(pct=True).astype("float32")
    for name in targets:
        panel["y_" + name] = (by_day[name].rank(pct=True) - 0.5).astype("float32")
        panel["x_" + name] = (panel[name] - by_day[name].transform("mean")).astype("float32")   # excess over the universe
    return panel


def feature_columns(features: dict, cs_rank: bool = True) -> list[str]:
    cols = list(features)
    if cs_rank:
        cols += ["cs_" + f for f in features if f not in MARKET_FEATURES]
    return cols


# --------------------------------------------------------------------------- walk-forward model
def walk_forward(panel: pd.DataFrame, cols: list[str], target: str, horizon: int, first_year: int,
                 train_start: str = "2011-01-01", thin: int = 2, params: dict | None = None,
                 keep_models: bool = False):
    """Out-of-sample scores: for every test year the model sees only rows whose target was fully
    known before that year began. Returns a Series aligned with ``panel`` (NaN before ``first_year``)."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    sessions = np.sort(panel["date"].unique())
    pos = pd.Series(np.arange(len(sessions)), index=sessions)
    day_no = panel["date"].map(pos).to_numpy()
    years = panel["date"].dt.year.to_numpy()
    y = panel["y_" + target].to_numpy()
    usable = ~np.isnan(y) & (panel["date"] >= train_start).to_numpy() & (day_no % thin == 0)
    scores = np.full(len(panel), np.nan, dtype="float32")
    models = {}
    for year in range(first_year, int(years.max()) + 1):
        test = years == year
        if not test.any():
            continue
        first_test = day_no[test].min()
        train = usable & (day_no < first_test - (horizon + 2))      # target window ends before the test year
        if train.sum() < 20000:
            continue
        model = HistGradientBoostingRegressor(**(params or PARAMS)).fit(panel.loc[train, cols], y[train])
        scores[test] = model.predict(panel.loc[test, cols])
        if keep_models:
            models[year] = model
        log.info("walk-forward %s h=%d %d: train %d rows, test %d rows", target, horizon, year, int(train.sum()), int(test.sum()))
    out = pd.Series(scores, index=panel.index, name="score")
    return (out, models) if keep_models else out


def information_coefficient(panel: pd.DataFrame, score: pd.Series | str, target: str, step: int = 1) -> dict:
    """Daily Spearman correlation between the score and the realised return across stocks.
    ``step`` > 1 keeps every step-th session so that overlapping holding periods do not inflate t."""
    s = panel[score] if isinstance(score, str) else score
    d = pd.DataFrame({"date": panel["date"], "s": s, "y": panel[target]}).dropna()
    if d.empty:
        return {"n_days": 0}
    days = np.sort(d["date"].unique())[::step]
    d = d[d["date"].isin(days)]
    rk = d.groupby("date")[["s", "y"]].rank()
    ic = rk["s"].groupby(d["date"]).corr(rk["y"]).dropna()
    by_year = ic.groupby(ic.index.year).mean()
    return {"ic": float(ic.mean()), "t": float(ic.mean() / ic.std(ddof=1) * np.sqrt(len(ic))) if len(ic) > 2 else None,
            "positive_share": float((ic > 0).mean()), "n_days": int(len(ic)),
            "by_year": {int(k): round(float(x), 4) for k, x in by_year.items()}}


def quantile_spread(panel: pd.DataFrame, score: pd.Series | str, target: str, q: int = 5, step: int = 1) -> dict:
    """Mean excess return (over the universe) of each score bucket, and top minus bottom with its t value."""
    s = panel[score] if isinstance(score, str) else score
    d = pd.DataFrame({"date": panel["date"], "s": s, "x": panel["x_" + target]}).dropna()
    days = np.sort(d["date"].unique())[::step]
    d = d[d["date"].isin(days)]
    d["b"] = np.ceil(d.groupby("date")["s"].rank(pct=True) * q).clip(1, q).astype(int)
    per = d.groupby(["date", "b"])["x"].mean().unstack()
    ls = (per[q] - per[1]).dropna()
    return {"buckets": [round(float(per[b].mean()), 5) for b in range(1, q + 1)],
            "top_minus_bottom": float(ls.mean()),
            "t": float(ls.mean() / ls.std(ddof=1) * np.sqrt(len(ls))) if len(ls) > 2 else None,
            "top_excess": float(per[q].mean()),
            "top_t": float(per[q].mean() / per[q].std(ddof=1) * np.sqrt(per[q].notna().sum())),
            "n_periods": int(len(ls))}


def to_wide(panel: pd.DataFrame, values: pd.Series | str, index: pd.Index, columns: pd.Index) -> pd.DataFrame:
    v = panel[values] if isinstance(values, str) else values
    w = pd.DataFrame({"date": panel["date"], "symbol": panel["symbol"], "v": v}).dropna()
    return w.pivot(index="date", columns="symbol", values="v").reindex(index=index, columns=columns)


# --------------------------------------------------------------------------- portfolio simulation
def simulate(score: pd.DataFrame, adj: dict, hold: int = 5, top: int | float | None = 20, cost_bps: float = 15.0,
             offset: int = 0, start: str | None = None, end: str | None = None, lag: int = 1) -> pd.DataFrame:
    """Long-only, equal-weight basket of the best-scored stocks, rebuilt every ``hold`` sessions.

    ``score`` holds NaN for stocks outside the universe. On a signal day t the basket is chosen from
    that day's scores and traded at the close of day t+``lag``; stocks locked limit-up that day are
    not bought, holdings locked limit-down are not sold. ``top=None`` holds every scored stock (the
    equal-weight universe benchmark, with the same costs). ``top`` below 1 is a fraction.
    Returns a frame with daily ``ret`` (after costs), ``turnover`` and ``n`` holdings."""
    dates = score.index
    r = adj["r"].reindex(index=dates, columns=score.columns).fillna(0.0).to_numpy(dtype="float64")
    up = adj["lim_up"].reindex(index=dates, columns=score.columns).fillna(False).to_numpy()
    dn = adj["lim_dn"].reindex(index=dates, columns=score.columns).fillna(False).to_numpy()
    sc = score.to_numpy(dtype="float64")
    i0 = dates.searchsorted(pd.Timestamp(start)) if start else 0
    i1 = dates.searchsorted(pd.Timestamp(end), side="right") if end else len(dates)
    n_sym = sc.shape[1]
    value = np.zeros(n_sym)
    cash, cost = 1.0, cost_bps / 1e4
    rets, turns, counts = np.zeros(len(dates)), np.zeros(len(dates)), np.zeros(len(dates), dtype=int)
    for i in range(i0, i1):
        before = cash + value.sum()
        value = value * (1.0 + r[i])
        j = i - lag                                    # the signal this close executes
        if j >= i0 and (j - i0 - offset) % hold == 0:
            s = sc[j]
            ok = ~np.isnan(s)
            if ok.sum() >= 5:
                if top is None:
                    chosen = ok
                else:
                    k = int(top) if top >= 1 else max(1, int(round(ok.sum() * top)))
                    order = np.argsort(np.where(ok, -s, np.inf))[:k]
                    chosen = np.zeros(n_sym, dtype=bool)
                    chosen[order] = True
                held = value > 0
                chosen &= ~(up[i] & ~held)             # cannot buy into a locked limit-up
                stuck = held & dn[i] & ~chosen         # cannot sell a locked limit-down
                equity = cash + value.sum()
                free = equity - value[stuck].sum()
                target = np.where(stuck, value, 0.0)
                if chosen.any():
                    target[chosen] = free / chosen.sum()
                traded = np.abs(target - value).sum()
                fee = traded * cost
                scale = (equity - fee) / equity if equity > 0 else 1.0
                value = target * scale
                cash = (equity - fee) - value.sum()
                turns[i] = traded / equity if equity > 0 else 0.0
        after = cash + value.sum()
        rets[i] = after / before - 1.0 if before > 0 else 0.0
        counts[i] = int((value > 0).sum())
    out = pd.DataFrame({"ret": rets, "turnover": turns, "n": counts}, index=dates)
    return out.iloc[i0:i1]


def simulate_tranches(score: pd.DataFrame, adj: dict, hold: int = 5, **kw) -> pd.DataFrame:
    """Average of ``hold`` portfolios started on consecutive days, so the result does not hinge on
    which weekday the rebalance happens to fall on."""
    runs = [simulate(score, adj, hold=hold, offset=o, **kw) for o in range(hold)]
    out = pd.DataFrame({"ret": np.mean([x["ret"].to_numpy() for x in runs], axis=0),
                        "turnover": np.mean([x["turnover"].to_numpy() for x in runs], axis=0),
                        "n": np.mean([x["n"].to_numpy() for x in runs], axis=0)}, index=runs[0].index)
    return out


def performance(ret: pd.Series, bench: pd.Series | None = None, year: float = 252.0) -> dict:
    """Annualised figures. With ``bench``: the excess (log) return, its t value and yearly breakdown.
    ``year`` is the number of bars in a year (252 sessions; 365 for a market that never closes)."""
    ret = ret.dropna()
    if ret.empty:
        return {}
    years = len(ret) / year
    eq = (1 + ret).cumprod()
    out = {"cagr": float(eq.iloc[-1] ** (1 / years) - 1), "vol": float(ret.std() * np.sqrt(year)),
           "max_drawdown": float((eq / eq.cummax() - 1).min()), "years": round(years, 2)}
    if bench is not None:
        b = bench.reindex(ret.index).fillna(0.0)
        ex = np.log1p(ret) - np.log1p(b)
        out["bench_cagr"] = float((1 + b).prod() ** (1 / years) - 1)
        out["excess"] = float(np.expm1(ex.mean() * year))
        out["tracking_error"] = float(ex.std() * np.sqrt(year))
        out["ir"] = float(ex.mean() / ex.std() * np.sqrt(year)) if ex.std() > 0 else None
        # weekly blocks: daily excess returns of overlapping holdings are autocorrelated
        wk = ex.groupby(np.arange(len(ex)) // 5).sum()
        out["t"] = float(wk.mean() / wk.std(ddof=1) * np.sqrt(len(wk))) if len(wk) > 2 and wk.std() > 0 else None
        yr = pd.DataFrame({"s": np.log1p(ret), "b": np.log1p(b)}).groupby(ret.index.year).sum()
        out["by_year"] = {int(y): {"strategy": round(float(np.expm1(v.s)), 4), "bench": round(float(np.expm1(v.b)), 4),
                                   "excess": round(float(np.expm1(v.s - v.b)), 4)} for y, v in yr.iterrows()}
        out["years_ahead"] = int((yr["s"] > yr["b"]).sum())
        out["years_total"] = int(len(yr))
    return out


# --------------------------------------------------------------------------- simple trend rules
# One-parameter rules on a price frame: 1 = long, 0 = cash. Studied in scripts/trend_ensemble_lab.py;
# shown on the model page as an optional market filter (the fraction of the rules that are long).
def rule_ema(p: pd.DataFrame, n: int) -> pd.DataFrame:
    return (p > p.ewm(span=n, adjust=False, min_periods=n).mean()).astype(float).where(p.notna())


def rule_sma(p: pd.DataFrame, n: int) -> pd.DataFrame:
    return (p > p.rolling(n, min_periods=n).mean()).astype(float).where(p.notna())


def rule_roc(p: pd.DataFrame, n: int) -> pd.DataFrame:
    return (p > p.shift(n)).astype(float).where(p.shift(n).notna())


def rule_donchian(p: pd.DataFrame, n: int) -> pd.DataFrame:
    """Long after a close above the highest close of the previous n sessions, out after a close
    below the lowest close of the previous n sessions, unchanged in between."""
    hi, lo = p.shift(1).rolling(n, min_periods=n).max(), p.shift(1).rolling(n, min_periods=n).min()
    sig = pd.DataFrame(np.where(p > hi, 1.0, np.where(p < lo, 0.0, np.nan)), index=p.index, columns=p.columns)
    return sig.ffill().where(hi.notna()).fillna(0.0).where(p.notna())


def rule_rsi(p: pd.DataFrame, n: int) -> pd.DataFrame:
    """RSI(n) above 50, i.e. average gain above average loss (Wilder smoothing)."""
    d = p.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return (up > dn).astype(float).where(up.notna())


TREND_RULES = {"EMA": rule_ema, "SMA": rule_sma, "ROC": rule_roc, "Donchian": rule_donchian, "RSI": rule_rsi}
MARKET_FILTER = (("EMA", 20), ("ROC", 60), ("Donchian", 50), ("RSI", 14))     # four different rules, standard parameters


def trend_exposure(p: pd.DataFrame, rules=MARKET_FILTER) -> pd.DataFrame:
    """Fraction of the capital that is long when it is split equally between the rules."""
    return sum(TREND_RULES[name](p, n) for name, n in rules) / len(rules)


# --------------------------------------------------------------------------- production: the model basket
VERSION = "basket-v1"
RKEY = "model_basket"
HORIZON = 20                 # sessions: the target the model is trained on and the rebalance interval
TOP_N = 200                  # universe: most traded stocks as of each day
BASKET = 20
FIRST_YEAR = 2017            # first walk-forward test year
DATA_START = date(2009, 6, 1)
ANCHOR = "2017-01-01"        # rebalance signal days are counted from the first session after this
COSTS_BPS = (15.0, 30.0)
# The close at which the first published basket (the signal of 2026-11-26) was taken (AGENT_HANDOFF §20): what the
# basket did after it is the record nobody could have fitted, kept apart from the backtest on the page.
LIVE_START = date(2026, 11, 27)
SCORES_DDL = """CREATE TABLE IF NOT EXISTS model_scores (
    symbol VARCHAR(12) NOT NULL, trade_date DATE NOT NULL, score DOUBLE NOT NULL, rank_pct DOUBLE NOT NULL,
    liq_rank INT NULL, PRIMARY KEY (symbol, trade_date), KEY idx_model_scores_date (trade_date)
) ENGINE=InnoDB"""
DISCLAIMER = ("Geçmiş verilerle yapılmış bir sınamadır; gelecekteki getiriyi garanti etmez. Sepet bir hisse "
              "portföyüdür ve piyasa düştüğünde o da düşer. Yatırım tavsiyesi değildir.")
# How much the basket's excess depends on the model (scripts/edge_sensitivity.py, 2017-2026, 0.15 % per
# side). Fixed figures from that study; rerun the script and update them when the model changes.
SENSITIVITY = {
    "as_of": "2026-11-27",
    "variants": [
        {"name": "Temel model", "excess": 0.126, "t": 3.8, "years_ahead": 10},
        {"name": "Başka rastgele tohumlar (3 deneme)", "excess_low": 0.116, "excess_high": 0.128, "t": 3.5, "years_ahead": 10},
        {"name": "Daha küçük model", "excess": 0.126, "t": 3.8, "years_ahead": 10},
        {"name": "Çok daha büyük model", "excess": 0.071, "t": 1.8, "years_ahead": 9},
        {"name": "Yalnızca yüzdelik sıralar", "excess": 0.091, "t": 2.7, "years_ahead": 7},
        {"name": "Oynaklık özellikleri olmadan", "excess": 0.117, "t": 3.6, "years_ahead": 10},
        {"name": "Doğrusal model", "excess": 0.041, "t": 1.1, "years_ahead": 5},
    ],
    "bottom_quintile_low": -0.0166, "bottom_quintile_high": -0.0121,   # per 20 sessions, every variant
}


def model_file(settings: Settings) -> Path:
    return Path(settings.market_updates_path).parent.parent / "models" / "alpha_basket_v1.joblib"


def prepare(settings: Settings, end: date, top_n: int = TOP_N) -> dict:
    """Everything the model needs up to ``end``: wide frames, universe, features and the long panel."""
    wide = load_wide(settings, DATA_START, end)
    adj = adjust(wide)
    uni = universe(wide, adj, top_n=top_n)
    feats = build_features(wide, adj)
    panel = make_panel(feats, uni, {"f20": forward_returns(adj, HORIZON)}, start="2011-01-01")
    return {"wide": wide, "adj": adj, "uni": uni, "feats": feats, "panel": panel, "cols": feature_columns(feats)}


def fit_year(panel: pd.DataFrame, cols: list[str], year: int, horizon: int = HORIZON, thin: int = 2,
             train_start: str = "2011-01-01"):
    """The model used throughout ``year``: fitted on rows whose target was known before the year began
    (the same rule as ``walk_forward``)."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    sessions = np.sort(panel["date"].unique())
    pos = pd.Series(np.arange(len(sessions)), index=sessions)
    day_no = panel["date"].map(pos).to_numpy()
    first = int(np.searchsorted(sessions, np.datetime64(f"{year}-01-01")))
    y = panel["y_f20"].to_numpy()
    train = (~np.isnan(y) & (panel["date"] >= train_start).to_numpy() & (day_no % thin == 0)
             & (day_no < first - (horizon + 2)))
    if train.sum() < 20000:
        return None
    return HistGradientBoostingRegressor(**PARAMS).fit(panel.loc[train, cols], y[train])


def score_panel(settings: Settings, data: dict, refit: bool = False) -> pd.Series:
    """Out-of-sample scores for every panel row from FIRST_YEAR on. Yearly models are cached on disk:
    a past year's model never changes, the current year's model was fitted before the year began."""
    import joblib

    panel, cols = data["panel"], data["cols"]
    path = model_file(settings)
    state = {"version": VERSION, "cols": cols, "models": {}}
    if path.exists() and not refit:
        try:
            saved = joblib.load(path)
            if saved.get("version") == VERSION and saved.get("cols") == cols:
                state = saved
        except Exception as e:  # noqa: BLE001 - an unreadable cache is simply rebuilt
            log.warning("alpha model cache unreadable (%s); refitting", e)
            state = {"version": VERSION, "cols": cols, "models": {}}
    years = panel["date"].dt.year.to_numpy()
    scores = np.full(len(panel), np.nan, dtype="float32")
    changed = False
    for year in range(FIRST_YEAR, int(years.max()) + 1):
        if year not in state["models"]:
            model = fit_year(panel, cols, year)
            if model is None:
                continue
            state["models"][year] = model
            changed = True
            log.info("alpha: fitted the %d model", year)
        test = years == year
        if test.any():
            scores[test] = state["models"][year].predict(panel.loc[test, cols])
    if changed:                                # whole or not at all: a save cut short leaves the cache of the run before
        from . import model_files

        model_files.dump(state, path)
    return pd.Series(scores, index=panel.index, name="score")


def signal_days(sessions: pd.DatetimeIndex, hold: int = HORIZON) -> np.ndarray:
    """Positions (in ``sessions``) of the rebalance signal days: every ``hold``-th session from the anchor."""
    first = int(sessions.searchsorted(pd.Timestamp(ANCHOR)))
    return np.arange(first, len(sessions), hold)


def _f(v):
    return None if v is None or pd.isna(v) else round(float(v), 6)


def _pick(score_row: pd.Series, n: int = BASKET) -> list[str]:
    return list(score_row.dropna().sort_values(ascending=False).index[:n])


def live_record(w: pd.DataFrame, uni: pd.DataFrame, adj: dict, index: pd.Series, since: date = LIVE_START,
                hold: int = HORIZON, top: int = BASKET, cost_bps: float = COSTS_BPS[0]) -> dict | None:
    """The basket as published, traded as a follower would: the same signal days as the page (``signal_days``),
    bought at the close of the session after each, with the backtest's costs and limit locks (``simulate``), beside the
    equal-weight universe on the same schedule and BIST 100. ``current``: from the close the basket in force was
    taken at; ``chained``: every basket since ``since``, compounded. None before the first session after ``since``."""
    sessions = w.index
    sig = signal_days(sessions, hold)
    last_i = len(sessions) - 1
    # the first published basket: the latest signal whose trade day is on or before ``since``
    first = [int(s) for s in sig if s + 1 <= last_i and sessions[s + 1] <= pd.Timestamp(since)]
    if not first or sessions[last_i] <= pd.Timestamp(since):
        return None
    s0 = first[-1]
    start = str(sessions[s0].date())
    basket = simulate(w, adj, hold=hold, top=top, cost_bps=cost_bps, start=start)
    bench = simulate(uni.astype(float).where(uni), adj, hold=hold, top=None, cost_bps=cost_bps, start=start)
    idx = index.reindex(sessions).ffill()
    cost = cost_bps / 1e4

    def grow(sim: pd.DataFrame, i0: int, after) -> float:
        # simulate() books a trade's fee in the return of the trade session, together with that session's move of the
        # stocks held before it. From the trade close on, only the fee belongs here: the share of the portfolio paid
        # for the trade (turnover x cost), then the sessions after it.
        fee = float(sim["turnover"].iloc[sim.index.get_loc(sessions[i0])]) * cost
        return (1 - fee) * (1 + sim["ret"].reindex(after)).prod() - 1

    def span(i0: int) -> dict:
        """From the close of trade session ``i0`` (its cost paid) to the last one."""
        after = sessions[i0 + 1:]
        return {"from": str(sessions[i0].date()), "sessions": int(len(after)),
                "basket": _f(grow(basket, i0, after)), "universe": _f(grow(bench, i0, after)),
                "index": _f(idx.iloc[last_i] / idx.iloc[i0] - 1)}

    cur = int(sig[sig <= last_i][-1])
    chained = span(s0 + 1) | {"periods": int(((sig > s0) & (sig < last_i)).sum()) + 1}
    return {"since": chained["from"], "chained": chained, "current": span(cur + 1) if cur + 1 < last_i else None}


def build_payload(data: dict, score: pd.Series) -> tuple[dict, pd.DataFrame]:
    """The dashboard payload (evidence + the basket in force) and the long score table."""
    wide, adj, uni, panel, feats = data["wide"], data["adj"], data["uni"], data["panel"], data["feats"]
    sessions, symbols = wide["close"].index, wide["close"].columns
    w = to_wide(panel, score, sessions, symbols)
    start = f"{FIRST_YEAR}-01-01"
    idx_ret = wide["index"].pct_change().fillna(0.0)
    usd_ret = wide["usd"].pct_change().fillna(0.0)
    bench = simulate_tranches(uni.astype(float).where(uni), adj, hold=HORIZON, top=None, cost_bps=COSTS_BPS[0], start=start)
    runs = {c: simulate_tranches(w, adj, hold=HORIZON, top=BASKET, cost_bps=c, start=start) for c in COSTS_BPS}
    main = runs[COSTS_BPS[0]]
    perf = performance(main["ret"], bench["ret"])
    perf_hi = performance(runs[COSTS_BPS[1]]["ret"], bench["ret"])
    vs_index = performance(main["ret"], idx_ret)

    def in_usd(r: pd.Series) -> pd.Series:
        return (1 + r) / (1 + usd_ret.reindex(r.index)) - 1

    step = slice(None, None, 5)
    curve = {"dates": [str(d.date()) for d in main.index[step]],
             "strategy": [round(float(x), 4) for x in (1 + main["ret"]).cumprod().iloc[step]],
             "universe": [round(float(x), 4) for x in (1 + bench["ret"]).cumprod().iloc[step]],
             "index": [round(float(x), 4) for x in (1 + idx_ret.reindex(main.index)).cumprod().iloc[step]]}
    test = score.notna()
    ic = information_coefficient(panel[test], score[test], "f20", step=HORIZON)
    qs = quantile_spread(panel[test], score[test], "f20", q=5, step=HORIZON)

    # the basket in force: chosen on the latest signal day, tradable from the session after it
    sig = signal_days(sessions)
    last_i = len(sessions) - 1
    past = sig[sig <= last_i]
    cur = int(past[-1])
    basket = _pick(w.iloc[cur])
    before = _pick(w.iloc[int(past[-2])]) if len(past) > 1 else []
    liq = wide["volume_try"].rolling(60, min_periods=30).median()
    liq_rank = liq.where(uni).rank(axis=1, ascending=False)
    pct_today = w.iloc[last_i].rank(pct=True)
    p, close = adj["p"], wide["close"]

    def cs(name: str, i: int) -> pd.Series:
        return feats[name].iloc[i].where(uni.iloc[i]).rank(pct=True)

    def rows(names: list[str], i: int) -> list[dict]:
        pct_i, vol, hi = w.iloc[i].rank(pct=True), cs("ivol_60", i), cs("dist_hi", i)
        return [{"symbol": s, "score_pct": _f(pct_i.get(s)), "score_pct_today": _f(pct_today.get(s)),
                 "close": _f(close.iloc[last_i].get(s)),
                 "since_signal": _f(p.iloc[last_i].get(s) / p.iloc[i].get(s) - 1) if i < last_i else None,
                 "liq_rank": _f(liq_rank.iloc[i].get(s)), "traded_value": _f(liq.iloc[i].get(s)),
                 "vol_pct": _f(vol.get(s)), "near_high_pct": _f(hi.get(s)), "ret_20": _f(feats["ret_20"].iloc[i].get(s))}
                for s in names]

    # Optional market filter: four one-parameter trend rules on BIST 100, capital split between them.
    # Cash is assumed to earn nothing here, so the numbers do not depend on an interest-rate guess.
    idx_frame = wide["index"].to_frame("XU100")
    w_idx = trend_exposure(idx_frame)["XU100"]
    held = w_idx.shift(2).reindex(main.index)            # decided at the close of t, traded at t+1, earning from t+2
    filtered = (held * main["ret"] - (held - w_idx.shift(3).reindex(main.index)).abs() * COSTS_BPS[0] / 1e4).dropna()
    f_perf = performance(filtered)
    market_filter = {
        "rules": [{"name": f"{name} {n}", "long": bool(TREND_RULES[name](idx_frame, n)["XU100"].iloc[last_i] > 0)}
                  for name, n in MARKET_FILTER],
        "exposure_today": float(w_idx.iloc[last_i]),
        "backtest": {"avg_exposure": float(held.mean()), "cagr_no_cash": f_perf["cagr"], "max_drawdown": f_perf["max_drawdown"],
                     "basket_cagr": perf["cagr"], "basket_max_drawdown": perf["max_drawdown"]},
    }

    today_scores = w.iloc[last_i].dropna().sort_values(ascending=False)
    next_i = cur + HORIZON
    next_date = (sessions[next_i] if next_i < len(sessions)
                 else pd.bdate_range(sessions[last_i], periods=next_i - last_i + 1)[-1])
    payload = {
        "version": VERSION, "as_of": str(sessions[last_i].date()),
        "rules": {"universe_top": TOP_N, "basket": BASKET, "hold_sessions": HORIZON, "lag_sessions": 1,
                  "first_test_year": FIRST_YEAR, "cost_bps_per_side": list(COSTS_BPS)},
        "backtest": {
            "from": str(main.index[0].date()), "to": str(main.index[-1].date()), "years": perf["years"],
            "strategy_cagr": perf["cagr"], "universe_cagr": perf["bench_cagr"], "index_cagr": vs_index["bench_cagr"],
            "excess": perf["excess"], "excess_t": perf["t"], "ir": perf["ir"], "years_ahead": perf["years_ahead"],
            "years_total": perf["years_total"], "max_drawdown": perf["max_drawdown"],
            "universe_max_drawdown": performance(bench["ret"])["max_drawdown"],
            "excess_high_cost": perf_hi["excess"], "excess_high_cost_t": perf_hi["t"],
            "excess_vs_index": vs_index["excess"], "turnover_per_year": float(main["turnover"].sum() / perf["years"]),
            "usd_cagr": {"strategy": performance(in_usd(main["ret"]))["cagr"],
                         "universe": performance(in_usd(bench["ret"]))["cagr"],
                         "index": performance(in_usd(idx_ret.loc[start:]))["cagr"]},
            "by_year": [{"year": y, **v} for y, v in perf["by_year"].items()],
            "rank_ic": ic.get("ic"), "rank_ic_t": ic.get("t"), "quintiles": qs["buckets"], "curve": curve,
        },
        "signal": {"date": str(sessions[cur].date()),
                   "tradable_from": str(sessions[cur + 1].date()) if cur + 1 <= last_i else None,
                   "pending": cur == last_i, "next_date": str(pd.Timestamp(next_date).date()),
                   "next_is_estimate": bool(next_i >= len(sessions)), "sessions_left": int(next_i - last_i)},
        "basket": rows(basket, cur),
        "entered": [s for s in basket if s not in before], "left": [s for s in before if s not in basket],
        "today_top": [{"symbol": s, "score_pct": _f(pct_today[s])} for s in today_scores.index[:BASKET]],
        "avoid": rows(list(today_scores.index[::-1][:BASKET]), last_i),
        "ranks_today": {s: round(float(v), 4) for s, v in pct_today.dropna().items()},
        # stocks that closed locked at a price limit on the latest session (cannot be bought / sold at that close)
        "locks": {"up": [s for s in symbols[adj["lim_up"].iloc[last_i].to_numpy()]],
                  "down": [s for s in symbols[adj["lim_dn"].iloc[last_i].to_numpy()]]},
        "universe_today": int(uni.iloc[last_i].sum()), "disclaimer": DISCLAIMER,
        "sensitivity": SENSITIVITY, "market_filter": market_filter,
        "live": live_record(w, uni, adj, wide["index"]),
    }
    long = pd.DataFrame({"trade_date": panel["date"], "symbol": panel["symbol"], "score": score}).dropna(subset=["score"])
    long["rank_pct"] = long.groupby("trade_date")["score"].rank(pct=True)
    long["liq_rank"] = liq_rank.stack().reindex(pd.MultiIndex.from_frame(long[["trade_date", "symbol"]])).to_numpy()
    long["trade_date"] = long["trade_date"].dt.date
    return payload, long


SCORE_COLS = ["score", "rank_pct", "liq_rank"]
SCORE_DAYS = 45        # the days of scores a daily run looks at again (a corrected bar moves the scores of the days after it)


def day_sums(rows) -> dict[date, tuple]:
    """{day: (rows, sum of score, of rank_pct, of liq_rank)} of ``(day, n, score, rank, liq)`` rows:
    what two sets of a day's scores are compared by."""
    return {d: (int(n), float(a or 0), float(b or 0), float(c or 0)) for d, n, a, b, c in rows}


def days_to_send(mine: dict[date, tuple], theirs: dict[date, tuple]) -> list[date]:
    """The days whose scores are written: those the serving database lacks, holds another number
    of rows for, or holds other values for (sums compared to a relative 1e-6: the same numbers
    summed in another order still agree, a changed score does not)."""
    def same(a: tuple, b: tuple) -> bool:
        return a[0] == b[0] and all(abs(x - y) <= 1e-6 * (1.0 + abs(x)) for x, y in zip(a[1:], b[1:]))

    return sorted(d for d, m in mine.items() if d not in theirs or not same(m, theirs[d]))


def run(settings: Settings, as_of: date | None = None, refit: bool = False, full_history: bool | None = None) -> dict:
    """Daily job: score today's universe with the walk-forward model and refresh the evidence, the
    basket and the score history in the serving DB (``research_results['model_basket']``, ``model_scores``).

    Of the last ``SCORE_DAYS`` days of scores only the days that differ from what the serving
    database holds are sent (on an ordinary evening: the new day's 200 rows, not 6,600 upserts
    that change nothing). Whether the table is empty is one row read, never a count over it."""
    import json

    from . import mysql_sink

    end = as_of or date.today()
    data = prepare(settings, end)
    score = score_panel(settings, data, refit=refit)
    payload, long = build_payload(data, score)
    since = end - timedelta(days=SCORE_DAYS)
    with mysql_sink.connect(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(SCORES_DDL)
            cur.execute("SELECT 1 FROM model_scores LIMIT 1")
            empty = cur.fetchone() is None
        if full_history is None:
            full_history = empty
        if full_history:
            part = long
        else:
            part = long[long["trade_date"] >= since]
            # liq_rank is an INT column: a tied rank (x.5) is stored rounded half up, and summed here the same way
            mine = day_sums((d, len(g), g["score"].astype("float64").sum(), g["rank_pct"].astype("float64").sum(),
                             np.floor(g["liq_rank"].astype("float64") + 0.5).sum()) for d, g in part.groupby("trade_date"))
            with conn.cursor() as cur:         # a range of the day index (named, so that it is never a scan of the table): one small row a day comes back
                cur.execute("SELECT trade_date, COUNT(*), SUM(score), SUM(rank_pct), SUM(liq_rank) FROM model_scores "
                            "USE INDEX (idx_model_scores_date) WHERE trade_date >= %s GROUP BY trade_date", (since,))
                send = days_to_send(mine, day_sums(cur.fetchall()))
            part = part[part["trade_date"].isin(send)]
        n = mysql_sink.upsert(conn, "model_scores", part, ["symbol", "trade_date", *SCORE_COLS], batch=5000)
        with conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)",
                        (RKEY, json.dumps(payload, ensure_ascii=False, default=float)))
    b = payload["backtest"]
    summary = {"as_of": payload["as_of"], "scores_written": n, "score_days": sorted({str(d) for d in part["trade_date"]})[-5:],
               "signal": payload["signal"],
               "basket": [r["symbol"] for r in payload["basket"]], "excess": round(b["excess"], 4),
               "excess_t": round(b["excess_t"], 2), "years_ahead": f"{b['years_ahead']}/{b['years_total']}"}
    log.info("alpha run: %s", summary)
    return summary
