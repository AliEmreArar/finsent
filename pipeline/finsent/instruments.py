"""Precious metals, FX and the BIST 100 index as chartable "instruments" (Yahoo Finance daily).

They live in the serving table ``market_daily`` with ``source = 'instrument'``, so every chart,
agent tool and pair comparison works on them, while equity-only views (screens, breadth,
movers) leave them out. Gram prices in TL are derived: ounce price x USD/TRY / 31.1035.

The bars are asked for directly (``world.Http``: this project's own User-Agent, request starts
spaced out, HTTP 418 / 429 stops the run), one request an instrument for its whole history; the
``yfinance`` package, which presents itself as a browser, is not used. Only finished sessions are
written: gold trades 23 hours a day and the dollar around the clock on weekdays, so "today" is
there once its session has closed (the latest price in between is ``finsent live-prices``).
Indicators are computed on the whole history; the serving table gets the days it does not have
and a short tail again, a new instrument its whole history.

    python -m finsent.instruments            # or: finsent daily-prices --market instrument
    python -m finsent.instruments --full     # write every row again
"""
from __future__ import annotations

import argparse
import logging
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import mysql_sink, world
from .config import Settings, get_settings
from .market import compute_indicators

log = logging.getLogger(__name__)
OZ_TO_GRAM = 31.1034768
FIRST_DAY = date(1990, 1, 1)     # before the first bar of any of them
TAIL_DAYS = 10                   # days before an instrument's newest stored bar that are written again (late corrections)

INSTRUMENTS = {
    "XAUUSD": {"yahoo": "GC=F", "name": "Ons altın (USD)"},
    "XAGUSD": {"yahoo": "SI=F", "name": "Ons gümüş (USD)"},
    "XPTUSD": {"yahoo": "PL=F", "name": "Platin ons (USD)"},
    "XPDUSD": {"yahoo": "PA=F", "name": "Paladyum ons (USD)"},
    "USDTRY": {"yahoo": "USDTRY=X", "name": "Dolar / TL"},
    "EURTRY": {"yahoo": "EURTRY=X", "name": "Euro / TL"},
    "XU100": {"yahoo": "XU100.IS", "name": "BIST 100 endeksi"},
    "ALTIN": {"derived": ("XAUUSD", "USDTRY"), "name": "Gram altın (TL)"},
    "GUMUS": {"derived": ("XAGUSD", "USDTRY"), "name": "Gram gümüş (TL)"},
    "PLATIN": {"derived": ("XPTUSD", "USDTRY"), "name": "Gram platin (TL)"},
    "PALADYUM": {"derived": ("XPDUSD", "USDTRY"), "name": "Gram paladyum (TL)"},
}
# Instruments quoted in USD: a TL / USD toggle does not apply to them as-is
USD_QUOTED = {"XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD"}


def _download(http: world.Http | None = None, now: datetime | None = None) -> dict[str, pd.DataFrame]:
    """Every sourced instrument's finished daily bars (Open, High, Low, Close, Volume by day).
    None of them trades at a weekend: a bar dated on one is the source's rounding of a Friday
    night and is left out, as the history itself has none."""
    from .market_refresh import _bars

    http = http or world.Http(get_settings().world_user_agent, world.YAHOO_INTERVAL_S)
    now = now or datetime.now(timezone.utc)
    out = {}
    for sym, spec in INSTRUMENTS.items():
        if "yahoo" not in spec:
            continue
        every = _bars(http, spec["yahoo"], FIRST_DAY, now, False)
        rows = [r for r in every if date.fromisoformat(r[0]).weekday() < 5]
        if not rows:
            raise RuntimeError(f"Yahoo returned no bars for {spec['yahoo']} ({sym}): nothing was written")
        if len(every) - len(rows) > max(3, 0.02 * len(every)):
            # a future's bar is stamped at the exchange's midnight: dated without its time zone, half the year's Mondays become Sundays
            raise RuntimeError(f"{len(every) - len(rows)} of {len(every)} bars of {spec['yahoo']} fall on a weekend: the dates are shifted "
                               "(no time zone database on this machine?). Nothing was written.")
        d = pd.DataFrame(rows, columns=["date", "Open", "High", "Low", "Close", "Volume", "dividend"]).drop(columns="dividend")
        d.index = [date.fromisoformat(x) for x in d.pop("date")]
        out[sym] = d[["Open", "High", "Low", "Close", "Volume"]].apply(pd.to_numeric, errors="coerce").astype(float)
    return out


