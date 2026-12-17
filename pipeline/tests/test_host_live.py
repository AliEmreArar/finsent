"""The live bots' daemon: bars, completeness, what is sent to the copy and when, the stop-loss, the plan, the workers.

No network here except where marked: the websocket, REST, the copy and the runner are fakes. One test starts the real
sandbox (unshare + node --permission + runner.js --serve) where this machine can make one, and checks it has no network.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from finsent import host_bots, host_live as hl

SERVER = Path(__file__).resolve().parents[2] / "scripts" / "server"
T0 = 1_765_015_200_000                     # 2025-12-06T10:00:00Z, a whole hour
MIN = 60_000


def kline(sym, t, close, closed=True, interval="1m"):
    return json.dumps({"stream": f"{sym.lower()}@kline_{interval}", "data": {"e": "kline", "s": sym, "k": {
        "t": t, "T": t + MIN - 1, "s": sym, "i": interval, "o": "1.0", "h": str(close * 1.01), "l": "0.5",
        "c": str(close), "v": "12.5", "x": closed}}})


def plan_bot(bot=1, mode="live", symbols=("BTCUSDT", "ETHUSDT"), interval="1m", **kw):
    b = {"bot": bot, "mode": mode, "network": "testnet", "interval": interval, "symbols": list(symbols),
         "code": "const strategy = {}" if mode == "live" else None, "params": {}, "config": {},
         "prompt": "RSI düşükse al" if mode == "ai" else None, "news": False, "budget": 100.0, "cash": 100.0,
         "positions": {}, "max_order": 50.0, "last_targets": None, "last_bar_at": None, "stop_loss_pct": None}
    b.update(kw)
    return b


def bars(n, start=T0, step=MIN, price=100.0):
    return [hl.Bar(start + i * step, price, price, price, price + i * 0.0, 1.0) for i in range(n)]


def core_with(*bots, warm=50):
    core = hl.Core()
    core.apply_plan(hl.clean_plan({"bots": list(bots)}))
    for buf in core.buffers.values():
        buf.merge(bars(warm, start=T0 - warm * MIN))
    return core


# --------------------------------------------------------------------------- streams and bars
def test_stream_names_urls_and_chunks_per_network():
    assert hl.stream_name("BTCUSDT", "1s") == "btcusdt@kline_1s"
    assert hl.stream_url("testnet", ["btcusdt@kline_1m", "ethusdt@kline_1m"]) == \
        "wss://stream.testnet.binance.vision/stream?streams=btcusdt@kline_1m/ethusdt@kline_1m"
    assert hl.stream_url("live", ["a"]).startswith("wss://data-stream.binance.vision/stream?streams=")
    names = {f"c{i:03d}usdt@kline_1m" for i in range(450)}
    chunks = hl.stream_chunks(names, 200)
    assert [len(c) for c in chunks] == [200, 200, 50] and set().union(*chunks) == names
    assert hl.stream_chunks(list(names)[::-1], 200) == chunks                          # same set, same chunks


def test_a_kline_message_is_parsed_and_anything_else_is_not():
    sym, iv, bar, closed = hl.parse_kline(kline("BTCUSDT", T0, 101.5))
    assert (sym, iv, closed) == ("BTCUSDT", "1m", True) and bar == hl.Bar(T0, 1.0, 101.5 * 1.01, 0.5, 101.5, 12.5)
    assert hl.parse_kline(kline("BTCUSDT", T0, 1, closed=False))[3] is False
    for bad in ("not json", '{"result": null, "id": 1}', json.dumps({"data": {"k": {"s": "X", "i": "2m", "t": 1}}}),
                json.dumps({"data": {"k": {"s": "X", "i": "1m", "t": 1, "o": "x", "h": 1, "l": 1, "c": 1, "v": 1}}})):
        assert hl.parse_kline(bad) is None


def test_rest_klines_keep_only_closed_bars():
    rows = [[T0, "1", "2", "0.5", "1.5", "10", T0 + MIN - 1, "x"], [T0 + MIN, "1", "2", "0.5", "1.6", "10", T0 + 2 * MIN - 1, "x"],
            ["bad"], [T0 + 2 * MIN, "nan", "2", "0.5", "1.6", "10", T0 + 3 * MIN - 1], [T0 + 3 * MIN, "1", "1", "1", "1", "1", T0 + 4 * MIN - 1]]
    out = hl.parse_rest(rows, now_ms=T0 + 2 * MIN - 500)                               # the second bar is still forming
    assert [b.t for b in out] == [T0] and out[0].c == 1.5
    # the last row is the forming bar even when this machine's clock, running fast, says it has closed
    assert [b.t for b in hl.parse_rest(rows, now_ms=T0 + 60 * MIN)] == [T0, T0 + MIN]
    assert hl.parse_rest({"code": -1121}, T0) == []


def test_the_bar_buffer_rolls_merges_and_gives_iso_dates():
    buf = hl.BarBuffer(maxlen=5)
    assert buf.last_t is None and buf.add(bars(1)[0])
    assert not buf.add(hl.Bar(T0, 1, 1, 1, 9, 1)) and buf.bars[-1].c == 9                  # the same bar again replaces
    assert not buf.add(hl.Bar(T0 - MIN, 1, 1, 1, 1, 1))                                     # older is ignored
    for b in bars(10, start=T0 + MIN):
        buf.add(b)
    assert len(buf.bars) == 5 and buf.last_t == T0 + 10 * MIN
    buf.merge(bars(3, start=T0 + 9 * MIN) + [hl.Bar(T0 + 11 * MIN, 2, 2, 2, 2, 2)])
    assert [b.t for b in buf.bars][-2:] == [T0 + 10 * MIN, T0 + 11 * MIN] and len(buf.bars) == 5
    s = buf.series(2)
    assert s["date"] == ["2025-12-06T10:10:00Z", "2025-12-06T10:11:00Z"] and s["close"] == [100.0, 2.0]
    assert set(s) == {"date", "open", "high", "low", "close", "volume"}


def test_iso_times_both_ways():
    assert hl.iso(T0) == "2025-12-06T10:00:00Z" and hl.ms_of("2025-12-06T10:00:00Z") == T0
    assert hl.ms_of("2025-12-06 10:00:00.000") == T0 and hl.ms_of("2025-12-06T13:00:00+03:00") == T0
    assert hl.ms_of(None) is None and hl.ms_of("dün") is None


def test_how_much_to_ask_rest_for():
    buf = hl.BarBuffer()
    assert hl.fill_plan(buf, "1m", T0) == hl.WARM_BARS
    buf.add(hl.Bar(T0, 1, 1, 1, 1, 1))
    assert hl.fill_plan(buf, "1m", T0 + 2 * MIN - 1) == 0                                    # the next bar is the stream's
    assert hl.fill_plan(buf, "1m", T0 + 5 * MIN + 10) == 6                                   # four missed, and a margin
    assert hl.fill_plan(buf, "1s", T0 + 10_000_000) == hl.MAX_BARS


# --------------------------------------------------------------------------- completeness and the grace time
def test_a_bot_is_evaluated_once_every_coin_has_the_bar_or_after_three_seconds():
    core = core_with(plan_bot(1), plan_bot(2, symbols=("BTCUSDT",)))
    t = T0
    ready = core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(t, 1, 1, 1, 101, 1), True, now=1000.0)
    assert ready == [(2, t)]                                                                 # bot 2 has only BTC
    assert core.due(1002.0) == []
    ready = core.on_kline("testnet", "ETHUSDT", "1m", hl.Bar(t, 1, 1, 1, 11, 1), True, now=1001.0)
    assert ready == [(1, t)] and core.waiting == {}
    assert core.begin(1, t) and not core.begin(1, t)                                         # once per bar
    # the next bar: ETH never comes; after the grace time bot 1 runs with what is there
    core.begin(2, t)
    core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(t + MIN, 1, 1, 1, 102, 1), True, now=1060.0)
    assert core.due(1062.9) == [] and core.due(1063.0) == [(1, t + MIN)]
    # an update of a bar still forming changes the price only
    assert core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(t + 2 * MIN, 1, 1, 1, 99, 1), False, now=1070.0) == []
    assert core.prices[("testnet", "BTCUSDT")] == 99 and core.buffers[("testnet", "BTCUSDT", "1m")].last_t == t + MIN
    # another network or interval is another stream
    assert core.on_kline("live", "BTCUSDT", "1m", hl.Bar(t + 3 * MIN, 1, 1, 1, 1, 1), True, now=1080.0) == []


def test_complete_and_the_data_handed_to_a_strategy():
    assert hl.complete(["A", "B"], {"A": 5, "B": 6}, 5) and not hl.complete(["A", "B"], {"A": 5, "B": None}, 5)
    core = core_with(plan_bot(1), warm=40)
    data = core.request_data(1)
    assert set(data) == {"BTCUSDT", "ETHUSDT"} and len(data["BTCUSDT"]["close"]) == 40
    assert data["BTCUSDT"]["date"][-1] == hl.iso(T0 - MIN)
    assert core_with(plan_bot(1), warm=10).request_data(1) is None                           # too short a history: not yet
    assert hl.timeout_ms("1s") < hl.timeout_ms("1m") == hl.MAX_TIMEOUT_MS


# --------------------------------------------------------------------------- what is sent, and when
def test_weights_changed_with_a_tolerance():
    assert hl.weights_changed({"A": 0.5}, None)
    assert not hl.weights_changed({"A": 0.503}, {"A": 0.5})
    assert hl.weights_changed({"A": 0.51}, {"A": 0.5})
    assert hl.weights_changed({}, {"A": 0.5}) and not hl.weights_changed({"A": 0.004}, {})
    assert not hl.weights_changed({}, {})


def test_coalescing_keeps_the_newest_but_never_drops_a_stop():
    a, b = {"bot": 1, "targets": {"A": 0.1}}, {"bot": 1, "targets": {"A": 0.2}}
    stop = {"bot": 1, "targets": {}, "stop": True}
    assert hl.coalesce(None, a) is a and hl.coalesce(a, b) is b and hl.coalesce(stop, b) is stop and hl.coalesce(a, stop) is stop


def test_clean_targets_like_the_copy():
    assert hl.clean_targets({"BTCUSDT": 0.6, "ETHUSDT": 0.6, "DOGEUSDT": 0.5, "XUSDT": True}, ["BTCUSDT", "ETHUSDT"]) == \
        {"BTCUSDT": 0.5, "ETHUSDT": 0.5}
    assert hl.clean_targets({"BTCUSDT": -1, "ETHUSDT": 0}, ["BTCUSDT", "ETHUSDT"]) == {}


def test_only_changed_weights_wait_to_be_sent_and_newer_replace_older():
    core = core_with(plan_bot(1, last_targets={"BTCUSDT": 0.5}, last_bar_at="2025-12-06T09:59:00Z"))
    assert core.last_eval[1] == T0 - MIN                                                     # what the copy applied is not done again
    assert not core.decided(1, T0, {"ok": True, "targets": {"BTCUSDT": 0.502}}, 1.0)          # within the tolerance
    assert core.decided(1, T0, {"ok": True, "targets": {"BTCUSDT": 0.3}}, 1.0)
    assert core.pending[1] == {"bot": 1, "bar_at": "2025-12-06T10:00:00Z", "ok": True, "targets": {"BTCUSDT": 0.3}}
    assert core.decided(1, T0 + MIN, {"ok": True, "targets": {"BTCUSDT": 0.2}, "reason": "r"}, 2.0)
    assert core.pending[1]["targets"] == {"BTCUSDT": 0.2} and core.pending[1]["reason"] == "r"
    assert not core.decided(1, T0 + 2 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.5}}, 3.0)   # back where the copy is
    assert 1 not in core.pending
    # while a request is on its way, a new result is compared with what is on its way
    core.decided(1, T0 + 3 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.1}}, 4.0)
    sent = core.take()
    assert [r["targets"] for r in sent] == [{"BTCUSDT": 0.1}] and core.pending == {} and 1 in core.inflight
    assert not core.decided(1, T0 + 4 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.1}}, 5.0)
    assert core.decided(1, T0 + 4 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.5}}, 5.0)    # back to the accepted: still a change


def test_a_strategy_error_goes_to_the_copy_once_in_a_while():
    core = core_with(plan_bot(1))
    assert core.decided(1, T0, {"ok": False, "error": "onBar hatası"}, 0.0)
    assert core.pending[1]["ok"] is False and core.pending[1]["error"] == "onBar hatası"
    core.take()
    assert not core.decided(1, T0 + MIN, {"ok": False, "error": "onBar hatası"}, 60.0)       # the same error: only logged
    assert core.decided(1, T0 + 2 * MIN, {"ok": False, "error": "başka"}, 120.0)
    core.pending.clear()
    assert core.decided(1, T0 + 3 * MIN, {"ok": False, "error": "başka"}, 120.0 + hl.ERROR_RESEND_S)
    assert core.errors_last_hour(120.0 + hl.ERROR_RESEND_S) == 4 and core.errors_last_hour(5000.0) == 0


def test_the_copys_answer_moves_the_accepted_weights_or_keeps_the_result_for_another_try():
    core = core_with(plan_bot(1), plan_bot(2, symbols=("BTCUSDT",)))
    core.decided(1, T0, {"ok": True, "targets": {"BTCUSDT": 0.4}}, 0.0)
    core.decided(2, T0, {"ok": True, "targets": {"BTCUSDT": 0.9}}, 0.0)
    sent = core.take()
    # the copy is waking up: both kept; bot 1 got newer weights meanwhile, which win
    core.decided(1, T0 + MIN, {"ok": True, "targets": {"BTCUSDT": 0.7}}, 1.0)
    delay, statuses = core.answered(sent, 503, None, 2.0)
    assert 1 <= delay <= 1.34 and statuses == {} and core.inflight == {}
    assert core.pending[1]["targets"] == {"BTCUSDT": 0.7} and core.pending[2]["targets"] == {"BTCUSDT": 0.9}
    sent = core.take()
    body = {"status": "done", "results": [{"bot": 1, "status": "traded", "orders": 2}, {"bot": 2, "status": "skipped"}]}
    delay, statuses = core.answered(sent, 200, body, 3.0)
    assert delay is None and statuses == {1: "traded", 2: "skipped"}
    assert core.accepted[1] == {"BTCUSDT": 0.7} and core.accepted[2] is None
    # a refusal (deploy the new code, a wrong token) is not tried again with the same result
    core.decided(2, T0 + 2 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.8}}, 4.0)
    delay, _ = core.answered(core.take(), 404, None, 5.0)
    assert delay == 30.0 and core.pending == {}
    # a failed trade (Binance refused) puts the bot in a cool-down: its next weights wait, a stop does not
    core.decided(1, T0 + 3 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.1}}, 6.0)
    core.answered(core.take(6.0), 200, {"status": "done", "results": [{"bot": 1, "status": "failed", "error": "balance"}]}, 6.0)
    core.decided(1, T0 + 4 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.2}}, 7.0)
    assert core.take(7.0) == [] and 1 in core.pending
    assert [r["targets"] for r in core.take(6.0 + hl.FAILED_COOLDOWN_S)] == [{"BTCUSDT": 0.2}]
    core.inflight.clear()
    core.accepted[1] = {"BTCUSDT": 0.7}
    # "too soon" (another trade of the bot within three seconds): the copy left the bar unmarked, the result goes again
    core.cooldown.clear()
    core.decided(1, T0 + 5 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.3}}, 70.0)
    sent = core.take(70.0)
    delay, statuses = core.answered(sent, 200, {"status": "done", "results": [
        {"bot": 1, "status": "skipped", "error": "too soon after the last trade"}]}, 70.0)
    assert delay == hl.SPACING_RETRY_S and statuses == {1: "skipped"} and core.pending[1] == sent[0]
    core.pending.clear()
    # at most MAX_RESULTS a request; the rest waits for the next
    many = hl.Core()
    many.apply_plan(hl.clean_plan({"bots": [plan_bot(i, symbols=("BTCUSDT",)) for i in range(1, 61)]}))
    for i in range(1, 61):
        many.decided(i, T0, {"ok": True, "targets": {"BTCUSDT": 0.5}}, 0.0)
    assert len(many.take(0.0)) == hl.MAX_RESULTS and len(many.pending) == 60 - hl.MAX_RESULTS
    # a result that equals the accepted weights by the time it would leave is dropped
    core.pending[1] = {"bot": 1, "bar_at": hl.iso(T0 + 5 * MIN), "ok": True, "targets": {"BTCUSDT": 0.7}}
    assert core.take() == []


def test_a_new_plan_takes_the_copys_weights_unless_ours_are_newer():
    core = core_with(plan_bot(1))
    core.decided(1, T0, {"ok": True, "targets": {"BTCUSDT": 0.4}}, 0.0)
    core.answered(core.take(), 200, {"status": "done", "results": [{"bot": 1, "status": "traded"}]}, 1.0)
    core.apply_plan(hl.clean_plan({"bots": [plan_bot(1, last_targets={"BTCUSDT": 0.1}, last_bar_at=hl.iso(T0 - MIN))]}))
    assert core.accepted[1] == {"BTCUSDT": 0.4}                                              # the plan was read before our trade
    core.apply_plan(hl.clean_plan({"bots": [plan_bot(1, last_targets={"BTCUSDT": 0.2}, last_bar_at=hl.iso(T0 + MIN))]}))
    assert core.accepted[1] == {"BTCUSDT": 0.2}
    core.apply_plan({})
    assert core.accepted == {} and core.buffers == {} and core.index == {}


# --------------------------------------------------------------------------- the stop-loss
def test_the_stop_loss_by_this_hosts_prices():
    assert hl.bot_value(10.0, {"BTCUSDT": 2.0}, {"BTCUSDT": 5.0}) == 20.0
    assert hl.bot_value(10.0, {"BTCUSDT": 2.0}, {}) is None                                   # no price: no judgement
    bot = {"budget": 100.0, "stop_loss_pct": 10.0, "cash": 10.0, "positions": {"BTCUSDT": 1.0}}
    assert hl.stop_hit(bot, {"BTCUSDT": 80.5}) == (False, 90.5, 90.0)
    assert hl.stop_hit(bot, {"BTCUSDT": 79.0})[0] is True
    assert hl.stop_hit({**bot, "stop_loss_pct": None}, {"BTCUSDT": 1.0})[0] is False


def test_a_hit_stop_is_queued_once_with_the_bar_in_progress_and_never_replaced():
    core = core_with(plan_bot(1, cash=10.0, positions={"BTCUSDT": 1.0}, stop_loss_pct=10.0, last_targets={"BTCUSDT": 0.9}))
    now = (T0 + 5 * MIN + 30_000) / 1000
    core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(T0 + 5 * MIN, 1, 1, 1, 85.0, 1), False, now)
    assert core.check_stops(now) == []
    core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(T0 + 5 * MIN, 1, 1, 1, 70.0, 1), False, now)
    assert core.check_stops(now) == [1]
    stop = core.pending[1]
    assert stop["stop"] is True and stop["targets"] == {} and stop["bar_at"] == hl.iso(T0 + 5 * MIN) and "zarar durdur" in stop["reason"]
    assert core.check_stops(now + 10) == []                                                  # not again within a minute
    core.decided(1, T0 + 4 * MIN, {"ok": True, "targets": {"BTCUSDT": 1.0}}, now)
    assert core.pending[1] is stop                                                           # weights never replace a stop
    sent = core.take()
    core.answered(sent, 200, {"status": "done", "results": [{"bot": 1, "status": "stopped"}]}, now + 1)
    assert core.accepted[1] == {} and core.check_stops(now + 120) == []                      # paused by the copy
    # without a forming bar seen yet, the bar in progress is the one after the newest closed bar
    fresh = core_with(plan_bot(2, symbols=("BTCUSDT",)))
    assert fresh.bar_in_progress(fresh.bots[2]) == T0


# --------------------------------------------------------------------------- the plan
def test_the_plan_is_checked_bot_by_bot():
    good = plan_bot(1, last_targets={"BTCUSDT": 0.5, "DOGEUSDT": 0.5}, last_bar_at="2025-12-06T10:00:00Z", stop_loss_pct=5,
                    positions={"BTCUSDT": "0.1", "ETHUSDT": 0})
    bad = [plan_bot(2, mode="daily"), plan_bot(3, interval="2m"), plan_bot(4, symbols=("btcusdt",)), plan_bot(5, symbols=()),
           plan_bot(6, symbols=[f"C{i}USDT" for i in range(11)]), plan_bot(7, code="  "), plan_bot(8, mode="ai", interval="1m"),
           plan_bot(9, mode="ai", symbols=[f"C{i}USDT" for i in range(6)]), plan_bot(10, mode="ai", prompt=None),
           plan_bot(11, network="mainnet"), plan_bot(0), "x"]
    out = hl.clean_plan({"server_time": "x", "bots": [good, *bad, plan_bot(12, mode="ai", interval="5m")]})
    assert sorted(out) == [1, 12]
    b = out[1]
    assert b["last_targets"] == {"BTCUSDT": 0.5} and b["last_bar_ms"] == T0 and b["positions"] == {"BTCUSDT": 0.1}
    assert b["stop_loss_pct"] == 5.0 and b["params"] == {} and b["config"] == {}
    assert hl.clean_plan(None) == {} and hl.clean_plan({"bots": "x"}) == {}


def test_the_plan_diff_says_which_workers_and_streams_change():
    old = hl.clean_plan({"bots": [plan_bot(1), plan_bot(2, mode="ai", interval="5m", symbols=("BTCUSDT",))]})
    new = hl.clean_plan({"bots": [plan_bot(2, mode="ai", interval="5m", symbols=("BTCUSDT",)),
                                  plan_bot(3, symbols=("SOLUSDT",), network="live", interval="1s")]})
    d = hl.plan_diff(old, new)
    assert d["start"] == [3] and d["stop"] == [1]
    assert d["add_keys"] == {("live", "SOLUSDT", "1s")}
    assert d["drop_keys"] == {("testnet", "BTCUSDT", "1m"), ("testnet", "ETHUSDT", "1m")}
    assert d["streams"] == {"testnet": {"btcusdt@kline_5m"}, "live": {"solusdt@kline_1s"}}
    assert hl.plan_diff({}, {})["streams"] == {}


def test_the_workers_command_is_the_daily_sandbox_with_serve_a_smaller_heap_and_more_fences(tmp_path):
    repo = tmp_path / "repo"
    base = host_bots.sandbox_command("/usr/bin/node", repo=repo, unshare="/usr/bin/unshare")
    cmd = hl.live_command(base)
    # an address-space cap and a low priority over everything, then a user, network AND mount namespace
    assert cmd[:6] == ["/usr/bin/prlimit", f"--as={hl.WORKER_ADDRESS_SPACE}", "--", "/usr/bin/nice", "-n", str(hl.WORKER_NICE)]
    assert cmd[6:11] == ["/usr/bin/unshare", "--user", "--map-root-user", "--net", "--mount"] and cmd[-1] == "--serve"
    # the script binds node, the runner and the engine into the sandbox's root, hides the rest, drops root
    script = cmd[cmd.index("-c") + 1]
    assert "mount -t tmpfs" in script and "/run" in script and "/tmp" in script and "/home" in script
    assert script.rstrip().endswith('exec "$unshare" --user -- "$@"')
    args = cmd[cmd.index("-c") + 3:]
    assert args[:5] == ["/usr/bin/unshare", hl.SANDBOX_ROOT, "/usr/bin", str(repo / "strategy-runner"),
                        str(repo / "backend" / "public" / "assets" / "strategy")]
    node = args[5:]
    assert node[0] == f"{hl.SANDBOX_ROOT}/node/node" and node[-2:] == [hl.SANDBOX_RUNNER, "--serve"]
    assert "--max-old-space-size=160" in node and "--max-old-space-size=512" not in cmd and "--stdin" not in cmd
    reads = [c for c in node if c.startswith("--allow-fs-read=")]
    assert reads == [f"--allow-fs-read={hl.SANDBOX_ROOT}/repo/strategy-runner/",
                     f"--allow-fs-read={hl.SANDBOX_ROOT}/repo/backend/public/assets/strategy/"]       # the sandbox's paths only
    assert "--permission" in node and not any(c.startswith(("--allow-fs-write", "--allow-child-process")) for c in cmd)
    assert hl.probe_command(cmd)[-3:] == [f"{hl.SANDBOX_ROOT}/node/node", "-e", "0"]
    assert hl.live_command(None) is None and hl.live_command(["node", "x.js"]) is None


def test_no_worker_sandbox_when_any_part_of_it_is_refused(tmp_path):
    base = host_bots.sandbox_command("/usr/bin/node", repo=tmp_path, unshare="/usr/bin/unshare")

    class P:
        def __init__(self, code):
            self.returncode, self.stderr = code, b"mount: permission denied"
    assert hl.worker_sandbox(None, "unshare is not available") == (None, "unshare is not available")
    cmd, why = hl.worker_sandbox(base, None, run=lambda *a, **k: P(0))
    assert cmd == hl.live_command(base) and why is None
    cmd, why = hl.worker_sandbox(base, None, run=lambda *a, **k: P(1))
    assert cmd is None and "mount namespace" in why and "permission denied" in why


def test_the_heartbeat_and_the_backoff():
    from datetime import datetime, timezone

    v = json.loads(hl.heartbeat_value(datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc), 3, 5, 2, 1, off=None, stopped=True))
    assert v == {"at": "2026-12-06T10:00:00Z", "bots": 3, "streams": 5, "workers": 2, "errors_last_hour": 1,
                 "version": hl.VERSION, "stopped": True}
    assert hl.backoff(1, rnd=lambda: 0) == 1 and hl.backoff(3, rnd=lambda: 0) == 4
    assert hl.backoff(20, rnd=lambda: 1) == pytest.approx(80.0) and hl.backoff(20, rnd=lambda: 0, cap=30) == 30


def test_a_workers_answer_is_reduced_to_weights():
    bot = {"symbols": ["BTCUSDT"]}
    assert hl.answer_of({"id": 1, "ok": True, "targets": {"BTCUSDT": 0.5, "ETHUSDT": 0.5}, "signals": 3}, bot) == \
        {"ok": True, "targets": {"BTCUSDT": 0.5}}
    assert hl.answer_of({"ok": False, "error": "x" * 900}, bot)["error"] == "x" * 300
    assert hl.answer_of({"ok": True, "targets": [1]}, bot)["ok"] is False and hl.answer_of(None, bot)["ok"] is False
    assert hl.answer_of({"ok": True, "targets": {"BTCUSDT": 0.5}, "signals": 0}, bot) == \
        {"ok": True, "targets": {"BTCUSDT": 0.5}, "quiet": True}


def test_price_drift_without_an_order_is_not_sent_but_a_decision_is():
    core = hl.Core()
    bot = {"bot": 7, "mode": "live", "network": "testnet", "interval": "1m", "symbols": ["BTCUSDT", "ETHUSDT"],
           "last_targets": {"BTCUSDT": 0.3}, "last_bar_ms": 0, "stop_loss_pct": None}
    core.apply_plan({7: bot})
    # held coin drifted by 0.012 and the strategy placed nothing: unchanged
    assert core.decided(7, 60_000, {"ok": True, "targets": {"BTCUSDT": 0.312}, "quiet": True}, 1.0) is False
    # the same drift without the worker's "no order" mark: sent (the ordinary half-point tolerance)
    assert core.decided(7, 120_000, {"ok": True, "targets": {"BTCUSDT": 0.312}}, 2.0) is True
    core.pending.clear()
    # a new coin is a decision even when small and quiet
    assert core.decided(7, 180_000, {"ok": True, "targets": {"BTCUSDT": 0.3, "ETHUSDT": 0.01}, "quiet": True}, 3.0) is True


# --------------------------------------------------------------------------- the copy: one attempt, the token burnt unless taken
class FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.log.append(sql.split()[0])

    def fetchone(self):
        return (1_765_000_000,)


class FakeConn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return FakeCursor(self.log)

    def commit(self):
        pass

    def close(self):
        pass


def test_a_request_to_the_copy_is_one_attempt_with_a_fresh_token():
    from finsent.config import Settings

    conn, posts = FakeConn(), []

    def post(url, headers, payload, timeout):
        posts.append((url, headers["X-FinSent-Job"], timeout))
        return answers.pop(0)

    answers = [(503, None), (200, {"status": "done"})]
    copy = hl.Copy(Settings(), post=post, connect=lambda s: conn)
    assert copy.ask("https://copy.example", "live-run", hl.RUN_PATH, {"results": []}, 5.0) == (503, None)
    assert conn.log.count("DELETE") == 1                                                     # not taken: removed
    assert copy.ask("https://copy.example", "live-run", hl.RUN_PATH, {"results": []}, 5.0)[0] == 200
    assert conn.log.count("DELETE") == 1 and len(posts) == 2 and posts[0][1] != posts[1][1]
    assert posts[0][0] == "https://copy.example/api/jobs/live-run" and re.fullmatch(r"[0-9a-f]{64}", posts[0][1])


# --------------------------------------------------------------------------- the daemon end to end, with fakes
FAKE_RUNNER = textwrap.dedent("""
    import json, sys, time
    for line in sys.stdin:
        req = json.loads(line)
        if req["code"] == "sleep":
            time.sleep(30)
        if req["code"] == "die":
            sys.exit(3)
        syms = sorted(req["data"])
        print(json.dumps({"id": req["id"], "ok": True, "asOf": req["data"][syms[0]]["date"][-1],
                          "targets": {s: round(0.9 / len(syms), 4) for s in syms}}), flush=True)
