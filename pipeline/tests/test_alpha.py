"""The trading-rule assumptions behind the model basket: timing, corporate actions, price limits,
point-in-time universe and features, the walk-forward split and the simulator itself."""
import sqlite3
from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from finsent import alpha
from finsent.config import get_settings


def _wide(n_sym=40, n=700, seed=5, drift=None):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2015-01-01", periods=n)
    cols = [f"S{k:02d}" for k in range(n_sym)]
    r = rng.normal(0.0005, 0.02, (n, n_sym))
    if drift is not None:
        r = r + drift
    r = np.clip(r, -0.09, 0.09)
    close = pd.DataFrame(20 * np.exp(np.cumsum(r, axis=0)), index=days, columns=cols)
    vol = pd.DataFrame(rng.uniform(5e7, 6e7, (n, n_sym)) * (1 + np.arange(n_sym)), index=days, columns=cols)
    return {"close": close.astype("float32"), "high": (close * 1.01).astype("float32"), "low": (close * 0.99).astype("float32"),
            "volume_try": vol.astype("float32"),
            "index": pd.Series(1000 * np.exp(np.cumsum(rng.normal(0.0004, 0.012, n))), index=days),
            "usd": pd.Series(np.linspace(3, 9, n), index=days)}


def test_corporate_action_day_is_not_a_return_and_limits_are_flagged():
    w = _wide(n_sym=3, n=60)
    c = w["close"].astype("float64").copy()
    c.iloc[30:, 0] = c.iloc[30:, 0] / 2                      # 2:1 bonus issue in unadjusted prices
    c.iloc[40, 1] = c.iloc[39, 1] * 1.0999                   # closes at the upper limit...
    c.iloc[41:, 1] = c.iloc[41:, 1] * (c.iloc[40, 1] / w["close"].iloc[40, 1])
    w["close"] = c.astype("float32")
    w["high"], w["low"] = (c * 1.01).astype("float32"), (c * 0.99).astype("float32")
    w["high"].iloc[40, 1] = w["close"].iloc[40, 1]           # ...which is also the day's high: locked
    adj = alpha.adjust(w)
    assert adj["r"].iloc[30, 0] == 0.0 and adj["jump"].iloc[30, 0]
    assert abs(adj["p"].iloc[30, 0] / adj["p"].iloc[29, 0] - 1) < 1e-9          # adjusted price runs through the split
    assert adj["lim_up"].iloc[40, 1] and not adj["lim_up"].iloc[40, 2]
    assert adj["r"].iloc[40, 1] == pytest.approx(0.0999, abs=1e-3)              # a limit move is a real return


def test_forward_return_starts_at_the_close_after_the_signal():
    w = _wide(n_sym=2, n=30)
    adj = alpha.adjust(w)
    p = adj["p"]
    f = alpha.forward_returns(adj, horizon=5, lag=1)
    assert f.iloc[10, 0] == pytest.approx(p.iloc[16, 0] / p.iloc[11, 0] - 1, rel=1e-5)
    assert np.isnan(f.iloc[-5, 0])                                              # not known yet
    f0 = alpha.forward_returns(adj, horizon=5, lag=0)
    assert f0.iloc[10, 0] == pytest.approx(p.iloc[15, 0] / p.iloc[10, 0] - 1, rel=1e-5)


def test_universe_and_features_do_not_look_ahead():
    w = _wide()
    cut = 500
    early = {k: v.iloc[:cut] for k, v in w.items()}
    a_full, a_early = alpha.adjust(w), alpha.adjust(early)
    u_full = alpha.universe(w, a_full, top_n=10, min_history=250)
    u_early = alpha.universe(early, a_early, top_n=10, min_history=250)
    assert u_full.iloc[cut - 1].equals(u_early.iloc[-1])
    assert u_full.iloc[cut - 1].sum() == 10 and not u_full.iloc[100].any()      # needs 250 sessions of history
    f_full, f_early = alpha.build_features(w, a_full), alpha.build_features(early, a_early)
    for name in f_full:
        a, b = f_full[name].iloc[cut - 1].to_numpy(), f_early[name].iloc[-1].to_numpy()
        assert np.allclose(a, b, equal_nan=True, rtol=1e-4, atol=1e-6), name


