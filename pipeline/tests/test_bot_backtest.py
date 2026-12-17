"""The Grok bot's rules as a backtest: the figures match what Grok is shown, and the copy's limits are kept."""
from __future__ import annotations

import io
import zipfile

import numpy as np
import pytest

from finsent import ai_trader as ai
from finsent import bot_backtest as bt
from finsent import bot_backtest_data as data

T0 = 1_700_006_400_000 - (1_700_006_400_000 % bt.DAY_MS)        # a UTC midnight
# a day's rally that zigzags up (RSI about 60, so G3 does not block it) on rising volume (each bar above its 20-bar mean)
RALLY = 101 + np.arange(1, 97) * 0.05 + 0.3 * (-1.0) ** np.arange(1, 97)
SPIKE = 10.0 * 1.05 ** np.arange(1, 97)


def _bars(closes, start=T0, vol=None):
    c = np.asarray(closes, float)
    n = len(c)
    o = np.concatenate([[c[0]], c[:-1]])
    v = np.full(n, 10.0) if vol is None else np.asarray(vol, float)
    return np.column_stack([start + np.arange(n) * bt.M15, o, np.maximum(o, c) * 1.001, np.minimum(o, c) * 0.999, c, v])


def test_the_vectorised_figures_are_those_of_ai_trader():
    rng = np.random.default_rng(1)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400)))
    h, lo = c * 1.005, c * 0.995
    assert bt.rsi(c)[-1] == pytest.approx(ai.rsi(list(c), 14), rel=1e-9)
    assert bt.ema(c, 20)[-1] == pytest.approx(ai.ema_series(list(c), 20)[-1], rel=1e-12)
    assert bt.atr(h, lo, c)[-1] == pytest.approx(ai.atr(list(h), list(lo), list(c)), rel=1e-9)
    v = ai.trend_view({"close": list(c), "high": list(h), "low": list(lo)})
    assert bt.rolling_max_prev(h, 20)[-1] == pytest.approx(v["high_prev20"], rel=1e-5)
    assert bt.change(c, 6)[-1] == pytest.approx(v["change_6"], rel=1e-5)
    assert bt.sma(c, 200)[-1] == pytest.approx(v["sma200"], rel=1e-5)


def test_resampling_and_a_longer_bar_is_seen_only_once_closed_and_late_by_the_hosts_lag():
    b = _bars(np.arange(1, 97, dtype=float))                                   # one day of 15-minute bars
    h1 = bt.resample(b, bt.TF_MS["1h"])
    assert len(h1) == 24 and h1[0, 1] == 1 and h1[0, 4] == 4 and h1[0, 5] == 40
    m = bt.build_market({"X": b}, htf_lag_ms=bt.M15)
    i = 7                                                                      # the bar 01:45-02:00: decided at 02:00
    assert m.f["X"]["1h.close"][i] == 4.0                                      # the 01:00 bar is not seen yet (lag)
    assert m.f["X"]["1h.close"][i + 1] == 8.0
    fresh = bt.build_market({"X": b}, htf_lag_ms=0)
    assert fresh.f["X"]["1h.close"][i] == 8.0 and fresh.f["X"]["own1h.close"][i] == 8.0


def test_a_breakout_enters_with_the_order_cap_and_a_stop_sells_with_fees():
    # 3 quiet weeks, then a rally with volume (G1), then a crash (Ç2)
    n_quiet = 96 * 21
    quiet = 100 + np.sin(np.arange(n_quiet) / 7.0)
    rally = RALLY.copy()
    crash = rally[-1] - np.arange(1, 49) * 0.5
    closes = np.concatenate([quiet, rally, crash])
    vol = np.full(len(closes), 10.0)
    vol[n_quiet:n_quiet + 96] = SPIKE
    m = bt.build_market({"BTCUSDT": _bars(closes, vol=vol)}, htf_lag_ms=0)
    # a market with no 200-day history: force the regime through the 4h trend (R2) by the test's own params
    p = bt.Params(g2=False, g5=False, size_fixed=0.5, neutral_mult=1.0, coin_max=1.0, max_order=2_500.0, bot_stop_pct=None)
    r = bt.run(m, p)
    assert r.entries.get("G1") == 1 and r.trips and r.trips[0][1] == "G1"
    entry_value = r.invested[r.trips[0][2] - 0 + 1]
    assert entry_value == pytest.approx(2_500.0 * (1 - p.fee) / (1 + p.slip) * closes[r.trips[0][2] + 1]
                                        / m.open["BTCUSDT"][r.trips[0][2] + 1], rel=0.02)   # capped at max_order
    assert r.trips[0][5] in ("C2", "C3", "C4")
    assert r.fees > 2 * 2_400 * (p.fee + p.slip)                               # both sides paid
    assert r.invested[-1] == 0 and r.equity[-1] == pytest.approx(p.budget + 2_500 * r.trips[0][4])   # cash in = cost x (1 + gain)
    s = bt.summary(r)
    assert s["trips"] == 1 and s["orders"] == 2 and s["stopped"] is None


