"""Investment funds: what each fund holds, how big it is, how it did.

Two public sources, both read politely (the project's honest User-Agent, spaced requests, every
reply stored so nothing is asked twice):

* **KAP monthly "Portföy Dağılım Raporu"**: a PDF every fund files in the first days of the month,
  in the layout of its company's accounting software (``fund_reports`` reads six; a few companies
  file pictures of pages, read by ``fund_ocr``). It carries the net asset value, the unit price
  with its monthly / year-to-date / one-year change, cash in and out, and the portfolio line by
  line. This is where holdings come from. Hedge ("serbest") funds file one a week. A fund sold
  only to qualified investors may file a note instead of a report: it is exempt.

      list         POST /tr/api/disclosure/funds/byCriteria   {"fromDate", "toDate", "fundTypeList": ["YF"]}   (asked a day at a time)
      attachments  GET  /tr/api/notification/attachment-detail/{disclosureIndex}                             (the files and the filer's note)
      file         GET  /tr/api/file/download/{objId}         (the PDF arrives wrapped as a Java byte array)

* **TEFAS public returns page** (/tr/fon-getirileri): one HTML page with every fund's return over
  1 month ... 5 years, its umbrella type and risk value. The site's /api/ is closed to robots
  (robots.txt) and is not used.

Everything lands in a local SQLite store (``data/market/funds.db``) with the PDFs kept, so the
parser can be improved without downloading again; ``load_serving_db`` copies what the app shows
into MySQL.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import zlib
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Settings, get_settings
from .fund_reports import en_number, fold, looks_like_report, number, parse_report, pdf_text, tr_number, unwrap_pdf  # noqa: F401 - the parser lives in its own module
from .kap_live import KapLiveClient, KapRateLimited, parse_kap_time

log = logging.getLogger(__name__)

REPORT_SUBJECT = "PORTFOY DAGILIM RAPORU"
NO_FILE = "no PDF attachment"     # how a disclosure without a file is recorded in ``failed``
FUND_TYPES = ("YF",)              # KAP's code for investment funds; "EYF" would be pension funds
# Funds that cannot hold BIST shares in any size worth reading: skipped by the default plan.
NOT_EQUITY = ("PARA PIYASASI", "BORCLANMA ARAC", "KISA VADELI", "DOVIZ", "EUROBOND", "ALTIN", "GUMUS",
              "KIYMETLI MADEN", "KIRA SERTIFIKA", "FON SEPETI", "YABANCI", "REPO")
# Fetch order when everything cannot be had at once: the funds a stock investor asks about first.
# Hedge ("serbest") funds come last: there are about 1,300 of them and most hold no shares.
PRIORITY = ("HISSE", "DEGISKEN", "KATILIM", "KARMA", "SERBEST")

SCHEMA = """
CREATE TABLE IF NOT EXISTS disclosure (       -- period_no: the month (1-12) of a monthly report, KAP's week number of a weekly one
    idx INTEGER PRIMARY KEY, code TEXT NOT NULL, title TEXT, year INTEGER, period_no INTEGER,
    published_at TEXT, listed_at TEXT NOT NULL, kind TEXT);                    -- kind: 'month' or 'week'
