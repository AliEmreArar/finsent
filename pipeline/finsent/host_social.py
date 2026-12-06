"""What X says, on the always-on host: which Borsa İstanbul stocks are talked about most, and a
detailed read of the first few.

    finsent host x-now                 # 12:45 on weekdays: the list only (one Grok call)
    finsent host evening               # its X step: the list again, then the detailed reads
    finsent social-list [--evening] [--dry-run] [--force]      # the same two by hand

The old rule read ten stocks a day picked by KAP counts and a week's turnover; it never looked at
X or at the day itself, and the stock everybody talked about could be missing. Now:

1. A free candidate pool from our own data (``pool``): the last session's highest turnover, its
   large moves (while a session runs: the delayed quotes' moves), and the strongly scored KAP
   disclosures of the window. No model, no outside request.
2. ONE discovery call (``sentiment.grok.GrokAnalyzer.discussed``) seeded with the pool: Grok
   searches X and ranks what is talked about, with a rough post count, the mood, a one-line
   reason and one or two posts each. X search returns samples of up to ten posts a query and no
   counts, so the order is an impression; the pool keeps the call cheap and on the day's stocks.
3. Every code is checked against the stocks that trade on Borsa İstanbul (``validate``): an
   unknown code, another market's ticker or a repeat is dropped and counted. Grok's company name
   is never shown; the page takes the title from ``companies``.
4. The list goes to ``social_trending`` under (day, slot): a rerun replaces its own rows. When
   the call fails, is refused by the day's budget or returns fewer than ``MIN_VALID`` stocks,
   the pool's own order is stored instead, marked ``source = 'pool'`` (the page says so), unless
   the slot already holds a list from X: a failed second try never replaces a good one.
5. The evening run then reads the first FINSENT_SOCIAL_TOP_N stocks in detail (the per-stock
   search the stock page shows), skipping any that was read in the last ``READ_AGAIN_HOURS``.
   FINSENT_SOCIAL_SYMBOLS names the stocks to read instead of the list's.

Money: the API bills every post a search fetches ($0.005; ``max_tool_calls`` does not bound it),
so each prompt names a search budget and ``social_spend`` adds up what the API reported, per day
and writer. FINSENT_SOCIAL_DAILY_USD (default 3) is the ceiling for the day, shared with the
page's "Şimdi ara" (backend/src/SocialBudget.php): a call is made only when what was spent plus
the call's reserve stays under it.

Writes: the list is one transaction opened after the call (REPLACE by primary key, then the
slot's ranks beyond the new list are deleted); each detailed read is written when it arrives, so
a paid read is not lost to a later failure. No kept answer reads these tables (their addresses
are never kept), so nothing here asks for a data version.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, timedelta

from . import mysql_sink
from .config import Settings

log = logging.getLogger(__name__)

TABLE = "social_trending"
LEDGER = "social_spend"
SLOTS = ("noon", "evening")
POOL_TURNOVER = 12                # the session's most traded
POOL_MOVERS = 8                   # moves of at least MOVE_PCT with at least MOVE_MIN_TRY traded
POOL_NEWS = 8                     # a non-neutral disclosure of at least NEWS_SCORE, within the NEWS_RANK most traded
MOVE_PCT = 7.0
MOVE_MIN_TRY = 100e6
NEWS_SCORE = 0.6
NEWS_RANK = 150
MIN_VALID = 3                     # fewer valid stocks than this from X: the pool's order is shown instead
DISCOVER_SEARCHES = 10            # the budget the discovery prompt names: 10 searches of 10 posts
POST_USD = 0.005                  # what the API reports for one fetched post
DISCOVER_RESERVE = DISCOVER_SEARCHES * 10 * POST_USD      # set aside before the call is made
READ_AGAIN_HOURS = 20             # a stock read this recently is not read again
WINDOW_BACK = 4                   # a look on a day without a session reaches back to the last one, this many days at most
STOP_AFTER = 2                    # reads that failed one after the other: the rest is left (the API is down, or the key)
X_LINK = re.compile(r"^https://(?:x|twitter)\.com/[A-Za-z0-9_]+/status/\d+")
MONTHS = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
WEEKDAYS = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
DDL = {
    TABLE: f"""CREATE TABLE IF NOT EXISTS {TABLE} (
    as_of         DATE         NOT NULL,
    slot          VARCHAR(8)   NOT NULL,
    rank_no       TINYINT      NOT NULL,
    symbol        VARCHAR(12)  NOT NULL,
    posts         INT          NULL,
    volume        VARCHAR(8)   NULL,
    mood          VARCHAR(8)   NULL,
    reason        TEXT         NULL,
    links         JSON         NULL,
    source        VARCHAR(8)   NOT NULL,
    window_start  DATE         NOT NULL,
    window_end    DATE         NOT NULL,
    model         VARCHAR(64)  NULL,
    posts_fetched INT          NULL,
    cost_usd      DOUBLE       NULL,
    note          VARCHAR(500) NULL,
    fetched_at    DATETIME     NOT NULL,
    PRIMARY KEY (as_of, slot, rank_no),
    KEY idx_trending_symbol (symbol, as_of)
) ENGINE=InnoDB""",
    LEDGER: f"""CREATE TABLE IF NOT EXISTS {LEDGER} (
    day    DATE        NOT NULL,
    who    VARCHAR(8)  NOT NULL,
    kind   VARCHAR(16) NOT NULL,
    calls  INT         NOT NULL DEFAULT 0,
    usd    DOUBLE      NOT NULL DEFAULT 0,
    PRIMARY KEY (day, who, kind)
) ENGINE=InnoDB""",
}                                 # the same statements as backend/sql/schema.sql and backend/src/SocialBudget.php


# --------------------------------------------------------------------------- pure pieces (tested)
def normalize(code) -> str:
    """A stock code as the tables write it: '$thyao', '#THYAO', 'THYAO.IS', 'İSCTR' -> 'THYAO', 'ISCTR'."""
    text = str(code or "").strip().lstrip("$#").replace("İ", "I").replace("ı", "I").upper()
    return re.sub(r"\.(IS|E)$", "", text)


def tr_num(value: float, digits: int = 1) -> str:
    """A number as Turkish writes it: 8.3 -> '8,3', 10.0 -> '10'."""
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def tr_date(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year} {WEEKDAYS[day.weekday()]}"


def pool(bars: list[dict], news: dict[str, float] | None = None, live: dict[str, float] | None = None) -> list[dict]:
    """Our own candidates for "talked about", free, in the order they are shown when X is not asked.

    ``bars``: the last session's rows, {"symbol", "turnover" (TL), "pct" (the day's change, %)}.
    ``news``: symbol -> the strongest non-neutral disclosure score of the window (signed).
    ``live``: symbol -> the change so far today (%), while a session runs; it then decides who
    moved, and the last session's turnover says who is liquid enough to count.

    Three kinds: the POOL_TURNOVER most traded; up to POOL_MOVERS moves of at least MOVE_PCT with
    at least MOVE_MIN_TRY traded (the most traded first); up to POOL_NEWS stocks with a disclosure
    scored at least NEWS_SCORE either way, within the NEWS_RANK most traded. A stock is listed
    once, with every kind it qualified by (``why``). The order deals the kinds out in turn, three
    by turnover, then a mover, then one with news, so the first five are not five banks."""
    news, moved = news or {}, live if live is not None else None
    rows = sorted((b for b in bars if b.get("symbol") and (b.get("turnover") or 0) > 0), key=lambda b: -b["turnover"])
    rank = {b["symbol"]: i + 1 for i, b in enumerate(rows)}
    turnover = {b["symbol"]: float(b["turnover"]) for b in rows}

    def change(symbol: str, bar: dict) -> float | None:
        value = moved.get(symbol) if moved is not None else bar.get("pct")
        return None if value is None or value != value else float(value)

    pct = {b["symbol"]: change(b["symbol"], b) for b in rows}
    kinds = {
        "turnover": [b["symbol"] for b in rows[:POOL_TURNOVER]],
        "move": [s for s in rank if pct[s] is not None and abs(pct[s]) >= MOVE_PCT and turnover[s] >= MOVE_MIN_TRY][:POOL_MOVERS],
        "news": [s for s in rank if abs(news.get(s) or 0) >= NEWS_SCORE and rank[s] <= NEWS_RANK][:POOL_NEWS],
    }
    why: dict[str, list[str]] = {}
    for kind, symbols in kinds.items():
        for s in symbols:
            why.setdefault(s, []).append(kind)
    order: list[str] = []
    queues = {k: list(v) for k, v in kinds.items()}
    while any(queues.values()):
        for kind, take in (("turnover", 3), ("move", 1), ("news", 1)):
            taken = 0
            while queues[kind] and taken < take:
                s = queues[kind].pop(0)
                if s not in order:
                    order.append(s)
                    taken += 1
    return [{"symbol": s, "why": why[s], "turnover": turnover[s], "turnover_rank": rank[s], "pct": pct[s],
             "score": news.get(s), "live": moved is not None} for s in order]


def pool_reason(row: dict) -> str:
    """Why a pool stock is in the list, as one Turkish sentence from our own numbers (no opinion, no advice)."""
    parts = []
    if "turnover" in row["why"]:
        bn = row["turnover"] / 1e9
        size = f"{tr_num(bn)} milyar TL" if bn >= 1 else f"{tr_num(row['turnover'] / 1e6, 0)} milyon TL"
        parts.append(f"son seansın en çok işlem gören {row['turnover_rank']}. hissesi ({size})")
    if "move" in row["why"] and row.get("pct") is not None:
        when = "gün içinde " if row.get("live") else "son seansta "
        parts.append(f"{when}%{tr_num(abs(row['pct']))} {'yükseldi' if row['pct'] > 0 else 'geriledi'}")
    if "news" in row["why"] and row.get("score"):
        parts.append(f"{'olumlu' if row['score'] > 0 else 'olumsuz'} bulunan bir KAP bildirimi var")
    text = "; ".join(parts)
    return text[:1].upper() + text[1:] + "." if text else ""


def hints(candidates: list[dict]) -> dict:
    """The pool as the discovery prompt reads it: codes by kind, moves with their size."""
    def moved(up: bool) -> list[str]:
        return [f"{c['symbol']} %{tr_num(abs(c['pct']))}" for c in candidates
                if "move" in c["why"] and c.get("pct") is not None and (c["pct"] > 0) == up]

    out = {"en_cok_islem_gorenler": [c["symbol"] for c in candidates if "turnover" in c["why"]],
           "en_cok_yukselenler": moved(True), "en_cok_dusenler": moved(False),
           "olumlu_ya_da_olumsuz_kap_bildirimi_olanlar": [c["symbol"] for c in candidates if "news" in c["why"]]}
    return {k: v for k, v in out.items() if v}


def validate(stocks, universe: set[str], limit: int) -> tuple[list[dict], dict]:
    """Grok's list, checked: codes normalised, kept in its order when they are stocks that trade
    on Borsa İstanbul (``universe``), each once, ``limit`` at most. Returns the rows as the table
    holds them and what was dropped: {"unknown": [codes], "repeated": n, "no_link": n}. Links are
    kept only when they are X status links (two at most); the name Grok saw is not kept at all."""
    rows, dropped = [], {"unknown": [], "repeated": 0, "no_link": 0}
    seen: set[str] = set()
    for item in stocks if isinstance(stocks, list) else []:
        if not isinstance(item, dict):
            continue
        symbol = normalize(item.get("symbol"))
        if symbol not in universe:
            dropped["unknown"].append(symbol[:12] or "?")
            continue
        if symbol in seen:
            dropped["repeated"] += 1
            continue
        seen.add(symbol)
        if len(rows) >= limit:
            continue
        urls = item.get("example_urls") if isinstance(item.get("example_urls"), list) else [item.get("example_url")]
        links = list(dict.fromkeys(u.strip() for u in urls if isinstance(u, str) and X_LINK.match(u.strip())))[:2]
        if not links:
            dropped["no_link"] += 1
        try:
            posts = max(0, min(int(item.get("posts_seen")), 100000))
        except (TypeError, ValueError):
            posts = None
        volume, mood = item.get("volume"), item.get("stance")
        rows.append({"symbol": symbol, "posts": posts, "volume": volume if volume in ("low", "medium", "high") else None,
                     "mood": mood if mood in ("bullish", "bearish", "mixed", "neutral") else None,
                     "reason": " ".join(str(item.get("reason") or "").split())[:600], "links": links})
    return rows, dropped


def pool_rows(candidates: list[dict], limit: int) -> list[dict]:
    """The pool as list rows: our own order and reason, no post count and no mood (nobody looked at X)."""
    return [{"symbol": c["symbol"], "posts": None, "volume": None, "mood": None, "reason": pool_reason(c), "links": []}
            for c in candidates[:limit]]


def window(today: date, last_session: date | None, in_session: bool, slot: str) -> tuple[date, date]:
    """The days X is searched for. An evening look on a session day: that day. A look while the
    session runs: yesterday too (what was published after the last close is what is talked about
    in the morning). A day without a session: from the last session on, WINDOW_BACK days at most."""
    if in_session:
        return (today, today) if slot == "evening" else (today - timedelta(days=1), today)
    start = last_session if last_session and last_session >= today - timedelta(days=WINDOW_BACK) else today - timedelta(days=WINDOW_BACK)
    return min(start, today), today


def asked(today: date, last_session: date | None, in_session: bool, slot: str) -> str:
    """The sentence of the prompt that names the day and where the session stands."""
    text = f"bugün {tr_date(today)}"
    if in_session:
        return text + ("; son seans bugün, kapandı" if slot == "evening" else "; seans sürüyor")
    return text + (f"; son seans {tr_date(last_session)}" if last_session else "")


def affordable(spent: float, reserve: float, cap: float) -> bool:
    """Whether a call that may cost ``reserve`` still fits under the day's ceiling."""
    return cap > 0 and spent + reserve <= cap + 1e-9


