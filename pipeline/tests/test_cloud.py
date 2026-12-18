"""The cloud push: what is decided without a database (which statements, which parts, what to send)."""
from finsent import cloud, snapshot


def test_only_the_table_statements_of_the_schema_travel_and_ids_keep_their_order():
    sql = """-- header
SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS finsent CHARACTER SET utf8mb4 COLLATE utf8mb4_turkish_ci;
GRANT ALL PRIVILEGES ON finsent.* TO 'finsent'@'%';

USE finsent;

-- prices
CREATE TABLE IF NOT EXISTS market_daily (
    symbol VARCHAR(12) NOT NULL,   -- the code
    trade_date DATE NOT NULL,
    PRIMARY KEY (symbol, trade_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS paper_trades (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    note VARCHAR(255) NULL                        -- text; with a semicolon in the comment
) ENGINE=InnoDB;
CREATE OR REPLACE VIEW v AS SELECT symbol FROM market_daily;
"""
    out = cloud.statements(sql)
    assert len(out) == 3
    assert not any("GRANT" in s or "CREATE DATABASE" in s or "turkish" in s for s in out)        # the local server's business
    assert out[0].startswith("CREATE TABLE IF NOT EXISTS market_daily") and "-- the code" not in out[0] and "AUTO_ID_CACHE" not in out[0]
    assert out[1].endswith("ENGINE=InnoDB AUTO_ID_CACHE 1")                                       # ids in the order they were given
    assert out[2].startswith("CREATE OR REPLACE VIEW v")


def test_the_real_schema_splits_into_statements():
    from pathlib import Path
    out = cloud.statements((Path(__file__).resolve().parents[2] / "backend" / "sql" / "schema.sql").read_text(encoding="utf-8"))
    tables = [s for s in out if s.upper().startswith("CREATE TABLE")]
    assert len(tables) >= 35 and all(s.count("(") == s.count(")") for s in out)
    assert all(not s.rstrip().endswith(";") for s in out)


def test_a_part_is_a_month_a_value_or_the_whole_table():
    assert cloud.part_sql("market_daily") == "COALESCE(DATE_FORMAT(`trade_date`, '%Y-%m'), 'null')"
    assert cloud.part_where("market_daily", "2026-11") == ("`trade_date` >= %s AND `trade_date` < %s", ["2026-11-01", "2026-12-01"])
    assert cloud.part_where("market_daily", "2026-12")[1] == ["2026-12-01", "2027-01-01"]             # across the year's end
    assert cloud.part_where("market_daily", "null") == ("`trade_date` IS NULL", [])
    assert cloud.part_where("akd_flows", "20") == ("`window_days` = %s", ["20"])
    assert cloud.part_sql("companies") == "'all'" and cloud.part_where("companies", "all") == ("1 = 1", [])
    assert cloud.part_sql("disclosure_sentiment") == "LEFT(`disclosure_id`, 7)"
    assert cloud.part_where("disclosure_sentiment", "kap:170") == ("`disclosure_id` LIKE %s", ["kap:170%"])       # a range on the key
    assert cloud.part_where("disclosure_sentiment", "a_b%c")[1] == ["a\\_b\\%c%"]                                  # wildcards in a key are text


def test_what_changed_is_sent_what_is_gone_is_removed():
    here = {"2026-10": (100, 7), "2026-11": (120, 9), "2026-12": (5, 1), "null": (1, 3)}
    sent = {"2026-09": (90, 4), "2026-10": (100, 7), "2026-11": (119, 8)}
    assert cloud.plan(here, sent) == (["2026-11", "2026-12", "null"], ["2026-09"])                    # unchanged October stays
    assert cloud.plan(here, {}) == (["2026-10", "2026-11", "2026-12", "null"], [])
    assert cloud.plan(here, {}, since="2026-11") == (["2026-11", "2026-12", "null"], [])               # the recent months first
    assert cloud.plan({"all": (3, 1)}, {"all": (3, 1)}) == ([], [])
    assert cloud.plan({"20": (3, 1)}, {}, since="2026-11") == (["20"], [])                             # "since" is about months only


