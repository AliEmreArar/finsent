"""Markets beyond Borsa İstanbul: crypto (Binance spot, USDT pairs) and US stocks (the S&P 500).

Daily bars in a local store (SQLite, ``FINSENT_WORLD_DB``), from public sources, no key and no login:

* **crypto** - Binance's public market-data API: ``/api/v3/exchangeInfo`` names every pair, the
  delisted ones included, and ``/api/v3/klines`` gives a pair's daily bars from its first day. A
  bar carries more than a price: the traded value, the number of trades and the value of the
  trades in which the *buyer* crossed the spread. Delisted pairs are kept: a test on today's
  survivors only would flatter every result.
* **us** - the members of the S&P 500 from Wikipedia's list (MediaWiki API) and their daily bars
  from Yahoo Finance's chart endpoint: prices adjusted for splits, the cash dividend on its
  ex-date, the day's volume. Only today's members: the stocks that left the index are not here,
  so US results carry survivorship bias (said wherever they are shown).

Rules, the same as everywhere in this project: an honest User-Agent, request starts spaced out,
far below the limits the sources publish, and a "slow down" answer (HTTP 418 / 429) stops the run
instead of being retried. Nothing is logged into and no check is worked around. Yahoo's endpoint
is not an official API (the BIST prices of this project come from the same place); a product would
need a licensed feed, and the providers are kept behind two small functions for that reason.

The serving database gets the 150 most traded listed pairs and every index member in
``market_daily`` (``source`` = "crypto" / "us"; prices and the value column are in USD), so charts,
the strategy lab, pairs and paper portfolios work on them as they do on BIST stocks.

    finsent world-update                  # both markets: new bars, then the serving tables
    finsent world-update --market crypto --full
    finsent world-status
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import timecheck
from .config import Settings, get_settings

log = logging.getLogger(__name__)

MARKETS = ("crypto", "us")
BINANCE = "https://api.binance.com"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
WIKI = ("https://en.wikipedia.org/w/api.php?action=parse&page=List_of_S%26P_500_companies"
        "&prop=wikitext&section=1&format=json")
QUOTE = "USDT"
BINANCE_INTERVAL_S = 0.12        # ~8 request starts a second, weight 2 each: a sixth of the published limit
YAHOO_INTERVAL_S = 0.35
US_FROM = date(1927, 12, 1)       # as far back as the source goes: 1962 for the oldest listings, the end of 1927 for the index
BITSTAMP = "https://www.bitstamp.net/api/v2/ohlc/"
# Days before a coin came to Binance, from an exchange that was already there: its pair (in US
# dollars, not Tether) and its first day. Only Bitcoin gains years this way; the other old coins
# reached that exchange within months of Binance.
PREHISTORY = {"BTCUSDT": ("btcusd", date(2011, 8, 18))}
PREHISTORY_INTERVAL_S = 1.0
US_INDEX = {"SPX": ("^GSPC", "S&P 500 endeksi")}
SERVING_CRYPTO = 150             # pairs the app shows: the most traded listed ones
SERVING_US_FROM = date(2015, 1, 1)
DAY_MS = 86_400_000

# Not coins to rank against each other: stablecoins and fiat, tokens pegged to another asset.
STABLE = frozenset("USDC BUSD TUSD USDP PAX DAI FDUSD UST USTC SUSD USDS USDSB USD1 XUSD BFUSD PYUSD USDE "
                   "EURI AEUR EUR GBP AUD TRY BRL RUB UAH NGN BIDR IDRT BKRW VAI".split())
PEGGED = frozenset("WBTC WBETH BETH PAXG XAUT".split())
LEVERAGED = (("UP", "DOWN"), ("DOWN", "UP"), ("BULL", "BEAR"), ("BEAR", "BULL"))      # BTCUP / BTCDOWN, ETHBULL / ETHBEAR
# A list of names goes stale (RLUSD and "U" traded among the fifty largest pairs in 2026 and were on
# no list), so two more kinds of pair are found from the data once the bars are in (``classify_crypto``):
PEG_BAND, PEG_SHARE, PEG_MIN_BARS = 0.03, 0.90, 30      # within 3 % of one dollar on nine bars out of ten: a stablecoin
STOCK_TOKENS_FROM = "2026-06-01"                        # the exchange began listing tokens that track stocks and ETFs (NVDAB, SPYB)
COIN_NAMES = {
    "BTC": "Bitcoin", "ETH": "Ethereum", "BNB": "BNB", "SOL": "Solana", "XRP": "XRP", "ADA": "Cardano", "DOGE": "Dogecoin",
    "TRX": "TRON", "AVAX": "Avalanche", "LINK": "Chainlink", "DOT": "Polkadot", "LTC": "Litecoin", "BCH": "Bitcoin Cash",
    "SHIB": "Shiba Inu", "TON": "Toncoin", "XLM": "Stellar", "SUI": "Sui", "HBAR": "Hedera", "UNI": "Uniswap", "NEAR": "NEAR Protocol",
    "APT": "Aptos", "ICP": "Internet Computer", "ETC": "Ethereum Classic", "PEPE": "Pepe", "ATOM": "Cosmos", "FIL": "Filecoin",
    "ARB": "Arbitrum", "OP": "Optimism", "AAVE": "Aave", "MATIC": "Polygon (MATIC)", "POL": "Polygon", "INJ": "Injective",
    "RENDER": "Render", "RNDR": "Render (RNDR)", "TAO": "Bittensor", "FET": "Fetch.ai", "VET": "VeChain", "ALGO": "Algorand",
    "GRT": "The Graph", "IMX": "Immutable", "SEI": "Sei", "TIA": "Celestia", "STX": "Stacks", "THETA": "Theta Network",
    "FTM": "Fantom", "S": "Sonic", "RUNE": "THORChain", "MKR": "Maker", "LDO": "Lido DAO", "ENA": "Ethena", "WLD": "Worldcoin",
    "JUP": "Jupiter", "PYTH": "Pyth Network", "BONK": "Bonk", "WIF": "dogwifhat", "FLOKI": "Floki", "ORDI": "ORDI",
    "EOS": "EOS", "XTZ": "Tezos", "NEO": "NEO", "IOTA": "IOTA", "SAND": "The Sandbox", "MANA": "Decentraland", "AXS": "Axie Infinity",
    "GALA": "Gala", "CHZ": "Chiliz", "CRV": "Curve DAO", "SNX": "Synthetix", "COMP": "Compound", "SUSHI": "SushiSwap",
    "DYDX": "dYdX", "KAVA": "Kava", "ZEC": "Zcash", "DASH": "Dash", "XMR": "Monero", "EGLD": "MultiversX", "FLOW": "Flow",
    "KSM": "Kusama", "ZIL": "Zilliqa", "ENJ": "Enjin Coin", "BAT": "Basic Attention Token", "1INCH": "1inch", "CAKE": "PancakeSwap",
    "LUNA": "Terra", "LUNC": "Terra Classic", "FTT": "FTX Token", "PENDLE": "Pendle", "STRK": "Starknet", "ZK": "ZKsync",
    "ONDO": "Ondo", "TRUMP": "Official Trump", "PENGU": "Pudgy Penguins", "HYPE": "Hyperliquid", "XEC": "eCash", "QNT": "Quant",
    "AR": "Arweave", "JTO": "Jito", "W": "Wormhole", "NOT": "Notcoin", "BOME": "Book of Meme", "ENS": "Ethereum Name Service",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS asset (            -- a pair or a stock, and what it is called at the source
    market TEXT NOT NULL, symbol TEXT NOT NULL, code TEXT NOT NULL, name TEXT, sector TEXT, status TEXT NOT NULL,
    first_date TEXT, last_date TEXT, updated_at TEXT NOT NULL,
    PRIMARY KEY (market, symbol)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS bar (              -- one finished day; value = traded value in USD(T)
    market TEXT NOT NULL, symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL NOT NULL,
    volume REAL, value REAL, trades INTEGER, taker_value REAL, dividend REAL,
    PRIMARY KEY (market, symbol, date)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_bar_date ON bar(market, date);
"""


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def utc_day(seconds: int) -> str:
    """The UTC date of a Unix timestamp, also before 1970 (where ``datetime.fromtimestamp`` fails on
    Windows: the oldest US listings go back to 1962, the index to 1927)."""
    return (EPOCH + timedelta(seconds=int(seconds))).date().isoformat()