def to_read(rows: list[dict], source: str, top_n: int, fresh: set[str], explicit: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(the stocks to read in detail now, the ones left out because they were read lately).
    ``explicit`` (FINSENT_SOCIAL_SYMBOLS) names them outright. Otherwise the first ``top_n`` of
    the list; of a list from X only the ones X talks about (volume high or medium), so a quiet
    day costs less. Our own order has no such figure and is taken as it is."""
    if explicit:
        wanted = list(dict.fromkeys(explicit))
    else:
        wanted = [r["symbol"] for r in rows if source != "x" or r.get("volume") in ("high", "medium")][:max(0, top_n)]
    return [s for s in wanted if s not in fresh], [s for s in wanted if s in fresh]


# --------------------------------------------------------------------------- asking the stores and the serving database
def ensure_tables(conn) -> None:
    """Makes the two tables where a database does not have them yet (asked with a read first, as ``live.ensure_tables``)."""
    import pymysql

    for table, ddl in DDL.items():
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT 1 FROM `{table}` LIMIT 1")
                cur.fetchall()
        except pymysql.err.ProgrammingError as exc:
            if not exc.args or exc.args[0] != 1146:
                raise
            with conn.cursor() as cur:
                cur.execute(ddl)
    conn.commit()


def last_bars(settings: Settings, today: date) -> tuple[date | None, list[dict]]:
    """(the last whole session up to ``today`` in the local price stores, its rows as ``pool`` reads them).
    A file read of a few thousand rows: nothing is asked of the serving database."""
    from . import market

    df = market.extract_market(settings, today - timedelta(days=10), today)
    if df.empty:
        return None, []
    sizes = df.groupby("trade_date").size()
    whole = [d for d, n in sizes.items() if n >= settings.dq_min_symbols_per_day]
    if not whole:
        return None, []
    day = max(whole)
    rows = df[df["trade_date"] == day]
    return day, [{"symbol": str(s), "turnover": float(v) if v == v and v is not None else 0.0,
                  "pct": float(p) * 100 if p == p and p is not None else None}
                 for s, v, p in zip(rows["symbol"], rows["volume_try"], rows["pct_change"])]


def live_moves(conn, today: date) -> tuple[set[str], dict[str, float] | None]:
    """(the Borsa İstanbul stocks the delayed quotes know, their change so far today when the
    quotes are of today: a session is running or has run). One read of the market's rows (600)."""
    from . import live

    with conn.cursor() as cur:
        cur.execute(f"SELECT symbol, change_pct, bar_time FROM `{live.TABLE}` WHERE market = 'bist'")
        rows = cur.fetchall()
    symbols = {str(r[0]) for r in rows}
    todays = {str(r[0]): float(r[1]) for r in rows if r[1] is not None and isinstance(r[2], datetime) and r[2].date() == today}
    return symbols, (todays if len(todays) >= 50 else None)


def scored_news(conn, start: date, end: date) -> dict[str, float]:
    """symbol -> the strongest non-neutral disclosure score of the window (signed): a range of the published_at index."""
    with conn.cursor() as cur:
        cur.execute("SELECT d.symbol, s.score FROM disclosures d JOIN disclosure_sentiment s ON s.disclosure_id = d.disclosure_id "
                    "WHERE d.published_at >= %s AND d.published_at < %s + INTERVAL 1 DAY AND s.label <> 'neutral'", (start, end))
        out: dict[str, float] = {}
        for symbol, score in cur.fetchall():
            if symbol and score is not None and abs(float(score)) > abs(out.get(str(symbol), 0.0)):
                out[str(symbol)] = float(score)
    return out


def titles(conn, symbols: list[str]) -> dict[str, str]:
    if not symbols:
        return {}
    with conn.cursor() as cur:
        cur.execute(f"SELECT symbol, title FROM companies WHERE symbol IN ({', '.join(['%s'] * len(symbols))})", tuple(symbols))
        return {str(s): str(t) for s, t in cur.fetchall() if t}


def spent(conn, day: date) -> dict[str, float]:
    """What the day's X searches cost so far, by writer: {"host", "web", "total"} (the API's own figures)."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT who, SUM(usd) FROM `{LEDGER}` WHERE day = %s GROUP BY who", (day,))
        by = {str(w): float(u or 0) for w, u in cur.fetchall()}
    return {"host": round(by.get("host", 0.0), 4), "web": round(by.get("web", 0.0), 4), "total": round(sum(by.values()), 4)}


def record_spend(cur, day: date, kind: str, usd: float | None) -> None:
    """One paid call into the day's ledger (the caller commits: with the rows the call bought)."""
    cur.execute(f"INSERT INTO `{LEDGER}` (day, who, kind, calls, usd) VALUES (%s, 'host', %s, 1, %s) "
                "ON DUPLICATE KEY UPDATE calls = calls + 1, usd = usd + VALUES(usd)", (day, kind, float(usd or 0)))


def stored_list(conn, day: date, slot: str) -> tuple[str | None, list[dict]]:
    """(the source of the list the slot holds for the day, its rows in order), (None, []) when it holds none."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT symbol, volume, source FROM `{TABLE}` WHERE as_of = %s AND slot = %s ORDER BY rank_no", (day, slot))
        rows = cur.fetchall()
    return (str(rows[0][2]) if rows else None), [{"symbol": str(r[0]), "volume": r[1]} for r in rows]


def read_lately(conn, symbols: list[str], hours: int = READ_AGAIN_HOURS) -> set[str]:
    """The stocks of ``symbols`` that have a detailed read written in the last ``hours`` (the database's clock, not this host's)."""
    if not symbols:
        return set()
    with conn.cursor() as cur:
        cur.execute(f"SELECT DISTINCT symbol FROM social_sentiment WHERE symbol IN ({', '.join(['%s'] * len(symbols))}) "
                    "AND as_of >= CURRENT_DATE - INTERVAL 2 DAY AND created_at >= NOW() - INTERVAL %s HOUR", (*symbols, int(hours)))
        return {str(r[0]) for r in cur.fetchall()}


def store_list(conn, day: date, slot: str, rows: list[dict], source: str, start: date, end: date, meta: dict | None = None) -> int:
    """The slot's list for the day, in one transaction: each rank written over by its key, then
    the ranks beyond the new list removed (DELETE of this day's and slot's rows with a higher
    rank only: a shorter list replaces a longer one of the same look, nothing else is touched).
    The paid call's cost goes into the ledger in the same transaction."""
    meta = meta or {}
    try:
        with conn.cursor() as cur:
            for i, r in enumerate(rows, start=1):
                cur.execute(
                    f"REPLACE INTO `{TABLE}` (as_of, slot, rank_no, symbol, posts, volume, mood, reason, links, source, window_start, window_end, "
                    "model, posts_fetched, cost_usd, note, fetched_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                    (day, slot, i, r["symbol"], r.get("posts"), r.get("volume"), r.get("mood"), r.get("reason") or None,
                     json.dumps(r.get("links") or [], ensure_ascii=False), source, start, end, meta.get("model"),
                     meta.get("posts_fetched"), meta.get("cost_usd") if i == 1 else None, (meta.get("note") or None) and str(meta["note"])[:500]))
            cur.execute(f"DELETE FROM `{TABLE}` WHERE as_of = %s AND slot = %s AND rank_no > %s", (day, slot, len(rows)))
            if meta.get("paid"):
                record_spend(cur, day, "discover", meta.get("cost_usd"))
        conn.commit()
    except Exception:
        mysql_sink.quiet_rollback(conn)
        raise
    return len(rows)


