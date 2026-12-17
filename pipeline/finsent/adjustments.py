"""Splits and bonus issues of Borsa İstanbul stocks: what the price stores record of them.

The two BIST stores hold every price as it traded on its day: a 1:13 bonus issue leaves the days
before it at thirteen times the price of the days after. What makes the series continuous is the
``adjustment`` table of the updates store (``market_refresh``): one row a corporate action,
(symbol, ex_date, factor), and every reader of the stores (``market.load_from_sqlite`` /
``load_from_updates``) divides the prices of the days before ``ex_date`` by ``factor``, and the
indicators that scale with the price (SMA, Bollinger, MACD) with them. RSI and the day's change
are ratios: they do not change. Recording an action is therefore one row, the stores' own rows
stay as they are, and a second look at the same action changes nothing.

Before this the series simply jumped: the daily refresh computed its indicators on Yahoo's own
series (split-adjusted when Yahoo had caught up, not when it had not) but wrote only the new days,
so ONCSM's 96.10 of 9 Dec stood next to 7.40 on the 10th, PKART fell "93 %" on 27 Nov, and the
pages, the signal list and the patterns took the jump for a crash.

An action is found in two ways, both at the daily refresh:

yahoo   Yahoo's series has been adjusted: its closes of days the store already holds differ from
        the stored ones by one steady factor up to a day, and agree from that day on
        (``yahoo_breaks``). Yahoo's bars are therefore on the scale of these actions only: a new
        bar of a day before such an ex_date is taken back to its own day's prices before it is
        stored.
takas   Yahoo has not adjusted, so the new day's close is more than ``JUMP`` from the previous one
        (the exchange's daily limit is 10 %), and the custody data (``takas.db``: the total lots
        of the company) grew by a factor that brings the move back inside that (``takas_factor``).
        The custody data lags a few days: until it shows the change the day's change is left
        empty (``jump`` table, looked at again by every run for ``OPEN_DAYS``).

The one-off repair of older rows (``bist_repair``) adds two more: ``stored`` (the change the
refresh stored with the day back when it computed it on an adjusted Yahoo series: the step the
closes leave beyond it is the factor) and ``manual`` (a factor read from the KAP notice). A
``yahoo`` one at the same action replaces any of the others (Yahoo knows the exact terms). ``pushed`` is empty until ``daily.bist`` has written the symbol's whole history over the
serving database's rows; a run that failed half-way leaves it for the next.
"""
from __future__ import annotations

import logging
import math
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Settings

log = logging.getLogger(__name__)

JUMP = 0.25            # |day's change| beyond this is not a session's move at Borsa İstanbul (limit ±10 %, a little more after a halt)
SAME = 0.01            # two closes this close are the same price (Yahoo's rounding)
SPLIT = 0.02           # a factor this far from 1 is an action, not rounding
RUN = 3                # days a level must hold to count: a single odd close is a correction at the source, not an action
TAKAS_DAYS = 15        # custody totals this many days around a jump are looked at
LOTS = 0.05            # total lots must have changed by more than this
OPEN_DAYS = 30         # an unexplained jump is looked at again for this long
SAME_ACTION_DAYS = 7   # a Yahoo ex_date this close to a custody one is the same action
# the columns of market.MARKET_COLUMNS that scale with the price
PRICE_COLS = ("open", "high", "low", "close", "macd", "macd_signal", "macd_hist", "sma_50", "sma_200", "bb_lower", "bb_mid", "bb_upper")

SCHEMA = """
CREATE TABLE IF NOT EXISTS adjustment (
    symbol TEXT NOT NULL, ex_date TEXT NOT NULL, factor REAL NOT NULL, source TEXT NOT NULL,
    found TEXT NOT NULL, pushed TEXT, PRIMARY KEY (symbol, ex_date));
CREATE TABLE IF NOT EXISTS jump (
    symbol TEXT NOT NULL, date TEXT NOT NULL, ratio REAL NOT NULL, found TEXT NOT NULL,
    resolved TEXT, PRIMARY KEY (symbol, date));
"""
COLUMNS = ["symbol", "ex_date", "factor", "source"]


# --------------------------------------------------------------------------- pure pieces (tested)
def filler(df: pd.DataFrame) -> pd.Series:
    """Bars that are no session of the stock: no trade and no range. Yahoo fills the days of a
    code whose feed it lost with the last price at volume 0 (DUNYH: 109.10 for a year while it
    traded at 13-17). A bar with a range but no volume is a real one whose volume the source
    lacks (SASA): it stays."""
    vol = pd.to_numeric(df["volume"] if "volume" in df.columns else df["volume_try"], errors="coerce")
    return (vol == 0) & (pd.to_numeric(df["high"], errors="coerce") == pd.to_numeric(df["low"], errors="coerce"))


