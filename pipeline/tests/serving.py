"""A stand-in for the MySQL serving database in tests: SQLite behind the few statements the
loads use (``%s`` placeholders, ``INSERT ... ON DUPLICATE KEY UPDATE`` as written by
``mysql_sink.upsert``: the row is added, or the columns the statement names are changed in the
row that has its key, and the row's other columns stay). The tables are made by the test, with
the keys of backend/sql/schema.sql; the loads' own CREATE TABLE statements (MySQL syntax) are skipped."""
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime

UPSERT = re.compile(r"(INSERT INTO \S+ \(.*?\) VALUES \(.*?\)) ON DUPLICATE KEY UPDATE (.*)", re.S)


def upsert(m: re.Match) -> str:
    """MySQL's upsert as SQLite's: ``c=VALUES(c)`` is ``c=excluded.c`` there."""
    return f"{m.group(1)} ON CONFLICT DO UPDATE SET " + re.sub(r'VALUES\((["\w]+)\)', r"excluded.\1", m.group(2))


def translate(sql: str) -> str | None:
    sql = sql.strip().replace("`", '"')
    if sql.upper().startswith(("CREATE TABLE", "ALTER TABLE")):
        return None
    sql = UPSERT.sub(upsert, sql)
    sql = re.sub(r"^INSERT IGNORE ", "INSERT OR IGNORE ", sql)
    sql = sql.replace("%s + INTERVAL 1 DAY", "date(%s, '+1 day')")
    sql = re.sub(r'^DELETE FROM (\S+) LIMIT (\d+)$', r"DELETE FROM \1 WHERE rowid IN (SELECT rowid FROM \1 LIMIT \2)", sql)
    return sql.replace("%s", "?")


def plain(value):
    return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat() if isinstance(value, date) else value


class Cursor:
    def __init__(self, db: sqlite3.Connection, log: list):
        self.db, self.log, self.cur = db, log, None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql: str, args=()):
        self.log.append(sql)
        sql = translate(sql)
        if sql is None:
            return 0
        self.cur = self.db.execute(sql, [plain(a) for a in args])
        return self.cur.rowcount

    def executemany(self, sql: str, rows):
        self.log.append(sql)
        self.cur = self.db.executemany(translate(sql), [[plain(a) for a in row] for row in rows])
        return self.cur.rowcount

    def fetchall(self):
        return self.cur.fetchall()

    def fetchone(self):
        return self.cur.fetchone()

    @property
    def description(self):
        return self.cur.description


class Serving:
    utc_now = "2025-11-20 16:10:00"

    def __init__(self, ddl: str = ""):
        self.db = sqlite3.connect(":memory:")
        self.db.create_function("UTC_TIMESTAMP", 0, lambda: self.utc_now)          # the database's own clock (the writer mark is dated by it)
        self.db.executescript(ddl)
        self.statements: list[str] = []

    def cursor(self):
        return Cursor(self.db, self.statements)

    def commit(self):
        self.db.commit()

    def rollback(self):
        self.db.rollback()

    def close(self):
        pass

    def rows(self, sql: str, args=()):
        return self.db.execute(sql, args).fetchall()

    def connect(self, _settings=None):
        """What ``mysql_sink.connect`` is replaced with."""
        @contextmanager
        def session():
            try:
                yield self
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        return session()