READ_COLS = ["symbol", "as_of", "window_start", "window_end", "label", "score", "bullish_share", "bearish_share", "post_volume",
             "summary", "themes", "notable_posts", "citations", "provider", "model", "posts_fetched", "cost_usd"]


def store_read(conn, day: date, row: dict) -> None:
    """One detailed read and its cost, together. A stock's second read of a day writes over the
    first (the key is symbol and day) and takes the time of the new one."""
    values = [json.dumps(row[c], ensure_ascii=False) if isinstance(row.get(c), (list, dict)) else row.get(c) for c in READ_COLS]
    try:
        with conn.cursor() as cur:
            cur.execute(f"INSERT INTO social_sentiment ({', '.join(READ_COLS)}) VALUES ({', '.join(['%s'] * len(READ_COLS))}) "
                        f"ON DUPLICATE KEY UPDATE {', '.join(f'{c} = VALUES({c})' for c in READ_COLS[2:])}, created_at = NOW()", values)
            record_spend(cur, day, "read", row.get("cost_usd"))
        conn.commit()
    except Exception:
        mysql_sink.quiet_rollback(conn)
        raise


# --------------------------------------------------------------------------- the two jobs
def _grok(settings: Settings):
    """The search model with a shorter leash than the bulk scorer's: one retry (every try of a search is billed)."""
    from .sentiment.grok import GrokAnalyzer, GrokClient

    return GrokAnalyzer(settings.xai_fast_model, settings.xai_model, client=GrokClient(timeout=240, max_retries=1))