def test_nothing_personal_is_ever_read_for_the_push():
    assert snapshot.PERSONAL <= cloud.SKIP and cloud.STATE in cloud.SKIP
    assert cloud.CACHE in cloud.SKIP and cloud.SETTINGS in cloud.SKIP          # what a copy keeps for itself stays its own
    assert not set(cloud.PARTS) & cloud.SKIP


def test_without_a_cloud_database_the_daily_run_says_so_and_does_nothing(monkeypatch):
    monkeypatch.delenv("FINSENT_CLOUD_DB_HOST", raising=False)
    assert "skipped" in cloud.run()
    cfg = cloud.target_settings({"FINSENT_CLOUD_DB_HOST": " gateway.example.com ", "FINSENT_CLOUD_DB_USER": "abc.root"})
    assert cfg == {"host": "gateway.example.com", "port": 4000, "user": "abc.root", "password": "", "database": "finsent", "tls": True}
    assert cloud.target_settings({"FINSENT_CLOUD_DB_HOST": "h", "FINSENT_CLOUD_DB_TLS": "0"})["tls"] is False


def test_the_schema_is_found_in_a_checkout_and_where_the_container_mounts_it(tmp_path):
    """In the pipeline container the package is installed away from the repository: the schema
    must be found where it is mounted, not only two folders above the package."""
    import pytest

    assert cloud.schema_file({}).name == "schema.sql" and cloud.schema_file({}).is_file()             # this checkout
    mounted = tmp_path / "mounted" / "schema.sql"
    mounted.parent.mkdir()
    mounted.write_text("-- schema", encoding="utf-8")
    installed = tmp_path / "site-packages" / "finsent" / "cloud.py"                                   # no backend/ two folders up
    installed.parent.mkdir(parents=True)
    assert cloud.schema_file({"FINSENT_SCHEMA_SQL": str(mounted)}, here=installed) == mounted
    with pytest.raises(RuntimeError, match="FINSENT_SCHEMA_SQL"):
        cloud.schema_file({"FINSENT_SCHEMA_SQL": str(tmp_path / "nowhere.sql")}, here=installed)


def test_an_owner_sign_in_link_is_checked_before_it_is_written():
    """The link written from this machine has the shape the app expects: its hash is stored, never the token."""
    import hashlib

    import pytest

    token = "ab" * 32
    url, email, digest = cloud.owner_request(" https://finsent-abcd.onrender.com/ ", " Owner@Example.com ", token)
    assert (url, email) == ("https://finsent-abcd.onrender.com", "owner@example.com")
    assert digest == hashlib.sha256(token.encode()).hexdigest() and token not in digest
    for bad_url in ("http://finsent.onrender.com", "finsent.onrender.com", "https://x.example.com/path", "https://<servis-adı>.onrender.com", "bekle"):
        with pytest.raises(ValueError):
            cloud.owner_request(bad_url, "owner@example.com", token)
    for bad_mail in ("owner", "owner@", "a b@example.com"):
        with pytest.raises(ValueError):
            cloud.owner_request("https://finsent.onrender.com", bad_mail, token)
    with pytest.raises(ValueError):
        cloud.owner_request("https://finsent.onrender.com", "owner@example.com", "short")


# --------------------------------------------------------------------------- the copy's kept answers
class _Db:
    """The two tables of the cloud database this module writes besides the data: app_settings as a
    dict, api_cache as a number of rows (None = the table is not there)."""

    def __init__(self, settings=None, cache=0):
        self.settings, self.cache, self.commits, self.sql = settings, cache, 0, []

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class _Cursor:
    def __init__(self, db):
        self.db, self.row = db, None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        import pymysql

        db = self.db
        db.sql.append(sql)
        if "`app_settings`" in sql:
            if db.settings is None:
                raise pymysql.err.ProgrammingError(1146, "Table 'finsent.app_settings' doesn't exist")
            if sql.startswith("SELECT"):
                self.row = (db.settings[args[0]],) if args[0] in db.settings else None
            elif sql.startswith("INSERT"):
                db.settings[args[0]] = args[1]
            else:
                db.settings.pop(args[0], None)
            return 1
        if sql.startswith("DELETE FROM `api_cache`"):
            if db.cache is None:
                raise pymysql.err.ProgrammingError(1146, "Table 'finsent.api_cache' doesn't exist")
            n = min(100, db.cache)
            db.cache -= n
            return n
        if sql.startswith("SELECT UNIX_TIMESTAMP"):
            self.row = (1_800_000_000,)
            return 1
        raise AssertionError(sql)

    def fetchone(self):
        return self.row


