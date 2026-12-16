"""Fundamental features from the companies' financial statements, as sessions x symbols frames for
the v3 stock model: value (B/M, E/P, S/P, CF/P, EBITDA/EV), quality (gross profitability, ROE,
accruals, Piotroski F-score), investment and growth, leverage, and the earnings event itself
(SUE, the announcement return, days since the report).

Where the numbers come from and when they were public:

* **Statements.** ``financials.db`` table ``period`` (İş Yatırım's MaliTablo, 2021-12 onwards):
  one JSON of line items per company and period. Income-statement and cash-flow lines are
  cumulative from the start of the fiscal year (3, 6, 9, 12 months); balance-sheet lines are the
  position at the period end. The item codes behind each figure are those of
  ``financials.KEYS`` (the page's own key figures), plus a few lines the page does not need
  (cash flow from operations, current assets and liabilities, cash from rights issues).
  The store keeps İş Yatırım's *latest* figures, restated, and for IAS 29 companies that is not
  a small look-ahead (see "Restated units" below). It is not corrected here.
* **Availability.** The store has no filing date, so each period is joined to the KAP disclosures
  (``disclosures``, class FR, subject exactly "Finansal Rapor") of the same symbol, walking the
  periods in order so that one filing never serves two periods (``match_filings`` has the
  rules). Normally that is the first notice at least ``MIN_LAG_DAYS`` after the period end and
  within ``MATCH_DAYS``. (Without the minimum, 0.5 % of the matches came sooner than ten days,
  down to one day after the period end: almost surely a late filing of the period before or a
  re-filing; the fastest genuine filers, Arçelik or the banks, need 19-30 days.) Banks file a
  solo and a consolidated report a few days apart (and some companies file a correction): the
  *last* "Finansal Rapor" within ``CLUSTER_DAYS`` of the first one is used, which can only make
  a report later, never earlier. A period with no notice in its window is dated by the next
  notice within ``LATE_DAYS``, else ``MATCH_DAYS`` after its end (after 18:00), never by the
  legal deadline: in the IAS 29 transition most companies filed after it.
* **The 18:00 rule.** ``published_at`` is Istanbul local time. A report published before 18:00 on
  a session day counts at that day's close; one at or after 18:00, or on a non-session day,
  counts at the close of the next session.
* **Derived figures** (trailing twelve months, year-on-year) use earlier periods of the same
  company and become visible only when every report they use is visible.
* **Carry forward.** The latest available report (by period end) stands until the next one, for
  at most ``MAX_STALE_DAYS`` calendar days after it became available; after that every feature
  of the company is NaN until a new report arrives. A report that becomes available after a
  newer one (an old period filed late) does not replace it.

Trailing twelve months: TTM = YTD now + last fiscal year - YTD of the same months last year. When
last year's same-month report is missing (the store starts at 2021-12, so every 2022 interim
period), the last full fiscal year's figure is used instead: it is public, only staler.

IAS 29 caveat: from FY2023 non-financial companies report in the purchasing power of the period
end. A TTM or a year-on-year comparison then mixes figures from reports in different units
(last year's YTD is in last year's lira), which overstates growth and TTM flows by roughly the
inflation in between. Ratios to market cap and the cross-sectional ranking the lab applies take
most of that out; growth features stay inflated across the board, which ranking also removes,
but the 2022 -> 2023 break is real and the lab should not compare raw levels across it.

Restated units (a look-ahead in the source, measured, not fixed): the store was filled in
batches of four periods (year end Y and the three quarters of Y+1, one ``raw_id`` each), and
İş Yatırım appears to return every period of a batch in the lira of the batch's *last* period,
i.e. as restated in a later report. For non-financial companies the median ratio of year-end to Q3
equity of the same year is 2.73 (FY2022), 2.46 (FY2023), 1.40 (FY2024), 1.30 (FY2025), and
the next Q1 falls back to 0.53, 0.80, 0.83, 0.88 of it; for banks (no IAS 29) it is 1.10-1.20.
BIMAS's FY2022 revenue is stored as 279 bn TL against 103 bn for its first nine months (a
different batch). So for IAS 29 companies the levels (equity, assets, flows) are known only
months after the filing date this block assigns, the FY2022 figures include the first IAS 29
restatement (company specific, published in 2024), and value ratios jump at each batch
boundary. Rank the value features within ``is_financial`` groups and read their 2023-2025 IC
with this in mind; only as-reported figures or a CPI series to undo the batch restatement would
fix it.

Market cap: ``model_data.market_cap_try`` (daily, public at the close) wherever it is filled
(history to 2025-11-21). After its last value a stock's cap is carried on with the adjusted price
index (``adj["p"]``: daily returns with corporate-action jumps zeroed), so a bonus issue does not
move it. Close x paid-in capital (Borsa İstanbul shares have a nominal value of one lira, so paid-in
capital in lira is the share count) is used only for a stock that never had a stored cap (listed
after 2025-11-21). Close x paid-in capital is *not* used for the rest because the Yahoo closes
after 2025-11-21 are partly back-adjusted for later bonus issues: on 2025-11-24 close x capital
was within 5 % of the stored cap for only 79 % of stocks (97 % with the history's own close on
11-21), and the misses are the stocks that issue bonus shares later, which would leak into the
value ratios. The chained cap misses new shares from rights issues after 2025-11-21.

Fiscal years: three football clubs (BJKAS, FENER, GSRAY) close their year in May but are stored
with calendar months; their TTM and year-on-year figures are therefore mixed periods.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Settings
from ..financials import DEBT, KEYS, _first

log = logging.getLogger(__name__)

NAMES: tuple[str, ...] = ("bm", "ep", "sp", "cfp", "ebitda_ev", "gp_a", "roe", "accruals", "asset_growth",
                          "sales_growth_yoy", "ni_growth_yoy", "leverage", "fscore", "sue", "days_since_report",
                          "ear", "is_financial")
FINANCIAL_GROUPS = ("UFRS_K", "UFRS")      # banks, insurers: no revenue, gross profit, cash flow or debt lines
MATCH_DAYS = 130                           # a "Finansal Rapor" this long after the period end can still be its filing
CLUSTER_DAYS = 21                          # ... and a second one within this many days of the first is the same report
MIN_LAG_DAYS = 10                          # ... but one sooner than this after the period end is a late filing of the one before
LATE_DAYS = 240                            # with none in the window, a later notice up to this long after still dates the report
CUTOFF_HOUR = 18
MAX_STALE_DAYS = 200                       # calendar days after availability a report stays usable
EAR_VALID = 60                             # sessions the announcement return stays a feature
MIN_FSCORE_SIGNALS = 3

# YTD flows and balance-sheet lines read from each statement (companies' layout unless noted)
FLOWS = ("ni", "rev", "gp", "op", "da", "cfo", "issue")
EXTRA = {"rev": ("3C",), "gp": ("3D",), "op": ("3DF",), "da": ("4B",), "cfo": ("4C",), "issue": ("4CBC",),
         "cash": ("1AA",), "ca": ("1A",), "cl": ("2A",)}
COMPANY_ONLY = ("rev", "gp", "op", "da", "cfo", "issue", "cash", "ca", "cl", "debt")


# --------------------------------------------------------------------------- statements
def figures(group: str, items: dict) -> dict:
    """The handful of figures the features need from one statement. Financial groups (banks,
    insurers) have none of the companies' operating lines: those are NaN for them."""
    keys = KEYS.get(group, {})
    nan = float("nan")
    out = {"ta": _first(items, keys.get("assets", ())), "eq": _first(items, keys.get("equity", ())),
           "cap": _first(items, keys.get("capital", ())), "ni": _first(items, keys.get("net", ()))}
    if group in FINANCIAL_GROUPS:
        out.update({k: nan for k in COMPANY_ONLY})
    else:
        for k, codes in EXTRA.items():
            out[k] = _first(items, codes)
        debt = [items[c] for c in DEBT.get(group, ()) if items.get(c) is not None]
        out["debt"] = float(sum(debt)) if debt else None
    return {k: (nan if v is None else float(v)) for k, v in out.items()}