_ZONES: dict[str, object] = {}


def _zone(name: str | None):
    """The time zone an exchange names (``Europe/Istanbul``), or None when this machine has no
    zone database or does not know the name (the caller then uses the offset the source gives)."""
    if not name:
        return None
    if name not in _ZONES:
        try:
            from zoneinfo import ZoneInfo
            _ZONES[name] = ZoneInfo(name)
        except Exception:  # noqa: BLE001 - no tzdata here, or an unknown name
            _ZONES[name] = None
    return _ZONES[name]


# --------------------------------------------------------------------------- New York's calendar
US_CLOSE_SETTLED = (16, 30)       # New York time: the regular session ends at 16:00, the day's bar is at the source well before this


def _easter(year: int) -> date:
    """Easter Sunday (the Gregorian computus): Good Friday is two days before it."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7       # noqa: E741 - the algorithm's own name
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th given weekday of a month (n = -1: the last one)."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = (date(year, month + 1, 1) if month < 12 else date(year + 1, 1, 1)) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def us_holidays(year: int) -> set[date]:
    """The New York Stock Exchange's full-day holidays of a year, by the exchange's own rules: a
    fixed holiday on a Saturday is taken on the Friday before, on a Sunday on the Monday after
    (except New Year's Day on a Saturday, which is not moved into the old year). Closings for an
    event (a national day of mourning) are not in any rule: such a day costs one needless update."""
    def observed(d: date, back: bool = True) -> date | None:
        if d.weekday() == 5:
            return d - timedelta(days=1) if back else None
        return d + timedelta(days=1) if d.weekday() == 6 else d

    days = {observed(date(year, 1, 1), back=False), _nth(year, 1, 0, 3), _nth(year, 2, 0, 3), _easter(year) - timedelta(days=2),
            _nth(year, 5, 0, -1), observed(date(year, 7, 4)), _nth(year, 9, 0, 1), _nth(year, 11, 3, 4), observed(date(year, 12, 25))}
    if year >= 2022:
        days.add(observed(date(year, 6, 19)))
    return {d for d in days if d is not None}


def us_session(d: date) -> bool:
    """Whether New York trades on a day (weekends and the exchange's holidays do not)."""
    return d.weekday() < 5 and d not in us_holidays(d.year)


def last_us_session(now: datetime) -> date:
    """The newest New York session that has ended by ``now`` (aware): today's once it is half past
    four there, else the session day before."""
    from zoneinfo import ZoneInfo

    ny = now.astimezone(ZoneInfo("America/New_York"))
    d = ny.date() if (ny.hour, ny.minute) >= US_CLOSE_SETTLED else ny.date() - timedelta(days=1)
    while not us_session(d):
        d -= timedelta(days=1)
    return d


class RateLimited(RuntimeError):
    """The source said to slow down (HTTP 418 / 429). The run stops; the request is not retried."""


def db_path(settings: Settings) -> Path:
    return Path(settings.world_db_path)


def connect(settings: Settings, readonly: bool = False) -> sqlite3.Connection:
    p = db_path(settings)
    if readonly:
        return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=180)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=60)
    conn.executescript(SCHEMA)
    return conn


class Http:
    """GET with an honest User-Agent and request starts spaced out across all threads."""

    def __init__(self, user_agent: str, interval_s: float):
        self.user_agent, self.interval = user_agent, interval_s
        self._lock, self._next = threading.Lock(), 0.0

    def _wait_turn(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next - now
            self._next = max(now, self._next) + self.interval
        if wait > 0:
            time.sleep(wait)

    def get(self, url: str, timeout: float = 30.0, tries: int = 3) -> bytes:
        last: Exception | None = None
        for attempt in range(tries):
            self._wait_turn()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.user_agent, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    timecheck.note(resp.headers, urllib.parse.urlsplit(url).hostname or "")       # the sender's clock against ours, for free
                    return resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code in (418, 429):
                    raise RateLimited(f"{url.split('?')[0]}: HTTP {exc.code}") from exc
                if exc.code in (400, 404):               # the source does not know this symbol: asking again changes nothing
                    raise
                last = exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
            time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"{url.split('?')[0]}: {type(last).__name__}: {last}")


