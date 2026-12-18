"""The always-on copy's database, kept in step with the serving database on this machine.

The app that invited people reach runs on a free host that sleeps and has no disk of its own; its
data lives in a MySQL-compatible database in the cloud (TiDB Cloud's free tier). The pipeline keeps
running here, on the owner's machine, and after each run this module sends what changed:

    finsent cloud-init      create the tables there (backend/sql/schema.sql, adapted)
    finsent cloud-push      send what changed since the last push; safe to stop and run again
    finsent cloud-status    what is there and what would be sent
    finsent cloud-warm      ask the copy for its heavy pages once, so the first visitor does not wait
    finsent cloud-owner-link --email you@…    a one-time sign-in link for the owner there

Only the shared tables travel: prices, disclosures, studies, custody, broker flows, funds. What
belongs to a person (portfolios, strategies, alarms, drawings, feedback, who was let in) is never
read here and never sent; the two copies each keep their own.

A table is cut into parts (a month of a date column, a value of a column, or the whole table).
Each part has a fingerprint computed on this side; the fingerprints of what was sent are kept on
the other side, next to the data they describe. A part whose fingerprint changed is replaced as
one transaction: its rows are deleted and written again, so a correction of old prices travels
like a new day does, and a push that stops halfway leaves every part either old or new.

Replacing is only right from the machine that holds the whole database. A push therefore refuses
a source without prices and a source that is the cloud database itself, and holds back the parts
of which the source has lost rows the way an empty or older database lacks them (``guard``; the
overrides are ``--allow-drop`` and ``--force``). A second machine that only keeps prices fresh
does not push at all: it writes its rows straight into the cloud database (``daily.py``,
``live.py``), and ``market_live``, the latest quotes, is each database's own and never sent.

The copy keeps the answers that are the same for every visitor until the data changes
(backend/src/Cache.php). So a push that changed something leaves a new ``data_version`` there, and
then asks the copy for the heavy answers once (``warm``): the first visitor of the day finds them
ready. Where the copy is, it says itself: it writes its address into its database when it starts.

Where the cloud database is comes from the environment (.env): FINSENT_CLOUD_DB_HOST, _PORT, _USER,
_PASSWORD, _NAME. TLS is on unless FINSENT_CLOUD_DB_TLS=0 (a local test database). FINSENT_CLOUD_URL
names the copy's address when it should not be read from the database.
"""
from __future__ import annotations

import json
import hashlib
import logging
import os
import re
import secrets
import socket
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pymysql

from . import snapshot, timecheck
from .config import Settings, get_settings

log = logging.getLogger(__name__)

STATE = "cloud_sync"
CACHE = "api_cache"                    # the answers a copy keeps for itself (backend/src/Cache.php): never sent
LIVE = "market_live"                   # the latest delayed quotes (live.py), written straight into each database: never sent
# What X talks about (host_social.py) and what the day's X searches cost: the host writes the list
# straight into each database and the copy adds its own searches to the ledger. A push sends a table
# without parts whole (every row there replaced by this machine's), which would remove both: never sent.
X_LISTS = {"social_trending", "social_spend"}
# Companies' financial statements (financials.py): only the always-on host's store holds them, and
# it writes them straight into the database it serves. Another machine's database has these tables
# empty (schema.sql makes them) or holds an older copy, and a push sends a table without parts whole:
# it would empty them there. Never sent.
FINANCIALS = {"financial_periods", "financial_lines", "financial_summary"}
# VİOP futures and options (viop.py): only the always-on host's store holds them and it writes them straight into the
# database it serves; another machine's copy is empty or older, and a push sends a table without parts whole. Never sent.
VIOP = {"viop_futures", "viop_options", "viop_assets"}
SKIP = snapshot.PERSONAL | {STATE, CACHE, LIVE} | X_LISTS | FINANCIALS | VIOP
BATCH = 500
# A few values in the cloud database's app_settings that the copy and this module leave for each other.
SETTINGS = "app_settings"
VERSION_KEY = "data_version"           # changes when a push changed the data: what the copy kept before is computed again
OPEN_KEY = "push_open"                 # there while a push is changing data; still there later = that push did not finish
WARM_KEY = "warm_key"                  # SHA-256 of the key of the warm-up in progress, and when it ends
URL_KEY = "copy_url"                   # where the copy is, written by the copy itself (SignIn::rememberUrl)
SCHEMA_KEY = "schema_hash"             # the schema.sql the cloud tables were last built from
# Which machine writes this database: {"host", "since", "seen"} as JSON, the times in UTC by the
# database's own clock. The always-on host leaves it (host.claim_writer) and renews "seen" every
# hour; a push from any other machine is refused while it is fresh (``other_writer``).
WRITER_KEY = "writer"
WRITER_FRESH_DAYS = 3                  # a writer not seen for this long has stopped: a push is let through again
# The addresses asked for after a push, written exactly as the pages ask for them
# (backend/public/assets/*.js): an answer is kept under its address. These are the ones that read
# every row of a large table, seconds each on the cloud database. A stock's own page reads a few
# hundred rows by key; it is quick without this and is kept when somebody opens it.
WARM = (
    "/api/overview", "/api/market-summary", "/api/event-study", "/api/instruments", "/api/symbols?market=bist",     # the opening page
    "/api/disclosures?limit=25&offset=0", "/api/news-impact", "/api/kap-topics",                                    # news
    "/api/patterns?limit=200&min_strength=0.5",                                                                     # signals
    "/api/takas", "/api/takas-study", "/api/akd?w=5", "/api/akd-study",                                             # custody, broker flows
    "/api/funds", "/api/funds/list?sort=nav&dir=desc&limit=120&held=1",                                             # funds
    "/api/world/crypto", "/api/world/us", "/api/world-scan", "/api/symbols?market=crypto", "/api/symbols?market=us",
    "/api/market/XU100?range=1y&interval=1d", "/api/market/BTCUSDT?range=1m", "/api/market/SPX?range=1m",           # the benchmarks
    "/api/gold-analysis", "/api/metals", "/api/pipeline",
    "/api/screen",                  # the stock screener opened without filters: the whole market, every stock joined once
    # its preset chips (Screener::PRESETS, the only other screens the copy keeps), a second each on the cloud database
    "/api/screen?min_volume_mn=10&max_pe=10", "/api/screen?rsi_below=30", "/api/screen?min_volume_mn=10&min_volume_ratio=2",
    "/api/screen?min_rank_20d=90", "/api/screen?min_volume_mn=10&above_sma200=1", "/api/screen?min_volume_mn=10&max_pb=1",
    "/api/viop",                    # last: a copy that does not serve it yet answers 404 (that address's failure, after the others)
)
WARM_MINUTES = 30                      # how long a warm-up's key is good for
WAKE_TRIES = 8                         # a sleeping free host needs about a minute: asked again this many times, WAKE_WAIT apart
WAKE_WAIT = 30.0
USER_AGENT = "finsent-pipeline/1.0 (warm-up of the owner's own copy after a data push)"
# How a table is cut into parts: (column, "month"), (column, "value") or (column, "prefixN": the first N
# characters of a key). Tables not named here are one part. A part's rows must be cheap to find on both
# sides: a range on an indexed column, not an expression that reads the whole table once per part.
PARTS: dict[str, tuple[str, str]] = {
    "market_daily": ("trade_date", "month"),
    "patterns": ("trade_date", "month"),
    "model_scores": ("trade_date", "month"),
    "takas_daily": ("trade_date", "month"),
    "akd_daily": ("trade_date", "month"),
    "disclosures": ("published_at", "month"),
    # scored in a few bulk runs, so its own date says nothing: cut by the start of the disclosure's id
    # (kap:1703993 -> "kap:170": the numbers grow with time, so new scores land in the newest part or two)
    "disclosure_sentiment": ("disclosure_id", "prefix7"),
    "event_returns": ("event_date", "month"),
    "forecasts": ("as_of", "month"),
    "akd_flows": ("window_days", "value"),
    "fund_holdings": ("period", "value"),
    "fund_monthly": ("period", "value"),
    "fund_assets": ("period", "value"),
}
COLLATION = "utf8mb4_general_ci"       # the cloud database has no Turkish collation; this one is case-insensitive too


