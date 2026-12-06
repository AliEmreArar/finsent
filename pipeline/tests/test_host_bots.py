"""The Binance followers' job on the always-on host: only weights leave the sandbox, and the sandbox holds."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime

import pytest

from finsent import host_bots as hb


def test_what_leaves_this_host_for_one_job_is_the_bot_its_weights_or_why_not():
    job = {"bot": 7, "code": "x", "data": {}}
    out = {"ok": True, "asOf": "2026-12-05", "targets": {"BTCUSDT": 0.5, "ETHUSDT": 0.25}, "signals": [{"sym": "BTCUSDT"}],
           "metrics": {"cagr": 1}, "logs": ["secret"]}
    assert hb.result_of(job, out) == {"bot": 7, "ok": True, "targets": {"BTCUSDT": 0.5, "ETHUSDT": 0.25}, "as_of": "2026-12-05"}
    assert hb.result_of(job, {"ok": True, "targets": {}}) == {"bot": 7, "ok": True, "targets": {}, "as_of": ""}
    assert hb.result_of(job, {"ok": False, "error": "onBar() hatası"}) == {"bot": 7, "ok": False, "error": "onBar() hatası"}
    assert hb.result_of(job, None, "the strategy did not finish in 90 s")["error"] == "the strategy did not finish in 90 s"
    for bad in ({"ok": True}, {"ok": True, "targets": [0.5]}, {"ok": True, "targets": {"BTCUSDT": "0.5"}}, {"ok": True, "targets": {"BTCUSDT": True}}):
        assert hb.result_of(job, bad) == {"bot": 7, "ok": False, "error": "the strategy gave no weights"}
    assert len(hb.result_of(job, {"ok": False, "error": "x" * 1000})["error"]) == 300


def test_the_copys_answer_is_kept_as_counts():
    assert hb.counts({"status": "done", "as_of": "2026-12-05", "bots": 3, "traded": 1, "unchanged": 1, "failed": 1, "orders": 4, "x": "y"}) == \
        {"status": "done", "as_of": "2026-12-05", "bots": 3, "traded": 1, "unchanged": 1, "failed": 1, "orders": 4}
    assert hb.counts(None) == {"status": "", "as_of": None, "bots": 0, "traded": 0, "unchanged": 0, "failed": 0, "orders": 0}


def test_no_sandbox_no_strategy():
    assert hb.sandbox_command("/usr/bin/node", unshare=None) is None
    assert hb.sandbox_command("", unshare="unshare") is None
    cmd = hb.sandbox_command("/usr/bin/node", unshare="/usr/bin/unshare")
    assert cmd[:4] == ["/usr/bin/unshare", "--user", "--map-root-user", "--net"]           # a network namespace of its own: no network
    assert "--permission" in cmd and cmd[-1] == "--stdin"
    reads = [c for c in cmd if c.startswith("--allow-fs-read=")]
    assert len(reads) == 2 and all(r.rstrip("/").endswith(("strategy-runner", "assets/strategy")) for r in reads)
    assert not any(c.startswith(("--allow-fs-write", "--allow-child-process", "--allow-worker", "--allow-addons")) for c in cmd)


def test_the_job_refuses_without_a_sandbox(monkeypatch):
    calls = []

    def post(url, headers, payload):
        calls.append(url)
        return (200, {"as_of": "2026-12-05", "jobs": [{"bot": 1}]}) if url.endswith("bots-plan") else (200, {"status": "done"})

    monkeypatch.setattr(hb, "sandbox", lambda: (None, "unshare is not available: no strategy is run without a network namespace"))
    monkeypatch.setattr(hb, "_ask", lambda settings, url, purpose, path, payload, p, w: post(url + path, {}, payload))

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(hb.mysql_sink, "connect", lambda settings: Conn())
    monkeypatch.setattr(hb.cloud, "setting", lambda conn, key: "https://copy.example")
    monkeypatch.setenv("FINSENT_TARGET", "cloud")
    monkeypatch.delenv("FINSENT_CLOUD_URL", raising=False)
    out = hb.run(object(), datetime(2026, 12, 6, 3, 50), runner=lambda job, cmd: pytest.fail("a strategy ran without a sandbox"))
    assert out["ok"] is False and "network namespace" in out["error"]
    assert calls == ["https://copy.example/api/jobs/bots-plan"]                               # nothing was sent to trade


# --------------------------------------------------------------------------- the real sandbox, where this machine can make one
def _series(n=300):
    date, close = [], []
    for i in range(n):
        date.append(f"2026-{1 + i // 28 % 12:02d}-{1 + i % 28:02d}")
        close.append(100 + i * 0.3)
    return {"date": date, "open": close, "high": close, "low": close, "close": close, "volume": [1] * n}


SMA = """
const strategy = {
  name: 't', params: {},
  indicators(s, p, ta) { return { f: ta.sma(s.close, 5), sl: ta.sma(s.close, 20) }; },
  onBar(ctx) { for (const sym of ctx.symbols) { const f = ctx.ind(sym, 'f'), s = ctx.ind(sym, 'sl');
    if (!ta.isNum(f) || !ta.isNum(s)) continue; if (!ctx.position(sym) && f > s) ctx.buy(sym, { percent: 50 }); } },
};"""


@pytest.fixture(scope="module")
def sandbox_cmd():
    cmd, why = hb.contained(*hb.sandbox())
    if cmd is None:
        pytest.skip(f"no sandbox on this machine: {why}")
    return cmd


def _job(code):
    return {"bot": 1, "code": code, "data": {"BTCUSDT": _series()}, "params": {},
            "config": {"lotSize": 1e-6, "initialCapital": 1000, "startDate": "2026-03-01"}, "account": {"value": 0, "positions": []}}


def test_a_strategy_runs_in_the_sandbox_and_gives_weights(sandbox_cmd):
    out, err = hb.run_strategy(_job(SMA), sandbox_cmd)
    assert err is None and out["ok"], out
    assert set(out["targets"]) == {"BTCUSDT"} and 0.4 < out["targets"]["BTCUSDT"] < 1      # bought at half, grown since


def test_the_sandbox_has_no_way_out(sandbox_cmd, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("gizli")
    # the classic ways out of a vm context, then the file system, a process and the network from wherever it got to
    escape = """