def _stamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- crypto (Binance spot)
def crypto_pairs(info: dict) -> list[dict]:
    """The USDT pairs worth ranking against each other, listed and delisted: no stablecoins or
    fiat, no tokens pegged to another asset, no leveraged tokens (a base ending in UP / DOWN /
    BULL / BEAR whose twin exists - which keeps a coin like JUP)."""
    rows = [s for s in info.get("symbols", []) if s.get("quoteAsset") == QUOTE]
    bases = {s["baseAsset"] for s in rows}
    out = []
    for s in rows:
        base = s["baseAsset"]
        if base in STABLE or base in PEGGED or not re.fullmatch(r"[A-Z0-9]{2,12}", s["symbol"]):       # also: names the app cannot carry
            continue
        if any(base.endswith(a) and (base[:-len(a)] + b) in bases for a, b in LEVERAGED):
            continue
        out.append({"symbol": s["symbol"], "base": base, "status": "listed" if s.get("status") == "TRADING" else "delisted"})
    return sorted(out, key=lambda p: p["symbol"])


def parse_klines(rows: list, now_ms: int) -> list[tuple]:
    """Daily klines -> ``(date, open, high, low, close, volume, value, trades, taker value)``. The
    bar that is still open is left out, and so is a day without a single trade (its price is stale)."""
    out = []
    for k in rows:
        if int(k[6]) >= now_ms or float(k[5]) <= 0:
            continue
        day = datetime.fromtimestamp(int(k[0]) / 1000, tz=timezone.utc).date().isoformat()
        out.append((day, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), float(k[7]), int(k[8]), float(k[10])))
    return out


def _klines(http: Http, symbol: str, start_ms: int, now_ms: int) -> list[tuple]:
    out: list[tuple] = []
    while True:
        raw = json.loads(http.get(f"{BINANCE}/api/v3/klines?symbol={symbol}&interval=1d&limit=1000&startTime={start_ms}"))
        out += parse_klines(raw, now_ms)
        if len(raw) < 1000:
            return out
        start_ms = int(raw[-1][0]) + DAY_MS


def _collect(conn: sqlite3.Connection, market: str, jobs: dict, fetch, store, workers: int, stats: dict) -> None:
    """Run ``fetch(*args)`` for every symbol a few at a time and ``store`` each answer as it comes."""
    pool = ThreadPoolExecutor(max_workers=workers)
    stop = threading.Event()

    def guarded(*args):
        # "slow down" ends the run in the thread that hears it: no request that was already queued starts after it
        if stop.is_set():
            raise RateLimited("stopped after a slow-down answer")
        try:
            return fetch(*args)
        except RateLimited:
            stop.set()
            raise

    try:
        futures = {pool.submit(guarded, *args): sym for sym, args in jobs.items()}
        for n, fut in enumerate(as_completed(futures), 1):
            sym = futures[fut]
            try:
                store(sym, fut.result())
                stats["fetched"] += 1
            except RateLimited as exc:
                stats["aborted"] = True
                log.error("world %s: %s; stopping", market, exc)
                break
            except Exception as exc:  # noqa: BLE001 - one symbol must not lose the run
                stats["failed"] += 1
                log.warning("world %s %s failed: %s", market, sym, str(exc)[:160])
            if n % 25 == 0:
                conn.commit()
            if n % 100 == 0:
                log.info("world %s: %d/%d symbols", market, n, len(futures))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    conn.commit()


def _mark_dates(conn: sqlite3.Connection, market: str) -> None:
    conn.execute("""UPDATE asset SET first_date = (SELECT MIN(date) FROM bar b WHERE b.market = asset.market AND b.symbol = asset.symbol),
                                     last_date = (SELECT MAX(date) FROM bar b WHERE b.market = asset.market AND b.symbol = asset.symbol)
                     WHERE market = ?""", (market,))
    conn.commit()


def classify_crypto(conn: sqlite3.Connection) -> dict:
    """Mark the pairs that are not coins to rank against each other and that no name list caught:

    pegged  the close sits within 3 % of one dollar on at least nine bars out of ten
    stock   a token that tracks a stock or an ETF: the base ends in "B" and the pair was first
            listed after the exchange began listing them (a heuristic: the exchange's pair list
            does not say what a token is)

    They keep their bars but are left out of the panel the studies use and of what the app shows."""
    pegged = {s for (s,) in conn.execute(
        "SELECT symbol FROM bar WHERE market = 'crypto' GROUP BY symbol HAVING COUNT(*) >= ? AND AVG(ABS(close - 1.0) <= ?) >= ?",
        (PEG_MIN_BARS, PEG_BAND, PEG_SHARE))}
    stock = {s for s, first in conn.execute("SELECT symbol, first_date FROM asset WHERE market = 'crypto'")
             if first and first >= STOCK_TOKENS_FROM and s[:-len(QUOTE)].endswith("B")} - pegged
    conn.executemany("UPDATE asset SET status = 'pegged' WHERE market = 'crypto' AND symbol = ?", [(s,) for s in sorted(pegged)])
    conn.executemany("UPDATE asset SET status = 'stock' WHERE market = 'crypto' AND symbol = ?", [(s,) for s in sorted(stock)])
    conn.commit()
    return {"pegged": len(pegged), "stock_tokens": len(stock)}


