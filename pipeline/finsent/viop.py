"""VİOP: Borsa İstanbul's futures and options market (Vadeli İşlem ve Opsiyon Piyasası), end of day.

Source        the exchange's public daily bulletin, one CSV file per session:

                  GET https://www.borsaistanbul.com/data/vadeli/viop_YYYYMMDD.csv

              Every futures and options series listed that day (about 2,900 rows, 450 KB): settlement
              price and the one before, low, high, VWAP, traded value (TL), premium value (TL),
              volume, trades, open interest and its change. It appears at about 20:00 Istanbul
              (Last-Modified about 20:02); a day without a session answers 404 with an HTML page.
              Two layouts, 23 columns up to 2022 and 28 from 2024 (five opening-session columns
              appended): the columns are found by their English names on the second line. The series
              code is the only identity; seven anchored regexes (``RE_*``) read it, each code matches
              exactly one of them.

Terms of use  the site's notice forbids copying and storing its content for later use, and end-of-day
              VİOP data is a licensed product: this is a personal research copy, shown in the app with
              its source and never republished (kept out of the snapshot, seed and cloud-push).

The store     ``viop.db`` (``FINSENT_VIOP_DB``): every file that passed ``check``, as received (zlib),
              what was asked and not there (``asked``: waiting, closed, failed), the spots behind the
              basis (the first read of a day wins) and the time the source last refused. A stored day
              is never asked again and a stored file is never deleted.

The serving   three tables (backend/sql/schema.sql), written from the store: ``viop_futures`` (every
database      futures series of every session), ``viop_options`` (the series with open interest or
              volume, the two newest sessions the parser reads), ``viop_assets`` (one row per underlying and
              session: the nearest and the next contract, the spot, basis, carry, the calendar spread,
              futures and options totals). Only what changed is written (a digest per asset row);
              a stored session the database lacks is written by the next load, whatever cut the
              last one short. Ratios are fractions (0.0171 = 1.71 %), in the database and in JSON.

Rules for this module (the data is somebody else's service):

* an honest, generic User-Agent (FINSENT_VIOP_USER_AGENT); requests three seconds apart
  (FINSENT_VIOP_INTERVAL_S, never under two); one request per session, never twice for a day held;
* 403, 418 or 429 stops the run and nothing more is asked for seven days but today's file
  (``SourceRefused``, ``meta.refused_at``); three failures in a row end the run;
* the spot of BIST 30 is one Yahoo request (``XU030.IS``); a stock's is its close of the same day
  in the serving database, only while fresh (back-adjusted history would give a false basis); the
  dollar's is the median of ``market_daily.usd_try`` of three liquid stocks (the 18:50 snapshot).

    finsent viop-import viop_20261210.csv --load     # a file at hand into the store (no request)
    finsent viop-backfill --load                     # two years of sessions (about 505 requests, 26 minutes)
    finsent viop-load [--all] [--force]              # the store into the serving database
    finsent viop-status
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import statistics
import time
import zlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from pathlib import Path

from . import timecheck
from .akd import PRICE_RENAMES
from .config import Settings

log = logging.getLogger(__name__)

URL = "https://www.borsaistanbul.com/data/vadeli/viop_{:%Y%m%d}.csv"
SOURCE_NAME = "Borsa İstanbul VİOP günlük bülteni"
SOURCE_PAGE = "https://www.borsaistanbul.com/veriler/vadeli-islem-ve-opsiyon-piyasasi-verileri"
MIN_DAY = date(2021, 1, 4)           # after the 2020 index rescale (index/1000 × 100 TL before 2020-07-27)
BACKFILL_DAYS = 730
PUBLISHED_AT = clock(20, 5)           # today's file is asked only from this hour (Last-Modified about 20:02)
MIN_ROWS, MIN_FUTURES, MAX_BYTES, MAX_UNMATCHED = 1000, 100, 5_000_000, 0.01
RECENT_DAYS, RELOAD_DAYS, OPTION_SESSIONS, SPOT_FRESH_DAYS = 10, 5, 2, 10
CARRY_MIN_DAYS, CAL_MIN_DAYS = 10, 10
BASIS_LOW, BASIS_HIGH = -0.10, 0.15   # the nearest contract against the spot; outside = the spot is not used that day
PC_OI_SIDE, PC_OI_TOTAL, PC_VOLUME_TOTAL, TOP_MIN_OI = 100, 1000, 500, 100
FAIL_TRIES, FAIL_REST_DAYS, REFUSAL_DAYS, FAILURES_IN_A_ROW = 3, 7, 7, 3
KEY_RE = re.compile(r"^[A-Z0-9]{1,12}$")
USD_TRY_SYMBOLS = ("THYAO", "AKBNK", "GARAN")
INDEX_TICKER = {"XU030": "XU030.IS"}
PER_THOUSAND = {"USDTRYK"}            # option roots whose strike and premium the bulletin gives per 1,000 dollars
ROOT_RENAMES = {"USDTRYK": "USDTRY", "XAUTRYM": "XAUTRY"}
GROUPS = {"D_IX": "endeks", "D_EQ": "pay", "D_CR": "doviz", "D_PM": "maden"}           # anything else: diger
QUOTES = {"INF": "puan", "INO": "puan", "FIF": "puan", "TRF": "oran", "CRFU": "USD", "PMFU": "USD", "MTF": "USD"}  # else TL
NAMES = {"XU030": "BIST 30", "XLBNK": "BIST Likit Banka", "X10XB": "BIST Banka Dışı Likit 10", "XSD25": "BIST Sürdürülebilirlik 25",
         "XBANK": "BIST Banka", "XUSIN": "BIST Sınai", "SASX10": "SASX 10", "USDTRY": "Dolar/TL", "USDTRYP": "Dolar/TL (fiziki teslimat)",
         "EURTRY": "Euro/TL", "EURUSD": "Euro/Dolar", "GBPUSD": "Sterlin/Dolar", "CNHTRY": "Yuan/TL", "RUBTRY": "Ruble/TL",
         "XAUTRY": "Gram altın", "XAUUSD": "Ons altın", "XAGUSD": "Ons gümüş", "XPTUSD": "Ons platin", "XPDUSD": "Ons paladyum",
         "XCUUSD": "Bakır", "TLREF1M": "1 aylık TLREF", "ELCBAS": "Elektrik (baz yük)"}
# a bond root (TRT…) -> "Devlet tahvili <root>"; a stock -> its code; unknown -> the key
INDEX_RESCALE_DAY = date(2020, 7, 27)  # index futures and options: index/1000 with 100 TL a point before, points with 10 TL after

# The serving tables' columns, in the order of backend/sql/schema.sql (a test holds them equal).
FUTURES_COLS = ["asset", "trade_date", "code", "contract_month", "expiry", "days", "tenor", "flex", "adj", "settle", "prev_settle", "chg",
                "low", "high", "volume", "trades", "value_tl", "oi", "oi_change", "basis", "carry", "cal_carry"]
OPTIONS_COLS = ["asset", "trade_date", "code", "expiry", "days", "cp", "strike", "flex", "adj", "settle", "prev_settle", "volume",
                "premium_tl", "oi", "oi_change"]
ASSET_COLS = ["asset", "trade_date", "grp", "name", "quote", "size", "near_code", "near_month", "near_expiry", "near_days", "near_settle",
              "near_chg", "near_volume", "near_value_tl", "near_oi", "near_oi_change", "notional_tl", "next_code", "next_month", "next_expiry",
              "next_settle", "spot", "spot_src", "basis", "carry", "cal_carry", "fut_series", "fut_traded", "fut_volume", "fut_value_tl", "fut_oi",
              "fut_oi_change", "opt_series", "opt_traded", "opt_with_oi", "call_volume", "put_volume", "call_oi", "put_oi", "opt_premium_tl",
              "pc_oi", "pc_volume", "opt_expiry", "call_top_strike", "put_top_strike", "digest", "updated_at"]
VIOP_TABLES = ("viop_futures", "viop_options", "viop_assets")

# The 23 columns of the oldest layout, by their English names (the bulletin's second line). Later
# layouts append columns; the Turkish first line has a stray leading space in column 17.
EN_HEADER = ["TRADE DATE", "INSTRUMENT SERIES", "INSTRUMENT NAME", "MARKET", "MARKET SEGMENT", "INSTRUMENT TYPE", "INSTRUMENT CLASS",
             "UNDERLYING", "EXPIRATION DATE", "SETTLEMENT PRICE", "PREVIOUS SETTLEMENT PRICE", "CHANGE OF SETTLEMENT PRICE (%)",
             "OPENING PRICE", "LOWEST PRICE", "HIGHEST PRICE", "CLOSING PRICE", "VWAP", "TRADED VALUE", "PREMIUM VALUE", "TRADE VOLUME",
             "TRADE COUNT", "OPEN POSITION", "OPEN POSITION CHANGE"]

# The grammar of INSTRUMENT SERIES. Kept apart on purpose: roots may end in digits (XU030, SASX10,
# TLREF1M), and one regex with an optional day would read F_XU0300227 as root XU0, day 30. The
# TM_ prefix (a flexible series: day, month and year of its own expiry) decides between MMYY and DDMMYY.
RE_FUT_BOND = re.compile(r'^F_(?P<root>TRT\d{6}T\d{2})_(?P<mm>0[1-9]|1[0-2])(?P<yy>\d{2})$')
RE_FUT_ELQ = re.compile(r'^F_(?P<root>ELCBAS)Q(?P<q>[1-4])(?P<yy>\d{2})$')
RE_FUT_ELY = re.compile(r'^F_(?P<root>ELCBAS)Y(?P<yy>\d{2})$')
RE_FUT_STD = re.compile(r'^F_(?P<phys>P_)?(?P<root>[A-Z][A-Z0-9]*?)(?P<mm>0[1-9]|1[0-2])(?P<yy>\d{2})(?:N(?P<adj>\d+))?$')
RE_FUT_TM = re.compile(r'^TM_F_(?P<phys>P_)?(?P<root>[A-Z][A-Z0-9]*?)(?P<dd>0[1-9]|[12]\d|3[01])(?P<mm>0[1-9]|1[0-2])(?P<yy>\d{2})(?:N(?P<adj>\d+))?$')
RE_OPT_STD = re.compile(r'^O_(?P<phys>P_)?(?P<root>[A-Z][A-Z0-9]*?)(?P<style>[AE])(?P<mm>0[1-9]|1[0-2])(?P<yy>\d{2})(?P<cp>[CP])(?P<strike>\d+(?:\.\d+)?)(?:N(?P<adj>\d+))?$')
RE_OPT_TM = re.compile(r'^TM_O_(?P<phys>P_)?(?P<root>[A-Z][A-Z0-9]*?)(?P<style>[AE])(?P<dd>0[1-9]|[12]\d|3[01])(?P<mm>0[1-9]|1[0-2])(?P<yy>\d{2})(?P<cp>[CP])(?P<strike>\d+(?:\.\d+)?)(?:N(?P<adj>\d+))?$')
FORMS = (("fut_bond", RE_FUT_BOND), ("fut_elq", RE_FUT_ELQ), ("fut_ely", RE_FUT_ELY), ("fut_std", RE_FUT_STD), ("fut_tm", RE_FUT_TM),
         ("opt_std", RE_OPT_STD), ("opt_tm", RE_OPT_TM))
MONTHLY = {"fut_std", "fut_bond", "opt_std"}       # the forms whose code names a contract month
NUMBER = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS bulletin (day TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, bytes INTEGER NOT NULL, sha1 TEXT NOT NULL,
                                     payload BLOB NOT NULL, error TEXT) WITHOUT ROWID;     -- payload = zlib of the file as received
CREATE TABLE IF NOT EXISTS asked (day TEXT PRIMARY KEY, state TEXT NOT NULL, tries INTEGER NOT NULL, last_at TEXT NOT NULL,
                                  note TEXT) WITHOUT ROWID;                                   -- state: waiting | closed | failed
CREATE TABLE IF NOT EXISTS spot (asset TEXT NOT NULL, day TEXT NOT NULL, price REAL NOT NULL, src TEXT NOT NULL,
                                 read_at TEXT NOT NULL, PRIMARY KEY (asset, day)) WITHOUT ROWID;   -- first read wins
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;      -- refused_at
"""


