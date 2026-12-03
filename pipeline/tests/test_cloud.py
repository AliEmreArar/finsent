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