def test_a_push_that_changed_something_leaves_a_new_data_version():
    """The copy serves what it kept until the data version changes: after a change the version is
    new, the kept rows are gone, and the mark of an open push is removed only when the push finished."""
    db = _Db({"data_version": "20200101000000", "push_open": "x", "invite_code": "KEEP"}, cache=1234)
    version = cloud.mark_changed(db)
    assert db.settings["data_version"] == version != "20200101000000" and len(version) == 14 and version.isdigit()
    assert db.cache == 0 and "push_open" not in db.settings and db.settings["invite_code"] == "KEEP"
    assert sum(q.startswith("DELETE FROM `api_cache`") for q in db.sql) == 14               # in pieces of 100, then one that finds nothing

    half = _Db({"push_open": "x"}, cache=None)                                               # stopped halfway; the copy never kept anything yet
    cloud.mark_changed(half, finished=False)
    assert "data_version" in half.settings and half.settings["push_open"] == "x"            # the next push announces again

    assert cloud.setting(_Db(None), "data_version") is None                                  # a database without the settings table
    assert cloud.setting(_Db({}), "data_version") is None
    assert cloud.new_version(__import__("datetime").datetime(2026, 12, 3, 19, 30, 5)) == "20261203193005"


def test_the_copys_address_is_https_or_this_machine():
    import pytest

    assert cloud.clean_url(" https://finsent-abcd.onrender.com/ ") == "https://finsent-abcd.onrender.com"
    assert cloud.clean_url("http://127.0.0.1:8090") == "http://127.0.0.1:8090"              # a test copy on this machine
    for bad in ("http://finsent-abcd.onrender.com", "https://x.example.com/path", "https://<servis-adı>.onrender.com",
                "https://user:pw@x.example.com", "finsent.onrender.com", "", None):
        assert cloud.clean_url(bad) is None
    recorded = _Db({"copy_url": "https://finsent-abcd.onrender.com"})
    assert cloud.copy_url(recorded, env={}) == "https://finsent-abcd.onrender.com"            # what the copy wrote when it started
    assert cloud.copy_url(recorded, env={"FINSENT_CLOUD_URL": "https://other.example.com/"}) == "https://other.example.com"
    assert cloud.copy_url(recorded, "https://named.example.com", env={"FINSENT_CLOUD_URL": "https://other.example.com"}) == "https://named.example.com"
    assert cloud.copy_url(_Db({"copy_url": "javascript:alert(1)"}), env={}) is None           # a value that is not an address is not used
    assert cloud.copy_url(_Db({}), env={}) is None and cloud.copy_url(None, env={}) is None
    with pytest.raises(ValueError):
        cloud.copy_url(recorded, env={"FINSENT_CLOUD_URL": "http://finsent.onrender.com"})   # a named address that is wrong is said, not skipped


def _poster(answers):
    """A stand-in for the copy: answers each POST with the next of ``answers`` and notes what was asked."""
    calls, queue = [], list(answers)

    def post(url, headers, payload):
        calls.append((url, headers, payload["path"]))
        return queue.pop(0) if queue else (200, {"kept": "stored", "ms": 7})
    return post, calls


def test_the_warm_up_waits_for_a_sleeping_host_and_asks_each_address_once():
    post, calls = _poster([(0, None), (503, None), (200, None), (200, {"kept": "stored", "ms": 1800}), (200, {"kept": "already"})])
    waits = []
    out = cloud.warm_paths("https://c.example.com", "ab" * 32, ["/api/overview", "/api/takas", "/api/funds"], post, waits.append)
    assert (out["stored"], out["already"], out["failed"]) == (2, 1, {}) and "stopped" not in out
    assert [c[2] for c in calls] == ["/api/overview"] * 4 + ["/api/takas", "/api/funds"]       # asked again only while the host woke up
    assert waits == [cloud.WAKE_WAIT] * 3 and out["ms"]["/api/overview"] == 1800
    url, headers, _ = calls[0]
    assert url == "https://c.example.com/api/warm" and headers["X-FinSent-Warm"] == "ab" * 32
    assert "finsent" in headers["User-Agent"] and "Mozilla" not in headers["User-Agent"]        # says what it is