class BulletinError(ValueError):
    """A file that is not the bulletin of the day it was asked for, or one this parser cannot read."""


class SourceRefused(RuntimeError):
    """The source said to stop (403, 418, 429): nothing more is asked of it in this run, and for
    ``REFUSAL_DAYS`` days nothing but today's file."""

    def __init__(self, status: int, message: str = ""):
        super().__init__(message or f"HTTP {status}")
        self.status = int(status)


class StoreBusy(RuntimeError):
    """Another run holds the store (``store_lock``)."""


# --------------------------------------------------------------------------- reading a bulletin (pure)
def url(day: date) -> str:
    return URL.format(day)


def _read(raw: bytes, day: date) -> tuple[str, dict[str, int], list[list[str]]]:
    """(the text, column name -> index, the data rows split) of a file that passes every check of ``check``."""
    if len(raw) > MAX_BYTES:
        raise BulletinError(f"{len(raw)} bytes, more than {MAX_BYTES}")
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BulletinError(f"not a bulletin (not UTF-8 text: {exc.reason})") from exc
    if not text.startswith("TARIH;"):
        raise BulletinError("not a bulletin (it does not start with TARIH;)")
    lines = text.replace("\r", "").split("\n")
    if len(lines) < 2:
        raise BulletinError("no English header line")
    header = [h.strip() for h in lines[1].split(";")]
    missing = [h for h in EN_HEADER if h not in header]
    if missing:
        raise BulletinError(f"no English header line (missing: {', '.join(missing[:3])})")
    ix = {h: i for i, h in reversed(list(enumerate(header)))}       # the first column of a name, should one ever repeat
    width = len(header)
    want = day.isoformat()
    rows, seen, futures = [], set(), 0
    for n, line in enumerate(lines[2:], 3):
        if not line:
            continue
        fields = line.split(";")
        if len(fields) != width:
            raise BulletinError(f"line {n} has {len(fields)} fields, the header {width}")
        if fields[ix["TRADE DATE"]] != want:
            raise BulletinError(f"line {n} is of {fields[ix['TRADE DATE']][:10]}, not {want}")
        code = fields[ix["INSTRUMENT SERIES"]]
        if code in seen:
            raise BulletinError(f"duplicate code {code[:40]}")
        seen.add(code)
        futures += fields[ix["INSTRUMENT TYPE"]].endswith(("_FUT", "_FPD"))
        rows.append(fields)
    if len(rows) < MIN_ROWS:
        raise BulletinError(f"{len(rows)} rows, fewer than {MIN_ROWS}")
    if futures < MIN_FUTURES:
        raise BulletinError(f"{futures} futures rows, fewer than {MIN_FUTURES}")
    return text, ix, rows