def update_crypto(settings: Settings, full: bool = False, http: Http | None = None, now: datetime | None = None,
                  workers: int = 4) -> dict:
    """New daily bars for every USDT pair. A delisted pair is fetched once: its history is over.
    Safe to stop and run again."""
    http = http or Http(settings.world_user_agent, BINANCE_INTERVAL_S)
    now = now or datetime.now(timezone.utc)
    now_ms = int(now.timestamp() * 1000)
    stats: dict = {"market": "crypto", "fetched": 0, "failed": 0, "rows": 0, "aborted": False}
    pairs = crypto_pairs(json.loads(http.get(f"{BINANCE}/api/v3/exchangeInfo")))
    if len(pairs) < 100:
        raise RuntimeError(f"the pair list looks wrong ({len(pairs)} pairs): nothing was changed")
    stats["pairs"] = len(pairs)
    conn = connect(settings)
    try:
        last = dict(conn.execute("SELECT symbol, MAX(date) FROM bar WHERE market = 'crypto' GROUP BY symbol"))
        conn.executemany(
            """INSERT INTO asset (market, symbol, code, name, sector, status, updated_at) VALUES ('crypto', ?, ?, ?, NULL, ?, ?)
               ON CONFLICT (market, symbol) DO UPDATE SET status = excluded.status, name = excluded.name, updated_at = excluded.updated_at""",
            [(p["symbol"], p["symbol"], COIN_NAMES.get(p["base"], p["base"]), p["status"], _stamp()) for p in pairs])
        conn.commit()
        jobs = {}
        for p in pairs:
            have = None if full else last.get(p["symbol"])
            if have and p["status"] == "delisted":
                continue
            start = 0 if not have else int(datetime.combine(date.fromisoformat(have) - timedelta(days=2), datetime.min.time(),
                                                            tzinfo=timezone.utc).timestamp() * 1000)
            jobs[p["symbol"]] = (http, p["symbol"], start, now_ms)

        def store(sym: str, rows: list[tuple]) -> None:
            conn.executemany("INSERT OR REPLACE INTO bar (market, symbol, date, open, high, low, close, volume, value, trades, taker_value) "
                             "VALUES ('crypto',?,?,?,?,?,?,?,?,?,?)", [(sym, *r) for r in rows])
            stats["rows"] += len(rows)

        _collect(conn, "crypto", jobs, _klines, store, workers, stats)
        _mark_dates(conn, "crypto")
        stats |= classify_crypto(conn)
        stats["last_bar"] = conn.execute("SELECT MAX(date) FROM bar WHERE market = 'crypto'").fetchone()[0]
    finally:
        conn.close()
    log.info("world crypto: %s", stats)
    return stats


def parse_bitstamp(payload: dict, before: str) -> list[tuple]:
    """Daily bars of a Bitstamp OHLC answer dated before ``before``: (date, open, high, low, close, volume, value)."""
    out = []
    for r in (payload.get("data") or {}).get("ohlc") or []:
        day = utc_day(r["timestamp"])
        close, volume = float(r["close"]), float(r["volume"])
        if day < before and close > 0:
            out.append((day, float(r["open"]), float(r["high"]), float(r["low"]), close, volume, volume * close))
    return out


def update_prehistory(settings: Settings, http: Http | None = None) -> dict:
    """A coin's days before its first bar on Binance, from the older exchange in ``PREHISTORY``.

    These bars are in US dollars and from another venue; they carry no trade count and no taker
    value, which is also how they can be told apart (``trades IS NULL``). Asked once: when the
    store already begins near the older exchange's first day, nothing is requested.
    Returns the symbols that got older bars, for the serving table to be rewritten for them."""
    http = http or Http(settings.world_user_agent, PREHISTORY_INTERVAL_S)
    stats: dict = {"added": 0, "rewritten": []}
    conn = connect(settings)
    try:
        for sym, (pair, first) in PREHISTORY.items():
            listed = conn.execute("SELECT MIN(date) FROM bar WHERE market = 'crypto' AND symbol = ? AND trades IS NOT NULL", (sym,)).fetchone()[0]
            have = conn.execute("SELECT MIN(date) FROM bar WHERE market = 'crypto' AND symbol = ?", (sym,)).fetchone()[0]
            if not listed or have <= (first + timedelta(days=30)).isoformat():
                continue
            start = int(datetime.combine(first, datetime.min.time(), tzinfo=timezone.utc).timestamp())
            end = int(datetime.combine(date.fromisoformat(listed), datetime.min.time(), tzinfo=timezone.utc).timestamp())
            added = 0
            while start < end:
                payload = json.loads(http.get(f"{BITSTAMP}{pair}/?step=86400&limit=1000&start={start}"))
                stamps = [int(r["timestamp"]) for r in (payload.get("data") or {}).get("ohlc") or []]
                rows = parse_bitstamp(payload, listed)
                conn.executemany("INSERT OR IGNORE INTO bar (market, symbol, date, open, high, low, close, volume, value) "
                                 "VALUES ('crypto',?,?,?,?,?,?,?,?)", [(sym, *r) for r in rows])
                conn.commit()
                added += len(rows)
                if not stamps or max(stamps) < start:
                    break
                start = max(stamps) + 86400
            if added:
                stats["added"] += added
                stats["rewritten"].append(sym)
        if stats["added"]:
            _mark_dates(conn, "crypto")
    finally:
        conn.close()
    log.info("world prehistory: %s", stats)
    return stats


# --------------------------------------------------------------------------- US (S&P 500 members, Yahoo bars)
def _cells(block: str) -> list[str]:
    """The cells of one wikitext table row. Cells are separated by line starts and by "||"; a pipe
    inside a template or a link ({{NyseSymbol|MMM}}, [[A|B]]) is part of the cell."""
    kept: list[str] = []

    def keep(m: re.Match) -> str:
        kept.append(m.group(0))
        return f"\x00{len(kept) - 1}\x00"

    text = re.sub(r"\{\{[^{}]*\}\}|\[\[[^\[\]]*\]\]", keep, block)
    cells = []
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("|") or line[:2] in ("|-", "|}", "|+"):
            continue
        for cell in line.lstrip("|").split("||"):
            cells.append(re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], cell).strip())
    return cells


def _plain(cell: str) -> str:
    cell = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", "", cell, flags=re.S)
    cell = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", r"\1", cell)
    return re.sub(r"\{\{[^{}]*\}\}", "", cell).strip()


def parse_members(wikitext: str) -> list[dict]:
    """Wikipedia's S&P 500 table -> ticker, company, sector and the day it joined the index."""
    out = []
    for block in wikitext.split("\n|-")[1:]:
        cells = _cells(block)
        if len(cells) < 4:
            continue
        m = re.search(r"\{\{[^|{}]+\|\s*([A-Za-z0-9.\-]+)\s*(?:\|[^{}]*)?\}\}", cells[0]) or re.search(r"\b([A-Z][A-Z0-9.\-]{0,6})\b", _plain(cells[0]))
        if not m:
            continue
        ticker = m.group(1).upper()
        added = re.search(r"\d{4}-\d{2}-\d{2}", cells[5]) if len(cells) > 5 else None
        out.append({"ticker": ticker, "symbol": ticker.replace(".", "").replace("-", ""), "code": ticker.replace(".", "-"),
                    "name": _plain(cells[1]), "sector": _plain(cells[2]), "added": added.group(0) if added else None})
    return out