def load_periods(settings: Settings) -> pd.DataFrame:
    """Every BIST statement in the local store, one row per (symbol, period), figures as columns."""
    path = Path(settings.financials_db_path)
    q = "SELECT symbol, grp, months, fiscal_year, period_end, items FROM period WHERE market = 'bist'"
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        rows = conn.execute(q).fetchall()
    recs = [{"symbol": s, "grp": g, "months": int(m), "fy": int(fy), "period_end": pd.Timestamp(pe[:10]),
             **figures(g, json.loads(items))} for s, g, m, fy, pe, items in rows]
    return pd.DataFrame(recs)


def load_filings(settings: Settings) -> pd.DataFrame:
    """KAP "Finansal Rapor" notices: symbol and ``published_at`` (Istanbul local time)."""
    from .. import mysql_sink

    conn = mysql_sink.open_connection(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT symbol, published_at FROM disclosures "
                        "WHERE disclosure_class = 'FR' AND subject = 'Finansal Rapor'")
            rows = cur.fetchall()
    finally:
        conn.close()
    return pd.DataFrame(list(rows), columns=["symbol", "published_at"]).assign(
        published_at=lambda d: pd.to_datetime(d["published_at"]))


# --------------------------------------------------------------------------- when each report was public
def match_filings(periods: pd.DataFrame, filings: pd.DataFrame) -> pd.DataFrame:
    """``periods`` with ``published_at`` (the time the report counts as public) and ``matched``
    (True: dated by a KAP notice; False: no notice, ``MATCH_DAYS`` after the period end).
    Periods are walked in order per symbol and a notice found in a period's window is used once,
    so a late filer's report is never credited to an earlier period. The rules lean to dating a
    report too late rather than too early:

    * A period that follows a matched one (the quarter before), and a company's first period in
      the store: the first notice in its window, then the last of its cluster.
    * A period that does not (the quarter before is missing from the store, unmatched or dated
      late): the quarter before may still be pending, and its late notice would come first. So
      the *last* notice up to ``MIN_LAG_DAYS`` after the next quarter's end is used (later ones
      are the next quarter's own). In the IAS 29 transition 252 year-end 2023 reports were filed
      more than ``MATCH_DAYS`` after the period end, and their notice used to date the Q1 2024
      report weeks before the Q1 filing.
    * No notice in the window: the first later notice within ``LATE_DAYS`` (the report's late
      filing, or the next quarter's: either way it was not public before), else ``MATCH_DAYS``
      after the period end at 18:00, since no notice came by then. Such a notice is not used up,
      because it is usually the next quarter's own; if the next quarter was filed late as well,
      that quarter may be dated by it too early (two late filings in a row, rare). The legal
      deadlines (45-75 days) were the fallback before: in the IAS 29 transition, FY2023 to H1
      2024, 68-79 % of the matched filers filed after them."""
    by_sym = {s: np.sort(g["published_at"].to_numpy(dtype="datetime64[ns]")) for s, g in filings.groupby("symbol")}
    out = periods.sort_values(["symbol", "period_end"]).reset_index(drop=True)
    pub = np.empty(len(out), dtype="datetime64[ns]")
    matched = np.zeros(len(out), dtype=bool)
    day = np.timedelta64(1, "D")
    for sym, idx in out.groupby("symbol").indices.items():
        times = by_sym.get(sym, np.array([], dtype="datetime64[ns]"))
        last, prev_end, prev_ok = np.datetime64("NaT"), None, False
        for i in idx:
            end_ts = out.at[i, "period_end"]
            end = end_ts.to_datetime64()
            lo = end + MIN_LAG_DAYS * day
            if not np.isnat(last):
                lo = max(lo, last + np.timedelta64(1, "ns"))
            hi = end + MATCH_DAYS * day
            k = int(np.searchsorted(times, lo))
            follows = prev_end is None or (prev_ok and prev_end + pd.offsets.MonthEnd(3) == end_ts)
            j = -1
            if follows:
                if k < len(times) and times[k] <= hi:
                    j = int(np.searchsorted(times, times[k] + CLUSTER_DAYS * day, side="right")) - 1
            else:
                next_start = (end_ts + pd.offsets.MonthEnd(3)).to_datetime64() + MIN_LAG_DAYS * day
                k2 = int(np.searchsorted(times, min(hi, next_start), side="left")) - 1
                if k <= k2:
                    j = k2
            if j >= 0:
                pub[i], matched[i], last, prev_ok = times[j], True, times[j], True
            elif k < len(times) and times[k] <= end + LATE_DAYS * day:
                pub[i], matched[i], prev_ok = times[k], True, False
            else:
                pub[i], prev_ok = hi + np.timedelta64(CUTOFF_HOUR, "h"), False
            prev_end = end_ts
    out["published_at"], out["matched"] = pub, matched
    return out


