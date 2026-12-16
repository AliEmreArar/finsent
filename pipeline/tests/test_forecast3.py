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
    assert "1 haftalık" in s and "en üst %10'luk dilimde görüyor" in s and "son 3 ayın getirisi (düşük)" in s
    assert f3.explain([{"days": 20, "rank_pct": 0.5, "show": False}], {}) == "Bu hisse için güvenilir bir sıralama sinyali yok."