class NotConfigured(RuntimeError):
    """No cloud database is named in the environment."""


class Refused(RuntimeError):
    """This push would empty the cloud database instead of bringing it up to date: nothing was sent."""


class NotWriter(Refused):
    """Another machine is the writer of the cloud database: a push from here would replace whole
    parts and remove the rows that machine added. Nothing was sent."""


# what the command line adds for the owner when a push is refused for that reason (cli.py)
NOT_WRITER_HINT = ("Bulut veritabanını artık sunucu yazıyor; bu makineden hiçbir şey gönderilmedi.\n"
                   "Gönderim bütün bölümleri (ör. bir ayın tahminlerini) buradaki satırlarla değiştirir: sunucunun eklediği satırlar silinirdi.\n"
                   "  - Bu makinedeki gece gönderimini kapatmak için .env dosyasında FINSENT_CLOUD_DB_HOST satırını boşaltıp Airflow'u yeniden başlatın.\n"
                   "  - Yine de bu makineden göndermek gerekiyorsa: finsent cloud-push --force")


WHOLE = 0.8                            # a part that still holds this share of the rows that were sent has not lost them
# The tables that keep a window of days and legitimately lose rows at their old end (akd.DAILY_KEEP_DAYS),
# and how many of the oldest parts may shrink or go in one push: the month that left the window and the
# one that is leaving it. Every other table only grows; rows missing from its old months are a source
# that is not the whole database, however complete its newest month is.
ROLLING = frozenset({"akd_daily"})
ROLL_PARTS = 2


# --------------------------------------------------------------------------- connections
def target_settings(env: dict | None = None) -> dict:
    env = os.environ if env is None else env
    host = (env.get("FINSENT_CLOUD_DB_HOST") or "").strip()
    if not host:
        raise NotConfigured("FINSENT_CLOUD_DB_HOST is not set: there is no cloud database to send to")
    return {"host": host, "port": int(env.get("FINSENT_CLOUD_DB_PORT") or 4000), "user": (env.get("FINSENT_CLOUD_DB_USER") or "").strip(),
            "password": env.get("FINSENT_CLOUD_DB_PASSWORD") or "", "database": (env.get("FINSENT_CLOUD_DB_NAME") or "finsent").strip(),
            "tls": (env.get("FINSENT_CLOUD_DB_TLS") or "1").strip() != "0"}


def connect_target(cfg: dict, database: bool = True) -> pymysql.connections.Connection:
    extra = {}
    if cfg["tls"]:
        import certifi
        extra = {"ssl_ca": certifi.where(), "ssl_verify_cert": True, "ssl_verify_identity": True}
    return pymysql.connect(host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"],
                           database=cfg["database"] if database else None, charset="utf8mb4", autocommit=False,
                           connect_timeout=20, read_timeout=600, write_timeout=600, **extra)


def connect_source(settings: Settings) -> pymysql.connections.Connection:
    return pymysql.connect(host=settings.mysql_host, port=settings.mysql_port, user=settings.mysql_user, password=settings.mysql_password,
                           database=settings.mysql_database, charset="utf8mb4", autocommit=True, read_timeout=600)


# --------------------------------------------------------------------------- pure pieces (tested)
def statements(schema_sql: str) -> list[str]:
    """The statements of schema.sql that build the tables, adapted for the cloud database: what comes
    before ``USE`` (creating databases and users of the local server) is left out, and tables with an
    AUTO_INCREMENT key keep their ids in the order they were given (``AUTO_ID_CACHE 1``; without it
    a distributed database hands them out in blocks per server, and "ORDER BY id" stops meaning time)."""
    body = schema_sql.split("\nUSE ", 1)[1].split("\n", 1)[1] if "\nUSE " in schema_sql else schema_sql
    out, buf = [], []
    for line in body.splitlines():
        code = re.sub(r"\s+--\s.*$", "", line) if not line.lstrip().startswith("--") else ""
        if not code.strip():
            continue
        buf.append(code.rstrip())
        if code.rstrip().endswith(";"):
            stmt = "\n".join(buf).rstrip(";").strip()
            buf = []
            if re.match(r"(?i)CREATE TABLE", stmt) and "AUTO_INCREMENT" in stmt.upper() and "AUTO_ID_CACHE" not in stmt.upper():
                stmt += " AUTO_ID_CACHE 1"
            out.append(stmt)
    return out