def session_of(published: pd.Series | np.ndarray, sessions: pd.DatetimeIndex) -> np.ndarray:
    """Position of the first session at whose close a notice published at ``published`` counts:
    the same day before 18:00 (if that day is a session), otherwise the next session after it.
    ``len(sessions)`` for a notice after the last session."""
    ts = pd.DatetimeIndex(published)
    day = ts.normalize()
    key = day.where(ts.hour < CUTOFF_HOUR, day + pd.Timedelta(days=1))
    return np.asarray(sessions.searchsorted(key, side="left"))


# --------------------------------------------------------------------------- per-period figures
def period_metrics(rep: pd.DataFrame) -> pd.DataFrame:
    """Trailing-twelve-month flows, year-on-year comparisons and Piotroski signals per report.
    ``rep`` needs symbol, grp, fy, months, the figures and ``pos`` (availability session). The
    result keeps ``pos`` (the report itself) and adds ``ttm_pos``, ``yoy_pos``, ``sue_pos`` and
    ``fscore_pos``: the latest availability of every report the TTM, year-on-year, SUE and
    F-score figures use (NaN when one is missing; ``np.fmax`` skips a NaN only where the figure
    itself is then NaN)."""
    r = rep.set_index(["symbol", "fy", "months"]).sort_index()
    r = r[~r.index.duplicated(keep="last")]

    def at(fy_off: int, m_off: int = 0, months: int | None = None) -> pd.DataFrame:
        """The same symbol's report ``fy_off`` years and ``m_off`` months away (or at ``months``)."""
        sym, fy, mo = (r.index.get_level_values(i) for i in range(3))
        key = pd.MultiIndex.from_arrays([sym, fy + fy_off, (np.full(len(r), months) if months else mo + m_off)])
        return r.reindex(key).set_axis(r.index)

    prev_year, last_fy, prev_q, prev_year_q = at(-1), at(-1, months=12), at(0, m_off=-3), at(-1, m_off=-3)
    is_fy = r.index.get_level_values("months").to_numpy() == 12
    first_q = r.index.get_level_values("months").to_numpy() == 3
    has_prev = prev_year["pos"].notna().to_numpy()
    pos = r["pos"].to_numpy(dtype="float64")
    p_prev, p_fy = prev_year["pos"].to_numpy(dtype="float64"), last_fy["pos"].to_numpy(dtype="float64")
    out = pd.DataFrame(index=r.index)
    out["pos"] = pos
    for k in FLOWS:
        exact = (r[k] + last_fy[k] - prev_year[k]).to_numpy()
        out[k + "_ttm"] = np.where(is_fy, r[k], np.where(has_prev, exact, last_fy[k]))
    # np.fmax skips NaN: a missing earlier report leaves the value NaN anyway
    out["ttm_pos"] = np.where(is_fy, pos, np.fmax(pos, np.fmax(p_fy, np.where(has_prev, p_prev, np.nan))))
    out["yoy_pos"] = np.where(has_prev, np.fmax(pos, p_prev), np.nan)
    q_pos = np.fmax(prev_q["pos"].to_numpy(dtype="float64"), prev_year_q["pos"].to_numpy(dtype="float64"))
    out["sue_pos"] = np.where(first_q, out["yoy_pos"], np.fmax(out["yoy_pos"], q_pos))
    # the F-score also compares this TTM with last year's TTM: every report behind both must be out
    prev_ttm_pos = out["ttm_pos"].reindex(pd.MultiIndex.from_arrays(
        [r.index.get_level_values(0), r.index.get_level_values(1) - 1, r.index.get_level_values(2)])).to_numpy()
    out["fscore_pos"] = np.where(has_prev, np.fmax(np.fmax(out["yoy_pos"], out["ttm_pos"]), prev_ttm_pos), np.nan)
    for k in ("ta", "eq", "cap", "debt", "cash", "grp", "period_end"):
        out[k] = r[k]
    out["ebitda_ttm"] = out["op_ttm"] + out["da_ttm"]
    ta = r["ta"].where(r["ta"] > 0)
    out["asset_growth"] = r["ta"] / prev_year["ta"].where(prev_year["ta"] > 0) - 1
    out["sales_growth_yoy"] = r["rev"] / prev_year["rev"].where(prev_year["rev"] > 0) - 1
    out["ni_growth_yoy"] = (r["ni"] - prev_year["ni"]) / ta
    # single-quarter profit: the difference of two YTD figures of the same fiscal year
    ni_q = pd.Series(np.where(first_q, r["ni"], r["ni"] - prev_q["ni"]), index=r.index)
    ni_q_prev = pd.Series(np.where(first_q, prev_year["ni"], prev_year["ni"] - prev_year_q["ni"]), index=r.index)
    out["sue"] = (ni_q - ni_q_prev) / ta
    out["fscore"] = fscore(out, r, prev_year)
    return out.reset_index()