CREATE TABLE IF NOT EXISTS listed_day (day TEXT PRIMARY KEY, at TEXT NOT NULL);   -- days whose listing was taken once they were over
CREATE TABLE IF NOT EXISTS raw (
    idx INTEGER PRIMARY KEY, file_name TEXT, pdf BLOB NOT NULL, fetched_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS extracted (idx INTEGER PRIMARY KEY, body BLOB NOT NULL);   -- the PDF's text: extraction is the slow step
CREATE TABLE IF NOT EXISTS extracted_fine (idx INTEGER PRIMARY KEY, body BLOB NOT NULL);   -- its second reading, made when the first does not parse
CREATE TABLE IF NOT EXISTS failed (idx INTEGER PRIMARY KEY, reason TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS report (
    code TEXT NOT NULL, period TEXT NOT NULL, idx INTEGER NOT NULL, name TEXT, founder TEXT, manager TEXT,
    period_end TEXT, period_kind TEXT, nav REAL, units REAL, price REAL, prev_price REAL, r_period REAL,
    r_ytd REAL, r_1y REAL, inflow REAL, outflow REAL, portfolio_value REAL, inception TEXT,
    PRIMARY KEY (code, period)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS holding (
    code TEXT NOT NULL, period TEXT NOT NULL, kind TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT, isin TEXT,
    nominal REAL, value REAL, pct_portfolio REAL, pct_total REAL,
    PRIMARY KEY (code, period, kind, symbol)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS asset (
    code TEXT NOT NULL, period TEXT NOT NULL, class TEXT NOT NULL, pct REAL,
    PRIMARY KEY (code, period, class)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS tefas (
    as_of TEXT NOT NULL, code TEXT NOT NULL, name TEXT, umbrella TEXT, r1m REAL, r3m REAL, r6m REAL, rytd REAL,
    r1y REAL, r3y REAL, r5y REAL, risk INTEGER, status TEXT, PRIMARY KEY (as_of, code)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_holding_symbol ON holding(symbol, period);
CREATE INDEX IF NOT EXISTS idx_disclosure_published ON disclosure(published_at);
"""


def connect(settings: Settings, readonly: bool = False) -> sqlite3.Connection:
    path = Path(settings.funds_db_path)
    if readonly:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=120)
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
        except sqlite3.OperationalError:                # a writer was killed mid-transaction: its journal must be rolled back,
            conn.close()                                # which a read-only connection may not do. One writable open settles it.
            sqlite3.connect(path, timeout=120).execute("SELECT COUNT(*) FROM sqlite_master").fetchall()
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=120)
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=120)
    conn.executescript(SCHEMA)
    if "kind" not in {r[1] for r in conn.execute("PRAGMA table_info(disclosure)")}:
        # A store from before the listing kept the report's kind and the days it has covered: a
        # number above 12 can only be a week, and a day listed after it ended was listed whole.
        conn.execute("ALTER TABLE disclosure ADD COLUMN kind TEXT")
        conn.execute("UPDATE disclosure SET kind = CASE WHEN period_no > 12 THEN 'week' ELSE 'month' END")
        conn.execute("""INSERT OR IGNORE INTO listed_day (day, at)
                        SELECT substr(published_at, 1, 10), MIN(listed_at) FROM disclosure
                         WHERE published_at IS NOT NULL AND substr(listed_at, 1, 10) > substr(published_at, 1, 10) GROUP BY 1""")
        conn.commit()
    return conn


# --------------------------------------------------------------------------- KAP
class KapFunds:
    """The three KAP calls the fund reports need, through the project's throttled client."""

    def __init__(self, settings: Settings, client: KapLiveClient | None = None):
        self.client = client or KapLiveClient(settings)
        self.base = self.client.list_url.rsplit("/disclosure/", 1)[0]

    def list_reports(self, start: date, end: date) -> list[dict]:
        """Portfolio reports published between two days (asked a day at a time: the list is capped)."""
        out, day = [], start
        while day <= end:
            payload = {"fromDate": day.isoformat(), "toDate": day.isoformat(), "fundTypeList": list(FUND_TYPES)}
            data = self.client._request("POST", f"{self.base}/disclosure/funds/byCriteria", json=payload,
                                        headers={"Accept": "application/json"}).json()
            rows = [d for d in (data if isinstance(data, list) else []) if fold(d.get("subject") or "").strip() == REPORT_SUBJECT]
            log.info("KAP funds %s: %d portfolio reports", day, len(rows))
            out.extend(rows)
            day += timedelta(days=1)
        return out

    def detail(self, idx: int) -> tuple[list[dict], str]:
        """A disclosure's PDF attachments and the text of its explanation field. A disclosure can
        carry two files (the report and an annex with its transaction lists) or none at all: funds
        sold only to qualified investors are exempt from the report and say so in that field."""
        data = self.client._request("GET", f"{self.base}/notification/attachment-detail/{idx}",
                                    headers={"Accept": "application/json"}).json()
        d = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
        pdfs = [f for f in (d.get("attachments") or []) if str(f.get("fileExtension") or "").lower() == "pdf"]
        return pdfs, explanation_text(d.get("disclosureBody"))

    def download(self, obj_id: str) -> bytes:
        return unwrap_pdf(self.client._request("GET", f"{self.base}/file/download/{obj_id}").content)


def explanation_text(body) -> str:
    """What the filer typed into a disclosure's explanation field (the form around it is dropped)."""
    html = "\n".join(str(b) for b in body) if isinstance(body, list) else str(body or "")
    m = re.search(r'class="text-block-value"[^>]*>(.*?)</div>', html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", m.group(1)) if m else ""
    return re.sub(r"\s+", " ", text.replace("&nbsp;", " ")).strip()[:240]


def report_file(kap, pdfs: list[dict]) -> tuple[dict | None, bytes | None]:
    """The attachment that is the report. With one file there is nothing to choose; with several,
    the first whose opening page reads like a report (the others are annexes), else the first."""
    files = [(att, kap.download(att["objId"])) for att in pdfs]
    if len(files) > 1:
        for att, pdf in files:
            if looks_like_report(pdf):
                return att, pdf
    return files[0] if files else (None, None)


def record_listing(conn: sqlite3.Connection, rows: list[dict]) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    for d in rows:
        code, idx = str(d.get("fundCode") or "").strip().upper(), int(d.get("disclosureIndex") or 0)
        published = parse_kap_time(d.get("publishDate"))
        if not idx or not re.fullmatch(r"[A-Z0-9]{3}", code):
            continue
        number_, rule = int(d.get("period") or 0) or None, fold(d.get("ruleType") or "")       # "10. Ay", "43. Hafta"
        said = "week" if "HAFTA" in rule else "month" if re.search(r"\bAY\b", rule) else None
        kind = said or ("week" if (number_ or 0) > 12 else "month")
        cur = conn.execute("INSERT OR IGNORE INTO disclosure (idx, code, title, year, period_no, published_at, listed_at, kind) VALUES (?,?,?,?,?,?,?,?)",
                           (idx, code, d.get("kapTitle") or "", int(d.get("year") or 0) or None, number_,
                            published.isoformat() if published else None, now, kind))
        if not cur.rowcount and said:                   # a row from before the kind was kept, guessed from its number
            conn.execute("UPDATE disclosure SET kind = ? WHERE idx = ? AND kind IS NOT ?", (said, idx, said))
        n += cur.rowcount
    conn.commit()
    return n


def list_days(conn: sqlite3.Connection, kap: KapFunds, start: date, end: date, today: date | None = None) -> int:
    """Record KAP's listing for every day of a range that has not been listed whole yet (one request
    a day). A day is listed for good once it is over; today is asked again by every run."""
    today = today or date.today()
    have = {r[0] for r in conn.execute("SELECT day FROM listed_day WHERE day BETWEEN ? AND ?", (start.isoformat(), end.isoformat()))}
    new, day = 0, start
    while day <= min(end, today):
        if day.isoformat() not in have:
            new += record_listing(conn, kap.list_reports(day, day))
            if day < today:
                conn.execute("INSERT OR REPLACE INTO listed_day (day, at) VALUES (?,?)", (day.isoformat(), datetime.now().isoformat(timespec="seconds")))
                conn.commit()
        day += timedelta(days=1)
    return new


def is_equity_fund(title: str) -> bool:
    t = re.sub(r"\s+", " ", fold(title))
    return not any(x in t for x in NOT_EQUITY)


def period_disclosures(conn: sqlite3.Connection, period: str) -> list[tuple[int, str, str]]:
    """``(idx, code, title)`` of the listed reports of a month: the newest disclosure of each fund.

    Most funds file one report a month. Hedge ("serbest") funds file one a week, numbered by KAP's
    own week count. Their month closes with its last full week (the one ending on the month's last
    Friday: a week that runs into the next month is that month's first). Which number that week
    carries is read off the listing instead of being computed: it is the one most weekly filers
    report in the days after that Friday. Both kinds are taken from the month's listing window only."""
    y, m = (int(x) for x in period.split("-"))
    start, end = listing_window(period)
    lo, hi = start.isoformat(), (end + timedelta(days=1)).isoformat()
    newest = """idx = (SELECT MAX(x.idx) FROM disclosure x
                        WHERE x.code = d.code AND x.year = d.year AND x.period_no = d.period_no AND x.kind IS d.kind)"""
    rows = conn.execute(
        f"""SELECT idx, code, title FROM disclosure d WHERE kind = 'month' AND year = ? AND period_no = ? AND {newest}
               AND (published_at IS NULL OR (published_at >= ? AND published_at < ?))""", (y, m, lo, hi)).fetchall()
    after = closing_friday(period) + timedelta(days=1)
    week = conn.execute(
        """SELECT year, period_no FROM disclosure WHERE kind = 'week' AND published_at >= ? AND published_at < ?
            GROUP BY year, period_no ORDER BY COUNT(*) DESC LIMIT 1""", (after.isoformat(), (after + timedelta(days=8)).isoformat())).fetchone()
    if week:
        rows += conn.execute(
            f"""SELECT idx, code, title FROM disclosure d WHERE kind = 'week' AND year = ? AND period_no = ?
                   AND published_at >= ? AND published_at < ? AND {newest}""", (week[0], week[1], after.isoformat(), hi)).fetchall()
    return rows


def report_status(conn: sqlite3.Connection, period: str) -> dict[str, str] | None:
    """Why a fund has no portfolio for the month, for every fund that filed a report this store did
    not read: ``unread`` (a file came; no known layout, or a scan), ``exempt`` (filed a note instead
    of a report: funds sold only to qualified investors need not publish one), ``no_file`` (filed
    without an attachment and without saying why), ``pending`` (filed, not downloaded yet),
    ``skipped`` (filed, left out on purpose: the default plan does not take the fund types that
    hold no shares). A fund missing from the result filed nothing in the listing window. None when
    the month's listing was never recorded, so nothing can be said."""
    listed = period_disclosures(conn, period)
    if not listed:
        return None
    files = {r[0] for r in conn.execute("SELECT idx FROM raw")}
    failed = dict(conn.execute("SELECT idx, reason FROM failed"))
    read = {r[0] for r in conn.execute("SELECT code FROM report WHERE period = ?", (period,))}
    order = ("unread", "exempt", "no_file", "pending", "skipped")
    out: dict[str, str] = {}
    for idx, code, title in listed:
        if code in read:
            continue
        status = ("unread" if idx in files else ("exempt" if "MUAF" in fold(failed[idx] or "") else "no_file") if idx in failed
                  else "pending" if is_equity_fund(title or "") else "skipped")
        if code not in out or order.index(status) < order.index(out[code]):      # a fund with two filings: the one that got furthest
            out[code] = status
    return out


def newest_month(conn: sqlite3.Connection, periods) -> str | None:
    """The newest month among the stored reports' months: the latest one KAP has listed reports for.
    A hedge fund's weekly file can carry the prices of the next month's first days, and one such
    report must not make that month the newest for every fund. Without any listing: the latest."""
    months = sorted(set(periods), reverse=True)
    return next((p for p in months if period_disclosures(conn, p)), months[0] if months else None)


def plan(conn: sqlite3.Connection, period: str, everything: bool = False, limit: int | None = None) -> list[tuple[int, str]]:
    """Listed reports of a month that are not stored yet (see ``period_disclosures``), the funds a
    stock investor asks about first. ``everything`` also takes money-market, FX, gold and foreign
    funds."""
    done = {r[0] for r in conn.execute("SELECT idx FROM raw")} | {r[0] for r in conn.execute("SELECT idx FROM failed")}
    rows = [r for r in period_disclosures(conn, period) if r[0] not in done]
    if not everything:
        rows = [r for r in rows if is_equity_fund(r[2])]

    def rank(title: str) -> int:
        t = fold(title)
        return next((i for i, word in enumerate(PRIORITY) if word in t), len(PRIORITY))

    rows.sort(key=lambda r: (rank(r[2]), r[1]))
    return [(r[0], r[1]) for r in rows[:limit]]


def store_report(conn: sqlite3.Connection, idx: int, parsed: dict) -> None:
    code, period = parsed["code"], parsed["period"]
    old = conn.execute("SELECT idx, period_end FROM report WHERE code = ? AND period = ?", (code, period)).fetchone()
    if old and (old[1] or "") > (parsed.get("period_end") or ""):
        return                                          # a later week of the same month is already stored
    conn.execute("DELETE FROM holding WHERE code = ? AND period = ?", (code, period))
    conn.execute("DELETE FROM asset WHERE code = ? AND period = ?", (code, period))
    conn.execute(
        """INSERT OR REPLACE INTO report (code, period, idx, name, founder, manager, period_end, period_kind, nav, units, price,
               prev_price, r_period, r_ytd, r_1y, inflow, outflow, portfolio_value, inception)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, period, idx, parsed.get("name"), parsed.get("founder"), parsed.get("manager"), parsed.get("period_end"),
         parsed.get("period_kind"), parsed.get("nav"), parsed.get("units"), parsed.get("price"), parsed.get("prev_price"),
         parsed.get("r_period"), parsed.get("r_ytd"), parsed.get("r_1y"), parsed.get("inflow"), parsed.get("outflow"),
         parsed.get("portfolio_value"), parsed.get("inception")))
    conn.executemany(
        "INSERT OR REPLACE INTO holding (code, period, kind, symbol, name, isin, nominal, value, pct_portfolio, pct_total) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(code, period, h["kind"], h["symbol"], h["name"], h["isin"], h["nominal"], h["value"], h["pct_portfolio"], h["pct_total"])
         for h in parsed["holdings"]])
    conn.executemany("INSERT OR REPLACE INTO asset (code, period, class, pct) VALUES (?,?,?,?)",
                     [(code, period, k, v) for k, v in parsed["assets"].items()])


def fetch_reports(settings: Settings, tasks: list[tuple[int, str]], kap: KapFunds | None = None,
                  max_consecutive_failures: int = 10, read: bool = True, deadline: float | None = None) -> dict:
    """Download and parse the given reports. Stops when KAP keeps refusing or the downloads keep
    failing; a report that arrives but cannot be read (another layout, no file attached) is recorded
    and the run goes on: a company's funds sit next to each other in the plan and all share a layout.

    ``read=False`` only stores the files: reading a PDF takes as long as fetching it, so a large
    backlog is quicker fetched first and read afterwards on several processes (``extract_texts``,
    then ``reparse``).

    ``deadline`` (a ``time.time()``): no report is started after it. What was not asked for is
    counted under ``left`` and waits for the next run, like everything a stop leaves behind;
    ``stopped`` says why a run ended early because of the source, ``paused`` that its time was up."""
    kap = kap or KapFunds(settings)
    conn = connect(settings)
    tickers, closes = (known_tickers(settings), market_closes(settings)) if read else (None, None)
    done = failed = streak = asked = 0
    why: dict = {}
    t0 = time.time()
    try:
        for n, (idx, code) in enumerate(tasks, 1):
            if deadline is not None and time.time() >= deadline:
                why = {"paused": "the time limit"}
                log.info("fund reports: the time is up after %d of %d, the rest is left for the next run", asked, len(tasks))
                break
            asked = n
            now = datetime.now().isoformat(timespec="seconds")

            def unread(reason: str) -> None:
                conn.execute("INSERT OR REPLACE INTO failed (idx, reason, at) VALUES (?,?,?)", (idx, f"{code}: {reason}"[:300], now))
                log.warning("fund report %s (%s) not read: %s", idx, code, reason)

            try:                                          # 1. the file: a failure here may be the source's or the network's
                pdfs, note = kap.detail(idx)
                att, pdf = report_file(kap, pdfs)
                streak = 0
            except KapRateLimited:
                log.warning("KAP rate limit: stopping after %d reports, the rest is left for the next run", done)
                asked, why = n - 1, {"stopped": "KAP said to slow down (rate limit)"}
                break
            except Exception as e:  # noqa: BLE001 - retried by the next run: nothing is recorded for it
                failed, streak = failed + 1, streak + 1
                log.warning("fund report %s (%s) could not be fetched: %r", idx, code, e)
                if streak >= max_consecutive_failures:
                    log.error("%d downloads failed in a row: stopping", streak)
                    why = {"stopped": f"{streak} downloads failed in a row"}
                    break
                continue
            if pdf is None:
                failed += 1
                unread(NO_FILE + (f"; note: {note}" if note else ""))
                continue
            conn.execute("INSERT OR REPLACE INTO raw (idx, file_name, pdf, fetched_at) VALUES (?,?,?,?)",
                         (idx, att.get("fileName"), zlib.compress(pdf, 6), now))
            if not read:
                done += 1
            else:
                try:                                      # 2. its content
                    text = pdf_text(pdf)
                    conn.execute("INSERT OR REPLACE INTO extracted (idx, body) VALUES (?,?)", (idx, zlib.compress(text.encode("utf-8"), 6)))
                    conn.execute("DELETE FROM extracted_fine WHERE idx = ?", (idx,))
                    store_report(conn, idx, read_stored(conn, idx, code, tickers, closes))
                    done += 1
                except Exception as e:  # noqa: BLE001 - one unreadable report must not stop the run
                    failed += 1
                    unread(repr(e))
            conn.commit()                               # after every report: an open write would hold up the text and OCR jobs running beside it
            if n % 25 == 0:
                rate = (time.time() - t0) / n
                log.info("fund reports %d/%d (%.1fs each, eta %.0f min) last %s", n, len(tasks), rate, rate * (len(tasks) - n) / 60, code)
        conn.commit()
    finally:
        conn.close()
    return {"requested": len(tasks), "stored": done, "failed": failed, "seconds": round(time.time() - t0, 1),
            **({"left": len(tasks) - asked} if asked < len(tasks) else {}), **why}


def listed_period(conn: sqlite3.Connection, idx: int) -> str | None:
    """The month KAP's listing gives for a monthly report ("YYYY-MM"); None for weekly ones, whose
    number is a week count."""
    row = conn.execute("SELECT year, period_no, kind FROM disclosure WHERE idx = ?", (idx,)).fetchone()
    return f"{row[0]}-{row[1]:02d}" if row and row[0] and row[1] and row[2] != "week" and 1 <= row[1] <= 12 else None


def listed_week_end(conn: sqlite3.Connection, idx: int) -> str | None:
    """The Friday a weekly report's week number stands for, for the files that print only
    "43. hafta". KAP counts the weeks from the year's first Monday (week 43 of 2026 ends on 30
    October). A report is filed in the days after its week: where the count does not lead to a
    Friday shortly before the publication, the Friday before the publication is taken."""
    row = conn.execute("SELECT year, period_no, published_at, kind FROM disclosure WHERE idx = ?", (idx,)).fetchone()
    if not row or row[3] != "week" or not row[0] or not row[1]:
        return None
    jan1 = date(row[0], 1, 1)
    friday = jan1 + timedelta(days=(7 - jan1.weekday()) % 7 + 7 * (row[1] - 1) + 4)
    if row[2]:
        published = date.fromisoformat(row[2][:10])
        if not 0 < (published - friday).days <= 21:
            friday = published - timedelta(days=(published.weekday() - 4) % 7 or 7)
    return friday.isoformat()


def report_text(conn: sqlite3.Connection, idx: int) -> str:
    """The text of a stored report: kept from the first extraction, since reading a PDF takes seconds."""
    row = conn.execute("SELECT body FROM extracted WHERE idx = ?", (idx,)).fetchone()
    if row:
        return zlib.decompress(row[0]).decode("utf-8")
    text = pdf_text(zlib.decompress(conn.execute("SELECT pdf FROM raw WHERE idx = ?", (idx,)).fetchone()[0]))
    conn.execute("INSERT OR REPLACE INTO extracted (idx, body) VALUES (?,?)", (idx, zlib.compress(text.encode("utf-8"), 6)))
    return text


SCAN_CHARS = 200            # a file with less text than this is a scan (page numbers at most)


def fine_text(conn: sqlite3.Connection, idx: int) -> str:
    """The second, finer reading of a stored file (see ``pdf_text``): made the first time the plain
    text does not parse, then kept. Written at once, so a long run holds no lock on the store."""
    row = conn.execute("SELECT body FROM extracted_fine WHERE idx = ?", (idx,)).fetchone()
    if row:
        return zlib.decompress(row[0]).decode("utf-8")
    try:
        text = pdf_text(zlib.decompress(conn.execute("SELECT pdf FROM raw WHERE idx = ?", (idx,)).fetchone()[0]), fine=True)
    except Exception as e:  # noqa: BLE001 - a file the reader chokes on has no second reading
        log.warning("fund report %s: no fine reading: %r", idx, e)
        text = ""
    conn.execute("INSERT OR REPLACE INTO extracted_fine (idx, body) VALUES (?,?)", (idx, zlib.compress(text.encode("utf-8"), 6)))
    conn.commit()
    return text


def known_isins(conn: sqlite3.Connection) -> dict[str, str]:
    """The ticker the stored reports show for each ISIN (the one most reports agree on)."""
    best: dict[str, tuple[int, str]] = {}
    for isin, symbol, n in conn.execute("SELECT isin, symbol, COUNT(*) FROM holding WHERE kind = 'tr' AND isin <> '' GROUP BY isin, symbol"):
        if n > best.get(isin, (0, ""))[0]:
            best[isin] = (n, symbol)
    return {isin: symbol for isin, (_, symbol) in best.items()}


class Closes:
    """The market's closing prices by day, for settling which day a report's prices are of."""

    def __init__(self, frame: pd.DataFrame):
        self.frame, self._days = frame, {}

    def on(self, day: str) -> pd.Series:
        """Every stock's last close up to a day (a few sessions back at most: a halted stock has none)."""
        if day not in self._days:
            part = self.frame.loc[:pd.Timestamp(day)].tail(6)
            self._days[day] = part.ffill().iloc[-1] if len(part) else pd.Series(dtype=float)
        return self._days[day]

    def sessions(self, first: str, last: str) -> list[str]:
        """The days the market was open between two days (both included)."""
        return [d.date().isoformat() for d in self.frame.loc[pd.Timestamp(first):pd.Timestamp(last)].index]

    def session(self, day: str) -> str:
        """The last day the market was open up to a day: a Saturday carries its Friday's closes."""
        part = self.frame.loc[:pd.Timestamp(day)]
        return part.index[-1].date().isoformat() if len(part) else day


def market_closes(settings: Settings) -> Closes | None:
    try:
        from . import alpha

        return Closes(alpha.load_wide(settings, date.today() - timedelta(days=500), date.today())["close"].astype("float64"))
    except Exception as e:  # noqa: BLE001 - without prices a report keeps the day its title and listing give
        log.warning("no closing prices to check the fund reports' dates against: %r", e)
        return None


DAY_FIT, DAY_FIT_ANY, DAY_LEAD = 0.6, 0.8, 0.2


def settle_day(parsed: dict, closes: Closes | None) -> dict:
    """Where a report prints no dates (a weekly filing titled with a month or a week number), its
    own prices say which day it is of: the day on which they are the market's closes.

    The parser names the likely days (``candidates``: the listed week's Friday, a month's end) and
    the ``window`` the day must lie in. A likely day is taken when most priced share lines
    (``DAY_FIT``) carry its close and clearly more of them than any other likely day's
    (``DAY_LEAD``); another session of the window only when nearly all lines (``DAY_FIT_ANY``)
    carry its close and no other day comes near. That needs three priced lines; with one or two, a
    likely day is taken only when each of them carries its close and none carries another likely
    day's. Without a clear answer the report keeps the day the parser chose. Days with the same
    closes (a month that ends on the weekend after the Friday) are one day here, and the parser's
    choice stands for it."""
    if closes is None or not parsed.get("candidates"):
        return parsed
    by_session: dict[str, str] = {}
    for d in (parsed["period_end"], *parsed["candidates"]):
        by_session.setdefault(closes.session(d), d)
    days = list(by_session.values())
    lines = [(h["symbol"], h["value"] / h["nominal"]) for h in parsed["holdings"] if h["kind"] == "tr" and h["nominal"] >= 1 and h["value"] > 0]

    def fit(day: str, least: int = 3) -> float:
        prices = closes.on(day)
        seen = [(unit, prices.get(sym)) for sym, unit in lines]
        seen = [(unit, c) for unit, c in seen if c is not None and c == c and c > 0]
        return sum(abs(unit / c - 1.0) <= 0.005 for unit, c in seen) / len(seen) if len(seen) >= least else -1.0

    fits = {d: fit(d) for d in days}
    best = max(days, key=lambda d: fits[d])
    others = {d: fit(d) for d in closes.sessions(*parsed["window"]) if d not in by_session} if parsed.get("window") else {}
    odd = max(others, key=lambda d: others[d]) if others else None
    if odd and others[odd] >= DAY_FIT_ANY and all(others[odd] - v >= DAY_LEAD for d, v in {**fits, **others}.items() if d != odd):
        best = odd
    elif fits[best] == -1.0:                            # one or two priced lines: a likely day only when each line carries its close and none another's
        few = {d: fit(d, least=1) for d in days}
        best = max(days, key=lambda d: few[d])
        if few[best] < 1.0 or any(few[d] > 0.0 for d in days if d != best):
            return parsed
    elif fits[best] < DAY_FIT or any(fits[best] - fits[d] < DAY_LEAD for d in days if d != best):
        return parsed
    if best == parsed["period_end"]:
        return parsed
    end = date.fromisoformat(best)
    last_of_month = (end + timedelta(days=1)).month != end.month
    return {**parsed, "period": best[:7], "period_end": best, "period_kind": "month" if last_of_month else "week"}


def read_stored(conn: sqlite3.Connection, idx: int, code: str | None, tickers: set[str] | None = None, closes: Closes | None = None) -> dict:
    """Parse a stored report: its plain text first and, where that does not read (or reads without
    its share lines adding up), the fine one. When both fail the plain reading's error is raised.

    A file without text (pictures of pages) is read from its OCR text once ``ocr_scans`` has made
    one: that takes minutes, so it is never done here. ``tickers`` are the BIST symbols known to
    the caller; a report read from pictures must hold nothing else."""
    filed = conn.execute("SELECT published_at FROM disclosure WHERE idx = ?", (idx,)).fetchone()
    hints = {"code": code, "period": listed_period(conn, idx), "week_end": listed_week_end(conn, idx), "tickers": tickers,
             "published": filed[0][:10] if filed and filed[0] else None}

    def attempt(text: str) -> dict:
        parsed = parse_report(text, **hints)
        if code and parsed["code"] != code:
            raise ValueError(f"report is for {parsed['code']}, the listing said {code}")
        parsed = settle_day(parsed, closes)
        # a month's report is of that month: where the print names another day that had passed when it was filed
        # (``parse_report`` takes the listing's month for a day still to come), only the report's own prices can say it
        # is of the listing's month; else it is another month's report, or one filed under the wrong month, and unread
        if hints["period"] and parsed["period"] != hints["period"]:
            raise ValueError(f"the report prints {parsed['period_end']} and its prices do not say it is of {hints['period']}, the month the listing files it under")
        if hints["published"] and parsed["period_end"] > hints["published"]:        # no report is of days after it was filed
            raise ValueError(f"the report is dated {parsed['period_end']}, after it was filed on {hints['published']}")
        return parsed

    text = report_text(conn, idx)
    try:
        return attempt(text)
    except Exception as first:  # noqa: BLE001
        if len(text.strip()) < SCAN_CHARS:
            row = conn.execute("SELECT body FROM extracted_fine WHERE idx = ?", (idx,)).fetchone()
            if not row:
                raise
            hints["isins"] = known_isins(conn)
            return attempt(zlib.decompress(row[0]).decode("utf-8"))      # its error says what did not agree in the picture
        try:
            return attempt(fine_text(conn, idx))
        except Exception:  # noqa: BLE001
            raise first from None


def known_tickers(settings: Settings) -> set[str] | None:
    """The BIST symbols the custody store has ever carried (every listed share); None without it."""
    try:
        from . import takas

        if not takas.db_path(settings).exists():
            return None
        with takas.connect(settings, readonly=True) as conn:
            return {r[0] for r in conn.execute("SELECT DISTINCT symbol FROM snapshot")} or None
    except Exception as e:  # noqa: BLE001 - a hint: without it picture reports are checked on their sums alone
        log.warning("no ticker list for the fund reports: %r", e)
        return None


def _ocr(job: tuple[int, bytes]) -> tuple[int, str, str | None]:
    """Worker of ``ocr_scans`` (module level, so a process pool can run it)."""
    from . import fund_ocr

    idx, blob = job
    try:
        return idx, fund_ocr.ocr_text(zlib.decompress(blob)), None
    except Exception as e:  # noqa: BLE001
        return idx, "", repr(e)


def ocr_scans(settings: Settings, workers: int = 3, limit: int | None = None, again: list[int] | None = None) -> dict:
    """Read the stored files that are pictures of pages with OCR and keep the text as their fine
    reading (``read_stored`` then parses it like any other). A batch of its own: a file takes from
    half a minute to a few. Without the OCR library nothing is done and the files stay unread.

    ``again``: files read before whose OCR text is made anew (the reading's settings changed since);
    only files with no text of their own, and an old text stays where the new reading fails."""
    from concurrent.futures import ProcessPoolExecutor

    from . import fund_ocr

    if not fund_ocr.available():
        return {"skipped": "the OCR library is not installed (pip install rapidocr-onnxruntime)"}
    connect(settings).close()
    with connect(settings, readonly=True) as conn:
        fresh = "" if again else "AND e.idx NOT IN (SELECT idx FROM extracted_fine)"
        small = [r[0] for r in conn.execute(f"SELECT e.idx FROM extracted e WHERE length(e.body) < 400 {fresh} ORDER BY e.idx DESC")]
        todo = [i for i in small if (not again or i in again) and len(report_text(conn, i).strip()) < SCAN_CHARS][:limit]
    done = failed = 0
    t0 = time.time()

    def jobs():
        for idx in todo:
            with connect(settings, readonly=True) as conn:
                yield idx, conn.execute("SELECT pdf FROM raw WHERE idx = ?", (idx,)).fetchone()[0]

    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        for idx, text, err in pool.map(_ocr, jobs()):
            if err:
                failed += 1
                log.warning("fund report %s: OCR failed: %s", idx, err)
                if again:
                    continue                            # the text read before stays
            conn = connect(settings)
            try:                                        # an unreadable file is stored as empty text: not tried again
                conn.execute("INSERT OR REPLACE INTO extracted_fine (idx, body) VALUES (?,?)", (idx, zlib.compress(text.encode("utf-8"), 6)))
                conn.commit()
            finally:
                conn.close()
            done += 1
            log.info("fund report pictures %d/%d (%.0fs) last %s", done, len(todo), time.time() - t0, idx)
    return {"read": done, "failed": failed, "seconds": round(time.time() - t0, 1)}


def _extract(job: tuple[int, bytes]) -> tuple[int, str, str | None]:
    """Worker of ``extract_texts`` (module level, so a process pool can run it)."""
    idx, blob = job
    try:
        return idx, pdf_text(zlib.decompress(blob)), None
    except Exception as e:  # noqa: BLE001 - a broken file is reported, the others go on
        return idx, "", repr(e)


def extract_texts(settings: Settings, workers: int | None = None, batch: int = 20) -> dict:
    """Extract the text of every stored PDF that has none yet, on several processes.

    Reading a PDF takes a few seconds and is pure CPU, so a few hundred reports are quicker this
    way. Results are written in short transactions: a download running at the same time is not held up."""
    import os
    from concurrent.futures import ProcessPoolExecutor

    connect(settings).close()                                             # makes sure the table exists
    with connect(settings, readonly=True) as conn:
        todo = [r[0] for r in conn.execute("SELECT idx FROM raw WHERE idx NOT IN (SELECT idx FROM extracted) ORDER BY idx")]
    done = failed = 0
    t0 = time.time()

    def jobs():
        for idx in todo:                                                  # one file in memory per pending task, not all of them
            with connect(settings, readonly=True) as conn:
                yield idx, conn.execute("SELECT pdf FROM raw WHERE idx = ?", (idx,)).fetchone()[0]

    def flush(rows: list[tuple[int, bytes]]) -> None:
        conn = connect(settings)
        try:
            conn.executemany("INSERT OR REPLACE INTO extracted (idx, body) VALUES (?,?)", rows)
            conn.commit()
        finally:
            conn.close()

    pending: list[tuple[int, bytes]] = []
    with ProcessPoolExecutor(max_workers=workers or max(1, min(6, (os.cpu_count() or 2) - 2))) as pool:
        for idx, text, err in pool.map(_extract, jobs(), chunksize=2):
            if err:
                failed += 1
                log.warning("fund report %s: text extraction failed: %s", idx, err)
            pending.append((idx, zlib.compress(text.encode("utf-8"), 6)))  # an unreadable file is stored as empty text: not tried again
            done += 1
            if len(pending) >= batch:
                flush(pending)
                pending = []
                log.info("fund report texts %d/%d (%.0fs)", done, len(todo), time.time() - t0)
    if pending:
        flush(pending)
    return {"extracted": done, "failed": failed, "seconds": round(time.time() - t0, 1)}


def _readings(conn: sqlite3.Connection) -> dict[tuple[str, str], tuple]:
    """What the store holds of each (fund, month): its report's figures, holdings and asset classes."""
    out: dict[tuple[str, str], list] = {}
    for row in conn.execute("SELECT code, period, period_end, nav, units, price FROM report"):
        out[(row[0], row[1])] = [row[2:], set(), set()]
    for row in conn.execute("SELECT code, period, kind, symbol, nominal, value, pct_total FROM holding"):
        if (row[0], row[1]) in out:
            out[(row[0], row[1])][1].add(row[2:])
    for row in conn.execute("SELECT code, period, class, pct FROM asset"):
        if (row[0], row[1]) in out:
            out[(row[0], row[1])][2].add(row[2:])
    return {k: tuple(v[:1]) + (frozenset(v[1]), frozenset(v[2])) for k, v in out.items()}


def reparse(settings: Settings, only_unread: bool = False, dry_run: bool = False) -> dict:
    """Run the parser again over the stored reports (after the parser changed): all of them, or only
    the ones it could not read before. Every file is read first and the store is then rewritten in
    one step, so it ends up holding what the current parser reads: nothing an earlier, laxer parser
    took from a file this one rejects, and no half-rewritten state if the run is interrupted.

    ``dry_run`` makes the same rewrite, says which (fund, month) readings it changes, adds or drops
    (``would``), and rolls it back. Only the texts extracted on the way stay (a cache of the files)."""
    conn = connect(settings)
    tickers, closes = known_tickers(settings), market_closes(settings)
    read: list[tuple[int, dict]] = []
    unread: list[tuple[int, str, str]] = []
    try:
        todo = "WHERE r.idx IN (SELECT idx FROM failed)" if only_unread else ""
        rows = conn.execute(f"SELECT r.idx, d.code FROM raw r LEFT JOIN disclosure d ON d.idx = r.idx {todo} ORDER BY r.idx").fetchall()
        now = datetime.now().isoformat(timespec="seconds")
        for idx, code in rows:
            try:
                read.append((idx, read_stored(conn, idx, code, tickers, closes)))
            except Exception as e:  # noqa: BLE001
                unread.append((idx, f"{code or '?'}: {e!r}"[:300], now))
            conn.commit()                               # texts extracted on the way are kept whatever happens next
        before = _readings(conn) if dry_run else {}
        ids = [(idx,) for idx, _ in rows]
        stale = [row for row in (conn.execute("SELECT code, period FROM report WHERE idx = ?", i).fetchone() for i in ids) if row]
        conn.executemany("DELETE FROM holding WHERE code = ? AND period = ?", stale)
        conn.executemany("DELETE FROM asset WHERE code = ? AND period = ?", stale)
        conn.executemany("DELETE FROM report WHERE idx = ?", ids)
        conn.executemany("DELETE FROM failed WHERE idx = ?", ids)                # reports without a PDF stay marked
        for idx, parsed in read:
            store_report(conn, idx, parsed)
        conn.executemany("INSERT OR REPLACE INTO failed (idx, reason, at) VALUES (?,?,?)", unread)
        if dry_run:
            after = _readings(conn)
            conn.rollback()
            changed = lambda keys: {p: sorted(c for c, q in keys if q == p) for p in sorted({q for _, q in keys})}  # noqa: E731
            return {"parsed": len(read), "failed": len(unread), "dry_run": True,
                    "would": {"change": changed([k for k in before.keys() & after.keys() if before[k] != after[k]]),
                              "add": changed(list(after.keys() - before.keys())), "drop": changed(list(before.keys() - after.keys()))}}
        conn.commit()
    finally:
        conn.close()
    return {"parsed": len(read), "failed": len(unread)}


RECHECKED = " [asked again]"


def recheck(settings: Settings, kap: KapFunds | None = None) -> dict:
    """Ask KAP once more about the disclosures that gave no report, for what the first visit did
    not look at: (1) a stored file that is not a report at all (the disclosure's annex with the
    period's transactions was taken for it): its other files are looked at; (2) a disclosure
    recorded without a file and without the filer's note: the note is recorded, since it is where
    an exempt fund says so. Each disclosure is asked once."""
    kap = kap or KapFunds(settings)
    conn = connect(settings)
    out = {"asked": 0, "replaced": 0, "read": 0, "noted": 0}
    market = None
    try:
        rows = conn.execute("""SELECT f.idx, d.code, f.reason, (SELECT file_name FROM raw r WHERE r.idx = f.idx)
                                 FROM failed f LEFT JOIN disclosure d ON d.idx = f.idx ORDER BY f.idx""").fetchall()
        for idx, code, reason, file_name in rows:
            reason = reason or ""
            if RECHECKED in reason or "note:" in reason:
                continue
            if file_name is not None:
                head = fold(report_text(conn, idx))
                if len(head.strip()) < SCAN_CHARS or "FONU TANITICI" in head or "FONUN ADI" in head:
                    continue                            # a scan, or a report in a print this parser does not read: asking again changes nothing
            elif NO_FILE not in reason:
                continue
            now = datetime.now().isoformat(timespec="seconds")
            try:
                pdfs, note = kap.detail(idx)
                out["asked"] += 1
                found = None
                for att in pdfs:
                    if file_name is not None and att.get("fileName") == file_name:
                        continue
                    pdf = kap.download(att["objId"])
                    if file_name is None or looks_like_report(pdf):
                        found = (att, pdf)
                        break
            except KapRateLimited:
                log.warning("KAP rate limit: the rest is left for the next run")
                break
            if found is None:
                marked = reason + (f"; note: {note}" if note and file_name is None else "") + RECHECKED
                conn.execute("UPDATE failed SET reason = ? WHERE idx = ?", (marked[:400], idx))
                out["noted"] += bool(note) and file_name is None
                conn.commit()
                continue
            att, pdf = found
            conn.execute("INSERT OR REPLACE INTO raw (idx, file_name, pdf, fetched_at) VALUES (?,?,?,?)", (idx, att.get("fileName"), zlib.compress(pdf, 6), now))
            conn.execute("DELETE FROM extracted WHERE idx = ?", (idx,))
            conn.execute("DELETE FROM extracted_fine WHERE idx = ?", (idx,))
            conn.execute("DELETE FROM failed WHERE idx = ?", (idx,))
            out["replaced"] += 1
            try:
                market = market or (known_tickers(settings), market_closes(settings))       # loaded once, and only when a file came
                store_report(conn, idx, read_stored(conn, idx, code, *market))
                out["read"] += 1
            except Exception as e:  # noqa: BLE001
                conn.execute("INSERT OR REPLACE INTO failed (idx, reason, at) VALUES (?,?,?)", (idx, (f"{code or '?'}: {e!r}"[:300] + RECHECKED), now))
                log.warning("fund report %s (%s) not read after the second visit: %r", idx, code, e)
            conn.commit()
    finally:
        conn.close()
    return out


def closing_friday(period: str) -> date:
    """The month's last Friday: the end of the last full week a weekly filer reports in it."""
    y, m = (int(x) for x in period.split("-"))
    end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return end - timedelta(days=(end.weekday() - 4) % 7)


def listing_window(period: str) -> tuple[date, date]:
    """Reports of a month are filed in the first days of the next one (the deadline is six business
    days); the weekly report of its last full week from the day after that week ends."""
    y, m = (int(x) for x in period.split("-"))
    first = date(y + (m == 12), m % 12 + 1, 1)
    return min(first, closing_friday(period) + timedelta(days=1)), first + timedelta(days=13)


def update(settings: Settings, period: str, everything: bool = False, limit: int | None = None, today: date | None = None,
           read: bool = True) -> dict:
    """List a month's portfolio reports on KAP and fetch the ones not stored yet."""
    kap = KapFunds(settings)
    start, end = listing_window(period)
    conn = connect(settings)
    try:
        listed = list_days(conn, kap, start, end, today)       # each day once it is over; today again by every run
        tasks = plan(conn, period, everything=everything, limit=limit)
    finally:
        conn.close()
    res = fetch_reports(settings, tasks, kap=kap, read=read) if tasks else {"requested": 0, "stored": 0, "failed": 0, "seconds": 0.0}
    return {"period": period, "newly_listed": listed, **res}


# --------------------------------------------------------------------------- TEFAS public returns page
def parse_tefas_returns(html: str) -> list[dict]:
    """Every fund object in the page's server-rendered payload (the table is in the HTML itself)."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html, flags=re.S)
    try:
        payload = json.loads('"' + "".join(chunks) + '"')
    except ValueError:
        payload = html
    out, seen = [], set()
    for m in re.finditer(r'\{"fonKodu":"[A-Z0-9]{3}"[^{}]*\}', payload):
        try:
            d = json.loads(m.group(0))
        except ValueError:
            continue
        if "getiri1a" not in d or d["fonKodu"] in seen:
            continue
        seen.add(d["fonKodu"])
        f = lambda k: (float(d[k]) if isinstance(d.get(k), (int, float)) else None)  # noqa: E731
        out.append({"code": d["fonKodu"], "name": d.get("fonUnvan") or "", "umbrella": d.get("fonTurAciklama") or "",
                    "r1m": f("getiri1a"), "r3m": f("getiri3a"), "r6m": f("getiri6a"), "rytd": f("getiriyb"), "r1y": f("getiri1y"),
                    "r3y": f("getiri3y"), "r5y": f("getiri5y"),
                    "risk": int(d["riskDegeri"]) if str(d.get("riskDegeri") or "").isdigit() else None,
                    "status": "tefas" if d.get("tefasDurum") is True else ""})        # traded on the platform or not
    return out


def refresh_tefas(settings: Settings, session=None, today: date | None = None) -> dict:
    """One request: the public returns table of every fund, stored under today's date."""
    import requests

    s = session or requests.Session()
    resp = s.get(settings.tefas_returns_url, headers={"User-Agent": settings.kap_user_agent, "Accept": "text/html"}, timeout=60)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    rows = parse_tefas_returns(resp.text)
    if len(rows) < 100:
        raise RuntimeError(f"TEFAS returns page gave {len(rows)} funds: the page layout has probably changed")
    as_of = (today or date.today()).isoformat()
    conn = connect(settings)
    try:
        conn.executemany(
            "INSERT OR REPLACE INTO tefas (as_of, code, name, umbrella, r1m, r3m, r6m, rytd, r1y, r3y, r5y, risk, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(as_of, r["code"], r["name"], r["umbrella"], r["r1m"], r["r3m"], r["r6m"], r["rytd"], r["r1y"], r["r3y"], r["r5y"], r["risk"], r["status"])
             for r in rows])
        conn.execute("DELETE FROM tefas WHERE as_of < ?", ((date.fromisoformat(as_of) - timedelta(days=400)).isoformat(),))
        conn.commit()
    finally:
        conn.close()
    return {"as_of": as_of, "funds": len(rows)}


# --------------------------------------------------------------------------- look-through and serving DB
DENSE_SHARE = 0.30          # a stock with this much of its custody in investment funds (see takas_overlay_lab.py)
INVESTMENT_FUNDS = "XYA"    # the custody line of investment funds
LIQ_WINDOW = 60             # sessions for a stock's typical traded value
SPLIT_GAP = 0.10            # a report's unit price this far from an adjusted close, or lots in custody this far from the session before: the share count changed
EVENT_DAYS = 10             # custody counts a bonus issue's new lots a few sessions after the market prices it: the price step is looked for this far back
EVENT_FIT = 0.20            # a lot step is a bonus issue or split when a day's close fell by its ratio to this much (log; a third of a small step)
DAY_BAND = np.log(1.0 / 0.9) + 0.005   # the widest close-to-close move (log) BIST's ±10% daily limit lets an ordinary session make, and a tick
MISREAD = 50.0              # a line whose unit value is this far from the stock's close (either way) was read from the wrong columns


def founder_key(name: str | None) -> str:
    """One key per management company whatever the suffix: "AZİMUT PORTFÖY YÖNETİMİ A.Ş." gives "azimut"."""
    t = re.sub(r"[^A-Z0-9 ]", " ", fold(name or "")).replace("PORTFOY", " ")     # some files print "AKPORTFÖY" as one word
    t = re.sub(r"\b(YONETIMI|YONETIM|ANONIM|SIRKETI|PYS|A S|AS)\b", " ", t)
    return re.sub(r"\s+", "-", t.strip()).lower()[:80]


def company_from_name(name: str | None) -> str | None:
    """The management company a fund's name opens with: "TERA PORTFÖY BİRİNCİ SERBEST FON" and
    "HSBC PYŞ ..." give "TERA PORTFÖY" and "HSBC PORTFÖY". None when the name does not say."""
    m = re.match(r"^(.{1,40}?)\s+(?:PORTFOY|PYS)\b", fold(name or ""))
    return f"{(name or '')[:m.end(1)].strip()} PORTFÖY" if m else None


_COMPANY = re.compile(r"\s?PORTFOY(?:\s+YONETIM\w*)?(?:\s*\.?A\.?\s?S\.?(?!\w)|\s+ANONIM\s+SIRKETI)?|\s+PYS\b")


def clean_company(value: str | None) -> str | None:
    """A report's founder / manager line as a company name, or None when the line is not one.
    Print overlap leaks the end of a wrapped fund name or a neighbouring label into this line in
    some files, a few print another fund's name there, and "AKPORTFÖY" comes as one word."""
    v = re.sub(r"\s+", " ", value or "").strip()
    f = fold(v)
    m = _COMPANY.search(f)
    if not m or f[m.end():].strip(" ."):
        return None                                   # no company suffix, or text running on after it
    start = max(f.rfind(")", 0, m.start()), f.rfind(":", 0, m.start())) + 1
    own = v[start:m.start()].strip(" .-")
    if not own or len(own) > 40 or len(own.split()) > 4:
        return None
    # The company's own name as printed, in capitals; the generic words after it in one spelling
    # ("PORTFOY YONETIMI A.S", "Portföy Yönetim .AŞ." and the like are the same three words).
    suffix = f[m.start():m.end()].strip()
    if "PORTFOY" in suffix:
        legal = bool(re.search(r"A\.?\s?S\.?$|SIRKETI$", suffix.removeprefix("PORTFOY").strip()))
        suffix = "PORTFÖY" + (" YÖNETİMİ" if "YONETIM" in suffix else "") + (" A.Ş." if legal else "")
    else:
        suffix = "PYŞ"
    return f"{own.replace('i', 'İ').replace('ı', 'I').upper()} {suffix}"[:160]


def company_columns(names: list, founders: list) -> tuple[list[str | None], list[str | None]]:
    """One key and one spelling per management company, for every fund: ``(founder, founder_key)``.

    The fund's name decides the company: it opens with it, and every fund has a name whether or not
    its report could be read. The founder line of the reports gives the company's full legal name;
    the spelling most reports use is shown for all of the company's funds. A fund whose name does
    not say takes the company of its own report."""
    by_name = [company_from_name(n) if isinstance(n, str) else None for n in names]
    by_report = [clean_company(f) if isinstance(f, str) else None for f in founders]
    keys = [founder_key(a) or founder_key(b) or None for a, b in zip(by_name, by_report)]
    legal: dict[str, Counter] = {}
    short: dict[str, Counter] = {}
    for key, a, b in zip(keys, by_name, by_report):
        if key and b and founder_key(b) == key:
            legal.setdefault(key, Counter())[b] += 1
        if key and a and founder_key(a) == key:
            short.setdefault(key, Counter())[a] += 1

    def spelling(key: str | None) -> str | None:
        seen = legal.get(key) or short.get(key) if key else None
        return max(seen, key=lambda s: (seen[s], len(s), s)) if seen else None

    return [spelling(k) for k in keys], keys


def _custody_day(conn: sqlite3.Connection, end: date) -> str | None:
    """The custody snapshot a period end is read against: the last session up to it, else the first
    one in the days just after (a month that ends on a weekend, a store that starts later)."""
    row = conn.execute("SELECT MAX(date) FROM snapshot WHERE date BETWEEN ? AND ?",
                       ((end - timedelta(days=10)).isoformat(), end.isoformat())).fetchone()
    if not row or not row[0]:
        row = conn.execute("SELECT MIN(date) FROM snapshot WHERE date > ? AND date <= ?",
                           (end.isoformat(), (end + timedelta(days=3)).isoformat())).fetchone()
    return row[0] if row and row[0] else None


def fill_custody(settings: Settings) -> dict:
    """Fetch the custody snapshot of every held stock that has none at its report's period end.

    The custody store keeps every stock for recent sessions, but for the month ends of its history
    only the most traded ones. Funds hold smaller stocks too, and those are where one fund's share
    of a stock's custody is largest: without this step the figure is missing exactly where it says
    most. Only symbols the custody source is known to carry are asked for, through the same
    rate-limited client as the daily custody job; a pair it answered before is not asked again."""
    from . import takas

    if not Path(settings.funds_db_path).exists() or not takas.db_path(settings).exists():
        return {"requested": 0}
    with connect(settings, readonly=True) as conn:
        held = conn.execute("""SELECT DISTINCT h.symbol, r.period_end FROM holding h
                                 JOIN report r ON r.code = h.code AND r.period = h.period
                                WHERE h.kind = 'tr' AND r.period_end IS NOT NULL""").fetchall()
    if not held:
        return {"requested": 0}
    if takas.backfill_running(settings):
        return {"skipped": "a custody backfill is running"}

    def session(end: date) -> str:
        """The day to ask for when the store has nothing near a period end (a weekly filer's month
        closes on its last Friday, days before the month end the store keeps): that day itself."""
        return (end - timedelta(days=max(0, end.weekday() - 4))).isoformat()

    closes = market_closes(settings)

    def last_session(end: date) -> str | None:
        """The last day the market was open up to a period end, where the price data reaches past
        it. A store that starts later (a new machine) holds an earlier session, or one of the days
        after, and ``_custody_day`` alone would settle for that one: the period end's own session
        is asked for instead, and is then the one the reports are read against."""
        if closes is None or not len(closes.frame) or closes.frame.index[-1].date() < end:
            return None
        day = closes.session(end.isoformat())
        return day if 0 <= (end - date.fromisoformat(day)).days <= 10 else None

    with takas.connect(settings, readonly=True) as conn:
        known = {r[0] for r in conn.execute("SELECT DISTINCT symbol FROM snapshot")}
        day_of = {e: last_session(date.fromisoformat(e)) or _custody_day(conn, date.fromisoformat(e)) or session(date.fromisoformat(e))
                  for e in {e for _, e in held}}
        have = {d: {r[0] for r in conn.execute("SELECT symbol FROM snapshot WHERE date = ?", (d,))} for d in set(day_of.values()) if d}
    tasks = sorted({(sym, date.fromisoformat(day_of[e])) for sym, e in held
                    if day_of[e] and sym in known and sym not in have[day_of[e]]})
    return takas.fetch_many(settings, tasks)


def _market_context(settings: Settings, ends: list[date]) -> dict[date, dict[str, pd.Series]]:
    """For each period end: every stock's typical traded value, lots in custody and the share of
    them held by investment funds. Missing sources give empty series; the figures stay blank."""
    out: dict = {e: {"adv": pd.Series(dtype=float), "lots": pd.Series(dtype=float), "funds_line": pd.Series(dtype=float),
                     "close": pd.Series(dtype=float), "custody_day": None} for e in ends}
    out["events"] = share_events(pd.DataFrame(columns=["symbol", "date", "lots"]), pd.DataFrame())
    if not ends:
        return out
    closes = pd.DataFrame()
    try:
        from . import alpha

        # through today: a bonus issue after the newest period end still changes what its lots are in today's shares
        wide = alpha.load_wide(settings, min(ends) - timedelta(days=150), max(max(ends), date.today()))
        closes = wide["close"].astype("float64")
        vol = wide["volume_try"].astype("float64")
        for e in ends:
            part = vol.loc[:pd.Timestamp(e)].tail(LIQ_WINDOW)
            if len(part) >= 20:
                out[e]["adv"] = part.median()
            last = wide["close"].loc[:pd.Timestamp(e)].tail(8)       # the last close up to the period end (a stock halted for days has none)
            if len(last):
                out[e]["close"] = last.ffill().iloc[-1].astype("float64")
    except Exception as exc:  # noqa: BLE001 - liquidity is an extra; holdings are still worth loading
        log.warning("fund look-through: no traded-value data (%s)", exc)
    try:
        from . import takas

        with takas.connect(settings, readonly=True) as conn:
            out["events"] = share_events(pd.read_sql_query("SELECT symbol, date, lots FROM snapshot WHERE lots > 0", conn), closes)
            for e in ends:
                day = _custody_day(conn, e)
                if not day:
                    continue
                out[e]["custody_day"] = day
                h = pd.read_sql_query("SELECT symbol, broker, lots FROM holding WHERE date = ?", conn, params=[day])
                tot = h.groupby("symbol")["lots"].sum()
                out[e]["lots"] = tot
                out[e]["funds_line"] = (h[h["broker"] == INVESTMENT_FUNDS].groupby("symbol")["lots"].sum() / tot.where(tot > 0)).reindex(tot.index).fillna(0.0)
    except Exception as exc:  # noqa: BLE001
        log.warning("fund look-through: no custody data (%s)", exc)
    return out


def share_events(lots: pd.DataFrame, closes: pd.DataFrame) -> pd.DataFrame:
    """The bonus issues and splits the custody and price stores show: one row per event with the
    session the market first priced the new share count (``ex_date``), the custody snapshot that
    first counts it (``step``) and the ratio of new lots to old.

    ``lots`` holds the custody snapshots (symbol, date, lots in custody); ``closes`` the market's
    closes by session, as printed on the day (not back-adjusted: the price store keeps them so).
    A step in a stock's lots between two snapshots is an event when, in the sessions up to the
    later snapshot (custody counts new lots a couple of sessions after the market prices them, so
    from ``EVENT_DAYS`` before the earlier one), the close fell by the same ratio. Lots that
    changed without such a fall are a rights issue or a merger, where a holder's lots do not
    multiply, or closes already adjusted for the event (then a report's own price says it: see
    ``restated``); neither is an event here.

    The fall must also be one no ordinary session can make: beyond the ±10% daily limit
    (``DAY_BAND``). A step of 10-15% asks for a fall of 9-13%, and two limit-down days in the
    window would pass the ratio check alone: BRMEN, December 2026, lots +10.2% from a rights issue
    while the close fell 5.06 -> 4.56 -> 4.11. Taking that for a bonus issue would multiply every
    older month's lots and invent purchases (or hide sales) for each fund holding the stock. A
    small genuine bonus issue whose ex-day closed above its adjusted base is missed in exchange;
    its holders then show a purchase of the issue's size, which is the smaller error."""
    cols = ["symbol", "ex_date", "step", "ratio"]
    rows: list[dict] = []
    if lots.empty or closes.empty:
        return pd.DataFrame(rows, columns=cols)
    for sym, g in lots[lots["lots"] > 0].sort_values("date").groupby("symbol"):
        if sym not in closes:
            continue
        px = closes[sym].dropna()
        jump = np.log(px / px.shift(1)).dropna()
        days, counts = list(g["date"]), list(g["lots"])
        for d0, l0, d1, l1 in zip(days, counts, days[1:], counts[1:]):
            step = float(np.log(l1 / l0))
            if abs(step) <= np.log1p(SPLIT_GAP):
                continue
            window = jump.loc[pd.Timestamp(d0) - pd.Timedelta(days=EVENT_DAYS):pd.Timestamp(d1)]
            window = window[window.abs() > DAY_BAND]            # a limit-down day is no bonus issue, however well it matches
            miss = (window + step).abs()
            if miss.empty or miss.min() > min(EVENT_FIT, abs(step) / 3):        # a small step needs a close fall to match it closely
                continue
            rows.append({"symbol": sym, "ex_date": miss.idxmin().date().isoformat(), "step": str(d1)[:10], "ratio": round(l1 / l0, 4)})
    return pd.DataFrame(rows, columns=cols)


def event_factors(symbols: pd.Series, days: pd.Series, custody_days: pd.Series, events: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Per holding (its stock, its report's day, the custody snapshot it is read against): the
    factor that puts its lots in today's shares (the ratios of the events the report predates),
    and the one that puts them in the shares of that custody snapshot. A report counts the new
    lots from the ex-date on (its prices are its own day's closes); custody from its ``step``.
    A month that ends just after an ex-date is where they part: the report already counts the
    new lots, the snapshot of the same day not yet (PKART, November 2026: 13.19 lots for one)."""
    later = pd.Series(1.0, index=symbols.index)
    to_custody = pd.Series(1.0, index=symbols.index)
    if events.empty:
        return later, to_custody
    by_symbol = {sym: list(zip(g["ex_date"], g["step"], g["ratio"])) for sym, g in events.groupby("symbol")}
    for i in symbols.index[symbols.isin(by_symbol)]:
        day, snap = days[i], custody_days[i]
        if not isinstance(day, str):
            continue
        for ex, step, ratio in by_symbol[symbols[i]]:
            if ex > day:
                later[i] *= ratio
            if isinstance(snap, str):
                counted, reported = step <= snap, ex <= day
                if counted and not reported:
                    to_custody[i] *= ratio
                elif reported and not counted:
                    to_custody[i] /= ratio
    return later, to_custody


def restated(value: pd.Series, nominal: pd.Series, close: pd.Series, later: pd.Series | None = None) -> pd.Series:
    """The factor that restates a report's lot count in today's shares: 100 lots before a bonus
    issue of 19 for 1 are 1,900 lots now. Without it every fund holding such a stock would seem
    to have bought.

    Two sources, for two kinds of price data. The market's own closes (what the price store holds)
    are the prices of their day, so a report's unit price matches its day's close and says nothing
    about later issues: those come from the custody store (``later``, see ``share_events`` and
    ``event_factors``). Closes adjusted for later issues (a history rebuilt from an adjusting
    source) do say it: where the report's unit price is a multiple of the close, that multiple is
    the factor, and ``later`` is not counted again. Unknown (NaN) without a close or lots, unless
    a later event is known."""
    unit = value / nominal.where(nominal > 0)
    ratio = unit / close.where(close > 0)
    whole = ((ratio - 1.0).abs() > SPLIT_GAP) & (nominal >= 1.0)
    # a fraction of a lot left over from a bonus issue is worth kuruş: its "price" is all rounding
    later = pd.Series(1.0, index=value.index) if later is None else later.astype("float64")
    adj = ratio.where(whole, later)
    return adj.where(ratio.notna() | ((later - 1.0).abs() > 1e-9)).round(4)


def fund_stats(g: pd.DataFrame) -> dict:
    """One fund's holdings of one month (with ``days_adv``, ``custody_pct``, ``funds_line`` where
    known) reduced to its concentration and liquidity figures. Weights are percent of the fund's
    total value."""
    tr = g[g["kind"] == "tr"]
    w = tr["pct_total"].clip(lower=0.0)
    top = w.sort_values(ascending=False)
    known = tr["days_adv"].notna()
    return {
        "equity_pct": float(w.sum()), "foreign_pct": float(g.loc[g["kind"] == "foreign", "pct_total"].clip(lower=0.0).sum()),
        "n_stocks": int((w > 0).sum()), "top1_pct": float(top.head(1).sum()), "top5_pct": float(top.head(5).sum()),
        "hhi": float(((w / 100.0) ** 2).sum()),
        # the typical position as a multiple of the stock's typical day, and how much sits in positions above one day
        "liq_days": float((w[known] * tr.loc[known, "days_adv"]).sum() / w[known].sum()) if w[known].sum() > 0 else None,
        "illiquid_pct": float(w[known & (tr["days_adv"] > 1.0)].sum()) if known.any() else None,
        "dense_pct": float(w[tr["funds_line"] > DENSE_SHARE].sum()) if tr["funds_line"].notna().any() else None,
        "max_custody_pct": float(tr["custody_pct"].max()) if tr["custody_pct"].notna().any() else None,
    }


NOT_A_SHARE = ("TRY", "TRX")        # how the ISIN of a fund's units (an exchange-traded fund) and of a certificate (gold) opens


def only_shares(hold: pd.DataFrame) -> pd.DataFrame:
    """The holdings without what some reports list among the shares but is no share: units of an
    exchange-traded fund, a gold certificate. The line's ISIN says so, and a symbol that any report
    shows with such an ISIN is left out everywhere, since other layouts print no ISIN. The asset
    shares of the report still count it; it only is not a stock position."""
    if hold.empty or "isin" not in hold:
        return hold
    domestic = hold["kind"] == "tr"
    others = set(hold.loc[domestic & hold["isin"].fillna("").str[:3].isin(NOT_A_SHARE), "symbol"])
    return hold[~(domestic & hold["symbol"].isin(others))].reset_index(drop=True)


def look_through(settings: Settings) -> dict:
    """The stored reports with what the market and custody data add to them.

    Per holding: the stock's typical daily traded value, the position as a multiple of it, and the
    position as a share of the stock's lots in custody. Per fund and month: share of the fund in
    BIST and foreign shares, concentration, and how much of it sits in positions larger than a
    typical day's trade or in stocks whose custody is crowded with investment funds. ``status``
    says, for the newest month, why the funds without a portfolio have none."""
    with connect(settings, readonly=True) as conn:
        rep = pd.read_sql_query("SELECT * FROM report", conn)
        hold = pd.read_sql_query("SELECT * FROM holding", conn)
        assets = pd.read_sql_query("SELECT * FROM asset", conn)
        as_of = conn.execute("SELECT MAX(as_of) FROM tefas").fetchone()[0]
        tef = pd.read_sql_query("SELECT * FROM tefas WHERE as_of = ?", conn, params=[as_of]) if as_of else pd.DataFrame()
        newest = newest_month(conn, set(rep["period"]))
        status = {"period": newest, "by_code": report_status(conn, newest) if newest else None}
    if rep.empty:
        return {"reports": rep, "holdings": hold, "assets": assets, "tefas": tef, "status": status}
    hold = only_shares(hold)
    rep["period_end"] = pd.to_datetime(rep["period_end"]).dt.date
    ctx = _market_context(settings, sorted(set(rep["period_end"])))
    end_of = dict(zip(zip(rep["code"], rep["period"]), rep["period_end"]))
    ends = [end_of.get(k) for k in zip(hold["code"], hold["period"])]
    for col in ("adv", "lots", "funds_line", "close"):
        hold[col] = pd.to_numeric(pd.Series(
            [ctx[e][col].get(sym) if (e in ctx and kind == "tr") else None for e, sym, kind in zip(ends, hold["symbol"], hold["kind"])],
            index=hold.index, dtype="object"), errors="coerce")
    unit = hold["value"] / hold["nominal"].where(hold["nominal"] > 0)
    # A line worth a fiftieth of its lots at the day's close (or fifty times them) was read from the wrong
    # columns: a percentage taken for the value, say. When most priced lines of a report are such, the whole
    # report was read wrong (its columns shifted) and is withheld, as an unread one is. A single such line
    # stays, with no value and adj 0: dropped, it would read as the fund selling the whole position (the
    # lot comparisons take a missing line for a sale), while adj 0 is what tells them to leave that fund
    # out of the stock's change (FundController::changes).
    off_by = (unit / hold["close"].where(hold["close"] > 0)).where(hold["nominal"] >= 1.0)     # a fraction of a lot is worth kuruş: no price to judge
    misread = ((off_by < 1.0 / MISREAD) | (off_by > MISREAD)).where(off_by.notna())
    share = misread.groupby([hold["code"], hold["period"]]).agg(["mean", "count"])
    bad_reports = sorted(share[(share["count"] >= 3) & (share["mean"] >= 0.5)].index)
    if bad_reports:
        log.warning("fund look-through: %d reports read from the wrong columns, withheld: %s", len(bad_reports),
                    ", ".join(f"{code} {period}" for code, period in bad_reports))
    if misread.fillna(False).any():
        log.warning("fund look-through: %d lines whose value is not their lots at the close, kept without a value: %s", int(misread.fillna(False).sum()),
                    ", ".join(f"{c} {p} {sym}" for c, p, sym in hold.loc[misread.fillna(False).astype(bool), ["code", "period", "symbol"]].head(20).itertuples(index=False)))
    withheld = pd.Series(list(zip(hold["code"], hold["period"])), index=hold.index).isin(set(bad_reports))
    keep = ~withheld
    odd_line = misread.fillna(False).astype(bool)[keep].reset_index(drop=True)
    hold, ends = hold[keep].reset_index(drop=True), [e for e, k in zip(ends, keep) if k]
    hold.loc[odd_line, "value"] = np.nan
    if bad_reports:
        drop = pd.Series(list(zip(rep["code"], rep["period"])), index=rep.index).isin(set(bad_reports))
        rep = rep[~drop].reset_index(drop=True)
        drop = pd.Series(list(zip(assets["code"], assets["period"])), index=assets.index).isin(set(bad_reports))
        assets = assets[~drop].reset_index(drop=True)
        if status.get("by_code") is not None:
            status["by_code"] = {**status["by_code"], **{code: "unread" for code, period in bad_reports if period == newest}}
    status["misread"] = [f"{code} {period}" for code, period in bad_reports]
    days = pd.Series([e.isoformat() if isinstance(e, date) else None for e in ends], index=hold.index, dtype="object")
    snaps = pd.Series([ctx[e]["custody_day"] if e in ctx and kind == "tr" else None for e, kind in zip(ends, hold["kind"])], index=hold.index, dtype="object")
    later, to_custody = event_factors(hold["symbol"], days, snaps, ctx["events"])
    hold["adj"] = restated(hold["value"], hold["nominal"], hold["close"], later).mask(odd_line, 0.0)
    # A report's own prices say which day it is of: when most of them are not the close of its period
    # end, the period was read wrong (a weekly file titled with a month, say). Reported, not hidden.
    unit = hold["value"] / hold["nominal"].where(hold["nominal"] > 0)
    fits = ((unit / hold["close"].where(hold["close"] > 0) - 1.0).abs() <= 0.005).where(hold["close"].notna() & unit.notna())
    fit = fits.groupby([hold["code"], hold["period"]]).agg(["mean", "count"])
    off = fit[(fit["count"] >= 5) & (fit["mean"] < 0.5)]
    if len(off):
        log.warning("fund look-through: %d reports whose prices are not those of their period end: %s", len(off),
                    ", ".join(f"{code} {period} ({share:.0%} of {n:.0f})" for (code, period), (share, n) in off.iterrows()))
    status["misdated"] = [f"{code} {period}" for code, period in off.index]
    hold["days_adv"] = hold["value"] / hold["adv"].where(hold["adv"] > 0)
    # lots and the custody total in the same shares: a report of the day after an ex-date counts the new lots, custody not yet
    custody = hold["nominal"] * to_custody / hold["lots"].where(hold["lots"] > 0) * 100.0
    hold["custody_pct"] = custody.where((custody <= 100.0) & ~odd_line)     # more than the whole custody: one of the two counts is wrong
    hold["funds_line_pct"] = hold["funds_line"] * 100.0
    stats = pd.DataFrame([{"code": code, "period": period, **fund_stats(g)} for (code, period), g in hold.groupby(["code", "period"])])
    rep = rep.merge(stats, on=["code", "period"], how="left") if not stats.empty else rep
    for c in ("equity_pct", "foreign_pct", "n_stocks", "top1_pct", "top5_pct", "hhi"):
        rep[c] = rep[c].fillna(0.0) if c in rep else 0.0
    return {"reports": rep, "holdings": hold, "assets": assets, "tefas": tef, "status": status}


# Mirrors backend/sql/schema.sql (which only runs on a fresh database).
SERVING_DDL = (
    """CREATE TABLE IF NOT EXISTS funds (
        code VARCHAR(4) NOT NULL PRIMARY KEY, name VARCHAR(255) NOT NULL, umbrella VARCHAR(80) NULL, risk TINYINT NULL,
        on_tefas TINYINT(1) NOT NULL DEFAULT 0, founder VARCHAR(160) NULL, founder_key VARCHAR(80) NULL, manager VARCHAR(160) NULL,
        inception VARCHAR(40) NULL, r1m DOUBLE NULL, r3m DOUBLE NULL, r6m DOUBLE NULL, rytd DOUBLE NULL, r1y DOUBLE NULL,
        r3y DOUBLE NULL, r5y DOUBLE NULL, returns_as_of DATE NULL, period CHAR(7) NULL, period_end DATE NULL,
        period_kind VARCHAR(8) NULL, report_status VARCHAR(12) NULL, nav DOUBLE NULL, price DOUBLE NULL, r_period DOUBLE NULL, inflow DOUBLE NULL,
        outflow DOUBLE NULL, equity_pct DOUBLE NULL, foreign_pct DOUBLE NULL, n_stocks INT NULL, top1_pct DOUBLE NULL,
        top5_pct DOUBLE NULL, hhi DOUBLE NULL, liq_days DOUBLE NULL, illiquid_pct DOUBLE NULL, dense_pct DOUBLE NULL,
        max_custody_pct DOUBLE NULL, KEY idx_funds_founder (founder_key), KEY idx_funds_umbrella (umbrella)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS fund_monthly (
        code VARCHAR(4) NOT NULL, period CHAR(7) NOT NULL, period_end DATE NULL, period_kind VARCHAR(8) NULL, nav DOUBLE NULL,
        units DOUBLE NULL, price DOUBLE NULL, prev_price DOUBLE NULL, r_period DOUBLE NULL, r_ytd DOUBLE NULL, r_1y DOUBLE NULL,
        inflow DOUBLE NULL, outflow DOUBLE NULL, equity_pct DOUBLE NULL, n_stocks INT NULL, PRIMARY KEY (code, period)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS fund_holdings (
        code VARCHAR(4) NOT NULL, period CHAR(7) NOT NULL, kind VARCHAR(8) NOT NULL, symbol VARCHAR(24) NOT NULL,
        name VARCHAR(120) NULL, nominal DOUBLE NULL, value DOUBLE NULL, pct_total DOUBLE NULL, adv DOUBLE NULL,
        days_adv DOUBLE NULL, custody_pct DOUBLE NULL, funds_line_pct DOUBLE NULL, adj DOUBLE NULL,
        PRIMARY KEY (code, period, kind, symbol), KEY idx_fund_holdings_symbol (symbol, period)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS fund_assets (
        code VARCHAR(4) NOT NULL, period CHAR(7) NOT NULL, class VARCHAR(60) NOT NULL, pct DOUBLE NULL,
        PRIMARY KEY (code, period, class)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS fund_peers (
        umbrella VARCHAR(80) NOT NULL PRIMARY KEY, n INT NOT NULL, r1m DOUBLE NULL, r3m DOUBLE NULL, r6m DOUBLE NULL,
        rytd DOUBLE NULL, r1y DOUBLE NULL, r3y DOUBLE NULL, r5y DOUBLE NULL
    ) ENGINE=InnoDB""",
)
RETURN_COLS = ["r1m", "r3m", "r6m", "rytd", "r1y", "r3y", "r5y"]
FUND_COLS = ["code", "name", "umbrella", "risk", "on_tefas", "founder", "founder_key", "manager", "inception", *RETURN_COLS,
             "returns_as_of", "period", "period_end", "period_kind", "report_status", "nav", "price", "r_period", "inflow", "outflow", "equity_pct",
             "foreign_pct", "n_stocks", "top1_pct", "top5_pct", "hhi", "liq_days", "illiquid_pct", "dense_pct", "max_custody_pct"]
MONTHLY_COLS = ["code", "period", "period_end", "period_kind", "nav", "units", "price", "prev_price", "r_period", "r_ytd", "r_1y",
                "inflow", "outflow", "equity_pct", "n_stocks"]
HOLDING_COLS = ["code", "period", "kind", "symbol", "name", "nominal", "value", "pct_total", "adv", "days_adv", "custody_pct",
                "funds_line_pct", "adj"]
TABLE_COLS = {"funds": FUND_COLS, "fund_monthly": MONTHLY_COLS, "fund_holdings": HOLDING_COLS,
              "fund_assets": ["code", "period", "class", "pct"], "fund_peers": ["umbrella", "n", *RETURN_COLS]}
# The widths of the text columns above. One odd file must not stop the whole load ("Data too long").
TEXT_WIDTHS = {"funds": {"name": 255, "umbrella": 80, "founder": 160, "founder_key": 80, "manager": 160, "inception": 40},
               "fund_holdings": {"symbol": 24, "name": 120}, "fund_assets": {"class": 60}, "fund_peers": {"umbrella": 80}}


def _unreported_flows(frame: pd.DataFrame, company: dict) -> pd.DataFrame:
    """Several companies leave the two money-flow lines of the report at 0,00 for every fund they
    run (October 2026: 255 of 461 reports, among them some of the largest equity funds). That is
    "not filled in", not "no money moved": where none of a company's funds shows a flow in a
    period, the flows of that period are unknown. ``company`` maps fund code to company key; a
    fund without one is judged on its own."""
    if frame.empty:
        return frame
    moved = (frame["inflow"].fillna(0) != 0) | (frame["outflow"].fillna(0) != 0)
    group = [frame["code"].map(company).fillna(frame["code"]).to_numpy(), frame["period"].fillna("").to_numpy()]
    frame = frame.copy()
    frame.loc[~moved.groupby(group).transform("any").to_numpy(), ["inflow", "outflow"]] = None
    return frame


def _clip(frame: pd.DataFrame, table: str) -> pd.DataFrame:
    for col, width in TEXT_WIDTHS.get(table, {}).items():
        if len(frame) and col in frame:
            frame[col] = [v[:width] if isinstance(v, str) else v for v in frame[col]]
    return frame


def _clip_text(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    for table in TEXT_WIDTHS:
        _clip(frames[table], table)
    return frames


def peer_rows(tef: pd.DataFrame) -> pd.DataFrame:
    """The returns table by umbrella type: how many funds, and the median return over each span."""
    if tef.empty:
        return pd.DataFrame(columns=TABLE_COLS["fund_peers"])
    g = tef[tef["umbrella"].fillna("") != ""].groupby("umbrella")
    peers = g[RETURN_COLS].median().reset_index()
    peers.insert(1, "n", g.size().to_numpy())
    return peers


def serving_frames(data: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """The rows of the serving tables from ``look_through``'s output (no database needed, so testable).
    A fund appears when it is in the returns table, has a report, or both."""
    rep, tef, hold, assets = data["reports"], data["tefas"], data["holdings"], data["assets"]
    latest = rep.sort_values("period").groupby("code").tail(1) if not rep.empty else pd.DataFrame(columns=["code"])
    latest = latest.drop(columns=["idx"], errors="ignore").rename(columns={"name": "report_name"})
    base_cols = ["code", "name", "umbrella", "risk", "status", "returns_as_of", *RETURN_COLS]
    base = tef.rename(columns={"as_of": "returns_as_of"})[base_cols] if not tef.empty else pd.DataFrame(columns=base_cols)
    funds = base.merge(latest, on="code", how="outer")
    if "report_name" in funds:
        funds["name"] = funds["name"].where(funds["name"].notna() & (funds["name"] != ""), funds["report_name"])
    funds["name"] = funds["name"].fillna(funds["code"])
    funds["on_tefas"] = (funds["status"] == "tefas").astype(int)
    for c in FUND_COLS:
        if c not in funds:
            funds[c] = None
    # a fund without a readable report still belongs to a company: its name opens with it
    funds["founder"], funds["founder_key"] = company_columns(list(funds["name"]), list(funds["founder"]))
    funds["manager"] = [clean_company(m) if isinstance(m, str) else None for m in funds["manager"]]
    company = dict(zip(funds["code"], funds["founder_key"]))
    funds = _unreported_flows(funds, company)
    # Where the newest month's report of each fund stands: read, or why not. A fund with an older
    # report keeps showing it; the status then says what happened to the newest one.
    newest, why = (data.get("status") or {}).get("period"), (data.get("status") or {}).get("by_code")
    funds["report_status"] = ["read" if newest and isinstance(p, str) and p >= newest else (why.get(code, "not_filed") if why is not None else None)
                              for code, p in zip(funds["code"], funds["period"])]
    peers = peer_rows(tef)
    monthly = _unreported_flows(rep.reindex(columns=MONTHLY_COLS), company) if not rep.empty else pd.DataFrame(columns=MONTHLY_COLS)
    holdings = hold.reindex(columns=HOLDING_COLS) if not hold.empty else pd.DataFrame(columns=HOLDING_COLS)
    if not holdings.empty:
        holdings["name"] = holdings["name"].fillna("")
    return _clip_text({"funds": funds[FUND_COLS].copy(), "fund_monthly": monthly, "fund_holdings": holdings,
                       "fund_assets": assets.reindex(columns=TABLE_COLS["fund_assets"]), "fund_peers": peers})


WHOLE = 0.8                       # a store that gives this share of the rows the serving tables hold has not lost them
DERIVED_COLS = ("adv", "custody_pct", "funds_line_pct")      # what a holding gets from the price and custody stores, not from its report


def would_shrink(have: dict[str, int], new: dict[str, int], whole: float = WHOLE) -> dict[str, str]:
    """The tables a load would leave with clearly fewer rows than the serving database holds now:
    {table: why}. Both sides as {table: rows}. The load is a rebuild, so a local store that is
    younger than the one the serving tables were filled from (a new machine, a lost file) would
    take months of reports away; it is refused instead."""
    return {t: f"the serving table holds {n} rows, the local store gives {new.get(t, 0)}"
            for t, n in have.items() if n and new.get(t, 0) < whole * n}


def load_serving_db(settings: Settings, force: bool = False) -> dict:
    """Rebuild the serving tables from the local store. Refused, with the reason under ``kept``,
    when the store would leave a table clearly smaller than it is (``would_shrink``); ``force``
    for when that is meant."""
    from . import mysql_sink

    frames = serving_frames(look_through(settings))
    if frames["funds"].empty:
        return {"funds": 0}
    out = {}
    with mysql_sink.connect(settings) as conn:
        with conn.cursor() as cur:
            for ddl in SERVING_DDL:
                cur.execute(ddl)
            # columns added after the tables first shipped: CREATE TABLE IF NOT EXISTS leaves an older table as it is
            for table, column, ddl in (("funds", "report_status", "VARCHAR(12) NULL AFTER period_kind"), ("fund_holdings", "adj", "DOUBLE NULL")):
                cur.execute("""SELECT COUNT(*) FROM information_schema.columns
                                WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s""", (table, column))
                if not cur.fetchone()[0]:
                    cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            have = {}
            for table in TABLE_COLS:
                cur.execute(f"SELECT COUNT(*) FROM {table}")
                have[table] = int(cur.fetchone()[0])
            new = {table: len(frame) for table, frame in frames.items()}
            # the figures the custody and price stores add to a holding: a store with every report but
            # without those stores gives the same number of rows, all of them blank where it counts
            for column in DERIVED_COLS:
                cur.execute(f"SELECT COUNT({column}) FROM fund_holdings")
                have[f"fund_holdings.{column}"] = int(cur.fetchone()[0])
                new[f"fund_holdings.{column}"] = int(frames["fund_holdings"][column].notna().sum())
            lost = {} if force else would_shrink(have, new)
            if lost:
                log.warning("fund serving load refused, the tables are left as they are: %s", lost)
                return {"kept": lost}
            # The serving tables mirror the local store: all of them are rebuilt each time, so a report
            # the parser no longer reads leaves nothing behind. One transaction (committed when the
            # connection closes): the pages keep showing the previous load until the new one is whole.
            for table in TABLE_COLS:
                cur.execute(f"DELETE FROM {table}")
        for table, frame in frames.items():
            out[table] = mysql_sink.upsert(conn, table, frame, TABLE_COLS[table])
    return out


# --------------------------------------------------------------------------- additive loads (a host that only adds)
# ``load_serving_db`` above mirrors a store that holds everything. A host whose store starts later
# (the always-on server: the history before it was written by the owner's desktop) cannot do
# that, and should not rewrite five tables a day when one column group moved. Two writes replace
# it there: the returns table alone, and the report months this store holds, fund by fund.
HOST_FROM = "2026-11"             # the first report month an additive load writes; of earlier months only fund_holdings.adj
                                  # is ever changed, and only by hand (``restate_serving``: the nightly job just reports it)
RETURNS_WHOLE = 0.9               # a returns table with this share of the funds that have returns now is a whole one
RETURNS_COLS = ["code", "name", "umbrella", "risk", "on_tefas", *RETURN_COLS, "returns_as_of"]
# what a fund's row says about its newest report (the rest of the row belongs to the returns table)
REPORT_COLS = ["founder", "founder_key", "manager", "inception", "period", "period_end", "period_kind", "report_status", "nav", "price",
               "r_period", "inflow", "outflow", "equity_pct", "foreign_pct", "n_stocks", "top1_pct", "top5_pct", "hhi", "liq_days",
               "illiquid_pct", "dense_pct", "max_custody_pct"]
CODES_PER_STATEMENT = 200
GUARD_SAMPLE = 20                 # holdings: fewer than this many carried a figure, and its share among them says nothing


def plain(v):
    """A cell as it compares between the store's frames and the serving database's rows: a
    number to twelve digits (a DOUBLE comes back as it went in; a DECIMAL or an INT is the same
    number), a date as its ISO day, a blank text as nothing. For comparing only: what is written
    is the frame's own value."""
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, str):
        return v or None
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return None if f != f or f in (float("inf"), float("-inf")) else float(f"{f:.12g}")


def _rows(frame: pd.DataFrame, columns: list[str]) -> list[tuple]:
    return [tuple(plain(v) for v in rec) for rec in frame[columns].itertuples(index=False, name=None)]


def _fetch(conn, sql: str, args=()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return [tuple(plain(v) for v in row) for row in cur.fetchall()]


def _in(n: int) -> str:
    return ",".join(["%s"] * n)


def returns_rows(tef: pd.DataFrame) -> pd.DataFrame:
    """The returns table (one day of the store's ``tefas``) as rows of ``funds``: ``RETURNS_COLS``."""
    out = tef.rename(columns={"as_of": "returns_as_of"}).copy()
    out["name"] = out["name"].where(out["name"].notna() & (out["name"] != ""), out["code"])
    out["on_tefas"] = (out["status"] == "tefas").astype(int)
    return _clip(out[RETURNS_COLS].copy(), "funds")


def returns_to_write(mine: list[tuple], have: dict[str, tuple], whole: float = RETURNS_WHOLE) -> tuple[list[tuple], list[str], str | None]:
    """What a returns-only write changes: (rows that are new or differ, funds that left the table, why nothing may be written).

    ``mine``: today's table as ``RETURNS_COLS`` rows; ``have``: the serving rows of every fund in
    the same columns. A row is written when a value in it differs; its date then becomes today's
    table's. A row whose values stand keeps the date they were first seen with, so the date a
    page shows is the day the figures last moved, and a second run on the same table writes
    nothing. A fund that has returns and is no longer in the table loses them (they would go
    stale under an old date) but only when the table is a whole one: a page that came short
    (``whole`` of the funds with returns) changes nothing and is reported instead."""
    there = {code for code, row in have.items() if row[-1] is not None}
    codes = {row[0] for row in mine}
    if there and len(codes & there) < whole * len(there):
        return [], [], f"the serving table holds returns of {len(there)} funds, today's table has {len(codes & there)} of them"
    changed = [row for row in mine if row[0] not in have or row[1:-1] != have[row[0]][1:-1]]
    return changed, sorted(there - codes), None


def load_returns(settings: Settings) -> dict:
    """The newest stored returns table into ``funds`` and ``fund_peers``, and nothing else: no
    report column, no report table. One transaction, opened after the table was read and compared;
    rows whose values stand are not written (``returns_to_write``)."""
    from . import mysql_sink

    with connect(settings, readonly=True) as conn:
        as_of = conn.execute("SELECT MAX(as_of) FROM tefas").fetchone()[0]
        tef = pd.read_sql_query("SELECT * FROM tefas WHERE as_of = ?", conn, params=[as_of]) if as_of else pd.DataFrame()
    if tef.empty:
        return {"funds": 0, "wrote": False}
    frame = returns_rows(tef)
    mine = _rows(frame, RETURNS_COLS)
    peers = peer_rows(tef)
    peer_cols = TABLE_COLS["fund_peers"]
    out: dict = {"funds": len(mine), "as_of": as_of, "changed": 0, "new": 0, "gone": 0, "fund_peers": 0, "wrote": False}
    with mysql_sink.connect(settings) as conn:
        have = {row[0]: row for row in _fetch(conn, f"SELECT {', '.join(RETURNS_COLS)} FROM funds")}
        company = dict(row for row in _fetch(conn, "SELECT founder_key, MAX(founder) FROM funds WHERE founder_key IS NOT NULL GROUP BY founder_key"))
        peers_there = {row[0]: row for row in _fetch(conn, f"SELECT {', '.join(peer_cols)} FROM fund_peers")}
        conn.commit()                              # the reads end here: what follows is one transaction of writes
        changed, gone, short = returns_to_write(mine, have)
        if short:
            log.warning("fund returns: nothing written: %s", short)
            return out | {"kept": {"funds": short}}
        codes = {row[0] for row in changed}
        part = frame[frame["code"].isin(codes)]
        out["changed"] = mysql_sink.upsert(conn, "funds", part, RETURNS_COLS)
        fresh = part[~part["code"].isin(set(have))]
        if len(fresh):                             # a fund seen for the first time: its name says which company runs it
            names = [company_from_name(n) for n in fresh["name"]]
            keys = [founder_key(n) or None for n in names]
            first = pd.DataFrame({"code": list(fresh["code"]), "name": list(fresh["name"]), "founder_key": keys,
                                  "founder": [company.get(k) or n if k else None for k, n in zip(keys, names)]})
            out["new"] = mysql_sink.upsert(conn, "funds", _clip(first, "funds"), ["code", "name", "founder", "founder_key"])
        if gone:                                   # left the table: no returns to show, and not on the platform
            blank = pd.DataFrame({"code": gone, "name": [have[c][1] for c in gone], "on_tefas": 0, "returns_as_of": None,
                                  **{c: None for c in RETURN_COLS}}, dtype="object")
            out["gone"] = mysql_sink.upsert(conn, "funds", blank, ["code", "name", "on_tefas", *RETURN_COLS, "returns_as_of"])
        mine_peers = {row[0]: row for row in _rows(peers, peer_cols)}
        if mine_peers != peers_there:
            left = sorted(set(peers_there) - set(mine_peers))
            if left:                               # an umbrella type no fund carries any more: its own row, by its key
                with conn.cursor() as cur:
                    cur.execute(f"DELETE FROM fund_peers WHERE umbrella IN ({_in(len(left))})", left)
            differ = [u for u, row in mine_peers.items() if peers_there.get(u) != row]
            out["fund_peers"] = mysql_sink.upsert(conn, "fund_peers", peers[peers["umbrella"].isin(differ)], peer_cols)
        out["wrote"] = bool(out["changed"] or out["gone"] or mine_peers != peers_there)
    return out


def month_units(monthly: list[tuple], holdings: list[tuple], assets: list[tuple]) -> dict[tuple[str, str], dict]:
    """A report month's rows grouped into what is replaced as one: per (fund, month) the row of
    ``fund_monthly``, its holdings and its asset classes, in the tables' column order."""
    units: dict[tuple[str, str], dict] = {(r[0], r[1]): {"monthly": r, "holdings": set(), "assets": set()} for r in monthly}
    for name, rows in (("holdings", holdings), ("assets", assets)):
        for r in rows:
            unit = units.get((r[0], r[1]))
            if unit is not None:                    # rows without a report row belong to nothing that is shown
                unit[name].add(r)
    return units


def months_to_write(mine: dict, have: dict, whole: float = WHOLE) -> tuple[dict[str, list[str]], dict[str, str], dict[str, int]]:
    """Which (fund, month) units an additive load replaces: ({month: funds}, {month: why it is left
    as it is}, counts). Both sides as ``month_units`` gives them, for the same months.

    A unit is written when the store's reading of it differs from the serving rows, or they have
    none; never when the serving rows are of a later week of the month than the store's. A fund
    the store has no report of keeps its serving rows. A whole month is left alone, and named,
    when this store is clearly not the one it was written from: it holds fewer of the month's
    funds than ``whole`` of those the serving database has, or the units it would replace would
    lose the figures the custody and price stores add (``DERIVED_COLS``: a store with the reports
    but without the period end's custody snapshot gives the same rows with those columns blank).
    That is judged on the share of the BIST holdings that carry the figure, before and after,
    over the units to be replaced: one fund's corrected filing moves it by little, a missing
    snapshot takes it from every unit of the month at once."""
    end = MONTHLY_COLS.index("period_end")
    kind = HOLDING_COLS.index("kind")
    at = {c: HOLDING_COLS.index(c) for c in DERIVED_COLS}
    write: dict[str, list[str]] = {}
    kept: dict[str, str] = {}
    counts = {"same": 0, "later_there": 0}
    for month in sorted({k[1] for k in mine}):
        codes = sorted(code for code, m in mine if m == month)
        there = {code for code, m in have if m == month}
        if there and len(codes) < whole * len(there):
            kept[month] = f"the serving database holds {len(there)} funds of {month}, the local store {len(codes)}"
            continue
        todo = []
        for code in codes:
            new, old = mine[(code, month)], have.get((code, month))
            if old is not None and (old["monthly"][end] or "") > (new["monthly"][end] or ""):
                counts["later_there"] += 1
            elif old is None or any(new[k] != old[k] for k in ("monthly", "holdings", "assets")):
                todo.append(code)
            else:
                counts["same"] += 1
        lost = None
        both = [code for code in todo if (code, month) in have]
        old_rows = [r for code in both for r in have[(code, month)]["holdings"] if r[kind] == "tr"]
        new_rows = [r for code in both for r in mine[(code, month)]["holdings"] if r[kind] == "tr"]
        for column, i in at.items():
            was, now = sum(r[i] is not None for r in old_rows), sum(r[i] is not None for r in new_rows)
            if was >= GUARD_SAMPLE and now / max(len(new_rows), 1) < whole * was / len(old_rows):
                lost = (f"{column} of {month}: the serving rows carry it on {was} of {len(old_rows)} holdings, "
                        f"the local store would leave it on {now} of {len(new_rows)}")
                break
        if lost:
            kept[month] = lost
        elif todo:
            write[month] = todo
    return write, kept, counts


def fund_rows_to_write(mine: list[tuple], have: dict[str, tuple], months: set[str], kept: set[str], newest: str | None,
                       since: str = HOST_FROM) -> tuple[list[str], dict[str, list[str]]]:
    """What an additive load changes in ``funds``: (funds whose report columns are written, {status: funds}).

    ``mine`` and ``have`` hold ``["code", "name", *REPORT_COLS]`` per fund. A fund's report columns
    follow its newest report, so they are written when the store's newest report of the fund is
    of one of ``months`` (the months this load may write) and not older than the one the serving
    row shows; a row that says the same already is left. A fund whose newest month's report this
    store did not read gets only its status (why there is no portfolio: pending, unread, exempt
    ...), when the serving row is of an earlier month too and ``newest`` is this store's to
    write. A fund the serving database does not know and that has no report here is the returns
    table's to add."""
    period, status, end = 2 + REPORT_COLS.index("period"), 2 + REPORT_COLS.index("report_status"), 2 + REPORT_COLS.index("period_end")
    codes: list[str] = []
    statuses: dict[str, list[str]] = {}
    for row in mine:
        code, old = row[0], have.get(row[0])
        if row[period] and row[period] >= since and row[period] in months:
            if old is not None and old[period] and (old[period] > row[period] or (old[period] == row[period] and (old[end] or "") > (row[end] or ""))):
                continue
            if old is None or old[2:] != row[2:]:
                codes.append(code)
        elif (newest and newest >= since and newest not in kept and row[status] and old is not None
              and (old[period] or "") < newest and (row[period] or "") < newest and old[status] != row[status]):
            statuses.setdefault(row[status], []).append(code)
    return codes, statuses


# the columns of a fund's row that belong to the month of its newest report (its company, status and returns stay)
DATED_COLS = [c for c in REPORT_COLS if c not in ("founder", "founder_key", "manager", "inception", "report_status")]


def this_month(today: date | None = None) -> str:
    """The month it is in Istanbul (the app's clock), "YYYY-MM": no report can be of a later one."""
    from zoneinfo import ZoneInfo

    day = today or datetime.now(ZoneInfo("Europe/Istanbul")).date()
    return f"{day.year}-{day.month:02d}"


def drop_future_months(conn, current: str) -> dict:
    """Take every report month after ``current`` out of the serving tables: its rows in
    ``fund_monthly``, ``fund_holdings`` and ``fund_assets``, and the report columns of a fund
    whose newest report it was (``DATED_COLS``; the fund's newest real report is written again by
    the load). Such a month is a misdated report an earlier parser let through (one fund's
    November 2026 file printed "KASIM-2027"); no store holds it once its file is read again, and
    an additive load, which writes only what the store holds, would never take it away. Nothing is
    committed here. Returns what was found: {} when nothing."""
    tables = ("fund_holdings", "fund_assets", "fund_monthly")
    found = {t: _fetch(conn, f"SELECT period, COUNT(*) FROM {t} WHERE period > %s GROUP BY period", [current]) for t in tables}
    funds_there = [row[0] for row in _fetch(conn, "SELECT code FROM funds WHERE period > %s ORDER BY code", [current])]
    if not funds_there and not any(found.values()):
        return {}
    with conn.cursor() as cur:
        for t in tables:
            cur.execute(f"DELETE FROM {t} WHERE period > %s", [current])
        cur.execute(f"UPDATE funds SET {', '.join(f'{c} = NULL' for c in DATED_COLS)} WHERE period > %s", [current])
    return {"months": sorted({row[0] for rows in found.values() for row in rows}), **{t: int(sum(row[1] for row in rows)) for t, rows in found.items()},
            "funds": funds_there}


def drop_unread(conn, units: dict[str, list[str]]) -> dict[str, list[str]]:
    """Take out of the serving tables the (fund, month) units, ``{month: funds}``, whose file the
    local store holds and leaves unread, and of which it holds no other report: what an earlier,
    laxer parser took from such a file (a report read from pictures without the foreign shares of
    its group D) is not shown on as the fund's portfolio. A fund whose newest report that month's
    was keeps only the columns that do not come from a report (its company from its name, its
    returns) and says ``unread``, as a full rebuild from the same store leaves it; its earlier
    months stay. Nothing is committed here. Returns what was taken out."""
    out: dict[str, list[str]] = {}
    with conn.cursor() as cur:
        for month, codes in sorted(units.items()):
            for i in range(0, len(codes), CODES_PER_STATEMENT):
                chunk = codes[i:i + CODES_PER_STATEMENT]
                for t in ("fund_holdings", "fund_assets", "fund_monthly"):
                    cur.execute(f"DELETE FROM {t} WHERE period = %s AND code IN ({_in(len(chunk))})", [month, *chunk])
                cur.execute(f"UPDATE funds SET {', '.join(f'{c} = NULL' for c in (*DATED_COLS, 'manager', 'inception'))}, report_status = 'unread' "
                            f"WHERE period = %s AND code IN ({_in(len(chunk))})", [month, *chunk])
            out[month] = sorted(codes)
    return out


def load_months(settings: Settings, since: str = HOST_FROM, today: date | None = None, dry_run: bool = False) -> dict:
    """The report months from ``since`` on that the local store holds, into the serving tables:
    each (fund, month) replaced as one unit, a month to a transaction, opened after everything was
    computed and compared. Months before ``since``, funds the store has no report of and the
    returns columns are not touched; a unit that reads the same as the serving rows is not written
    again. What the store may not replace is left and named under ``kept`` (``months_to_write``).
    A month after this one (``today``'s, in Istanbul) is never written, and the serving tables lose
    any they hold (``drop_future_months``: under ``removed``). A fund's month whose file this store
    holds and now leaves unread, with no report of it, loses its serving rows too (``drop_unread``:
    under ``withdrawn``), unless the month is one this store may not write; so does one the store
    reads from the wrong columns (``look_through``'s ``misread``). ``dry_run`` reads and compares
    as a load would and says what it would write (``would``), writing nothing."""
    from . import mysql_sink

    data = look_through(settings)
    frames = serving_frames(data)
    newest = (data.get("status") or {}).get("period")           # the month the statuses speak about: the newest one with a listing
    current = this_month(today)
    monthly = frames["fund_monthly"]
    monthly = monthly[(monthly["period"].fillna("") >= since) & (monthly["period"].fillna("") <= current)]
    months = sorted(set(monthly["period"]))
    out: dict = {"months": months, "fund_monthly": 0, "fund_holdings": 0, "fund_assets": 0, "funds": 0, "statuses": 0, "wrote": False}
    if not months:
        return out
    tables = {"fund_monthly": MONTHLY_COLS, "fund_holdings": HOLDING_COLS, "fund_assets": TABLE_COLS["fund_assets"]}
    part = {"fund_monthly": monthly, **{t: frames[t][frames[t]["period"].isin(months)] for t in ("fund_holdings", "fund_assets")}}
    mine = month_units(*(_rows(part[t], cols) for t, cols in tables.items()))
    with connect(settings, readonly=True) as store:     # the funds whose file of a month came and reads no more (or never did)
        unread = {month: sorted(code for code, why in (report_status(store, month) or {}).items() if why == "unread") for month in months}
    for unit in (data.get("status") or {}).get("misread", []):       # read, but from the wrong columns (``look_through``): as unread
        code, month = unit.split(" ")
        if month in unread and code not in unread[month]:
            unread[month] = sorted([*unread[month], code])
    fund_cols = ["code", "name", *REPORT_COLS]
    look = frames["funds"]
    with mysql_sink.connect(settings) as conn:
        if dry_run:
            removed = {"months": sorted({row[0] for t in ("fund_holdings", "fund_monthly")
                                         for row in _fetch(conn, f"SELECT DISTINCT period FROM {t} WHERE period > %s", [current])})}
            removed = removed if removed["months"] else {}
        else:
            removed = drop_future_months(conn, current)    # committed with the reads below: what follows sees the tables without it
        if removed:
            out["removed"] = removed
            log.warning("fund report months after %s taken out of the serving tables: %s", current, removed)
        there = [_fetch(conn, f"SELECT {', '.join(cols)} FROM {t} WHERE period IN ({_in(len(months))})", months) for t, cols in tables.items()]
        have_funds = {row[0]: row for row in _fetch(conn, f"SELECT {', '.join(fund_cols)} FROM funds")}
        conn.commit()                              # the reads end here; each month below is a transaction of its own
        have = month_units(*there)
        write, kept, counts = months_to_write(mine, have)
        withdrawn = {month: [code for code in unread[month] if (code, month) in have and (code, month) not in mine]
                     for month in months if month not in kept}
        withdrawn = {month: codes for month, codes in withdrawn.items() if codes}
        if dry_run:
            codes, statuses = fund_rows_to_write(_rows(look, fund_cols), have_funds, set(months) - set(kept), set(kept), newest, since)
            out["would"] = {"removed": removed, "withdrawn": withdrawn, "replaced": write, "fund_rows": codes, "statuses": statuses, **counts}
            out["dry_run"] = True
            if kept:
                out["kept"] = kept
            return out
        if withdrawn:
            out["withdrawn"] = drop_unread(conn, withdrawn)
            conn.commit()
            log.warning("fund months whose files read no more taken out of the serving tables: %s", out["withdrawn"])
        codes, statuses = fund_rows_to_write(_rows(look, fund_cols), have_funds, set(months) - set(kept), set(kept), newest, since)
        rows = look[look["code"].isin(set(codes))][fund_cols].copy()
        rows["name"] = [have_funds[c][1] if c in have_funds else n for c, n in zip(rows["code"], rows["name"])]     # the name is the returns table's
        by_month = {month: g for month, g in rows.groupby("period")}
        for month in sorted(set(write) | set(by_month)):
            codes = write.get(month, [])
            old = [c for c in codes if (c, month) in have]
            with conn.cursor() as cur:
                for i in range(0, len(old), CODES_PER_STATEMENT):       # only this month's rows of the funds being replaced
                    chunk = old[i:i + CODES_PER_STATEMENT]
                    for t in ("fund_holdings", "fund_assets", "fund_monthly"):
                        cur.execute(f"DELETE FROM {t} WHERE period = %s AND code IN ({_in(len(chunk))})", [month, *chunk])
            for t, cols in tables.items():
                frame = part[t]
                out[t] += mysql_sink.upsert(conn, t, frame[(frame["period"] == month) & frame["code"].isin(set(codes))], cols)
            if month in by_month:
                out["funds"] += mysql_sink.upsert(conn, "funds", by_month[month], fund_cols)
            conn.commit()
        for status, codes in sorted(statuses.items()):
            names = pd.DataFrame({"code": codes, "name": [have_funds[c][1] for c in codes], "report_status": status}, dtype="object")
            out["statuses"] += mysql_sink.upsert(conn, "funds", names, ["code", "name", "report_status"])
    out |= {"replaced": {m: len(c) for m, c in write.items()}, **counts}
    out["wrote"] = bool(out["fund_monthly"] or out["funds"] or out["statuses"] or out.get("removed") or out.get("withdrawn"))
    if kept:
        out["kept"] = kept
        log.warning("fund months left as they are: %s", kept)
    return out


def known_events(settings: Settings) -> pd.DataFrame:
    """``share_events`` over the whole custody store and the closes of its days."""
    from . import alpha, takas

    empty = share_events(pd.DataFrame(columns=["symbol", "date", "lots"]), pd.DataFrame())
    if not takas.db_path(settings).exists():
        return empty
    with takas.connect(settings, readonly=True) as conn:
        lots = pd.read_sql_query("SELECT symbol, date, lots FROM snapshot WHERE lots > 0", conn)
    if lots.empty:
        return empty
    first = date.fromisoformat(str(lots["date"].min())[:10]) - timedelta(days=EVENT_DAYS + 7)
    try:
        closes = alpha.load_wide(settings, first, date.today())["close"].astype("float64")
    except Exception as exc:  # noqa: BLE001 - without closes no lot step can be told from a rights issue: none is an event
        log.warning("fund restatement: no closing prices (%s)", exc)
        return empty
    return share_events(lots, closes)


def restate_plan(rows: list[tuple], events: pd.DataFrame) -> tuple[list[tuple], int, list[str]]:
    """Which serving holdings need their ``adj`` brought up to the events known now:
    (updates as (adj, code, period, symbol), rows already right, rows left as they are).

    ``rows`` are (code, period, symbol, adj, period_end) of BIST holdings. A row's ``adj`` was
    computed when its month was loaded, so it holds the events between its report and that day,
    not the ones since: an additive load never writes an older month again (October's PKART rows
    said 1 after the 13-for-1 issue of 27 November, and November's 1,991,222 lots read as a
    thirteenfold purchase). A row is raised to the product of all known events after its report
    when its ``adj`` is that of a load between them (1, or the product of the earliest few), so
    running this again changes nothing. Any other value came from closes adjusted at the time
    (another machine's price history): it is not guessed at, and named."""
    by_symbol = {sym: sorted(zip(g["ex_date"], g["ratio"])) for sym, g in events.groupby("symbol")} if not events.empty else {}
    updates: list[tuple] = []
    same, odd = 0, []
    for code, period, symbol, adj, end in rows:
        end = str(end)[:10] if end is not None else None
        if symbol not in by_symbol or not end:
            continue
        steps = [1.0]
        for ex, ratio in by_symbol[symbol]:
            if ex > end:
                steps.append(steps[-1] * float(ratio))
        if len(steps) == 1:                             # nothing since its report: its lots are today's shares as they are
            continue
        full = round(steps[-1], 4)
        have = 1.0 if adj is None else float(adj)
        if abs(have - full) <= 1e-3 * full:
            same += 1
        elif any(abs(have - k) <= 0.01 * k for k in steps[:-1]):
            updates.append((full, code, period, symbol))
        else:
            odd.append(f"{code} {period} {symbol}: adj {have:g}, the known events say {full:g}")
    return updates, same, odd


def restate_serving(settings: Settings, dry_run: bool = False) -> dict:
    """Bring the serving holdings' ``adj`` up to the bonus issues and splits the custody store knows
    (``restate_plan``): the only column of an older month this host ever writes, and only where a
    later event changed what its lots are in today's shares. ``dry_run`` reads and reports, and
    writes nothing: the nightly job runs only that (``host_funds.reports``), the write is
    ``finsent funds-restate`` by hand once the listed events are checked."""
    from . import mysql_sink

    events = known_events(settings)
    out: dict = {"events": [f"{r.symbol} {r.ex_date} x{r.ratio:g}" for r in events.itertuples()], "updated": 0, "dry_run": dry_run}
    if events.empty:
        return out
    symbols = sorted(set(events["symbol"]))
    with mysql_sink.connect(settings) as conn:
        rows = _fetch(conn, f"""SELECT h.code, h.period, h.symbol, h.adj, m.period_end FROM fund_holdings h
                                  JOIN fund_monthly m ON m.code = h.code AND m.period = h.period
                                 WHERE h.kind = 'tr' AND h.symbol IN ({_in(len(symbols))})""", symbols)
        updates, same, odd = restate_plan(rows, events)
        out |= {"same": same, "to_update": [f"{code} {period} {symbol} -> {adj:g}" for adj, code, period, symbol in updates]}
        if odd:
            out["left"] = odd
        if updates and not dry_run:
            with conn.cursor() as cur:
                cur.executemany("UPDATE fund_holdings SET adj = %s WHERE code = %s AND period = %s AND kind = 'tr' AND symbol = %s", updates)
            conn.commit()
            out["updated"] = len(updates)
    return out


def run(settings: Settings | None = None, today: date | None = None) -> dict:
    """DAG entry point: today's returns table, any portfolio reports filed since the last run, serving tables."""
    settings = settings or get_settings()
    today = today or date.today()
    out: dict = {}
    try:
        out["tefas"] = refresh_tefas(settings, today=today)
    except Exception as exc:  # noqa: BLE001 - the page layout may change; the stored table stays in use
        log.warning("TEFAS returns refresh failed: %s", exc)
        out["tefas_error"] = str(exc)[:200]
    prev = date(today.year, today.month, 1) - timedelta(days=1)                # the month whose reports are being filed
    try:                                                # every fund type: the ones that hold no shares still show their size and asset mix
        out["reports"] = update(settings, f"{prev.year}-{prev.month:02d}", everything=True, today=today)
    except Exception as exc:  # noqa: BLE001
        log.warning("fund reports update failed: %s", exc)
        out["reports_error"] = str(exc)[:200]
    try:                                                # files that are pictures of pages: read by OCR, then parsed with the rest
        out["pictures"] = ocr_scans(settings, workers=1)                      # one process: the scheduler's container is short of memory
        if out["pictures"].get("read"):
            out["reread"] = reparse(settings, only_unread=True)
    except Exception as exc:  # noqa: BLE001 - an extra: these few reports stay unread
        log.warning("reading the picture reports failed: %s", exc)
        out["pictures_error"] = str(exc)[:200]
    try:
        out["custody"] = fill_custody(settings)
    except Exception as exc:  # noqa: BLE001 - an extra: without it the custody share of a small stock stays blank
        log.warning("custody snapshots for the fund holdings failed: %s", exc)
        out["custody_error"] = str(exc)[:200]
    try:
        out["serving"] = load_serving_db(settings)
    except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; serving can be reloaded
        log.warning("fund serving load failed: %s", exc)
        out["serving_error"] = str(exc)[:200]
    return out


def status(settings: Settings) -> dict:
    path = Path(settings.funds_db_path)
    if not path.exists():
        return {"exists": False}
    with connect(settings, readonly=True) as conn:
        one = lambda q: conn.execute(q).fetchone()[0]  # noqa: E731
        return {"exists": True, "listed": one("SELECT COUNT(*) FROM disclosure"), "pdfs": one("SELECT COUNT(*) FROM raw"),
                "reports": one("SELECT COUNT(*) FROM report"), "funds": one("SELECT COUNT(DISTINCT code) FROM report"),
                "periods": [r[0] for r in conn.execute("SELECT DISTINCT period FROM report ORDER BY period")],
                "holdings": one("SELECT COUNT(*) FROM holding"), "failed": one("SELECT COUNT(*) FROM failed"),
                "tefas_as_of": one("SELECT MAX(as_of) FROM tefas"), "size_mb": round(path.stat().st_size / 2 ** 20, 1)}


def main() -> None:  # pragma: no cover - convenience for `python -m finsent.funds 2026-10`
    import sys

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(json.dumps(update(get_settings(), sys.argv[1]), indent=1))


if __name__ == "__main__":  # pragma: no cover
    main()