def factors(df: pd.DataFrame, adj: pd.DataFrame, date_col: str = "trade_date") -> np.ndarray:
    """Per row of ``df``: the product of the factors of the symbol's actions after the row's day
    (1.0 where there are none)."""
    out = np.ones(len(df))
    if adj is None or adj.empty or df.empty:
        return out
    days = pd.to_datetime(df[date_col]).dt.date.to_numpy()
    syms = df["symbol"].to_numpy()
    for sym, ex, f in adj[["symbol", "ex_date", "factor"]].itertuples(index=False, name=None):
        ex = ex if isinstance(ex, date) else date.fromisoformat(str(ex)[:10])
        out[(syms == sym) & (days < ex)] *= float(f)
    return out


def apply(df: pd.DataFrame, adj: pd.DataFrame, date_col: str = "trade_date", inverse: bool = False,
          columns: tuple[str, ...] = PRICE_COLS) -> pd.DataFrame:
    """The rows on the scale of today's shares (prices of the days before an action divided by its
    factor), or back to their own day's (``inverse``). A copy; columns it lacks are skipped."""
    if adj is None or adj.empty or df.empty:
        return df
    f = factors(df, adj, date_col)
    if (f == 1.0).all():
        return df
    out = df.copy()
    for c in columns:
        if c in out.columns:
            v = pd.to_numeric(out[c], errors="coerce").to_numpy(dtype="float64")
            out[c] = v * f if inverse else v / f
    return out


def yahoo_breaks(ratios: list[tuple[date, float]], first_new: date) -> list[tuple[date, float]]:
    """The actions Yahoo has adjusted for that the store does not know yet: ``ratios`` are
    (day, stored close / Yahoo close) of the days both have a traded bar of, ascending, the stored
    side already on the scale of the actions Yahoo applies. Steady runs of one level are found; a
    step between two of them is an action on the first day of the later one, of factor
    earlier level / later level. A newest run that is not at 1 means Yahoo adjusted on a day the
    store has no bar of yet: the action is on ``first_new``. Runs shorter than ``RUN`` days are a
    corrected close at the source and are passed over."""
    runs: list[list] = []                       # [level, first day, days]
    for d, r in ratios:
        if not r or not math.isfinite(r) or r <= 0:
            continue
        if runs and abs(r / runs[-1][0] - 1) <= SAME:
            runs[-1][2] += 1
        else:
            runs.append([r, d, 1])
    # the newest run may be short when it is at 1: Yahoo adjusted on a day the store got from it
    # already adjusted (ONCSM: 10 Dec). A short newest run elsewhere is a close Yahoo has corrected.
    kept = [x for i, x in enumerate(runs) if x[2] >= RUN or (i == len(runs) - 1 and abs(x[0] - 1) <= SAME)]
    merged: list[list] = []
    for x in kept:
        if merged and abs(x[0] / merged[-1][0] - 1) <= SAME:
            merged[-1][2] += x[2]
        else:
            merged.append(list(x))
    out = [(b[1], a[0] / b[0]) for a, b in zip(merged, merged[1:])]
    if merged:
        out.append((first_new, merged[-1][0]))
    return [(d, f) for d, f in out if abs(f - 1) > SPLIT]


def takas_factor(totals: list[tuple[date, float]], day: date, ratio: float) -> float | None:
    """The factor of a bonus issue or split from the company's total lots in custody: the last
    total of the days around ``day`` over the first, when it changed by more than ``LOTS`` and
    brings the day's close / previous close (``ratio``) back inside ``JUMP``. None when the custody
    data does not show it (yet: it lags the ex-date by a few days) or does not explain the move."""
    # the first and the last total around the day: the custody data shows the new share count a
    # few sessions after the ex-date (PKART: 27 Nov, seen on 1 Dec), so the ex-day's own total is
    # usually still the old one
    seen = [t for d, t in totals if abs((d - day).days) <= TAKAS_DAYS and t]
    if len(seen) < 2 or not ratio or ratio <= 0:
        return None
    f = seen[-1] / seen[0]
    if abs(f - 1) <= LOTS:
        return None
    moved = ratio * f
    return f if 1 / (1 + JUMP) <= moved <= 1 + JUMP else None