def fscore(cur: pd.DataFrame, r: pd.DataFrame, prev_year: pd.DataFrame) -> pd.Series:
    """Piotroski's nine signals as far as the statements allow, scored as the share of available
    signals that are true (NaN with fewer than ``MIN_FSCORE_SIGNALS``). Last year's ratios use
    last year's TTM, rebuilt from the same table. 'No new shares' is cash from rights issues
    (4CBC) over the last twelve months: paid-in capital also grows with bonus issues, which
    dilute nobody."""
    keyed = cur.reindex(pd.MultiIndex.from_arrays([cur.index.get_level_values(0), cur.index.get_level_values(1) - 1,
                                                   cur.index.get_level_values(2)])).set_axis(cur.index)
    ta, ta_p = r["ta"].where(r["ta"] > 0), prev_year["ta"].where(prev_year["ta"] > 0)
    roa, roa_p = cur["ni_ttm"] / ta, keyed["ni_ttm"] / ta_p
    cfo = cur["cfo_ttm"]
    lev, lev_p = r["debt"] / ta, prev_year["debt"] / ta_p
    cr, cr_p = r["ca"] / r["cl"].where(r["cl"] > 0), prev_year["ca"] / prev_year["cl"].where(prev_year["cl"] > 0)
    gm = cur["gp_ttm"] / cur["rev_ttm"].where(cur["rev_ttm"] > 0)
    gm_p = keyed["gp_ttm"] / keyed["rev_ttm"].where(keyed["rev_ttm"] > 0)
    at_, at_p = cur["rev_ttm"] / ta, keyed["rev_ttm"] / ta_p
    signals = [(roa, roa > 0), (cfo, cfo > 0), (roa - roa_p, roa > roa_p), (cfo - cur["ni_ttm"], cfo > cur["ni_ttm"]),
               (lev - lev_p, lev < lev_p), (cr - cr_p, cr > cr_p), (cur["issue_ttm"], cur["issue_ttm"] <= 0),
               (gm - gm_p, gm > gm_p), (at_ - at_p, at_ > at_p)]
    avail = sum(v.notna().astype(int) for v, _ in signals)
    true = sum((ok & v.notna()).astype(int) for v, ok in signals)
    return (true / avail).where(avail >= MIN_FSCORE_SIGNALS)


