"""Ownership and KAP-event features: who holds the stock (custody, "takas") and what the company
has disclosed lately (KAP subject lines), as sessions x symbols frames for the v3 stock model.

Point in time is the whole difficulty here, so every value is placed on the first session at
whose close it was public:

* **Custody.** The file for custody date d is published the next morning (the 08:45 job), so it
  first counts at the close of the first session *after* d. It is carried forward for at most
  ``CUSTODY_MAX_AGE`` calendar days: the history is month-end only (2021-01 .. 2026-10, about
  300 stocks), so 45 days bridges one month and no more. Daily files exist from 2026-11-23.
  Levels carry the signal (repo study: fund share IC 0.10, t 7.2); changes do not, and
  ``foreign_chg_3m`` is kept only so the lab can confirm that.
* **KAP.** ``published_at`` is Istanbul local time to the second. A notice published before
  18:00 on a session day counts at that day's close; one at or after 18:00, or on a non-session
  day, counts at the close of the next session. Windows are trailing (rows t-k+1 .. t), never
  centred. The store begins on ``KAP_START`` (a Monday morning), so that session's intake (the
  evening and weekend before it) is incomplete: the features are NaN up to and including it, not
  zero, and a window that reaches back to it is NaN too.
* Event types come from KAP's own subject line, and for the generic "Özel Durum Açıklaması" and
  capital-increase notices from words of the summary line; not from the LLM labels.
  ``neg_news_llm_20`` is the one exception and is named so: its Grok scores were produced in
  November 2026 for the whole history, by a model whose training may include what happened
  afterwards, so it is only quasi point in time and must be tested apart from the rest.

AKD (inter-broker turnover) is not built: the monthly history on this host covers 2026-09 ..
2026-11 only (the 70-month table lives on another machine), too short to train on.
"""
from __future__ import annotations

import logging
import re
from datetime import date, time

import numpy as np
import pandas as pd

from ..config import Settings

log = logging.getLogger(__name__)

CUSTODY_COLS = {"fund_pct": "fund_pct", "foreign_pct": "foreign_pct", "top5_pct": "top5_pct", "hhi": "hhi",
                "foreign_chg_3m": "foreign_q3"}       # feature name -> takas_daily column
CUSTODY_MAX_AGE = 45                                  # calendar days a custody file stays usable
KAP_START = date(2021, 1, 4)                          # first stored disclosure (2021-01-04 08:59)
CUTOFF = time(18, 0)                                  # at or after this, a notice counts for the next session
NEG_SCORE = -0.15
BONUS_CAP = 250                                       # days_since_bonus is capped at one trading year
WINDOWS = {"n_disclosures_20": ("any", 20, "count"), "oda_20": ("oda", 20, "count"),
           "bonus_announced_60": ("bonus", 60, "flag"), "rights_60": ("rights", 60, "flag"),
           "buyback_60": ("buyback", 60, "flag"), "dividend_60": ("dividend", 60, "flag"),
           "contract_20": ("contract", 20, "count"), "lawsuit_60": ("lawsuit", 60, "flag"),
           "merger_60": ("merger", 60, "flag"), "neg_news_llm_20": ("neg_llm", 20, "count")}
KAP_NAMES = tuple(WINDOWS) + ("days_since_bonus",)
NAMES: tuple[str, ...] = tuple(CUSTODY_COLS) + KAP_NAMES

# KAP subject lines that are an event type by themselves
SUBJECTS = {
    "buyback": ("Payların Geri Alınmasına İlişkin Bildirim",),
    "dividend": ("Kar Payı Dağıtım İşlemlerine İlişkin Bildirim", "Kar Payı Bildirimi",
                 "Kar Payı Avansı Ödemesi İşlemlerine İlişkin Bildirim"),
    "contract": ("Yeni İş İlişkisi", "İhale Süreci / Sonucu", "Sözleşme İmzalanması"),
    "lawsuit": ("Ortaklık Aleyhine Dava Açılması veya Davaya İlişkin Gelişmeler", "İcra Takipleri"),
    "merger": ("Birleşme İşlemlerine İlişkin Bildirim", "Birleşmeye İlişkin Bildirim", "Devrolma İşlemlerine İlişkin Bildirim",
               "Bölünme İşlemlerine İlişkin Bildirim", "Finansal Duran Varlık Edinimi",
               "Pay Alım Teklifi Yoluyla Pay Toplanmasına İlişkin Bildirim", "Pay Alım Teklifi Bilgi Formu"),
}
# words of a generic "Özel Durum Açıklaması" (special situation) notice that name the same event types
ODA_WORDS = {
    "buyback": re.compile(r"geri alım"),
    "dividend": re.compile(r"k[aâ]r payı|temettü|k[aâ]r dağıtım"),
    "contract": re.compile(r"ihale|sipariş|iş ilişkisi|sözleşmes?i? imza"),
    "lawsuit": re.compile(r"\bdava|\bceza|icra takib|soruşturma|haciz"),
    "merger": re.compile(r"birleşme|devral|devrol|pay alım teklifi|edinim|(?:pay|hisse)\w*.{0,40}satın al"),
}
BONUS_WORDS = re.compile(r"bedelsiz|iç kaynak")
RIGHTS_WORDS = re.compile(r"bedelli|tahsisli|rüçhan|yeni pay alma")