def test_the_bots_stop_loss_sells_everything_and_stops_it():
    n_quiet = 96 * 21
    closes = np.concatenate([100 + np.sin(np.arange(n_quiet) / 7.0), RALLY,
                             np.linspace(105.8, 20, 200)])
    vol = np.full(len(closes), 10.0)
    vol[n_quiet:n_quiet + 96] = SPIKE
    m = bt.build_market({"BTCUSDT": _bars(closes, vol=vol)}, htf_lag_ms=0)
    p = bt.Params(g2=False, g5=False, size_fixed=1.0, neutral_mult=1.0, coin_max=1.0, total_max=1.0, max_order=None,
                  bot_stop_pct=5.0, stop_atr=1e9, trail_atr=1e9, trend_exit=False, regime_exit=False)
    r = bt.run(m, p)
    assert r.stopped_at is not None and r.trips[-1][5] == "STOP" and r.invested[-1] == 0


def test_the_gate_replayed_on_a_backtest_never_hides_an_entry():
    n_quiet = 96 * 21
    closes = np.concatenate([100 + np.sin(np.arange(n_quiet) / 7.0), RALLY,
                             np.linspace(105.8, 90, 200)])
    vol = np.full(len(closes), 10.0)
    vol[n_quiet:n_quiet + 96] = SPIKE
    m = bt.build_market({"BTCUSDT": _bars(closes, vol=vol)}, htf_lag_ms=bt.M15)
    p = bt.Params(g2=False, g5=False, size_fixed=0.5, neutral_mult=1.0, coin_max=1.0, bot_stop_pct=None)
    r = bt.run(m, p)
    gate = ai.clean_gate({"wake": [[["4h.ema20", ">", "4h.ema50", 0.995], ["1h.ema20", ">", "1h.ema50", 0.998],
                                    ["1h.close", ">", "1h.high_prev20", 0.995], ["bar.volume_vs_avg20", ">=", 1.0]]],
                          "every_new": None})
    out = bt.gate_replay(m, r, gate, int(m.t[0]))
    assert r.entry_bars and out["violations"] == 0 and out["skipped"] > out["asked"]
    never = ai.clean_gate({"wake": [[["1h.rsi14", "<", -1]]], "every_new": None})   # a gate that never wakes
    assert bt.gate_replay(m, r, never, int(m.t[0]))["violations"] >= 1           # would hide the entry: caught


def test_measures_and_buy_and_hold():
    t = T0 + np.arange(96 * 400) * bt.M15
    eq = 100 * 1.001 ** (np.arange(len(t)) / 96)
    s = bt.stats(t, eq)
    assert s["cagr_pct"] == pytest.approx((1.001 ** 365.25 - 1) * 100, rel=1e-2) and s["maxdd_pct"] == 0
    years = bt.per_year(t, eq)
    assert sum(years.values()) > 0 and len(years) >= 2
    m = bt.build_market({"A": _bars(np.linspace(1, 2, 96 * 3)), "B": _bars(np.full(96 * 3, 5.0))})
    tt, e = bt.buy_hold(m, ["A", "B"], int(m.t[0]), fee=0.0)
    assert e[0] == pytest.approx(10_000) and e[-1] == pytest.approx(5_000 * 2 + 5_000)


def test_archive_rows_in_microseconds_and_headers_are_read(tmp_path, monkeypatch):
    rows = [["open_time", "open"], ["1735689600000000", "1", "2", "0.5", "1.5", "10", "x"],
            ["1735689600000", "1", "2", "0.5", "1.5", "10"]]
    a = data.parse_rows(rows)
    assert a.shape == (2, 6) and a[0, 0] == a[1, 0] == 1735689600000
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("X-15m-2025-01.csv", "1735689600000000,1,2,0.5,1.5,10,0\n1735690500000000,1.5,2,1,1.8,11,0\n")
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "X-15m-2025-01.zip").write_bytes(buf.getvalue())
    got = data.month_bars("X", "2025-01", cache=tmp_path)                      # cached: nothing read from the network
    assert got[:, 0].tolist() == [1735689600000, 1735690500000]
    assert data.months("2025-11", "2026-02") == ["2025-11", "2025-12", "2026-01", "2026-02"]