# --------------------------------------------------------------------------- onto the session grid
def latest_report(pos: np.ndarray, sym_col: np.ndarray, period_end: np.ndarray, n_sessions: int) -> np.ndarray:
    """Sessions x symbols array of row numbers: the report each stock's features come from at
    each close (-1: none). A report replaces the current one only if its period is newer."""
    ids = np.full((n_sessions, sym_col.max() + 1 if len(sym_col) else 0), -1, dtype=np.int64)
    order = np.lexsort((period_end, pos))
    best = {}
    for i in order:
        p, c = int(pos[i]), int(sym_col[i])
        if p >= n_sessions:
            continue
        if c in best and period_end[best[c]] >= period_end[i]:
            continue
        best[c] = i
        ids[p, c] = i
    # forward fill along sessions
    filled = pd.DataFrame(ids).replace(-1, np.nan).ffill().fillna(-1).to_numpy(dtype=np.int64)
    return filled


def place(ids: np.ndarray, values: np.ndarray, valid: np.ndarray | None = None) -> np.ndarray:
    """``values[ids]`` where a report is current (and ``valid``), NaN elsewhere."""
    out = np.full(ids.shape, np.nan, dtype="float64")
    ok = ids >= 0
    out[ok] = values[ids[ok]]
    if valid is not None:
        out[~valid] = np.nan
    return out