def test_the_warm_up_stops_when_going_on_cannot_help():
    old, calls = _poster([(404, {"error": "not found"})])
    out = cloud.warm_paths("https://c.example.com", "k", list(cloud.WARM), old, lambda s: None)
    assert "before answers were kept" in out["stopped"] and len(calls) == 1 and out["stored"] == 0

    refused, calls = _poster([(403, {"error": "forbidden"})])
    assert "refused the key" in cloud.warm_paths("https://c.example.com", "k", ["/api/a", "/api/b"], refused, lambda s: None)["stopped"] and len(calls) == 1

    asleep, calls = _poster([(0, None)] * 50)
    waits = []
    out = cloud.warm_paths("https://c.example.com", "k", ["/api/a", "/api/b"], asleep, waits.append)
    assert "did not answer" in out["stopped"] and len(calls) == cloud.WAKE_TRIES and len(waits) == cloud.WAKE_TRIES - 1

    # one address that fails does not stop the others; five do
    some, calls = _poster([(200, {"kept": "stored"}), (500, {"error": "internal error"}), (400, {"error": "not an answer that is kept: /api/me"})])
    out = cloud.warm_paths("https://c.example.com", "k", ["/api/a", "/api/b", "/api/me", "/api/d"], some, lambda s: None)
    assert out["stored"] == 2 and out["failed"] == {"/api/b": "internal error", "/api/me": "not an answer that is kept: /api/me"} and "stopped" not in out
    many, calls = _poster([(200, {"kept": "stored"})] + [(500, None)] * 20)
    out = cloud.warm_paths("https://c.example.com", "k", [f"/api/{i}" for i in range(12)], many, lambda s: None)
    assert "five addresses failed" in out["stopped"] and len(out["failed"]) == 5
    moved, _ = _poster([(302, None)])
    assert "FINSENT_CLOUD_URL" in cloud.warm_paths("https://c.example.com", "k", ["/api/a"], moved, lambda s: None)["stopped"]
    # a 404 once addresses were kept: the copy runs code from before that one address (/api/viop before its deploy)
    newer, calls = _poster([(200, {"kept": "stored"}), (200, {"kept": "already"}), (404, {"error": "not found"})])
    out = cloud.warm_paths("https://c.example.com", "k", ["/api/a", "/api/b", "/api/viop", "/api/d"], newer, lambda s: None)
    assert (out["stored"], out["already"], len(calls)) == (2, 1, 4) and "stopped" not in out
    assert out["failed"] == {"/api/viop": "HTTP 404: the copy does not serve this address yet; deploy the backend"}


def test_every_warmed_address_is_one_the_app_keeps():
    """An address in WARM that the app does not keep would be computed for nothing: each must be a
    route registered as shared, written the way the warm-up door accepts it, and not a search."""
    import re
    from pathlib import Path

    routes = (Path(__file__).resolve().parents[2] / "backend" / "src" / "Routes.php").read_text(encoding="utf-8")
    shared = [re.compile("^" + re.sub(r"\\\{\w+\\\}", "[^/]+", re.escape(m)) + "$") for m in re.findall(r"\$router->shared\('([^']+)'", routes)]
    assert len(shared) >= 30 and len(set(cloud.WARM)) == len(cloud.WARM) >= 20
    assert cloud.WARM[-1] == "/api/viop"                                                         # last: a copy without it answers 404 after the others
    for address in cloud.WARM:
        path, _, query = address.partition("?")
        assert re.fullmatch(r"/api/[A-Za-z0-9_./%?&=,+:-]{1,300}", address), address          # Cache::warmPath's own test
        assert any(rx.match(path) for rx in shared), f"{path} is not a shared route"
        assert not re.search(r"(^|&)q=", query) and "interval=15m" not in query and "interval=1h" not in query and "interval=4h" not in query
    # the screener keeps the bare address and its presets only (Screener::kept): each preset is warmed, nothing else of it
    php = (Path(__file__).resolve().parents[2] / "backend" / "src" / "Services" / "Screener.php").read_text(encoding="utf-8")
    presets = re.findall(r"'([a-z0-9_=&.]+)'", php[php.index("public const PRESETS = ["):php.index("];", php.index("public const PRESETS = ["))])
    assert len(presets) >= 6
    assert sorted(a.partition("?")[2] for a in cloud.WARM if a.startswith("/api/screen")) == sorted(["", *presets])