def parse_chart(payload: dict, now: datetime, settle_s: int = 0, open_session: bool = False) -> tuple[list[tuple], list[str]]:
    """A Yahoo chart reply -> ``(date, open, high, low, close, volume, dividend)`` rows and the
    dates of the splits in the window. The session that is still open is left out: its bar is not
    a day's bar yet. ``settle_s`` keeps a session open that long after its end (Borsa İstanbul's
    closing auction prints ten minutes after the continuous session, and the source is a quarter
    of an hour behind); ``open_session`` asks for the unfinished bar too (a rate as of now)."""
    res = ((payload.get("chart") or {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        return [], []
    meta = res.get("meta") or {}
    offset = int(meta.get("gmtoffset") or 0)
    zone = _zone(meta.get("exchangeTimezoneName"))

    def day(ts) -> str:
        # the exchange's own calendar day. Its offset today is only right for the half of the year
        # with today's clock: a future's or a currency's bar is stamped at local midnight, and with
        # the winter offset every summer bar would land on the evening before.
        if zone is not None:
            return (EPOCH + timedelta(seconds=int(ts))).astimezone(zone).date().isoformat()
        return utc_day(int(ts) + offset)

    events = res.get("events") or {}
    dividends = {day(v["date"]): float(v["amount"]) for v in (events.get("dividends") or {}).values()}
    splits = sorted(day(v["date"]) for v in (events.get("splits") or {}).values())
    regular = ((meta.get("currentTradingPeriod") or {}).get("regular")) or {}
    open_now = (not open_session and bool(regular)
                and int(regular.get("start", 0)) <= now.timestamp() < int(regular.get("end", 0)) + settle_s)
    today = day(regular["start"]) if regular.get("start") else None
    q = res["indicators"]["quote"][0]
    rows = []
    for i, ts in enumerate(res["timestamp"]):
        close = q["close"][i]
        if close is None:
            continue
        d = day(ts)
        if open_now and d == today:
            continue
        rows.append((d, q["open"][i], q["high"][i], q["low"][i], float(close), q["volume"][i], dividends.get(d)))
    return rows, splits


def _yahoo(http: Http, code: str, start: date, now: datetime, have: str | None) -> tuple[list[tuple], bool]:
    """One ticker's bars from ``start``. If a split has happened since the last stored bar, every
    price before it is in the old share count: the whole history is taken again (second value)."""
    def ask(first: date) -> tuple[list[tuple], list[str]]:
        p1 = int(datetime.combine(first, datetime.min.time(), tzinfo=timezone.utc).timestamp())
        p2 = int((now + timedelta(days=1)).timestamp())
        url = f"{YAHOO}{urllib.parse.quote(code, safe='')}?interval=1d&period1={p1}&period2={p2}&events=div%2Csplits"
        return parse_chart(json.loads(http.get(url)), now)

    rows, splits = ask(start)
    if have and any(s > have for s in splits):
        return ask(US_FROM)[0], True
    return rows, start <= US_FROM


def update_us(settings: Settings, full: bool = False, http: Http | None = None, now: datetime | None = None,
              workers: int = 2) -> dict:
    """The index's members today and their new daily bars. Returns the symbols whose whole history
    was rewritten (a split), so the serving table can be rewritten for them too."""
    http = http or Http(settings.world_user_agent, YAHOO_INTERVAL_S)
    now = now or datetime.now(timezone.utc)
    stats: dict = {"market": "us", "fetched": 0, "failed": 0, "rows": 0, "aborted": False, "rewritten": []}
    members = parse_members(json.loads(http.get(WIKI))["parse"]["wikitext"]["*"])
    if len(members) < 400:
        raise RuntimeError(f"the member list looks wrong ({len(members)} rows): nothing was changed")
    stats["members"] = len(members)
    conn = connect(settings)
    try:
        last = dict(conn.execute("SELECT symbol, MAX(date) FROM bar WHERE market = 'us' GROUP BY symbol"))
        stamp = _stamp()
        conn.execute("UPDATE asset SET status = 'former', updated_at = ? WHERE market = 'us' AND status = 'member'", (stamp,))
        rows = [(m["symbol"], m["code"], m["name"], m["sector"], "member", stamp) for m in members]
        rows += [(sym, code, name, None, "index", stamp) for sym, (code, name) in US_INDEX.items()]
        conn.executemany(
            """INSERT INTO asset (market, symbol, code, name, sector, status, updated_at) VALUES ('us', ?, ?, ?, ?, ?, ?)
               ON CONFLICT (market, symbol) DO UPDATE SET code = excluded.code, name = excluded.name, sector = excluded.sector,
                                                          status = excluded.status, updated_at = excluded.updated_at""", rows)
        conn.commit()
        jobs = {}
        for sym, code, *_ in rows:
            have = None if full else last.get(sym)
            start = US_FROM if not have else date.fromisoformat(have) - timedelta(days=10)
            jobs[sym] = (http, code, start, now, have)

        def store(sym: str, answer: tuple[list[tuple], bool]) -> None:
            bars, whole = answer
            if whole and bars:
                conn.execute("DELETE FROM bar WHERE market = 'us' AND symbol = ?", (sym,))
                if last.get(sym):
                    stats["rewritten"].append(sym)
            conn.executemany("INSERT OR REPLACE INTO bar (market, symbol, date, open, high, low, close, volume, value, dividend) "
                             "VALUES ('us',?,?,?,?,?,?,?,?,?)",
                             [(sym, d, o, h, lo, c, v, (v or 0) * c, div) for d, o, h, lo, c, v, div in bars])
            stats["rows"] += len(bars)

        _collect(conn, "us", jobs, _yahoo, store, workers, stats)
        _mark_dates(conn, "us")
        stats["last_bar"] = conn.execute("SELECT MAX(date) FROM bar WHERE market = 'us'").fetchone()[0]
    finally:
        conn.close()
    log.info("world us: %s", {k: v for k, v in stats.items() if k != "rewritten"} | {"rewritten": len(stats["rewritten"])})
    return stats


# --------------------------------------------------------------------------- reading the store
def assets(settings: Settings, market: str) -> pd.DataFrame:
    with connect(settings, readonly=True) as conn:
        return pd.read_sql_query("SELECT symbol, code, name, sector, status, first_date, last_date FROM asset WHERE market = ? ORDER BY symbol",
                                 conn, params=[market])


def bars(settings: Settings, market: str, start: date | None = None, symbols: list[str] | None = None) -> pd.DataFrame:
    sql = "SELECT symbol, date, open, high, low, close, volume, value, trades, taker_value, dividend FROM bar WHERE market = ?"
    params: list = [market]
    if start:
        sql += " AND date >= ?"
        params.append(start.isoformat())
    with connect(settings, readonly=True) as conn:
        if symbols is not None:
            conn.execute("CREATE TEMP TABLE pick (symbol TEXT PRIMARY KEY)")
            conn.executemany("INSERT OR IGNORE INTO pick VALUES (?)", [(s,) for s in symbols])
            sql += " AND symbol IN (SELECT symbol FROM pick)"
        df = pd.read_sql_query(sql, conn, params=params)
    df["date"] = pd.to_datetime(df["date"])
    return df


def wide(settings: Settings, market: str, start: date | None = None) -> dict:
    """Days x symbols frames in the shape of ``alpha.load_wide`` (close, high, low and the traded
    value under its usual name ``volume_try``, here in USD), the benchmark as ``index`` (Bitcoin /
    the S&P 500), and what only this market has: ``dividend`` (us), ``taker`` and ``trades`` (crypto)."""
    df = bars(settings, market, start)
    info = assets(settings, market)
    index_symbols = set(info.loc[info["status"].isin(["index", "pegged", "stock"]), "symbol"])       # not assets to rank
    bench = "BTCUSDT" if market == "crypto" else next(iter(US_INDEX))
    index = df[df["symbol"] == bench].set_index("date")["close"].astype("float64")
    df = df[~df["symbol"].isin(index_symbols)]
    out: dict = {}
    names = {"close": "close", "high": "high", "low": "low", "value": "volume_try"}
    names |= {"taker_value": "taker", "trades": "trades"} if market == "crypto" else {"dividend": "dividend"}
    for col, name in names.items():
        out[name] = df.pivot(index="date", columns="symbol", values=col).sort_index().astype("float64" if col == "close" else "float32")
    days = out["close"].index
    out["index"] = index.reindex(days).ffill()
    out["usd"] = pd.Series(1.0, index=days)
    out["status"] = dict(zip(info["symbol"], info["status"]))
    return out


SPECIAL = 0.15       # a distribution above this share of the price is a spin-off or a special dividend
ADDS_UP = 0.10       # ... and price and distribution together should then land within this of yesterday's close


def returns(wide: dict, market: str) -> dict:
    """Daily returns and the price index built from them, in the shape of ``alpha.adjust``
    (``r``, ``p``, ``hi``, ``lo`` and the masks, which are empty here: neither market has a daily
    price limit).

    us      the dividend is part of the day's return. Yahoo gives a spin-off as a distribution on
            its ex-date; where the price and the distribution do not add up (a handful of days in
            26 years, the price history already adjusted for it) the day's return is taken as zero.
    crypto  a bar that follows a break in trading starts a new series: its move is not a return.
            Every token swap or redenomination in the data (1 new for 100 or 1000 old) comes after
            days without trading, while a real collapse (LUNA, May 2022) trades every day.
    """
    close = wide["close"]
    empty = pd.DataFrame(False, index=close.index, columns=close.columns)
    odd = empty
    if market == "us":
        px = close.ffill(limit=10)                               # a short halt: flat, then the full move
        div = wide["dividend"].reindex_like(close).fillna(0.0).astype("float64")
        r = (px + div) / px.shift(1) - 1
        odd = (div / px.shift(1) > SPECIAL) & (r.abs() > ADDS_UP)
        r = r.mask(odd, 0.0)
        there = px.notna()
    else:
        r = close / close.shift(1) - 1
        there = close.notna()
    p = (1.0 + r.fillna(0.0)).cumprod().where(there)
    return {"r": r.astype("float32"), "p": p.astype("float64"), "jump": odd, "lim_up": empty, "lim_dn": empty,
            "hi": (wide["high"] / close).astype("float64"), "lo": (wide["low"] / close).astype("float64")}


def flow_features(wide: dict) -> dict[str, pd.DataFrame]:
    """What a crypto bar says beyond its price (known at the close of each day):

    taker_20, taker_5   share of the traded value in which the buyer crossed the spread, over the
                        last 20 / 5 bars (above a half: buyers were the impatient side)
    trade_size          the average trade (value / number of trades) of the last 20 bars against
                        that of the last 120, in logs (larger trades than usual)"""
    value, taker, trades = (wide[k].astype("float64") for k in ("volume_try", "taker", "trades"))
    out = {}
    for n in (20, 5):
        out[f"taker_{n}"] = taker.rolling(n, min_periods=n).sum() / value.rolling(n, min_periods=n).sum().replace(0, np.nan)
    size = lambda n: value.rolling(n, min_periods=n // 2).sum() / trades.rolling(n, min_periods=n // 2).sum().replace(0, np.nan)  # noqa: E731
    out["trade_size"] = np.log(size(20) / size(120))
    return {k: v.replace([np.inf, -np.inf], np.nan).astype("float32") for k, v in out.items()}


def dividend_yield(wide: dict) -> pd.DataFrame:
    """Cash dividends of the last 250 sessions over the price (us). Distributions above ``SPECIAL``
    of the price - spin-offs, one-off payments - are not counted: they say nothing about the yield."""
    close = wide["close"].ffill(limit=10)
    div = wide["dividend"].reindex_like(close).fillna(0.0).astype("float64")
    div = div.where(div / close.shift(1) <= SPECIAL, 0.0)
    return (div.rolling(250, min_periods=200).sum() / close).where(close.notna()).astype("float32")


def status(settings: Settings) -> dict:
    if not db_path(settings).exists():
        return {"exists": False}
    out: dict = {"exists": True, "size_mb": round(db_path(settings).stat().st_size / 1e6, 1)}
    with connect(settings, readonly=True) as conn:
        for market in MARKETS:
            n, syms, d0, d1 = conn.execute("SELECT COUNT(*), COUNT(DISTINCT symbol), MIN(date), MAX(date) FROM bar WHERE market = ?", (market,)).fetchone()
            by = dict(conn.execute("SELECT status, COUNT(*) FROM asset WHERE market = ? GROUP BY status", (market,)))
            out[market] = {"rows": n, "symbols": syms, "from": d0, "to": d1, "assets": by}
    return out


# --------------------------------------------------------------------------- serving DB
PRICE_TYPE = "decimal(28,12)"    # a coin can cost a millionth of a dollar: four decimals are not enough


SOURCE_INDEX = "idx_market_source_date"


def ensure_serving_schema(conn) -> bool:
    """Bring an existing ``market_daily`` to what three markets need, once: price columns wide
    enough for a coin (they were DECIMAL(18,4); values are unchanged), and an index on
    (source, trade_date), so a market's newest day and its rows of a day are found without
    reading the other markets' rows. Returns whether anything was changed."""
    changed = False
    with conn.cursor() as cur:
        cur.execute("SHOW COLUMNS FROM market_daily LIKE 'close'")
        row = cur.fetchone()
        if row and str(row[1]).lower() != PRICE_TYPE:
            log.info("widening the price columns of market_daily to %s (one table rebuild)", PRICE_TYPE)
            cur.execute(f"ALTER TABLE market_daily MODIFY open {PRICE_TYPE} NULL, MODIFY high {PRICE_TYPE} NULL, "
                        f"MODIFY low {PRICE_TYPE} NULL, MODIFY close {PRICE_TYPE} NOT NULL")
            changed = True
        cur.execute("SHOW INDEX FROM market_daily WHERE Key_name = %s", (SOURCE_INDEX,))
        if row and not cur.fetchone():
            log.info("adding the (source, trade_date) index to market_daily")
            cur.execute(f"ALTER TABLE market_daily ADD INDEX {SOURCE_INDEX} (source, trade_date)")
            changed = True
    return changed


def serving_symbols(settings: Settings, market: str, keep: set[str] | None = None) -> list[str]:
    """What the app shows: every index member (and the index), or the most traded listed pairs
    by the median traded value of their last 30 days, plus anything in ``keep`` (held in a paper portfolio)."""
    info = assets(settings, market)
    if market == "us":
        return sorted(info.loc[info["status"].isin(["member", "index"]) & info["last_date"].notna(), "symbol"])
    with connect(settings, readonly=True) as conn:
        newest = conn.execute("SELECT MAX(date) FROM bar WHERE market = 'crypto'").fetchone()[0]
        if not newest:
            return []
        since = (date.fromisoformat(newest) - timedelta(days=29)).isoformat()
        recent = pd.read_sql_query("SELECT symbol, date, value FROM bar WHERE market = 'crypto' AND date >= ?", conn, params=[since])
    listed = set(info.loc[info["status"] == "listed", "symbol"])
    alive = set(recent.loc[recent["date"] >= (date.fromisoformat(newest) - timedelta(days=2)).isoformat(), "symbol"])
    med = recent[recent["symbol"].isin(listed & alive)].groupby("symbol")["value"].median().sort_values(ascending=False)
    return sorted(set(med.index[:SERVING_CRYPTO]) | ((keep or set()) & set(info["symbol"])))


def serving_frame(settings: Settings, market: str, symbols: list[str], usd_try: pd.Series | None = None) -> pd.DataFrame:
    """The rows of ``market_daily`` for these symbols: bars, the indicators every chart uses, and
    USD/TRY on the day (for the TL view). Prices and ``volume_try`` are in USD."""
    from .market import MARKET_COLUMNS, compute_indicators

    start = SERVING_US_FROM - timedelta(days=420) if market == "us" else None       # warm-up for the 200-day average
    df = bars(settings, market, start, symbols)
    if df.empty:
        return pd.DataFrame(columns=MARKET_COLUMNS)
    df = df.rename(columns={"date": "trade_date", "value": "volume_try"})
    df = compute_indicators(df[["symbol", "trade_date", "open", "high", "low", "close", "volume_try"]])
    if market == "us":
        df = df[df["trade_date"] >= pd.Timestamp(SERVING_US_FROM)]
    index_symbols = set(US_INDEX) if market == "us" else set()
    df.loc[df["symbol"].isin(index_symbols), "volume_try"] = 0.0
    if usd_try is not None and len(usd_try):
        fx = usd_try.sort_index()
        days = pd.DatetimeIndex(sorted(df["trade_date"].unique()))
        df["usd_try"] = df["trade_date"].map(fx.reindex(fx.index.union(days)).ffill().reindex(days))
    else:
        df["usd_try"] = np.nan
    df["market_cap_try"] = np.nan
    df["bist100"] = np.nan
    df["open_is_estimated"] = False
    df["source"] = np.where(df["symbol"].isin(index_symbols), "instrument", market)
    df["trade_date"] = df["trade_date"].dt.date
    return df.replace([np.inf, -np.inf], np.nan)[MARKET_COLUMNS].reset_index(drop=True)


def serving_sources(conn) -> list[str]:
    """The values ``source`` takes in ``market_daily``, one index lookup each (the way
    backend/src/Markets.php does it: "SELECT DISTINCT source" reads four million index entries)."""
    out: list[str] = []
    with conn.cursor() as cur:
        cur.execute("SELECT source FROM market_daily ORDER BY source LIMIT 1")
        row = cur.fetchone()
        while row and len(out) < 200:
            out.append(str(row[0]))
            cur.execute("SELECT source FROM market_daily WHERE source > %s ORDER BY source LIMIT 1", (out[-1],))
            row = cur.fetchone()
    return out


def bist_sources(conn) -> list[str]:
    """The sources whose rows are Borsa İstanbul stocks (Markets::BIST_ROWS): every one that is not another market's."""
    return [s for s in serving_sources(conn) if s not in ("instrument", *MARKETS)]


def _bist_symbols(settings: Settings, conn=None) -> set[str]:
    """Codes already taken in the serving table by Borsa İstanbul stocks and instruments: from the
    history files of this machine or, where they are not (a host that only keeps the two markets
    up to date), from the serving database itself (``conn``: every symbol a BIST source ever had,
    read from the (source, trade_date) index; a few seconds once a run)."""
    from . import market
    from .instruments import INSTRUMENTS

    taken = set(INSTRUMENTS)
    try:
        taken |= market.list_symbols(settings) or set()
        local = True
    except sqlite3.Error:                      # no history file here
        local = False
    upd = Path(settings.market_updates_path)
    if upd.exists():
        with sqlite3.connect(f"file:{upd}?mode=ro", uri=True) as db:
            try:
                taken |= {r[0] for r in db.execute("SELECT DISTINCT symbol FROM model_data")}
            except sqlite3.Error:
                pass
    if not local:
        if conn is None:
            raise RuntimeError("the BIST history file is not on this machine and no serving database was given: "
                               "the codes Borsa İstanbul already uses cannot be told")
        with conn.cursor() as cur:
            for source in bist_sources(conn):
                cur.execute("SELECT DISTINCT symbol FROM market_daily WHERE source = %s", (source,))
                taken |= {r[0] for r in cur.fetchall()}
    return taken


def load_serving_db(settings: Settings, markets: tuple[str, ...] = MARKETS, rewrite: set[str] | None = None,
                    full: bool = False, conn=None, prune: bool = True) -> dict:
    """Bring ``market_daily`` up to date for the two markets: new days for the symbols it has,
    the whole history for a new symbol or one whose history was rewritten (a split).

    ``conn``: an open connection to write through (committed here after each market; the caller
    closes it); without one the serving database of the settings is opened. ``prune`` false = add
    and correct only, for a machine that is not the only writer of that database (``finsent
    daily-prices``): a pair that left the most traded ones keeps its rows and goes on getting its
    days, and a rewritten history is written over the old one instead of replacing it. Each
    market's ``new_rows`` counts the rows of days the database did not have (0 = nothing a visitor
    could see changed)."""
    from . import mysql_sink

    if not db_path(settings).exists():
        return {"skipped": "no local store"}
    if conn is None:
        with mysql_sink.connect(settings) as own:
            return load_serving_db(settings, markets, rewrite, full, own, prune)
    out: dict = {}
    taken = _bist_symbols(settings, conn)
    out["widened"] = ensure_serving_schema(conn)
    with conn.cursor() as cur:
        cur.execute("SELECT trade_date, close FROM market_daily WHERE symbol = 'USDTRY' ORDER BY trade_date")
        fx = pd.Series({pd.Timestamp(d): float(c) for d, c in cur.fetchall()}, dtype="float64")
        cur.execute("SHOW TABLES LIKE 'paper_trades'")
        held = set()
        if cur.fetchone():
            cur.execute("SELECT DISTINCT symbol FROM paper_trades")
            held = {r[0] for r in cur.fetchall()}
    for market in markets:
        with conn.cursor() as cur:
            # what the database shows of this market now and each symbol's newest day: recent days of
            # the (source, trade_date) index, not every row the market ever had
            cur.execute("SELECT symbol, MAX(trade_date) FROM market_daily WHERE source = %s AND trade_date >= %s GROUP BY symbol",
                        (market, date.today() - timedelta(days=30)))
            have = dict(cur.fetchall())
        shown = set(have)
        wanted = serving_symbols(settings, market, held | (set() if prune else shown))
        symbols = [s for s in wanted if s not in taken]
        clash = sorted(set(wanted) & taken)
        frame = serving_frame(settings, market, symbols, fx)
        with conn.cursor() as cur:
            for sym in symbols:                # not seen lately (new, long quiet, or the index: an instrument row): asked one by one
                if sym not in have:
                    cur.execute("SELECT MAX(trade_date) FROM market_daily WHERE symbol = %s AND source IN (%s, 'instrument')", (sym, market))
                    newest = cur.fetchone()[0]
                    if newest is not None:
                        have[sym] = newest
        if not full:
            cut = frame["symbol"].map(lambda s: (have[s] - timedelta(days=3)) if s in have and s not in (rewrite or set()) else date.min)
            frame = frame[frame["trade_date"] >= cut]
        new_rows = int((frame["trade_date"] > frame["symbol"].map(lambda s: have.get(s, date.min))).sum()) if len(frame) else 0
        stale: list[str] = []
        if prune:
            with conn.cursor() as cur:
                for sym in sorted((rewrite or set()) & set(symbols)):
                    cur.execute("DELETE FROM market_daily WHERE symbol = %s AND source IN (%s, 'instrument')", (sym, market))
                # a pair that left the most traded ones is not shown any more (unless a paper portfolio holds it)
                stale = sorted(shown - set(symbols))
                for sym in stale:
                    cur.execute("DELETE FROM market_daily WHERE symbol = %s AND source = %s", (sym, market))
        n = mysql_sink.upsert(conn, "market_daily", frame, mysql_sink.MARKET_COLS, batch=5000)
        info = assets(settings, market)
        titles = info[info["symbol"].isin(symbols)][["symbol", "name"]].rename(columns={"name": "title"})
        mysql_sink.upsert(conn, "companies", titles, ["symbol", "title"])
        conn.commit()
        out[market] = {"symbols": len(symbols), "rows": n, "new_rows": new_rows, "removed": len(stale), "name_clash": clash,
                       "last_bar": str(frame["trade_date"].max()) if len(frame) else None}
    log.info("world serving: %s", out)
    return out


def run(settings: Settings | None = None, markets: tuple[str, ...] = MARKETS, full: bool = False, serving: bool = True) -> dict:
    """DAG / CLI entry point: new bars for both markets, then the serving tables. One market failing
    does not stop the other."""
    settings = settings or get_settings()
    out: dict = {}
    rewritten: set[str] = set()
    for market, update in (("crypto", update_crypto), ("us", update_us)):
        if market not in markets:
            continue
        try:
            res = update(settings, full=full)
            rewritten |= set(res.pop("rewritten", []))
            out[market] = res
        except Exception as exc:  # noqa: BLE001 - the other market still gets its bars
            log.warning("world %s update failed: %s", market, exc)
            out[market] = {"error": str(exc)[:200]}
    if "crypto" in markets:
        try:
            older = update_prehistory(settings)             # a no-op once the older days are in
            rewritten |= set(older.pop("rewritten", []))
            if older["added"]:
                out["prehistory"] = older
        except Exception as exc:  # noqa: BLE001 - older days are an extra; the update itself stands
            log.warning("world prehistory failed: %s", exc)
            out["prehistory"] = {"error": str(exc)[:200]}
    if serving:
        try:
            out["serving"] = load_serving_db(settings, markets, rewrite=rewritten, full=full)
        except Exception as exc:  # noqa: BLE001 - the local store is the source of truth; serving can be reloaded
            log.warning("world serving load failed: %s", exc)
            out["serving_error"] = str(exc)[:200]
    return out