def check(raw: bytes, day: date) -> str:
    """The text of ``raw`` when it is the bulletin of ``day``, else ``BulletinError``: no more than
    ``MAX_BYTES``; a UTF-8 BOM is taken off; it starts with ``TARIH;`` (an HTML page does not); the
    second line names every column of ``EN_HEADER`` (by name: a column appended later changes
    nothing); every data line has the header's number of fields; at least ``MIN_ROWS`` rows of
    which ``MIN_FUTURES`` futures; ``TRADE DATE`` is ``day`` on every row; no code twice. CR and a
    missing last newline are accepted. Only a file that passes is stored."""
    return _read(raw, day)[0]


def _num(text: str, what: str, empty: bool = False) -> float | None:
    """A number as the bulletin writes it. Never ``float()`` of just any text: the segment INF would be infinity."""
    if text == "" and empty:
        return None
    if not NUMBER.match(text):
        raise BulletinError(f"{what} is not a number: {text[:20]!r}")
    return float(text)


def _int(text: str, what: str) -> int:
    value = _num(text, what)
    if not value.is_integer():
        raise BulletinError(f"{what} is not a whole number: {text[:20]!r}")
    return int(value)


def asset_of(market: str, underlying: str, parts: dict) -> str:
    """The key of the underlying a series belongs to: a stock's code as the app knows it today
    (THYAO.E -> THYAO, KOZAL -> TRALT), USDTRYP for the physically delivered dollar (futures and
    options alike), else the code's root with the option roots named as their futures (USDTRYK ->
    USDTRY, XAUTRYM -> XAUTRY). Electricity's roots are all ELCBAS."""
    if market == "D_EQ":
        code = underlying[:-2] if underlying.endswith(".E") else parts["root"]
        return PRICE_RENAMES.get(code, code)
    if parts.get("phys"):
        return "USDTRYP"
    return ROOT_RENAMES.get(parts["root"], parts["root"])


def group_of(market: str, asset: str) -> str:
    return "diger" if asset == "USDTRYP" else GROUPS.get(market, "diger")


def quote_of(segment: str) -> str:
    return QUOTES.get(segment, "TL")


def contract_size(segment: str, root: str, day: date) -> float | None:
    """Units of the underlying per contract (an index: TL per point), from the exchange's contract
    specifications; None where it is not known (it is then not guessed)."""
    if segment in ("INF", "INO"):
        return 100.0 if day < INDEX_RESCALE_DAY else 10.0
    if segment in ("SSF", "SSO"):
        return 100.0
    if segment == "CRF":
        return 1000.0 if root in ("USDTRY", "EURTRY") else 10000.0 if root == "CNHTRY" else None
    if segment in ("CRFU", "CRO", "PCF", "PCO"):
        return 1000.0
    if segment == "PMF":
        return 1.0
    if segment == "PMFU":
        return 10.0 if root == "XAGUSD" else 1.0
    if segment == "MTF" and root == "XCUUSD":
        return 0.1
    return None


def _row(f: list[str], ix: dict[str, int], day: date) -> dict | None:
    """One data line as a row, or None when its code matches none of the regexes (or more than
    one) or its asset key is not one the app can carry."""
    def g(name: str) -> str:
        return f[ix[name]]

    code = g("INSTRUMENT SERIES")
    hits = [(form, m) for form, rx in FORMS if (m := rx.match(code))]
    if len(hits) != 1:
        return None
    form, m = hits[0]
    parts = m.groupdict()
    market, segment, underlying = g("MARKET"), g("MARKET SEGMENT"), g("UNDERLYING")
    asset = asset_of(market, underlying, parts)
    if not KEY_RE.match(asset):
        return None
    try:
        expiry = date.fromisoformat(g("EXPIRATION DATE"))
    except ValueError as exc:
        raise BulletinError(f"{code}: EXPIRATION DATE is not a date: {g('EXPIRATION DATE')[:20]!r}") from exc
    kind = "O" if form.startswith("opt") else "F"
    root = parts["root"]
    volume = _int(g("TRADE VOLUME"), f"{code} TRADE VOLUME")
    settle = _num(g("SETTLEMENT PRICE"), f"{code} SETTLEMENT PRICE")
    prev = _num(g("PREVIOUS SETTLEMENT PRICE"), f"{code} PREVIOUS SETTLEMENT PRICE", empty=True)

    def price(name: str) -> float | None:       # order-book prices: none without an order-book trade (volume may be off-book)
        value = _num(g(name), f"{code} {name}")
        return value if volume and value else None

    low, high, vwap = price("LOWEST PRICE"), price("HIGHEST PRICE"), price("VWAP")
    cp = strike = None
    chg = round(settle / prev - 1, 6) if kind == "F" and prev and prev > 0 and settle > 0 else None
    if kind == "O":
        cp, strike = parts["cp"], float(parts["strike"])
        if root in PER_THOUSAND:
            strike, settle = strike / 1000, settle / 1000
            prev = prev / 1000 if prev is not None else None
    return {"code": code, "form": form, "market": market, "segment": segment, "underlying": underlying, "root": root, "asset": asset,
            "grp": group_of(market, asset), "quote": quote_of(segment), "kind": kind, "flex": code.startswith("TM_"),
            "adj": int(parts.get("adj") or 0), "expiry": expiry, "days": (expiry - day).days,
            "contract_month": f"20{parts['yy']}-{parts['mm']}" if form in MONTHLY else None, "cp": cp, "strike": strike,
            "settle": settle, "prev_settle": prev, "chg": chg, "low": low, "high": high, "vwap": vwap,
            "value_tl": _num(g("TRADED VALUE"), f"{code} TRADED VALUE"), "premium_tl": _num(g("PREMIUM VALUE"), f"{code} PREMIUM VALUE"),
            "volume": volume, "trades": _int(g("TRADE COUNT"), f"{code} TRADE COUNT"), "oi": _int(g("OPEN POSITION"), f"{code} OPEN POSITION"),
            "oi_change": _int(g("OPEN POSITION CHANGE"), f"{code} OPEN POSITION CHANGE")}


def parse(raw: bytes, day: date) -> dict:
    """``check``, then every row: ``{"futures": [row], "options": [row], "rows": n, "unmatched": n}``.
    A row whose code no regex reads (or whose asset key is not one the app can carry) is left out
    and counted; more than ``MAX_UNMATCHED`` of them means the grammar changed (``BulletinError``)."""
    _text, ix, lines = _read(raw, day)
    futures, options, unmatched = [], [], 0
    for f in lines:
        row = _row(f, ix, day)
        if row is None:
            unmatched += 1
        else:
            (futures if row["kind"] == "F" else options).append(row)
    if lines and unmatched / len(lines) > MAX_UNMATCHED:
        raise BulletinError(f"{unmatched} of {len(lines)} rows have unknown codes")
    return {"futures": futures, "options": options, "rows": len(lines), "unmatched": unmatched}