def test_a_warm_up_writes_its_key_as_a_hash_and_removes_it(monkeypatch):
    """The copy only ever sees the key in the request; the database holds its SHA-256 and the time it
    ends, and nothing of it once the warm-up is over (also when it failed)."""
    import hashlib

    db = _Db({"copy_url": "https://finsent-abcd.onrender.com"})
    held = []                                                                                  # connections open now

    def connect(cfg):
        held.append(1)
        return db
    db.close = held.pop
    monkeypatch.setenv("FINSENT_CLOUD_DB_HOST", "gateway.example.com")
    monkeypatch.delenv("FINSENT_CLOUD_URL", raising=False)
    monkeypatch.setattr(cloud, "connect_target", connect)
    seen = {}

    def post(url, headers, payload):
        seen["during"] = db.settings.get("warm_key")
        seen["key"] = headers["X-FinSent-Warm"]
        seen["held"] = len(held)
        return 200, {"kept": "stored", "ms": 3}

    out = cloud.warm(paths=["/api/overview"], post=post, wait=lambda s: None)
    # the copy takes minutes; the cloud database drops a connection idle that long: none is held meanwhile
    assert seen["held"] == 0 and held == []
    digest, until = seen["during"].split(":")
    assert out["stored"] == 1 and out["url"] == "https://finsent-abcd.onrender.com"
    assert digest == hashlib.sha256(seen["key"].encode()).hexdigest() and seen["key"] not in seen["during"]
    assert int(until) == 1_800_000_000 + cloud.WARM_MINUTES * 60                               # by the database's clock
    assert "warm_key" not in db.settings and len(db.settings["data_version"]) == 14           # a database nobody announced a version to gets one

    def broken(url, headers, payload):
        raise RuntimeError("boom")

    import pytest
    with pytest.raises(RuntimeError):
        cloud.warm(paths=["/api/overview"], post=broken, wait=lambda s: None)
    assert "warm_key" not in db.settings and held == []

    nowhere = _Db({})
    nowhere.close = lambda: None
    monkeypatch.setattr(cloud, "connect_target", lambda cfg: nowhere)
    assert "skipped" in cloud.warm(post=post) and "warm_key" not in nowhere.settings           # the address is not known: nothing is asked


# --------------------------------------------------------------------------- a push from a source that is not the whole database
def _guarded(source, sent, **flags):
    send, drop = cloud.plan(source, sent)
    return cloud.guard(source, sent, send, drop, **flags)


def test_the_daily_push_of_a_full_database_goes_through_as_planned():
    sent = {"2026-10": (12000, 1), "2026-11": (12600, 2), "2026-12": (1800, 3)}
    grown = sent | {"2026-12": (2400, 9)}                                                             # a new day
    assert _guarded(grown, sent) == (["2026-12"], [], {})
    fewer = sent | {"2026-11": (12570, 8)}                                                            # a pair that left the most traded ones
    assert _guarded(fewer, sent) == (["2026-11"], [], {})
    assert _guarded({"2026-12": (5, 1)}, {}) == (["2026-12"], [], {})                                 # the first push ever
    assert _guarded({"all": (95, 2)}, {"all": (100, 1)}) == (["all"], [], {})                         # a table in one part, a few rows fewer


