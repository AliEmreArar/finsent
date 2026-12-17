"""The ``bots-live`` daemon: people's strategies trade their own Binance accounts bar by bar, from 1 second to 4 hours.

The daily bots (host_bots.py) run once a day; the owner wants bots that act within the minute: "günlük işlemi elle de
yaparım". The split of the daily bots stays: the copy (Render) alone holds the people's Binance keys and places the
orders; this host alone runs their strategies, in a sandbox, and never sees a key. What changes is that this host keeps
running and watches the market itself:

  1. once a minute it asks the copy for the plan (``POST /api/jobs/live-plan``, a one-time token as for the daily
     job): the active bots of mode "live" (a saved code strategy) and "ai" (a strategy in plain words, decided by
     Grok: ai_trader.py), each with its network (testnet or live), interval, coins, budget, cash, holdings and the
     weights the copy applied last. No key, no owner, no e-mail. The request also keeps the free Render service awake;
  2. it streams Binance's PUBLIC klines over websockets, per network (the testnet market has prices of its own, so a
     testnet bot is fed testnet bars), and keeps the last 1000 closed bars of every (network, coin, interval) a bot
     needs, warmed up from the REST klines when a stream starts and filled the same way after a reconnect (decided
     from the buffers as they were when the connection opened), and again, with a backoff, whenever a closed bar
     shows a hole or a fetch failed. A plan change opens the new connections before it closes the old ones;
  3. on each CLOSED kline (``k.x``) of a bot's interval, once every coin of the bot has its bar for that open time (or
     three seconds have passed), it evaluates the bot: a code bot in its own persistent sandboxed node process
     (``strategy-runner/runner.js --serve``: one process per bot, never shared, because a vm context is no boundary
     between two people's code; in a network namespace of its own; restarted when it dies or overruns), an AI bot by a
     Grok call (at most one running per bot, at most 300 a day);
  4. only when a bot's weights CHANGE (by more than half a percentage point) against the last ones the copy accepted
     does it send them (``POST /api/jobs/live-run``), and while a request is on its way newer weights replace the
     waiting ones (coalescing). The copy checks everything again (the bot's coins, 0..1, at most 1 together, bar newer
     than the last one, a trade cap, its own stop-loss with its own prices, three seconds between two rebalances) and
     trades the bot's own budget to the weights;
  5. a stop-loss seen with this host's prices (the bot's value below ``budget * (1 - stop_loss_pct/100)``) is sent at
     once with ``stop: true`` and an empty target, whatever the strategy says; the copy sells and pauses the bot;
  6. every minute a heartbeat goes into the serving database (``app_settings['bots_live']``: when, how many bots,
     streams and workers, errors in the last hour), which the page shows as "motor çalışıyor".

Only one request to the copy is on its way at a time: the copy keeps ONE token row per purpose
(``job_token:live-run``), so two requests at once would replace each other's token. Waiting results of several bots
go together in one request; normally there is one.

Stopping: ``app_settings['bots_live_off'] = '1'`` makes it idle (no streams, no workers, no trades; the heartbeat says
"off"), a file ``~/finsent-data/bots-live.off`` makes it exit (and the cron wrapper not start it again), SIGTERM stops
it cleanly. One instance only (an flock of its own, besides the wrapper's). Code bots never run without a sandbox
(``unshare --user --net --mount``, see live_command): the network, and every socket file of this machine, must be out
of reach of code that someone else wrote. At most MAX_WORKERS code bots run at once (the lowest bot numbers), each
under an address-space cap and at a low priority: this is a shared machine.
"""
from __future__ import annotations

import asyncio
import collections
import contextlib
import fcntl
import json
import logging
import logging.handlers
import math
import os
import random
import re
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from . import cloud, host_bots, host_follow, mysql_sink
from .config import Settings

log = logging.getLogger(__name__)