# --------------------------------------------------------------------------- derived figures (pure)
def _tenors(rows: list[dict]) -> dict[str, int]:
    """code -> 1, 2, … for the standard series, one per expiry and nearest first: the plain series
    of an expiry (no Nn), else the one with the most open interest, then the lowest code. The other
    series of an expiry and every flexible series get none."""
    by_expiry: dict[date, list[dict]] = {}
    for r in rows:
        if not r["flex"]:
            by_expiry.setdefault(r["expiry"], []).append(r)
    out = {}
    for n, expiry in enumerate(sorted(by_expiry), 1):
        first = min(by_expiry[expiry], key=lambda r: (r["adj"] != 0, -r["oi"], r["code"]))
        out[first["code"]] = n
    return out


def name_of(asset: str, market: str, root: str) -> str:
    if asset in NAMES:
        return NAMES[asset]
    if market == "D_EQ":
        return asset
    if root.startswith("TRT"):
        return f"Devlet tahvili {root}"
    return asset


def _top_strike(rows: list[dict], cp: str, expiry: date | None, ref: float | None) -> float | None:
    """The strike with the most open interest of one side in one expiry (flexible series included);
    a tie goes to the strike nearest ``ref``, then the lower one. None under ``TOP_MIN_OI`` contracts."""
    by: dict[float, int] = {}
    for r in rows:
        if r["cp"] == cp and r["expiry"] == expiry:
            by[r["strike"]] = by.get(r["strike"], 0) + r["oi"]
    if not by or sum(by.values()) < TOP_MIN_OI:
        return None
    return max(by, key=lambda k: (by[k], -abs(k - ref) if ref is not None else 0.0, -k))


def derive(parsed: dict, day: date, spots: dict[str, tuple[float, str]]) -> dict:
    """The serving rows of one session: ``{"assets": [...], "futures": [...], "options": [...],
    "rejected": [assets whose spot was refused by the band]}``. Pure. ``spots``: asset -> (price, source).

    Per underlying: the nearest standard contract (tenor 1) and the next (tenor 2); the contract
    size (from the specifications, or from value / (volume × VWAP) for a series adjusted after a
    corporate action); the spot, used only when the nearest contract settles within -10 % / +15 %
    of it (else the day's spot is wrong: a back-adjusted close, a stale rate); per futures row the
    basis (traded, plain series), its yearly carry (10 days or more to expiry) and the calendar
    spread against the nearest contract, per year (both traded and plain, 10 days or more apart);
    totals over all futures and all options (flexible included: the bulletin's own OI change makes
    them roll-proof); the put/call ratios and the strikes with the most open interest, with floors."""
    by_asset: dict[str, tuple[list[dict], list[dict]]] = {}
    for r in parsed["futures"]:
        by_asset.setdefault(r["asset"], ([], []))[0].append(r)
    for r in parsed["options"]:
        by_asset.setdefault(r["asset"], ([], []))[1].append(r)
    assets, futures, options, rejected = [], [], [], []
    for asset in sorted(by_asset):
        fut, opt = by_asset[asset]
        fut = sorted(fut, key=lambda r: r["code"])
        tenor = _tenors(fut)
        by_tenor = {t: r for r in fut if (t := tenor.get(r["code"]))}
        near, nxt = by_tenor.get(1), by_tenor.get(2)
        first = near or (fut[0] if fut else opt[0])
        quote = first["quote"]
        size = contract_size(near["segment"], near["root"], day) if near else None
        if near and near["adj"] > 0:
            size = (round(near["value_tl"] / (near["volume"] * near["vwap"]), 2)
                    if near["volume"] > 0 and near["vwap"] and quote != "USD" else None)
        notional = (round(near["settle"] * size, 2) if near and quote in ("TL", "puan") and size and near["settle"] > 0 else None)
        spot = src = None
        given = spots.get(asset)
        if given is not None:
            price, how = given
            if near and near["settle"] > 0 and price and price > 0 and BASIS_LOW <= near["settle"] / price - 1 <= BASIS_HIGH:
                spot, src = float(price), how
            else:
                rejected.append(asset)
        rows = {}
        for r in fut:
            t = tenor.get(r["code"])
            basis = r["settle"] / spot - 1 if spot and r["volume"] > 0 and r["adj"] == 0 and r["settle"] > 0 else None
            carry = round(basis * 365 / r["days"], 6) if basis is not None and r["days"] >= CARRY_MIN_DAYS else None
            cal = None
            if (t and t >= 2 and near and r["volume"] > 0 and near["volume"] > 0 and r["adj"] == 0 and near["adj"] == 0
                    and near["settle"] > 0 and r["settle"] > 0):
                gap = (r["expiry"] - near["expiry"]).days
                if gap >= CAL_MIN_DAYS:
                    cal = round((r["settle"] / near["settle"] - 1) * 365 / gap, 6)
            rows[r["code"]] = {
                "asset": asset, "trade_date": day, "code": r["code"], "contract_month": r["contract_month"], "expiry": r["expiry"],
                "days": r["days"], "tenor": t, "flex": int(r["flex"]), "adj": r["adj"], "settle": r["settle"], "prev_settle": r["prev_settle"],
                "chg": r["chg"], "low": r["low"], "high": r["high"], "volume": r["volume"], "trades": r["trades"], "value_tl": r["value_tl"],
                "oi": r["oi"], "oi_change": r["oi_change"], "basis": round(basis, 6) if basis is not None else None, "carry": carry, "cal_carry": cal}
        futures.extend(rows.values())
        near_row = rows.get(near["code"]) if near else None
        calls, puts = [r for r in opt if r["cp"] == "C"], [r for r in opt if r["cp"] == "P"]
        call_volume, put_volume = sum(r["volume"] for r in calls), sum(r["volume"] for r in puts)
        call_oi, put_oi = sum(r["oi"] for r in calls), sum(r["oi"] for r in puts)
        opt_expiry = min((r["expiry"] for r in opt if not r["flex"]), default=None)
        ref = spot if spot is not None else (near["settle"] if near else None)
        assets.append({
            "asset": asset, "trade_date": day, "grp": group_of(first["market"], asset), "name": name_of(asset, first["market"], first["root"])[:40],
            "quote": quote, "size": size,
            "near_code": near and near["code"], "near_month": near and near["contract_month"], "near_expiry": near and near["expiry"],
            "near_days": near and near["days"], "near_settle": near and near["settle"], "near_chg": near and near["chg"],
            "near_volume": near and near["volume"], "near_value_tl": near and near["value_tl"], "near_oi": near and near["oi"],
            "near_oi_change": near and near["oi_change"], "notional_tl": notional,
            "next_code": nxt and nxt["code"], "next_month": nxt and nxt["contract_month"], "next_expiry": nxt and nxt["expiry"],
            "next_settle": nxt and nxt["settle"],
            "spot": spot, "spot_src": src, "basis": near_row and near_row["basis"], "carry": near_row and near_row["carry"],
            "cal_carry": rows[nxt["code"]]["cal_carry"] if nxt else None,
            "fut_series": len(fut), "fut_traded": sum(1 for r in fut if r["volume"] > 0), "fut_volume": sum(r["volume"] for r in fut),
            "fut_value_tl": round(sum(r["value_tl"] for r in fut), 2), "fut_oi": sum(r["oi"] for r in fut),
            "fut_oi_change": sum(r["oi_change"] for r in fut),
            "opt_series": len(opt), "opt_traded": sum(1 for r in opt if r["volume"] > 0), "opt_with_oi": sum(1 for r in opt if r["oi"] > 0),
            "call_volume": call_volume, "put_volume": put_volume, "call_oi": call_oi, "put_oi": put_oi,
            "opt_premium_tl": round(sum(r["premium_tl"] for r in opt), 2),
            "pc_oi": (round(put_oi / call_oi, 6) if call_oi >= PC_OI_SIDE and put_oi >= PC_OI_SIDE and call_oi + put_oi >= PC_OI_TOTAL else None),
            "pc_volume": (round(put_volume / call_volume, 6) if call_volume > 0 and put_volume > 0 and call_volume + put_volume >= PC_VOLUME_TOTAL
                          else None),
            "opt_expiry": opt_expiry, "call_top_strike": _top_strike(opt, "C", opt_expiry, ref), "put_top_strike": _top_strike(opt, "P", opt_expiry, ref)})
        for r in sorted(opt, key=lambda r: r["code"]):
            if r["oi"] > 0 or r["volume"] > 0:
                options.append({"asset": asset, "trade_date": day, "code": r["code"], "expiry": r["expiry"], "days": r["days"], "cp": r["cp"],
                                "strike": r["strike"], "flex": int(r["flex"]), "adj": r["adj"], "settle": r["settle"], "prev_settle": r["prev_settle"],
                                "volume": r["volume"], "premium_tl": r["premium_tl"], "oi": r["oi"], "oi_change": r["oi_change"]})
    return {"assets": assets, "futures": futures, "options": options, "rejected": rejected}