def tr_lower(s: str) -> str:
    """Turkish-aware lower case (str.lower() turns "İ" into i + a combining dot, so "BEDELSİZ" would not match)."""
    return s.replace("İ", "i").replace("I", "ı").lower()


# --------------------------------------------------------------------------- timing
def kap_sessions(published: pd.Series, sessions: pd.DatetimeIndex) -> np.ndarray:
    """Row of the session at whose close each notice is first public; ``len(sessions)`` when that
    session is not in the frame. Before 18:00 on day d: the first session on or after d (d itself
    when it is a session); at or after 18:00: the first session after d."""
    ts = pd.to_datetime(published)
    day = ts.dt.normalize()
    late = (ts - day) >= pd.Timedelta(hours=CUTOFF.hour, minutes=CUTOFF.minute)
    first = day + pd.to_timedelta(late.astype(int), unit="D")
    return sessions.normalize().searchsorted(first.to_numpy(), side="left")


def custody_sessions(custody_date: pd.Series, sessions: pd.DatetimeIndex) -> np.ndarray:
    """Row of the first session strictly after the custody date (the file is out the next morning)."""
    d = pd.to_datetime(custody_date).dt.normalize()
    return sessions.normalize().searchsorted(d.to_numpy(), side="right")


# --------------------------------------------------------------------------- custody
def custody_frames(rows: pd.DataFrame, sessions: pd.DatetimeIndex, symbols: pd.Index,
                   max_age: int = CUSTODY_MAX_AGE) -> dict[str, pd.DataFrame]:
    """``rows``: symbol, trade_date (custody date) and the takas_daily columns of ``CUSTODY_COLS``.
    Each value is placed on its first usable session, carried forward, and dropped once its custody
    date is more than ``max_age`` calendar days older than the session."""
    n, m = len(sessions), len(symbols)
    out = {name: np.full((n, m), np.nan) for name in CUSTODY_COLS}
    asof = np.full((n, m), np.nan)                       # custody date (as days) of the value in each cell
    col = symbols.get_indexer(rows["symbol"])
    pos = custody_sessions(rows["trade_date"], sessions)
    ok = (col >= 0) & (pos < n)
    r = rows.loc[ok].assign(_c=col[ok], _p=pos[ok], _d=pd.to_datetime(rows.loc[ok, "trade_date"]))
    r = r.sort_values("_d").drop_duplicates(["_p", "_c"], keep="last")   # two files landing on one session: the newer
    days = (r["_d"].to_numpy().astype("datetime64[D]").astype("int64")).astype("float64")
    asof[r["_p"].to_numpy(), r["_c"].to_numpy()] = days
    for name, src in CUSTODY_COLS.items():
        out[name][r["_p"].to_numpy(), r["_c"].to_numpy()] = pd.to_numeric(r[src], errors="coerce").to_numpy()
    asof_f = pd.DataFrame(asof).ffill().to_numpy()
    session_days = sessions.normalize().to_numpy().astype("datetime64[D]").astype("int64").astype("float64")
    fresh = (session_days[:, None] - asof_f) <= max_age
    res = {}
    for name, a in out.items():
        # carry the newest file's value (NaN included: a blank 3-month change must not show an older one)
        filled = pd.DataFrame(np.where(~np.isnan(asof), np.nan_to_num(a, nan=np.inf), np.nan)).ffill().to_numpy().copy()
        filled[np.isinf(filled)] = np.nan
        res[name] = pd.DataFrame(np.where(fresh, filled, np.nan), index=sessions, columns=symbols).astype("float32")
    return res


# --------------------------------------------------------------------------- KAP events
def kap_tags(subject: pd.Series, text: pd.Series) -> pd.DataFrame:
    """Boolean event-type columns for each notice, from its subject line and summary text."""
    subj = subject.fillna("").astype(str)
    low = text.fillna("").astype(str).map(tr_lower)
    oda = subj.str.startswith("Özel Durum Açıklaması")
    # "Sermaye Artırımı - Azaltımı ..." and "Sermaye Artırımı veya Azaltımı Bildirimi", but not
    # "Sermaye Artırımından Elde Edilecek - Edilen Fonun Kullanımına İlişkin Rapor": that is the
    # periodic use-of-proceeds report, filed months or years after the issue, and its "bedelli"
    # would raise rights_60 on a date where nothing was announced
    cap = subj.str.startswith("Sermaye Artırımı ")
    sermaye = low.str.contains("sermaye", regex=False)
    tags = {"any": pd.Series(True, index=subj.index), "oda": oda}
    for k, subjects in SUBJECTS.items():
        tags[k] = subj.isin(subjects) | (oda & low.str.contains(ODA_WORDS[k]))
    tags["bonus"] = (cap | (oda & sermaye)) & low.str.contains(BONUS_WORDS)
    tags["rights"] = (cap | (oda & sermaye)) & low.str.contains(RIGHTS_WORDS)
    return pd.DataFrame(tags)