class _Recorder:
    """Stands in for the gradient-boosting model and remembers which rows each fit was given."""
    fits: list = []

    def __init__(self, **kw):
        pass

    def fit(self, X, y):
        _Recorder.fits.append(X.index)
        return self

    def predict(self, X):
        return np.zeros(len(X), dtype="float32")


def test_every_training_target_is_known_before_the_test_year_begins(monkeypatch):
    monkeypatch.setattr("sklearn.ensemble.HistGradientBoostingRegressor", _Recorder)
    w = _wide(n=1600)
    adj = alpha.adjust(w)
    uni = alpha.universe(w, adj, top_n=40, min_history=250)
    h = 20
    panel = alpha.make_panel({"x": adj["r"].astype("float32")}, uni, {"f20": alpha.forward_returns(adj, h)}, cs_rank=False)
    sessions = list(np.sort(panel["date"].unique()))
    years = sorted(panel["date"].dt.year.unique())[-2:]

    def gap(rows, year):        # sessions between the last training day and the first day of the test year
        first_test = panel.loc[panel["date"].dt.year == year, "date"].min()
        return sessions.index(first_test) - sessions.index(panel.loc[rows, "date"].max())

    _Recorder.fits = []
    score = alpha.walk_forward(panel, ["x"], "f20", h, first_year=years[0], train_start="2015-01-01", thin=1)
    assert len(_Recorder.fits) == 2 and score.notna().sum() == panel["date"].dt.year.isin(years).sum()
    for rows, year in zip(_Recorder.fits, years):
        # a position is opened one session after the signal and held h sessions: it must be closed before the year starts
        assert gap(rows, year) > h + 1
        assert panel.loc[rows, "y_f20"].notna().all()
    _Recorder.fits = []
    alpha.fit_year(panel, ["x"], years[1], horizon=h, thin=1, train_start="2015-01-01")      # the production fit: same rule
    assert gap(_Recorder.fits[0], years[1]) > h + 1


def test_simulator_has_no_free_lunch_and_charges_costs():
    w = _wide(n=900, seed=9)
    adj = alpha.adjust(w)
    uni = alpha.universe(w, adj, top_n=30, min_history=250)
    start = str(w["close"].index[300].date())
    bench = alpha.simulate_tranches(uni.astype(float).where(uni), adj, hold=10, top=None, cost_bps=15, start=start)
    rng = np.random.default_rng(3)
    excess = []
    for _ in range(6):
        rnd = pd.DataFrame(rng.random(uni.shape), index=uni.index, columns=uni.columns).where(uni)
        sim = alpha.simulate_tranches(rnd, adj, hold=10, top=5, cost_bps=15, start=start)
        excess.append(alpha.performance(sim["ret"], bench["ret"])["excess"])
    assert np.mean(excess) < 0.02                           # random picks cannot beat holding everything
    foresight = alpha.forward_returns(adj, 10, lag=1).where(uni)
    free = alpha.simulate_tranches(foresight, adj, hold=10, top=5, cost_bps=0, start=start)
    paid = alpha.simulate_tranches(foresight, adj, hold=10, top=5, cost_bps=50, start=start)
    assert alpha.performance(free["ret"], bench["ret"])["excess"] > 0.5         # knowing the future must pay
    assert alpha.performance(paid["ret"])["cagr"] < alpha.performance(free["ret"])["cagr"]
    assert free["n"].max() <= 5


def test_locked_limit_up_is_not_bought_and_limit_down_is_not_sold():
    w = _wide(n_sym=6, n=40)
    adj = alpha.adjust(w)
    dates, cols = w["close"].index, w["close"].columns
    score = pd.DataFrame(np.nan, index=dates, columns=cols)
    score.iloc[10] = [6, 5, 4, 3, 2, 1]                     # day 10: want S00, S01, S02
    score.iloc[20] = [1, 2, 3, 4, 5, 6]                     # day 20: want S05, S04, S03 (sell the old three)
    adj["lim_up"] = pd.DataFrame(False, index=dates, columns=cols)
    adj["lim_dn"] = pd.DataFrame(False, index=dates, columns=cols)
    adj["lim_up"].iloc[11, 0] = True                         # S00 locked up on the trade day -> not bought
    adj["lim_dn"].iloc[21, 1] = True                         # S01 locked down on the next trade day -> not sold
    sim = alpha.simulate(score, adj, hold=10, top=3, cost_bps=0, start=str(dates[10].date()))
    assert sim["n"].iloc[0] == 0                             # nothing happens on the signal day itself
    assert sim["n"].iloc[1] == 2                             # S01 and S02 bought, S00 skipped
    assert sim["n"].iloc[11] == 4                            # S01 stuck + the three new names bought with the rest
    assert sim["turnover"].iloc[11] == pytest.approx(1.0, abs=0.05)             # sold S02 (half), bought the other half


