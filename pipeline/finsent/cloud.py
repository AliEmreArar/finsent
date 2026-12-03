"""The always-on copy's database, kept in step with the serving database on this machine.

The app that invited people reach runs on a free host that sleeps and has no disk of its own; its
data lives in a MySQL-compatible database in the cloud (TiDB Cloud's free tier). The pipeline keeps
running here, on the owner's machine, and after each run this module sends what changed:

    finsent cloud-init      create the tables there (backend/sql/schema.sql, adapted)
    finsent cloud-push      send what changed since the last push; safe to stop and run again
    finsent cloud-status    what is there and what would be sent
    finsent cloud-owner-link --url https://… --email you@…    a one-time sign-in link for the owner there

Only the shared tables travel: prices, disclosures, studies, custody, broker flows, funds. What
belongs to a person (portfolios, strategies, alarms, drawings, feedback, who was let in) is never
read here and never sent; the two copies each keep their own.

A table is cut into parts (a month of a date column, a value of a column, or the whole table).
Each part has a fingerprint computed on this side; the fingerprints of what was sent are kept on
the other side, next to the data they describe. A part whose fingerprint changed is replaced as
one transaction: its rows are deleted and written again, so a correction of old prices travels
like a new day does, and a push that stops halfway leaves every part either old or new.

Where the cloud database is comes from the environment (.env): FINSENT_CLOUD_DB_HOST, _PORT, _USER,
_PASSWORD, _NAME. TLS is on unless FINSENT_CLOUD_DB_TLS=0 (a local test database).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import date
from pathlib import Path

import pymysql

from . import snapshot
from .config import Settings, get_settings

log = logging.getLogger(__name__)

STATE = "cloud_sync"
SKIP = snapshot.PERSONAL | {STATE}
BATCH = 500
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
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()")
            tables = cur.fetchone()[0]
    finally:
        conn.close()
    return {"database": db, "statements": done, "tables": int(tables)}


def push(settings: Settings | None = None, tables: list[str] | None = None, since: str | None = None, dry_run: bool = False) -> dict:
    """Sends the parts that changed since the last push. ``since`` (YYYY-MM): only the newer months
    now, to have the recent years there quickly; a later push without it sends the rest."""
    settings = settings or get_settings()
    cfg = target_settings()
    src, dst = connect_source(settings), connect_target(cfg)
    out: dict = {"tables": {}, "rows": 0, "parts": 0, "dry_run": dry_run}
    try:
        ensure_state(dst)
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
            send, drop = plan(here, sent_state(dst, table), since)
            stat = {"send": len(send), "drop": len(drop), "rows": sum(here[p][0] for p in send), "parts": len(here)}
            out["tables"][table] = stat
            if dry_run or not (send or drop):
                continue
            log.info("cloud: %s: %d of %d parts to send (%d rows), %d to remove", table, len(send), len(here), stat["rows"], len(drop))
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
    finally:
        src.close()
        dst.close()
    out["tables"] = {t: s for t, s in out["tables"].items() if s["send"] or s["drop"]} if not dry_run else out["tables"]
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
    out["tables"] = {t: s for t, s in out["tables"].items() if s["send"] or s["drop"]}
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


def owner_link(url: str, email: str, minutes: int = 30) -> dict:
    """A one-time sign-in link for the owner on the always-on copy, made from this machine.

    There the owner signs in with a link sent by mail. Without a mail service, or when a mail does
    not arrive, there would be no way in at all, and nobody to approve anyone. Whoever holds the
    cloud database's password is the owner anyway: this writes the sign-in request the app would
    have written and prints its link. The link works once, for ``minutes`` minutes, and only for an
    address listed in that copy's FINSENT_OWNER_EMAILS."""
    token = secrets.token_hex(32)
    url, email, digest = owner_request(url, email, token)
    conn = connect_target(target_settings())
    try:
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


def run(settings: Settings | None = None) -> dict:
    """DAG entry point: a push when a cloud database is configured, a note when not."""
    try:
        return push(settings)
    except NotConfigured as exc:
        return {"skipped": str(exc)}