def kap_frames(rows: pd.DataFrame, sessions: pd.DatetimeIndex, symbols: pd.Index,
               start: date = KAP_START) -> dict[str, pd.DataFrame]:
    """``rows``: symbol, published_at, subject, text, llm_score (NaN when unscored). Trailing
    counts / flags per session, NaN up to and including the session of ``start`` (its intake began
    before the store did) and wherever the window reaches back past that."""
    n, m = len(sessions), len(symbols)
    # The first session whose whole intake (18:00 of the previous session .. 18:00 of this one,
    # weekends and holidays included) lies inside the store: strictly after the store's first day.
    # On that first day itself the evening and weekend notices before it are missing, so a count
    # there would be too low, not unknown.
    first = int(sessions.normalize().searchsorted(pd.Timestamp(start), side="right"))
    tags = kap_tags(rows["subject"], rows["text"])
    tags["neg_llm"] = pd.to_numeric(rows["llm_score"], errors="coerce").lt(NEG_SCORE).to_numpy()
    col = symbols.get_indexer(rows["symbol"])
    pos = kap_sessions(rows["published_at"], sessions)
    ok = (col >= 0) & (pos < n) & (pos >= first)
    counts = {}
    for k in tags.columns:
        c = np.zeros((n, m))
        sel = ok & tags[k].to_numpy()
        np.add.at(c, (pos[sel], col[sel]), 1.0)
        c[:first] = np.nan                                # before the store begins: unknown, not "no news"
        counts[k] = pd.DataFrame(c, index=sessions, columns=symbols)
    res = {}
    for name, (k, w, kind) in WINDOWS.items():
        s = counts[k].rolling(w, min_periods=w).sum()      # rows t-w+1 .. t only
        res[name] = (s > 0).astype("float64").where(s.notna()) if kind == "flag" else s
    # sessions since the newest bonus-issue notice, capped; "none yet" is known only once the store covers the cap
    rowno = np.arange(n, dtype="float64")[:, None]
    last = pd.DataFrame(np.where(counts["bonus"].to_numpy() > 0, rowno, np.nan)).ffill().to_numpy()
    since = np.minimum(rowno - last, BONUS_CAP)
    covered = (rowno - first) >= BONUS_CAP
    since = np.where(np.isnan(last), np.where(covered, float(BONUS_CAP), np.nan), since)
    since[:first] = np.nan
    res["days_since_bonus"] = pd.DataFrame(since, index=sessions, columns=symbols)
    return {k: res[k].astype("float32") for k in KAP_NAMES}


# --------------------------------------------------------------------------- loading
def load_custody(conn) -> pd.DataFrame:
    cols = ", ".join(sorted(set(CUSTODY_COLS.values())))
    return pd.read_sql_query(f"SELECT symbol, trade_date, {cols} FROM takas_daily", conn)


def load_kap(conn) -> pd.DataFrame:
    """One row per (notice, stock). The summary line (and the rare stored notice text) is read only
    where the words decide the type: special situations and capital increases."""
    return pd.read_sql_query(
        "SELECT d.symbol, d.published_at, d.subject, "
        "CASE WHEN d.subject LIKE 'Özel Durum%%' OR d.subject LIKE 'Sermaye Artırımı %%' "
        "THEN CONCAT(COALESCE(d.summary, ''), ' ', LEFT(COALESCE(d.body, ''), 2000)) ELSE '' END AS text, "
        "s.score AS llm_score FROM disclosures d "
        "LEFT JOIN disclosure_sentiment s ON s.disclosure_id = d.disclosure_id AND s.provider = 'xai'", conn)


def build(settings: Settings, wide: dict, adj: dict) -> dict[str, pd.DataFrame]:
    """All ownership and KAP features on ``wide``'s grid, blank on days a stock has no price."""
    import warnings

    from .. import mysql_sink

    sessions, symbols = wide["close"].index, wide["close"].columns
    conn = mysql_sink.open_connection(settings)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)     # pandas prefers SQLAlchemy; plain DBAPI reads fine
            custody, kap = load_custody(conn), load_kap(conn)
    finally:
        conn.close()
    log.info("ownership: %d custody rows, %d KAP rows", len(custody), len(kap))
    out = custody_frames(custody, sessions, symbols)
    out.update(kap_frames(kap, sessions, symbols))
    listed = adj["p"].notna().reindex(index=sessions, columns=symbols, fill_value=False)
    return {k: out[k].where(listed).astype("float32") for k in NAMES}