def gather(settings: Settings, now: datetime, slot: str) -> dict:
    """Everything the run needs to know before a model is asked: the pool, the window, what the
    day has cost, what the slot already holds. Reads only."""
    today = now.date()
    last_session, bars = last_bars(settings, today)
    with mysql_sink.connect(settings) as conn:
        ensure_tables(conn)
        quoted, moves = live_moves(conn, today)
        in_session = last_session == today or moves is not None
        start, end = window(today, last_session, in_session, slot)
        news = scored_news(conn, start, end)
        # while a session runs its own bars are not in the stores yet: the quotes say who moved
        candidates = pool(bars, news, moves if last_session != today else None)
        universe = {b["symbol"] for b in bars} | quoted
        have_source, have_rows = stored_list(conn, today, slot)
        money = spent(conn, today)
        conn.commit()
    return {"today": today, "last_session": last_session, "in_session": in_session, "start": start, "end": end,
            "pool": candidates, "universe": universe, "have_source": have_source, "have_rows": have_rows, "spent": money}


def run(settings: Settings, now: datetime, slot: str, reads: bool, force: bool = False, dry_run: bool = False, grok=None) -> dict:
    """One look: the list for ``slot``, then (``reads``) the detailed reads. ``force``: ask X again
    although the slot holds a list from X already. ``dry_run``: the pool and what would be done,
    free. ``grok``: the model client (tests)."""
    from .sentiment.grok import GrokError

    g = gather(settings, now, slot)
    today, cap = g["today"], float(settings.social_daily_usd)
    out: dict = {"ok": True, "day": str(today), "slot": slot, "window": f"{g['start']}..{g['end']}", "pool": len(g["pool"]),
                 "cap_usd": cap, "spent_before": g["spent"]["total"]}
    if dry_run:
        return out | {"dry_run": True, "last_session": str(g["last_session"]), "in_session": g["in_session"],
                      "candidates": [f"{c['symbol']} ({'+'.join(c['why'])})" for c in g["pool"]], "holds": g["have_source"]}
    if not g["pool"]:
        return out | {"ok": False, "error": "no session's bars in the local price stores: there is nothing to seed the search with"}
    has_key = bool(os.environ.get("XAI_API_KEY"))
    cost, spent_now, notes = 0.0, g["spent"]["total"], []

    # ---- the list
    rows, source, meta = None, None, {}
    if g["have_source"] == "x" and not force:
        rows, source = g["have_rows"], "x"
        out["list"] = f"kept: the slot holds today's list from X ({len(rows)} stocks)"
    elif not settings.social_discover:
        notes.append("discovery is off (FINSENT_SOCIAL_DISCOVER=0)")
    elif not has_key:
        notes.append("XAI_API_KEY is not set")
    elif not affordable(spent_now, DISCOVER_RESERVE, cap):
        notes.append(f"the day's budget is used: ${spent_now:.2f} of ${cap:.2f} spent, the search needs ${DISCOVER_RESERVE:.2f} set aside")
    else:
        try:
            grok = grok or _grok(settings)
            found = grok.discussed(g["start"], g["end"], asked(today, g["last_session"], g["in_session"], slot), hints(g["pool"]),
                                   max_stocks=settings.social_list_n, max_searches=DISCOVER_SEARCHES)
        except (GrokError, ValueError, KeyError, TypeError) as exc:
            out["ok"] = False
            out["error"] = f"discovery: {type(exc).__name__}: {str(exc)[:160]}"
        else:
            cost += float(found.get("cost_usd") or 0)
            spent_now += float(found.get("cost_usd") or 0)
            valid, dropped = validate(found.get("stocks"), g["universe"], settings.social_list_n)
            out |= {"x_valid": len(valid), "x_unknown": dropped["unknown"], "x_repeated": dropped["repeated"], "x_no_link": dropped["no_link"],
                    "x_posts": found.get("posts_fetched"), "x_searches": found.get("searches")}
            meta = {"model": found.get("model"), "posts_fetched": found.get("posts_fetched"), "cost_usd": found.get("cost_usd"),
                    "note": found.get("note"), "paid": True}
            if len(valid) >= MIN_VALID:
                rows, source = valid, "x"
            else:
                notes.append(f"X gave {len(valid)} valid stocks, fewer than {MIN_VALID}")
    if rows is None:                           # our own order, unless a failed second try would replace a list from X
        if g["have_source"] == "x":
            rows, source = g["have_rows"], "x"
            out["list"] = "kept: the slot's earlier list from X stays"
            if meta.get("paid"):               # the call was paid for and bought nothing: its cost is still the day's
                with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
                    record_spend(cur, today, "discover", meta.get("cost_usd"))
                    conn.commit()
        else:
            rows, source = pool_rows(g["pool"], settings.social_list_n), "pool"
            meta = {k: v for k, v in meta.items() if k in ("paid", "cost_usd")} | {"note": "; ".join(notes) or out.get("error")}
    if "list" not in out:
        with mysql_sink.connect(settings) as conn:
            n = store_list(conn, today, slot, rows, source, g["start"], g["end"], meta)
        out["list"] = n
    out["source"] = source
    out["top"] = [r["symbol"] for r in rows[:5]]

    # ---- the detailed reads
    if reads:
        explicit = [normalize(s) for s in settings.social_symbols.split(",") if s.strip()] if settings.social_symbols else None
        wanted_all = explicit or [r["symbol"] for r in rows]
        with mysql_sink.connect(settings) as conn:
            fresh = read_lately(conn, wanted_all)
            names = titles(conn, wanted_all)
            conn.commit()
        todo, skipped = to_read(rows, source, settings.social_top_n, fresh, explicit)
        read, errors, failed_in_a_row = [], {}, 0
        w_start = today - timedelta(days=settings.social_lookback_days)
        if todo and not has_key:
            notes.append("no detailed reads: XAI_API_KEY is not set")
            todo = []
        for symbol in todo:
            from .sentiment.grok import SOCIAL_SEARCHES

            reserve = SOCIAL_SEARCHES * 10 * POST_USD
            if not affordable(spent_now, reserve, cap):
                notes.append(f"the day's budget is used: ${spent_now:.2f} of ${cap:.2f} spent; not read: {', '.join(todo[todo.index(symbol):])}")
                break
            try:
                grok = grok or _grok(settings)
                r = grok.social_sentiment(symbol, names.get(symbol), w_start, today)
            except (GrokError, ValueError, KeyError, TypeError) as exc:
                errors[symbol] = f"{type(exc).__name__}: {str(exc)[:120]}"
                failed_in_a_row += 1
                if failed_in_a_row >= STOP_AFTER:
                    notes.append(f"{STOP_AFTER} reads failed one after the other: the rest was left")
                    break
                continue
            failed_in_a_row = 0
            cost += float(r.get("cost_usd") or 0)
            spent_now += float(r.get("cost_usd") or 0)
            with mysql_sink.connect(settings) as conn:
                store_read(conn, today, {"symbol": symbol, "as_of": today, "window_start": w_start, "window_end": today, **r})
            read.append(symbol)
        out["reads"] = len(read)
        out["read"] = read
        if skipped:
            out["read_lately"] = skipped
        if errors:
            out["errors"] = errors
            out["ok"] = False
            out.setdefault("error", f"{len(errors)} of the detailed reads failed")
    if notes:
        out["note"] = "; ".join(notes)
    out["cost_usd"] = round(cost, 4)
    out["spent_today"] = round(spent_now, 4)
    return out


def discover(settings: Settings, now: datetime) -> dict:
    """The job ``x-now`` (weekdays 12:45): the list only."""
    return run(settings, now, "noon", reads=False)


def evening(settings: Settings, now: datetime) -> dict:
    """The X step of the evening job: the list as the day ended, then the detailed reads."""
    return run(settings, now, "evening", reads=True)