VERSION = "live-1"
PLAN_PATH, RUN_PATH = "/api/jobs/live-plan", "/api/jobs/live-run"
PLAN_PURPOSE, RUN_PURPOSE = "live-plan", "live-run"
HEARTBEAT_KEY = "bots_live"            # {at, bots, streams, workers, errors_last_hour, version, off?, stopped?}
OFF_KEY = "bots_live_off"              # '1': idle
OFF_FILE = "bots-live.off"             # in FINSENT_DATA_DIR: exit, and the wrapper does not start it again
INTERVALS = {"1s": 1, "1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400}
AI_INTERVALS = frozenset({"5m", "15m", "30m", "1h", "4h"})
NETWORKS = {
    "live": {"ws": "wss://data-stream.binance.vision/stream?streams=", "rest": "https://data-api.binance.vision/api/v3/klines"},
    "testnet": {"ws": "wss://stream.testnet.binance.vision/stream?streams=", "rest": "https://testnet.binance.vision/api/v3/klines"},
}
USER_AGENT = "finsent/1.0"             # generic: public market data, nothing personal
SYMBOL = re.compile(r"^[A-Z0-9]{2,20}USDT$")
MAX_SYMBOLS, MAX_AI_SYMBOLS = 10, 5
MAX_BARS = 1000                        # kept per (network, coin, interval)
WARM_BARS = 500                        # asked from REST when a stream starts
WINDOW, WINDOW_1S = 500, 300           # bars handed to a strategy per coin (a 1 s bot is asked every second: smaller)
AI_WINDOW = 150
MIN_BARS = 30                          # fewer than this for any coin of a bot: it is not evaluated yet
GRACE_S = 3.0                          # how long a bar waits for the other coins of its bot
TOLERANCE = 0.005                      # weights closer than this to the accepted ones are "unchanged"
# A strategy's weights follow the prices of the coins it holds (0.30 becomes 0.2998 a bar later) although it decided
# nothing. When the worker says the strategy placed no order on the last bar ("signals": 0) and the coins are the same
# ones, only a drift larger than this is sent: the copy's own band (plan(): 1 % of the bot's value or Binance's
# minimum) would leave a smaller one alone anyway, after asking Binance for prices and the account for nothing.
DRIFT_TOLERANCE = 0.02
STREAMS_PER_CONNECTION = 200           # Binance allows 1024; small connections reconnect faster
PLAN_EVERY_S = 60.0
STOP_CHECK_S = 5.0
# A kline stream speaks every second or two where coins trade; a quiet testnet coin may not. Five minutes of silence
# is a dead connection (the websocket pings catch most dead connections earlier).
SILENCE_S = 300.0
ERROR_RESEND_S = 900.0                 # the same strategy error is sent to the copy (for the page) at most this often
STOP_RESEND_S = 60.0
MAX_RESULTS = 50                       # per live-run request (the copy reads no more); the rest goes in the next one
SPACING_RETRY_S = 3.5                  # the copy keeps three seconds between two trades of a bot: "too soon" is asked again after this
FAILED_COOLDOWN_S = 60.0               # after the copy failed to trade a bot (Binance refused), its next weights wait this long
RUN_TIMEOUT_S, PLAN_TIMEOUT_S = 120.0, 60.0
# The copy's job doors share one count of refused requests per address (JobToken: ten an hour, then every door, the
# daily jobs' included, answers 429 for the rest of the hour). A refusal that keeps coming (a clock off, the copy
# reading another database, a deploy) must not use that count up: after one, this daemon asks no door for ten
# minutes, doubling to an hour while they go on.
REFUSED = (401, 403, 429)
REFUSED_WAIT_S, REFUSED_MAX_S = 600.0, 3600.0
WORKER_MEMORY_MB = 160
# --max-old-space-size caps V8's heap only: typed arrays and ArrayBuffers live outside it (a strategy line
# `new Uint8Array(400 << 20)` grew a worker past 860 MB). The address space is capped as a whole: node itself reserves
# some 730 MB of it, so 1 GiB leaves a quarter of a GB for buffers; a larger one fails inside the strategy.
WORKER_ADDRESS_SPACE = 1 << 30
WORKER_NICE = 15                       # a strategy that uses its whole time budget every second yields to the machine's users
MAX_WORKERS = int(os.environ.get("FINSENT_LIVE_MAX_WORKERS") or 20)   # about 94 MB each when idle
# Inside the worker's mount namespace: where its node, runner and engine are seen (bound from their real places).
SANDBOX_ROOT = "/run/finsent-sandbox"
SANDBOX_RUNNER = f"{SANDBOX_ROOT}/repo/strategy-runner/runner.js"
FILL_TRIES = 4                         # fetches that came back but left a hole: the exchange has none, ask hourly
FILL_QUIET_S = 3600.0
RETIRE_WAIT_S = 30.0                   # an old stream connection stays until its replacement has spoken, at most this long
MAX_TIMEOUT_MS = 5000
WORKER_DEATHS, WORKER_DEATH_WINDOW_S, WORKER_REST_S = 5, 300.0, 60.0
LOG_BYTES = 4 * 1024 * 1024            # below the wrapper's own 5 MB rotation, so that only this one renames the log
TRANSIENT = (0, 502, 503, 504)         # the copy is waking up or deploying: keep the weights and ask again
HIGHER_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
# The bot's value is written to bot_marks this often (aligned to the quarter hour), whatever its interval; a Grok bot's
# every decision is written there too, holds included (the copy only hears of a change of weights).
MARK_EVERY_S = 900
MARKS = "bot_marks"
MARKS_DDL = f"""CREATE TABLE IF NOT EXISTS {MARKS} (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    bot_id      BIGINT       NOT NULL,
    at          DATETIME(3)  NOT NULL,
    kind        VARCHAR(8)   NOT NULL,
    value_usdt  DOUBLE       NULL,
    cash_usdt   DOUBLE       NULL,
    prices      JSON         NULL,
    targets     JSON         NULL,
    reason      VARCHAR(600) NULL,
    confidence  DOUBLE       NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_bot_marks (bot_id, at, kind),
    KEY idx_bot_marks_bot (bot_id, id)
) ENGINE=InnoDB""" 


class Bar(NamedTuple):
    t: int                             # open time, ms since the epoch (UTC)
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    v: float


# --------------------------------------------------------------------------- pure pieces (tested)
def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ms_of(text) -> int | None:
    """Milliseconds of an ISO time ("2026-12-06T10:15:00Z", "2026-12-06 10:15:00.000"); a time without zone is UTC."""
    if not isinstance(text, str) or not text.strip():
        return None
    s = text.strip().replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(round(d.timestamp() * 1000))


def stream_name(symbol: str, interval: str) -> str:
    return f"{symbol.lower()}@kline_{interval}"


def stream_chunks(names, size: int = STREAMS_PER_CONNECTION) -> list[tuple[str, ...]]:
    """The streams of one network split over connections, in a stable order (the same set gives the same chunks)."""
    s = sorted(set(names))
    return [tuple(s[i:i + size]) for i in range(0, len(s), size)]


def stream_url(network: str, names) -> str:
    return NETWORKS[network]["ws"] + "/".join(names)


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def parse_kline(raw) -> tuple[str, str, Bar, bool] | None:
    """(symbol, interval, bar, closed) of one combined-stream message, or None when it is not a kline."""
    try:
        msg = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
    except ValueError:
        return None
    data = msg.get("data") if isinstance(msg, dict) and "data" in msg else msg
    k = data.get("k") if isinstance(data, dict) else None
    if not isinstance(k, dict):
        return None
    sym, interval = k.get("s"), k.get("i")
    vals = [_f(k.get(x)) for x in ("o", "h", "l", "c", "v")]
    t = k.get("t")
    if not isinstance(sym, str) or interval not in INTERVALS or not isinstance(t, int) or any(v is None for v in vals):
        return None
    return sym.upper(), interval, Bar(t, *vals), bool(k.get("x"))


def parse_rest(rows, now_ms: int) -> list[Bar]:
    """The closed bars of a REST klines answer ([[open time, o, h, l, c, v, close time, ...], ...]). Asked without an
    end time, the last row is always the bar still forming, and it is left out whatever this machine's clock says
    (it ran two minutes fast: by it, the forming bar had closed); so is any row whose close time is still ahead."""
    out = []
    for r in rows[:-1] if isinstance(rows, list) else []:
        if not isinstance(r, list) or len(r) < 7 or not isinstance(r[0], int) or not isinstance(r[6], int):
            continue
        vals = [_f(x) for x in r[1:6]]
        if any(v is None for v in vals) or r[6] >= now_ms:
            continue
        out.append(Bar(r[0], *vals))
    return out


class BarBuffer:
    """The last closed bars of one (network, coin, interval), oldest first."""

    def __init__(self, maxlen: int = MAX_BARS):
        self.maxlen = maxlen
        self.bars: collections.deque[Bar] = collections.deque(maxlen=maxlen)

    @property
    def last_t(self) -> int | None:
        return self.bars[-1].t if self.bars else None

    def add(self, bar: Bar) -> bool:
        """True when ``bar`` is newer than every bar held (appended); the same open time replaces; older is ignored."""
        if not self.bars or bar.t > self.bars[-1].t:
            self.bars.append(bar)
            return True
        if bar.t == self.bars[-1].t:
            self.bars[-1] = bar
        return False

    def merge(self, bars) -> None:
        """REST bars into the buffer (a warm-up, or what a reconnect missed): by open time, the newest ``maxlen``."""
        by_t = {b.t: b for b in self.bars}
        by_t.update({b.t: b for b in bars})
        self.bars = collections.deque(sorted(by_t.values()), maxlen=self.maxlen)

    def series(self, n: int) -> dict:
        bars = list(self.bars)[-n:]
        return {"date": [iso(b.t) for b in bars], "open": [b.o for b in bars], "high": [b.h for b in bars],
                "low": [b.l for b in bars], "close": [b.c for b in bars], "volume": [b.v for b in bars]}


def complete(symbols, last_t: dict, t: int) -> bool:
    """Whether every coin of a bot has its bar for open time ``t`` (or a newer one)."""
    return all((last_t.get(s) or -1) >= t for s in symbols)


def weights_changed(new: dict | None, old: dict | None, tol: float = TOLERANCE) -> bool:
    """Whether ``new`` differs from ``old`` by more than ``tol`` in any coin (a coin missing is 0). No old weights at
    all (the bot never traded): always a change, so the copy learns the bot's first decision."""
    if old is None:
        return True
    new = new or {}
    return any(abs(float(new.get(k, 0.0)) - float(old.get(k, 0.0))) > tol for k in set(new) | set(old))


def coalesce(old: dict | None, new: dict) -> dict:
    """What waits to be sent for one bot when a newer result comes: the newer one, except that a waiting stop-loss is
    never replaced by ordinary weights (it is the one result that must reach the copy)."""
    if old is not None and old.get("stop") and not new.get("stop"):
        return old
    return new


def clean_targets(targets: dict, symbols) -> dict:
    """The bot's coins only, each 0..1, together at most 1 (scaled down), zero weights left out: what the copy does."""
    allowed = set(symbols)
    out = {}
    for k, v in (targets or {}).items():
        w = _f(v) if not isinstance(v, bool) else None
        if k in allowed and w is not None and w > 0:
            out[k] = min(1.0, w)
    total = sum(out.values())
    if total > 1:
        out = {k: w / total for k, w in out.items()}
    return {k: round(w, 6) for k, w in out.items()}


def bot_value(cash, positions: dict, prices: dict) -> float | None:
    """Cash plus holdings at ``prices``; None when a held coin has no price here (then no stop is judged)."""
    value = _f(cash)
    if value is None:
        return None
    for sym, qty in (positions or {}).items():
        q = _f(qty)
        if not q:
            continue
        p = prices.get(sym)
        if p is None:
            return None
        value += q * p
    return value


def stop_hit(bot: dict, prices: dict) -> tuple[bool, float | None, float | None]:
    """(the stop-loss is hit, the bot's value, the floor) by this host's prices."""
    pct = bot.get("stop_loss_pct")
    budget = _f(bot.get("budget"))
    if not pct or not budget:
        return False, None, None
    value = bot_value(bot.get("cash"), bot.get("positions") or {}, prices)
    floor = budget * (1 - float(pct) / 100)
    return (value is not None and value < floor), value, floor


def clean_bot(b) -> dict | None:
    """One bot of the copy's plan, checked and normalised; None when it cannot be run as given."""
    if not isinstance(b, dict):
        return None
    try:
        bot = int(b.get("bot") or 0)
    except (TypeError, ValueError):
        return None
    mode, network, interval = b.get("mode"), b.get("network"), b.get("interval")
    if bot <= 0 or mode not in ("live", "ai") or network not in NETWORKS or interval not in INTERVALS:
        return None
    if mode == "ai" and interval not in AI_INTERVALS:
        return None
    syms = []
    for s in b.get("symbols") or []:
        if isinstance(s, str) and SYMBOL.fullmatch(s) and s not in syms:
            syms.append(s)
    if not syms or len(syms) > (MAX_AI_SYMBOLS if mode == "ai" else MAX_SYMBOLS):
        return None
    code = b.get("code") if isinstance(b.get("code"), str) else None
    prompt = b.get("prompt") if isinstance(b.get("prompt"), str) else None
    if (mode == "live" and not (code or "").strip()) or (mode == "ai" and not (prompt or "").strip()):
        return None
    positions = {}
    for s, q in (b.get("positions") or {}).items() if isinstance(b.get("positions"), dict) else ():
        qv = _f(q)
        if isinstance(s, str) and qv and qv > 0:
            positions[s] = qv
    costs = {}
    for s, c in (b.get("costs") or {}).items() if isinstance(b.get("costs"), dict) else ():
        cv = _f(c)
        if s in positions and cv and cv > 0:
            costs[s] = cv
    last = b.get("last_targets")
    stop = _f(b.get("stop_loss_pct"))
    return {
        "bot": bot, "mode": mode, "network": network, "interval": interval, "symbols": syms,
        "code": code, "params": b.get("params") if isinstance(b.get("params"), dict) else {},
        "config": b.get("config") if isinstance(b.get("config"), dict) else {},
        "prompt": prompt, "news": bool(b.get("news")),
        "budget": _f(b.get("budget")) or 0.0, "cash": _f(b.get("cash")) or 0.0, "positions": positions, "costs": costs,
        "max_order": _f(b.get("max_order")),
        "last_targets": clean_targets(last, syms) if isinstance(last, dict) else None,
        "last_bar_ms": ms_of(b.get("last_bar_at")),
        "stop_loss_pct": stop if stop is not None and 0 < stop < 100 else None,
    }


def clean_plan(plan) -> dict[int, dict]:
    bots = (plan or {}).get("bots") if isinstance(plan, dict) else None
    out = {}
    for b in bots if isinstance(bots, list) else []:
        c = clean_bot(b)
        if c is not None:
            out[c["bot"]] = c
    return out


def keys_of(bot: dict) -> set[tuple[str, str, str]]:
    return {(bot["network"], s, bot["interval"]) for s in bot["symbols"]}


def plan_diff(old: dict[int, dict], new: dict[int, dict]) -> dict:
    """What a new plan changes: the code bots whose worker must start or stop, the (network, coin, interval) buffers
    to add and drop, and the stream names per network."""
    old_code = {b for b, v in old.items() if v["mode"] == "live"}
    new_code = {b for b, v in new.items() if v["mode"] == "live"}
    old_keys = set().union(*(keys_of(v) for v in old.values())) if old else set()
    new_keys = set().union(*(keys_of(v) for v in new.values())) if new else set()
    streams: dict[str, set[str]] = {}
    for net, sym, iv in new_keys:
        streams.setdefault(net, set()).add(stream_name(sym, iv))
    return {"start": sorted(new_code - old_code), "stop": sorted(old_code - new_code),
            "add_keys": new_keys - old_keys, "drop_keys": old_keys - new_keys, "streams": streams}


# Run by /bin/sh as the namespace's root, before the worker starts: a mount namespace in which the directories that
# hold this machine's socket files (/run: the user's D-Bus session bus, through which systemd starts any command;
# /tmp: X11, tmux, ssh agents; /home: an ssh agent of the deploy key) are empty tmpfs. A network namespace cuts TCP
# and abstract sockets only, and Node's permission model does not check net.connect({path}), so without this a
# strategy that got out of its vm context could talk to them. What the worker needs (node's directory, the runner,
# the engine) is bound into SANDBOX_ROOT first, then the rest is hidden, then a nested user namespace drops root
# (uid 65534, no capabilities), so the strategy cannot unmount what hides the sockets. Any step that fails ends the
# script: no worker rather than an open one.
_CONTAIN = """set -e
unshare="$1"; root="$2"
mount -t tmpfs -o size=4m,mode=0755 finsent-sandbox /run
mkdir -p "$root/node" "$root/repo/strategy-runner" "$root/repo/backend/public/assets/strategy"
mount --bind "$3" "$root/node"
mount --bind "$4" "$root/repo/strategy-runner"
mount --bind "$5" "$root/repo/backend/public/assets/strategy"
shift 5
for d in /tmp /var/tmp /dev/shm /home /root /mnt /media /srv; do
  if [ -d "$d" ] && [ ! -L "$d" ]; then mount -t tmpfs -o size=1m,mode=0755 finsent-sandbox "$d"; fi
done
exec "$unshare" --user -- "$@"
"""


def live_command(base: list[str] | None, prlimit: str = "/usr/bin/prlimit", nice: str = "/usr/bin/nice") -> list[str] | None:
    """The persistent worker's command, from the daily job's sandbox (host_bots.sandbox()): the same node, runner,
    engine and permission flags, ``--serve`` in place of ``--stdin``, a smaller heap (a worker lives for days, one per
    bot), and three more fences: an address-space cap and a low priority (prlimit, nice: inherited by everything
    below) and a mount namespace that hides the machine's socket files (_CONTAIN). None when ``base`` is not such a
    command."""
    if not base or base[-1] != "--stdin" or "--net" not in base:
        return None
    i = base.index("--net")
    unshare, node, flags = base[0], base[i + 1] if i + 1 < len(base) else "", base[i + 2:-1]
    runner = next((c for c in flags if c.endswith("runner.js") and not c.startswith("-")), None)
    reads = [c.split("=", 1)[1].rstrip("/") for c in flags if c.startswith("--allow-fs-read=")]
    if not node or runner is None:
        return None
    runner_dir = os.path.dirname(runner)
    engine_dir = next((r for r in reads if r != runner_dir), None)
    if engine_dir is None:
        return None
    node_real = os.path.realpath(node)
    inner = [f"{SANDBOX_ROOT}/node/{os.path.basename(node_real)}"]
    for c in flags:
        if c == runner:
            continue
        if c.startswith("--allow-fs-read="):
            continue
        if c.startswith("--max-old-space-size="):
            # a small young generation as well: measured, a worker holds about 94 MB instead of 140 for some 5 % more
            # time per bar; several people's bots run side by side on a shared machine
            inner += [f"--max-old-space-size={WORKER_MEMORY_MB}", "--max-semi-space-size=2"]
        else:
            inner.append(c)
        if c == "--permission":
            inner += [f"--allow-fs-read={SANDBOX_ROOT}/repo/strategy-runner/",
                      f"--allow-fs-read={SANDBOX_ROOT}/repo/backend/public/assets/strategy/"]
    return ([prlimit, f"--as={WORKER_ADDRESS_SPACE}", "--", nice, "-n", str(WORKER_NICE),
             unshare, "--user", "--map-root-user", "--net", "--mount", "/bin/sh", "-c", _CONTAIN, "finsent-sandbox",
             unshare, SANDBOX_ROOT, os.path.dirname(node_real), runner_dir, engine_dir]
            + inner + [SANDBOX_RUNNER, "--serve"])


def probe_command(command: list[str]) -> list[str]:
    """The worker's command with node told to exit at once: whether this machine lets the whole sandbox be made."""
    i = next(n for n, c in enumerate(command) if c.startswith(f"{SANDBOX_ROOT}/node/"))
    return command[:i + 1] + ["-e", "0"]


def worker_sandbox(base: list[str] | None, why: str | None, run=subprocess.run) -> tuple[list[str] | None, str | None]:
    """(the worker's command, None) when this machine can make its sandbox, else (None, why not): a refusal of any
    part (prlimit, the mount namespace, a bind) means no code bot runs."""
    if base is None:
        return None, why
    if not (os.access("/usr/bin/prlimit", os.X_OK) and os.access("/usr/bin/nice", os.X_OK)):
        return None, "prlimit or nice is missing: no code bot runs without a memory cap"
    command = live_command(base)
    if command is None:
        return None, "the daily sandbox's command has an unexpected shape"
    try:
        p = run(probe_command(command), capture_output=True, timeout=20, env={"PATH": "/usr/bin:/bin"}, cwd="/")
        ok = p.returncode == 0
        err = (p.stderr or b"").decode(errors="replace")[-200:].strip() if not ok else ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        ok, err = False, type(exc).__name__
    return (command, None) if ok else (None, f"the worker's sandbox could not be made (mount namespace refused?): {err}"[:300])


def needs_fill(buf: "BarBuffer", interval: str, window: int = WINDOW) -> tuple[bool, int | None]:
    """(whether a buffer must be filled from REST, the open time to fill after: None for a warm-up). Too few bars for
    a bot to be evaluated, or a hole between two bars among the last ``window`` (a strategy would read across it)."""
    if len(buf.bars) < MIN_BARS:
        return True, None
    iv = INTERVALS[interval] * 1000
    bars = list(buf.bars)[-window:]
    for a, b in zip(bars, bars[1:]):
        if b.t - a.t > iv:
            return True, a.t
    return False, None


def timeout_ms(interval: str) -> int:
    """How long one evaluation may take inside the worker: a 1 s bot must not fall far behind."""
    return 2000 if interval == "1s" else MAX_TIMEOUT_MS


def heartbeat_value(now: datetime, bots: int, streams: int, workers: int, errors: int, **extra) -> str:
    v = {"at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "bots": bots, "streams": streams,
         "workers": workers, "errors_last_hour": errors, "version": VERSION}
    v.update({k: x for k, x in extra.items() if x is not None})
    return json.dumps(v, separators=(",", ":"))


def backoff(attempt: int, rnd=random.random, cap: float = 60.0) -> float:
    """Seconds before the next try: doubling from one, at most ``cap``, with up to a third added at random (so many
    connections cut at once do not come back in the same second)."""
    base = min(cap, 2.0 ** max(0, attempt - 1))
    return base + base * rnd() / 3


def answer_of(out, bot: dict) -> dict:
    """A worker's answer reduced to what may leave this host: weights, or an error."""
    if not isinstance(out, dict):
        return {"ok": False, "error": "no answer"}
    if not out.get("ok"):
        return {"ok": False, "error": str(out.get("error") or "the strategy failed")[:300]}
    t = out.get("targets")
    if not isinstance(t, dict) or not all(isinstance(k, str) and _f(v) is not None and not isinstance(v, bool) for k, v in t.items()):
        return {"ok": False, "error": "the strategy gave no weights"}
    out_ = {"ok": True, "targets": clean_targets(t, bot["symbols"])}
    if out.get("signals") == 0 and not isinstance(out.get("signals"), bool):
        out_["quiet"] = True                      # no order on the last bar: a change is only price drift
    return out_


# --------------------------------------------------------------------------- the state machine (no I/O, tested)
class Core:
    """Bars, bots, what was evaluated, what waits to be sent and what the copy accepted. Times are wall seconds."""

    def __init__(self, tolerance: float = TOLERANCE, grace: float = GRACE_S):
        self.tolerance, self.grace = tolerance, grace
        self.bots: dict[int, dict] = {}
        self.buffers: dict[tuple, BarBuffer] = {}
        self.index: dict[tuple, list[int]] = {}           # (network, interval, coin) -> bots
        self.prices: dict[tuple, float] = {}              # (network, coin) -> the latest price seen (any interval)
        self.forming: dict[tuple, int] = {}               # (network, interval) -> open time of the newest bar still forming
        self.accepted: dict[int, dict | None] = {}
        self.accepted_at: dict[int, int] = {}
        self.last_eval: dict[int, int] = {}
        self.waiting: dict[tuple, float] = {}             # (bot, open time) -> when its first coin's bar came
        self.pending: dict[int, dict] = {}
        self.inflight: dict[int, dict] = {}
        self.stopping: dict[int, float] = {}
        self.cooldown: dict[int, float] = {}              # bot -> no weights sent before this time (a stop still goes)
        self.errors_sent: dict[int, tuple[str, float]] = {}
        self.errors: collections.deque[float] = collections.deque(maxlen=5000)
        self.need_fill: set[tuple] = set()                # buffers with a hole or too few bars: filled from REST again
        self.starved: dict[int, int] = {}                 # bot -> newest bar that came while it had too few bars
        # When the plan in hand was asked for, and when the copy last said it traded each bot: a bot that traded since
        # the plan was asked for has other cash and coins than the plan says, and is not judged for a stop-loss on them.
        self.plan_at = math.inf
        self.traded_at: dict[int, float] = {}
        self.refusals = 0                                 # the copy's doors refused this many times in a row
        self.door_closed_until = 0.0

    # ----- the copy's doors
    def refused(self, now: float) -> float:
        """A door refused the token (401/403/429): no door is asked for a while (REFUSED_WAIT_S, doubling)."""
        self.refusals += 1
        self.error(now)
        wait = min(REFUSED_MAX_S, REFUSED_WAIT_S * 2 ** (self.refusals - 1))
        self.door_closed_until = max(self.door_closed_until, now + wait)
        return wait

    def door_open(self, now: float) -> bool:
        return now >= self.door_closed_until

    # ----- the plan
    def apply_plan(self, bots: dict[int, dict], at: float | None = None) -> dict:
        """A new plan; ``at``: when it was asked for (None: newer than every trade)."""
        diff = plan_diff(self.bots, bots)
        self.bots = bots
        self.plan_at = math.inf if at is None else at
        for key in diff["drop_keys"]:
            self.buffers.pop(key, None)
        for key in diff["add_keys"]:
            self.buffers.setdefault(key, BarBuffer())
        self.index = {}
        for b in bots.values():
            for s in b["symbols"]:
                self.index.setdefault((b["network"], b["interval"], s), []).append(b["bot"])
        for bot_id, b in bots.items():
            at = b["last_bar_ms"] if b["last_bar_ms"] is not None else -1
            if bot_id not in self.accepted or at >= self.accepted_at.get(bot_id, -1):
                self.accepted[bot_id] = b["last_targets"]
                self.accepted_at[bot_id] = at
            if at > self.last_eval.get(bot_id, -1):
                self.last_eval[bot_id] = at
        self.need_fill &= set(self.buffers)
        for store in (self.accepted, self.accepted_at, self.last_eval, self.pending, self.stopping, self.cooldown, self.errors_sent,
                      self.traded_at, self.starved):
            for bot_id in [k for k in store if k not in bots]:
                store.pop(bot_id, None)
        self.waiting = {k: v for k, v in self.waiting.items() if k[0] in bots}
        return diff

    def symbols_last(self, bot: dict) -> dict:
        return {s: (self.buffers.get((bot["network"], s, bot["interval"])) or BarBuffer()).last_t for s in bot["symbols"]}

    # ----- bars
    def on_kline(self, network: str, symbol: str, interval: str, bar: Bar, closed: bool, now: float) -> list[tuple[int, int]]:
        """A kline update; the (bot, open time) pairs that are ready to evaluate now."""
        self.prices[(network, symbol)] = bar.c
        if not closed:
            if bar.t > self.forming.get((network, interval), -1):
                self.forming[(network, interval)] = bar.t
            return []
        key = (network, symbol, interval)
        buf = self.buffers.get(key)
        if buf is None:
            return []
        prev = buf.last_t
        buf.add(bar)
        # a closed bar was missed (a reconnect, a dropped message), or the warm-up has not come: filled from REST
        if len(buf.bars) < MIN_BARS or (prev is not None and bar.t - prev > INTERVALS[interval] * 1000):
            self.need_fill.add(key)
        return self.ready_for(network, interval, symbol, bar.t, now)

    def ready_for(self, network: str, interval: str, symbol: str, t: int, now: float) -> list[tuple[int, int]]:
        ready = []
        for bot_id in self.index.get((network, interval, symbol), ()):
            if self.last_eval.get(bot_id, -1) >= t:
                continue
            bot = self.bots[bot_id]
            if complete(bot["symbols"], self.symbols_last(bot), t):
                self.waiting.pop((bot_id, t), None)
                ready.append((bot_id, t))
            else:
                self.waiting.setdefault((bot_id, t), now)
        return ready

    def due(self, now: float) -> list[tuple[int, int]]:
        """Bars that waited the grace time for their bot's other coins: evaluated with what is there."""
        out = []
        for (bot_id, t), since in list(self.waiting.items()):
            if self.last_eval.get(bot_id, -1) >= t:
                del self.waiting[(bot_id, t)]
            elif now - since >= self.grace:
                del self.waiting[(bot_id, t)]
                out.append((bot_id, t))
        out.sort(key=lambda x: x[1])
        return out

    def begin(self, bot_id: int, t: int) -> bool:
        """Marks bar ``t`` of the bot as evaluated; False when it (or a newer one) was already."""
        if bot_id not in self.bots or self.last_eval.get(bot_id, -1) >= t:
            return False
        self.last_eval[bot_id] = t
        return True

    def fed(self, network: str, interval: str, symbol: str) -> list[tuple[int, int]]:
        """After a fill of this buffer: the bars that came while one of its bots had too few bars, now evaluable."""
        out = []
        for bot_id in self.index.get((network, interval, symbol), ()):
            if bot_id in self.starved and self.has_data(bot_id):
                out.append((bot_id, self.starved.pop(bot_id)))
        return out

    def has_data(self, bot_id: int) -> bool:
        """Whether every coin of the bot has enough bars to be evaluated. A bar that comes before that is not marked
        evaluated: when the fill brings the bars, the same bar is evaluated (a 4 h bot would otherwise wait a bar)."""
        bot = self.bots.get(bot_id)
        if bot is None:
            return False
        for s in bot["symbols"]:
            buf = self.buffers.get((bot["network"], s, bot["interval"]))
            if buf is None or len(buf.bars) < MIN_BARS:
                return False
        return True

    def request_data(self, bot_id: int, window: int | None = None) -> dict | None:
        bot = self.bots.get(bot_id)
        if bot is None:
            return None
        n = window or (WINDOW_1S if bot["interval"] == "1s" else WINDOW)
        data = {}
        for s in bot["symbols"]:
            buf = self.buffers.get((bot["network"], s, bot["interval"]))
            if buf is None or len(buf.bars) < MIN_BARS:
                return None
            data[s] = buf.series(n)
        return data

    def bot_prices(self, bot: dict) -> dict:
        net = bot["network"]
        syms = set(bot["symbols"]) | set(bot.get("positions") or {})
        return {s: self.prices[(net, s)] for s in syms if (net, s) in self.prices}

    # ----- results
    def reference(self, bot_id: int) -> dict | None:
        """The weights a new result is compared with: those on their way to the copy, else the accepted ones."""
        sent = self.inflight.get(bot_id)
        if sent is not None and sent.get("ok"):
            return {} if sent.get("stop") else sent.get("targets")
        return self.accepted.get(bot_id)

    def error(self, now: float) -> None:
        self.errors.append(now)

    def errors_last_hour(self, now: float) -> int:
        return sum(1 for t in self.errors if now - t < 3600)

    def decided(self, bot_id: int, t: int, out: dict, now: float) -> bool:
        """A bot's evaluation of bar ``t``; True when a result now waits to be sent."""
        bot = self.bots.get(bot_id)
        if bot is None or out is None:
            return False
        if not out.get("ok"):
            self.error(now)
            text = str(out.get("error") or "error")[:300]
            last = self.errors_sent.get(bot_id)
            if last and last[0] == text and now - last[1] < ERROR_RESEND_S:
                return False
            self.errors_sent[bot_id] = (text, now)
            if bot_id in self.pending:            # weights waiting from an earlier bar stay; the error is only logged
                return False
            self.pending[bot_id] = {"bot": bot_id, "bar_at": iso(t), "ok": False, "error": text}
            return True
        self.errors_sent.pop(bot_id, None)
        targets = clean_targets(out.get("targets") or {}, bot["symbols"])
        ref = self.reference(bot_id)
        tol = self.tolerance
        if out.get("quiet") and ref is not None and set(targets) == set(ref):
            tol = max(tol, DRIFT_TOLERANCE)
        if not weights_changed(targets, ref, tol):
            waiting = self.pending.get(bot_id)
            if waiting is not None and not waiting.get("stop"):
                del self.pending[bot_id]          # back at the weights the copy has: nothing to send
            return False
        result = {"bot": bot_id, "bar_at": iso(t), "ok": True, "targets": targets}
        if out.get("reason"):
            result["reason"] = str(out["reason"])[:600]
        self.pending[bot_id] = coalesce(self.pending.get(bot_id), result)
        return True

    def check_stops(self, now: float) -> list[int]:
        """Bots whose stop-loss is hit by this host's prices: a stop result is queued (once a minute at most)."""
        out = []
        for bot_id, bot in self.bots.items():
            if not bot.get("stop_loss_pct") or bot_id in self.inflight and self.inflight[bot_id].get("stop"):
                continue
            if now - self.stopping.get(bot_id, -1e12) < STOP_RESEND_S:
                continue
            if self.traded_at.get(bot_id, -math.inf) >= self.plan_at:
                continue                                  # its cash and coins in the plan are from before that trade
            hit, value, floor = stop_hit(bot, self.bot_prices(bot))
            if not hit:
                continue
            bar = self.bar_in_progress(bot)           # newer than every bar the copy applied
            if bar is None:
                continue
            self.stopping[bot_id] = now
            self.pending[bot_id] = {"bot": bot_id, "bar_at": iso(bar), "ok": True, "targets": {}, "stop": True,
                                    "reason": f"zarar durdur: değer {value:.2f} USDT, sınır {floor:.2f} USDT"}
            out.append(bot_id)
        return out

    def bar_in_progress(self, bot: dict) -> int | None:
        """Open time of the bot's bar still forming, by Binance's clock (the stream's), not this machine's: the
        newest forming bar seen, else the bar after the newest closed one."""
        t = self.forming.get((bot["network"], bot["interval"]))
        closed = [x for x in self.symbols_last(bot).values() if x is not None]
        nxt = max(closed) + INTERVALS[bot["interval"]] * 1000 if closed else None
        if t is None or (nxt is not None and nxt > t):
            return nxt
        return t

    def take(self, now: float | None = None) -> list[dict]:
        """Everything waiting, now on its way. Weights that equal the accepted ones by now are dropped unsent; a bot in
        its cool-down after a failed trade keeps waiting (a 1 s bot would otherwise ask Binance every few seconds for
        a trade it refuses)."""
        sent = []
        for bot_id, r in list(self.pending.items()):
            if len(sent) >= MAX_RESULTS:
                break
            if bot_id in self.bots and now is not None and not r.get("stop") and self.cooldown.get(bot_id, 0.0) > now:
                continue
            del self.pending[bot_id]
            if bot_id not in self.bots:
                continue
            if r.get("ok") and not r.get("stop") and not weights_changed(r["targets"], self.accepted.get(bot_id), self.tolerance):
                continue
            self.inflight[bot_id] = r
            sent.append(r)
        return sent

    def answered(self, sent: list[dict], status: int, body, now: float, attempt: int = 1) -> tuple[float | None, dict]:
        """The copy's answer to ``sent``: (seconds to wait before the next request or None, {bot: status})."""
        for r in sent:
            self.inflight.pop(r["bot"], None)
        statuses: dict[int, str] = {}
        if status in TRANSIENT or (status == 200 and not isinstance(body, dict)):
            for r in sent:                        # kept, unless newer weights came meanwhile
                if r["bot"] in self.bots:
                    newer = self.pending.get(r["bot"])
                    self.pending[r["bot"]] = r if newer is None else coalesce(r, newer)
            return backoff(attempt, cap=30.0), statuses
        if status != 200 or body.get("status") != "done":
            for r in sent:
                if r.get("stop"):
                    self.stopping.pop(r["bot"], None)  # asked again at the next check
            if status in REFUSED:
                wait = self.refused(now)
                log.error("live: the copy refused the run token (HTTP %s): no request to the copy for %.0f minutes", status, wait / 60)
                return wait, statuses
            self.error(now)
            return 30.0, statuses
        self.refusals = 0
        by_bot = {}
        for item in body.get("results") or []:
            if isinstance(item, dict):
                try:
                    by_bot[int(item.get("bot"))] = item
                except (TypeError, ValueError):
                    continue
        retry = None
        for r in sent:
            item = by_bot.get(r["bot"]) or {}
            st = str(item.get("status") or "failed")
            statuses[r["bot"]] = st
            if st == "skipped" and "too soon" in str(item.get("error") or "") and r["bot"] in self.bots:
                # the copy left the bar unmarked: the same result may go again in a few seconds (a 4 h bot would
                # otherwise lose its decision until the next bar), unless newer weights came meanwhile
                newer = self.pending.get(r["bot"])
                self.pending[r["bot"]] = r if newer is None else coalesce(r, newer)
                retry = SPACING_RETRY_S
                continue
            at = ms_of(r["bar_at"]) or -1
            if st in ("traded", "stopped"):
                self.traded_at[r["bot"]] = now
            if r.get("ok") and st in ("traded", "unchanged"):
                self.accepted[r["bot"]] = {} if r.get("stop") else r["targets"]
                self.accepted_at[r["bot"]] = max(at, self.accepted_at.get(r["bot"], -1))
            elif st == "stopped":
                self.accepted[r["bot"]] = {}
                self.accepted_at[r["bot"]] = max(at, self.accepted_at.get(r["bot"], -1))
                self.stopping[r["bot"]] = now + 240    # paused by the copy: no stop again until the plan says so
            elif r.get("stop") and st != "skipped":
                self.stopping.pop(r["bot"], None)     # failed on the copy's side: looked at again at the next check
            # a stop the copy skipped (its prices do not confirm it, or "too soon") keeps its time: looked at again
            # after STOP_RESEND_S, not every five seconds
            if st == "failed":
                self.error(now)
                self.cooldown[r["bot"]] = now + FAILED_COOLDOWN_S
                log.warning("live: bot %s at %s: the copy failed: %s", r["bot"], r["bar_at"], str(item.get("error") or "")[:200])
        return retry, statuses


# --------------------------------------------------------------------------- the copy (tokens, requests, settings)
def higher_stale(last_t: int | None, interval: str, now_ms: int, slack_ms: int = 5000) -> bool:
    """A longer timeframe's bars are asked again once a newer bar of it has closed (its last closed bar opened at
    ``last_t``: the next one closes at last_t + 2 intervals)."""
    return last_t is None or now_ms >= last_t + 2 * HIGHER_MS[interval] + slack_ms


def mark_row(bot: dict, prices: dict, at_ms: int, kind: str, decision: dict | None = None) -> tuple | None:
    """One bot_marks row (bot_id, at, kind, value, cash, prices, targets, reason, confidence) or None when the bot has
    no price here for a coin it holds (no value can be given)."""
    value = bot_value(bot.get("cash"), bot.get("positions") or {}, prices)
    if value is None:
        return None
    px = {s: prices[s] for s in bot["symbols"] if s in prices}
    targets = reason = conf = None
    if decision is not None:
        if decision.get("ok"):
            targets = json.dumps(decision.get("targets") or {}, separators=(",", ":"))
            reason = str(decision.get("reason") or "")[:600] or None
            conf = _f(decision.get("confidence"))
        else:
            reason = ("Hata: " + str(decision.get("error") or "bilinmeyen"))[:600]
    at = datetime.fromtimestamp(at_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
    return (bot["bot"], at, kind, round(value, 6), round(float(bot.get("cash") or 0.0), 6),
            json.dumps(px, separators=(",", ":")), targets, reason, conf)


class Copy:
    """The serving database (tokens, settings, heartbeat) and the copy's job doors. One connection, kept open and
    opened again after an error; used from threads, so behind a lock. One attempt per request: the daemon decides when
    to ask again (the daily job's ``_ask`` waits half a minute between tries, too slow for a bar)."""

    def __init__(self, settings: Settings, post=cloud._post, connect=mysql_sink.open_connection):
        self.settings, self.post, self.connect = settings, post, connect
        self.lock = threading.Lock()
        self.conn = None

    def _db(self, fn):
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.conn is None:
                        self.conn = self.connect(self.settings)
                    return fn(self.conn)
                except Exception:
                    with contextlib.suppress(Exception):
                        self.conn.close()
                    self.conn = None
                    if attempt == 2:
                        raise

    def close(self) -> None:
        with self.lock:
            if self.conn is not None:
                with contextlib.suppress(Exception):
                    self.conn.close()
                self.conn = None

    def setting(self, key: str) -> str | None:
        return self._db(lambda conn: cloud.setting(conn, key))

    def set_setting(self, key: str, value: str | None) -> None:
        self._db(lambda conn: cloud.set_setting(conn, key, value))

    def write_marks(self, rows: list[tuple]) -> None:
        def go(conn):
            with conn.cursor() as cur:
                if not getattr(self, "marks_ready", False):
                    cur.execute(MARKS_DDL)
                    self.marks_ready = True
                cur.executemany(f"INSERT IGNORE INTO {MARKS} (bot_id, at, kind, value_usdt, cash_usdt, prices, targets, reason,"
                                " confidence) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)
            conn.commit()
        if rows:
            self._db(go)

    def recall(self, bot_id: int, n: int = 400) -> list[dict]:
        """A Grok bot's last decisions (oldest first) as the trader keeps them."""
        def go(conn):
            with conn.cursor() as cur:
                cur.execute(f"SELECT at, targets, reason, confidence FROM {MARKS} WHERE bot_id = %s AND kind = 'ai'"
                            " AND targets IS NOT NULL ORDER BY at DESC LIMIT %s", (bot_id, n))
                return cur.fetchall()
        try:
            rows = self._db(go)
        except Exception as exc:
            if "1146" in str(exc) or "doesn't exist" in str(exc):     # no bot_marks yet: nothing decided before
                return []
            raise                                                      # the trader tries again at the next bar
        out = []
        for at, targets, reason, conf in reversed(rows or []):
            try:
                t = json.loads(targets) if isinstance(targets, (str, bytes)) else (targets or {})
            except ValueError:
                t = {}
            out.append({"bar_at": at.strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(at, "strftime") else str(at),
                        "targets": t, "reason": str(reason or "")[:200], "confidence": conf})
        return out

    def address(self) -> tuple[str | None, str | None]:
        target = os.environ.get("FINSENT_TARGET") or ("cloud" if self.settings.mysql_tls else "local")
        recorded = self.setting(cloud.URL_KEY)
        return host_follow.copy_address(target, os.environ.get("FINSENT_CLOUD_URL"), recorded)

    def ask(self, url: str, purpose: str, path: str, payload: dict, timeout: float) -> tuple[int, dict | None]:
        token, row = self._db(lambda conn: host_bots._mint(conn, purpose))
        headers = {"X-FinSent-Job": token, "User-Agent": host_follow.USER_AGENT, "Accept": "application/json"}
        status, body = 0, None
        try:
            status, body = self.post(f"{url}{path}", headers, payload, timeout)
        finally:
            if status != 200:                     # the copy removes the row it accepts; any other answer may leave it
                with contextlib.suppress(Exception):
                    self._db(lambda conn: self._burn(conn, purpose, row))
        return status, body

    @staticmethod
    def _burn(conn, purpose: str, row: str) -> None:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{cloud.SETTINGS}` WHERE k = %s AND v = %s", (f"{host_follow.TOKEN_KEY}:{purpose}", row))
        conn.commit()


# --------------------------------------------------------------------------- one sandboxed node process per code bot
class Worker:
    """``runner.js --serve`` for one bot: newline-delimited JSON requests in, one answer line each out."""

    def __init__(self, bot: int, command: list[str]):
        self.bot, self.command = bot, command
        self.proc: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.seq = 0
        self.deaths: collections.deque[float] = collections.deque(maxlen=WORKER_DEATHS)
        self.stderr_tail = ""
        self._err_task: asyncio.Task | None = None

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def _start(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *self.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"}, cwd="/", limit=4 * 1024 * 1024)
        self._err_task = asyncio.create_task(self._drain_stderr(self.proc))
        log.info("live: worker of bot %s started (pid %s)", self.bot, self.proc.pid)

    async def _drain_stderr(self, proc) -> None:
        with contextlib.suppress(Exception):
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    return
                self.stderr_tail = (self.stderr_tail + chunk.decode(errors="replace"))[-500:]

    async def _kill(self, why: str) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), 5)
        self.deaths.append(time.monotonic())
        log.warning("live: worker of bot %s ended (%s)%s", self.bot, why,
                    f": {self.stderr_tail[-200:].strip()}" if self.stderr_tail.strip() else "")
        self.stderr_tail = ""

    def resting(self) -> bool:
        """After WORKER_DEATHS deaths within WORKER_DEATH_WINDOW_S the worker rests a minute before it starts again."""
        if len(self.deaths) < WORKER_DEATHS:
            return False
        now = time.monotonic()
        return now - self.deaths[0] < WORKER_DEATH_WINDOW_S and now - self.deaths[-1] < WORKER_REST_S

    async def ask(self, request: dict, timeout: float) -> dict:
        async with self.lock:
            if not self.alive:
                if self.proc is not None:
                    await self._kill("it had exited")
                if self.resting():
                    return {"ok": False, "error": "strateji süreci üst üste çöktü; bir dakika sonra yeniden denenecek"}
                try:
                    await self._start()
                except OSError as exc:
                    return {"ok": False, "error": f"the sandbox could not start: {exc}"[:200]}
            self.seq += 1
            request = dict(request, id=self.seq)
            try:
                self.proc.stdin.write((json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
                await self.proc.stdin.drain()
                line = await asyncio.wait_for(self.proc.stdout.readline(), timeout)
            except asyncio.TimeoutError:
                await self._kill("no answer in time")
                return {"ok": False, "error": f"strateji {timeout:.0f} saniyede yanıt vermedi"}
            except (OSError, ValueError, asyncio.LimitOverrunError) as exc:
                await self._kill(type(exc).__name__)
                return {"ok": False, "error": "the sandbox ended"}
            if not line:
                await self._kill("it exited")
                return {"ok": False, "error": "the sandbox ended"}
            try:
                out = json.loads(line)
            except ValueError:
                await self._kill("its answer was not JSON")
                return {"ok": False, "error": "the strategy's answer was not JSON"}
            if not isinstance(out, dict) or out.get("id") != self.seq:
                await self._kill("its answer was out of order")
                return {"ok": False, "error": "the sandbox answered out of order"}
            return out

    async def close(self) -> None:
        async with self.lock:
            proc, self.proc = self.proc, None
            if proc is None or proc.returncode is not None:
                return
            with contextlib.suppress(Exception):
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), 5)


# --------------------------------------------------------------------------- REST klines
def fetch_klines(network: str, symbol: str, interval: str, limit: int, get=None) -> list:
    """One REST klines request (public market data). Raises on a refusal (429/418: Binance asks to slow down)."""
    import requests

    get = get or requests.get
    r = get(NETWORKS[network]["rest"], params={"symbol": symbol, "interval": interval, "limit": max(1, min(1000, limit))},
            headers={"User-Agent": USER_AGENT}, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"klines {symbol} {interval}: HTTP {r.status_code}")
    return r.json()


def fill_plan(last, interval: str, now_ms: int) -> int:
    """How many bars to ask REST for after ``last`` (the open time of the last bar held, or a buffer): a warm-up when
    there is none, what a gap missed, 0 when nothing. The stream's _fill passes the open times as they were when the
    connection opened, NOT the buffer's: a bar the stream delivers before the fill reaches its coin must not make the
    fill believe the warm-up or the gap is done."""
    last_t = last.last_t if isinstance(last, BarBuffer) else last
    if last_t is None:
        return WARM_BARS
    iv = INTERVALS[interval] * 1000
    gap = (now_ms - last_t) // iv - 1              # closed bars after the last one held
    return 0 if gap < 1 else min(MAX_BARS, gap + 2)


# --------------------------------------------------------------------------- the daemon
class Daemon:
    def __init__(self, settings: Settings, copy: Copy | None = None, command: list[str] | None = None,
                 why_no_sandbox: str | None = None, trader=None, fetch=fetch_klines, connect_ws=None,
                 data_dir: Path | None = None, clock=time.time):
        self.settings = settings
        self.copy = copy or Copy(settings)
        self.command, self.why_no_sandbox = command, why_no_sandbox
        self.trader = trader
        self.fetch = fetch
        self.connect_ws = connect_ws
        self.clock = clock
        self.data_dir = data_dir or Path(os.environ.get("FINSENT_DATA_DIR") or Path.home() / "finsent-data")
        self.core = Core()
        self.workers: dict[int, Worker] = {}
        self.conns: dict[tuple[str, tuple[str, ...]], asyncio.Task] = {}
        self.retiring: set[asyncio.Task] = set()            # replaced connections, kept until the new ones speak
        self.filling: set[tuple] = set()                    # buffers a connection's warm-up is working through
        self.fill_tries: dict[tuple, int] = {}
        self.fill_next: dict[tuple, float] = {}
        self.refill_task: asyncio.Task | None = None
        self.worker_slots: set[int] = set()                 # the code bots that may have a worker (MAX_WORKERS)
        self.running: set[int] = set()
        self.tasks: set[asyncio.Task] = set()
        self.url: str | None = None
        self.off = False
        self.stop = asyncio.Event()
        self.wake = asyncio.Event()
        self.send_attempt = 0
        self.sent_last = 0
        self.streams = 0
        self.exit_reason = ""
        self.higher: dict[tuple, tuple] = {}     # (network, coin, interval) -> (last closed open time, series, source network)
        self.marked: dict[int, int] = {}                    # bot -> the quarter hour of its last value mark (ms)

    # ----- plan
    def apply(self, bots: dict[int, dict], at: float | None = None) -> dict:
        diff = self.core.apply_plan(bots, at)
        # the lowest bot numbers keep their workers: a new bot (a higher number) never takes an older one's place
        self.worker_slots = set(sorted(b for b, v in bots.items() if v["mode"] == "live")[:MAX_WORKERS])
        for bot_id in [b for b in self.workers if b not in self.worker_slots]:
            self._spawn(self.workers.pop(bot_id).close())
        if self.trader is not None:
            self.trader.forget(set(bots))
        desired = {(net, chunk) for net, names in diff["streams"].items() for chunk in stream_chunks(names)}
        for key in [k for k, t in self.conns.items() if t.done()]:
            # a stream task that ended (an error its loop did not catch): started again below
            task = self.conns.pop(key)
            if not task.cancelled() and task.exception() is not None:
                log.warning("live: stream %s ended: %r; started again", key[0], task.exception())
        old = [self.conns.pop(k) for k in [k for k in self.conns if k not in desired]]
        ready = []
        for key in desired - set(self.conns):
            ev = asyncio.Event()
            ready.append(ev)
            self.conns[key] = asyncio.create_task(self._stream(*key, ready=ev))
        if old:
            # Connect first, disconnect second: one person's new bot changes the chunk of every stream after it, and a
            # closed kline is sent once. Until the new connections have spoken, the old ones keep feeding the bars
            # (both deliver some for a moment: a bar twice is the same bar).
            if ready:
                self.retiring.update(old)
                task = self._spawn(self._retire(old, ready))
                task.add_done_callback(lambda _t, old=old: self.retiring.difference_update(old))
            else:
                for task in old:
                    task.cancel()
        self.streams = sum(len(n) for n in diff["streams"].values())
        if diff["start"] or diff["stop"] or diff["add_keys"] or diff["drop_keys"]:
            log.info("live: plan: %d bots (%d code, %d ai), %d streams; workers +%s -%s", len(bots),
                     sum(b["mode"] == "live" for b in bots.values()), sum(b["mode"] == "ai" for b in bots.values()),
                     self.streams, diff["start"], diff["stop"])
        return diff

    async def _retire(self, old: list[asyncio.Task], ready: list[asyncio.Event]) -> None:
        try:
            await asyncio.wait_for(asyncio.gather(*(ev.wait() for ev in ready)), RETIRE_WAIT_S)
        except asyncio.TimeoutError:
            pass
        finally:
            for task in old:
                task.cancel()

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def plan_once(self) -> None:
        if (self.data_dir / OFF_FILE).exists():
            self.exit_reason = f"{OFF_FILE} exists"
            self.stop.set()
            return
        off = (await asyncio.to_thread(self.copy.setting, OFF_KEY) or "").strip() == "1"
        if off != self.off:
            log.info("live: the kill switch is %s", "on: idle" if off else "off: running")
        self.off = off
        if off:
            self.apply({})
            return
        self.url, why = await asyncio.to_thread(self.copy.address)
        if self.url is None:
            log.info("live: %s", why)
            self.apply({})
            return
        if not self.core.door_open(self.clock()):
            return                                         # refused a while ago: the bots of the last plan go on
        asked = self.clock()
        status, plan = await asyncio.to_thread(self.copy.ask, self.url, PLAN_PURPOSE, PLAN_PATH, {}, PLAN_TIMEOUT_S)
        if status != 200 or not isinstance(plan, dict) or not isinstance(plan.get("bots"), list):
            if status in REFUSED:
                wait = self.core.refused(self.clock())
                log.error("live: plan: %s (HTTP %s): no request to the copy for %.0f minutes",
                          host_bots._explain(status, plan, PLAN_PATH), status, wait / 60)
                return
            if status not in TRANSIENT:
                self.core.error(self.clock())
            log.info("live: plan: %s", host_bots._explain(status, plan, PLAN_PATH))
            return
        self.core.refusals = 0
        skew = ms_of(plan.get("server_time"))
        if skew is not None and abs(skew / 1000 - self.clock()) > 30:
            log.warning("live: this machine's clock is %.0f s off the copy's", self.clock() - skew / 1000)
        self.apply(clean_plan(plan), asked)

    async def heartbeat(self, **extra) -> None:
        workers = sum(w.alive for w in self.workers.values())
        now = self.clock()
        door = None if self.core.door_open(now) else f"the copy refused the job token; asked again at {iso(int(self.core.door_closed_until * 1000))}"
        value = heartbeat_value(datetime.now(timezone.utc), len(self.core.bots), self.streams, workers,
                                self.core.errors_last_hour(now), off=True if self.off else None, refused=door, **extra)
        await asyncio.to_thread(self.copy.set_setting, HEARTBEAT_KEY, value)

    async def _plan_loop(self) -> None:
        while not self.stop.is_set():
            try:
                await self.plan_once()
            except Exception as exc:  # noqa: BLE001 - the database or the copy away for a while: try again next minute
                self.core.error(self.clock())
                log.warning("live: plan step failed: %s: %s", type(exc).__name__, str(exc)[:200])
            if self.stop.is_set():
                break
            try:
                await self.heartbeat()
            except Exception as exc:  # noqa: BLE001
                log.warning("live: heartbeat not written: %s", type(exc).__name__)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stop.wait(), PLAN_EVERY_S)

    # ----- streams
    def on_message(self, network: str, raw) -> None:
        k = parse_kline(raw)
        if k is None:
            return
        sym, interval, bar, closed = k
        for bot_id, t in self.core.on_kline(network, sym, interval, bar, closed, self.clock()):
            self.launch(bot_id, t)

    async def _fill(self, network: str, names, snapshot: dict) -> None:
        """A connection's warm-up, or what its reconnect missed, from REST, coin by coin. ``snapshot``: each buffer's
        last open time when the connection opened (see fill_plan); whatever is left with a hole is the refill's."""
        keys = [(network, n.split("@kline_")[0].upper(), n.split("@kline_")[1]) for n in names]
        self.filling.update(keys)
        try:
            now_ms = int(self.clock() * 1000)
            for name, key in zip(names, keys):
                if key not in self.core.buffers:
                    continue
                limit = fill_plan(snapshot.get(name), key[2], now_ms)
                if limit:
                    await self._fetch_into(key, limit)
                    await asyncio.sleep(0.1)       # polite: a warm-up of many coins is spread a little
                elif needs_fill(self.core.buffers[key], key[2])[0]:
                    self.core.need_fill.add(key)
                self.filling.discard(key)
        finally:
            self.filling.difference_update(keys)

    async def _fetch_into(self, key: tuple, limit: int) -> bool:
        """REST bars into one buffer; the bots it completes are evaluated. False when the request failed (the buffer
        is then marked for the refill, which asks again with a backoff)."""
        network, sym, interval = key
        try:
            rows = await asyncio.to_thread(self.fetch, network, sym, interval, limit)
        except Exception as exc:  # noqa: BLE001 - asked again by the refill
            self.core.error(self.clock())
            self.core.need_fill.add(key)
            log.warning("live: klines %s %s %s: %s", network, sym, interval, str(exc)[:150])
            return False
        buf = self.core.buffers.get(key)
        if buf is None:                                # dropped from the plan meanwhile
            return True
        before = buf.last_t
        buf.merge(parse_rest(rows, int(self.clock() * 1000)))
        if needs_fill(buf, interval)[0]:
            self.core.need_fill.add(key)
        else:
            self.core.need_fill.discard(key)
            self.fill_tries.pop(key, None)
        now = self.clock()
        # A bar the stream missed and REST brought is evaluated (after a reconnect). A warm-up's newest bar is not:
        # it may have closed most of an interval ago, and the bot acts on the next close, as when it was made.
        ready = self.core.ready_for(network, interval, sym, buf.last_t, now) if before is not None and buf.last_t > before else []
        # a bar the stream brought while this buffer was too short, which waited for these bars
        ready += self.core.fed(network, interval, sym)
        for bot_id, t in ready:
            self.launch(bot_id, t)
        return True

    def maybe_refill(self, now: float) -> None:
        """Buffers marked as holey or short (a closed bar missed, a warm-up that failed or was cut by a dropped
        connection) are filled again, one at a time, each with its own backoff."""
        if self.refill_task is not None and not self.refill_task.done():
            return
        due = sorted(k for k in self.core.need_fill if k not in self.filling and self.fill_next.get(k, 0.0) <= now)
        if due:
            self.refill_task = self._spawn(self._refill(due))

    async def _refill(self, keys: list[tuple]) -> None:
        for key in keys:
            buf = self.core.buffers.get(key)
            if buf is None:
                self.core.need_fill.discard(key)
                continue
            need, since = needs_fill(buf, key[2])
            if not need:
                self.core.need_fill.discard(key)
                self.fill_tries.pop(key, None)
                continue
            tries = self.fill_tries.get(key, 0) + 1
            self.fill_tries[key] = tries
            ok = await self._fetch_into(key, fill_plan(since, key[2], int(self.clock() * 1000)))
            if ok and key in self.core.need_fill and tries >= FILL_TRIES:
                # Binance answered and the hole is still there: the exchange has no such bars (a maintenance, a new
                # coin). Asked once an hour from now on, not every few minutes for as long as the hole is in sight.
                self.fill_next[key] = self.clock() + FILL_QUIET_S
                log.info("live: %s %s %s keeps a hole Binance cannot fill; asked again in an hour", *key)
            else:
                self.fill_next[key] = self.clock() + backoff(tries, cap=300.0)
            await asyncio.sleep(0.1)

    async def _stream(self, network: str, names: tuple[str, ...], ready: asyncio.Event | None = None) -> None:
        attempt = 0
        while not self.stop.is_set():
            try:
                connect = self.connect_ws
                if connect is None:
                    from websockets.asyncio.client import connect
                async with connect(stream_url(network, names), open_timeout=20, ping_interval=20, ping_timeout=20,
                                   close_timeout=5, max_size=2 ** 20, user_agent_header=USER_AGENT) as ws:
                    # The warm-up (or what the reconnect missed) comes from REST while the stream is read: a long
                    # warm-up must not leave the socket unread (the server drops a consumer that falls behind). What
                    # to ask for is decided from the buffers as they are NOW, before the first message is read.
                    snapshot = {}
                    for name in names:
                        sym, interval = name.split("@kline_")
                        buf = self.core.buffers.get((network, sym.upper(), interval))
                        snapshot[name] = buf.last_t if buf is not None else None
                    filler = asyncio.create_task(self._fill(network, names, snapshot))
                    try:
                        attempt = 0
                        while not self.stop.is_set():
                            raw = await asyncio.wait_for(ws.recv(), SILENCE_S)
                            self.on_message(network, raw)
                            if ready is not None and not ready.is_set():
                                ready.set()        # the connection it replaces may go now
                    finally:
                        filler.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - closed by Binance (24 h), a network error, silence: reconnect
                attempt += 1
                log.info("live: stream %s (%d streams) closed: %s: %s", network, len(names), type(exc).__name__, str(exc)[:120])
                if attempt > 2:
                    self.core.error(self.clock())
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stop.wait(), backoff(max(1, attempt)))

    # ----- evaluation
    def launch(self, bot_id: int, t: int) -> None:
        if bot_id in self.running:                 # the previous bar is still being evaluated: this one is skipped
            self.core.begin(bot_id, t)
            return
        if not self.core.has_data(bot_id):         # too few bars yet: the fill evaluates this bar when they come
            self.core.starved[bot_id] = max(t, self.core.starved.get(bot_id, t))
            return
        if not self.core.begin(bot_id, t):
            return
        self.running.add(bot_id)
        self._spawn(self._evaluate(bot_id, t))

    async def _evaluate(self, bot_id: int, t: int) -> None:
        try:
            bot = self.core.bots.get(bot_id)
            if bot is None:
                return
            if bot["mode"] == "live":
                out = await self._run_code(bot)
            else:
                out = await self._run_ai(bot, t)
            if out is not None and bot_id in self.core.bots and self.core.decided(bot_id, t, out, self.clock()):
                self.wake.set()
        except Exception as exc:  # noqa: BLE001 - one bot's failure never stops the others
            self.core.error(self.clock())
            log.exception("live: bot %s: evaluation failed: %s", bot_id, exc)
        finally:
            self.running.discard(bot_id)

    async def _run_code(self, bot: dict) -> dict | None:
        if self.command is None:
            return {"ok": False, "error": "korumalı alan kurulamıyor; kod stratejisi çalıştırılmıyor: " + str(self.why_no_sandbox or "")[:150]}
        data = self.core.request_data(bot["bot"])
        if data is None:
            return None
        worker = self.workers.get(bot["bot"])
        if worker is None:
            if bot["bot"] not in self.worker_slots:
                return {"ok": False, "error": f"Sunucudaki canlı kod botu sınırı dolu (aynı anda en çok {MAX_WORKERS}); bu bot şimdilik çalışmıyor."}
            worker = self.workers[bot["bot"]] = Worker(bot["bot"], self.command)
        ms = timeout_ms(bot["interval"])
        out = await worker.ask({"code": bot["code"], "params": bot["params"], "config": bot["config"], "data": data,
                                "timeoutMs": ms}, ms / 1000 + 3)
        return answer_of(out, bot)

    async def _run_ai(self, bot: dict, t: int) -> dict | None:
        if self.trader is None:
            return {"ok": False, "error": "Grok bu sunucuda kullanılamıyor"}
        if self.trader.is_busy(bot["bot"]):
            return None
        data = self.core.request_data(bot["bot"], AI_WINDOW)
        if data is None:
            return None
        context = await self._higher_context(bot)
        prices = self.core.bot_prices(bot)
        out = await asyncio.to_thread(self.trader.decide, bot, data, iso(t), prices, datetime.now(timezone.utc), context)
        if out is not None:
            # when the prices were read and Grok decided; a bar the gate kept from Grok is marked as 'gate'
            row = mark_row(bot, prices, int(self.clock() * 1000), "gate" if out.get("gated") else "ai", out)
            if row is not None:
                await self._write_marks([row])
        return out

    async def _higher_context(self, bot: dict) -> dict:
        """{coin: {"1h": series, "4h": series, "1d": series}} for the timeframes longer than the bot's, from REST klines
        kept here and asked again only when a newer bar of them has closed. They are read from the REAL market whatever
        the bot's network: the testnet is reset now and then (on 2026-12-16 it had 15 daily bars, no 200-day average)
        while its prices follow the real ones; a coin the real market does not list is read from the bot's network. A
        failed request keeps the older bars (or none: the model then sees the bot's own interval only)."""
        from . import ai_trader

        out: dict = {}
        now_ms = int(self.clock() * 1000)
        for sym in bot["symbols"]:
            for iv in ai_trader.higher_for(bot["interval"]):
                key = (bot["network"], sym, iv)
                last_t, series, source = self.higher.get(key, (None, None, None))
                if higher_stale(last_t, iv, now_ms):
                    for net in dict.fromkeys(("live", bot["network"])):
                        try:
                            rows = await asyncio.to_thread(self.fetch, net, sym, iv, ai_trader.HIGHER_BARS + 1)
                            bars = parse_rest(rows, now_ms)
                        except Exception as exc:  # noqa: BLE001 - 400 (not listed), 429, a timeout: the next source
                            log.info("live: %s %s %s klines not read: %s", net, sym, iv, str(exc)[:120])
                            continue
                        if bars:
                            buf = BarBuffer(ai_trader.HIGHER_BARS)
                            buf.merge(bars)
                            last_t, series, source = buf.last_t, buf.series(ai_trader.HIGHER_BARS), net
                            self.higher[key] = (last_t, series, source)
                            break
                if series:
                    out.setdefault(sym, {})[iv] = series
                    out[sym].setdefault("sources", {})[iv] = source     # which market each timeframe was read from
        keep = {(b["network"], s, iv) for b in self.core.bots.values() if b["mode"] == "ai"
                for s in b["symbols"] for iv in ai_trader.higher_for(b["interval"])}
        for key in [k for k in self.higher if k not in keep]:
            del self.higher[key]
        return out

    async def _write_marks(self, rows: list[tuple]) -> None:
        try:
            await asyncio.to_thread(self.copy.write_marks, rows)
        except Exception as exc:  # noqa: BLE001 - a lost mark loses a point of the chart, nothing else
            log.info("live: marks not written: %s", str(exc)[:150])

    def due_marks(self, now: float) -> list[tuple]:
        """The value marks of this quarter hour not yet written (one per bot)."""
        q = int(now // MARK_EVERY_S * MARK_EVERY_S * 1000)
        rows = []
        for bot_id, bot in self.core.bots.items():
            if self.marked.get(bot_id) == q:
                continue
            row = mark_row(bot, self.core.bot_prices(bot), q, "mark")
            if row is not None:
                self.marked[bot_id] = q
                rows.append(row)
        for bot_id in [b for b in self.marked if b not in self.core.bots]:
            del self.marked[bot_id]
        return rows

    async def _timer_loop(self) -> None:
        last_stop_check = 0.0
        while not self.stop.is_set():
            now = self.clock()
            for bot_id, t in self.core.due(now):
                self.launch(bot_id, t)
            self.maybe_refill(now)
            if now - last_stop_check >= STOP_CHECK_S:
                last_stop_check = now
                if self.core.check_stops(now):
                    self.wake.set()
                marks = self.due_marks(now)
                if marks:
                    self._spawn(self._write_marks(marks))
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stop.wait(), 0.5)

    # ----- sending
    async def send_once(self) -> float | None:
        self.sent_last = 0
        if not self.core.pending or not self.url:
            return None
        if not self.core.door_open(self.clock()):
            return min(60.0, max(1.0, self.core.door_closed_until - self.clock()))
        sent = self.core.take(self.clock())
        self.sent_last = len(sent)
        if not sent:
            return None
        try:
            status, body = await asyncio.to_thread(self.copy.ask, self.url, RUN_PURPOSE, RUN_PATH, {"results": sent}, RUN_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - the database (token) away: kept and asked again
            log.warning("live: run request not made: %s: %s", type(exc).__name__, str(exc)[:150])
            status, body = 0, None
        self.send_attempt = self.send_attempt + 1 if status in TRANSIENT else 0
        delay, statuses = self.core.answered(sent, status, body, self.clock(), max(1, self.send_attempt))
        if status not in TRANSIENT and status != 200:
            log.warning("live: run: %s", host_bots._explain(status, body, RUN_PATH))
        for r in sent:
            st = statuses.get(r["bot"])
            if st:
                log.info("live: bot %s at %s -> %s%s", r["bot"], r["bar_at"], st, " (stop-loss)" if r.get("stop") else "")
                if self.trader is not None:
                    self.trader.note(r["bot"], r["bar_at"], st)
        return delay

    async def _send_loop(self) -> None:
        while not self.stop.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.wake.wait(), 1.0)
            self.wake.clear()
            delay = await self.send_once()
            if delay:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.stop.wait(), delay)
            elif self.sent_last and self.core.pending:     # more than one request's worth, or new results came meanwhile
                self.wake.set()                            # (a bot in its cool-down alone waits for the 1 s tick)

    # ----- the whole
    async def run(self) -> dict:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, self._signalled, sig)
        started = time.monotonic()
        loops = [asyncio.create_task(c) for c in (self._plan_loop(), self._timer_loop(), self._send_loop())]
        stopped = asyncio.create_task(self.stop.wait())
        failed = None
        try:
            # A loop that ends by itself (an error none of its steps caught) would leave the daemon half alive: no stop
            # checks, or no trades, while the plan loop's heartbeat still says "running". It exits instead, non-zero,
            # and cron starts it again within the minute.
            done, _ = await asyncio.wait(loops + [stopped], return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task is not stopped and not self.stop.is_set():
                    exc = None if task.cancelled() else task.exception()
                    failed = f"a loop ended: {type(exc).__name__}: {str(exc)[:200]}" if exc else "a loop ended"
                    log.error("live: %s; stopping", failed, exc_info=exc)
                    self.exit_reason = failed
                    self.stop.set()
        finally:
            stopped.cancel()
            for task in loops + list(self.conns.values()) + list(self.retiring):
                task.cancel()
            await asyncio.gather(*loops, *self.conns.values(), *self.retiring, return_exceptions=True)
            self.conns.clear()
            if self.tasks:                        # evaluations under way: a few seconds to end
                await asyncio.wait(list(self.tasks), timeout=5)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.send_once(), 20)
            await asyncio.gather(*(w.close() for w in self.workers.values()), return_exceptions=True)
            self.workers.clear()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.heartbeat(stopped=True), 15)
            self.copy.close()
        out = {"ok": failed is None, "stopped": self.exit_reason or "signal", "hours": round((time.monotonic() - started) / 3600, 2)}
        if failed:
            out["error"] = failed
        return out

    def _signalled(self, sig) -> None:
        self.exit_reason = signal.Signals(sig).name
        log.info("live: %s: stopping", self.exit_reason)
        self.stop.set()


# --------------------------------------------------------------------------- the command
def setup_logging(path: str | None) -> None:
    """A size-capped log of its own when the wrapper names one (FINSENT_LIVE_LOG): a daemon's log would otherwise grow
    for weeks, and the wrapper only rotates its logs when a job starts."""
    if not path:
        return
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=LOG_BYTES, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    for noisy in ("websockets", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def single(data_dir: Path):
    """The daemon's own lock (besides the wrapper's): an open file with an exclusive flock, or None when held."""
    (data_dir / "locks").mkdir(parents=True, exist_ok=True)
    f = open(data_dir / "locks" / "bots-live.daemon.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def make_trader(settings: Settings, data_dir: Path):
    from . import ai_trader

    (data_dir / "status").mkdir(parents=True, exist_ok=True)
    counter = ai_trader.CallCounter(data_dir / "status" / "ai-bot-calls.json", ai_trader.daily_cap())
    # FINSENT_AI_BOT_GATES: the quiet-bar gates ({bot id: gate}, ai_trader.GateConfig); no file, no gate
    gates = ai_trader.GateConfig(Path(os.environ.get("FINSENT_AI_BOT_GATES") or data_dir / "status" / "ai-bot-gates.json"))
    return ai_trader.AiTrader(settings, counter=counter, gates=gates)


def wire_recall(trader, copy: "Copy") -> None:
    """The trader reads a bot's past decisions from bot_marks after a restart."""
    if trader is not None and getattr(trader, "recall", "absent") is None:
        trader.recall = copy.recall


def once_plan(settings: Settings, copy: Copy | None = None) -> dict:
    """``finsent bots-live --once-plan``: ask for the plan once and say what would run (counts only; nothing trades)."""
    copy = copy or Copy(settings)
    try:
        url, why = copy.address()
        if url is None:
            return {"ok": True, "skipped": why}
        status, plan = copy.ask(url, PLAN_PURPOSE, PLAN_PATH, {}, PLAN_TIMEOUT_S)
        if status != 200 or not isinstance(plan, dict) or not isinstance(plan.get("bots"), list):
            return {"ok": False, "error": host_bots._explain(status, plan, PLAN_PATH)}
        bots = clean_plan(plan)
        diff = plan_diff({}, bots)
        cmd, why_not = worker_sandbox(*host_bots.sandbox())
        return {"ok": True, "server_time": plan.get("server_time"), "bots_in_plan": len(plan["bots"]), "bots": len(bots),
                "code": sum(b["mode"] == "live" for b in bots.values()), "ai": sum(b["mode"] == "ai" for b in bots.values()),
                "networks": sorted({b["network"] for b in bots.values()}),
                "streams": sum(len(n) for n in diff["streams"].values()), "sandbox": cmd is not None,
                **({"sandbox_missing": why_not} if cmd is None else {}),
                "grok": bool(os.environ.get("XAI_API_KEY")), "off": (copy.setting(OFF_KEY) or "").strip() == "1"}
    finally:
        copy.close()


def run(settings: Settings, plan_only: bool = False) -> dict:
    if plan_only:
        return once_plan(settings)
    data_dir = Path(os.environ.get("FINSENT_DATA_DIR") or Path.home() / "finsent-data")
    if (data_dir / OFF_FILE).exists():
        return {"ok": True, "skipped": f"{data_dir / OFF_FILE} exists"}
    lock = single(data_dir)
    if lock is None:
        return {"ok": True, "skipped": "already running"}
    try:
        try:
            from websockets.asyncio.client import connect  # noqa: F401 - the new asyncio client came with websockets 13
        except ImportError:
            return {"ok": False, "error": "the websockets package is missing or older than 13: pip install -U 'websockets>=14'"}
        command, why = worker_sandbox(*host_bots.sandbox())
        if command is None:
            log.warning("live: no sandbox (%s): code bots will not run", why)
        daemon = Daemon(settings, command=command, why_no_sandbox=why, trader=make_trader(settings, data_dir), data_dir=data_dir)
        wire_recall(daemon.trader, daemon.copy)
        log.info("live: started (%s, sandbox: %s)", VERSION, "yes" if command else "no")
        return asyncio.run(daemon.run())
    finally:
        lock.close()