def build_from(periods: pd.DataFrame, filings: pd.DataFrame, sessions: pd.DatetimeIndex, symbols: pd.Index,
               mcap: pd.DataFrame, close: pd.DataFrame, p: pd.DataFrame, r: pd.DataFrame,
               index_ret: pd.Series) -> dict[str, pd.DataFrame]:
    """The features from plain inputs (so that tests can feed synthetic ones). ``mcap`` is market
    cap in lira where stored (NaN elsewhere, see ``market_cap``), ``p`` the adjusted price index,
    ``r`` daily stock returns, ``index_ret`` daily BIST100 returns."""
    n = len(sessions)
    rep = match_filings(periods[periods["symbol"].isin(symbols)], filings)
    rep["pos"] = session_of(rep["published_at"], sessions)
    met = period_metrics(rep)
    met = met[met["symbol"].isin(symbols)].reset_index(drop=True)
    col = symbols.get_indexer(met["symbol"])
    pe = met["period_end"].to_numpy(dtype="datetime64[ns]").astype("int64")
    pos = met["pos"].to_numpy(dtype="float64")
    pos = np.where(np.isnan(pos), n, pos).astype(np.int64)
    ids = np.full((n, len(symbols)), -1, dtype=np.int64)
    got = latest_report(pos, col, pe, n)
    ids[:, :got.shape[1]] = got
    # staleness: calendar days since the current report's availability session
    avail_day = sessions.to_numpy()[np.clip(pos, 0, n - 1)]
    today = sessions.to_numpy()[:, None]
    stale = np.zeros(ids.shape, dtype=bool)
    ok = ids >= 0
    age = np.zeros(ids.shape, dtype="timedelta64[ns]")
    age[ok] = (np.broadcast_to(today, ids.shape)[ok] - avail_day[ids[ok]])
    stale[ok] = age[ok] > np.timedelta64(MAX_STALE_DAYS, "D")
    ids = np.where(stale, -1, ids)
    row_no = np.arange(n)[:, None]

    def grid(name: str, pos_col: str | None = None) -> np.ndarray:
        v = met[name].to_numpy(dtype="float64")
        valid = None
        if pos_col is not None:                     # a derived figure that needs a later-known report
            p = met[pos_col].to_numpy(dtype="float64")
            p = np.where(np.isnan(p), np.inf, p)
            need = np.full(ids.shape, np.inf)
            need[ids >= 0] = p[ids[ids >= 0]]
            valid = ~(row_no < need)                # NaN (inf) never valid; before its availability not either
        return place(ids, v, valid)

    fin = met["grp"].isin(FINANCIAL_GROUPS).to_numpy(dtype="float64")
    cap = grid("cap")
    m = market_cap(mcap.reindex(index=sessions, columns=symbols), p.reindex(index=sessions, columns=symbols),
                   close.reindex(index=sessions, columns=symbols), cap)
    eq, ta = grid("eq"), grid("ta")
    ta = np.where(ta > 0, ta, np.nan)
    ni_ttm, rev_ttm, cfo_ttm = grid("ni_ttm", "ttm_pos"), grid("rev_ttm", "ttm_pos"), grid("cfo_ttm", "ttm_pos")
    gp_ttm, ebitda = grid("gp_ttm", "ttm_pos"), grid("ebitda_ttm", "ttm_pos")
    debt, cash = grid("debt"), grid("cash")
    is_fin = place(ids, fin)
    ev = m + debt - np.nan_to_num(cash)
    f: dict[str, np.ndarray] = {}
    f["bm"] = eq / m
    f["ep"] = ni_ttm / m
    f["sp"] = rev_ttm / m
    f["cfp"] = cfo_ttm / m
    f["ebitda_ev"] = np.where((ev > 0) & (is_fin == 0), ebitda / ev, np.nan)
    f["gp_a"] = np.where(is_fin == 0, gp_ttm / ta, np.nan)
    f["roe"] = ni_ttm / np.where(eq > 0, eq, np.nan)
    f["accruals"] = (ni_ttm - cfo_ttm) / ta
    f["asset_growth"] = grid("asset_growth", "yoy_pos")
    f["sales_growth_yoy"] = grid("sales_growth_yoy", "yoy_pos")
    f["ni_growth_yoy"] = grid("ni_growth_yoy", "yoy_pos")
    f["leverage"] = np.where(is_fin == 0, debt / ta, np.nan)
    f["fscore"] = grid("fscore", "fscore_pos")
    f["sue"] = grid("sue", "sue_pos")
    # sessions since the current report became available, and the market's reaction to it
    tau = np.full(ids.shape, -1, dtype=np.int64)
    tau[ids >= 0] = pos[ids[ids >= 0]]
    since = (row_no - tau).astype("float64")
    f["days_since_report"] = np.where(ids >= 0, since, np.nan)
    f["ear"] = place(ids, ear_values(pos, col, r.reindex(index=sessions, columns=symbols).to_numpy(dtype="float64"),
                                     index_ret.reindex(sessions).to_numpy(dtype="float64")),
                     (since >= 1) & (since <= EAR_VALID))
    f["is_financial"] = is_fin
    out = {}
    for k in NAMES:
        a = np.where(np.isfinite(f[k]), f[k], np.nan).astype("float32")
        out[k] = pd.DataFrame(a, index=sessions, columns=symbols)
    return out


