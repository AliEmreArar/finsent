"""The ``bots`` job: people's saved strategies trade their own Binance accounts, once a day.

The always-on copy (Render) holds everything that can trade: the people's Binance keys, encrypted with a key only it
has (FINSENT_VAULT_KEY). It cannot run their strategies, which are JavaScript written by them or by the assistant. This
host can run JavaScript, and holds nothing of anybody's keys. So the work is split:

  1. a one-time token (``app_settings['job_token:bots-plan']``, as the basket follower's) and
     ``POST /api/jobs/bots-plan``: the copy answers with one job per active bot that has not traded yesterday's
     candle yet (UTC; the daily crypto candle closes at 03:00 Istanbul time): the strategy's code, its settings and
     the daily bars of its coins. No key, no account, no owner;
  2. each job runs in a sandbox: ``strategy-runner/runner.js --stdin`` under Node's permission model (it may read the
     engine's files and nothing else, write nothing, start no process), in a network namespace of its own (no network
     at all), with an empty environment, a memory cap and a time limit. What comes back is checked to be weights per
     coin and nothing else is kept;
  3. a second token and ``POST /api/jobs/bots-run`` with ``{as_of, results: [{bot, ok, targets | error}]}``: the copy
     checks the weights again (only the bot's coins, 0..1, at most 1 together), keeps one row per bot and day, and
     brings each bot's part of the account to its weights with market orders (backend/src/Services/TradeBots.php).

Without ``unshare`` (user namespaces switched off on the machine) the job refuses to run any strategy: the network
must be out of reach of code that someone else wrote. Only for the cloud target (the copy reads the same database).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import cloud, host_follow, mysql_sink
from .config import Settings

log = logging.getLogger(__name__)

PLAN_PATH = "/api/jobs/bots-plan"
RUN_PATH = "/api/jobs/bots-run"
STATE_KEY = "bots_run"                 # the copy's last answer: counts and the day, for the freshness view
TOKEN_SECONDS = 300
STRATEGY_SECONDS = 90                  # one strategy, all included (the runner stops its own loop after 60)
MAX_OUTPUT = 2_000_000
REPO = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- pure pieces (tested)
def sandbox_command(node: str, repo: Path = REPO, unshare: str | None = "unshare") -> list[str] | None:
    """The command that runs one strategy job read from standard input, or None when no sandbox can be made."""
    if not unshare or not node:
        return None
    runner = repo / "strategy-runner" / "runner.js"
    engine = repo / "backend" / "public" / "assets" / "strategy"
    return [unshare, "--user", "--map-root-user", "--net", node, "--permission",
            f"--allow-fs-read={runner.parent}/", f"--allow-fs-read={engine}/",
            "--max-old-space-size=512", "--no-warnings",
            str(runner), "--stdin"]


def result_of(job: dict, out: dict | None, error: str | None = None) -> dict:
    """What is handed back to the copy for one job: the bot's number, whether it ran, its weights or why it did not.
    Nothing else of the runner's answer leaves this host (signals, logs, metrics stay out)."""
    bot = int(job.get("bot") or 0)
    if error or not isinstance(out, dict):
        return {"bot": bot, "ok": False, "error": (error or "no answer")[:300]}
    if not out.get("ok"):
        return {"bot": bot, "ok": False, "error": str(out.get("error") or "the strategy failed")[:300]}
    targets = out.get("targets")
    if not isinstance(targets, dict) or not all(isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
                                                for k, v in targets.items()):
        return {"bot": bot, "ok": False, "error": "the strategy gave no weights"}
    return {"bot": bot, "ok": True, "targets": {k: round(float(v), 6) for k, v in targets.items()}, "as_of": str(out.get("asOf") or "")[:10]}


def counts(answer: dict | None) -> dict:
    """The copy's answer as it is kept: its status, the day and the counts."""
    a = answer if isinstance(answer, dict) else {}
    out = {"status": str(a.get("status") or "")[:16], "as_of": str(a.get("as_of") or "")[:10] or None}
    for key in ("bots", "traded", "unchanged", "failed", "orders"):
        v = a.get(key)
        out[key] = int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
    return out


# --------------------------------------------------------------------------- the sandbox
def run_strategy(job: dict, command: list[str], timeout: float = STRATEGY_SECONDS) -> tuple[dict | None, str | None]:
    """(the runner's answer, or None and why not). The job is the copy's, unchanged."""
    try:
        p = subprocess.run(command, input=json.dumps(job, ensure_ascii=False).encode(), capture_output=True,
                           timeout=timeout, env={"PATH": "/usr/bin:/bin", "STRATEGY_TIMEOUT_MS": "60000"}, cwd="/")
    except subprocess.TimeoutExpired:
        return None, f"the strategy did not finish in {int(timeout)} s"
    except OSError as exc:
        return None, f"the sandbox could not start: {exc}"[:200]
    if p.returncode != 0 or not p.stdout:
        return None, f"the sandbox ended with code {p.returncode}: {p.stderr.decode(errors='replace')[-200:]}"
    if len(p.stdout) > MAX_OUTPUT:
        return None, "the strategy's answer was too large"
    try:
        return json.loads(p.stdout), None
    except ValueError:
        return None, "the strategy's answer was not JSON"


def _node() -> str | None:
    named = os.environ.get("FINSENT_NODE")
    if named and os.access(named, os.X_OK):
        return named
    found = shutil.which("node")
    if found:
        return found
    nvm = sorted(Path.home().glob(".nvm/versions/node/v*/bin/node"))       # cron's PATH does not hold nvm's
    return str(nvm[-1]) if nvm else None