def digest(asset_row: dict, futures_rows: list[dict]) -> str:
    """Of an asset row and its futures rows: the loader writes an asset of a day only when this moved."""
    row = {k: v for k, v in asset_row.items() if k not in ("digest", "updated_at")}
    body = json.dumps([row, sorted(futures_rows, key=lambda r: r["code"])], sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha1(body.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- the local store
def connect(settings: Settings, readonly: bool = False) -> sqlite3.Connection:
    path = Path(settings.viop_db_path)
    if readonly:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
        except sqlite3.OperationalError:                # a writer was killed mid-transaction: one writable open rolls its journal back
            conn.close()
            sqlite3.connect(path, timeout=60).execute("SELECT COUNT(*) FROM sqlite_master").fetchall()
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=60)
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=60)
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def store_lock(settings: Settings):
    """One run at a time on the store (the evening job, its second try, a backfill or an import by
    hand): ``StoreBusy`` when another holds it. The lock is the file's, freed when the holder ends."""
    import fcntl

    path = Path(f"{settings.viop_db_path}.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise StoreBusy(f"{path.name} is held by another run") from exc
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _stamp(now: datetime | None = None) -> str:
    return f"{(now or datetime.now()):%Y-%m-%d %H:%M:%S}"


def _date(value) -> date:
    return value if isinstance(value, date) and not isinstance(value, datetime) else date.fromisoformat(str(value)[:10])


def held_days(conn) -> list[date]:
    return [date.fromisoformat(d) for (d,) in conn.execute("SELECT day FROM bulletin ORDER BY day")]


def store_bulletin(conn, day: date, raw: bytes, now: datetime | None = None) -> bool:
    """A file that passed ``check``, as received. A day held already keeps its file (False)."""
    cur = conn.execute("INSERT OR IGNORE INTO bulletin (day, fetched_at, bytes, sha1, payload, error) VALUES (?, ?, ?, ?, ?, NULL)",
                       (day.isoformat(), _stamp(now), len(raw), hashlib.sha1(raw).hexdigest(), zlib.compress(raw, 6)))
    conn.execute("DELETE FROM asked WHERE day = ?", (day.isoformat(),))
    return cur.rowcount > 0


def raw_of(conn, day: date) -> bytes:
    row = conn.execute("SELECT payload FROM bulletin WHERE day = ?", (day.isoformat(),)).fetchone()
    if row is None:
        raise KeyError(f"no bulletin of {day} in the store")
    return zlib.decompress(row[0])


def asked(conn) -> dict[date, dict]:
    """The days asked for and not held: ``{day: {"state", "tries", "last_at", "note"}}``."""
    return {date.fromisoformat(d): {"state": s, "tries": int(t), "last_at": datetime.fromisoformat(at), "note": note}
            for d, s, t, at, note in conn.execute("SELECT day, state, tries, last_at, note FROM asked")}


def note_asked(conn, day: date, state: str, note: str | None, now: datetime | None = None) -> None:
    conn.execute("""INSERT INTO asked (day, state, tries, last_at, note) VALUES (?, ?, 1, ?, ?)
                    ON CONFLICT (day) DO UPDATE SET state = excluded.state, tries = asked.tries + 1, last_at = excluded.last_at,
                    note = excluded.note""", (day.isoformat(), state, _stamp(now), (note or "")[:300] or None))


def put_spots(conn, rows, now: datetime | None = None) -> int:
    """``(asset, day, price, source)`` rows; a day's first read of an asset wins (a later one is ignored)."""
    before = conn.total_changes
    conn.executemany("INSERT OR IGNORE INTO spot (asset, day, price, src, read_at) VALUES (?, ?, ?, ?, ?)",
                     [(a, _date(d).isoformat(), float(p), s, _stamp(now)) for a, d, p, s in rows])
    return conn.total_changes - before


def spots_on(conn, day: date) -> dict[str, tuple[float, str]]:
    return {a: (float(p), s) for a, p, s in conn.execute("SELECT asset, price, src FROM spot WHERE day = ?", (day.isoformat(),))}


def refused_at(conn) -> datetime | None:
    row = conn.execute("SELECT value FROM meta WHERE key = 'refused_at'").fetchone()
    return datetime.fromisoformat(row[0]) if row else None


# --------------------------------------------------------------------------- the source
class Http:
    """One stream of requests to the exchange's site, spaced (never under two seconds), with a few
    retries for network and server errors; 403, 418 and 429 end the run (``SourceRefused``) with no
    retry. Bytes, as received: ``check`` decides what they are."""

    def __init__(self, user_agent: str, interval: float, session=None):
        import requests

        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "text/csv,*/*", "Accept-Encoding": "gzip, deflate"})
        self.interval = max(2.0, float(interval))
        self._last = 0.0
        self.requests = 0

    def get(self, url: str, attempts: int = 3) -> bytes | None:
        delay = max(self.interval, 2.0)
        host = url.split("/")[2]
        for attempt in range(1, attempts + 1):
            wait = self.interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            try:
                resp = self.session.get(url, timeout=60)
            except Exception as exc:  # noqa: BLE001 - network errors are retried
                if attempt == attempts:
                    raise
                log.warning("viop: %s, retry %d in %.0f s", exc, attempt, delay)
                time.sleep(delay)
                delay *= 2
                continue
            timecheck.note(resp.headers, "borsaistanbul")       # the sender's clock against ours, for free
            if resp.status_code == 200:
                return resp.content
            if resp.status_code == 404:
                return None
            if resp.status_code in (403, 418, 429):
                raise SourceRefused(resp.status_code, f"HTTP {resp.status_code} from {host}")
            if resp.status_code >= 500 and attempt < attempts:
                log.warning("viop: HTTP %d from %s, retry %d in %.0f s", resp.status_code, host, attempt, delay)
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError(f"HTTP {resp.status_code} from {host}")
        raise RuntimeError("retries exhausted")


