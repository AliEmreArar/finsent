"""What the technical signals of #/sinyaller did afterwards: each pattern's track record.

The signals page and the stock card label every pattern ▲ Yükseliş or ▼ Düşüş. Whether a label has
told anything is measured here on the signals the site itself stored, against the same day's average
stock, and the page shows each pattern's record beside it and keeps the arrow only where the record
backs it. The result changes with every run: read the stored payload, not this docstring (the first
run is in AGENT_HANDOFF §40).

For every stored signal with strength >= ``MIN_STRENGTH`` (the page's default "Güçlü") over the last
``WINDOW_DAYS``:

  ret_k      close on the signal day -> close k sessions later (what a reader acting on the
             evening's list could still have had), k in ``HORIZONS``
  excess_k   ret_k minus the same-day equal-weight mean of every Borsa İstanbul stock's ret_k.
             Not "minus BIST 100": the average stock trails the index by about 0.5 % a week in this
             period, so against the index every bearish label looks right and every bullish one
             wrong before the pattern has said anything.
  right_k    whether the stock ended on the labelled side of the same-day median (above it for a
             bullish label, below for a bearish one). The median, not the mean: returns are skewed
             and even the neutral doji "beats the mean" only 44 % of the time.
  t_k        mean excess over its standard error, with the errors of signals on one day summed
             together (they share the day's news) and Newey-West across sessions with a lag of k
             (a 5-session window overlaps the next four days' windows).

A pattern ``agrees`` when its mean 5-session excess has the sign of its label with |t| >= ``T_MIN``
and is at least ``MIN_EDGE`` in size, is ``reversed`` on the same terms with the opposite sign, and
has ``none`` otherwise. The figures are before costs: an edge smaller than a round trip on Borsa
İstanbul (commission and spread) is no reason to act, however sure its sign is.
Windows with a daily move over 25 % (a split, a bonus issue) are left out.

    finsent pattern-track [--dry-run] [--force]   # -> research_results 'pattern_track'

Prices are Borsa İstanbul's, from the local stores (as ``kap_topics``); the signals are the
serving table's ``patterns``. The write is one REPLACE of one research_results row.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

RKEY = "pattern_track"
VERSION = "pattern-track-v2"       # v2: a verdict needs an edge of MIN_EDGE as well as a clear t
MIN_STRENGTH = 0.5      # the signals page's default filter ("Güçlü")
WINDOW_DAYS = 730       # a rolling two years (the serving table holds signals from June 2025)
HORIZONS = (5, 20)
T_MIN = 2.0
MIN_EDGE = 0.005        # |mean 5-session excess| below this is within a round trip's cost: no verdict
MIN_N = 30              # fewer signals than this: no verdict, whatever the t says
JUMP = 0.25             # a daily move this large is a corporate action, not a reaction
LEAD_DAYS = 10          # prices are read from this long before the first signal
SHRINK = 0.5            # a result with under this share of the stored one's signals does not replace it


def forward(closes: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """``closes``: symbol, trade_date, close (one market). Per stock-day, for each k: ret_k (None
    where the window runs past the data or holds a daily move over ``JUMP``), excess_k (minus the
    day's mean over every stock with a value) and above_k (above the day's median)."""
    m = closes[["symbol", "trade_date", "close"]].copy()
    m["trade_date"] = pd.to_datetime(m["trade_date"])
    m["close"] = pd.to_numeric(m["close"], errors="coerce")
    m = m.dropna(subset=["close"])
    m = m[m["close"] > 0].drop_duplicates(["symbol", "trade_date"]).sort_values(["symbol", "trade_date"]).reset_index(drop=True)
    g = m.groupby("symbol", sort=False)
    jump = ((m["close"] / g["close"].shift(1) - 1).abs() > JUMP).astype(int)
    jumps = jump.groupby(m["symbol"], sort=False).cumsum()
    for k in horizons:
        ahead = g["close"].shift(-k)
        clean = jumps.groupby(m["symbol"], sort=False).shift(-k) - jumps == 0
        r = (ahead / m["close"] - 1).where(clean)
        day = r.groupby(m["trade_date"])
        m[f"ret_{k}"] = r
        m[f"excess_{k}"] = r - day.transform("mean")
        m[f"above_{k}"] = (r > day.transform("median")).where(r.notna())
    return m.drop(columns="close")


def nw_t(x: pd.Series, days: pd.Series, sessions: pd.Index, lag: int) -> float:
    """t of the mean of ``x`` (one value per signal, on ``days``), with the deviations of one session
    summed and Newey-West (Bartlett weights) over ``lag`` sessions of the full calendar ``sessions``."""
    x = pd.to_numeric(x, errors="coerce")
    ok = x.notna()
    x, days = x[ok], days[ok]
    n = len(x)
    if n < 3:
        return 0.0
    u = (x - x.mean()).groupby(days).sum().reindex(sessions, fill_value=0.0).to_numpy(dtype=float)
    var = float(u @ u)
    for l in range(1, min(lag, len(u) - 1) + 1):
        var += 2 * (1 - l / (lag + 1)) * float(u[l:] @ u[:-l])
    if var <= 0:
        return 0.0
    return float(x.mean() / (np.sqrt(var) / n))


def verdict(direction: str, ex: float | None, t: float | None, n: int) -> str:
    """agrees | reversed | none: does the record back the label's arrow?"""
    if direction not in ("bullish", "bearish") or ex is None or t is None or n < MIN_N or abs(t) < T_MIN or abs(ex) < MIN_EDGE:
        return "none"
    want = 1 if direction == "bullish" else -1
    return "agrees" if np.sign(ex) == want else "reversed"