def test_the_old_end_of_a_rolling_window_may_shrink_and_go():
    """akd_daily keeps 200 days: its oldest month has fewer rows every day, then none. Legitimate
    as long as every later part is whole."""
    sent = {"2026-05": (600, 1), "2026-06": (12000, 2), "2026-07": (13000, 3), "2026-12": (1800, 4)}
    rolled = {"2026-06": (2400, 7), "2026-07": (13000, 3), "2026-12": (2400, 8)}                      # May gone, June a fifth of what it was
    assert _guarded(rolled, sent, rolling=True) == (["2026-06", "2026-12"], ["2026-05"], {})
    # only a table that is declared to roll: in any other one the same picture is history that went missing
    assert _guarded(rolled, sent) == (["2026-12"], [], {"shrunk": ["2026-06"], "gone": ["2026-05"]})
    assert "akd_daily" in cloud.ROLLING and "market_daily" not in cloud.ROLLING and "disclosures" not in cloud.ROLLING
    # and a window moves on by a month or two, not by most of the table
    year = {f"2026-{m:02d}": (4000, m) for m in range(1, 13)}
    newest = {"2026-12": (4000, 12)}
    assert _guarded(newest, year, rolling=True) == ([], [], {"gone": sorted(set(year) - set(newest))})


def test_a_source_whole_only_in_its_newest_months_does_not_remove_the_history():
    """A desktop database that was made again: complete from here on, the years before it missing
    or thin. Every part after the oldest one that is whole used to count as "the old end"."""
    year = {f"2026-{m:02d}": (12000, m) for m in range(1, 13)}
    newest = {"2026-12": (12600, 99)}                                                                 # only the newest month, and it is whole
    assert _guarded(newest, year) == (["2026-12"], [], {"gone": [f"2026-{m:02d}" for m in range(1, 12)]})
    # prices again for the last 45 days only: the months before hold crypto and US rows, no BIST
    thin = {p: ((4000, 50) if p < "2026-11" else (12000, 60)) for p in year}
    send, drop, held = _guarded(thin, year)
    assert (send, drop) == (["2026-11", "2026-12"], []) and held == {"shrunk": [f"2026-{m:02d}" for m in range(1, 11)]}
    # disclosures of two months at the source, six years in the cloud
    sent = {f"{y}-{m:02d}": (4000, y * 100 + m) for y in range(2021, 2027) for m in range(1, 13)}
    two = {"2026-11": (4000, 202611), "2026-12": (4100, 7)}
    send, drop, held = _guarded(two, sent)
    assert (send, drop) == (["2026-12"], []) and len(held["gone"]) == 70
    assert _guarded(two, sent, allow_drop=True)[1] == sorted(set(sent) - set(two))                    # the owner says the source is right


def test_what_was_held_back_fits_one_line():
    held = {"market_daily": {"shrunk": [f"2026-{m:02d}" for m in range(1, 11)]}, "disclosures": {"gone": ["2021-01", "2021-02"], "shrunk": ["2026-11"]}}
    assert cloud.held_text(held) == "disclosures: gone 2021-01, 2021-02, shrunk 2026-11; market_daily: shrunk 2026-01, 2026-02, 2026-03 … (10)"


def test_an_empty_source_removes_nothing():
    sent = {"2026-11": (12600, 2), "2026-12": (1800, 3)}
    assert _guarded({}, sent) == ([], [], {"gone": ["2026-11", "2026-12"]})                           # the machine that never ran the pipeline
    assert _guarded({}, {"all": (40, 1)}) == ([], [], {"gone": ["all"]})
    assert _guarded({}, sent, allow_drop=True) == ([], ["2026-11", "2026-12"], {})                    # the owner says the source is right


def test_an_older_or_half_filled_source_does_not_replace_what_it_lacks():
    sent = {"2026-10": (12000, 1), "2026-11": (12600, 2), "2026-12": (1800, 3)}
    stale = {"2026-10": (12000, 1), "2026-11": (3000, 7)}                                             # loaded from a snapshot of 7 November
    assert _guarded(stale, sent) == ([], [], {"shrunk": ["2026-11"], "gone": ["2026-12"]})
    assert _guarded(stale, sent, force=True) == (["2026-11"], [], {"gone": ["2026-12"]})
    assert _guarded(stale, sent, allow_drop=True, force=True) == (["2026-11"], ["2026-12"], {})
    hole = {"2026-10": (12000, 1), "2026-11": (3000, 7), "2026-12": (2400, 9)}                        # current again, a hole behind it
    assert _guarded(hole, sent) == (["2026-12"], [], {"shrunk": ["2026-11"]})
    no_world = {"2026-10": (5000, 5), "2026-11": (5200, 6), "2026-12": (700, 7)}                      # every month without two of the three markets
    assert _guarded(no_world, sent) == ([], [], {"shrunk": ["2026-10", "2026-11", "2026-12"]})
    assert _guarded({"all": (700, 2)}, {"all": (1800, 1)}) == ([], [], {"shrunk": ["all"]})           # a table in one part, most of it gone
    undated = {"2026-12": (1800, 3)}                                                                  # rows without a date got one: not judged
    assert _guarded(undated, {"2026-12": (1800, 3), "null": (4, 1)}) == ([], ["null"], {})


