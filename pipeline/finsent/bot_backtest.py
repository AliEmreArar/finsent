"""A deterministic backtest of the Grok bot's written strategy ("Trend + Tepki", trade_bots id 1; AGENT_HANDOFF §37).

The live bot has no code: Grok reads the owner's rules (R regime, B size, G entries, Ç exits, Y trade reduction) every
15 minutes and answers with target weights (ai_trader.py). Here the same rules are written as code and run on real
Binance spot history (bot_backtest_data.py), so the strategy can be judged before Grok's money and tokens are spent on
it. What is modelled, and how faithfully:

- The figures Grok sees: the bot's 15-minute bars (RSI14, volume against the previous 20 bars, change of one bar) and
  the CLOSED 1h / 4h / 1d bars (EMA20/50, SMA50/200, RSI14, ATR14 and ATR as a share of the price, the high of the 20
  bars before the last one, the change over 6 bars), built from the same 15-minute history. The live host asks for the
  longer timeframes again only 5 s after a bar of them closed while it asks Grok about 3 s after its own bar closed,
  so at an hour's (4 hours', a day's) first bar Grok still sees the previous one: ``htf_lag`` = one bar of the bot's
  interval reproduces that.
- The copy's execution (TradeBots::plan / rebalance): sells first, then buys; a difference under 1 % of the bot's value
  is left alone; ONE buy per coin and rebalance, at most ``max_order`` USDT; the host sends nothing when the weights
  did not change. So an entry larger than ``max_order`` stays at ``max_order``: the next bar repeats the same target,
  which the host does not send again. Orders fill at the next 15-minute bar's open, with a fee and a slippage on each
  side. The bot's stop-loss (its value under budget x (1 - stop)) sells everything and stops the bot for good (the
  owner would have to restart it); the day's order limit pauses it until the next UTC day.
- Rules Grok applies with judgement are made exact: G4 (one new entry a bar) takes G1 before G2 before G5 and, within
  a rule, the coins in the bot's order; a holding no exit rule touches keeps its quantity (Y1: Grok writes the current
  weight); "price" is the last 15-minute close; the highest close since entry is the highest 15-minute close.

Variants (``Params``) change one thing at a time; the lab script (scripts/bot_backtest_lab.py) picks on 2020–2023 and
reports 2024–now as the out-of-sample years. Nothing here talks to Grok, Binance accounts or the database.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

import numpy as np

M15 = 900_000
TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
DAY_MS = 86_400_000


# --------------------------------------------------------------------------- indicators (vectorised, full history)
def ema(x: np.ndarray, n: int) -> np.ndarray:
    """EMA seeded with the simple average of the first ``n`` finite values (as ai_trader.ema_series); NaN before."""
    out = np.full(len(x), np.nan)
    ok = np.flatnonzero(np.isfinite(x))
    if len(ok) < n:
        return out
    start = ok[0]
    k = 2.0 / (n + 1)
    e = float(np.mean(x[start:start + n]))
    out[start + n - 1] = e
    for i in range(start + n, len(x)):
        v = x[i]
        if v == v:
            e = v * k + e * (1 - k)
        out[i] = e
    return out


def sma(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def wilder(x: np.ndarray, n: int, start: int) -> np.ndarray:
    """Wilder's smoothing of ``x`` from index ``start`` (the first n values averaged)."""
    out = np.full(len(x), np.nan)
    if len(x) - start < n:
        return out
    a = float(np.mean(x[start:start + n]))
    out[start + n - 1] = a
    for i in range(start + n, len(x)):
        a = (a * (n - 1) + x[i]) / n
        out[i] = a
    return out


