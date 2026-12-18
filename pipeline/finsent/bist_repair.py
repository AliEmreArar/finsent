"""One-off repair of Borsa İstanbul rows written before ``adjustments`` existed (December 2026).

The daily refresh now records splits and bonus issues, leaves out filler bars and leaves a
change no action explains empty, but only for the days it writes from now on. Rows already in
the stores and in the serving database still carry what it used to do:

  * jumps of a split or bonus issue with the older prices left as they were (ONCSM, BUCIM, PSDTC,
    HLGYO: Yahoo adjusted; PKART: Yahoo did not, the custody data shows it), and the patterns
    found on them;
  * filler bars (no trade, no range: DUNYH, ISATR, UMPAS, TERA ... at a frozen price) and the
    changes measured from them (DUNYH -87 % to -89 % every day from 7 Dec).

    python -m finsent.bist_repair                         # dry run: what would change, nothing written
    python -m finsent.bist_repair --symbols DUNYH,PKART   # only these
    python -m finsent.bist_repair --factor DUNYH:2026-12-07:7.6   # an action known from KAP, by hand
    python -m finsent.bist_repair --apply                 # do it: local stores, then the serving database

Each symbol with a jump is asked of Yahoo once (its series since the history file's end), so a
split Yahoo has adjusted for is found as the daily refresh finds it; the custody store explains
the others where it can. ``--apply`` records the actions, removes the filler bars from the updates
store, computes the stored indicators again, then writes each symbol's whole history over the
old one in the serving database and finds its patterns again from the first repaired day
(``daily.rewrite_symbols``). The serving filler rows are removed before the local step, and each
symbol is written and committed on its own, marked done in the updates store (``repair_due``) once
it is: so a run that stops half-way (a lost connection) is finished by running it again, and a
run with nothing left to do changes nothing. Without ``--apply`` it only reads (the serving
database with SELECTs).
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import adjustments, daily, market_refresh, mysql_sink, world
from .config import Settings, get_settings

log = logging.getLogger(__name__)


def jumps(stored: pd.DataFrame, adj: pd.DataFrame) -> list[tuple[str, date, float]]:
    """(symbol, day, close / previous close) of every move beyond ``adjustments.JUMP`` between
    consecutive traded bars, on the scale of the recorded actions (an explained one is no jump). Pure."""
    df = adjustments.apply(stored, adj).sort_values(["symbol", "trade_date"])
    ratio = df["close"] / df.groupby("symbol")["close"].shift(1)
    big = (ratio - 1).abs() > adjustments.JUMP
    return [(s, d, float(r)) for s, d, r in zip(df.loc[big, "symbol"], df.loc[big, "trade_date"], ratio[big])]


def fillers(settings: Settings, symbols: set[str] | None) -> pd.DataFrame:
    """``symbol, trade_date`` of the filler bars in the updates store."""
    with sqlite3.connect(f"file:{market_refresh.updates_path(settings)}?mode=ro", uri=True) as conn:
        df = pd.read_sql_query("SELECT symbol, substr(date, 1, 10) AS d, high, low, volume FROM model_data WHERE volume = 0", conn)
    df["trade_date"] = pd.to_datetime(df.pop("d")).dt.date
    df = df[adjustments.filler(df)]
    if symbols:
        df = df[df["symbol"].isin(symbols)]
    return df[["symbol", "trade_date"]].reset_index(drop=True)


def _stored_changes(settings: Settings, days: list[tuple[str, date, float]]) -> dict[tuple[str, date], float]:
    """{(symbol, day): the change stored with that day in the updates store} for these days."""
    out: dict[tuple[str, date], float] = {}
    if not days:
        return out
    with sqlite3.connect(f"file:{market_refresh.updates_path(settings)}?mode=ro", uri=True) as conn:
        for sym, day, _ in days:
            row = conn.execute("SELECT pct_change FROM model_data WHERE symbol = ? AND date = ?", (sym, day.isoformat())).fetchone()
            if row and row[0] is not None:
                out[(sym, day)] = float(row[0])
    return out


def plan(settings: Settings, symbols: set[str] | None, manual: list[tuple[str, date, float]], http: world.Http | None = None,
         now: datetime | None = None) -> dict:
    """What a repair would do, read only: {"actions": [(symbol, ex_date, factor, source)],
    "unexplained": [(symbol, day, ratio)], "fillers": frame, "since": {symbol: first day to redo}}."""
    now = now or datetime.now(timezone.utc)
    hist_end = market_refresh.history_last_date(settings)
    since = (hist_end or date(2025, 1, 1)) - timedelta(days=60)
    path = market_refresh.updates_path(settings)
    stored = market_refresh._stored_closes(settings, since, now.date(), hist_end)
    if symbols:
        stored = stored[stored["symbol"].isin(symbols)]
    adj = adjustments.load(path)
    if manual:
        adj = pd.concat([adj, pd.DataFrame([(s, d, f, "manual") for s, d, f in manual], columns=adjustments.COLUMNS)], ignore_index=True)
    found = jumps(stored, adj)
    actions: list[tuple[str, date, float, str]] = [(s, d, f, "manual") for s, d, f in manual]
    http = http or world.Http(settings.world_user_agent, world.YAHOO_INTERVAL_S)
    yahoo_adj = adjustments.load(path, sources=("yahoo",))
    for sym in sorted({s for s, _, _ in found} - {s for s, _, _ in manual}):
        rows = market_refresh._bars(http, f"{sym}.IS", since, now, False)
        y = pd.DataFrame([(sym, date.fromisoformat(r[0]), r[4], r[2], r[3], r[5]) for r in rows], columns=["symbol", "trade_date", "close", "high", "low", "volume"])
        y = y[~adjustments.filler(y)]
        mine = adjustments.apply(stored[stored["symbol"] == sym], yahoo_adj)
        if y.empty or mine.empty:
            continue
        both = y.merge(mine, on=["symbol", "trade_date"], suffixes=("_y", "_s")).sort_values("trade_date")
        newest = mine["trade_date"].max() + timedelta(days=1)
        actions += [(sym, d, f, "yahoo") for d, f in adjustments.yahoo_breaks(list(zip(both["trade_date"], both["close_s"] / both["close_y"])), newest)]
    if actions:
        adj = pd.concat([adj, pd.DataFrame(actions, columns=adjustments.COLUMNS)], ignore_index=True)
    left = jumps(stored, adj)
    totals = adjustments.takas_totals(settings, sorted({s for s, _, _ in left}), since - timedelta(days=adjustments.TAKAS_DAYS))
    stored_pct = _stored_changes(settings, left)
    unexplained = []
    for sym, day, ratio in left:
        f = adjustments.takas_factor(totals.get(sym, []), day, ratio)
        if f:
            actions.append((sym, day, f, "takas"))
            continue
        # the change stored with the day when the refresh still computed it on Yahoo's series: when
        # Yahoo had the day adjusted, that change is the true one, and the step it leaves is the factor
        pct = stored_pct.get((sym, day))
        f = (1 + pct) / ratio if pct is not None and abs(pct) <= adjustments.JUMP else None
        if f and abs(f - 1) > adjustments.SPLIT:
            actions.append((sym, day, f, "stored"))
        else:
            unexplained.append((sym, day, ratio))
    fill = fillers(settings, symbols)
    first: dict[str, date] = {}
    for sym, day in [(a[0], a[1]) for a in actions] + [(u[0], u[1]) for u in unexplained] + list(zip(fill["symbol"], fill["trade_date"])):
        first[sym] = min(first.get(sym, day), day)
    return {"actions": actions, "unexplained": unexplained, "fillers": fill, "since": first}


def apply_local(settings: Settings, p: dict) -> dict:
    """The plan into the updates store: actions recorded, jumps noted, filler bars removed, indicators
    computed again; and the symbols whose serving rows are now due (``due``), in the same transaction."""
    path = market_refresh.updates_path(settings)
    hist_end = market_refresh.history_last_date(settings)
    with sqlite3.connect(path) as conn:
        market_refresh._ensure_table(conn)
        _ensure_due(conn)
        for sym, ex, f, source in p["actions"]:
            adjustments.record(conn, sym, ex, f, source)
        conn.executemany("DELETE FROM model_data WHERE symbol = ? AND date = ? AND volume = 0 AND high = low",
                         [(s, d.isoformat()) for s, d in zip(p["fillers"]["symbol"], p["fillers"]["trade_date"])])
        # kept with the local change: once it is made, the next plan no longer finds these symbols
        conn.executemany("INSERT INTO repair_due (symbol, since) VALUES (?, ?) ON CONFLICT(symbol) DO UPDATE SET since = MIN(since, excluded.since)",
                         [(s, d.isoformat()) for s, d in p["since"].items()])
        conn.commit()
        rows = market_refresh._rebuild(settings, conn, p["since"], hist_end)       # notes the jumps nothing explains, and empties their change
    return {"actions": len(p["actions"]), "fillers_removed": len(p["fillers"]), "rows_recomputed": rows}


# Symbols a repair changed in the updates store whose serving rows have not been written again yet.
# A run that stops after the local step (a lost connection, a refused write) leaves them here, and
# the next run writes them although its own plan no longer finds anything of them.
def _ensure_due(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS repair_due (symbol TEXT PRIMARY KEY, since TEXT NOT NULL)")


def due(settings: Settings) -> dict[str, date]:
    """{symbol: first day to write again} left by an earlier ``--apply`` that did not finish."""
    path = market_refresh.updates_path(settings)
    if not path.exists():
        return {}
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        try:
            return {s: date.fromisoformat(d[:10]) for s, d in conn.execute("SELECT symbol, since FROM repair_due")}
        except sqlite3.OperationalError:                   # no repair has run here
            return {}


def _written(settings: Settings, sym: str) -> None:
    """One symbol's serving rows are committed: its actions are pushed, it is no longer due."""
    path = market_refresh.updates_path(settings)
    adjustments.mark_pushed(path, [sym])
    with sqlite3.connect(path) as conn:
        _ensure_due(conn)
        conn.execute("DELETE FROM repair_due WHERE symbol = ?", (sym,))