def test_signal_days_are_every_20th_session_from_the_anchor():
    sessions = pd.bdate_range("2016-12-01", periods=120)
    sig = alpha.signal_days(sessions)
    assert sessions[sig[0]] == pd.Timestamp("2017-01-02") and set(np.diff(sig)) == {20}


def test_load_wide_joins_the_history_and_the_updates(tmp_path):
    cols = "symbol TEXT, date TEXT, close REAL, high REAL, low REAL, volume_try REAL, BIST REAL, usd_kur_price REAL"
    hist, upd = tmp_path / "hist.db", tmp_path / "upd.db"
    days = pd.bdate_range("2024-01-01", periods=30)
    syms = [f"S{k:02d}" for k in range(60)]
    for path, part in ((hist, days[:20]), (upd, days[18:])):       # two overlapping days: the history wins up to its end
        with sqlite3.connect(path) as conn:
            conn.execute(f"CREATE TABLE model_data ({cols})")
            conn.executemany("INSERT INTO model_data VALUES (?,?,?,?,?,?,?,?)",
                             [(s, f"{d.date()} 00:00:00" if path == hist else str(d.date()), 10.0 + i, 10.5 + i, 9.5 + i,
                               1e6, 9000.0 + i, 30.0) for i, d in enumerate(part) for s in syms])
    s = replace(get_settings(), market_sqlite_path=str(hist), market_updates_path=str(upd))
    wide = alpha.load_wide(s, date(2024, 1, 1), date(2024, 12, 31))
    assert wide["close"].shape == (30, 60) and wide["close"].notna().all().all()
    assert list(wide["close"].index) == list(days) and wide["index"].iloc[-1] > wide["index"].iloc[0]


def test_trend_rules_are_long_or_cash_and_use_only_the_past():
    days = pd.bdate_range("2020-01-01", periods=400)
    rng = np.random.default_rng(2)
    p = pd.DataFrame({"A": 100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, 400))),
                      "B": 100 * np.exp(np.cumsum(rng.normal(-0.001, 0.02, 400)))}, index=days)
    for name, rule in alpha.TREND_RULES.items():
        full = rule(p, 20)
        assert set(np.unique(full.dropna().to_numpy())) <= {0.0, 1.0}, name
        assert full.iloc[300].equals(rule(p.iloc[:301], 20).iloc[-1]), name          # the same answer without the future
    w = alpha.trend_exposure(p)
    assert set(np.unique(w.dropna().to_numpy())) <= {0.0, 0.25, 0.5, 0.75, 1.0}


def test_donchian_keeps_its_position_between_a_breakout_and_a_breakdown():
    days = pd.bdate_range("2021-01-01", periods=40)
    price = [10.0] * 12 + [11.0] + [10.5] * 10 + [9.0] + [9.5] * 16      # breakout on day 12, breakdown on day 23
    pos = alpha.rule_donchian(pd.DataFrame({"X": price}, index=days), 10)["X"]
    assert pos.iloc[11] == 0 and pos.iloc[12] == 1          # long from the breakout
    assert (pos.iloc[12:23] == 1).all()                     # held while nothing happens
    assert pos.iloc[23] == 0 and (pos.iloc[23:] == 0).all()  # out after the breakdown, and stays out