def test_a_database_is_never_pushed_to_itself(monkeypatch):
    from dataclasses import replace

    from finsent.config import get_settings

    same = cloud.same_endpoint
    assert same({"host": "localhost", "port": 3307, "database": "finsent"}, {"host": "127.0.0.1", "port": 3307, "database": "FinSent"})
    assert same({"host": "Gateway01.EU.example.com.", "port": 4000, "database": "finsent"}, {"host": "gateway01.eu.example.com", "port": "4000", "database": "finsent"})
    assert not same({"host": "127.0.0.1", "port": 3307, "database": "finsent"}, {"host": "127.0.0.1", "port": 4000, "database": "finsent"})
    assert not same({"host": "127.0.0.1", "port": 3307, "database": "finsent"}, {"host": "127.0.0.1", "port": 3307, "database": "test"})
    assert not same({"host": "mysql", "port": 3306, "database": "finsent"}, {"host": "gateway.example.com", "port": 4000, "database": "finsent"})

    def no_connection(*args, **kwargs):
        raise AssertionError("refused before any connection is opened")
    monkeypatch.setattr(cloud, "connect_source", no_connection)
    monkeypatch.setattr(cloud, "connect_target", no_connection)
    for name, value in (("HOST", "gateway.example.com"), ("PORT", "4000"), ("NAME", "finsent"), ("USER", "u"), ("PASSWORD", "")):
        monkeypatch.setenv(f"FINSENT_CLOUD_DB_{name}", value)
    writer = replace(get_settings(), mysql_host="gateway.example.com", mysql_port=4000, mysql_database="finsent")     # the always-on host's settings
    for dry_run in (False, True):
        try:
            cloud.push(writer, dry_run=dry_run)
            raise AssertionError("pushed a database to itself")
        except cloud.Refused as exc:
            assert "itself" in str(exc)


class _Plain:
    """A connection that answers every statement with ``rows`` and keeps what it was asked."""

    def __init__(self, rows=()):
        self.rows, self.sql, self.closed = list(rows), [], False

    def cursor(self, *args):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        self.sql.append(sql)
        return 0

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def test_a_source_without_prices_is_refused_before_anything_is_touched(monkeypatch):
    from dataclasses import replace

    from finsent.config import get_settings

    src, dst = _Plain(rows=[]), _Plain()                                           # market_daily is there and empty
    monkeypatch.setattr(cloud, "connect_source", lambda settings: src)
    monkeypatch.setattr(cloud, "connect_target", lambda cfg: dst)
    monkeypatch.setattr(cloud, "same_database", lambda a, b: False)
    monkeypatch.setenv("FINSENT_CLOUD_DB_HOST", "gateway.example.com")
    home = replace(get_settings(), mysql_host="127.0.0.1", mysql_port=3307, mysql_database="finsent")
    for flags in ({}, {"allow_drop": True, "force": True}, {"dry_run": True}):     # no flag talks it into it
        try:
            cloud.push(home, **flags)
            raise AssertionError("pushed an empty source")
        except cloud.Refused as exc:
            assert "no prices" in str(exc)
    assert dst.sql == [] and src.closed and dst.closed                             # nothing was asked of the cloud database, not even its state table


def test_the_latest_quotes_are_a_databases_own():
    assert cloud.LIVE == "market_live" and cloud.LIVE in cloud.SKIP                # never read for a push
    assert cloud.LIVE not in snapshot.TABLES and cloud.LIVE not in cloud.PARTS     # and not in a published snapshot
    schema = cloud.schema_file().read_text(encoding="utf-8")
    assert sum(s.startswith("CREATE TABLE IF NOT EXISTS market_live") for s in cloud.statements(schema)) == 1    # but made over there with the others