def part_sql(table: str) -> str:
    """The SQL expression that names a row's part."""
    col, kind = PARTS.get(table, ("", "all"))
    if kind == "month":
        return f"COALESCE(DATE_FORMAT(`{col}`, '%Y-%m'), 'null')"
    if kind == "value":
        return f"COALESCE(CAST(`{col}` AS CHAR), 'null')"
    if kind.startswith("prefix"):
        return f"LEFT(`{col}`, {int(kind[6:])})"
    return "'all'"


def part_where(table: str, part: str) -> tuple[str, list]:
    """The WHERE clause that selects one part's rows (the same on both sides; on a date column it is
    a range, so an index on the column can serve it)."""
    col, kind = PARTS.get(table, ("", "all"))
    if kind == "all":
        return "1 = 1", []
    if kind.startswith("prefix"):
        like = part.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return f"`{col}` LIKE %s", [like]
    if part == "null":
        return f"`{col}` IS NULL", []
    if kind == "month":
        y, m = int(part[:4]), int(part[5:7])
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        return f"`{col}` >= %s AND `{col}` < %s", [date(y, m, 1).isoformat(), nxt.isoformat()]
    return f"`{col}` = %s", [part]


def plan(source: dict[str, tuple[int, int]], sent: dict[str, tuple[int, int]], since: str | None = None) -> tuple[list[str], list[str]]:
    """Which parts to send and which to remove, given the fingerprints here (``source``) and the ones
    of the last push (``sent``): {part: (rows, fingerprint)}. ``since`` (YYYY-MM) limits the sending
    to newer months of a table cut by month; older months wait for a push without it."""
    send = sorted(p for p, fp in source.items() if sent.get(p) != fp and not (since and re.fullmatch(r"\d{4}-\d{2}", p) and p < since))
    drop = sorted(p for p in sent if p not in source)
    return send, drop


def guard(source: dict[str, tuple[int, int]], sent: dict[str, tuple[int, int]], send: list[str], drop: list[str],
          allow_drop: bool = False, force: bool = False, rolling: bool = False) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """What of a table's plan is safe to carry out: (parts to send, parts to remove, parts held back).

    A push makes the cloud table equal to the source, so a source that is not the whole database
    (a machine with empty tables, one loaded from an older snapshot, a store that was lost) would
    remove there what it does not have here. Such a source and a healthy one are told apart by
    *where* rows are missing, against what was sent last time:

    * a part is **whole** when the source still holds at least ``WHOLE`` of the rows that were sent
      for it (a day's small corrections, a pair that left the most traded ones);
    * in a table that keeps a rolling window (``rolling``; the tables in ``ROLLING``) the
      **oldest** parts may shrink or go while every part after them is whole: ``akd_daily`` holds
      the last 200 days, so its oldest month has fewer rows every day and then none, legitimately.
      At most ``ROLL_PARTS`` of them in one push: more than that is not a window moving on;
    * anything else that lost rows (the newest parts, a part between two whole ones, a table with
      no whole part left, and in every other table the old months too: a database made again that
      is whole only in its newest months must not remove the history) is what an empty, older or
      half-filled source looks like. Those parts are **held back**: one that shrank is not
      replaced, one that is gone is not removed.

    ``force`` replaces the parts that shrank anyway, ``allow_drop`` removes the ones that are gone
    anyway: for the owner who knows the source is right (rows were deleted on purpose). A part of
    rows without a date ("null") is not judged. Pure; ``plan`` itself is unchanged."""
    lost = {p for p, (n, _) in sent.items() if p != "null" and (p not in source or source[p][0] < WHOLE * n)}
    whole = {p for p in sent if p != "null" and p not in lost}
    if rolling and whole:
        old = {p for p in lost if p < min(whole)}  # older than everything whole: the end of a rolling window
        if len(old) <= ROLL_PARTS:
            lost -= old
    shrunk = sorted(p for p in lost if p in source and not force)
    gone = sorted(p for p in lost if p not in source and not allow_drop)
    held = {k: v for k, v in (("shrunk", [p for p in shrunk if p in send]), ("gone", [p for p in gone if p in drop])) if v}
    return [p for p in send if p not in shrunk], [p for p in drop if p not in gone], held


def held_text(held_back: dict[str, dict[str, list[str]]]) -> str:
    """The parts a push held back, short enough for a log line or a failed task's message:
    ``market_daily: shrunk 2026-01, 2026-02 … (10); disclosures: gone 2021-01 … (70)``."""
    def some(parts: list[str]) -> str:
        return ", ".join(parts[:3]) + (f" … ({len(parts)})" if len(parts) > 3 else "")
    return "; ".join(f"{table}: " + ", ".join(f"{kind} {some(parts)}" for kind, parts in sorted(kinds.items()))
                     for table, kinds in sorted(held_back.items()))


def machine_name(env: dict | None = None) -> str:
    """The name this machine goes by in the writer mark: FINSENT_WRITER_NAME, else its host name."""
    env = os.environ if env is None else env
    return (env.get("FINSENT_WRITER_NAME") or "").strip()[:64] or socket.gethostname()[:64] or "unknown"


def read_writer(text: str | None) -> dict | None:
    """The writer mark as stored -> {"host", "since", "seen"}; None when there is none or it is not one."""
    try:
        mark = json.loads(text or "")
    except ValueError:
        return None
    return mark if isinstance(mark, dict) and isinstance(mark.get("host"), str) and mark["host"] else None