""")


@pytest.fixture()
def fake_runner(tmp_path):
    p = tmp_path / "runner.py"
    p.write_text(FAKE_RUNNER)
    return [sys.executable, str(p)]


def test_a_worker_answers_restarts_after_a_timeout_and_after_dying(fake_runner):
    async def go():
        w = hl.Worker(1, fake_runner)
        data = {"BTCUSDT": {"date": ["2025-12-06T10:00:00Z"], "close": [1.0]}}
        out = await w.ask({"code": "x", "data": data}, 10)
        assert out["ok"] and out["targets"] == {"BTCUSDT": 0.9} and out["id"] == 1
        pid = w.proc.pid
        out = await w.ask({"code": "sleep", "data": data}, 0.5)
        assert out["ok"] is False and "yanıt vermedi" in out["error"] and not w.alive
        out = await w.ask({"code": "x", "data": data}, 10)
        assert out["ok"] and w.proc.pid != pid
        out = await w.ask({"code": "die", "data": data}, 10)
        assert out["ok"] is False and out["error"] == "the sandbox ended"
        assert (await w.ask({"code": "x", "data": data}, 10))["ok"]
        await w.close()
        assert not w.alive
    asyncio.run(go())


class FakeCopy:
    def __init__(self, plan, run_answer=None):
        self.plan, self.run_answer = plan, run_answer or {"status": "done", "results": [{"bot": 1, "status": "traded", "orders": 2}]}
        self.asked, self.values = [], {}

    def setting(self, key):
        return self.values.get(key)

    def set_setting(self, key, value):
        self.values[key] = value

    def address(self):
        return "https://copy.example", None

    def ask(self, url, purpose, path, payload, timeout):
        self.asked.append((purpose, json.loads(json.dumps(payload))))
        return (200, self.plan) if purpose == hl.PLAN_PURPOSE else (200, self.run_answer)

    def close(self):
        pass


class FakeWS:
    def __init__(self, messages):
        self.messages = list(messages)

    async def recv(self):
        await asyncio.sleep(0.4 if self.messages else 3600)                                  # the warm-up has its moment
        return self.messages.pop(0)


def test_the_daemon_from_plan_to_stream_to_worker_to_copy(fake_runner, tmp_path):
    now_s = (T0 + 100 * MIN + 5000) / 1000
    last = T0 + 99 * MIN                                                                    # the bar that just closed
    urls, fetched = [], []

    @contextlib.asynccontextmanager
    async def connect(url, **kw):
        urls.append((url, kw.get("user_agent_header")))
        yield FakeWS([kline("BTCUSDT", last, 100.0), kline("ETHUSDT", last, 10.0)])

    def fetch(network, sym, interval, limit):
        fetched.append((network, sym, interval, limit))
        return [[T0 + i * MIN, "1", "1", "1", "1", "1", T0 + (i + 1) * MIN - 1] for i in range(100)]

    copy = FakeCopy({"server_time": hl.iso(int(now_s * 1000)), "bots": [plan_bot(1)]})

    async def go():
        d = hl.Daemon(object(), copy=copy, command=fake_runner, fetch=fetch, connect_ws=connect, data_dir=tmp_path,
                      clock=lambda: now_s)
        await d.plan_once()
        assert len(d.conns) == 1 and d.streams == 2
        for _ in range(60):
            if d.core.pending:
                break
            await asyncio.sleep(0.05)
        assert d.core.pending[1]["targets"] == {"BTCUSDT": 0.45, "ETHUSDT": 0.45}
        await d.send_once()
        await d.heartbeat()
        for task in d.conns.values():
            task.cancel()
        await asyncio.gather(*d.conns.values(), return_exceptions=True)
        await asyncio.gather(*(w.close() for w in d.workers.values()))
        return d

    d = asyncio.run(go())
    assert urls == [("wss://stream.testnet.binance.vision/stream?streams=btcusdt@kline_1m/ethusdt@kline_1m", "finsent/1.0")]
    assert sorted(fetched) == [("testnet", "BTCUSDT", "1m", hl.WARM_BARS), ("testnet", "ETHUSDT", "1m", hl.WARM_BARS)]
    purposes = [p for p, _ in copy.asked]
    assert purposes == ["live-plan", "live-run"]
    assert copy.asked[1][1] == {"results": [{"bot": 1, "bar_at": hl.iso(last), "ok": True,
                                             "targets": {"BTCUSDT": 0.45, "ETHUSDT": 0.45}}]}
    assert d.core.accepted[1] == {"BTCUSDT": 0.45, "ETHUSDT": 0.45}
    beat = json.loads(copy.values[hl.HEARTBEAT_KEY])
    assert beat["bots"] == 1 and beat["streams"] == 2 and beat["version"] == hl.VERSION


def test_the_kill_switch_idles_and_the_off_file_stops(tmp_path):
    copy = FakeCopy({"bots": [plan_bot(1)]})
    copy.values[hl.OFF_KEY] = "1"

    async def go():
        d = hl.Daemon(object(), copy=copy, command=None, data_dir=tmp_path, connect_ws=None)
        await d.plan_once()
        assert d.off and d.core.bots == {} and d.conns == {} and copy.asked == []
        (tmp_path / hl.OFF_FILE).write_text("")
        await d.plan_once()
        assert d.stop.is_set()
    asyncio.run(go())


def test_code_bots_never_run_without_a_sandbox(tmp_path):
    async def go():
        d = hl.Daemon(object(), copy=FakeCopy({"bots": []}), command=None, why_no_sandbox="unshare is not available",
                      data_dir=tmp_path)
        bot = hl.clean_bot(plan_bot(1))
        out = await d._run_code(bot)
        assert out["ok"] is False and "korumalı alan" in out["error"] and d.workers == {}
    asyncio.run(go())


class QueueWS:
    """A websocket whose messages the test hands in (``put``), one queue per connection."""

    def __init__(self):
        self.q: asyncio.Queue = asyncio.Queue()

    async def recv(self):
        return await self.q.get()


def rest_rows(last, n, step=MIN):
    """A REST answer of ``n`` closed bars ending with open time ``last``, and the bar still forming after them."""
    return [[last - (n - 1 - i) * step, "1", "1", "1", "1", "1", last - (n - 1 - i) * step + step - 1] for i in range(n + 1)]


def test_a_bar_the_stream_brings_first_does_not_cancel_the_warm_up(fake_runner, tmp_path):
    # Three coins; the stream delivers each coin's closed bar AT ONCE, REST takes 0.2 s a coin. Every buffer must still
    # get its warm-up (decided from the buffers as they were when the connection opened), and the bar that came while
    # the bot had too few bars is evaluated once they are there.
    last = T0 + 99 * MIN
    now_s = (last + MIN + 5000) / 1000
    fetched = []

    @contextlib.asynccontextmanager
    async def connect(url, **kw):
        ws = QueueWS()
        for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            ws.q.put_nowait(kline(sym, last, 100.0))
        yield ws

    def fetch(network, sym, interval, limit):
        import time as _t
        _t.sleep(0.2)
        fetched.append((sym, limit))
        return rest_rows(last, limit)

    copy = FakeCopy({"bots": [plan_bot(1, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"))]})

    async def go():
        d = hl.Daemon(object(), copy=copy, command=fake_runner, fetch=fetch, connect_ws=connect, data_dir=tmp_path,
                      clock=lambda: now_s)
        await d.plan_once()
        for _ in range(100):
            if d.core.pending and len(fetched) == 3:
                break
            await asyncio.sleep(0.05)
        lens = {k[1]: len(b.bars) for k, b in d.core.buffers.items()}
        pending = dict(d.core.pending)
        for task in d.conns.values():
            task.cancel()
        await asyncio.gather(*d.conns.values(), return_exceptions=True)
        await asyncio.gather(*(w.close() for w in d.workers.values()))
        return d, lens, pending

    d, lens, pending = asyncio.run(go())
    assert sorted(fetched) == [("BTCUSDT", hl.WARM_BARS), ("ETHUSDT", hl.WARM_BARS), ("SOLUSDT", hl.WARM_BARS)]
    assert lens == {"BTCUSDT": hl.WARM_BARS, "ETHUSDT": hl.WARM_BARS, "SOLUSDT": hl.WARM_BARS}
    assert pending[1]["bar_at"] == hl.iso(last) and d.core.need_fill == set()


def test_a_missed_bar_and_a_failed_fetch_are_filled_again():
    calls = []
    answers = [RuntimeError("klines: HTTP 429"), None]

    def fetch(network, sym, interval, limit):
        calls.append(limit)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return rest_rows(T0 + 52 * MIN, limit)

    now = [(T0 + 53 * MIN + 1000) / 1000]

    async def go():
        d = hl.Daemon(object(), copy=FakeCopy({"bots": []}), command=None, fetch=fetch, clock=lambda: now[0])
        d.core.apply_plan(hl.clean_plan({"bots": [plan_bot(1, symbols=("BTCUSDT",))]}))
        key = ("testnet", "BTCUSDT", "1m")
        d.core.buffers[key].merge(bars(50, start=T0 - 50 * MIN))                            # up to T0 - 1 min
        assert hl.needs_fill(d.core.buffers[key], "1m") == (False, None)
        # the stream's next closed bar is three minutes later: two were missed while it reconnected
        d.core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(T0 + 2 * MIN, 1, 1, 1, 1, 1), True, now[0])
        assert d.core.need_fill == {key} and hl.needs_fill(d.core.buffers[key], "1m") == (True, T0 - MIN)
        d.maybe_refill(now[0])
        await d.refill_task                                                                   # 429: kept, with a backoff
        assert d.core.need_fill == {key} and len(calls) == 1
        d.maybe_refill(now[0])
        assert d.refill_task.done()                                                           # not before its time
        now[0] += 5
        d.maybe_refill(now[0])
        await d.refill_task
        assert d.core.need_fill == set() and hl.needs_fill(d.core.buffers[key], "1m") == (False, None)
        assert calls[1] == hl.fill_plan(T0 - MIN, "1m", int(now[0] * 1000))
    asyncio.run(go())


def test_how_much_to_fill_is_decided_from_a_time_not_from_the_buffer():
    assert hl.fill_plan(None, "1m", T0) == hl.WARM_BARS
    assert hl.fill_plan(T0, "1m", T0 + 5 * MIN + 10) == 6
    short = hl.BarBuffer()
    short.merge(bars(hl.MIN_BARS - 1))
    assert hl.needs_fill(short, "1m") == (True, None)
    holey = hl.BarBuffer()
    holey.merge(bars(40) + bars(10, start=T0 + 45 * MIN))
    assert hl.needs_fill(holey, "1m") == (True, T0 + 39 * MIN)


def test_a_refused_token_closes_the_doors_for_ten_minutes_doubling():
    core = core_with(plan_bot(1))
    core.decided(1, T0, {"ok": True, "targets": {"BTCUSDT": 0.4}}, 0.0)
    delay, _ = core.answered(core.take(0.0), 403, None, 0.0)
    assert delay == hl.REFUSED_WAIT_S and not core.door_open(599.0) and core.door_open(600.0)
    core.decided(1, T0 + MIN, {"ok": True, "targets": {"BTCUSDT": 0.5}}, 600.0)
    delay, _ = core.answered(core.take(600.0), 429, None, 600.0)
    assert delay == 2 * hl.REFUSED_WAIT_S
    for _ in range(5):
        core.refused(0.0)
    assert core.door_closed_until <= 600.0 + hl.REFUSED_MAX_S
    core.decided(1, T0 + 2 * MIN, {"ok": True, "targets": {"BTCUSDT": 0.6}}, 10_000.0)
    core.answered(core.take(10_000.0), 200, {"status": "done", "results": [{"bot": 1, "status": "traded"}]}, 10_000.0)
    assert core.refusals == 0

    class Refusing(FakeCopy):
        def ask(self, url, purpose, path, payload, timeout):
            self.asked.append((purpose, payload))
            return 403, None

    copy = Refusing({"bots": []})
    clock = [1000.0]

    async def go():
        d = hl.Daemon(object(), copy=copy, command=None, clock=lambda: clock[0])
        await d.plan_once()
        await d.plan_once()                                                                   # door closed: not asked
        assert [p for p, _ in copy.asked] == ["live-plan"] and not d.core.door_open(clock[0])
        d.core.pending[5] = {"bot": 5, "bar_at": hl.iso(T0), "ok": True, "targets": {}}
        assert await d.send_once() == 60.0 and len(copy.asked) == 1                            # nor is the run door
        await d.heartbeat()
        assert "refused" in json.loads(copy.values[hl.HEARTBEAT_KEY])
        clock[0] += hl.REFUSED_WAIT_S
        await d.plan_once()
        assert len(copy.asked) == 2
    asyncio.run(go())


def test_no_stop_is_judged_on_a_plan_older_than_the_bots_last_trade():
    bot = plan_bot(1, cash=0.0, positions={"BTCUSDT": 1.0}, stop_loss_pct=10.0, last_targets={"BTCUSDT": 1.0})
    core = hl.Core()
    core.apply_plan(hl.clean_plan({"bots": [bot]}), at=100.0)
    core.buffers[("testnet", "BTCUSDT", "1m")].merge(bars(50, start=T0 - 50 * MIN))
    core.decided(1, T0, {"ok": True, "targets": {"BTCUSDT": 0.5}}, 140.0)
    core.answered(core.take(140.0), 200, {"status": "done", "results": [{"bot": 1, "status": "traded"}]}, 150.0)
    core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(T0 + MIN, 1, 1, 1, 80.0, 1), False, 160.0)
    assert core.check_stops(160.0) == []                                                     # half was sold: the plan does not know
    core.apply_plan(hl.clean_plan({"bots": [bot]}), at=170.0)
    assert core.check_stops(175.0) == [1]


def test_a_stop_the_copy_does_not_confirm_is_looked_at_again_after_a_minute():
    core = core_with(plan_bot(1, cash=10.0, positions={"BTCUSDT": 1.0}, stop_loss_pct=10.0, last_targets={"BTCUSDT": 0.9}))
    now = 1000.0
    core.on_kline("testnet", "BTCUSDT", "1m", hl.Bar(T0, 1, 1, 1, 70.0, 1), False, now)
    assert core.check_stops(now) == [1]
    _, st = core.answered(core.take(now), 200, {"status": "done", "results": [
        {"bot": 1, "status": "skipped", "error": "stop not confirmed"}]}, now + 1)
    assert st == {1: "skipped"} and core.accepted[1] == {"BTCUSDT": 0.9}
    assert core.check_stops(now + 10) == [] and core.check_stops(now + hl.STOP_RESEND_S + 1) == [1]


def test_a_plan_change_replaces_a_connection_only_once_the_new_one_speaks_and_a_dead_one_starts_again(tmp_path):
    socks = {}

    @contextlib.asynccontextmanager
    async def connect(url, **kw):
        ws = socks[url] = QueueWS()
        yield ws

    def fetch(network, sym, interval, limit):
        return []

    async def go():
        d = hl.Daemon(object(), copy=FakeCopy({"bots": []}), command=None, fetch=fetch, connect_ws=connect, data_dir=tmp_path)
        d.apply(hl.clean_plan({"bots": [plan_bot(1, symbols=("BTCUSDT",))]}))
        await asyncio.sleep(0.05)
        (old_key, old_task), = d.conns.items()
        d.apply(hl.clean_plan({"bots": [plan_bot(1, symbols=("BTCUSDT",)), plan_bot(2, symbols=("SOLUSDT",))]}))
        await asyncio.sleep(0.05)
        assert old_key not in d.conns and not old_task.done() and old_task in d.retiring       # still feeding the bars
        new_url = hl.stream_url("testnet", ("btcusdt@kline_1m", "solusdt@kline_1m"))
        socks[new_url].q.put_nowait(kline("SOLUSDT", T0, 1.0, closed=False))
        await asyncio.sleep(0.05)
        assert old_task.cancelled() and not d.retiring
        # a stream task that ended by itself is started again by the next plan
        (key, task), = d.conns.items()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        d.apply(hl.clean_plan({"bots": [plan_bot(1, symbols=("BTCUSDT",)), plan_bot(2, symbols=("SOLUSDT",))]}))
        assert not d.conns[key].done()
        d.stop.set()
        for t in d.conns.values():
            t.cancel()
        await asyncio.gather(*d.conns.values(), return_exceptions=True)
    asyncio.run(go())


def test_the_daemon_exits_with_an_error_when_one_of_its_loops_dies(tmp_path):
    async def go():
        d = hl.Daemon(object(), copy=FakeCopy({"bots": []}), command=None, data_dir=tmp_path)

        async def broken():
            raise RuntimeError("boom")
        d._timer_loop = broken
        return await asyncio.wait_for(d.run(), 30)
    out = asyncio.run(go())
    assert out["ok"] is False and "RuntimeError: boom" in out["error"]


def test_at_most_max_workers_code_bots_run_the_lowest_numbers_first(fake_runner, tmp_path, monkeypatch):
    monkeypatch.setattr(hl, "MAX_WORKERS", 2)

    async def go():
        d = hl.Daemon(object(), copy=FakeCopy({"bots": []}), command=fake_runner, data_dir=tmp_path)
        d.apply(hl.clean_plan({"bots": [plan_bot(3, symbols=("BTCUSDT",)), plan_bot(1, symbols=("BTCUSDT",)),
                                        plan_bot(2, symbols=("BTCUSDT",)), plan_bot(4, mode="ai", interval="5m", symbols=("BTCUSDT",))]}))
        assert d.worker_slots == {1, 2}
        for buf in d.core.buffers.values():
            buf.merge(bars(50))
        out = await d._run_code(d.core.bots[3])
        assert out["ok"] is False and "sınırı" in out["error"] and 3 not in d.workers
        assert (await d._run_code(d.core.bots[1]))["ok"]
        for t in d.conns.values():
            t.cancel()
        await asyncio.gather(*d.conns.values(), return_exceptions=True)
        await asyncio.gather(*(w.close() for w in d.workers.values()))
    asyncio.run(go())


# --------------------------------------------------------------------------- where it is started
def test_cron_starts_the_daemon_every_minute_without_a_time_limit():
    cron = (SERVER / "crontab.txt").read_text(encoding="utf-8")
    lines = [l.split() for l in cron.splitlines() if l.strip() and not l.startswith("#")]
    assert ["*", "*", "*", "*", "*", "@JOB@", "bots-live"] in lines
    wrapper = (SERVER / "finsent-job.sh").read_text(encoding="utf-8")
    assert re.search(r'^\s+bots-live\)\s+DAEMON=1;', wrapper, re.M)
    block = wrapper.split('if [ "$DAEMON" = 1 ]; then', 1)[1].split("\nfi\n", 1)[0]
    assert "finsent.cli bots-live" in block and "timeout" not in block.replace("time limit", "")
    assert "FINSENT_LIVE_LOG=" in block and "bots-live.off" in block
    assert subprocess.run(["bash", "-n", str(SERVER / "finsent-job.sh")]).returncode == 0


# --------------------------------------------------------------------------- the real sandbox, where this machine can make one
RUNNER = Path(__file__).resolve().parents[2] / "strategy-runner" / "runner.js"


@pytest.fixture(scope="module")
def live_cmd():
    cmd, why = hl.worker_sandbox(*host_bots.sandbox())
    if cmd is None:
        pytest.skip(f"no sandbox on this machine: {why}")
    if "--serve" not in RUNNER.read_text(encoding="utf-8"):
        pytest.skip("runner.js has no --serve yet")
    return cmd


SMA = """
const strategy = {
  name: 't', params: {},
  indicators(s, p, ta) { return { f: ta.sma(s.close, 5), sl: ta.sma(s.close, 20) }; },
  onBar(ctx) { for (const sym of ctx.symbols) { const f = ctx.ind(sym, 'f'), s = ctx.ind(sym, 'sl');
    if (!ta.isNum(f) || !ta.isNum(s)) continue; if (!ctx.position(sym) && f > s) ctx.buy(sym, { percent: 50 }); } },
};"""


def test_the_real_worker_serves_minute_bars_and_has_no_network(live_cmd):
    buf = hl.BarBuffer()
    for i in range(200):
        buf.add(hl.Bar(T0 + i * MIN, 100 + i * 0.3, 100 + i * 0.3, 100 + i * 0.3, 100 + i * 0.3, 1.0))
    data = {"BTCUSDT": buf.series(200)}

    async def go():
        w = hl.Worker(1, live_cmd)
        out = await w.ask({"code": SMA, "params": {}, "config": {"initialCapital": 1000}, "data": data, "timeoutMs": 5000}, 20)
        loop = await w.ask({"code": "const strategy = { name: 'x', params: {}, indicators() { return {}; }, onBar() { for (;;) {} } };",
                            "data": data, "timeoutMs": 500}, 10)
        again = await w.ask({"code": SMA, "params": {}, "config": {}, "data": data, "timeoutMs": 5000}, 20)
        await w.close()
        return out, loop, again
    out, loop, again = asyncio.run(go())
    assert out["ok"], out
    assert set(out["targets"]) == {"BTCUSDT"} and 0.4 < out["targets"]["BTCUSDT"] <= 1 and out["asOf"] == hl.iso(T0 + 199 * MIN)
    assert loop["ok"] is False and again["ok"]                                              # an endless loop does not end the worker
    # the same sandbox, a script of ours in place of the runner: no interface but loopback, no route anywhere
    prefix = live_cmd[:live_cmd.index(hl.SANDBOX_RUNNER)]
    probe = ("const os=require('os');const ifs=Object.keys(os.networkInterfaces()).filter(n=>n!=='lo');"
             "const s=require('net').connect({host:'1.1.1.1',port:443});s.setTimeout(3000);"
             "s.on('connect',()=>{console.log('NET');process.exit(0)});"
             "s.on('error',e=>{console.log('NONET '+e.code+' '+ifs.length);process.exit(0)});"
             "s.on('timeout',()=>{console.log('TIMEOUT');process.exit(0)});")
    p = subprocess.run(prefix + ["-e", probe], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"}, cwd="/")
    assert p.stdout.startswith("NONET") and p.stdout.strip().endswith(" 0"), (p.stdout, p.stderr)


def test_the_real_worker_sees_no_socket_file_and_cannot_grow_past_its_cap(live_cmd, tmp_path):
    import os
    import socket

    # a listening socket file of ours under /tmp (where X11, tmux and ssh agents keep theirs), and the user's D-Bus
    # session bus where there is one: a network namespace does not hide socket files, the mount namespace does
    path = str(tmp_path / "s.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    paths = [path] + [p for p in (f"/run/user/{os.getuid()}/bus",) if os.path.exists(p)]
    probe = ("const net=require('net');let n=" + str(len(paths)) + ";for(const p of " + json.dumps(paths) + "){"
             "const s=net.connect({path:p},()=>{console.log('CONNECTED '+p);s.destroy();if(!--n)process.exit(0)});"
             "s.on('error',e=>{console.log(e.code+' '+p);if(!--n)process.exit(0)})}")
    prefix = live_cmd[:live_cmd.index(hl.SANDBOX_RUNNER)]
    try:
        p = subprocess.run(prefix + ["-e", probe], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"}, cwd="/")
    finally:
        srv.close()
    assert "CONNECTED" not in p.stdout and p.stdout.count("ENOENT") == len(paths), (p.stdout, p.stderr)
    # memory outside V8's heap is capped too (an ArrayBuffer of 400 MB fails; 860 MB of it went through before)
    grow = "try{new Uint8Array(400*1024*1024).fill(1);console.log('GREW')}catch(e){console.log('CAPPED '+e.name)}"
    p = subprocess.run(prefix + ["-e", grow], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"}, cwd="/")
    assert p.stdout.strip() == "CAPPED RangeError", (p.stdout, p.stderr)


def test_the_daemon_runs_and_stops_cleanly_with_a_last_heartbeat(tmp_path):
    copy = FakeCopy({"server_time": "2025-12-06T10:00:00Z", "bots": []})

    async def go():
        d = hl.Daemon(object(), copy=copy, command=None, data_dir=tmp_path)
        task = asyncio.create_task(d.run())
        await asyncio.sleep(0.3)
        d.stop.set()
        return await asyncio.wait_for(task, 30)
    out = asyncio.run(go())
    assert out["ok"] is True and [p for p, _ in copy.asked] == ["live-plan"]
    assert json.loads(copy.values[hl.HEARTBEAT_KEY])["stopped"] is True                       # the page shows it stopped at once


def test_once_plan_counts_and_trades_nothing(monkeypatch):
    copy = FakeCopy({"server_time": "2025-12-06T10:00:00Z",
                     "bots": [plan_bot(1), plan_bot(2, mode="ai", interval="15m", symbols=("BTCUSDT",), network="live"), {"bot": 3}]})
    monkeypatch.setattr(hl.host_bots, "sandbox", lambda: (None, "unshare is not available"))
    out = hl.once_plan(object(), copy=copy)
    assert out["ok"] and (out["bots_in_plan"], out["bots"], out["code"], out["ai"]) == (3, 2, 1, 1)
    assert out["networks"] == ["live", "testnet"] and out["streams"] == 3 and out["sandbox"] is False
    assert [p for p, _ in copy.asked] == ["live-plan"]


# --------------------------------------------------------------------------- longer timeframes and value marks
H = 3_600_000


def test_the_copys_costs_come_through_only_for_coins_held():
    b = hl.clean_bot(plan_bot(1, mode="ai", interval="15m", positions={"BTCUSDT": 0.01},
                              costs={"BTCUSDT": 400.0, "ETHUSDT": 9.0, "XRPUSDT": "x"}))
    assert b["costs"] == {"BTCUSDT": 400.0}
    assert hl.clean_bot(plan_bot(1))["costs"] == {}


def test_a_longer_timeframe_is_asked_again_only_after_a_newer_bar_closed():
    assert hl.higher_stale(None, "1h", T0)
    assert not hl.higher_stale(T0 - H, "1h", T0 + H - 1)            # the T0 bar is still forming
    assert hl.higher_stale(T0 - H, "1h", T0 + H + 5000)             # it closed (with five seconds' slack)


def test_a_mark_is_the_bots_value_at_these_prices_with_the_decision():
    bot = hl.clean_bot(plan_bot(3, mode="ai", interval="15m", cash=40.0, positions={"BTCUSDT": 0.5}))
    row = hl.mark_row(bot, {"BTCUSDT": 200.0, "ETHUSDT": 10.0}, T0, "ai",
                      {"ok": True, "targets": {"BTCUSDT": 0.7}, "reason": "trend yukarı", "confidence": 0.8})
    assert row[:5] == (3, "2025-12-06 10:00:00.000", "ai", 140.0, 40.0)
    assert json.loads(row[5]) == {"BTCUSDT": 200.0, "ETHUSDT": 10.0} and json.loads(row[6]) == {"BTCUSDT": 0.7}
    assert row[7:] == ("trend yukarı", 0.8)
    failed = hl.mark_row(bot, {"BTCUSDT": 200.0}, T0, "ai", {"ok": False, "error": "Grok yanıt vermedi"})
    assert failed[6] is None and failed[7] == "Hata: Grok yanıt vermedi"
    assert hl.mark_row(bot, {"ETHUSDT": 10.0}, T0, "mark") is None    # a held coin without a price: no value


def test_value_marks_are_written_once_a_quarter_hour_per_bot(tmp_path):
    d = hl.Daemon(object(), copy=FakeCopy({"bots": []}), command=None, data_dir=tmp_path)
    d.core.apply_plan(hl.clean_plan({"bots": [plan_bot(1), plan_bot(2, symbols=("XRPUSDT",), positions={"XRPUSDT": 3.0})]}))
    d.core.prices[("testnet", "BTCUSDT")] = 100.0
    rows = d.due_marks(T0 / 1000 + 1)
    assert [r[0] for r in rows] == [1]                              # bot 2 holds a coin with no price yet
    d.core.prices[("testnet", "XRPUSDT")] = 2.0
    assert [r[0] for r in d.due_marks(T0 / 1000 + 60)] == [2]
    assert d.due_marks(T0 / 1000 + 120) == []
    assert [r[0] for r in d.due_marks(T0 / 1000 + hl.MARK_EVERY_S)] == [1, 2]
    assert rows[0][1] == "2025-12-06 10:00:00.000" and rows[0][3] == 100.0


def test_a_grok_bot_gets_the_longer_timeframes_and_its_decision_is_marked(tmp_path):
    asked, written, nets = [], [], []

    def fetch(network, sym, interval, limit):
        asked.append((sym, interval))
        nets.append(network)
        if network == "live" and interval == "4h":
            raise RuntimeError("klines: HTTP 400")                  # not listed on the real market: the bot's own network
        step = hl.HIGHER_MS[interval]
        last = (T0 // step) * step - step
        return rest_rows(last, 30, step)

    class Trader:
        recall = None

        def is_busy(self, bot):
            return False

        def forget(self, keep):
            pass

        def decide(self, bot, data, bar_at, prices, now, context):
            self.context = context
            return {"ok": True, "targets": {"BTCUSDT": 0.5}, "reason": "r", "confidence": 0.6}

    class Copy(FakeCopy):
        def write_marks(self, rows):
            written.extend(rows)

    async def go():
        trader = Trader()
        d = hl.Daemon(object(), copy=Copy({"bots": []}), command=None, fetch=fetch, data_dir=tmp_path, trader=trader,
                      clock=lambda: (T0 + 5000) / 1000)
        d.core.apply_plan(hl.clean_plan({"bots": [plan_bot(1, mode="ai", interval="1h", symbols=("BTCUSDT",))]}))
        d.core.buffers[("testnet", "BTCUSDT", "1h")].merge(bars(50, start=T0 - 50 * H, step=H))
        d.core.prices[("testnet", "BTCUSDT")] = 100.0
        out = await d._run_ai(d.core.bots[1], T0 - H)
        assert out["ok"] and set(trader.context["BTCUSDT"]) == {"4h", "1d", "sources"}
        assert trader.context["BTCUSDT"]["sources"] == {"4h": "testnet", "1d": "live"}
        assert len(trader.context["BTCUSDT"]["1d"]["close"]) == 30
        assert sorted(asked) == [("BTCUSDT", "1d"), ("BTCUSDT", "4h"), ("BTCUSDT", "4h")]
        assert sorted(nets) == ["live", "live", "testnet"]           # the real market first, then the bot's own
        await d._run_ai(d.core.bots[1], T0)
        assert len(asked) == 3                                      # no newer 4h or daily bar: not asked again
        assert [(r[0], r[2], json.loads(r[6])) for r in written] == [(1, "ai", {"BTCUSDT": 0.5})] * 2
    asyncio.run(go())


def test_a_bar_the_gate_kept_from_grok_is_still_marked_and_decided_as_cash(tmp_path):
    written = []

    class Trader:
        recall = None

        def is_busy(self, bot):
            return False

        def forget(self, keep):
            pass

        def decide(self, bot, data, bar_at, prices, now, context):
            return {"ok": True, "targets": {}, "confidence": None, "gated": True, "reason": "Grok'a sorulmadı"}

    class Copy(FakeCopy):
        def write_marks(self, rows):
            written.extend(rows)

    def fetch(network, sym, interval, limit):
        step = hl.HIGHER_MS[interval]
        return rest_rows((T0 // step) * step - step, 30, step)

    async def go():
        d = hl.Daemon(object(), copy=Copy({"bots": []}), command=None, fetch=fetch, data_dir=tmp_path, trader=Trader(),
                      clock=lambda: (T0 + 5000) / 1000)
        d.core.apply_plan(hl.clean_plan({"bots": [plan_bot(1, mode="ai", interval="1h", symbols=("BTCUSDT",))]}))
        d.core.buffers[("testnet", "BTCUSDT", "1h")].merge(bars(50, start=T0 - 50 * H, step=H))
        d.core.prices[("testnet", "BTCUSDT")] = 100.0
        out = await d._run_ai(d.core.bots[1], T0 - H)
        assert out["gated"]
        assert [(r[0], r[2], json.loads(r[6]), r[7], r[8]) for r in written] == [(1, "gate", {}, "Grok'a sorulmadı", None)]
    asyncio.run(go())


def test_the_trader_reads_its_gates_from_the_status_folder_or_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("FINSENT_AI_BOT_GATES", raising=False)
    t = hl.make_trader(object(), tmp_path)
    assert t.gates.path == tmp_path / "status" / "ai-bot-gates.json" and t.gates.get(1) is None
    monkeypatch.setenv("FINSENT_AI_BOT_GATES", str(tmp_path / "g.json"))
    assert hl.make_trader(object(), tmp_path).gates.path == tmp_path / "g.json"


def test_recall_reads_the_bots_last_decisions_oldest_first():
    from datetime import datetime as dt

    class Conn:
        def cursor(self):
            conn = self

            class C:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def execute(self, sql, args):
                    conn.sql, conn.args = sql, args

                def fetchall(self):
                    return [(dt(2026, 12, 6, 10, 15), '{"BTCUSDT":0.5}', "ikinci", 0.7),
                            (dt(2026, 12, 6, 10, 0), '{}', "birinci", 0.6)]
            return C()

    copy = hl.Copy(object(), connect=lambda s: Conn())
    got = copy.recall(9)
    assert [g["reason"] for g in got] == ["birinci", "ikinci"] and got[1]["targets"] == {"BTCUSDT": 0.5}
    assert got[0]["bar_at"] == "2026-12-06T10:00:00Z"