# --------------------------------------------------------------------------- what to ask for
def since(settings: Settings, today: date) -> date:
    """The first session the store should hold: ``BACKFILL_DAYS`` back (FINSENT_VIOP_SINCE names another), never before ``MIN_DAY``."""
    return max(MIN_DAY, date.fromisoformat(settings.viop_since) if settings.viop_since else today - timedelta(days=BACKFILL_DAYS))


def sessions(settings: Settings, since: date, today: date) -> set[date]:
    """The Borsa İstanbul sessions from ``since`` to ``today``: those the local price stores hold
    (``host.stored_sessions``), then the holiday calendar for the weekdays after the last of them."""
    from . import host

    days = {d for d in host.stored_sessions(settings, since) if since <= d <= today}
    d = max(days) + timedelta(days=1) if days else since
    while d <= today:
        if d.weekday() < 5 and host.calendar_day(d):
            days.add(d)
        d += timedelta(days=1)
    return days


def plan(now: datetime, sessions: set[date], held, asked: dict[date, dict], refused_at: datetime | None,
         history_days: int, since: date) -> list[date]:
    """The days to ask for, in order. Pure. The sessions from ``since`` to today the store neither
    holds nor knows to be closed; today only from ``PUBLISHED_AT``; a day that failed
    ``FAIL_TRIES`` times rests ``FAIL_REST_DAYS`` days after the last. The last ``RECENT_DAYS``
    days first (newest first), then at most ``history_days`` older ones, newest first. Within
    ``REFUSAL_DAYS`` of a refusal: today's file alone."""
    today = now.date()
    held = set(held)
    rest = now - timedelta(days=FAIL_REST_DAYS)
    out = []
    for d in sorted(sessions, reverse=True):
        a = asked.get(d) or {}
        if not since <= d <= today or d in held or a.get("state") == "closed":
            continue
        if d == today and now.time() < PUBLISHED_AT:
            continue
        if a.get("state") == "failed" and int(a.get("tries") or 0) >= FAIL_TRIES and a.get("last_at") and a["last_at"] > rest:
            continue
        out.append(d)
    if refused_at is not None and now - refused_at < timedelta(days=REFUSAL_DAYS):
        return [today] if today in out else []
    recent = [d for d in out if d >= today - timedelta(days=RECENT_DAYS)]
    older = [d for d in out if d < today - timedelta(days=RECENT_DAYS)]
    return recent + older[:max(0, history_days)]


def fetch(settings: Settings, days: list[date], today: date, http: Http | None = None, now: datetime | None = None) -> dict:
    """The days' files, in order, into the store. No serving connection is open meanwhile.

    A file that passes ``check`` is stored; one that does not is a failure of that day (noted, not
    stored). A 404 for today: not published yet (asked again at the second try); for a past day
    with a later bulletin held: not a session of this market (closed, never asked again); else
    waiting. A refusal stops the run and starts the pause; ``FAILURES_IN_A_ROW`` failures in a row
    end it."""
    now = now or datetime.now()
    out: dict = {"asked": 0, "stored": [], "not_published": [], "closed": [], "failed": [], "errors": {}}
    if not days:
        return out
    http = http or Http(settings.viop_user_agent, settings.viop_interval_s)
    conn = connect(settings)
    in_a_row, last = 0, ""
    try:
        for d in days:
            out["asked"] += 1
            name = f"viop_{d:%Y%m%d}.csv"
            try:
                raw = http.get(url(d))
            except SourceRefused as exc:
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('refused_at', ?)", (now.isoformat(timespec="seconds"),))
                conn.commit()
                log.warning("viop: %s: the source said to stop: %s", name, exc)
                out["stopped"] = f"Borsa İstanbul HTTP {exc.status} yanıtı verdi; bugün başka istek yapılmadı"
                break
            except Exception as exc:  # noqa: BLE001 - one day's request; a few in a row end the run
                last = f"{name}: {type(exc).__name__}: {str(exc)[:160]}"
                log.warning("viop: %s", last)
                note_asked(conn, d, "failed", last, now)
                conn.commit()
                out["failed"].append(d)
                out["errors"][d.isoformat()] = last
                in_a_row += 1
                if in_a_row >= FAILURES_IN_A_ROW:
                    out["aborted"] = f"{in_a_row} istek üst üste başarısız: {last}"
                    break
                continue
            if raw is None:
                in_a_row = 0
                if d == today:
                    note_asked(conn, d, "waiting", "not published yet", now)
                    out["not_published"].append(d)
                elif any(h > d for h in held_days(conn)):
                    note_asked(conn, d, "closed", "404 with a later bulletin held", now)
                    out["closed"].append(d)
                else:
                    note_asked(conn, d, "waiting", "404", now)
                conn.commit()
                continue
            try:
                check(raw, d)
            except BulletinError as exc:
                last = f"{name}: {exc}"
                log.warning("viop: %s", last)
                note_asked(conn, d, "failed", str(exc), now)
                conn.commit()
                out["failed"].append(d)
                out["errors"][d.isoformat()] = last
                in_a_row += 1
                if in_a_row >= FAILURES_IN_A_ROW:
                    out["aborted"] = f"{in_a_row} istek üst üste başarısız: {last}"
                    break
                continue
            store_bulletin(conn, d, raw, now)
            conn.commit()
            out["stored"].append(d)
            in_a_row = 0
    finally:
        conn.close()
    return out


def index_spots(settings: Settings, conn, days, now: datetime, http=None) -> dict:
    """BIST 30's close of the days that lack it, from one Yahoo request (``XU030.IS``); every bar
    the answer holds is kept (the first read of a day wins). ``{"XU030": stored}``, ``{}`` when
    nothing was needed, ``{"spot_error": …}`` when Yahoo failed. Never raises: without the spot the
    calendar spread is still there."""
    have = {d for (d,) in conn.execute("SELECT day FROM spot WHERE asset = 'XU030'")}
    need = sorted({_date(d) for d in days if _date(d).isoformat() not in have})
    if not need:
        return {}
    from . import market_refresh, world

    ticker = INDEX_TICKER["XU030"]
    try:
        bars = market_refresh._bars(http or world.Http(settings.world_user_agent, world.YAHOO_INTERVAL_S), ticker,
                                    min(need) - timedelta(days=7), datetime.now(timezone.utc), False)
    except world.RateLimited:
        return {"spot_error": "Yahoo yavaşla dedi (XU030)"}
    except Exception as exc:  # noqa: BLE001 - the bulletin is still worth loading without the spot
        return {"spot_error": f"XU030: {type(exc).__name__}: {str(exc)[:120]}"}
    if not bars:
        return {"spot_error": f"{ticker}: Yahoo bu kodu tanımadı"}
    n = put_spots(conn, [("XU030", bar[0], bar[4], "yahoo") for bar in bars if bar[4]], now)
    conn.commit()
    return {"XU030": n}


# --------------------------------------------------------------------------- the serving database
def serving_ddl() -> list[str]:
    """The three CREATE statements, read from backend/sql/schema.sql itself (no copy to keep in step)."""
    from . import cloud

    stmts = cloud.statements(cloud.schema_file().read_text(encoding="utf-8"))
    return [s for s in stmts if re.match(r"CREATE TABLE IF NOT EXISTS (viop_\w+)\b", s)]


