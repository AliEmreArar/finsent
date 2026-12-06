"""Company financial statements ("mali tablolar"): balance sheet, income statement, cash flow.

Two sources, one shape:

Borsa İstanbul   İş Yatırım's MaliTablo answer (the table behind its company cards):

                     GET .../Common/Data.aspx/MaliTablo?companyCode=THYAO&exchange=TRY&financialGroup=XI_29
                         &year1=2026&period1=9&year2=2026&period2=6&year3=2026&period3=3&year4=2025&period4=12

                 One small JSON per company and four quarter ends: every line of the three statements
                 (and a few notes: depreciation, export sales, the net foreign-currency position) as
                 ``{"itemCode", "itemDescTr", "itemDescEng", "value1".."value4"}``, values as strings,
                 null for a period not published. The figures are those filed with KAP (checked to the
                 lira against KAP's own XBRL tables for MANAS 2026/9). KAP itself has the same tables
                 only as a 5 MB page per filing with two periods in it, and banks in another layout:
                 fine as a check, poor for five years of history.

                 The layout ("financial group") differs by kind of company and an item code means a
                 different line in each: XI_29 = companies that file the common IFRS layout, UFRS_K =
                 banks, UFRS = insurers. The wrong group answers ``ok`` with no lines; the groups are
                 tried in that order and the answer is remembered per company.

US stocks        SEC EDGAR's XBRL "company facts" (one JSON per company with every figure it ever
                 tagged in a 10-Q or 10-K): official, free, structured. The concepts a company uses
                 vary (Apple's revenue is RevenueFromContractWithCustomerExcludingAssessedTax, its
                 "Revenues" ends in 2018), so each line of ``US_LINES`` names candidates in order.

Both are stored the same way: one document per company and period, ``{line code: value}``, with
the period's length. Income-statement and cash-flow lines are cumulative from the start of the
fiscal year (3, 6, 9, 12 months), as filed; a single quarter is the difference of two documents
of the same fiscal year, which the page and the assistant compute. Balance-sheet lines are the
position at the period's end.

Rules for this module (the data is somebody else's service):

* an honest, generic User-Agent (FINSENT_FINANCIALS_USER_AGENT, FINSENT_SEC_USER_AGENT); no login,
  no protection is bypassed; nothing personal is sent;
* requests are spaced (FINSENT_FINANCIALS_INTERVAL_S, 3 s by default for İş Yatırım: its robots.txt
  does not invite robots to the path this answer lives under, so the volume stays at a few requests
  per company per filing season; FINSENT_SEC_INTERVAL_S, 1 s, for SEC, which allows ten a second);
* every reply is stored (raw, zlib) in a local SQLite file next to what was read from it, and a
  period this store holds is never asked for again; a period asked for and not there yet is noted
  (``gap``) and asked again only by the rules of ``plan_bist``;
* a source that says to slow down (403, 429) stops the run (``SourceRefused``), and so do five
  failures in a row.

The serving database gets three tables (backend/sql/schema.sql): ``financial_periods`` (the
documents of the last ``YEARS`` years), ``financial_lines`` (the names of the lines of each
layout, in order) and ``financial_summary`` (one row per company: trailing-twelve-month profit,
equity, net debt, margins). Writes add and correct; nothing is removed. Ratios that need a price
(P/E, P/B) are computed by the backend from the newest close.

    finsent financials-backfill --symbols THYAO,AKBNK        # history into the local store
    finsent financials-backfill --market us --symbols AAPL
    finsent financials-load                                   # the store into the serving database
    finsent financials-status
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
import sqlite3
import time
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import Settings

log = logging.getLogger(__name__)

ISY_URL = "https://www.isyatirim.com.tr/_layouts/15/IsYatirim.Website/Common/Data.aspx/MaliTablo"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
GROUPS = ("XI_29", "UFRS_K", "UFRS")      # İş Yatırım's layouts, in the order they are tried
US_GROUP = "US_GAAP"
SOURCE = {"bist": "isyatirim", "us": "sec"}
CURRENCY = {"bist": "TRY", "us": "USD"}
YEARS = 5                    # history kept in the serving database (and asked for by a backfill)
PER_REQUEST = 4              # İş Yatırım answers four periods per request (a fifth is ignored)
MAX_FAILURES = 5             # this many failed requests in a row end the run
SETTLE_DAYS = 7              # a quarter that ended less than this long ago is nobody's yet
FILED_DAYS = 10              # a company that filed a report is asked (once a day) for this long after
SWEEP_FROM, SWEEP_TO = 75, 180      # days after a quarter end: every deadline has passed, the late filers are looked for
SWEEP_EVERY = 14             # ... at most once in this many days per company
SWEEP_TRIES = 3              # ... and this many times per period
FINAL_GAP_DAYS = SWEEP_TO    # a period asked for this long after its end and not there: the source will not have it
NONE_AGAIN_DAYS = 90         # a company the source had no statements for is asked again after this long
US_DUE_DAYS = 125            # a US company whose newest period ended this long ago has filed the next one
US_AGAIN_DAYS = 7            # ... and is asked again weekly until it has
US_STALE_DAYS = 200          # ... monthly after this (delisted, or a filer that stopped)
TICKERS_DAYS = 30            # SEC's ticker -> CIK list is fetched again after this long
FAIL_DAYS, FAIL_TRIES = 7, 3       # a company whose request failed is not asked again that day, nor after this many failures in this many days

SCHEMA = """
CREATE TABLE IF NOT EXISTS company (
    market TEXT NOT NULL, symbol TEXT NOT NULL,
    grp TEXT,                -- the source's layout; '' = the source has no statements for it; NULL = never asked
    cik INTEGER, checked_at TEXT, fetched_at TEXT,
    PRIMARY KEY (market, symbol)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS raw (
    id INTEGER PRIMARY KEY, market TEXT NOT NULL, symbol TEXT NOT NULL, grp TEXT NOT NULL,
    ask TEXT NOT NULL, fetched_at TEXT NOT NULL, payload BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS idx_raw_symbol ON raw(market, symbol);
CREATE TABLE IF NOT EXISTS period (
    market TEXT NOT NULL, symbol TEXT NOT NULL, period TEXT NOT NULL,     -- YYYY-MM: the month the period ends in
    grp TEXT NOT NULL, months INTEGER NOT NULL, fiscal_year INTEGER NOT NULL, period_end TEXT NOT NULL,
    currency TEXT NOT NULL, items TEXT NOT NULL, raw_id INTEGER, fetched_at TEXT NOT NULL,
    PRIMARY KEY (market, symbol, period)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS line (
    grp TEXT NOT NULL, code TEXT NOT NULL, pos INTEGER NOT NULL, statement TEXT NOT NULL, depth INTEGER NOT NULL,
    label_tr TEXT NOT NULL, label_en TEXT, PRIMARY KEY (grp, code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS gap (
    market TEXT NOT NULL, symbol TEXT NOT NULL, period TEXT NOT NULL, asked_at TEXT NOT NULL, tries INTEGER NOT NULL,
    PRIMARY KEY (market, symbol, period)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS failed (
    market TEXT NOT NULL, symbol TEXT NOT NULL, ask TEXT NOT NULL, at TEXT NOT NULL, error TEXT);
CREATE TABLE IF NOT EXISTS sec_ticker (
    ticker TEXT NOT NULL PRIMARY KEY, cik INTEGER NOT NULL, title TEXT, fetched_at TEXT NOT NULL) WITHOUT ROWID;
"""


class SourceRefused(RuntimeError):
    """The source said to slow down or stop (403, 429): nothing more is asked of it in this run."""


# --------------------------------------------------------------------------- periods (pure)
def period_of(day: date) -> str:
    return f"{day.year}-{day.month:02d}"


def month_end(period: str) -> date:
    y, m = int(period[:4]), int(period[5:7])
    return date(y, m, calendar.monthrange(y, m)[1])


def shift(period: str, quarters: int) -> str:
    """A quarter end ``quarters`` quarters later (negative: earlier)."""
    n = int(period[:4]) * 12 + int(period[5:7]) - 1 + 3 * quarters
    return f"{n // 12}-{n % 12 + 1:02d}"


def quarter_end_before(day: date) -> str:
    """The newest quarter end (March, June, September, December) that is over before ``day``."""
    y, m = day.year, (day.month - 1) // 3 * 3          # the quarter end month before the quarter ``day`` is in
    if m == 0:
        y, m = y - 1, 12
    return f"{y}-{m:02d}"


def latest_period(today: date) -> str:
    """The newest quarter end a company can have reported: one that ended ``SETTLE_DAYS`` ago."""
    return quarter_end_before(today - timedelta(days=SETTLE_DAYS))


def sweep_period(today: date) -> str | None:
    """The quarter whose filing deadlines have all passed and whose late filers are still looked for, if any."""
    p = quarter_end_before(today)
    for _ in range(3):
        age = (today - month_end(p)).days
        if SWEEP_FROM <= age <= SWEEP_TO:
            return p
        p = shift(p, -1)
    return None


def chunk(newest: str) -> tuple[str, ...]:
    """The four quarter ends one İş Yatırım request asks for, newest first."""
    return tuple(shift(newest, -i) for i in range(PER_REQUEST))


def _day(text) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10]) if text else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- İş Yatırım (pure)
def statement_of(group: str, code: str) -> str:
    """Which statement a line belongs to: bs (balance sheet), is (income), cf (cash flow), ex (notes).
    İş Yatırım's codes start with 1 (assets), 2 (liabilities and equity), 3 (income statement);
    in the companies' layout 4C... is the cash-flow summary and the other 4... lines are notes."""
    if code[:1] in ("1", "2"):
        return "bs"
    if code[:1] == "3":
        return "is"
    if group == "XI_29" and code.startswith("4C"):
        return "cf"
    return "ex"


def depth_of(group: str, label: str) -> int:
    """How far a line is indented under its total. The companies' layout indents by two spaces a
    level; the banks' numbers their lines (I., 2.1, 2.1.1); the insurers' indent by one space a
    level starting from one."""
    text = label.lstrip()
    spaces = len(label) - len(text)
    if group == "UFRS_K":
        m = re.match(r"(\d+(?:\.\d+)+)\s", text)
        return len(m.group(1).split(".")) - 1 if m else 0
    if group == "UFRS":
        return max(0, min(3, spaces - 1))
    return min(3, spaces // 2)


def _number(v) -> float | None:
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", "."))
    except ValueError:
        return None
    return None if f != f else f


def parse_isy(text: str, periods: tuple[str, ...]) -> dict:
    """One MaliTablo answer: ``{"empty": bool, "lines": [(code, pos, statement, depth, label_tr,
    label_en)], "values": {period: {code: value}}}``. ``periods`` are the four asked for, in the
    order of ``value1``..``value4``. A period is in ``values`` only when one of its lines has a
    figure; zeros are kept (the source writes 0 for a line that is empty in a layout). ``empty``:
    the source does not know this company in this layout (it answers ok with no lines)."""
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("ok") is False:
        raise ValueError(f"İş Yatırım answered an error: {str((data or {}).get('errorDescription') if isinstance(data, dict) else data)[:160]}")
    rows = data.get("value") or []
    if not rows:
        return {"empty": True, "lines": [], "values": {}}
    lines, values = [], {p: {} for p in periods}
    seen = set()
    for pos, r in enumerate(rows):
        code = str(r.get("itemCode") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        raw_label = str(r.get("itemDescTr") or code).replace("\xa0", " ").rstrip()
        en = " ".join(str(r.get("itemDescEng") or "").replace("\xa0", " ").split()) or None
        lines.append([code, pos, raw_label, en])
        for i, p in enumerate(periods):
            v = _number(r.get(f"value{i + 1}"))
            if v is not None:
                values[p][code] = v
    return {"empty": False, "lines": lines, "values": {p: v for p, v in values.items() if any(x != 0 for x in v.values())}}


def isy_lines(group: str, lines: list) -> list[tuple]:
    """``parse_isy``'s lines with the statement and indentation of ``group``."""
    return [(code, pos, statement_of(group, code), depth_of(group, label), label.strip(), en) for code, pos, label, en in lines]


# --------------------------------------------------------------------------- SEC company facts (pure)
# code, statement, depth, Turkish label, English label, candidate concepts (first that has the period wins), sign
US_LINES: tuple[tuple[str, str, int, str, str, tuple[str, ...], int], ...] = (
    ("CurrentAssets", "bs", 0, "Dönen Varlıklar", "Current assets", ("AssetsCurrent",), 1),
    ("Cash", "bs", 1, "Nakit ve Nakit Benzerleri", "Cash and equivalents",
     ("CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"), 1),
    ("ShortInvest", "bs", 1, "Kısa Vadeli Finansal Yatırımlar", "Short-term investments",
     ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"), 1),
    ("Receivables", "bs", 1, "Ticari Alacaklar", "Accounts receivable", ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"), 1),
    ("Inventory", "bs", 1, "Stoklar", "Inventories", ("InventoryNet",), 1),
    ("PPE", "bs", 1, "Maddi Duran Varlıklar", "Property, plant and equipment", ("PropertyPlantAndEquipmentNet",), 1),
    ("Goodwill", "bs", 1, "Şerefiye", "Goodwill", ("Goodwill",), 1),
    ("Intangibles", "bs", 1, "Maddi Olmayan Duran Varlıklar", "Intangible assets",
     ("IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"), 1),
    ("Assets", "bs", 0, "TOPLAM VARLIKLAR", "Total assets", ("Assets",), 1),
    ("CurrentLiabilities", "bs", 0, "Kısa Vadeli Yükümlülükler", "Current liabilities", ("LiabilitiesCurrent",), 1),
    ("Payables", "bs", 1, "Ticari Borçlar", "Accounts payable", ("AccountsPayableCurrent",), 1),
    ("ShortDebt", "bs", 1, "Kısa Vadeli Finansal Borçlar", "Short-term debt",                     # a sum of these: ``short_debt``
     ("DebtCurrent", "LongTermDebtCurrent", "ShortTermBorrowings", "CommercialPaper"), 1),
    ("LongDebt", "bs", 1, "Uzun Vadeli Finansal Borçlar", "Long-term debt", ("LongTermDebtNoncurrent", "LongTermDebt"), 1),
    ("Liabilities", "bs", 0, "Toplam Yükümlülükler", "Total liabilities", ("Liabilities",), 1),
    ("EquityTotal", "bs", 0, "Özkaynaklar", "Total equity",
     ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity"), 1),
    ("Equity", "bs", 1, "Ana Ortaklığa Ait Özkaynaklar", "Shareholders' equity", ("StockholdersEquity",), 1),
    ("LiabEquity", "bs", 0, "TOPLAM KAYNAKLAR", "Total liabilities and equity", ("LiabilitiesAndStockholdersEquity",), 1),
    ("Revenue", "is", 0, "Satış Gelirleri", "Revenue",
     ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
      "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenuesNetOfInterestExpense"), 1),
    ("CostOfRevenue", "is", 1, "Satışların Maliyeti (-)", "Cost of revenue",
     ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"), -1),
    ("GrossProfit", "is", 0, "BRÜT KÂR (ZARAR)", "Gross profit", ("GrossProfit",), 1),
    ("RnD", "is", 1, "Araştırma ve Geliştirme Giderleri (-)", "Research and development", ("ResearchAndDevelopmentExpense",), -1),
    ("SGA", "is", 1, "Pazarlama, Satış ve Genel Yönetim Giderleri (-)", "Selling, general and administrative",
     ("SellingGeneralAndAdministrativeExpense",), -1),
    ("OperatingIncome", "is", 0, "FAALİYET KÂRI (ZARARI)", "Operating income", ("OperatingIncomeLoss",), 1),
    ("InterestExpense", "is", 1, "Faiz Giderleri (-)", "Interest expense", ("InterestExpense", "InterestExpenseNonoperating"), -1),
    ("PreTax", "is", 0, "VERGİ ÖNCESİ KÂR (ZARAR)", "Income before taxes",
     ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"), 1),
    ("Tax", "is", 1, "Vergi Gideri (-)", "Income tax", ("IncomeTaxExpenseBenefit",), -1),
    ("NetIncome", "is", 0, "NET DÖNEM KÂRI (ANA ORTAKLIK)", "Net income", ("NetIncomeLoss", "ProfitLoss"), 1),
    ("EPSDiluted", "is", 1, "Seyreltilmiş Hisse Başına Kazanç ($)", "Diluted EPS", ("EarningsPerShareDiluted", "EarningsPerShareBasic"), 1),
    ("OperatingCF", "cf", 0, "İşletme Faaliyetlerinden Nakit", "Operating cash flow",
     ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"), 1),
    ("DandA", "cf", 1, "Amortisman ve İtfa Payları", "Depreciation and amortization",
     ("DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization",
      "DepreciationAmortizationAndOther"), 1),
    ("Capex", "cf", 1, "Sabit Sermaye Yatırımları (-)", "Capital expenditures", ("PaymentsToAcquirePropertyPlantAndEquipment",), -1),
    ("InvestingCF", "cf", 0, "Yatırım Faaliyetlerinden Nakit", "Investing cash flow",
     ("NetCashProvidedByUsedInInvestingActivities", "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"), 1),
    ("Dividends", "cf", 1, "Ödenen Temettüler (-)", "Dividends paid", ("PaymentsOfDividends", "PaymentsOfDividendsCommonStock"), -1),
    ("Buyback", "cf", 1, "Hisse Geri Alımları (-)", "Share repurchases", ("PaymentsForRepurchaseOfCommonStock",), -1),
    ("FinancingCF", "cf", 0, "Finansman Faaliyetlerinden Nakit", "Financing cash flow",
     ("NetCashProvidedByUsedInFinancingActivities", "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations"), 1),
    ("FCF", "cf", 0, "Serbest Nakit Akışı", "Free cash flow", (), 1),      # operating cash flow + capital expenditures (negative)
    ("Shares", "ex", 0, "Dolaşımdaki Pay Sayısı", "Shares outstanding", ("EntityCommonStockSharesOutstanding",), 1),
)
US_FORMS = ("10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT", "20-F", "40-F")


def us_lines() -> list[tuple]:
    return [(code, pos, st, depth, tr, en) for pos, (code, st, depth, tr, en, _c, _s) in enumerate(US_LINES)]


def _months(start: date, end: date) -> int:
    return round((end - start).days / 30.44)


def fiscal_year(start: date) -> int:
    """A fiscal year is named after the calendar year it ends in (Apple's year to September 2026 is
    2026); a 52/53-week year that runs into the first days of January keeps the year before."""
    end = start + timedelta(days=364)
    return end.year if (end.month, end.day) > (1, 7) else end.year - 1


def parse_sec(text: str) -> list[dict]:
    """One company's facts as period documents: ``[{"period", "months", "fiscal_year",
    "period_end", "items"}]``, oldest first.

    Fiscal years are found from the figures themselves: the ends of the twelve-month durations
    are the fiscal year ends, and a period's length is counted from the year end before it (a 10-Q's
    ``fy``/``fp`` describe the filing, not the period, and comparatives repeat with the newer
    filing's labels). A duration figure belongs to a period when it runs from the day after that
    fiscal year end to the period's end: the cumulative figure, as İş Yatırım gives them. When a
    period's figure was filed more than once (restated in a later filing), the latest filing's
    value is kept. The first fiscal year of a company's history has no year end before it and is
    left out."""
    data = json.loads(text)
    facts = data.get("facts") or {}
    gaap, dei = facts.get("us-gaap") or {}, facts.get("dei") or {}

    def series(concept: str) -> list[dict]:
        node = gaap.get(concept) or dei.get(concept) or {}
        units = node.get("units") or {}
        for unit in ("USD", "USD/shares", "shares"):
            if unit in units:
                return [f for f in units[unit] if str(f.get("form") or "") in US_FORMS and f.get("end")]
        return []

    by_concept = {c: series(c) for code, _st, _d, _tr, _en, cands, _s in US_LINES if code != "Shares" for c in cands}
    year_ends: set[date] = set()
    for c in ("NetIncomeLoss", "ProfitLoss", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
              "NetCashProvidedByUsedInOperatingActivities"):
        for f in by_concept.get(c) or series(c):
            s, e = _day(f.get("start")), _day(f.get("end"))
            if s and e and 350 <= (e - s).days <= 380:
                year_ends.add(e)
    if not year_ends:
        return []
    ends = sorted(year_ends)
    period_ends: set[date] = set()
    for fs in by_concept.values():
        for f in fs:
            e = _day(f.get("end"))
            if e and e > ends[0]:
                period_ends.add(e)
    at_end: dict[str, dict[date, list[dict]]] = {}             # concept -> period end -> its facts
    for c, fs in by_concept.items():
        for f in fs:
            at_end.setdefault(c, {}).setdefault(_day(f.get("end")), []).append(f)
    docs = {}
    for e in sorted(period_ends):
        before = [y for y in ends if y < e - timedelta(days=5)]
        if not before:
            continue
        start = before[-1] + timedelta(days=1)
        months = _months(start, e)
        if months not in (3, 6, 9, 12):
            continue
        def fact(c: str, st: str) -> float | None:
            """Concept ``c`` at this period: a position at its end (balance sheet) or the
            cumulative figure from the fiscal year's start; the latest filing's when restated."""
            best = None
            for f in at_end.get(c, {}).get(e, ()):
                s = _day(f.get("start"))
                if st == "bs":
                    if s is not None:
                        continue
                elif s is None or abs((s - start).days) > 4:
                    continue
                if best is None or str(f.get("filed") or "") > str(best.get("filed") or ""):
                    best = f
            return None if best is None else _number(best.get("val"))

        items: dict[str, float] = {}
        for code, st, _d, _tr, _en, cands, sign in US_LINES:
            if code == "Shares":
                continue
            if code == "ShortDebt":                 # parts that add up, not alternatives (``short_debt``)
                v = short_debt(lambda c: fact(c, "bs"))
                if v is not None:
                    items[code] = sign * v
                continue
            for c in cands:
                v = fact(c, st)
                if v is not None:
                    # SEC tags an expense or a payment as a positive amount (a tax benefit as a negative one); the
                    # statements here show what goes out as negative, as Borsa İstanbul's do
                    items[code] = sign * v
                    break
        if "OperatingCF" in items and "Capex" in items:
            items["FCF"] = items["OperatingCF"] + items["Capex"]
        if not any(k in items for k in ("Assets", "Revenue", "NetIncome", "OperatingCF")):
            continue
        docs[period_of(e)] = {"period": period_of(e), "months": months, "fiscal_year": fiscal_year(start),
                              "period_end": e.isoformat(), "items": items}
    # shares outstanding come from the cover page, dated a few weeks after the period: the latest is put on the newest period
    if docs:
        total = cover_shares(series("EntityCommonStockSharesOutstanding"))
        if total:
            docs[max(docs)]["items"]["Shares"] = total
    return [docs[k] for k in sorted(docs)]


def short_debt(value) -> float | None:
    """Short-term financial debt at a balance-sheet date, ``value(concept)`` giving a concept's
    figure there (or None). ``DebtCurrent`` is the whole of it where a company tags it. Otherwise
    the parts are added up: the current portion of long-term debt, and the short-term borrowings
    beside it, which are not an alternative to it (Apple: 9.9 bn of the former and 2.0 bn of
    commercial paper in September 2026). ``ShortTermBorrowings`` usually already includes commercial
    paper, so commercial paper counts only when it is not tagged."""
    whole = value("DebtCurrent")
    if whole is not None:
        return whole
    parts = [value("LongTermDebtCurrent"), value("ShortTermBorrowings")]
    if parts[1] is None:
        parts[1] = value("CommercialPaper")
    parts = [p for p in parts if p is not None]
    return float(sum(parts)) if parts else None


def cover_shares(facts: list[dict]) -> float | None:
    """The shares outstanding of the newest cover page. A company with several classes of common
    stock (Alphabet, Meta, Fox...) tags one figure per class in the same filing, with the same date:
    they are added up (taking one of them would make the market value, and P/E and P/B with it, a
    fraction of what it is). Classes that are not worth the same (Berkshire's A and B) are counted
    one for one, which is the best a single count can do."""
    facts = [f for f in facts if _number(f.get("val"))]
    if not facts:
        return None
    newest = max(facts, key=lambda f: (str(f["end"]), str(f.get("filed") or "")))
    same = [f for f in facts if f["end"] == newest["end"] and f.get("accn") == newest.get("accn")]
    return float(sum(float(f["val"]) for f in same))


# --------------------------------------------------------------------------- key figures (pure)
# The lines behind each key figure, the first that has one wins (``_first``). Companies: the parent's share
# (3Z, 2O), the total where a company leaves the split empty (3L, 2N). Banks: "Grubun Karı" (3ZA) is the
# parent's profit, but their equity (2O, XVI. ÖZKAYNAKLAR) is the total, minorities included; insurers file
# both totals (3Z, 2O "Özsermaye Toplamı"). ``EQUITY_BASIS`` says which; the page and the assistant say so too.
KEYS: dict[str, dict[str, tuple[str, ...]]] = {
    "XI_29": {"revenue": ("3C",), "gross": ("3D",), "operating": ("3DF",), "net": ("3Z", "3L"), "da": ("4B",), "assets": ("1BL",),
              "equity": ("2O", "2N"), "capital": ("2OA",), "cash": ("1AA",), "st_invest": ("1AB",)},
    "UFRS_K": {"net": ("3ZA", "3Z"), "assets": ("1Z",), "equity": ("2O",), "capital": ("2OA",), "revenue": ()},
    "UFRS": {"net": ("3Z",), "assets": ("1Z",), "equity": ("2O",), "capital": ("2MEA", "2MEB")},
    US_GROUP: {"revenue": ("Revenue",), "gross": ("GrossProfit",), "operating": ("OperatingIncome",), "net": ("NetIncome",), "da": ("DandA",),
               "assets": ("Assets",), "equity": ("Equity", "EquityTotal"), "cash": ("Cash",), "st_invest": ("ShortInvest",), "shares": ("Shares",)},
}
# financial debt: every line is added up (companies: short and long bank loans and other financial liabilities, leases included)
DEBT = {"XI_29": ("2AA", "2AAG", "2BA", "2BB"), US_GROUP: ("ShortDebt", "LongDebt")}
EQUITY_BASIS = {"XI_29": "parent", US_GROUP: "parent", "UFRS_K": "total", "UFRS": "total"}
SUMMARY_COLS = ["symbol", "market", "fin_group", "period", "currency", "revenue_ttm", "gross_profit_ttm", "operating_profit_ttm",
                "net_profit_ttm", "ebitda_ttm", "total_assets", "equity", "net_debt", "cash", "financial_debt", "paid_capital", "shares",
                "gross_margin", "net_margin", "roe", "updated_at"]


def _first(items: dict, codes: tuple[str, ...]) -> float | None:
    """The first of ``codes`` that has a figure. A zero is passed over while another candidate is
    left: İş Yatırım writes 0 for a line that is empty in a layout, and a company that does not
    split its profit or equity into the parent's and the minorities' share (most solo filers) has
    0 in "Ana Ortaklık Payları" (3Z) and "Ana Ortaklığa Ait Özkaynaklar" (2O) and the figure in
    the total (3L, 2N). The last candidate's zero is a zero."""
    for i, c in enumerate(codes):
        v = items.get(c)
        if v is None or (v == 0 and i < len(codes) - 1):
            continue
        return float(v)
    return None


def ttm(docs: dict[tuple[int, int], dict], latest: tuple[int, int], codes: tuple[str, ...]) -> float | None:
    """A cumulative line over the last twelve months at ``latest`` (fiscal year, months): the
    year itself at a year end; otherwise this year's months, plus last year, minus last year's same
    months. None when one of the three is missing."""
    fy, months = latest
    now = _first(docs[latest]["items"], codes) if latest in docs else None
    if now is None or months == 12:
        return now
    year, same = docs.get((fy - 1, 12)), docs.get((fy - 1, months))
    a = _first(year["items"], codes) if year else None
    b = _first(same["items"], codes) if same else None
    return None if a is None or b is None else now + a - b


def summarize(symbol: str, market: str, group: str, docs: list[dict], now: datetime | None = None) -> dict | None:
    """One company's key figures from its period documents (``period``, ``months``,
    ``fiscal_year``, ``items``): the newest period's balance sheet and the trailing twelve months of
    the flows. Margins are of revenue; ROE is the trailing twelve months' net profit (the parent's
    share) over the parent's equity at the period end (a bank's and an insurer's equity, and an
    insurer's profit, are totals with the minorities' share in them: ``EQUITY_BASIS``). Net debt (companies, US) is financial debt
    less cash and short-term financial investments; a bank's or an insurer's has no meaning and is
    left out (for a US filer: one without current assets, which is how banks and insurers file).
    Paid-in capital is the number of shares at Borsa İstanbul (one lira nominal each)."""
    if not docs:
        return None
    keys = KEYS.get(group, {})
    by = {(int(d["fiscal_year"]), int(d["months"])): d for d in docs}
    newest = max(docs, key=lambda d: (str(d.get("period_end") or month_end(d["period"])), d["period"]))
    at = (int(newest["fiscal_year"]), int(newest["months"]))
    items = newest["items"]
    flow = {k: ttm(by, at, keys.get(k, ())) if keys.get(k) else None for k in ("revenue", "gross", "operating", "net", "da")}
    equity = _first(items, keys.get("equity", ()))
    cash = _first(items, keys.get("cash", ())) if keys.get("cash") else None
    st = _first(items, keys.get("st_invest", ())) if keys.get("st_invest") else None
    debt_lines = [items[c] for c in DEBT.get(group, ()) if items.get(c) is not None]
    debt = float(sum(debt_lines)) if debt_lines else None
    capital = _first(items, keys.get("capital", ())) if keys.get("capital") else None
    shares = _first(items, keys["shares"]) if keys.get("shares") else capital
    rev = flow["revenue"]
    # a US bank or insurer files the same concepts without current assets: its "net debt" means nothing
    financial = group == US_GROUP and "CurrentAssets" not in items
    ratio = lambda a, b: a / b if a is not None and b not in (None, 0) and b > 0 else None  # noqa: E731
    return {
        "symbol": symbol, "market": market, "fin_group": group, "period": newest["period"], "currency": CURRENCY.get(market, "TRY"),
        "revenue_ttm": rev, "gross_profit_ttm": flow["gross"], "operating_profit_ttm": flow["operating"], "net_profit_ttm": flow["net"],
        "ebitda_ttm": flow["operating"] + flow["da"] if flow["operating"] is not None and flow["da"] is not None else None,
        "total_assets": _first(items, keys.get("assets", ())), "equity": equity,
        "net_debt": debt - (cash or 0.0) - (st or 0.0) if debt is not None and group in DEBT and not financial else None,
        "cash": cash, "financial_debt": debt, "paid_capital": capital, "shares": shares,
        "gross_margin": ratio(flow["gross"], rev), "net_margin": ratio(flow["net"], rev), "roe": ratio(flow["net"], equity),
        "updated_at": f"{(now or datetime.now()):%Y-%m-%d %H:%M:%S}",
    }


# --------------------------------------------------------------------------- the local store
def connect(settings: Settings, readonly: bool = False) -> sqlite3.Connection:
    path = Path(settings.financials_db_path)
    if readonly:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=120)
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
        except sqlite3.OperationalError:                # a writer was killed mid-transaction: one writable open rolls its journal back
            conn.close()
            sqlite3.connect(path, timeout=120).execute("SELECT COUNT(*) FROM sqlite_master").fetchall()
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=120)
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=120)
    conn.executescript(SCHEMA)
    return conn


def _now(now: datetime | None = None) -> str:
    return f"{(now or datetime.now()):%Y-%m-%d %H:%M:%S}"


def _put_lines(conn, group: str, lines: list[tuple]) -> None:
    conn.executemany("""INSERT INTO line (grp, code, pos, statement, depth, label_tr, label_en) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (grp, code) DO UPDATE SET pos = excluded.pos, statement = excluded.statement, depth = excluded.depth,
                        label_tr = excluded.label_tr, label_en = COALESCE(excluded.label_en, line.label_en)""",
                     [(group, *row) for row in lines])


def _put_period(conn, market: str, symbol: str, doc: dict, group: str, raw_id: int | None, at: str) -> None:
    conn.execute("""INSERT INTO period (market, symbol, period, grp, months, fiscal_year, period_end, currency, items, raw_id, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (market, symbol, period) DO UPDATE SET grp = excluded.grp, months = excluded.months,
                    fiscal_year = excluded.fiscal_year, period_end = excluded.period_end, currency = excluded.currency,
                    items = excluded.items, raw_id = excluded.raw_id, fetched_at = excluded.fetched_at
                    WHERE period.items != excluded.items OR period.grp != excluded.grp""",
                 (market, symbol, doc["period"], group, int(doc["months"]), int(doc["fiscal_year"]), doc["period_end"], CURRENCY[market],
                  json.dumps(doc["items"], sort_keys=True, separators=(",", ":")), raw_id, at))


def _raw(conn, market: str, symbol: str, group: str, ask: str, text: str, at: str) -> int:
    cur = conn.execute("INSERT INTO raw (market, symbol, grp, ask, fetched_at, payload) VALUES (?, ?, ?, ?, ?, ?)",
                       (market, symbol, group, ask, at, zlib.compress(text.encode("utf-8"), 6)))
    return int(cur.lastrowid)


def _gap(conn, symbol: str, period: str, at: str) -> None:
    """A Borsa İstanbul period asked for and not there (``plan_bist`` reads when and how often)."""
    conn.execute("""INSERT INTO gap (market, symbol, period, asked_at, tries) VALUES ('bist', ?, ?, ?, 1)
                    ON CONFLICT (market, symbol, period) DO UPDATE SET asked_at = excluded.asked_at, tries = gap.tries + 1""",
                 (symbol, period, at))


def store_isy(conn, symbol: str, group: str, periods: tuple[str, ...], text: str, now: datetime | None = None) -> dict:
    """One MaliTablo answer into the store: the raw reply, the layout's lines, a document for each
    period that has figures, a gap for each asked period that has none. ``{"empty", "stored",
    "missing"}``; an empty answer (wrong layout) keeps its raw reply and nothing else."""
    at = _now(now)
    parsed = parse_isy(text, periods)
    raw_id = _raw(conn, "bist", symbol, group, ",".join(periods), text, at)
    if parsed["empty"]:
        return {"empty": True, "stored": 0, "missing": 0}
    _put_lines(conn, group, isy_lines(group, parsed["lines"]))
    stored = 0
    for p in periods:
        items = parsed["values"].get(p)
        if items:
            _put_period(conn, "bist", symbol, {"period": p, "months": int(p[5:7]), "fiscal_year": int(p[:4]),
                                               "period_end": month_end(p).isoformat(), "items": items}, group, raw_id, at)
            conn.execute("DELETE FROM gap WHERE market = 'bist' AND symbol = ? AND period = ?", (symbol, p))
            stored += 1
        else:
            _gap(conn, symbol, p, at)
    conn.execute("""INSERT INTO company (market, symbol, grp, checked_at, fetched_at) VALUES ('bist', ?, ?, ?, ?)
                    ON CONFLICT (market, symbol) DO UPDATE SET grp = excluded.grp, checked_at = excluded.checked_at, fetched_at = excluded.fetched_at""",
                 (symbol, group, at, at))
    return {"empty": False, "stored": stored, "missing": len(periods) - stored}


def mark_none(conn, market: str, symbol: str, now: datetime | None = None) -> None:
    """The source has no statements for this company in any layout (a fund, a new listing it has not added)."""
    at = _now(now)
    conn.execute("""INSERT INTO company (market, symbol, grp, checked_at) VALUES (?, ?, '', ?)
                    ON CONFLICT (market, symbol) DO UPDATE SET grp = '', checked_at = excluded.checked_at""", (market, symbol, at))


def store_sec(conn, symbol: str, cik: int, text: str, now: datetime | None = None) -> dict:
    """One company's facts into the store. Company facts are a whole history that grows: only the
    newest raw reply of a company is kept (each is a few hundred kilobytes compressed)."""
    at = _now(now)
    docs = parse_sec(text)
    conn.execute("DELETE FROM raw WHERE market = 'us' AND symbol = ?", (symbol,))
    raw_id = _raw(conn, "us", symbol, US_GROUP, "companyfacts", text, at)
    _put_lines(conn, US_GROUP, us_lines())
    before = conn.total_changes
    for doc in docs:
        _put_period(conn, "us", symbol, doc, US_GROUP, raw_id, at)
    changed = conn.total_changes - before
    conn.execute("""INSERT INTO company (market, symbol, grp, cik, checked_at, fetched_at) VALUES ('us', ?, ?, ?, ?, ?)
                    ON CONFLICT (market, symbol) DO UPDATE SET grp = excluded.grp, cik = excluded.cik, checked_at = excluded.checked_at,
                    fetched_at = excluded.fetched_at""", (symbol, US_GROUP if docs else "", cik, at, at))
    return {"periods": len(docs), "changed": changed}


@dataclass
class Holding:
    """What the store knows of one company."""
    group: str | None = None                  # None: never asked; '': the source has no statements for it
    checked_at: str | None = None
    fetched_at: str | None = None
    periods: set[str] = field(default_factory=set)
    gaps: dict[str, tuple[str, int]] = field(default_factory=dict)      # period -> (asked at, tries)
    newest_end: str | None = None
    failed: list[str] = field(default_factory=list)                     # when its requests failed (``resting`` reads the recent ones)


def holdings(conn, market: str) -> dict[str, Holding]:
    out: dict[str, Holding] = {}
    for symbol, grp, checked, fetched in conn.execute("SELECT symbol, grp, checked_at, fetched_at FROM company WHERE market = ?", (market,)):
        out[symbol] = Holding(grp, checked, fetched)
    for symbol, period, end in conn.execute("SELECT symbol, period, period_end FROM period WHERE market = ?", (market,)):
        h = out.setdefault(symbol, Holding())
        h.periods.add(period)
        if h.newest_end is None or end > h.newest_end:
            h.newest_end = end
    for symbol, period, asked, tries in conn.execute("SELECT symbol, period, asked_at, tries FROM gap WHERE market = ?", (market,)):
        out.setdefault(symbol, Holding()).gaps[period] = (asked, int(tries))
    for symbol, at in conn.execute("SELECT symbol, at FROM failed WHERE market = ? ORDER BY at", (market,)):
        out.setdefault(symbol, Holding()).failed.append(str(at))
    return out


# --------------------------------------------------------------------------- what to ask (pure)
@dataclass(frozen=True)
class Task:
    market: str
    symbol: str
    periods: tuple[str, ...] = ()
    group: str | None = None          # None: the layout is found by trying (``GROUPS``)
    why: str = ""                     # filed, sweep, new, history, due (US)


def _older(stamp: str | None, today: date, days: int) -> bool:
    d = _day(stamp)
    return d is None or (today - d).days >= days


def resting(h: Holding | None, today: date) -> bool:
    """A company whose request failed today (an answer that could not be read, a server error after
    the retries) is not asked again before tomorrow, in this run's later rounds either; one that
    failed ``FAIL_TRIES`` times in the last ``FAIL_DAYS`` days rests until the oldest of those
    failures is older than that. Without it a broken answer would be asked for in every round of
    every evening."""
    if h is None or not h.failed:
        return False
    days = [d for d in (_day(at) for at in h.failed) if d is not None and (today - d).days < FAIL_DAYS]
    return today in days or len(days) >= FAIL_TRIES


def _final(h: Holding, period: str, today: date) -> bool:
    """A period that was asked for well after its deadlines and was not there: never asked again."""
    gap = h.gaps.get(period)
    return gap is not None and (_day(gap[0]) or today) - month_end(period) >= timedelta(days=FINAL_GAP_DAYS)


def plan_bist(today: date, universe: list[str], filers: dict[str, date], held: dict[str, Holding],
              budget: int = 300, years: int = YEARS) -> list[Task]:
    """The İş Yatırım requests of one run, most useful first, at most ``budget``:

    1. filed: a company that filed a financial report with KAP in the last ``FILED_DAYS`` days and
       whose store lacks the quarter the filing is about (``latest_period`` of the filing day): once a day (the source may take a day or two
       to add it), newest filings first;
    2. sweep: a known company that lacks the quarter whose deadlines have all passed
       (``sweep_period``): a filing the KAP list missed, at most every ``SWEEP_EVERY`` days and
       ``SWEEP_TRIES`` times;
    3. new: a company never asked (or one the source had nothing for, after ``NONE_AGAIN_DAYS``):
       its newest four quarters, the layout found by trying;
    4. history: the quarters of the last ``years`` years that a known company lacks and that are
       older than the sweep window, four to a request, every company's newest gap before anyone's
       older one. A period asked for once and not there long after its deadline (the company was
       not listed yet) is not asked again.

    A company whose request failed today, or kept failing, is left out (``resting``).

    ``universe``: the Borsa İstanbul symbols to cover; ``filers``: symbol -> day of its newest
    financial report on KAP; ``held``: ``holdings``."""
    tasks: list[Task] = []
    asked: set[str] = set()
    cur = latest_period(today)
    known = set(universe)

    def add(task: Task) -> None:
        if task.symbol not in asked and not resting(held.get(task.symbol), today):
            asked.add(task.symbol)
            tasks.append(task)

    for symbol, filed in sorted(filers.items(), key=lambda kv: (kv[1], kv[0]), reverse=True):
        if (known and symbol not in known) or (today - filed).days > FILED_DAYS:
            continue
        h = held.get(symbol) or Holding()
        if h.group == "" and not _older(h.checked_at, today, 30):
            continue
        # the quarter the filing is about: the newest one that had settled on the day it was filed (a late
        # June report filed on 2 October is June's, not September's, which nobody has reported yet)
        target = latest_period(filed)
        gap = h.gaps.get(target)
        if target in h.periods or (gap and not _older(gap[0], today, 1)):
            continue
        add(Task("bist", symbol, chunk(target), h.group or None, "filed"))
    sweep = sweep_period(today)
    for symbol in universe:
        h = held.get(symbol)
        if sweep and h and h.group and sweep not in h.periods:
            gap = h.gaps.get(sweep)
            if gap is None or (gap[1] < SWEEP_TRIES and _older(gap[0], today, SWEEP_EVERY)):
                add(Task("bist", symbol, chunk(sweep), h.group, "sweep"))
    for symbol in universe:
        h = held.get(symbol)
        if h is None or h.group is None or (h.group == "" and _older(h.checked_at, today, NONE_AGAIN_DAYS)):
            add(Task("bist", symbol, chunk(cur), None, "new"))
    oldest = shift(cur, -(4 * years - 1))
    wanted = [shift(cur, -i) for i in range(4 * years) if shift(cur, -i) >= oldest]
    history: list[list[Task]] = []
    for symbol in universe:
        h = held.get(symbol)
        if not h or not h.group or symbol in asked or resting(h, today):
            continue
        missing = [p for p in wanted if p not in h.periods and (today - month_end(p)).days >= FINAL_GAP_DAYS and not _final(h, p, today)]
        chunks = []
        while missing:
            c = chunk(missing[0])
            chunks.append(Task("bist", symbol, c, h.group, "history"))
            missing = [p for p in missing if p not in c]
        if chunks:
            history.append(chunks)
    for rank in range(max((len(c) for c in history), default=0)):
        tasks += [c[rank] for c in history if rank < len(c)]
    return tasks[:max(0, budget)]


def plan_us(today: date, universe: list[str], held: dict[str, Holding], per_run: int = 40) -> list[Task]:
    """The SEC company-facts requests of one run: every company never fetched, then those whose
    newest period is old enough for the next filing to be out (``US_DUE_DAYS``), weekly until it
    is there and monthly once the company looks stopped; the longest unasked first."""
    due = []
    for symbol in universe:
        h = held.get(symbol)
        if resting(h, today):
            continue
        if h is None or h.fetched_at is None and h.checked_at is None:
            due.append(("", symbol))
            continue
        last = h.fetched_at or h.checked_at
        newest = _day(h.newest_end)
        age = (today - newest).days if newest else None
        if age is None:
            again = NONE_AGAIN_DAYS
        elif age < US_DUE_DAYS:
            continue
        else:
            again = US_AGAIN_DAYS if age < US_STALE_DAYS else 30
        if _older(last, today, again):
            due.append((str(last), symbol))
    return [Task("us", s, (), US_GROUP, "due") for _last, s in sorted(due)][:max(0, per_run)]


# --------------------------------------------------------------------------- the sources
class Http:
    """One stream of requests to one source, spaced, with a few retries for network errors and
    server errors; 403 and 429 end the run (``SourceRefused``)."""

    def __init__(self, user_agent: str, interval: float, session=None):
        import requests

        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
        self.interval = max(0.0, float(interval))
        self._last = 0.0
        self.requests = 0

    def get(self, url: str, params: dict | None = None, attempts: int = 3) -> str | None:
        delay = max(self.interval, 2.0)
        for attempt in range(1, attempts + 1):
            wait = self.interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            try:
                resp = self.session.get(url, params=params, timeout=60)
            except Exception as exc:  # noqa: BLE001 - network errors are retried
                if attempt == attempts:
                    raise
                log.warning("financials: %s, retry %d in %.0f s", exc, attempt, delay)
                time.sleep(delay)
                delay *= 2
                continue
            if resp.status_code == 200:
                return resp.text
            if resp.status_code == 404:
                return None
            if resp.status_code in (403, 429):
                raise SourceRefused(f"HTTP {resp.status_code} from {url.split('/')[2]}")
            if resp.status_code >= 500 and attempt < attempts:
                time.sleep(delay)
                delay *= 2
                continue
            resp.raise_for_status()
        raise RuntimeError("retries exhausted")


class IsYatirim:
    def __init__(self, settings: Settings, session=None):
        self.http = Http(settings.financials_user_agent, settings.financials_interval_s, session)

    def table(self, symbol: str, group: str, periods: tuple[str, ...]) -> str:
        params = {"companyCode": symbol, "exchange": "TRY", "financialGroup": group}
        for i, p in enumerate(periods, 1):
            params[f"year{i}"], params[f"period{i}"] = int(p[:4]), int(p[5:7])
        text = self.http.get(ISY_URL, params)
        if text is None:
            raise RuntimeError(f"İş Yatırım: no table at {ISY_URL}")
        return text


class Sec:
    def __init__(self, settings: Settings, session=None):
        self.http = Http(settings.sec_user_agent, settings.sec_interval_s, session)

    def tickers(self) -> str:
        text = self.http.get(SEC_TICKERS_URL)
        if text is None:
            raise RuntimeError("SEC: the ticker list is not there")
        return text

    def facts(self, cik: int) -> str | None:
        return self.http.get(SEC_FACTS_URL.format(cik=int(cik)))


def _sec_form(ticker: str) -> str:
    return ticker.upper().replace(".", "-").replace("/", "-")


def sec_key(symbol: str) -> str:
    """An app symbol as SEC writes the ticker. BRK.B and BRK-B are both BRK-B there; the serving
    database stores class shares without the punctuation (BRKB, BFB: ``live.US_YAHOO``, Markets.php,
    world.py), so those are mapped back first. ``ciks`` also answers the punctuation-free form of
    every SEC ticker, for a class share that table does not list."""
    from .live import US_YAHOO

    symbol = symbol.upper()
    return _sec_form(US_YAHOO.get(symbol, symbol))


def ciks(conn, sec: Sec, today: date) -> dict[str, int]:
    """SEC's ticker -> CIK list, fetched again when older than ``TICKERS_DAYS``. Each ticker is
    also there without its dash (BRK-B as BRKB) unless that is another company's ticker."""
    row = conn.execute("SELECT MIN(fetched_at) FROM sec_ticker").fetchone()
    if not row or _older(row[0], today, TICKERS_DAYS):
        data = json.loads(sec.tickers())
        at = _now()
        rows = [(_sec_form(str(v["ticker"])), int(v["cik_str"]), str(v.get("title") or "")[:200], at) for v in data.values()]
        conn.execute("DELETE FROM sec_ticker")
        conn.executemany("INSERT OR REPLACE INTO sec_ticker (ticker, cik, title, fetched_at) VALUES (?, ?, ?, ?)", rows)
        conn.commit()
    exact = {t: c for t, c in conn.execute("SELECT ticker, cik FROM sec_ticker")}
    return {t.replace("-", ""): c for t, c in exact.items() if "-" in t} | exact


# --------------------------------------------------------------------------- fetching
def fetch(settings: Settings, tasks: list[Task], isy: IsYatirim | None = None, sec: Sec | None = None,
          budget: int = 300, deadline: float | None = None, today: date | None = None) -> dict:
    """The tasks, in order, until ``budget`` requests were made or ``deadline`` (time.time()) passed.
    ``{"requests", "stored" (new or changed periods), "companies", "none", "failed", "left",
    "stopped"/"aborted"}``. Everything a reply holds is committed before the next request. The
    budget and the deadline are looked at before every request, not only every task: a company
    whose layout is not known yet can take three (``GROUPS``). A failure is noted with the run's
    day (``today``), which ``resting`` reads."""
    today = today or date.today()
    out = {"requests": 0, "stored": 0, "companies": 0, "none": 0, "failed": 0, "left": 0}
    if not tasks:
        return out
    conn = connect(settings)
    failures = 0
    id_of: dict[str, int] | None = None
    clients: dict[int, list] = {}                  # id -> [client, its request count when this run began using it]

    def use(client):
        clients.setdefault(id(client), [client, client.http.requests])
        return client

    def used() -> int:
        return sum(c.http.requests - start for c, start in clients.values())

    def can_ask() -> bool:
        return used() < budget and (deadline is None or time.time() <= deadline)

    try:
        for n, task in enumerate(tasks):
            if not can_ask():
                out["left"] = len(tasks) - n
                break
            try:
                if task.market == "bist":
                    isy = use(isy or IsYatirim(settings))
                    got = _fetch_isy(conn, isy, task, can_ask)
                    if got.get("unfinished"):           # the budget or the deadline ran out between its layouts
                        conn.commit()
                        out["left"] = len(tasks) - n
                        break
                else:
                    sec = use(sec or Sec(settings))
                    if id_of is None:
                        id_of = ciks(conn, sec, today)
                    cik = id_of.get(sec_key(task.symbol))
                    if cik is None:
                        mark_none(conn, "us", task.symbol)
                        conn.commit()
                        out["none"] += 1
                        continue
                    text = sec.facts(cik)
                    if text is None:
                        mark_none(conn, "us", task.symbol)
                        got = {"stored": 0, "none": True}
                    else:
                        res = store_sec(conn, task.symbol, cik, text)
                        got = {"stored": res["changed"], "none": res["periods"] == 0}
                conn.commit()
                failures = 0
                out["companies"] += 1
                out["stored"] += got["stored"]
                out["none"] += int(bool(got.get("none")))
            except SourceRefused as exc:
                conn.rollback()
                log.warning("financials: %s: the source said to stop: %s", task.symbol, exc)
                out["stopped"] = str(exc)
                out["left"] = len(tasks) - n
                break
            except Exception as exc:  # noqa: BLE001 - one company's answer; five in a row end the run
                conn.rollback()
                failures += 1
                out["failed"] += 1
                log.warning("financials: %s %s failed: %s", task.market, task.symbol, exc)
                conn.execute("INSERT INTO failed (market, symbol, ask, at, error) VALUES (?, ?, ?, ?, ?)",
                             (task.market, task.symbol, ",".join(task.periods), _now(datetime.combine(today, datetime.now().time())),
                              f"{type(exc).__name__}: {str(exc)[:200]}"))
                conn.commit()
                if failures >= MAX_FAILURES:
                    out["aborted"] = f"{MAX_FAILURES} requests failed in a row"
                    out["left"] = len(tasks) - n - 1
                    break
    finally:
        out["requests"] = used()
        conn.close()
    return out


def _fetch_isy(conn, isy: IsYatirim, task: Task, can_ask=lambda: True) -> dict:
    """One task's request(s). A layout not known yet is found by trying (``GROUPS``), asking first
    whether the run may still ask (``can_ask``): when it may not, ``{"unfinished": True}`` and
    nothing is concluded about the company.

    The answer with no lines means two things. For four quarters the company has figures in, it is
    the wrong layout. For four quarters before the company was listed it is the same answer (checked
    on the real source: ASTOR, XI_29, 2018), so a company known in a layout that answers nothing for
    quarters older than any it holds (or for a ``history`` task, which only asks for quarters long
    past their deadlines) gets a gap for each of them: they are older than ``FINAL_GAP_DAYS`` and are
    never asked again. Forgetting the layout there instead would make every round find it again and
    ask for the same years once more, every evening. Otherwise the layout it was known in answers
    nothing now: it is forgotten and the next round finds it again by trying."""
    groups = (task.group,) if task.group else GROUPS
    for group in groups:
        if not can_ask():
            return {"stored": 0, "unfinished": True}
        res = store_isy(conn, task.symbol, group, task.periods, isy.table(task.symbol, group, task.periods))
        if not res["empty"]:
            return {"stored": res["stored"]}
    if task.group:
        row = conn.execute("SELECT MIN(period) FROM period WHERE market = 'bist' AND symbol = ? AND grp = ?", (task.symbol, task.group)).fetchone()
        oldest = row[0] if row else None
        if task.why == "history" or (oldest and task.periods and max(task.periods) < oldest):
            at = _now()
            for p in task.periods:
                _gap(conn, task.symbol, p, at)
            return {"stored": 0}
        conn.execute("UPDATE company SET grp = NULL WHERE market = 'bist' AND symbol = ?", (task.symbol,))
        return {"stored": 0}
    mark_none(conn, "bist", task.symbol)
    return {"stored": 0, "none": True}


def backfill(settings: Settings, market: str, symbols: list[str], years: int = YEARS, budget: int = 3000,
             today: date | None = None, isy: IsYatirim | None = None, sec: Sec | None = None) -> dict:
    """``finsent financials-backfill``: the history of ``symbols`` into the store, round after round
    (a company's layout is found in the first, its older quarters asked in the next), until nothing
    is left to ask or ``budget`` requests were made."""
    today = today or date.today()
    total = {"requests": 0, "stored": 0, "companies": 0, "none": 0, "failed": 0, "rounds": 0}
    # one client per source for the whole backfill: a new one would not know when the last round's
    # last request went out, and the next round's first would follow it without the interval
    isy = isy or (IsYatirim(settings) if market == "bist" else None)
    sec = sec or (Sec(settings) if market != "bist" else None)
    while total["requests"] < budget and total["rounds"] < 4 * years + 4:
        with connect(settings) as conn:
            held = holdings(conn, market)
        if market == "bist":
            tasks = plan_bist(today, symbols, {}, held, budget=budget - total["requests"], years=years)
        else:
            tasks = plan_us(today, symbols, held, per_run=len(symbols))
        if not tasks:
            break
        res = fetch(settings, tasks, isy=isy, sec=sec, budget=budget - total["requests"], today=today)
        total["rounds"] += 1
        for k in ("requests", "stored", "companies", "none", "failed"):
            total[k] += res.get(k, 0)
        for k in ("stopped", "aborted"):
            if res.get(k):
                total[k] = res[k]
        if res.get("stopped") or res.get("aborted") or market == "us" or res["requests"] == 0:
            break
    return total


# --------------------------------------------------------------------------- the serving database
# Mirrors backend/sql/schema.sql (which only runs on a fresh database).
SERVING_DDL = (
    """CREATE TABLE IF NOT EXISTS financial_periods (
        symbol VARCHAR(12) NOT NULL, period CHAR(7) NOT NULL, market VARCHAR(8) NOT NULL, fin_group VARCHAR(8) NOT NULL,
        months TINYINT NOT NULL, fiscal_year SMALLINT NOT NULL, period_end DATE NOT NULL, currency CHAR(3) NOT NULL,
        items JSON NOT NULL, digest CHAR(16) NOT NULL, source VARCHAR(16) NOT NULL, fetched_at DATETIME NOT NULL,
        PRIMARY KEY (symbol, period)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS financial_lines (
        fin_group VARCHAR(8) NOT NULL, code VARCHAR(40) NOT NULL, position SMALLINT NOT NULL, statement CHAR(2) NOT NULL,
        depth TINYINT NOT NULL, label_tr VARCHAR(160) NOT NULL, label_en VARCHAR(160) NULL,
        PRIMARY KEY (fin_group, code)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS financial_summary (
        symbol VARCHAR(12) NOT NULL PRIMARY KEY, market VARCHAR(8) NOT NULL, fin_group VARCHAR(8) NOT NULL, period CHAR(7) NOT NULL,
        currency CHAR(3) NOT NULL, revenue_ttm DOUBLE NULL, gross_profit_ttm DOUBLE NULL, operating_profit_ttm DOUBLE NULL,
        net_profit_ttm DOUBLE NULL, ebitda_ttm DOUBLE NULL, total_assets DOUBLE NULL, equity DOUBLE NULL, net_debt DOUBLE NULL,
        cash DOUBLE NULL, financial_debt DOUBLE NULL, paid_capital DOUBLE NULL, shares DOUBLE NULL, gross_margin DOUBLE NULL,
        net_margin DOUBLE NULL, roe DOUBLE NULL, updated_at DATETIME NOT NULL,
        KEY idx_financial_summary_period (period)
    ) ENGINE=InnoDB""",
)
PERIOD_COLS = ["symbol", "period", "market", "fin_group", "months", "fiscal_year", "period_end", "currency", "items", "digest", "source", "fetched_at"]
LINE_COLS = ["fin_group", "code", "position", "statement", "depth", "label_tr", "label_en"]


def serving_items(items: dict) -> dict:
    """A document as the serving database keeps it: lines without a figure or at zero left out
    (half of a layout's lines are empty for any one company), numbers as they are."""
    return {k: (int(v) if float(v).is_integer() and abs(v) < 2 ** 53 else float(v)) for k, v in sorted(items.items()) if v not in (None, 0)}


def digest(group: str, months: int, items: dict) -> str:
    return hashlib.sha1(json.dumps([group, months, items], sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def _plain(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(f"{float(v):.10g}")
    return str(v)


def store_frames(settings: Settings, today: date | None = None, years: int = YEARS, now: datetime | None = None) -> dict:
    """What the store gives the serving database: ``{"periods": [rows], "lines": [rows], "summary": [rows]}``.
    The documents of the last ``years`` years (and the quarter before them, which the first year's
    single quarters need); every company's summary from all the periods the store holds."""
    today = today or date.today()
    cutoff = shift(latest_period(today), -(4 * years))
    conn = connect(settings, readonly=True) if Path(settings.financials_db_path).exists() else connect(settings)
    try:
        rows = conn.execute("""SELECT market, symbol, period, grp, months, fiscal_year, period_end, currency, items, fetched_at
                                 FROM period ORDER BY market, symbol, period""").fetchall()
        lines = conn.execute("SELECT grp, code, pos, statement, depth, label_tr, label_en FROM line ORDER BY grp, pos").fetchall()
    finally:
        conn.close()
    periods, summary, docs = [], [], {}
    for market, symbol, period, grp, months, fy, end, currency, items, fetched in rows:
        values = json.loads(items)
        docs.setdefault((market, symbol), []).append({"period": period, "months": months, "fiscal_year": fy, "period_end": end,
                                                      "items": values, "grp": grp})
        if period < cutoff:
            continue
        kept = serving_items(values)
        periods.append({"symbol": symbol, "period": period, "market": market, "fin_group": grp, "months": months, "fiscal_year": fy,
                        "period_end": end, "currency": currency, "items": json.dumps(kept, separators=(",", ":")),
                        "digest": digest(grp, months, kept), "source": SOURCE.get(market, market), "fetched_at": fetched})
    for (market, symbol), ds in docs.items():
        group = ds[-1]["grp"]
        row = summarize(symbol, market, group, [d for d in ds if d["grp"] == group], now=now)
        if row:
            summary.append(row)
    return {"periods": periods, "summary": summary,
            "lines": [{"fin_group": g, "code": c, "position": p, "statement": s, "depth": d, "label_tr": tr[:160], "label_en": (en or None) and en[:160]}
                      for g, c, p, s, d, tr, en in lines]}


def _changed(mine: list[dict], have: dict[tuple, tuple], key: list[str], cols: list[str]) -> list[dict]:
    return [r for r in mine if have.get(tuple(r[k] for k in key)) != tuple(_plain(r[c]) for c in cols)]


def load_serving(settings: Settings, today: date | None = None, years: int = YEARS) -> dict:
    """The store into the serving database, adding and correcting: a document whose digest
    differs (or that is not there), a line whose name or place changed, a summary whose figures
    moved. Nothing the store does not hold is removed. One transaction for the writes, opened after
    the serving side was read."""
    import pandas as pd

    from . import mysql_sink

    frames = store_frames(settings, today=today, years=years)
    out = {"periods": 0, "lines": 0, "summaries": 0, "wrote": False}
    if not frames["periods"] and not frames["summary"]:
        return out
    sum_cols = [c for c in SUMMARY_COLS if c not in ("symbol", "updated_at")]
    with mysql_sink.connect(settings) as conn:
        with conn.cursor() as cur:
            for ddl in SERVING_DDL:
                cur.execute(ddl)
            cur.execute("SELECT symbol, period, digest FROM financial_periods")
            have_p = {(str(r[0]), str(r[1])): (str(r[2]),) for r in cur.fetchall()}
            cur.execute(f"SELECT {', '.join(LINE_COLS)} FROM financial_lines")
            have_l = {(str(r[0]), str(r[1])): tuple(_plain(v) for v in r[2:]) for r in cur.fetchall()}
            cur.execute(f"SELECT symbol, {', '.join(sum_cols)} FROM financial_summary")
            have_s = {(str(r[0]),): tuple(_plain(v) for v in r[1:]) for r in cur.fetchall()}
        conn.commit()                                  # the reads end here: what follows is one transaction of writes
        periods = [r for r in frames["periods"] if have_p.get((r["symbol"], r["period"])) != (r["digest"],)]
        lines = _changed(frames["lines"], have_l, ["fin_group", "code"], LINE_COLS[2:])
        summary = _changed(frames["summary"], have_s, ["symbol"], sum_cols)
        if periods:
            out["periods"] = mysql_sink.upsert(conn, "financial_periods", pd.DataFrame(periods, columns=PERIOD_COLS), PERIOD_COLS, batch=500)
        if lines:
            out["lines"] = mysql_sink.upsert(conn, "financial_lines", pd.DataFrame(lines, columns=LINE_COLS), LINE_COLS)
        if summary:
            out["summaries"] = mysql_sink.upsert(conn, "financial_summary", pd.DataFrame(summary, columns=SUMMARY_COLS), SUMMARY_COLS)
        out["wrote"] = bool(periods or lines or summary)
    return out


# --------------------------------------------------------------------------- facts
def status(settings: Settings) -> dict:
    """What the store holds, by market: companies with statements, periods, the newest period, failures."""
    if not Path(settings.financials_db_path).exists():
        return {"store": str(settings.financials_db_path), "exists": False}
    conn = connect(settings, readonly=True)
    try:
        out: dict = {"store": str(settings.financials_db_path)}
        for market in ("bist", "us"):
            companies = conn.execute("SELECT COUNT(*) FROM company WHERE market = ? AND grp != ''", (market,)).fetchone()[0]
            none = conn.execute("SELECT COUNT(*) FROM company WHERE market = ? AND grp = ''", (market,)).fetchone()[0]
            n, newest = conn.execute("SELECT COUNT(*), MAX(period) FROM period WHERE market = ?", (market,)).fetchone()
            groups = dict(conn.execute("SELECT grp, COUNT(*) FROM company WHERE market = ? AND grp != '' GROUP BY grp", (market,)).fetchall())
            out[market] = {"companies": companies, "without_statements": none, "periods": n, "newest": newest, "groups": groups}
        out["failed"] = conn.execute("SELECT COUNT(*) FROM failed").fetchone()[0]
        out["raw_replies"] = conn.execute("SELECT COUNT(*) FROM raw").fetchone()[0]
        return out
    finally:
        conn.close()
