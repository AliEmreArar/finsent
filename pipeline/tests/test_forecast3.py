"""Forecast v3: the yearly walk-forward models never see their own year, and the page's words come from the evidence."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from finsent import forecast3 as f3


def _panel(n_days=1400, n_sym=40, seed=0):
    """A small synthetic panel: one feature (and its percentile) that carries a little of the next h-day return."""
    rng = np.random.default_rng(seed)
    sessions = pd.bdate_range("2014-01-01", periods=n_days)
    symbols = pd.Index([f"S{i:02d}" for i in range(n_sym)])
    rows = np.repeat(np.arange(n_days), n_sym)
    cols = np.tile(np.arange(n_sym), n_days)
    x = rng.normal(size=len(rows)).astype("float32")
    pct = pd.Series(x).groupby(rows).rank(pct=True).to_numpy().astype("float32")
    X = np.column_stack([x, pct])
    targets = {}
    for h in f3.HORIZONS:
        fwd = (0.3 * x + rng.normal(size=len(rows))).astype("float32")
        label = pd.Series(fwd).groupby(rows).rank(pct=True).to_numpy().astype("float32")
        last_known = n_days - 1 - f3.LAG - h
        fwd[rows > last_known] = np.nan
        label[rows > last_known] = np.nan
        excess = (fwd - pd.Series(fwd).groupby(rows).transform("mean").to_numpy()).astype("float32")
        beat = (fwd > 0).astype("float32")
        beat[np.isnan(fwd)] = np.nan
        targets[h] = {"label": label, "fwd": fwd, "excess": excess, "beat": beat}
    return {"rows": rows, "cols": cols, "X": X, "columns": ["f", "cs_f"], "sessions": sessions, "symbols": symbols,
            "in300": np.ones(len(rows), dtype=bool), "targets": targets, "blocks": ["price"], "failed": {},
            "wide": {"close": pd.DataFrame(1.0, index=sessions, columns=symbols)}}


@pytest.fixture(scope="module")
def small(monkeypatch_module=None):
    P = _panel()
    old = (f3.SEEDS, f3.HGB, f3.FIRST_YEAR, f3.TRAIN_START, f3.MIN_TRAIN)
    f3.SEEDS = (1,)
    f3.MIN_TRAIN = 1000
    f3.HGB = dict(old[1], max_iter=20, min_samples_leaf=200)
    f3.FIRST_YEAR = 2017
    f3.TRAIN_START = "2014-01-01"
    try:
        yield P
    finally:
        f3.SEEDS, f3.HGB, f3.FIRST_YEAR, f3.TRAIN_START, f3.MIN_TRAIN = old


def test_a_year_model_is_trained_only_on_labels_that_ended_before_its_year(small):
    m = f3.fit_year(small, 2017, 20)
    assert m is not None and m["year"] == 2017
    first = small["sessions"].searchsorted(pd.Timestamp("2017-01-01"))
    trained_to = small["sessions"].searchsorted(pd.Timestamp(m["trained_to"]))
    assert trained_to + f3.LAG + 20 < first - (20 + 5)            # label end before the embargo ahead of the year


def test_the_evidence_is_out_of_sample_and_the_page_reads_it(small):
    from datetime import date

    models, new = f3.ensure_models(None, small, date(2019, 5, 1))
    assert new and sorted(models) == [(y, h) for y in (2017, 2018, 2019) for h in f3.HORIZONS]
    again, new2 = f3.ensure_models({"models": models, "columns": small["columns"]}, small, date(2019, 5, 1))
    assert not new2 and again.keys() == models.keys()             # a trained year is kept
    ev = f3.evidence(models, small, date(2019, 5, 1))
    for h in f3.HORIZONS:
        e = ev[h]
        assert set(e["ic_by_year"]) <= {2017, 2018, 2019} and len(e["deciles"]) == 10 and len(e["p_bins"]) == f3.P_BINS
        assert all(a <= b + 1e-12 for a, b in zip(e["p_bins"], e["p_bins"][1:]))      # monotone
        assert e["ic_all"] > 0                                    # the feature carries the return
    rows, day = f3.payloads(models, ev, small, date(2019, 5, 1))
    assert day == str(small["sessions"][-1].date()) and len(rows) == 40
    p = dict(rows)["S00"]
    assert p["version"] == "v3" and [h["days"] for h in p["horizons"]] == list(f3.HORIZONS)
    assert all(0 < h["rank_pct"] <= 1 and 1 <= h["decile"] <= 10 for h in p["horizons"])


def test_reliability_needs_a_clear_recent_ic():
    assert f3.reliability({"ic_recent": 0.10, "ic_recent_t": 5.0}) == ("güçlü", True)
    assert f3.reliability({"ic_recent": 0.05, "ic_recent_t": 2.5}) == ("orta", True)
    assert f3.reliability({"ic_recent": 0.05, "ic_recent_t": 1.5}) == ("zayıf", False)
    assert f3.reliability({"ic_recent": 0.01, "ic_recent_t": 9.0}) == ("zayıf", False)
    assert f3.reliability({"ic_recent": None, "ic_recent_t": None}) == ("zayıf", False)


def test_drivers_name_only_readable_features_by_their_pull():
    class R:
        coef_ = np.array([0.4, -0.3, 0.9, 0.2])
    m = {"ridge_columns": ["cs_ret_60", "cs_vol_60", "cs_unnamed", "cs_bm"], "ridge": R()}
    d = f3.drivers(m, {"cs_ret_60": 0.9, "cs_vol_60": 0.95, "cs_unnamed": 1.0, "cs_bm": 0.2})
    assert [x["key"] for x in d["up"]] == ["ret_60"]                # 0.4 x 0.4; bm 0.2 x -0.3 pulls down
    assert [x["key"] for x in d["down"]] == ["vol_60", "bm"]        # -0.135, then -0.06
    assert d["up"][0]["label"] == f3.LABELS["ret_60"] and d["up"][0]["pct"] == 0.9


def test_the_explanation_never_speaks_of_a_horizon_without_signal():
    hz = [{"days": 5, "rank_pct": 0.95, "show": True}, {"days": 20, "rank_pct": 0.05, "show": False}]
    s = f3.explain(hz, {"up": [{"label": "son 3 ayın getirisi", "pct": 0.2}], "down": []})
    assert "1 haftalık" in s and "en üst %10'luk dilimde görüyor" in s
    # the drivers are the 20-day model's: they are not given as the reasons of the 5-day rank
    assert "son 3 ayın getirisi" not in s
    s = f3.explain([{"days": 20, "rank_pct": 0.8, "show": True}], {"up": [{"label": "son 3 ayın getirisi", "pct": 0.2}], "down": []})
    assert "1 aylık sırasını yukarı çekenler: son 3 ayın getirisi (düşük)." in s
    assert f3.explain([{"days": 20, "rank_pct": 0.5, "show": False}], {}) == "Bu hisse için güvenilir bir sıralama sinyali yok."


def test_collinear_features_are_one_driver_never_on_both_sides():
    # the live THYAO case: 12-month momentum weighted up, the last year's return (almost the same number) weighted down
    class R:
        coef_ = np.array([0.9, -0.6, 0.3, -0.2, 0.1])
    m = {"ridge_columns": ["cs_mom_12_1", "cs_ret_250", "cs_ret_120", "cs_vol_60", "cs_ret_60"], "ridge": R()}
    d = f3.drivers(m, {"cs_mom_12_1": 0.89, "cs_ret_250": 0.92, "cs_ret_120": 0.96, "cs_vol_60": 0.3, "cs_ret_60": 0.7})
    keys = [x["key"] for x in d["up"]] + [x["key"] for x in d["down"]]
    assert keys.count("momentum") == 1 and not {"mom_12_1", "ret_250", "ret_120", "ret_60"} & set(keys)
    mom = next(x for x in d["up"] if x["key"] == "momentum")        # 0.9*0.39 - 0.6*0.42 + 0.3*0.46 > 0
    assert mom["label"] == f3.GROUPS["momentum"][1] and mom["pct"] == round((0.89 + 0.92 + 0.96 + 0.7) / 4, 3)
    assert [x["key"] for x in d["down"]] == []                       # vol_60 below the middle with a negative weight lifts it
    assert [x["key"] for x in d["up"]] == ["momentum", "vol_60"]    # ret_60 is in the momentum group too
    # a group whose members pull down in sum is named once, on the down side
    class R2:
        coef_ = np.array([0.2, -0.9])
    d = f3.drivers({"ridge_columns": ["cs_mom_12_1", "cs_ret_250"], "ridge": R2()}, {"cs_mom_12_1": 0.9, "cs_ret_250": 0.9})
    assert d["up"] == [] and [x["key"] for x in d["down"]] == ["momentum"]


def test_a_stock_high_on_every_window_gets_no_return_driver_on_both_sides():
    # the 3-month return weighted against 12-month momentum, RSI against the last month's return, the 52-week high
    # against the 6-month return: each pair is one driver, so the card never says "3 ayın getirisi (yüksek)" pulls
    # down next to "momentum (yüksek)" pulling up
    cols = ["ret_60", "mom_12_1", "ret_120", "dist_hi", "ret_20", "rsi_14", "bb_pos", "rev_5"]
    w = [-0.7, 0.9, 0.2, -0.3, 0.4, -0.5, -0.2, 0.1]

    class R:
        coef_ = np.array(w)
    d = f3.drivers({"ridge_columns": ["cs_" + c for c in cols], "ridge": R()}, {"cs_" + c: 0.95 for c in cols})
    up, down = {x["key"] for x in d["up"]}, {x["key"] for x in d["down"]}
    assert not set(cols) & (up | down)                               # no member is named alone
    assert not up & down and (up | down) <= {"momentum", "short"}
    assert f3.GROUPS["momentum"][1] == "orta-uzun vadeli momentum (3-12 ay)"