def _chunks(days: list[date], n: int = 60):
    for i in range(0, len(days), n):
        yield days[i:i + n]


def _marks(n: int) -> str:
    return ", ".join(["%s"] * n)


def _read_spots(cur, store, stocks: dict[date, set[str]], load: list[date], now: datetime) -> None:
    """The spots the serving database knows into the store, for the days that lack them: a stock's
    close of the day (rows Yahoo gave, for the days of ``stocks``: those at most ``SPOT_FRESH_DAYS``
    old, as an older close may be back-adjusted since; day -> the stocks its bulletin holds), the
    dollar as the median of three stocks' ``usd_try`` (every day of ``load``)."""
    for chunk in _chunks(sorted(stocks)):
        want: dict[date, set[str]] = {}
        for d in chunk:
            miss = stocks[d] - set(spots_on(store, d))
            if miss:
                want[d] = miss
        if not want:
            continue
        symbols, days = sorted(set().union(*want.values())), sorted(want)
        cur.execute(f"SELECT symbol, trade_date, close FROM market_daily WHERE symbol IN ({_marks(len(symbols))}) "
                    f"AND trade_date IN ({_marks(len(days))}) AND source = %s", (*symbols, *days, "yahoo"))
        rows = []
        for symbol, day, close in cur.fetchall():
            d = _date(day)
            if close is not None and float(close) > 0 and str(symbol) in want.get(d, ()):
                rows.append((str(symbol), d, float(close), "close"))
        put_spots(store, rows, now)
    for chunk in _chunks(load):
        days = [d for d in chunk if "USDTRY" not in spots_on(store, d)]
        if not days:
            continue
        cur.execute(f"SELECT symbol, trade_date, usd_try FROM market_daily WHERE symbol IN ({_marks(len(USD_TRY_SYMBOLS))}) "
                    f"AND trade_date IN ({_marks(len(days))})", (*USD_TRY_SYMBOLS, *days))
        rates: dict[date, list[float]] = {}
        for _symbol, day, rate in cur.fetchall():
            if rate is not None and float(rate) > 0:
                rates.setdefault(_date(day), []).append(float(rate))
        put_spots(store, [("USDTRY", d, statistics.median(v), "usd_try") for d, v in sorted(rates.items())], now)
    store.commit()


def load_serving(settings: Settings, days=None, newest: int = RELOAD_DAYS, force: bool = False, now: datetime | None = None) -> dict:
    """The store into the serving database: ``days``, the ``newest`` stored sessions (0: none) and
    every stored session the serving database lacks (a run cut off between its fetch and its load,
    a load that failed part-way, a backfill without ``--load``: such a day is never asked again, so
    it is written here) are parsed and derived again (a spot that arrived late moves the basis),
    and what changed is written: an asset's rows of a day when their digest moved, a session's
    options when their count did. Options are kept for the ``OPTION_SESSIONS`` newest sessions the
    parser reads, older ones are removed: a newer file it refuses leaves the last good session's
    chain in place (and a store that holds less than the serving database removes nothing newer).
    A day whose file the parser refused (``bulletin.error``) is loaded again only when asked for
    (``days``, ``newest``: ``viop-load --all`` after a parser fix). Never a request outside.

    One parsed bulletin is alive at a time (about 4 MB each; ``--all`` covers some 500): each day
    is parsed once to learn whether it reads and which stocks it holds, and again when it is
    written. The serving side is read first (the days it holds, spots, digests) and committed;
    then one transaction per day."""
    import pandas as pd

    from . import mysql_sink

    now = now or datetime.now()
    out = {"loaded": 0, "written": 0, "rows": {"futures": 0, "assets": 0, "options": 0}, "pruned": 0, "newest": None, "advanced": False,
           "missing": 0, "day": {"futures": 0, "options": 0, "assets": 0}, "spots": {"XU030": None, "USDTRY": None, "stocks": 0, "rejected": 0},
           "refused_days": []}
    store = connect(settings)
    try:
        held = held_days(store)
        if not held:                                   # nothing to write, and nothing to judge the serving side's options by
            return out
        bad = {date.fromisoformat(d) for (d,) in store.execute("SELECT day FROM bulletin WHERE error IS NOT NULL")}
        with mysql_sink.connect(settings) as conn:
            with conn.cursor() as cur:
                for ddl in serving_ddl():
                    cur.execute(ddl)
                cur.execute("SELECT MAX(trade_date) FROM viop_assets")
                row = cur.fetchone()
                before = _date(row[0]) if row and row[0] else None
                cur.execute("SELECT DISTINCT trade_date FROM viop_assets WHERE trade_date >= %s", (held[0],))
                served = {_date(r[0]) for r in cur.fetchall()}
            conn.commit()
            asked_for = set(_date(d) for d in (days or [])) | set(held[-newest:] if newest > 0 else [])
            missing = set(held) - served - bad
            load = sorted((asked_for | missing) & set(held))
            out["loaded"], out["missing"] = len(load), len(missing - asked_for)
            fresh = now.date() - timedelta(days=SPOT_FRESH_DAYS)
            stocks: dict[date, set[str]] = {}
            for d in load:                             # first pass: does it read, and which stocks does a fresh day hold
                try:
                    parsed = parse(raw_of(store, d), d)
                except BulletinError as exc:
                    log.warning("viop: the bulletin of %s was not read: %s", d, exc)
                    store.execute("UPDATE bulletin SET error = ? WHERE day = ?", (str(exc)[:300], d.isoformat()))
                    out["refused_days"].append(d.isoformat())
                    bad.add(d)
                    continue
                store.execute("UPDATE bulletin SET error = NULL WHERE day = ? AND error IS NOT NULL", (d.isoformat(),))
                bad.discard(d)
                if d >= fresh:
                    stocks[d] = {r["asset"] for r in parsed["futures"] if r["grp"] == "pay"}
            parsed = None
            store.commit()
            good = [d for d in load if d not in bad]
            opt_days = set([d for d in held if d not in bad][-OPTION_SESSIONS:])
            with conn.cursor() as cur:
                _read_spots(cur, store, stocks, good, now)
            conn.commit()                              # the reads of other tables end here
            have: dict[tuple[date, str], str] = {}
            counts: dict[date, int] = {}
            with conn.cursor() as cur:
                for chunk in _chunks(good):
                    cur.execute("SELECT asset, trade_date, digest FROM viop_assets WHERE trade_date BETWEEN %s AND %s", (chunk[0], chunk[-1]))
                    have |= {(_date(d), str(a)): str(g) for a, d, g in cur.fetchall()}
                    for d in chunk:
                        if d in opt_days:
                            cur.execute("SELECT COUNT(*) FROM viop_options WHERE trade_date = %s", (d,))
                            counts[d] = int(cur.fetchone()[0] or 0)
            conn.commit()
            stamp = _stamp(now)
            last = None
            for d in good:                             # second pass: one parsed day at a time
                res = derive(parse(raw_of(store, d), d), d, spots_on(store, d))
                last = (d, res)
                fut_of: dict[str, list[dict]] = {}
                for r in res["futures"]:
                    fut_of.setdefault(r["asset"], []).append(r)
                changed, futures = [], []
                for a in res["assets"]:
                    g = digest(a, fut_of.get(a["asset"], []))
                    if force or have.get((d, a["asset"])) != g:
                        changed.append(a | {"digest": g, "updated_at": stamp})
                        futures.extend(fut_of.get(a["asset"], []))
                opts = d in opt_days and (force or counts.get(d, 0) != len(res["options"]))
                if not changed and not opts:
                    continue
                if futures:
                    out["rows"]["futures"] += mysql_sink.upsert(conn, "viop_futures", pd.DataFrame(futures, columns=FUTURES_COLS), FUTURES_COLS, batch=500)
                if changed:
                    out["rows"]["assets"] += mysql_sink.upsert(conn, "viop_assets", pd.DataFrame(changed, columns=ASSET_COLS), ASSET_COLS, batch=500)
                if opts:
                    out["rows"]["options"] += mysql_sink.upsert(conn, "viop_options", pd.DataFrame(res["options"], columns=OPTIONS_COLS), OPTIONS_COLS,
                                                                batch=500)
                conn.commit()
                out["written"] += 1
            with conn.cursor() as cur:
                if opt_days:                           # older than the sessions whose options are kept: removed
                    cur.execute("SELECT DISTINCT trade_date FROM viop_options")
                    old = sorted(d for d in {_date(r[0]) for r in cur.fetchall()} if d < min(opt_days))
                    for d in old:
                        out["pruned"] += int(cur.execute("DELETE FROM viop_options WHERE trade_date = %s", (d,)) or 0)
                        conn.commit()
                cur.execute("SELECT MAX(trade_date) FROM viop_assets")
                row = cur.fetchone()
            conn.commit()
            after = _date(row[0]) if row and row[0] else None
        out["newest"] = after.isoformat() if after else None
        out["advanced"] = bool(after and (before is None or after > before))
        if last:
            d, res = last
            by = {a["asset"]: a for a in res["assets"]}
            out["day"] = {"futures": len(res["futures"]), "options": len(res["options"]), "assets": len(res["assets"])}
            out["spots"] = {"XU030": (by.get("XU030") or {}).get("spot_src"), "USDTRY": (by.get("USDTRY") or {}).get("spot_src"),
                            "stocks": sum(1 for a in res["assets"] if a["grp"] == "pay" and a["spot"] is not None), "rejected": len(res["rejected"])}
        return out
    finally:
        store.close()