def _num(v, d: int = 5):
    return None if v is None or not np.isfinite(v) else round(float(v), d)


def study(signals: pd.DataFrame, closes: pd.DataFrame, horizons=HORIZONS) -> dict:
    """``signals``: symbol, trade_date, pattern, direction (strength already filtered);
    ``closes``: symbol, trade_date, close of every Borsa İstanbul stock over the same period."""
    f = forward(closes, horizons)
    sessions = pd.Index(sorted(f["trade_date"].unique()))
    s = signals[["symbol", "trade_date", "pattern", "direction"]].copy()
    s["trade_date"] = pd.to_datetime(s["trade_date"])
    s = s.merge(f, on=["symbol", "trade_date"], how="inner")
    rows = []
    for (pattern, direction), df in s.groupby(["pattern", "direction"], sort=True):
        r: dict = {"pattern": pattern, "direction": direction}
        for k in horizons:
            ok = df[f"excess_{k}"].notna()
            d = df[ok]
            above = d[f"above_{k}"].astype(float)
            r[f"n{k}"] = int(len(d))
            r[f"ex{k}"] = _num(d[f"excess_{k}"].mean()) if len(d) else None
            r[f"t{k}"] = _num(nw_t(d[f"excess_{k}"], d["trade_date"], sessions, k), 2) if len(d) else None
            # on the labelled side of the day's median; a neutral pattern says above
            r[f"right{k}"] = _num((1 - above.mean()) if direction == "bearish" else above.mean(), 4) if len(d) else None
        k0 = horizons[0]
        r["verdict"] = verdict(direction, r[f"ex{k0}"], r[f"t{k0}"], r[f"n{k0}"])
        rows.append(r)
    rows.sort(key=lambda r: -(r[f"n{horizons[0]}"]))
    used = s[s[f"excess_{horizons[0]}"].notna()]
    return {
        "version": VERSION, "horizons": list(horizons), "min_strength": MIN_STRENGTH, "t_min": T_MIN, "min_n": MIN_N, "min_edge": MIN_EDGE,
        "from": str(used["trade_date"].min().date()) if len(used) else None,
        "to": str(used["trade_date"].max().date()) if len(used) else None,
        "n_signals": int(len(used)), "rows": rows,
        "method": "Sinyal günündeki kapanıştan k işlem günü sonrasına getiri, aynı gün bütün BIST hisselerinin ortalamasıyla "
                  "karşılaştırıldı; isabet, hissenin o günün ortancasının işaret edilen tarafında kalma oranıdır. "
                  "t değeri aynı günün sinyallerini birlikte sayar ve örtüşen pencereleri hesaba katar.",
    }


# --------------------------------------------------------------------------- reading and writing
def load(settings, today: date | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The serving table's signals of the window and the local stores' Borsa İstanbul closes."""
    from . import mysql_sink
    from .kap_topics import bist_prices

    since = (today or date.today()) - timedelta(days=WINDOW_DAYS)
    with mysql_sink.connect(settings) as conn:
        sig = pd.read_sql_query("SELECT symbol, trade_date, pattern, direction FROM patterns WHERE strength >= %s AND trade_date >= %s",
                                conn, params=(MIN_STRENGTH, since))
        first = pd.to_datetime(sig["trade_date"]).min()
        start = (first.date() if pd.notna(first) else since) - timedelta(days=LEAD_DAYS)
        px = bist_prices(settings, conn, start)[["symbol", "trade_date", "close"]]
    return sig, px


def stored(conn) -> dict | None:
    """The stored record's size and age in hours, by the database's clock."""
    with conn.cursor() as cur:
        cur.execute("SELECT JSON_EXTRACT(payload, '$.n_signals'), TIMESTAMPDIFF(HOUR, updated_at, NOW()) FROM research_results WHERE rkey = %s", (RKEY,))
        row = cur.fetchone()
    return None if row is None else {"n_signals": int(row[0] or 0), "age_hours": int(row[1] or 0)}


def run(settings, force: bool = False, dry_run: bool = False) -> dict:
    """Recompute and store under research_results 'pattern_track' (one REPLACE). A result with far
    fewer signals than the stored one is not written unless ``force`` (an input was cut short).
    ``dry_run`` computes and returns the rows without writing anything."""
    from . import mysql_sink

    res = study(*load(settings)) | {"as_of": str(date.today())}
    out = {"signals": res["n_signals"], "period": [res["from"], res["to"]], "patterns": len(res["rows"])}
    if dry_run:
        return out | {"dry_run": True, "rows": res["rows"]}
    if not res["rows"]:
        raise RuntimeError("no signal had a measured window: not written")
    with mysql_sink.connect(settings) as conn:
        had = stored(conn)
        if had and res["n_signals"] < SHRINK * had["n_signals"] and not force:
            raise RuntimeError(f"the new record has {res['n_signals']} signals, the stored one {had['n_signals']}: not written (an input looks cut short)")
        with conn.cursor() as cur:
            cur.execute("REPLACE INTO research_results (rkey, payload) VALUES (%s, %s)", (RKEY, json.dumps(res, ensure_ascii=False)))
    log.info("pattern track: %d patterns over %d signals", len(res["rows"]), res["n_signals"])
    return out | {"wrote": True}