# --------------------------------------------------------------------------- the store
def ensure(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def load(path: str | Path, symbols: list[str] | None = None, sources: tuple[str, ...] | None = None) -> pd.DataFrame:
    """The recorded actions (``COLUMNS``), ex_date as a date; none where the store has no table yet."""
    p = Path(path)
    empty = pd.DataFrame(columns=COLUMNS)
    if not p.exists():
        return empty
    try:
        with sqlite3.connect(f"file:{p}?mode=ro", uri=True) as conn:
            df = pd.read_sql_query("SELECT symbol, ex_date, factor, source FROM adjustment", conn)
    except (sqlite3.Error, pd.errors.DatabaseError):
        return empty
    if symbols is not None:
        df = df[df["symbol"].isin(set(symbols))]
    if sources is not None:
        df = df[df["source"].isin(set(sources))]
    df["ex_date"] = pd.to_datetime(df["ex_date"]).dt.date
    return df.reset_index(drop=True)


def record(conn: sqlite3.Connection, symbol: str, ex_date: date, factor: float, source: str) -> None:
    """One action; a Yahoo one replaces any other found for the same action. Makes the symbol's
    serving rows due again (``pushed`` empty)."""
    ensure(conn)
    if source == "yahoo":
        conn.execute("DELETE FROM adjustment WHERE symbol = ? AND source != 'yahoo' AND ex_date BETWEEN ? AND ?",
                     (symbol, (ex_date - timedelta(days=SAME_ACTION_DAYS)).isoformat(), (ex_date + timedelta(days=SAME_ACTION_DAYS)).isoformat()))
    conn.execute("INSERT OR REPLACE INTO adjustment (symbol, ex_date, factor, source, found, pushed) VALUES (?, ?, ?, ?, ?, NULL)",
                 (symbol, ex_date.isoformat(), float(factor), source, datetime.now().isoformat(timespec="seconds")))
    conn.execute("UPDATE jump SET resolved = ? WHERE symbol = ? AND date BETWEEN ? AND ? AND resolved IS NULL",
                 (source, symbol, (ex_date - timedelta(days=SAME_ACTION_DAYS)).isoformat(), (ex_date + timedelta(days=SAME_ACTION_DAYS)).isoformat()))
    log.warning("adjustment: %s %s factor %.4f (%s): earlier prices are divided by it", symbol, ex_date, factor, source)


def note_jump(conn: sqlite3.Connection, symbol: str, day: date, ratio: float) -> None:
    ensure(conn)
    conn.execute("INSERT OR IGNORE INTO jump (symbol, date, ratio, found) VALUES (?, ?, ?, ?)",
                 (symbol, day.isoformat(), float(ratio), datetime.now().isoformat(timespec="seconds")))
    log.warning("adjustment: %s %s closed at %.3f times the previous close and nothing explains it yet: its change is left empty",
                symbol, day, ratio)


def open_jumps(path: str | Path, today: date) -> list[tuple[str, date, float]]:
    """Unexplained jumps of the last ``OPEN_DAYS`` days: (symbol, day, ratio)."""
    p = Path(path)
    if not p.exists():
        return []
    try:
        with sqlite3.connect(f"file:{p}?mode=ro", uri=True) as conn:
            rows = conn.execute("SELECT symbol, date, ratio FROM jump WHERE resolved IS NULL AND date >= ?",
                                ((today - timedelta(days=OPEN_DAYS)).isoformat(),)).fetchall()
    except sqlite3.Error:
        return []
    return [(s, date.fromisoformat(d[:10]), float(r)) for s, d, r in rows]


def pending(path: str | Path) -> dict[str, date]:
    """{symbol: its earliest action not yet written to the serving database}."""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        with sqlite3.connect(f"file:{p}?mode=ro", uri=True) as conn:
            rows = conn.execute("SELECT symbol, MIN(ex_date) FROM adjustment WHERE pushed IS NULL GROUP BY symbol").fetchall()
    except sqlite3.Error:
        return {}
    return {s: date.fromisoformat(d[:10]) for s, d in rows}


def mark_pushed(path: str | Path, symbols: list[str]) -> None:
    with sqlite3.connect(path) as conn:
        conn.executemany("UPDATE adjustment SET pushed = ? WHERE symbol = ? AND pushed IS NULL",
                         [(datetime.now().isoformat(timespec="seconds"), s) for s in symbols])


def takas_totals(settings: Settings, symbols: list[str], since: date) -> dict[str, list[tuple[date, float]]]:
    """{symbol: [(day, total lots in custody)]} from the local custody store, ascending; empty without one."""
    p = Path(settings.takas_db_path)
    if not symbols or not p.exists():
        return {}
    out: dict[str, list[tuple[date, float]]] = {}
    try:
        with sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=60) as conn:
            q = f"SELECT symbol, date, total FROM snapshot WHERE date >= ? AND symbol IN ({','.join('?' * len(symbols))}) ORDER BY date"
            for s, d, t in conn.execute(q, (since.isoformat(), *symbols)):
                if t:
                    out.setdefault(s, []).append((date.fromisoformat(d[:10]), float(t)))
    except sqlite3.Error as exc:
        log.warning("adjustment: the custody store was not read: %s", exc)
    return out