# --------------------------------------------------------------------------- by hand
def backfill(settings: Settings, start: date | None = None, end: date | None = None, budget: int = 600,
             now: datetime | None = None, http: Http | None = None) -> dict:
    """``finsent viop-backfill``: the sessions from ``start`` (default ``since``) to ``end`` (default
    yesterday) the store lacks, newest first, at most ``budget`` requests; BIST 30's spot first (one
    Yahoo request). Resumable: a held day is never asked again."""
    now = now or datetime.now()
    today = now.date()
    start = max(MIN_DAY, start or since(settings, today))
    end = min(end or today - timedelta(days=1), today)
    with store_lock(settings):
        conn = connect(settings)
        try:
            days = [d for d in plan(now, sessions(settings, start, end), held_days(conn), asked(conn), refused_at(conn), budget, start)
                    if d <= end][:max(0, budget)]
            out: dict = {"planned": len(days), "first": min(days) if days else None, "last": max(days) if days else None}
            if days:
                out |= index_spots(settings, conn, days, now)
        finally:
            conn.close()
        out |= fetch(settings, days, today, http=http, now=now)
    return out


def import_files(settings: Settings, paths, now: datetime | None = None) -> dict:
    """Bulletin files at hand (``viop_YYYYMMDD.csv``) into the store, checked as if fetched; no
    request. ``{"stored": [days], "held": [days already there], "refused": {name: why}}``."""
    out: dict = {"stored": [], "held": [], "refused": {}}
    with store_lock(settings):
        conn = connect(settings)
        try:
            for p in map(Path, paths):
                m = re.fullmatch(r"viop_(\d{8})\.csv", p.name)
                try:
                    if not m:
                        raise BulletinError("the name is not viop_YYYYMMDD.csv")
                    day = datetime.strptime(m.group(1), "%Y%m%d").date()
                    raw = p.read_bytes()
                    check(raw, day)
                except (BulletinError, ValueError, OSError) as exc:
                    out["refused"][p.name] = str(exc)[:200]
                    continue
                out["stored" if store_bulletin(conn, day, raw, now) else "held"].append(day)
                conn.commit()
        finally:
            conn.close()
    return out


def status(settings: Settings) -> dict:
    """What the store holds (``unread``: stored files the parser refused at their last load), and
    what the serving database holds of its newest session (``missing``: stored sessions it lacks,
    which the next load writes)."""
    path = Path(settings.viop_db_path)
    out: dict = {"store": str(path), "held": 0, "first": None, "newest": None, "bytes": 0, "unread": [], "waiting": [], "closed": 0, "failed": [],
                 "refused_at": None, "spots": {"XU030": 0, "USDTRY": 0, "stocks": 0}}
    readable: set[date] = set()
    if path.exists():
        conn = connect(settings, readonly=True)
        try:
            n, first, newest, size = conn.execute("SELECT COUNT(*), MIN(day), MAX(day), COALESCE(SUM(bytes), 0) FROM bulletin").fetchone()
            out |= {"held": n, "first": first, "newest": newest, "bytes": size}
            out["unread"] = [d for (d,) in conn.execute("SELECT day FROM bulletin WHERE error IS NOT NULL ORDER BY day")]
            readable = {date.fromisoformat(d) for (d,) in conn.execute("SELECT day FROM bulletin WHERE error IS NULL")}
            state = asked(conn)
            out["waiting"] = [d.isoformat() for d, a in sorted(state.items()) if a["state"] == "waiting"]
            out["closed"] = sum(1 for a in state.values() if a["state"] == "closed")
            out["failed"] = [d.isoformat() for d, a in sorted(state.items()) if a["state"] == "failed"]
            at = refused_at(conn)
            out["refused_at"] = at.isoformat(sep=" ") if at else None
            spots = dict(conn.execute("SELECT CASE WHEN asset IN ('XU030', 'USDTRY') THEN asset ELSE 'stocks' END, COUNT(*) FROM spot GROUP BY 1"))
            out["spots"] = {k: int(spots.get(k, 0)) for k in ("XU030", "USDTRY", "stocks")}
        finally:
            conn.close()
    from . import mysql_sink

    try:
        with mysql_sink.connect(settings) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT MAX(trade_date) FROM viop_assets")
                row = cur.fetchone()
                newest = _date(row[0]) if row and row[0] else None
                serving: dict = {"newest": newest.isoformat() if newest else None, "assets": 0, "futures": 0, "options": 0, "missing": len(readable)}
                if newest:
                    for key, table in (("assets", "viop_assets"), ("futures", "viop_futures"), ("options", "viop_options")):
                        cur.execute(f"SELECT COUNT(*) FROM {table} WHERE trade_date = %s", (newest,))
                        serving[key] = int(cur.fetchone()[0] or 0)
                if readable:
                    cur.execute("SELECT DISTINCT trade_date FROM viop_assets WHERE trade_date >= %s", (min(readable),))
                    serving["missing"] = len(readable - {_date(r[0]) for r in cur.fetchall()})
            conn.commit()
        out["serving"] = serving
    except Exception as exc:  # noqa: BLE001 - the store's part is still worth showing
        out["serving"] = f"unreachable: {type(exc).__name__}: {str(exc)[:160]}"
    return out