def sandbox() -> tuple[list[str] | None, str | None]:
    """The sandbox command if this machine can make one, else None and why."""
    node = _node()
    if not node:
        return None, "node is not installed"
    unshare = shutil.which("unshare")
    cmd = sandbox_command(node, REPO, unshare)
    if cmd is None:
        return None, "unshare is not available: no strategy is run without a network namespace"
    try:   # user namespaces may be switched off: then nothing runs
        ok = subprocess.run([unshare, "--user", "--map-root-user", "--net", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return (cmd, None) if ok else (None, "this machine does not allow a network namespace (unshare --user --net failed)")


def contained(base: list[str] | None, why: str | None) -> tuple[list[str] | None, str | None]:
    """The daily job's command inside the live workers' fences (host_live.live_command): an address-space cap, a low
    priority and a mount namespace in which the machine's socket files (/run, /tmp, /home: the D-Bus session bus, ssh
    agents, among them the deploy key's) are not there. A network namespace cuts TCP only, and Node's permission model
    does not check net.connect({path}): without this, code that got out of its vm context could talk to them. Any part
    the machine refuses means no strategy runs."""
    from .host_live import worker_sandbox

    cmd, why = worker_sandbox(base, why)
    return (cmd[:-1] + ["--stdin"], None) if cmd else (None, why)


# --------------------------------------------------------------------------- the copy
def _mint(conn, purpose: str) -> tuple[str, str]:
    import secrets

    token = secrets.token_hex(32)
    with conn.cursor() as cur:
        cur.execute("SELECT UNIX_TIMESTAMP()")
        until = int(cur.fetchone()[0]) + TOKEN_SECONDS
    row = host_follow.token_row(token, until, purpose)
    cloud.set_setting(conn, f"{host_follow.TOKEN_KEY}:{purpose}", row)
    return token, row


def _burn(settings: Settings, purpose: str, row: str) -> None:
    try:
        with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{cloud.SETTINGS}` WHERE k = %s AND v = %s", (f"{host_follow.TOKEN_KEY}:{purpose}", row))
    except Exception as exc:  # it ends by itself in a few minutes
        log.warning("bots: the token's row was not removed: %s", str(exc)[:120])


def _ask(settings: Settings, url: str, purpose: str, path: str, payload: dict, post, wait) -> tuple[int, dict | None]:
    with mysql_sink.connect(settings) as conn:
        token, row = _mint(conn, purpose)
    headers = {"X-FinSent-Job": token, "User-Agent": host_follow.USER_AGENT, "Accept": "application/json"}
    status, body = 0, None
    try:
        for attempt in range(1, host_follow.WAKE_TRIES + 1):
            status, body = post(f"{url}{path}", headers, payload)
            if not (status in (0, 502, 503, 504) or (status == 200 and body is None)):
                break
            if attempt < host_follow.WAKE_TRIES:
                wait(host_follow.WAKE_WAIT)
    finally:
        _burn(settings, purpose, row)
    return status, body


def _explain(status: int, body: dict | None, path: str) -> str:
    if status in (401, 403):
        return "the copy refused the token (it must read the database this host writes to)"
    if status in (404, 405):
        return f"the copy does not know {path}: deploy the new code"
    if status == 429:
        return "the copy's job door is closed for the hour"
    if status in (0, 502, 503, 504) or body is None:
        return "the copy did not answer (asleep, deploying or down)"
    return f"the copy answered HTTP {status}: {str((body or {}).get('error') or '')[:120]}"


def run(settings: Settings, now: datetime, post=cloud._post, wait=time.sleep, runner=run_strategy) -> dict:
    target = os.environ.get("FINSENT_TARGET") or ("cloud" if settings.mysql_tls else "local")
    started = time.monotonic()
    with mysql_sink.connect(settings) as conn:
        recorded = cloud.setting(conn, cloud.URL_KEY)
    url, why = host_follow.copy_address(target, os.environ.get("FINSENT_CLOUD_URL"), recorded)
    if url is None:
        return {"ok": True, "skipped": why}
    status, plan = _ask(settings, url, "bots-plan", PLAN_PATH, {}, post, wait)
    if status != 200 or not isinstance(plan, dict) or not isinstance(plan.get("jobs"), list):
        return {"ok": False, "error": _explain(status, plan, PLAN_PATH)}
    as_of, jobs = str(plan.get("as_of") or ""), plan["jobs"]
    if not jobs:
        return {"ok": True, "as_of": as_of, "bots": 0, "skipped": "no bot is due"}
    command, why = contained(*sandbox())
    if command is None:
        return {"ok": False, "as_of": as_of, "bots": len(jobs), "error": why}
    results = []
    for job in jobs[:500]:
        if not isinstance(job, dict):
            continue
        out, err = runner(job, command)
        results.append(result_of(job, out, err))
    status, body = _ask(settings, url, "bots-run", RUN_PATH, {"as_of": as_of, "results": results}, post, wait)
    res: dict = {"ok": False, "as_of": as_of, "bots": len(results), "ran": sum(r["ok"] for r in results)}
    if status == 200 and isinstance(body, dict) and body.get("status"):
        c = counts(body)
        res |= c | {"ok": c["status"] == "done"}
        with mysql_sink.connect(settings) as conn:
            cloud.set_setting(conn, STATE_KEY, json.dumps(c | {"at": f"{now:%Y-%m-%d %H:%M:%S}"}, separators=(",", ":")))
    else:
        res["error"] = _explain(status, body, RUN_PATH)
    res["seconds"] = round(time.monotonic() - started, 1)
    log.info("bots: %s", res)
    return res