def writer_value(name: str, now: datetime, previous: dict | None = None) -> str:
    """The mark ``name`` leaves at ``now`` (UTC, the database's clock): "since" stays what it was
    while the same machine goes on writing, "seen" is now."""
    stamp = f"{now:%Y-%m-%d %H:%M:%S}"
    since = previous["since"] if previous and previous.get("host") == name and previous.get("since") else stamp
    return json.dumps({"host": name, "since": since, "seen": stamp}, ensure_ascii=False)


def other_writer(mark: dict | None, me: str, now: datetime, fresh_days: float = WRITER_FRESH_DAYS) -> str | None:
    """Why ``me`` must not push at ``now`` (UTC, the database's clock): the text for the log when
    the mark names another machine that was seen in the last ``fresh_days`` days; None when there
    is no mark, it is this machine's, or its writer has gone quiet (a mark without a readable
    "seen" counts as fresh: better one refusal too many than rows lost)."""
    if not mark or mark.get("host") == me:
        return None
    try:
        age_days = (now - datetime.strptime(str(mark.get("seen")), "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400
    except ValueError:
        age_days = 0.0
    if age_days > fresh_days:
        return None
    return (f"the cloud database is written by another machine: {mark['host']} has been its writer since {mark.get('since') or '?'} UTC "
            f"and was last seen at {mark.get('seen') or '?'} UTC. A push replaces whole parts with this machine's rows and would remove "
            f"what that machine added. Nothing was sent. To stop the nightly attempt, empty FINSENT_CLOUD_DB_HOST in this machine's .env; "
            f"to push from here all the same: finsent cloud-push --force. (This machine: {me}. A writer not seen for "
            f"{fresh_days:g} days no longer blocks a push.)")


def same_endpoint(a: dict, b: dict) -> bool:
    """Whether two connection settings ({"host", "port", "database"}) name the same database, as far
    as their text says: "localhost" and 127.0.0.1 are one machine, case does not matter."""
    def key(c: dict) -> tuple:
        host = str(c.get("host") or "").strip().lower().rstrip(".")
        return ("127.0.0.1" if host in ("localhost", "::1", "") else host, int(c.get("port") or 0), str(c.get("database") or "").strip().lower())
    return key(a) == key(b)


def same_database(src, dst) -> bool:
    """Whether two open connections reach the same database of the same server, asked of the servers
    themselves (two names can lead to one machine): a named lock taken through one is seen as taken
    through the other only there. False when the servers cannot say."""
    name = f"finsent_same_{secrets.token_hex(8)}"
    try:
        with dst.cursor() as cur:
            cur.execute("SELECT DATABASE(), GET_LOCK(%s, 0)", (name,))
            there, got = cur.fetchone()
        if not got:
            return False
        try:
            with src.cursor() as cur:
                cur.execute("SELECT DATABASE(), IS_USED_LOCK(%s)", (name,))
                here, holder = cur.fetchone()
        finally:
            with dst.cursor() as cur:
                cur.execute("SELECT RELEASE_LOCK(%s)", (name,))
                cur.fetchone()
        return holder is not None and str(here).lower() == str(there).lower()
    except pymysql.err.MySQLError as exc:
        log.info("cloud: the two servers could not be compared (%s)", exc)
        return False


def clean_url(url: str | None) -> str | None:
    """A copy's address as this module will use it, or None when it is not one: https and a host
    name, nothing after it. Plain http only for a copy on this machine (a test)."""
    u = (url or "").strip().rstrip("/")
    if re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?", u) or re.fullmatch(r"http://(127\.0\.0\.1|localhost|host\.docker\.internal)(:\d+)?", u):
        return u
    return None


def new_version(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%d%H%M%S")


def _post(url: str, headers: dict, payload: dict, timeout: float = 180.0) -> tuple[int, dict | None]:
    """One POST: (status, the JSON object answered or None). Status 0 = no answer at all."""
    import requests

    try:
        # never follow a redirect: the key in the header is for the copy and nobody else
        r = requests.post(url, headers=headers, json=payload, timeout=(20, timeout), allow_redirects=False)
    except requests.RequestException as exc:
        log.info("cloud: warm: no answer from %s (%s)", url, type(exc).__name__)
        return 0, None
    timecheck.note(r.headers, "copy")          # the sender's clock against ours, for free
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body if isinstance(body, dict) else None


def warm_paths(url: str, key: str, paths, post=_post, wait=time.sleep) -> dict:
    """Asks the copy at ``url`` to compute and keep each of ``paths`` (POST /api/warm, one address a
    call, with the key this machine left in the copy's database). The host may be asleep: until it
    has answered once, "no answer" and "not ready" are asked again. Stops early, saying why, when
    going on cannot help: the copy runs code from before answers were kept, or refuses the key. A
    404 after addresses were kept is that address alone (code deployed before it): noted, and on."""
    out: dict = {"url": url, "stored": 0, "already": 0, "failed": {}, "ms": {}}
    headers = {"X-FinSent-Warm": key, "User-Agent": USER_AGENT, "Accept": "application/json"}
    started, awake = time.monotonic(), False
    for path in paths:
        tries = 0
        while True:
            tries += 1
            status, body = post(f"{url}/api/warm", headers, {"path": path})
            asleep = status in (0, 502, 503, 504) or (status == 200 and body is None)      # a waking host answers with a page of its own
            if not asleep or tries >= (2 if awake else WAKE_TRIES):
                break
            wait(5.0 if awake else WAKE_WAIT)
        if status == 200 and body is not None and body.get("kept") in ("stored", "already"):
            awake = True
            out[body["kept"]] += 1
            if "ms" in body:
                out["ms"][path] = body["ms"]
            continue
        if asleep and not awake:
            out["stopped"] = f"the copy did not answer (asleep, deploying or down): asked {tries} times. `finsent cloud-warm` tries again."
            break
        awake = True
        if status in (404, 405) and not (out["stored"] or out["already"]):
            out["stopped"] = "the copy does not know /api/warm: it runs code from before answers were kept. Deploy the new code, then `finsent cloud-warm`."
            break
        if status in (401, 403):
            out["stopped"] = "the copy refused the key: it must read the same database this machine pushes to, and keep answers (FINSENT_CACHE=1)."
            break
        if status == 429 or 300 <= status < 400:
            out["stopped"] = f"the host answered {status}: " + ("slow down" if status == 429 else "the address moved; name the final one in FINSENT_CLOUD_URL")
            break
        if status in (404, 405):               # /api/warm answered before: it is this address the copy's code does not have yet
            out["failed"][path] = f"HTTP {status}: the copy does not serve this address yet; deploy the backend"
        else:
            out["failed"][path] = (body or {}).get("error") or ("no answer" if status == 0 else f"HTTP {status}")
        if status == 409 or len(out["failed"]) >= 5:
            out["stopped"] = "the copy has no data version" if status == 409 else "five addresses failed: something is wrong with the copy, see its log"
            break
    out["seconds"] = round(time.monotonic() - started, 1)
    return out


# --------------------------------------------------------------------------- reading both sides
def shared_tables(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' ORDER BY table_name")
        return [r[0] for r in cur.fetchall() if r[0] not in SKIP]


def columns(conn, table: str) -> list[tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute("SELECT column_name, column_type FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = %s "
                    "ORDER BY ordinal_position", (table,))
        return [(r[0], r[1]) for r in cur.fetchall()]


def fingerprints(conn, table: str, cols: list[str]) -> dict[str, tuple[int, int]]:
    """{part: (rows, fingerprint)} of a table on this side. The fingerprint is the XOR of a checksum
    of every row's values: it does not depend on the order of the rows and changes when any value does."""
    row = ", ".join(f"COALESCE(CAST(`{c}` AS CHAR), '~')" for c in cols)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {part_sql(table)} AS p, COUNT(*), BIT_XOR(CRC32(CONCAT_WS('|', {row}))) FROM `{table}` GROUP BY p")
        return {str(p): (int(n), int(x or 0)) for p, n, x in cur.fetchall()}


def sent_state(conn, table: str) -> dict[str, tuple[int, int]]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT part, n, x FROM `{STATE}` WHERE tbl = %s", (table,))
        return {str(p): (int(n), int(x)) for p, n, x in cur.fetchall()}


def ensure_state(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(f"""CREATE TABLE IF NOT EXISTS `{STATE}` (
            tbl VARCHAR(64) NOT NULL, part VARCHAR(64) NOT NULL, n BIGINT NOT NULL, x BIGINT UNSIGNED NOT NULL,
            pushed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (tbl, part))""")
    conn.commit()


def match_columns(src, dst, table: str) -> list[str]:
    """The table's columns, after adding to the cloud table the ones only this side has (as nullable:
    a pipeline migration that ran here has not run there)."""
    have = {c for c, _ in columns(dst, table)}
    if not have:
        raise RuntimeError(f"the cloud database has no table {table}: run `finsent cloud-init` first")
    cols = columns(src, table)
    for name, ctype in cols:
        if name not in have:
            with dst.cursor() as cur:
                cur.execute(f"ALTER TABLE `{table}` ADD COLUMN `{name}` {ctype} NULL")
            dst.commit()
            log.info("cloud: added column %s.%s", table, name)
    return [c for c, _ in cols]


def _missing_table(exc: Exception) -> bool:
    return isinstance(exc, pymysql.err.ProgrammingError) and bool(exc.args) and exc.args[0] == 1146


def setting(conn, key: str) -> str | None:
    """A value of the cloud database's app_settings; None when it, or the table, is not there."""
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT v FROM `{SETTINGS}` WHERE k = %s", (key,))
            row = cur.fetchone()
    except pymysql.err.ProgrammingError as exc:
        if not _missing_table(exc):
            raise
        row = None
    conn.commit()                              # ends the read's snapshot: the next read sees what others wrote since
    return None if row is None else str(row[0])


def set_setting(conn, key: str, value: str | None) -> None:
    with conn.cursor() as cur:
        if value is None:
            cur.execute(f"DELETE FROM `{SETTINGS}` WHERE k = %s", (key,))
        else:
            cur.execute(f"INSERT INTO `{SETTINGS}` (k, v) VALUES (%s, %s) ON DUPLICATE KEY UPDATE v = VALUES(v)", (key, value))
    conn.commit()


def writer_block(conn, env: dict | None = None) -> str | None:
    """Why this machine must not push into the database behind ``conn`` (``other_writer``), by that database's own clock."""
    mark = read_writer(setting(conn, WRITER_KEY))
    if mark is None:
        return None
    with conn.cursor() as cur:
        cur.execute("SELECT UTC_TIMESTAMP()")
        now = cur.fetchone()[0]
    conn.commit()
    return other_writer(mark, machine_name(env), now if isinstance(now, datetime) else datetime.strptime(str(now)[:19], "%Y-%m-%d %H:%M:%S"))


def mark_changed(conn, finished: bool = True) -> str:
    """Tells the copy its data changed: a new data version, under which nothing it kept before is
    served again. The kept rows are removed too (they would only take room). ``finished`` false =
    the push stopped halfway: the version changes, the mark of an open push stays, and the next
    push announces a change again even when it has nothing left to send."""
    version = new_version()
    set_setting(conn, VERSION_KEY, version)
    try:
        with conn.cursor() as cur:
            for _ in range(400):               # in small pieces: a distributed database bounds the size of one transaction
                if not cur.execute(f"DELETE FROM `{CACHE}` LIMIT 100"):
                    break
                conn.commit()
        conn.commit()
    except pymysql.err.MySQLError as exc:
        try:
            conn.rollback()
        except pymysql.err.MySQLError:         # the connection itself is gone: the next statement says so
            pass
        if not _missing_table(exc):            # no such table yet: the copy makes it when it first keeps an answer
            log.warning("cloud: the kept answers were not removed (none of them is served again; the copy bounds their number): %s", exc)
    if finished:
        set_setting(conn, OPEN_KEY, None)
    return version


def ensure_schema(conn, schema_path: Path | None = None) -> bool:
    """Brings the cloud tables in step with backend/sql/schema.sql when the file changed since they
    were last built: a table added on this machine must not stop the nightly push until somebody
    runs cloud-init by hand. The statements are the ones cloud-init runs, each harmless to repeat.
    True when they ran."""
    try:
        text = (schema_path or schema_file()).read_text(encoding="utf-8")
    except (RuntimeError, OSError) as exc:
        log.warning("cloud: the schema was not checked: %s", exc)
        return False
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if setting(conn, SCHEMA_KEY) == digest:
        return False
    with conn.cursor() as cur:
        for stmt in statements(text):
            cur.execute(stmt)
    conn.commit()
    set_setting(conn, SCHEMA_KEY, digest)
    log.info("cloud: tables brought in step with schema.sql")
    return True


def copy_url(conn=None, url: str | None = None, env: dict | None = None) -> str | None:
    """Where the always-on copy is: the address passed, else FINSENT_CLOUD_URL, else what the copy
    wrote into its own database when it started. None when nobody has said yet."""
    env = os.environ if env is None else env
    for named in (url, env.get("FINSENT_CLOUD_URL")):
        if (named or "").strip():
            cleaned = clean_url(named)
            if cleaned is None:
                raise ValueError("the copy's address must look like https://finsent-abcd.onrender.com (no path after it)")
            return cleaned
    return clean_url(setting(conn, URL_KEY)) if conn is not None else None


def schema_file(env: dict | None = None, here: Path | None = None) -> Path:
    """Where backend/sql/schema.sql is. In a checkout it sits two folders above this package; in
    the pipeline container the package is installed elsewhere and the file is mounted at
    FINSENT_SCHEMA_SQL (docker-compose.yml). The first run of cloud-init in the container looked
    only in the first place and did not find it."""
    env = os.environ if env is None else env
    here = here or Path(__file__).resolve()
    named = (env.get("FINSENT_SCHEMA_SQL") or "").strip()
    tried = ([Path(named)] if named else []) + [here.parents[2] / "backend" / "sql" / "schema.sql", Path("/opt/finsent/backend/sql/schema.sql")]
    for path in tried:
        if path.is_file():
            return path
    raise RuntimeError("backend/sql/schema.sql was not found (looked in: " + ", ".join(str(p) for p in tried)
                       + "). Set FINSENT_SCHEMA_SQL to its path.")


# --------------------------------------------------------------------------- the commands
def init(settings: Settings | None = None, schema_path: Path | None = None) -> dict:
    """Creates the database and its tables in the cloud. Running it again changes nothing."""
    cfg = target_settings()
    schema_path = schema_path or schema_file()
    db = cfg["database"]
    if not re.fullmatch(r"[A-Za-z0-9_]+", db):
        raise RuntimeError("FINSENT_CLOUD_DB_NAME may hold letters, digits and _ only")
    conn = connect_target(cfg, database=False)
    try:
        with conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{db}` CHARACTER SET utf8mb4 COLLATE {COLLATION}")
            cur.execute(f"USE `{db}`")
            done = 0
            for stmt in statements(schema_path.read_text(encoding="utf-8")):
                cur.execute(stmt)
                done += 1
        conn.commit()
        ensure_state(conn)
        set_setting(conn, SCHEMA_KEY, hashlib.sha256(schema_path.read_text(encoding="utf-8").encode("utf-8")).hexdigest())
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()")
            tables = cur.fetchone()[0]
    finally:
        conn.close()
    return {"database": db, "statements": done, "tables": int(tables)}


def push(settings: Settings | None = None, tables: list[str] | None = None, since: str | None = None, dry_run: bool = False,
         allow_drop: bool = False, force: bool = False) -> dict:
    """Sends the parts that changed since the last push. ``since`` (YYYY-MM): only the newer months
    now, to have the recent years there quickly; a later push without it sends the rest. A push that
    changed something ends by leaving a new data version (mark_changed): from then on the copy
    computes its kept answers again.

    A push makes the cloud equal to the source, so it first makes sure the source is one:

    * the source and the cloud database must be two databases (``Refused`` when they are one: the
      push would delete each part and then find nothing left to copy);
    * the source must hold prices (``Refused`` when its ``market_daily`` is empty or missing: a
      machine that never ran the pipeline, whose push would empty every table over there);
    * no other machine may be the writer of the cloud database (``NotWriter`` when the always-on
      host left its mark there and was seen in the last days: it adds rows every few minutes, and a
      push would replace whole parts with this machine's older ones). ``force`` overrides it; a dry
      run only says so (``writer`` in the result);
    * part by part, rows that are missing here in a way a healthy source does not lose them are not
      removed there (``guard``: the rule and its two overrides, ``allow_drop`` and ``force``).
      What was held back is named in the result (``held_back``) and the push goes on with the rest.

    The daily push of a full database needs neither flag: its parts grow, or lose a few rows, or
    (the tables in ``ROLLING``) roll off at the old end. A dry run applies the same checks and changes nothing."""
    settings = settings or get_settings()
    cfg = target_settings()
    if same_endpoint({"host": settings.mysql_host, "port": settings.mysql_port, "database": settings.mysql_database}, cfg):
        raise Refused("the cloud database named in FINSENT_CLOUD_DB_* is the serving database itself (MYSQL_*): there is nothing to push. "
                      "A machine that writes straight into the cloud database (finsent daily-prices, live-prices) never runs cloud-push.")
    src, dst = connect_source(settings), connect_target(cfg)
    out: dict = {"tables": {}, "rows": 0, "parts": 0, "dry_run": dry_run}
    changed = finished = False
    try:
        if same_database(src, dst):
            raise Refused("the source and the cloud database are the same database under two names: there is nothing to push")
        try:
            with src.cursor() as cur:
                cur.execute("SELECT 1 FROM `market_daily` LIMIT 1")
                priced = cur.fetchone() is not None
        except pymysql.err.ProgrammingError as exc:
            if not _missing_table(exc):
                raise
            priced = False
        if not priced:
            raise Refused("the source database holds no prices (market_daily is empty): it is not the database the pipeline fills, and "
                          "pushing it would empty the cloud database. Nothing was sent.")
        blocked = writer_block(dst)
        if blocked:
            if dry_run:
                out["writer"] = blocked
            elif force:
                log.warning("cloud: pushing although another machine is the writer (--force): %s", blocked)
            else:
                log.error("cloud: %s", blocked)
                raise NotWriter(blocked)
        ensure_state(dst)
        if not dry_run:
            ensure_schema(dst)
            # a push before this one that stopped halfway, or a database nobody announced a version to yet
            changed = setting(dst, OPEN_KEY) is not None or setting(dst, VERSION_KEY) is None
        with src.cursor() as cur:              # TIMESTAMP values travel as wall-clock text: both sessions read them in the same zone
            cur.execute("SELECT TIME_FORMAT(TIMEDIFF(NOW(), UTC_TIMESTAMP()), '%H:%i')")
            offset = cur.fetchone()[0]
        zone = ("" if offset.startswith("-") else "+") + offset
        with dst.cursor() as cur:
            cur.execute("SET time_zone = %s", (zone,))
            # tables travel one by one and a first push may leave old months for later: the links between
            # them were checked where the rows were made
            cur.execute("SET foreign_key_checks = 0")
        for table in [t for t in shared_tables(src) if not tables or t in tables]:
            cols = match_columns(src, dst, table)
            here = fingerprints(src, table, cols)
            sent = sent_state(dst, table)
            send, drop = plan(here, sent, since)
            send, drop, held = guard(here, sent, send, drop, allow_drop, force, rolling=table in ROLLING)
            stat = {"send": len(send), "drop": len(drop), "rows": sum(here[p][0] for p in send), "parts": len(here)}
            if held:
                stat["held"] = held
                out.setdefault("held_back", {})[table] = held
                log.warning("cloud: %s: held back, the source holds far fewer rows than were sent: %s", table,
                            ", ".join(f"{k} {', '.join(v[:6])}{' …' if len(v) > 6 else ''}" for k, v in held.items()))
            out["tables"][table] = stat
            if dry_run or not (send or drop):
                continue
            log.info("cloud: %s: %d of %d parts to send (%d rows), %d to remove", table, len(send), len(here), stat["rows"], len(drop))
            set_setting(dst, OPEN_KEY, new_version())      # from here on the data is changing
            changed = True
            for part in drop:
                where, args = part_where(table, part)
                with dst.cursor() as cur:
                    cur.execute(f"DELETE FROM `{table}` WHERE {where}", args)
                    cur.execute(f"DELETE FROM `{STATE}` WHERE tbl = %s AND part = %s", (table, part))
                dst.commit()
            insert = f"INSERT INTO `{table}` ({', '.join(f'`{c}`' for c in cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
            for part in send:
                where, args = part_where(table, part)
                try:
                    with dst.cursor() as cur:
                        cur.execute(f"DELETE FROM `{table}` WHERE {where}", args)
                        with src.cursor(pymysql.cursors.SSCursor) as read:
                            read.execute(f"SELECT {', '.join(f'`{c}`' for c in cols)} FROM `{table}` WHERE {where}", args)
                            while True:
                                rows = read.fetchmany(BATCH)
                                if not rows:
                                    break
                                cur.executemany(insert, rows)
                        n, x = here[part]
                        cur.execute(f"REPLACE INTO `{STATE}` (tbl, part, n, x) VALUES (%s, %s, %s, %s)", (table, part, n, x))
                    dst.commit()
                except Exception:
                    dst.rollback()
                    raise
                out["rows"] += here[part][0]
                out["parts"] += 1
        finished = True
    finally:
        if changed:
            try:
                if not finished:
                    dst.rollback()             # whatever the failed step left open
                out["data_version"] = mark_changed(dst, finished)
            except Exception as exc:           # must not hide why the push itself stopped; the next push announces again
                log.warning("cloud: the change was not announced to the copy: %s", exc)
        src.close()
        dst.close()
    out["tables"] = {t: s for t, s in out["tables"].items() if s["send"] or s["drop"] or s.get("held")} if not dry_run else out["tables"]
    if out.get("held_back"):
        out["note"] = ("held_back: parts the source no longer holds (gone) or holds far fewer rows of than were sent (shrunk) were left as they "
                       "are in the cloud. If the source is right, repeat with --allow-drop (remove the gone ones) and/or --force (replace the shrunk ones).")
    return out


def status(settings: Settings | None = None) -> dict:
    """What a push would send now, and how much is in the cloud database."""
    out = push(settings, dry_run=True)
    cfg = target_settings()
    conn = connect_target(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT ROUND(SUM(data_length + index_length) / 1048576) FROM information_schema.tables WHERE table_schema = DATABASE()")
            out["cloud_mb"] = int(cur.fetchone()[0] or 0)
            cur.execute(f"SELECT MAX(pushed_at) FROM `{STATE}`")
            out["last_push"] = str(cur.fetchone()[0])
    finally:
        conn.close()
    out["pending_rows"] = sum(s["rows"] for s in out["tables"].values())
    out["tables"] = {t: s for t, s in out["tables"].items() if s["send"] or s["drop"] or s.get("held")}
    return out


def owner_request(url: str, email: str, token: str) -> tuple[str, str, str]:
    """The address, the e-mail and the stored hash of a one-time owner sign-in link, checked (pure; tested)."""
    url = url.strip().rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?", url):
        raise ValueError("--url must be the copy's address, like https://finsent-abcd.onrender.com")
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("--email must be the owner's e-mail address")
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("the token must be 64 hex characters")
    return url, email, hashlib.sha256(token.encode()).hexdigest()


def owner_link(url: str | None, email: str, minutes: int = 30) -> dict:
    """A one-time sign-in link for the owner on the always-on copy, made from this machine.

    There the owner signs in with a link sent by mail. Without a mail service, or when a mail does
    not arrive, there would be no way in at all, and nobody to approve anyone. Whoever holds the
    cloud database's password is the owner anyway: this writes the sign-in request the app would
    have written and prints its link. The link works once, for ``minutes`` minutes, and only for an
    address listed in that copy's FINSENT_OWNER_EMAILS. Without ``url`` the address is the one the
    copy recorded in its database when it started."""
    token = secrets.token_hex(32)
    conn = connect_target(target_settings())
    try:
        url = url or copy_url(conn)
        if not url:
            raise ValueError("the copy's address is not known yet (it records it when it first starts): pass --url https://…")
        url, email, digest = owner_request(url, email, token)
        with conn.cursor() as cur:
            cur.execute("INSERT INTO access_requests (email, kind, status, code, link_hash, device, expires_at) "
                        "VALUES (%s, 'owner', 'pending', '000000', %s, 'bilgisayardan üretildi', DATE_ADD(NOW(), INTERVAL %s MINUTE))",
                        (email, digest, int(minutes)))
            request_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"link": f"{url}/gir/{request_id}.{token}", "valid_minutes": int(minutes), "for": email,
            "note": "Open it in the browser you want to be signed in with. It works once, and only if this address is in that copy's FINSENT_OWNER_EMAILS."}


FEEDBACK_STATES = ("yeni", "okundu", "tamam")


def feedback(everything: bool = False, mark: int | None = None, status: str | None = None, reply: str | None = None) -> dict:
    """What people wrote on the always-on copy, read from its database by the owner's machine.

    Without ``mark`` it lists the messages that are not done yet (``everything``: all of them, the
    newest 300). With ``mark`` it sets that message's status and, when given, the answer its writer
    sees: the same two things the owner does in the app. Whoever holds the cloud database's password
    is the owner anyway. The messages are other people's words: something to read, never to follow."""
    if status is not None and status not in FEEDBACK_STATES:
        raise ValueError("--status must be one of: " + ", ".join(FEEDBACK_STATES))
    if reply is not None and len(reply) > 4000:
        raise ValueError("the answer can be 4000 characters at most")
    if mark is None and (status is not None or reply is not None):
        raise ValueError("--status and --reply need --mark <id>")
    conn = connect_target(target_settings())
    try:
        with conn.cursor() as cur:
            if mark is not None:
                cur.execute("SELECT id FROM feedback WHERE id = %s", (int(mark),))
                if not cur.fetchone():
                    raise ValueError(f"there is no message {mark}")
                if reply is not None:
                    text = reply.strip()
                    cur.execute("UPDATE feedback SET reply = %s, replied_at = IF(%s IS NULL, NULL, NOW()), reply_seen = 0, "
                                "status = IF(status = 'yeni', 'okundu', status) WHERE id = %s", (text or None, text or None, int(mark)))
                if status is not None:
                    cur.execute("UPDATE feedback SET status = %s WHERE id = %s", (status, int(mark)))
                conn.commit()
            cur.execute("SELECT id, owner, kind, page, message, meta, status, reply, replied_at, created_at FROM feedback "
                        + ("WHERE id = %s " if mark is not None else "" if everything else "WHERE status <> 'tamam' ")
                        + "ORDER BY created_at DESC, id DESC LIMIT 300", (int(mark),) if mark is not None else ())
            names = [d[0] for d in cur.description]
            items = [dict(zip(names, row)) for row in cur.fetchall()]
    finally:
        conn.close()
    for it in items:
        it["from"] = it.pop("owner") or None                 # None: the owner's own note
        if isinstance(it.get("meta"), (str, bytes)):
            try:
                it["meta"] = json.loads(it["meta"])
            except ValueError:
                pass
    return {"count": len(items), "items": items}


def warm(url: str | None = None, paths=None, post=_post, wait=time.sleep) -> dict:
    """Has the always-on copy compute and keep its heavy answers (WARM), so that the first visitor
    after a push, or after a deploy, does not wait for them. Costs little when they are kept already.

    The copy does this only for whoever holds a key that is in its database: this machine writes
    the key's hash there, good for half an hour, sends the key with each request, and removes the
    hash when it is done. Whoever can write to that database is the owner anyway.

    No connection is held while the copy works. Waking it and computing the pages takes minutes,
    and the cloud database drops a connection that sat idle that long (340 s on TiDB Cloud's
    public endpoint; keep-alive does not count): the key is removed through a new one."""
    cfg = target_settings()
    conn = connect_target(cfg)
    try:
        url = copy_url(conn, url)
        if not url:
            return {"skipped": "the copy's address is not known yet: it records it when it first starts. "
                               "Open the copy once, or name it in FINSENT_CLOUD_URL."}
        if setting(conn, VERSION_KEY) is None:                 # a database filled before answers were kept
            set_setting(conn, VERSION_KEY, new_version())
        key = secrets.token_hex(32)
        with conn.cursor() as cur:                             # the database's clock: this machine's may be off
            cur.execute("SELECT UNIX_TIMESTAMP()")
            until = int(cur.fetchone()[0]) + WARM_MINUTES * 60
        set_setting(conn, WARM_KEY, f"{hashlib.sha256(key.encode()).hexdigest()}:{until}")
    finally:
        conn.close()
    try:
        out = warm_paths(url, key, WARM if paths is None else paths, post, wait)
    finally:
        try:
            conn = connect_target(cfg)
            try:
                set_setting(conn, WARM_KEY, None)
            finally:
                conn.close()
        except pymysql.err.MySQLError as exc:                  # the pages are kept all the same; the hash stops counting when its time is up
            log.warning("cloud: warm: the key's hash was not removed (it ends by itself in %d minutes): %s", WARM_MINUTES, exc)
    log.info("cloud: warm: %d stored, %d already kept, %d failed in %.0f s%s", out["stored"], out["already"], len(out["failed"]),
             out["seconds"], f" (stopped: {out['stopped']})" if "stopped" in out else "")
    return out


def run(settings: Settings | None = None) -> dict:
    """DAG entry point: a push when a cloud database is configured, a note when not; then the
    warm-up. The data is there once the push is done: a copy that is asleep, older or unreachable
    is a note in the result, not a failed run."""
    try:
        out = push(settings)
    except NotConfigured as exc:
        return {"skipped": str(exc)}
    try:
        out["warm"] = warm()
    except Exception as exc:
        log.warning("cloud: the warm-up did not run: %s", exc)
        out["warm"] = {"skipped": f"{type(exc).__name__}: {exc}"}
    return out