def build(http: world.Http | None = None, now: datetime | None = None) -> pd.DataFrame:
    raw = _download(http, now)
    usd = raw["USDTRY"]["Close"]
    idx = raw["XU100"]["Close"]
    for sym, spec in INSTRUMENTS.items():
        if "derived" in spec:
            oz, fx = spec["derived"]
            a, b = raw[oz], raw[fx].reindex(raw[oz].index).ffill()
            d = pd.DataFrame({c: a[c] * b["Close"] / OZ_TO_GRAM for c in ("Open", "High", "Low", "Close")})
            d["Volume"] = 0.0
            raw[sym] = d.dropna()
    frames = []
    for sym, d in raw.items():
        f = pd.DataFrame({"symbol": sym, "trade_date": list(d.index), "open": d["Open"].to_numpy(),
                          "high": d["High"].to_numpy(), "low": d["Low"].to_numpy(), "close": d["Close"].to_numpy(),
                          "volume_try": (d["Volume"] * d["Close"]).to_numpy() if sym == "XU100" else 0.0})
        frames.append(f)
    df = compute_indicators(pd.concat(frames, ignore_index=True))
    df["usd_try"] = df["trade_date"].map(usd).astype(float)
    df["usd_try"] = df.groupby("symbol")["usd_try"].ffill()
    df["bist100"] = df["trade_date"].map(idx).astype(float)
    df["market_cap_try"] = np.nan
    df["open_is_estimated"] = False
    df["source"] = "instrument"
    df = df.replace([np.inf, -np.inf], np.nan)
    return df


def tail(df: pd.DataFrame, have: dict[str, date], full: bool = False) -> tuple[pd.DataFrame, int]:
    """The rows to write, and how many of them are days the serving table does not have: each
    instrument from ``TAIL_DAYS`` before its newest stored day (``have``), a new one from its
    first bar. Pure."""
    newest = df["symbol"].map(lambda s: have.get(s, date.min))
    new_rows = int((df["trade_date"] > newest).sum())
    if full:
        return df, new_rows
    cut = newest.map(lambda d: d - timedelta(days=TAIL_DAYS) if d > date.min else d)
    return df[df["trade_date"] >= cut], new_rows


def refresh(settings: Settings | None = None, conn=None, full: bool = False, http: world.Http | None = None,
            now: datetime | None = None) -> dict:
    """Bring the instruments of the serving table up to date. ``conn``: an open connection to
    write through (committed here; the caller closes it); without one the serving database of the
    settings is opened. ``new_rows`` in the answer = rows of days that were not there before."""
    settings = settings or get_settings()
    if conn is None:
        with mysql_sink.connect(settings) as own:
            return refresh(settings, own, full, http, now)
    df = build(http or world.Http(settings.world_user_agent, world.YAHOO_INTERVAL_S), now)
    have: dict[str, date] = {}
    with conn.cursor() as cur:
        for sym in INSTRUMENTS:
            cur.execute("SELECT MAX(trade_date) FROM market_daily WHERE symbol = %s AND source = 'instrument'", (sym,))
            newest = cur.fetchone()[0]
            if newest is not None:
                have[sym] = newest
    part, new_rows = tail(df, have, full)
    n = mysql_sink.upsert(conn, "market_daily", part, mysql_sink.MARKET_COLS, batch=5000)
    titles = pd.DataFrame({"symbol": list(INSTRUMENTS), "title": [v["name"] for v in INSTRUMENTS.values()]})
    mysql_sink.upsert(conn, "companies", titles, ["symbol", "title"])
    conn.commit()
    last = df.sort_values("trade_date").groupby("symbol").tail(1)
    out = {"rows": n, "new_rows": new_rows, "new_symbols": sorted(set(INSTRUMENTS) - set(have)),
           "last": {r.symbol: [str(r.trade_date), round(float(r.close), 4)] for r in last.itertuples()}}
    log.info("instruments refreshed: %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="write every row again instead of the new days and a short tail")
    print(refresh(full=ap.parse_args().full))