def _filler_days(p: dict) -> dict[str, list[date]]:
    return {s: sorted(g["trade_date"]) for s, g in p["fillers"].groupby("symbol")}


def serving_counts(conn, p: dict) -> dict:
    """What the serving database holds of it now (SELECTs only)."""
    out = {"filler_rows": 0, "patterns_after": 0}
    with conn.cursor() as cur:
        for sym, days in _filler_days(p).items():
            cur.execute(f"SELECT COUNT(*) FROM market_daily WHERE symbol = %s AND volume_try = 0 AND trade_date IN ({','.join(['%s'] * len(days))})",
                        (sym, *days))
            out["filler_rows"] += int(cur.fetchone()[0])
        for sym, day in p["since"].items():
            cur.execute("SELECT COUNT(*) FROM patterns WHERE symbol = %s AND trade_date >= %s", (sym, day))
            out["patterns_after"] += int(cur.fetchone()[0])
    return out


def run(settings: Settings, symbols: set[str] | None, manual: list[tuple[str, date, float]], apply: bool) -> dict:
    p = plan(settings, symbols, manual)
    left = {s: d for s, d in due(settings).items() if not symbols or s in symbols}
    out: dict = {"apply": apply,
                 "actions": [[s, str(d), round(f, 4), src] for s, d, f, src in p["actions"]],
                 "unexplained": [[s, str(d), round(r, 4)] for s, d, r in p["unexplained"]],
                 "fillers": {s: int(n) for s, n in p["fillers"].groupby("symbol").size().items()},
                 "since": {s: str(d) for s, d in sorted(p["since"].items())},
                 "due_from_earlier_run": {s: str(d) for s, d in sorted(left.items())}}
    with mysql_sink.connect(settings) as conn:
        out["serving_now"] = serving_counts(conn, p)
        conn.rollback()
        if not apply or not (p["since"] or left):
            return out
        # the serving filler rows go first: the plan finds them in the updates store, and once
        # apply_local has removed them there a second run would no longer know of them
        with conn.cursor() as cur:
            for sym, days in _filler_days(p).items():         # these days of these symbols only, and only while they hold no trade
                cur.execute(f"DELETE FROM market_daily WHERE symbol = %s AND volume_try = 0 AND trade_date IN ({','.join(['%s'] * len(days))})",
                            (sym, *days))
        conn.commit()
        out["local"] = apply_local(settings, p)
        todo = dict(left)
        for s, d in p["since"].items():
            todo[s] = min(todo.get(s, d), d)
        # one transaction a symbol, each marked done once committed: a run that stops leaves the rest due
        out["serving"] = daily.rewrite_symbols(settings, conn, todo, date.today(), done=lambda s: _written(settings, s))
    return out


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="repair BIST rows written before splits and filler bars were handled")
    ap.add_argument("--symbols", help="comma separated; default: every symbol with a jump or a filler bar")
    ap.add_argument("--factor", action="append", default=[], help="SYMBOL:YYYY-MM-DD:FACTOR, an action known from KAP (prices before the day / factor)")
    ap.add_argument("--apply", action="store_true", help="write (local stores, then the serving database); without it nothing is written")
    a = ap.parse_args()
    manual = []
    for spec in a.factor:
        sym, day, f = spec.split(":")
        manual.append((sym.upper(), date.fromisoformat(day), float(f)))
    syms = {s.strip().upper() for s in a.symbols.split(",")} if a.symbols else None
    print(json.dumps(run(get_settings(), syms, manual, a.apply), ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