def rsi(c: np.ndarray, n: int = 14) -> np.ndarray:
    """Wilder's RSI at every bar (as ai_trader.rsi on the history up to that bar)."""
    out = np.full(len(c), np.nan)
    ok = np.flatnonzero(np.isfinite(c))
    if len(ok) <= n:
        return out
    s = ok[0]
    d = np.diff(c[s:])
    d = np.nan_to_num(d)
    g, lo = wilder(np.maximum(d, 0), n, 0), wilder(np.maximum(-d, 0), n, 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(lo == 0, np.where(g > 0, 100.0, 50.0), 100.0 - 100.0 / (1.0 + g / lo))
    r[np.isnan(g)] = np.nan
    out[s + 1:] = r
    return out


def atr(h: np.ndarray, lo: np.ndarray, c: np.ndarray, n: int = 14) -> np.ndarray:
    out = np.full(len(c), np.nan)
    ok = np.flatnonzero(np.isfinite(c))
    if len(ok) <= n:
        return out
    s = ok[0]
    hh, ll, cc = h[s:], lo[s:], c[s:]
    tr = np.maximum.reduce([hh[1:] - ll[1:], np.abs(hh[1:] - cc[:-1]), np.abs(ll[1:] - cc[:-1])])
    tr = np.nan_to_num(tr)
    out[s + 1:] = wilder(tr, n, 0)
    return out


def rolling_max_prev(x: np.ndarray, n: int) -> np.ndarray:
    """The highest of the ``n`` values BEFORE each index (NaN until there are n)."""
    out = np.full(len(x), np.nan)
    if len(x) > n:
        from numpy.lib.stride_tricks import sliding_window_view

        w = sliding_window_view(x, n).max(axis=1)          # w[j] = max(x[j:j+n])
        out[n:] = w[:len(x) - n]
    return out


def change(c: np.ndarray, k: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    out[k:] = (c[k:] / c[:-k] - 1.0) * 100.0
    return out


# --------------------------------------------------------------------------- bars and features
def resample(bars: np.ndarray, tf_ms: int) -> np.ndarray:
    """15-minute bars [t, o, h, l, c, v] into ``tf_ms`` bars (UTC aligned, as Binance's): [t, o, h, l, c, v]."""
    key = (bars[:, 0] // tf_ms).astype(np.int64)
    starts = np.flatnonzero(np.concatenate([[True], np.diff(key) != 0]))
    ends = np.concatenate([starts[1:], [len(bars)]])
    out = np.empty((len(starts), 6))
    out[:, 0] = key[starts] * tf_ms
    out[:, 1] = bars[starts, 1]
    out[:, 2] = np.maximum.reduceat(bars[:, 2], starts)
    out[:, 3] = np.minimum.reduceat(bars[:, 3], starts)
    out[:, 4] = bars[ends - 1, 4]
    out[:, 5] = np.add.reduceat(bars[:, 5], starts)
    return out


def tf_features(b: np.ndarray, breakout_n: tuple[int, ...] = (20,)) -> dict[str, np.ndarray]:
    """What trend_view gives of one longer timeframe, at every bar of it."""
    h, lo, c = b[:, 2], b[:, 3], b[:, 4]
    a = atr(h, lo, c, 14)
    f = {"close": c, "ema20": ema(c, 20), "ema50": ema(c, 50), "sma50": sma(c, 50), "sma200": sma(c, 200),
         "rsi14": rsi(c, 14), "atr14": a, "atr14_pct": a / c * 100.0, "change_6": change(c, 6)}
    for n in breakout_n:
        f[f"high_prev{n}"] = rolling_max_prev(h, n)
    return f


@dataclass
class Market:
    """The aligned history of the bot's coins: a 15-minute grid ``t`` (open times) and per coin its features on it."""
    symbols: list[str]
    t: np.ndarray
    open: dict[str, np.ndarray]
    close: dict[str, np.ndarray]
    f: dict[str, dict[str, np.ndarray]]          # coin -> feature name ("15m.rsi14", "1h.atr14", ...) -> array on the grid


def build_market(raw: dict[str, np.ndarray], htf_lag_ms: int = M15, breakout_n: tuple[int, ...] = (20, 55)) -> Market:
    """``raw``: {coin: 15-minute bars}. A longer timeframe's bar is seen at a decision once it closed ``htf_lag_ms``
    before the decision (the close of the 15-minute bar)."""
    symbols = list(raw)
    t0 = min(int(a[0, 0]) for a in raw.values())
    t1 = max(int(a[-1, 0]) for a in raw.values())
    t = np.arange(t0, t1 + M15, M15, dtype=np.int64)
    opens, closes, feats = {}, {}, {}
    for s, a in raw.items():
        idx = ((a[:, 0] - t0) // M15).astype(np.int64)
        grid = np.full((len(t), 6), np.nan)
        grid[idx] = a
        o, c, v = grid[:, 1], grid[:, 4], grid[:, 5]
        opens[s] = o
        closes[s] = c
        f = {"15m.close": c, "15m.rsi14": _rsi_gappy(c), "15m.change_1": _change_gappy(c),
             "15m.volume_vs_avg20": _vol_ratio(v)}
        decide_at = t + M15                               # the close of each 15-minute bar
        for tf, ms in TF_MS.items():
            b = resample(a, ms)
            tff = tf_features(b, breakout_n if tf in ("1h", "4h", "1d") else (20,))
            closes_at = b[:, 0] + ms
            k = np.searchsorted(closes_at, decide_at - htf_lag_ms, side="right") - 1
            ok = k >= 0
            for name, arr in tff.items():
                col = np.full(len(t), np.nan)
                col[ok] = arr[k[ok]]
                f[f"{tf}.{name}"] = col
            if tf == "1h":                                # a 1-hour bot's own bars: closed at the decision, never late
                k0 = np.searchsorted(closes_at, decide_at, side="right") - 1
                ok0 = k0 >= 0
                own = {"close": b[:, 4], "rsi14": tff["rsi14"], "change_1": change(b[:, 4], 1),
                       "volume_vs_avg20": _vol_ratio(b[:, 5])}
                for name, arr in own.items():
                    col = np.full(len(t), np.nan)
                    col[ok0] = arr[k0[ok0]]
                    f[f"own1h.{name}"] = col
        feats[s] = f
    return Market(symbols, t, opens, closes, feats)


def _ffill(x: np.ndarray) -> np.ndarray:
    idx = np.where(np.isfinite(x), np.arange(len(x)), 0)
    np.maximum.accumulate(idx, out=idx)
    out = x[idx]
    out[: np.argmax(np.isfinite(x)) if np.isfinite(x).any() else len(x)] = np.nan
    return out


def _rsi_gappy(c: np.ndarray) -> np.ndarray:
    """RSI14 over the bars that exist (a missing bar, an exchange pause, does not break the series)."""
    ok = np.isfinite(c)
    out = np.full(len(c), np.nan)
    out[ok] = rsi(c[ok], 14)
    return out


def _change_gappy(c: np.ndarray) -> np.ndarray:
    prev = np.concatenate([[np.nan], _ffill(c)[:-1]])
    return (c / prev - 1.0) * 100.0


def _vol_ratio(v: np.ndarray) -> np.ndarray:
    """The bar's volume against the average of the 20 bars before it (as ai_trader.indicators)."""
    ok = np.isfinite(v)
    out = np.full(len(v), np.nan)
    vv = v[ok]
    avg = np.full(len(vv), np.nan)
    if len(vv) > 20:
        c = np.cumsum(np.insert(vv, 0, 0.0))
        avg[20:] = (c[20:-1] - c[:-21]) / 20
    with np.errstate(divide="ignore", invalid="ignore"):
        out[ok] = np.where(avg > 0, vv / avg, np.nan)
    return out


# --------------------------------------------------------------------------- the rules
@dataclass(frozen=True)
class Params:
    name: str = "base"
    cadence: int = 1                      # decide every n-th 15-minute bar (4 = once an hour, at the hour's close)
    own_tf: str = "15m"                   # 1h: the rules' "15dk" figures read from 1-hour bars (a 1-hour bot)
    g1: bool = True
    g2: bool = True
    g5: bool = True
    regime: str = "d200"                  # d200: as written (1d SMA200/SMA50 + 4h EMA20/50); d50: 1d close > SMA50 instead
    r4: str = "written"                   # written | fixed (BTC neutral: alts half; BTC weak: none) | off
    stop_atr: float = 2.0                 # Ç2 for G1/G2 (x ATR of stop_tf)
    stop_atr_g5: float = 1.5
    trail_atr: float = 3.0                # Ç3
    stop_tf: str = "1h"                   # the ATR the stops are measured in
    breakout_tf: str = "1h"
    breakout_n: int = 20
    volume_min: float = 1.2               # G1's 15m volume_vs_avg20 floor (0: no filter)
    chase: bool = True                    # G3
    trend_exit: bool = True               # Ç4
    regime_exit: bool = True              # Ç1
    size_num: float = 3.0                 # B1 ham = size_num / 1d atr14_pct, at most size_cap
    size_cap: float = 1.5
    size_fixed: float | None = None       # a fixed weight instead of B1/B2
    neutral_mult: float = 0.5
    coin_max: float = 0.35
    total_max: float = 0.95
    min_hold_h: float = 4.0               # Y2
    reentry_h: float = 2.0                # Y3
    g5_weight: float = 0.08
    g5_total: float = 0.24
    budget: float = 10_000.0
    max_order: float | None = 2_500.0
    bot_stop_pct: float | None = 15.0
    max_orders_day: int = 40
    fee: float = 0.001
    slip: float = 0.0005
    band: float = 0.01                    # TradeBots::plan leaves a difference under 1 % of the value alone

    def but(self, **kw) -> "Params":
        return replace(self, **kw)


@dataclass
class Pos:
    qty: float
    cost: float
    rule: str                             # G1 | G2 | G5
    at: int                               # grid index of the decision that opened it
    peak: float
    halved: bool = False


@dataclass
class Result:
    params: Params
    t: np.ndarray                         # grid open times of the marked bars
    equity: np.ndarray
    invested: np.ndarray
    orders: int = 0
    trips: list = field(default_factory=list)   # (coin, rule, entry index, exit index, gain, exit rule)
    fees: float = 0.0
    stopped_at: int | None = None         # ms of the bar the bot's stop-loss fired at
    capped_days: int = 0
    max_orders_in_day: int = 0
    entries: dict = field(default_factory=dict)
    entry_bars: list = field(default_factory=list)   # grid indices of the decisions that opened a holding


def regimes(m: Market, p: Params) -> dict[str, np.ndarray]:
    """1 strong, 2 neutral, 3 weak, per coin and bar (a missing figure makes its condition false)."""
    out = {}
    for s in m.symbols:
        f = m.f[s]
        d_close, d50, d200 = f["1d.close"], f["1d.sma50"], f["1d.sma200"]
        h4 = f["4h.ema20"] > f["4h.ema50"]
        if p.regime == "d50":
            above = d_close > d50
            strong = above & h4 & (d50 > d200)
        elif p.regime == "d50b":                                     # no 200-day condition at all
            above = d_close > d50
            strong = above & h4
        else:
            above = d_close > d200
            strong = above & (d50 > d200) & h4
        r = np.full(len(m.t), 3, dtype=np.int8)
        r[above | h4] = 2
        r[strong] = 1
        out[s] = r
    return out


def run(m: Market, p: Params, start_ms: int | None = None, end_ms: int | None = None) -> Result:
    """The bot from ``start_ms`` (a fresh budget) to ``end_ms``."""
    t = m.t
    i0 = 0 if start_ms is None else int(np.searchsorted(t, start_ms))
    i1 = len(t) if end_ms is None else int(np.searchsorted(t, end_ms))
    syms = m.symbols
    reg = regimes(m, p)
    bk = f"{p.breakout_tf}.high_prev{p.breakout_n}"
    st = f"{p.stop_tf}.atr14"
    F = {s: m.f[s] for s in syms}
    if p.own_tf == "1h":                                  # a 1-hour bot: its "15dk" figures are its own 1-hour bars
        F = {s: {**m.f[s], **{f"15m.{k}": m.f[s][f"own1h.{k}"] for k in ("close", "rsi14", "change_1", "volume_vs_avg20")}}
             for s in syms}
    C = {s: m.close[s] for s in syms}
    O = {s: m.open[s] for s in syms}
    last_px = {s: _ffill(C[s]) for s in syms}

    # entry conditions, vectorised (the loop only looks closer at a bar where one holds or where the bot holds a coin)
    g1c, g2c, g5c = {}, {}, {}
    for s in syms:
        f = F[s]
        chase_ok = ~((f["15m.rsi14"] > 75) | (f["1h.change_6"] > 8)) if p.chase else np.ones(len(t), bool)
        vol_ok = f["15m.volume_vs_avg20"] >= p.volume_min if p.volume_min > 0 else np.ones(len(t), bool)
        brk = f[f"{p.breakout_tf}.close"] > f[bk]
        g1c[s] = (p.g1 & (reg[s] <= 2) & brk & (f["1h.ema20"] > f["1h.ema50"]) & vol_ok & chase_ok
                  & (f["1d.atr14_pct"] > 0))
        g2c[s] = (p.g2 & (reg[s] == 1) & (f["1h.close"] > f["1h.ema50"]) & (f["15m.rsi14"] < 30) & chase_ok
                  & (f["1d.atr14_pct"] > 0))
        g5c[s] = (p.g5 & (reg[s] >= 2) & (f["1h.rsi14"] < 30) & (f["15m.change_1"] > 0) & (f["15m.rsi14"] > 30))
    any_entry = np.zeros(len(t), bool)
    for s in syms:
        any_entry |= g1c[s] | g2c[s] | g5c[s]

    cash = p.budget
    pos: dict[str, Pos] = {}
    exits: dict[str, int] = {}
    n = i1 - i0
    eq = np.empty(n)
    inv = np.empty(n)
    res = Result(p, t[i0:i1], eq, inv)
    orders_day: dict[int, int] = {}
    paused_day = -1
    stopped = False
    pending: tuple | None = None          # (decision index, targets, rule of new entries, why each exit)
    bars_h = 0.25

    def value_at(i: int) -> float:
        return cash + sum(ps.qty * last_px[s][i] for s, ps in pos.items())

    for i in range(i0, i1):
        # 1) orders decided at the previous bar fill at this bar's open
        if pending is not None:
            d_i, targets, rules, whys = pending
            pending = None
            day = int(t[i] // DAY_MS)
            eq_px = {s: (O[s][i] if O[s][i] == O[s][i] else last_px[s][i - 1]) for s in syms}
            equity = cash + sum(ps.qty * eq_px[s] for s, ps in pos.items())
            band = p.band * equity
            limit = None if stopped else p.max_orders_day - orders_day.get(day, 0)
            placed = 0
            for side in ("sell", "buy"):
                for s in syms:
                    px = O[s][i]
                    if px != px or (limit is not None and placed >= limit):
                        continue
                    have = pos[s].qty * px if s in pos else 0.0
                    want = equity * targets.get(s, 0.0)
                    diff = want - have
                    if side == "sell" and s in pos and diff < -band:
                        q = pos[s].qty if targets.get(s, 0.0) <= 0 else min(pos[s].qty, -diff / px)
                        fill = px * (1 - p.slip)
                        cash += q * fill * (1 - p.fee)
                        res.fees += q * px * (p.fee + p.slip)
                        ps = pos[s]
                        if q >= ps.qty * (1 - 1e-9):
                            res.trips.append((s, ps.rule, ps.at, i, (q * fill * (1 - p.fee)) / ps.cost - 1,
                                              whys.get(s, "?")))
                            del pos[s]
                            exits[s] = i
                        else:
                            ps.cost *= 1 - q / ps.qty
                            ps.qty -= q
                        placed += 1
                    elif side == "buy" and diff > band and not stopped:
                        amount = min(diff, p.max_order or diff, cash)
                        if amount < 10.0:
                            continue
                        fill = px * (1 + p.slip)
                        q = amount * (1 - p.fee) / fill
                        cash -= amount
                        res.fees += amount * (p.fee + p.slip)
                        if s in pos:
                            pos[s].qty += q
                            pos[s].cost += amount
                        else:
                            pos[s] = Pos(q, amount, rules.get(s, "G1"), d_i, C[s][d_i])
                            res.entries[rules.get(s, "G1")] = res.entries.get(rules.get(s, "G1"), 0) + 1
                        placed += 1
            if placed:
                orders_day[day] = orders_day.get(day, 0) + placed
                res.orders += placed
                if limit is not None and orders_day[day] >= p.max_orders_day:
                    paused_day = day
                    res.capped_days += 1

        # 2) mark the bar's close
        for s, ps in pos.items():
            c = C[s][i]
            if c == c and c > ps.peak:
                ps.peak = c
        v = value_at(i)
        eq[i - i0] = v
        inv[i - i0] = v - cash
        if stopped:
            continue
        # 3) the bot's stop-loss: everything sold at the next open, the bot stops
        if p.bot_stop_pct and v < p.budget * (1 - p.bot_stop_pct / 100):
            stopped = True
            res.stopped_at = int(t[i])
            if pos:
                pending = (i, {}, {}, {s: "STOP" for s in pos})
            continue
        if p.cadence > 1 and (t[i] + M15) % (p.cadence * M15) != 0:
            continue
        if int((t[i] + M15) // DAY_MS) == paused_day or (not pos and not any_entry[i]) or i + 1 >= i1:
            continue
        # 4) the decision at this bar's close
        targets: dict[str, float] = {}
        new_rules: dict[str, str] = {}
        whys: dict[str, str] = {}
        for s, ps in pos.items():
            targets[s] = ps.qty * last_px[s][i] / v           # Y1: a holding nothing touches keeps its weight
        changed = False
        btc_reg = reg[syms[0]][i] if syms and syms[0].startswith("BTC") else 1
        for s, ps in list(pos.items()):
            f = F[s]
            price = C[s][i]
            if price != price:
                continue
            a = f[st][i]
            entry = ps.cost / ps.qty
            held_h = (i - ps.at) * bars_h
            out = False
            k = p.stop_atr_g5 if ps.rule == "G5" else p.stop_atr
            if a == a and price < entry - k * a:                                   # Ç2
                out = "C2"
            elif ps.rule in ("G1", "G2"):
                if p.regime_exit and reg[s][i] == 3:                               # Ç1
                    out = "C1"
                elif held_h >= p.min_hold_h:                                       # Y2
                    if a == a and price < ps.peak - p.trail_atr * a:               # Ç3
                        out = "C3"
                    elif p.trend_exit and f["1h.close"][i] < f["1h.ema50"][i] and f["4h.ema20"][i] < f["4h.ema50"][i]:
                        out = "C4"                                                 # Ç4
                    elif ps.rule == "G2" and ((a == a and price >= entry + 1.5 * a) or f["15m.rsi14"][i] > 70
                                              or held_h > 24):                     # Ç5
                        out = "C5"
                    elif ps.rule == "G1" and not ps.halved and f["1d.rsi14"][i] > 80:   # Ç6
                        ps.halved = True
                        targets[s] = targets[s] / 2
                        changed = True
            elif ps.rule == "G5":
                if ((a == a and price >= entry + a) or f["1h.close"][i] > f["1h.ema20"][i]
                        or f["15m.rsi14"][i] > 65 or held_h > 12):                 # Ç8
                    out = "C8"
            if out:
                targets[s] = 0.0
                whys[s] = out
                changed = True
        # G4: one new entry a bar, G1 before G2 before G5, coins in the bot's order
        if any_entry[i]:
            total = sum(targets.values())
            g5_total = sum(w for s, w in targets.items() if pos[s].rule == "G5")
            pick = None
            for rule, cond in (("G1", g1c), ("G2", g2c), ("G5", g5c)):
                for s in syms:
                    if s in pos or not cond[s][i]:
                        continue
                    if s in exits and (i - exits[s]) * bars_h < p.reentry_h:      # Y3
                        continue
                    if rule == "G5":
                        w = p.g5_weight
                        if g5_total + w > p.g5_total + 1e-9:
                            continue
                    else:
                        r = reg[s][i]
                        if p.size_fixed is not None:
                            w = p.size_fixed * (1.0 if r == 1 else p.neutral_mult)
                        else:
                            ham = min(p.size_cap, p.size_num / F[s]["1d.atr14_pct"][i])
                            w = ham / len(syms) * (1.0 if r == 1 else p.neutral_mult)
                        if rule == "G2":
                            w /= 2
                        if s != syms[0] and syms[0].startswith("BTC") and p.r4 != "off":   # R4
                            if p.r4 == "written":
                                if btc_reg == 2:
                                    continue
                                if btc_reg == 3:
                                    w /= 2
                            else:
                                if btc_reg == 3:
                                    continue
                                if btc_reg == 2:
                                    w /= 2
                        w = min(w, p.coin_max)
                    w = min(w, p.total_max - total)
                    if w < 0.02:
                        continue
                    pick = (s, w, rule)
                    break
                if pick:
                    break
            if pick:
                s, w, rule = pick
                targets[s] = w
                new_rules[s] = rule
                changed = True
                res.entry_bars.append(i)
        if changed:
            pending = (i, targets, new_rules, whys)
    res.max_orders_in_day = max(orders_day.values()) if orders_day else 0
    return res


# --------------------------------------------------------------------------- the quiet-bar gate, replayed
def wake_mask(m: Market, s: str, gate: dict) -> np.ndarray:
    """At which bars any wake group of ``gate`` (ai_trader.clean_gate) holds for coin ``s`` ("bar.x" read as the
    15-minute figure; a missing figure makes its comparison true, as in the host)."""
    f = m.f[s]
    out = np.zeros(len(m.t), bool)
    ops = {"<": np.less, "<=": np.less_equal, ">": np.greater, ">=": np.greater_equal}
    for group in gate["wake"]:
        ok = np.ones(len(m.t), bool)
        for field_, op, rhs, factor in group:
            a = f[field_.replace("bar.", "15m.", 1)]
            b = f[rhs.replace("bar.", "15m.", 1)] if isinstance(rhs, str) else np.full(len(m.t), float(rhs))
            known = np.isfinite(a) & np.isfinite(b)
            ok &= ~known | ops[op](np.where(known, a, 0), np.where(known, b, 0) * factor)
        out |= ok
    return out


def gate_replay(m: Market, res: Result, gate: dict, start_ms: int, htf_lag_ms: int = M15, cadence: int = 1) -> dict:
    """The gate of the host (ai_trader.gate_says) over a backtest's bars: which decision bars it would have kept from
    Grok, taking the backtest's own decision as Grok's answer at every bar that is asked. ``violations``: bars where
    the strategy OPENED a holding but the gate would have skipped (must be 0 for a sound gate)."""
    i0 = int(np.searchsorted(m.t, start_ms))
    n = len(res.equity)
    wake = np.zeros(len(m.t), bool)
    for s in m.symbols:
        wake |= wake_mask(m, s, gate)
    every = gate["every_new"]
    tf_ms = TF_MS[every] if every else None
    quiet_bars = gate["max_quiet_minutes"] / 15.0
    entries = set(res.entry_bars)
    last = None                                     # (index, cash, stamp) of the last asked bar
    asked = skipped = violations = 0
    for j in range(n):
        i = i0 + j
        if cadence > 1 and (m.t[i] + M15) % (cadence * M15) != 0:
            continue
        flat = res.invested[j] <= 1.0
        stamp = ((m.t[i] + M15 - htf_lag_ms) // tf_ms) if tf_ms else 0
        skip = (flat and last is not None and last[1] and (i - last[0]) < quiet_bars and stamp == last[2]
                and not wake[i])
        if skip:
            skipped += 1
            violations += i in entries
        else:
            asked += 1
            last = (i, flat and i not in entries, stamp)
    days = n / 96
    return {"decision_bars": asked + skipped, "asked": asked, "skipped": skipped, "violations": violations,
            "calls_per_day": asked / days if days else None, "skipped_pct": 100.0 * skipped / max(1, asked + skipped)}


# --------------------------------------------------------------------------- measures
def daily(t: np.ndarray, equity: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(UTC day start ms, the equity at each day's last bar)."""
    day = (t // DAY_MS).astype(np.int64)
    last = np.flatnonzero(np.concatenate([np.diff(day) != 0, [True]]))
    return day[last] * DAY_MS, equity[last]


def stats(t: np.ndarray, equity: np.ndarray, invested: np.ndarray | None = None) -> dict:
    d, e = daily(t, equity)
    if len(e) < 2:
        return {}
    years = (t[-1] - t[0] + M15) / (365.25 * DAY_MS)
    r = np.diff(e) / e[:-1]
    peak = np.maximum.accumulate(equity)
    dd = float(np.min(equity / peak - 1))
    sd = float(np.std(r, ddof=1))
    out = {"start": datetime.fromtimestamp(t[0] / 1000, timezone.utc).strftime("%Y-%m-%d"),
           "end": datetime.fromtimestamp(t[-1] / 1000, timezone.utc).strftime("%Y-%m-%d"),
           "final": float(equity[-1]), "total_pct": float(equity[-1] / equity[0] - 1) * 100,
           "cagr_pct": ((equity[-1] / equity[0]) ** (1 / years) - 1) * 100 if years > 0 else math.nan,
           "maxdd_pct": dd * 100,
           "sharpe": float(np.mean(r) / sd * math.sqrt(365)) if sd > 0 else 0.0,
           "vol_pct": sd * math.sqrt(365) * 100}
    if invested is not None:
        out["exposure_pct"] = float(np.mean(invested / equity)) * 100
        out["in_market_pct"] = float(np.mean(invested > 1.0)) * 100
    return out


def summary(res: Result) -> dict:
    s = stats(res.t, res.equity, res.invested)
    years = len(res.t) / (365.25 * 96)
    s["orders"] = res.orders
    s["trips"] = len(res.trips)
    wins = [tr[4] for tr in res.trips]
    s["win_pct"] = (100.0 * sum(g > 0 for g in wins) / len(wins)) if wins else None
    s["avg_trip_pct"] = (100.0 * float(np.mean(wins))) if wins else None
    s["fees"] = res.fees
    s["fee_drag_pct_yr"] = 100.0 * res.fees / float(np.mean(res.equity)) / years if years > 0 else None
    s["stopped"] = (datetime.fromtimestamp(res.stopped_at / 1000, timezone.utc).strftime("%Y-%m-%d")
                    if res.stopped_at is not None else None)
    s["max_orders_day"] = res.max_orders_in_day
    s["entries"] = dict(res.entries)
    return s


def per_year(t: np.ndarray, equity: np.ndarray) -> dict[int, float]:
    d, e = daily(t, equity)
    years = np.array([datetime.fromtimestamp(x / 1000, timezone.utc).year for x in d])
    out = {}
    prev = equity[0]
    for y in sorted(set(years)):
        last = e[years == y][-1]
        out[int(y)] = (last / prev - 1) * 100
        prev = last
    return out


def buy_hold(m: Market, symbols: list[str], start_ms: int, end_ms: int | None = None, budget: float = 10_000.0,
             fee: float = 0.001) -> tuple[np.ndarray, np.ndarray]:
    """Equal parts of the budget in each coin at its first price from ``start_ms`` (cash until a coin is listed)."""
    i0 = int(np.searchsorted(m.t, start_ms))
    i1 = len(m.t) if end_ms is None else int(np.searchsorted(m.t, end_ms))
    part = budget / len(symbols)
    eq = np.zeros(i1 - i0)
    for s in symbols:
        px = _ffill(m.close[s])[i0:i1]
        first = np.argmax(np.isfinite(px)) if np.isfinite(px).any() else len(px)
        q = part * (1 - fee) / px[first] if first < len(px) else 0.0
        col = np.full(i1 - i0, part)
        col[first:] = q * px[first:]
        eq += col
    return m.t[i0:i1], eq
