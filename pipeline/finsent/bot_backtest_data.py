"""Real Binance spot history for the bot backtest (bot_backtest.py): 15-minute klines of a few coins, cached.

Months that have ended come from Binance's public archive (data.binance.vision, one zip per coin and month); the
current month from the public market API (data-api.binance.vision, 1000 bars a request). Both are public market data:
no key, a generic User-Agent. Each coin is kept as one ``<SYM>-15m.npz`` (open time in ms, open, high, low, close,
volume) under the cache folder (default ~/finsent-dev/data/bt), and the zips under ``raw/`` so a second run reads
nothing from the network. The archive's spot files give open times in microseconds from 2025 on; they are read as ms.
"""
from __future__ import annotations

import csv
import io
import logging
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

ARCHIVE = "https://data.binance.vision/data/spot/monthly/klines/{sym}/{iv}/{sym}-{iv}-{ym}.zip"
REST = "https://data-api.binance.vision/api/v3/klines"
USER_AGENT = "finsent/1.0"
CACHE = Path.home() / "finsent-dev" / "data" / "bt"
IV_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def months(start: str, end: str) -> list[str]:
    """'2019-05'..'2026-11' inclusive as YYYY-MM strings."""
    y, m = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def parse_rows(rows) -> np.ndarray:
    """Kline rows ([open time, o, h, l, c, v, ...]) as an (n, 6) float array, open time in ms (µs read as ms)."""
    out = []
    for r in rows:
        if not r or not str(r[0]).strip().lstrip("-").isdigit():     # a header line
            continue
        t = int(r[0])
        if t > 10**14:                                                # microseconds (the archive from 2025 on)
            t //= 1000
        out.append((t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
    return np.array(out, dtype=float).reshape(-1, 6)


def _get(url: str, params: dict | None = None, tries: int = 4):
    import requests

    delay = 2.0
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
        except requests.RequestException as exc:
            if i == tries - 1:
                raise
            log.info("bt: %s: %s; again in %.0fs", url, exc, delay)
        else:
            if r.status_code in (200, 404):
                return r
            if i == tries - 1:
                r.raise_for_status()
        time.sleep(delay)
        delay *= 2
    raise RuntimeError("unreachable")


def month_bars(sym: str, ym: str, iv: str = "15m", cache: Path = CACHE) -> np.ndarray:
    """One archived month (empty when the coin was not listed yet)."""
    raw = cache / "raw" / f"{sym}-{iv}-{ym}.zip"
    if not raw.exists():
        r = _get(ARCHIVE.format(sym=sym, iv=iv, ym=ym))
        if r.status_code == 404:
            return np.zeros((0, 6))
        raw.parent.mkdir(parents=True, exist_ok=True)
        tmp = raw.with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(raw)
    with zipfile.ZipFile(raw) as z:
        text = z.read(z.namelist()[0]).decode("utf-8")
    return parse_rows(csv.reader(io.StringIO(text)))


def recent_bars(sym: str, since_ms: int, now_ms: int, iv: str = "15m") -> np.ndarray:
    """The closed bars from ``since_ms`` on, from the market API."""
    out, start = [], since_ms
    step = IV_MS[iv]
    while start + step <= now_ms:
        r = _get(REST, {"symbol": sym, "interval": iv, "startTime": start, "limit": 1000})
        rows = r.json() if r.status_code == 200 else []
        a = parse_rows(rows)
        a = a[a[:, 0] + step <= now_ms]                               # only closed bars
        if not len(a):
            break
        out.append(a)
        start = int(a[-1, 0]) + step
        if len(rows) < 1000:
            break
    return np.concatenate(out) if out else np.zeros((0, 6))


def load(sym: str, start: str = "2019-05", iv: str = "15m", cache: Path = CACHE, now: datetime | None = None,
         refresh: bool = False) -> np.ndarray:
    """Every closed bar of ``sym`` from ``start`` to now, sorted, de-duplicated: (n, 6) [t_ms, o, h, l, c, v].
    The cached file is used as it is unless ``refresh`` (a backtest wants a fixed history, not a moving one)."""
    now = now or datetime.now(timezone.utc)
    path = cache / f"{sym}-{iv}.npz"
    if path.exists() and not refresh:
        return np.load(path)["bars"]
    this_month = now.strftime("%Y-%m")
    last_full = months("2000-01", this_month)[-2]
    parts = [month_bars(sym, ym, iv, cache) for ym in months(start, last_full)]
    have = [p for p in parts if len(p)]
    tail_from = int(have[-1][-1, 0]) + IV_MS[iv] if have else int(
        datetime.strptime(start, "%Y-%m").replace(tzinfo=timezone.utc).timestamp() * 1000)
    parts.append(recent_bars(sym, tail_from, int(now.timestamp() * 1000), iv))
    a = np.concatenate([p for p in parts if len(p)])
    a = a[np.argsort(a[:, 0], kind="stable")]
    a = a[np.concatenate([[True], np.diff(a[:, 0]) > 0])]
    cache.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, bars=a)
    return a