def market_cap(stored: pd.DataFrame, p: pd.DataFrame, close: pd.DataFrame, cap: np.ndarray) -> np.ndarray:
    """Market cap at each close: the stored figure; after (or between) stored figures the last one
    moved with the adjusted price index; for a stock that never had one, close x paid-in capital
    of the current report (``cap``, sessions x symbols)."""
    st = stored.where(stored > 0).to_numpy(dtype="float64")
    pp = p.where(p > 0).to_numpy(dtype="float64")
    ratio = pd.DataFrame(st / pp).ffill().to_numpy()            # cap per unit of the price index, carried on
    chained = ratio * pp
    est = close.to_numpy(dtype="float64") * np.where(cap > 0, cap, np.nan)
    m = np.where(np.isfinite(st), st, np.where(np.isfinite(chained), chained, est))
    return np.where(m > 0, m, np.nan)


def ear_values(pos: np.ndarray, col: np.ndarray, r: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Per report: the sum of (stock return - BIST100 return) over sessions tau-1, tau, tau+1
    around its availability session tau. NaN if any of the three is missing."""
    n = r.shape[0]
    out = np.full(len(pos), np.nan)
    for i, (p, c) in enumerate(zip(pos, col)):
        if c < 0 or p < 1 or p + 1 >= n:
            continue
        x = r[p - 1:p + 2, c] - m[p - 1:p + 2]
        if np.isfinite(x).all():
            out[i] = x.sum()
    return out


def load_mcap(settings: Settings, sessions: pd.DatetimeIndex, symbols: pd.Index) -> pd.DataFrame:
    """``model_data.market_cap_try`` (history to 2025-11-21; NULL in the Yahoo updates) as sessions x symbols."""
    q = "SELECT symbol, date, market_cap_try FROM model_data WHERE date >= ? AND date <= ? AND market_cap_try > 0"
    with sqlite3.connect(f"file:{settings.market_sqlite_path}?mode=ro", uri=True) as conn:
        long = pd.read_sql_query(q, conn, params=[sessions[0].strftime("%Y-%m-%d"), sessions[-1].strftime("%Y-%m-%d") + "~"])
    long["date"] = pd.to_datetime(long["date"].astype(str).str[:10])
    long = long.drop_duplicates(["symbol", "date"], keep="last")
    return long.pivot(index="date", columns="symbol", values="market_cap_try").reindex(index=sessions, columns=symbols)


def build(settings: Settings, wide: dict, adj: dict) -> dict[str, pd.DataFrame]:
    """The block: statements from the local store, filing times from the serving database's
    ``disclosures`` (read only), stored market caps from the price history."""
    sessions, symbols = wide["close"].index, wide["close"].columns
    periods = load_periods(settings)
    filings = load_filings(settings)
    mcap = load_mcap(settings, sessions, symbols)
    idx = wide["index"]
    log.info("fundamentals: %d reports, %d KAP 'Finansal Rapor' notices", len(periods), len(filings))
    return build_from(periods, filings, sessions, symbols, mcap, wide["close"], adj["p"], adj["r"], idx / idx.shift(1) - 1)