def test_the_live_record_starts_at_the_first_published_close_and_follows_the_page_schedule():
    w = _wide(n=700, seed=4)
    adj = alpha.adjust(w)
    sessions = w["close"].index
    uni = pd.DataFrame(True, index=sessions, columns=w["close"].columns)
    score = pd.DataFrame(np.tile(-np.arange(40, dtype=float), (len(sessions), 1)), index=sessions, columns=uni.columns)   # S00 always first
    sig = alpha.signal_days(sessions, 20)
    s0 = int(sig[3])
    since = sessions[s0 + 1].date()                                   # the first basket was taken at this close
    rec = alpha.live_record(score, uni, adj, w["index"], since=since, top=1, cost_bps=0.0)
    p, last = adj["p"]["S00"], len(sessions) - 1
    assert rec["since"] == str(since)
    ch = rec["chained"]
    assert ch["basket"] == pytest.approx(p.iloc[last] / p.iloc[s0 + 1] - 1, abs=1e-5)          # one stock held throughout, no costs
    assert ch["index"] == pytest.approx(w["index"].iloc[last] / w["index"].iloc[s0 + 1] - 1, abs=1e-5)
    assert ch["sessions"] == last - (s0 + 1) and ch["periods"] == int(((sig > s0) & (sig < last)).sum()) + 1
    cur = int(sig[sig <= last][-1])
    if cur + 1 < last:
        assert rec["current"]["from"] == str(sessions[cur + 1].date())
        assert rec["current"]["basket"] == pytest.approx(p.iloc[last] / p.iloc[cur + 1] - 1, abs=1e-5)
    # a later trade day than the data's end, or a date before the first signal: no record
    assert alpha.live_record(score, uni, adj, w["index"], since=sessions[-1].date()) is None
    assert alpha.live_record(score, uni, adj, w["index"], since=date(2016, 1, 1)) is None
    # with costs the basket that changes hands pays for it, the one that keeps its stocks does not
    turn = pd.DataFrame(np.random.default_rng(2).random(uni.shape), index=sessions, columns=uni.columns)
    free = alpha.live_record(turn, uni, adj, w["index"], since=since, top=5, cost_bps=0.0)["chained"]["basket"]
    paid = alpha.live_record(turn, uni, adj, w["index"], since=since, top=5, cost_bps=50.0)["chained"]["basket"]
    assert paid < free


def test_the_live_record_pays_the_entry_cost_of_the_first_basket_and_of_the_one_in_force():
    w = _wide(n=700, seed=4)
    adj = alpha.adjust(w)
    sessions = w["close"].index
    uni = pd.DataFrame(True, index=sessions, columns=w["close"].columns)
    score = pd.DataFrame(np.tile(-np.arange(40, dtype=float), (len(sessions), 1)), index=sessions, columns=uni.columns)   # S00 always first
    sig = alpha.signal_days(sessions, 20)
    last = len(sessions) - 1
    p, fee = adj["p"]["S00"], 50.0 / 1e4
    # a single basket so far: bought at the trade close for the whole portfolio, held to the end
    s0 = int(sig[sig <= last][-1])
    assert s0 + 2 < last                                              # the synthetic data ends inside a holding period
    rec = alpha.live_record(score, uni, adj, w["index"], since=sessions[s0 + 1].date(), top=1, cost_bps=50.0)
    assert rec["chained"]["periods"] == 1
    assert rec["chained"]["basket"] == pytest.approx((1 - fee) * p.iloc[last] / p.iloc[s0 + 1] - 1, abs=1e-5)
    # the basket in force after a rebalance that keeps its one stock: nothing changes hands, nothing is paid
    early = alpha.live_record(score, uni, adj, w["index"], since=sessions[int(sig[3]) + 1].date(), top=1, cost_bps=50.0)
    cur = int(sig[sig <= last][-1])
    assert early["current"] is not None and early["current"]["basket"] == pytest.approx(p.iloc[last] / p.iloc[cur + 1] - 1, abs=1e-5)
    # one that turns over: the basket in force pays its rebalance, the universe pays its own
    turn = pd.DataFrame(np.random.default_rng(2).random(uni.shape), index=sessions, columns=uni.columns)
    paid = alpha.live_record(turn, uni, adj, w["index"], since=sessions[int(sig[3]) + 1].date(), top=5, cost_bps=50.0)
    free = alpha.live_record(turn, uni, adj, w["index"], since=sessions[int(sig[3]) + 1].date(), top=5, cost_bps=0.0)
    assert paid["current"]["basket"] < free["current"]["basket"]
    assert paid["current"]["universe"] < free["current"]["universe"]