const strategy = { name: 'x', params: {}, indicators() { return {}; }, onBar(ctx) {
  let proc = null;
  try { proc = this.constructor.constructor('return process')(); } catch (e) {}
  try { proc = proc || ctx.constructor.constructor('return process')(); } catch (e) {}
  try { proc = proc || (function () { return this; })().process; } catch (e) {}
  let got = 'none';
  if (proc) {
    try { got = 'read:' + proc.mainModule.require('fs').readFileSync(%s, 'utf8'); } catch (e) { got = 'fs-denied:' + (e.code || e.message); }
    try { proc.mainModule.require('child_process').execSync('id'); got += ' exec-ok'; } catch (e) { got += ' exec-denied'; }
  }
  throw new Error('RESULT ' + got);
} };""" % json.dumps(str(secret))
    out, err = hb.run_strategy(_job(escape), sandbox_cmd)
    text = json.dumps(out) + str(err)
    assert "gizli" not in text and "read:" not in text and "exec-ok" not in text, text


def test_a_strategy_that_never_ends_is_stopped(sandbox_cmd):
    loop = "const strategy = { name: 'x', params: {}, indicators() { return {}; }, onBar() { for (;;) {} } };"
    out, err = hb.run_strategy(_job(loop), sandbox_cmd, timeout=8)
    assert (out is None and "did not finish" in err) or (out and not out["ok"])


def test_the_daily_sandbox_sees_no_socket_file(sandbox_cmd, tmp_path):
    import socket

    # a listening socket file under /tmp, as an ssh agent's: the mount namespace hides it (ENOENT), the network
    # namespace alone would not
    path = str(tmp_path / "agent.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    probe = ("const s=require('net').connect({path:%s},()=>{console.log('CONNECTED');process.exit(0)});"
             "s.on('error',e=>{console.log(e.code);process.exit(0)})") % json.dumps(path)
    i = next(n for n, c in enumerate(sandbox_cmd) if c.endswith("runner.js"))
    try:
        p = subprocess.run(sandbox_cmd[:i] + ["-e", probe], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"}, cwd="/")
    finally:
        srv.close()
    assert p.stdout.strip() == "ENOENT", (p.stdout, p.stderr)
