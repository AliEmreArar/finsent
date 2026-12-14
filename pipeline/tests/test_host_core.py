"""The host's own framework (host.py, cloud.py, timecheck.py, scripts/server): the dispatcher of
the jobs that live in modules, the one data version for everything that waited, the source locks,
the writer mark and the refused push, the schema step, the clock, the schedule."""
import fcntl
import json
import os
import re
import sys
import types
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from finsent import cloud, host, mysql_sink, quality, timecheck
from finsent.config import Settings
from finsent.storage import Lake

from .serving import Serving

SERVER = Path(__file__).resolve().parents[2] / "scripts" / "server"
NOW = datetime(2026, 12, 7, 19, 10)
DDL = """
CREATE TABLE app_settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE api_cache (k TEXT PRIMARY KEY, stamp TEXT, body TEXT);
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A folder lake and a stand-in serving database with the settings table."""
    settings = replace(Settings(), lake_dir=str(tmp_path / "lake"))
    db = Serving(DDL)
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    monkeypatch.setenv("FINSENT_WRITER_NAME", "sunucu")
    monkeypatch.delenv("FINSENT_CLOUD_DB_HOST", raising=False)
    lake = Lake(settings)
    host.save_state(lake, host.load_state(lake) | {"target": host.target_id(settings)})       # as after a bootstrap for this database
    return settings, db, lake


# --------------------------------------------------------------------------- the dispatcher
def test_a_job_whose_module_is_missing_fails_alone_and_says_which_file(monkeypatch):
    monkeypatch.setitem(host.MODULE_JOBS, "x-now", ("host_not_written_yet", "discover"))
    out = host.run_job("x-now", Settings(), NOW)
    assert out == {"ok": False, "error": "the job x-now is not on this host yet: pipeline/finsent/host_not_written_yet.py is missing"}
    module = types.ModuleType("finsent.host_half_written")
    monkeypatch.setitem(sys.modules, "finsent.host_half_written", module)
    monkeypatch.setitem(host.MODULE_JOBS, "x-now", ("host_half_written", "discover"))
    assert "has no function discover" in host.run_job("x-now", Settings(), NOW)["error"]
    module.discover = lambda settings, now: {"ok": True, "names": 7, "at": str(now)}
    assert host.run_job("x-now", Settings(), NOW) == {"ok": True, "names": 7, "at": "2026-12-07 19:10:00"}
    module.discover = lambda settings, now: None
    assert host.run_job("x-now", Settings(), NOW)["ok"] is False                             # a job answers with a result, always


def test_every_module_job_is_a_job_with_a_line_in_the_wrapper_and_the_crontab():
    assert set(host.MODULE_JOBS) <= set(host.JOBS)
    assert set(host.MODULE_JOBS) == {"research", "research-weekly", "gold", "funds-returns", "funds-reports", "financials", "viop", "x-now", "follow",
                                     "bots", "watch"}
    wrapper = (SERVER / "finsent-job.sh").read_text(encoding="utf-8")
    table = dict(re.findall(r'^\s+([a-z|-]+)\)\s+LOCKS="([a-z ]*)";', wrapper, re.M))
    locks = {job: spec.split() for names, spec in table.items() for job in names.split("|")}
    assert set(locks) == set(host.JOBS)
    order = ["kap", "feed", "tefas", "yahoo", "binance", "models"]                            # one order for all: no two jobs can wait for each other
    for job, names in locks.items():
        assert names == sorted(names, key=order.index), job
    assert locks["research"] == ["models"] and locks["funds-returns"] == ["tefas"] and locks["funds-reports"] == ["kap", "feed"]
    assert locks["x-now"] == locks["follow"] == locks["bots"] == locks["watch"] == locks["financials"] == []     # financials: nobody else asks its sources
    assert locks["viop"] == ["yahoo"]                                                         # BIST 30's close; given back after the one request
    limits = {job: int(limit) for names, limit in re.findall(r'^\s+([a-z|-]+)\)\s+LOCKS=.*?LIMIT=(\d+)', wrapper, re.M) for job in names.split("|")}
    assert (limits["research"], limits["research-weekly"], limits["gold"], limits["funds-returns"], limits["funds-reports"], limits["x-now"],
            limits["follow"], limits["bots"], limits["watch"], limits["financials"], limits["viop"]) == (1800, 3600, 900, 600, 9000, 900, 900, 1800, 60, 3600,
                                                                                                         1800)
    # held back on the local target: what costs money or asks a feed; the free ones run there too
    gate = re.search(r'if \[ "\$FINSENT_TARGET" != "cloud" \].*?\n\s+([a-z|-]+)\)\n', wrapper, re.S).group(1).split("|")
    assert set(gate) == {"kap-now", "evening", "morning", "x-now", "funds-returns", "funds-reports", "financials", "viop", "follow", "bots"}
    # a job that is fed by another waits for it, and only for jobs that exist
    after = {job: names.split() for job, names in re.findall(r'^\s+([a-z-]+)\)\s+LOCKS=.*?AFTER="([a-z -]*)"', wrapper, re.M)}
    assert after["research"] == ["daily-bist"] and "research" in after["evening"] and set(sum(after.values(), [])) <= set(host.JOBS)
    # the wait takes the other job's run lock for an instant: the two never start in the same minute
    cron = (SERVER / "crontab.txt").read_text(encoding="utf-8")
    starts: dict[str, set] = {}
    for line in (l.split() for l in cron.splitlines() if l.strip() and not l.startswith("#")):
        starts.setdefault(line[6], set()).add((line[0], line[1]))
    for job, feeders in after.items():
        for feeder in feeders:
            assert all(m.isdigit() and h.isdigit() for m, h in starts[job] | starts[feeder]), (job, feeder)      # single minutes, comparable as written
            assert not starts[job] & starts[feeder], (job, feeder)


def test_the_crontab_holds_the_whole_schedule():
    cron = (SERVER / "crontab.txt").read_text(encoding="utf-8")
    lines = [re.split(r"\s+", line.strip()) for line in cron.splitlines() if line.strip() and not line.startswith("#")]
    # bots-live is the live bots' daemon (host_live.py), started every minute; not a job of host.py (test_host_live.py)
    assert all(line[5] == "@JOB@" and line[6] in (*host.JOBS, "bots-live") and line[7:] in ([], ["--if-not-done"]) for line in lines)
    at = lambda job, opt=(): [tuple(l[:5]) for l in lines if l[6] == job and tuple(l[7:]) == tuple(opt)]  # noqa: E731
    assert at("research") == [("58", "18", "*", "*", "1-5")] and at("research", ["--if-not-done"]) == [("50", "20", "*", "*", "1-5")]
    assert at("research-weekly") == [("30", "4", "*", "*", "6")] and at("gold") == [("40", "8", "*", "*", "2-6")]
    assert at("funds-returns") == [("20", "11", "*", "*", "1-5"), ("40", "19", "*", "*", "1-5")]
    assert at("funds-reports") == [("30", "0", "*", "*", "2-6")] and at("x-now") == [("45", "12", "*", "*", "1-5")]
    assert at("follow") == [("15", "20", "*", "*", "1-5")] and at("watch") == [("5", "*", "*", "*", "*")]
    assert at("financials") == [("20", "22", "*", "*", "*")]                                  # every evening: companies file at weekends too
    assert at("viop") == [("25", "20", "*", "*", "1-5")] and at("viop", ["--if-not-done"]) == [("55", "21", "*", "*", "1-5")]   # the bulletin at 20:00
    assert at("evening") == [("10", "19", "*", "*", "1-5")] and at("evening", ["--if-not-done"]) == [("30", "21", "*", "*", "1-5")]
    assert at("kap-now") == [("*/15", "7-23", "*", "*", "*"), ("10", "0-6", "*", "*", "*")]   # every day of the week; hourly at night
    assert ("0,15,30,45", "18", "*", "*", "1-5") in at("live-bist")                          # 18:45: the closing price for certain
    # a job that decides by "which day is it" never starts in the five minutes before or after midnight (the machine's clock is not exact)
    day_jobs = set(host.JOBS) - {"live-us", "live-crypto", "live-instrument", "bootstrap"}
    for line in (l for l in lines if l[6] in day_jobs):
        minutes = {0, 15, 30, 45} if line[0] == "*/15" else {int(m) for m in line[0].split(",")}
        hours = set(range(24)) if line[1] == "*" else {h for part in line[1].split(",") for h in
                                                       (range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1))}
        assert not (23 in hours and max(minutes) >= 55) and not (0 in hours and min(minutes) < 5), line


# --------------------------------------------------------------------------- one version for everything that waited
def test_a_job_without_a_version_of_its_own_marks_one_as_owed_and_the_next_version_takes_the_marks(box):
    settings, db, lake = box
    assert host.waiting(lake) == [] and host.pending(lake) == {}
    first = host.mark_pending(lake, "research", now=NOW)
    host.mark_pending(settings, "funds-returns", now=NOW + timedelta(minutes=30))             # the settings open the same lake
    host.mark_pending(lake, "research", now=NOW + timedelta(minutes=31))                      # a second run of the same job
    assert first.startswith("state/pending/20261207T191000-") and first.endswith("-research.json")
    assert host.waiting(lake) == ["funds-returns", "research"] and len(host.pending(lake)) == 3
    with pytest.raises(ValueError):
        host.mark_pending(lake, "")
    version = host.mark_now(settings, lake)
    assert version == cloud.setting(db, cloud.VERSION_KEY) and host.pending(lake) == {} and lake.list_keys(host.PENDING_PREFIX) == []


def test_a_mark_that_arrives_while_the_version_is_left_stays_for_the_next(box, monkeypatch):
    settings, db, lake = box
    host.mark_pending(lake, "research", now=NOW)
    real = cloud.mark_changed

    def slow(conn, finished=True):
        host.mark_pending(lake, "funds-returns", now=NOW + timedelta(minutes=1))            # its rows may be younger than the version
        return real(conn, finished)
    monkeypatch.setattr(cloud, "mark_changed", slow)
    host.mark_now(settings, lake)
    assert host.waiting(lake) == ["funds-returns"]


def test_the_flag_of_the_earlier_kap_now_counts_and_is_cleared(box):
    settings, db, lake = box
    state = host.load_state(lake)
    host.save_state(lake, state | {"mark_pending": True})
    assert host.waiting(lake) == ["kap-now"]
    host.mark_now(settings, lake)
    assert host.waiting(lake) == [] and host.load_state(lake)["mark_pending"] is False


def test_announce_leaves_one_version_for_its_own_work_or_for_what_waited_and_warms_after_it(box, monkeypatch):
    settings, db, lake = box
    ran = []
    monkeypatch.setattr(host, "warm_copy", lambda: ran.append("warm") or {"stored": 25})
    out = {"ok": True}
    host.announce(out, settings, lake, wrote=False)
    assert out == {"ok": True} and not ran and cloud.setting(db, cloud.VERSION_KEY) is None  # nothing written, nothing waiting: no version
    host.mark_pending(lake, "gold", now=NOW)
    host.announce(out, settings, lake, wrote=False)
    assert out["mark"]["also_for"] == ["gold"] and out["mark"]["data_version"] == cloud.setting(db, cloud.VERSION_KEY) and ran == ["warm"]
    assert host.waiting(lake) == []
    out = {"ok": True}
    host.announce(out, settings, lake, wrote=True)
    assert "also_for" not in out["mark"] and ran == ["warm", "warm"]

    def no_version(s, lake=None):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(host, "mark_now", no_version)
    out = {"ok": True}
    host.announce(out, settings, lake, wrote=True)
    assert out["ok"] is False and "warm" not in out and ran == ["warm", "warm"]              # no new version: nothing to warm


def test_the_morning_and_the_nightly_world_job_leave_the_version_others_wait_for(box, monkeypatch):
    from finsent import akd, daily, takas

    settings, db, lake = box
    monkeypatch.setattr(host, "warm_copy", lambda: {"stored": 25})
    monkeypatch.setattr(takas, "run", lambda s, day: {"fetched": 0, "serving": {"changed": False}})
    monkeypatch.setattr(akd, "run", lambda s, day: {"sessions": [], "serving": {"changed": False}})
    assert "mark" not in host.morning(settings, date(2026, 12, 8))
    host.mark_pending(lake, "gold", now=NOW)
    out = host.morning(settings, date(2026, 12, 8))
    assert out["ok"] and out["mark"]["also_for"] == ["gold"] and out["warm"]["stored"] == 25 and host.waiting(lake) == []
    monkeypatch.setattr(daily, "run", lambda s, markets, mark=True: {"ok": True, "changed": False})
    assert "mark" not in host.run_job("daily-world", settings)
    host.mark_pending(lake, "funds-reports", now=NOW)
    out = host.run_job("daily-world", settings)
    assert out["mark"]["also_for"] == ["funds-reports"] and out["warm"]["stored"] == 25


# --------------------------------------------------------------------------- X in the evening
def test_the_evening_asks_the_x_module_when_it_is_there_and_the_fixed_watchlist_when_not(monkeypatch):
    settings, day = Settings(), date(2026, 12, 7)
    monkeypatch.setattr(host, "social_now", lambda s, d: {"symbols": 10, "from": "social_now", "day": str(d)})
    monkeypatch.setitem(sys.modules, "finsent.host_social", None)                             # not on this host
    assert host.social_evening(settings, day, NOW)["from"] == "social_now"
    module = types.ModuleType("finsent.host_social")
    module.evening = lambda s, now: {"ok": True, "trending": 12, "read": 5, "now": str(now)}
    monkeypatch.setitem(sys.modules, "finsent.host_social", module)
    assert host.social_evening(settings, day, NOW) == {"ok": True, "trending": 12, "read": 5, "now": "2026-12-07 19:10:00"}


# --------------------------------------------------------------------------- the source locks
def test_a_job_gives_a_source_lock_back_before_it_ends(tmp_path, monkeypatch):
    assert host.lock_fds("kap:10 feed:11 ") == {"kap": 10, "feed": 11} and host.lock_fds("") == {} and host.lock_fds("x kap:a :3") == {}
    path = tmp_path / "source-kap.lock"
    held = os.open(path, os.O_WRONLY | os.O_CREAT)                                            # what the wrapper does: open, lock, leave open
    fcntl.flock(held, fcntl.LOCK_EX)
    other = os.open(path, os.O_WRONLY)
    with pytest.raises(BlockingIOError):
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)                                     # kap-now would wait here
    monkeypatch.setenv("FINSENT_LOCK_FDS", f"kap:{held} feed:999 ")
    assert host.release_lock("tefas") is False                                                # not one this job holds
    assert host.release_lock("kap") is True and os.environ["FINSENT_LOCK_FDS"] == "feed:999"
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)                                         # free for the others now
    assert host.release_lock("kap") is False                                                  # once
    assert host.release_lock("feed") is False                                                 # a descriptor that is not open: said, not raised
    os.close(held), os.close(other)


def test_the_wrapper_hands_its_locks_to_the_job_and_the_job_can_free_one(tmp_path):
    """The real thing in miniature: a shell takes a lock the way finsent-job.sh does, a child frees it, a third party gets it."""
    import subprocess

    lock = tmp_path / "source-kap.lock"
    script = f'''
exec {{fd}}>"{lock}"
flock -w 1 "$fd" || exit 9
export FINSENT_LOCK_FDS="kap:$fd "
timeout --signal=TERM --kill-after=30 60 "{sys.executable}" -c "from finsent import host; import sys; sys.exit(0 if host.release_lock('kap') else 7)" || exit $?
flock -n "{lock}" true || exit 8         # another process takes it while this shell still holds the descriptor
'''
    done = subprocess.run(["bash", "-c", script], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


# --------------------------------------------------------------------------- the writer mark
def test_the_writer_mark_keeps_since_and_renews_seen():
    t = datetime(2026, 12, 7, 16, 5)
    first = cloud.read_writer(cloud.writer_value("sunucu", t))
    assert first == {"host": "sunucu", "since": "2026-12-07 16:05:00", "seen": "2026-12-07 16:05:00"}
    later = cloud.read_writer(cloud.writer_value("sunucu", t + timedelta(hours=1), first))
    assert later["since"] == "2026-12-07 16:05:00" and later["seen"] == "2026-12-07 17:05:00"
    other = cloud.read_writer(cloud.writer_value("masaustu", t + timedelta(hours=2), later))
    assert other["since"] == "2026-12-07 18:05:00"                                            # a new writer starts its own "since"
    assert cloud.read_writer(None) is None and cloud.read_writer("x") is None and cloud.read_writer('{"host": ""}') is None
    assert cloud.read_writer("[1]") is None
    assert cloud.machine_name({"FINSENT_WRITER_NAME": " sunucu "}) == "sunucu" and cloud.machine_name({})


def test_a_push_is_refused_while_another_machine_is_the_fresh_writer():
    t = datetime(2026, 12, 7, 16, 5)
    mark = cloud.read_writer(cloud.writer_value("sunucu", t))
    blocked = cloud.other_writer
    assert blocked(None, "masaustu", t) is None                                               # no mark: the desktop pushes as before
    assert blocked(mark, "sunucu", t + timedelta(days=30)) is None                            # its own mark never blocks it
    why = blocked(mark, "masaustu", t + timedelta(days=2, hours=23))
    assert why and "sunucu" in why and "Nothing was sent" in why and "--force" in why and "FINSENT_CLOUD_DB_HOST" in why
    assert why.isascii()                                                                      # the log line of the DAG task: plain English
    assert blocked(mark, "masaustu", t + timedelta(days=3, minutes=1)) is None                # the host has been quiet for three days: let through
    assert blocked(mark, "masaustu", t - timedelta(minutes=3)) is not None                    # a clock a little behind: still fresh
    assert blocked({"host": "sunucu", "seen": "?"}, "masaustu", t) is not None                # unreadable: better one refusal too many
    assert blocked(mark, "masaustu", t + timedelta(days=5), fresh_days=7) is not None


class _Stop(Exception):
    pass


def _push_setup(monkeypatch, db):
    monkeypatch.setattr(cloud, "connect_source", lambda settings: Serving("CREATE TABLE market_daily (symbol TEXT); INSERT INTO market_daily VALUES ('THYAO');"))
    monkeypatch.setattr(cloud, "connect_target", lambda cfg: db)
    monkeypatch.setattr(cloud, "same_database", lambda a, b: False)
    monkeypatch.setenv("FINSENT_CLOUD_DB_HOST", "gateway.example.com")

    def stop(conn):
        raise _Stop("the checks were passed")
    monkeypatch.setattr(cloud, "ensure_state", stop)
    return replace(Settings(), mysql_host="127.0.0.1", mysql_port=3307, mysql_database="finsent")


def test_cloud_push_reads_the_mark_before_it_touches_anything(monkeypatch):
    db = Serving(DDL)
    home = _push_setup(monkeypatch, db)
    monkeypatch.setenv("FINSENT_WRITER_NAME", "masaustu")
    with pytest.raises(_Stop):
        cloud.push(home)                                                                      # no mark: as before
    cloud.set_setting(db, cloud.WRITER_KEY, cloud.writer_value("sunucu", datetime(2025, 11, 20, 15, 5)))      # an hour before the database's "now"
    asked = len(db.statements)
    with pytest.raises(cloud.NotWriter) as refused:
        cloud.push(home)
    assert "sunucu" in str(refused.value) and isinstance(refused.value, cloud.Refused)
    assert not [s for s in db.statements[asked:] if not s.lstrip().upper().startswith("SELECT")]              # only read
    with pytest.raises(_Stop):
        cloud.push(home, force=True)                                                          # the owner's override
    with pytest.raises(_Stop):
        cloud.push(home, dry_run=True)                                                        # a dry run changes nothing: it goes on and says so
    monkeypatch.setenv("FINSENT_WRITER_NAME", "sunucu")
    with pytest.raises(_Stop):
        cloud.push(home)                                                                      # the writer itself is not blocked by its own mark
    cloud.set_setting(db, cloud.WRITER_KEY, cloud.writer_value("sunucu", datetime(2025, 11, 16, 15, 5)))      # four days quiet
    monkeypatch.setenv("FINSENT_WRITER_NAME", "masaustu")
    with pytest.raises(_Stop):
        cloud.push(home)


def test_the_command_line_adds_what_to_do_in_turkish_and_the_dag_task_gets_plain_english(monkeypatch, capsys):
    from finsent import cli

    why = cloud.other_writer({"host": "sunucu", "since": "2026-12-07 16:05:00", "seen": "2026-12-07 16:05:00"}, "masaustu", datetime(2026, 12, 7, 17, 0))

    def refuse(*args, **kwargs):
        raise cloud.NotWriter(why)
    monkeypatch.setattr(cloud, "push", refuse)
    with pytest.raises(SystemExit) as stop:
        cli.main(["cloud-push"])
    text = str(stop.value)
    assert why in text and "Bulut veritabanını artık sunucu yazıyor" in text and "FINSENT_CLOUD_DB_HOST" in text and "--force" in text
    with pytest.raises(cloud.NotWriter) as raised:                                            # what the DAG's cloud_push task sees (cloud.run)
        cloud.run()
    assert str(raised.value) == why and str(raised.value).isascii()
    dag = (Path(__file__).resolve().parents[2] / "airflow" / "dags" / "finsent_ingest.py").read_text(encoding="utf-8")
    assert 'getattr(cloud, "NotWriter", ())' in dag and "AirflowFailException(f\"cloud push refused" in dag


def test_the_host_leaves_its_mark_and_never_takes_a_fresh_one_from_another_machine_by_itself(box, monkeypatch):
    settings, db, lake = box
    out = host.claim_writer(db)
    assert out == {"ok": True, "writer": "sunucu", "since": "2025-11-20 16:10:00", "seen": "2025-11-20 16:10:00"}
    db.utc_now = "2025-11-20 17:10:00"                                                        # an hour later, by the database's clock
    out = host.claim_writer(db)
    assert out["since"] == "2025-11-20 16:10:00" and out["seen"] == "2025-11-20 17:10:00"
    monkeypatch.setenv("FINSENT_WRITER_NAME", "ikinci")
    out = host.claim_writer(db)
    assert out["ok"] is False and out["writer"] == "sunucu" and "bootstrap" in out["error"]
    assert cloud.read_writer(cloud.setting(db, cloud.WRITER_KEY))["host"] == "sunucu"         # left alone
    out = host.claim_writer(db, takeover=True)                                                # bootstrap, by the owner's hand
    assert out["ok"] and out["writer"] == "ikinci" and out["before"] == "sunucu" and out["since"] == "2025-11-20 17:10:00"
    db.utc_now = "2025-11-24 17:10:01"
    monkeypatch.setenv("FINSENT_WRITER_NAME", "sunucu")
    assert host.claim_writer(db)["ok"]                                                        # the other one went quiet: this host writes again


# --------------------------------------------------------------------------- the schema step
SCHEMA = """SET NAMES utf8mb4;
CREATE DATABASE IF NOT EXISTS finsent;
USE finsent;

CREATE TABLE IF NOT EXISTS companies (
    symbol VARCHAR(12) NOT NULL PRIMARY KEY    -- the ticker
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS `Social_Trending` (
    id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(12) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS host_things (k VARCHAR(8) PRIMARY KEY) ENGINE=InnoDB;
CREATE TABLE unsafe_one (k INT);
ALTER TABLE companies ADD COLUMN title VARCHAR(255) NULL;
"""


def test_only_the_tables_the_database_lacks_are_selected_and_never_an_alter():
    stmts = cloud.statements(SCHEMA)
    missing = host.missing_tables(stmts, {"COMPANIES", "other_table"})
    assert [t for t, _ in missing] == ["Social_Trending", "host_things"]                      # names compare without case
    assert all(s.startswith("CREATE TABLE IF NOT EXISTS") for _, s in missing)                # no ALTER, nothing without IF NOT EXISTS
    assert host.missing_tables(stmts, {"companies", "social_trending", "host_things"}) == []
    assert host.missing_tables(stmts + stmts, set())[0][0] == "companies" and len(host.missing_tables(stmts + stmts, set())) == 3


class _Schema:
    """A connection that lists ``tables`` and keeps the statements it is given."""

    def __init__(self, tables, version):
        self.tables, self.version, self.sql = tables, version, []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        self.sql.append(sql)

    def fetchall(self):
        return [(t, self.version) for t in self.tables]

    def commit(self):
        pass


def test_the_schema_step_asks_once_and_creates_only_what_is_missing(tmp_path):
    path = tmp_path / "schema.sql"
    path.write_text(SCHEMA, encoding="utf-8")
    conn = _Schema(["companies"], "8.0.11-TiDB-v7.5.2-serverless")
    out = host.ensure_schema(conn, path)
    assert out == {"tables": 3, "created": ["Social_Trending", "host_things"]}
    assert len(conn.sql) == 3 and "information_schema.tables" in conn.sql[0]
    assert conn.sql[1].endswith("AUTO_ID_CACHE 1") and "the ticker" not in "".join(conn.sql)  # the distributed database keeps ids in order
    conn = _Schema(["companies", "host_things"], "8.0.36")
    out = host.ensure_schema(conn, path)
    assert out["created"] == ["Social_Trending"] and "AUTO_ID_CACHE" not in conn.sql[1]       # plain MySQL does not know that option
    conn = _Schema(["companies", "host_things", "social_trending"], "8.0.36")
    assert host.ensure_schema(conn, path) == {"tables": 3, "created": []} and len(conn.sql) == 1


def test_the_real_schema_file_yields_one_statement_a_table():
    stmts = cloud.statements(cloud.schema_file().read_text(encoding="utf-8"))
    tables = [t for t, _ in host.missing_tables(stmts, set())]
    assert len(tables) == len(set(tables)) >= 40 and {"companies", "market_daily", "app_settings", "disclosures"} <= set(tables)
    assert host.missing_tables(stmts, set(tables)) == []


def test_housekeeping_renews_the_mark_every_run_and_looks_at_the_schema_once_a_day_or_when_it_changed(box, tmp_path, monkeypatch):
    settings, db, lake = box
    path = tmp_path / "schema.sql"
    path.write_text(SCHEMA, encoding="utf-8")
    monkeypatch.setattr(cloud, "schema_file", lambda: path)
    looked = []
    monkeypatch.setattr(host, "ensure_schema", lambda conn: looked.append(1) or {"tables": 3, "created": ["host_things"] if len(looked) == 1 else []})
    out = host.housekeeping(settings, NOW, lake)
    assert out == {"writer": "sunucu", "tables_created": ["host_things"], "ok": True} and looked == [1]
    assert host.housekeeping(settings, NOW + timedelta(hours=1), lake) == {"writer": "sunucu", "ok": True} and looked == [1]      # the same day: not again
    host.housekeeping(settings, NOW + timedelta(days=1), lake)
    assert looked == [1, 1]                                                                   # the next day: once
    path.write_text(SCHEMA + "\nCREATE TABLE IF NOT EXISTS later_one (k INT);\n", encoding="utf-8")
    host.housekeeping(settings, NOW + timedelta(days=1, hours=1), lake)
    assert looked == [1, 1, 1]                                                                # the file changed: at once
    monkeypatch.setenv("FINSENT_WRITER_NAME", "ikinci")
    out = host.housekeeping(settings, NOW + timedelta(days=1, hours=2), lake)
    assert out["ok"] is False and out["writer"] == "NOT this host: sunucu"                    # two hosts: said every hour, nothing taken


def test_a_host_that_was_not_bootstrapped_for_this_database_leaves_no_mark(box, monkeypatch):
    settings, db, lake = box
    monkeypatch.setattr(host, "ensure_schema", lambda conn: {"tables": 3, "created": []})
    host.save_state(lake, host.load_state(lake) | {"target": "another-database"})
    out = host.housekeeping(settings, NOW, lake)
    assert out["ok"] and "bootstrap has not run" in out["writer"] and cloud.setting(db, cloud.WRITER_KEY) is None
    host.save_state(lake, host.load_state(lake) | {"target": host.target_id(settings)})
    assert host.housekeeping(settings, NOW, lake)["writer"] == "sunucu" and cloud.read_writer(cloud.setting(db, cloud.WRITER_KEY))["host"] == "sunucu"


def test_the_watch_job_keeps_house_even_when_its_module_is_missing(box, monkeypatch):
    settings, db, lake = box
    monkeypatch.setattr(host, "ensure_schema", lambda conn: {"tables": 3, "created": []})
    monkeypatch.setitem(host.MODULE_JOBS, "watch", ("host_not_written_yet", "run"))
    out = host.run_job("watch", settings, NOW)
    assert out["ok"] is False and "not on this host yet" in out["error"] and out["writer"] == "sunucu"
    assert cloud.read_writer(cloud.setting(db, cloud.WRITER_KEY))["host"] == "sunucu"         # the heartbeat was left all the same
    module = types.ModuleType("finsent.host_watch_stub")
    module.run = lambda s, now: {"ok": True, "sets": 14}
    monkeypatch.setitem(sys.modules, "finsent.host_watch_stub", module)
    monkeypatch.setitem(host.MODULE_JOBS, "watch", ("host_watch_stub", "run"))
    assert host.run_job("watch", settings, NOW) == {"writer": "sunucu", "ok": True, "sets": 14}

    def broken(settings, now, lake=None):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(host, "housekeeping", broken)
    out = host.run_job("watch", settings, NOW)
    assert out["ok"] is False and out["sets"] == 14 and "went away" in out["housekeeping"]


def test_the_status_table_says_who_writes_what_waits_and_how_the_clock_is():
    lines = host.host_lines({"name": "sunucu", "writer": {"host": "sunucu", "since": "2026-12-07 16:05:00", "seen": "2026-12-08 09:05:00"},
                             "waiting": ["gold", "research"], "clock": {"ahead_s": 131.4, "at": "2026-12-08 09:00:03"}})
    text = "\n".join(lines)
    assert "bu sunucu (sunucu)" in text and "gold, research" in text and "131 sn ileride" in text and "{" not in text
    text = "\n".join(host.host_lines({"name": "sunucu", "writer": {"host": "masaustu", "seen": "2026-12-08 09:05:00"}, "waiting": [],
                                      "clock": {"ahead_s": -4.0, "at": "2026-12-08 09:00:03"}}))
    assert "BAŞKA BİR MAKİNE: masaustu" in text and "Sürüm bekleyen           yok" in text and "doğru" in text
    assert "işaret yok" in "\n".join(host.host_lines({"name": "sunucu", "writer": None})) and host.host_lines(None) == []
    assert "makine saati 131 sn ileride" in host._note({"ok": True, "changed": False, "clock_ahead_s": 131})


# --------------------------------------------------------------------------- the clock
def test_the_clock_is_read_from_the_date_of_an_answer():
    utc = lambda *a: datetime(*a, tzinfo=timezone.utc)  # noqa: E731
    assert timecheck.http_date("Sun, 06 Dec 2026 10:38:11 GMT") == utc(2026, 12, 6, 10, 38, 11)
    assert timecheck.http_date(None) is None and timecheck.http_date("yesterday") is None and timecheck.http_date("") is None
    received = utc(2026, 12, 6, 10, 40, 23)
    assert timecheck.offset_s("Sun, 06 Dec 2026 10:38:11 GMT", received) == 131.5            # this machine is ahead
    assert timecheck.offset_s("Sun, 06 Dec 2026 10:38:11 GMT", received, age="60") == 71.5    # an answer from a cache: made a minute earlier
    assert timecheck.offset_s("Sun, 06 Dec 2026 10:38:11 GMT", received, age="x") == 131.5
    assert timecheck.offset_s("Sun, 06 Dec 2026 13:38:11 +0300", received) == 131.5           # any zone
    assert timecheck.offset_s("Sun, 06 Dec 2026 10:41:00 GMT", received) == -37.5             # behind
    assert timecheck.offset_s(None, received) is None
    assert timecheck.middle([131.0, 131.9, 9000.0]) == 131.9 and timecheck.middle([]) is None
    assert timecheck.worth_saying(131.0) and timecheck.worth_saying(-31.0) and not timecheck.worth_saying(29.9) and not timecheck.worth_saying(None)


def test_a_job_says_its_clock_only_when_it_is_off_and_keeps_the_last_measurement(tmp_path):
    timecheck.reset()
    out = timecheck.annotate({"ok": True})
    assert out == {"ok": True} and timecheck.save(tmp_path) is None and timecheck.last(tmp_path) is None      # nobody was asked
    received = datetime(2026, 12, 6, 10, 40, 23, tzinfo=timezone.utc)
    for sent in ("Sun, 06 Dec 2026 10:38:11 GMT", "Sun, 06 Dec 2026 10:38:12 GMT", "Sun, 06 Dec 2026 10:38:11 GMT"):
        timecheck.note({"Date": sent}, "query1.finance.yahoo.com", received)
    timecheck.note({}, "kap", received)                                                       # no Date: nothing
    timecheck.note(None, "kap", received)                                                     # not headers at all: nothing, and no error
    assert timecheck.ahead_s() == 131.5
    assert timecheck.annotate({"ok": True}) == {"ok": True, "clock_ahead_s": 132}
    kept = timecheck.save(tmp_path, datetime(2026, 12, 6, 13, 40, 23))
    assert kept == {"ahead_s": 131.5, "at": "2026-12-06 13:40:23", "answers": 3, "sources": ["query1.finance.yahoo.com"]}
    assert timecheck.last(tmp_path) == kept and json.loads((tmp_path / "clock.json").read_text()) == kept
    timecheck.reset()
    timecheck.note({"Date": "Sun, 06 Dec 2026 10:40:20 GMT"}, "kap", received)
    assert timecheck.annotate({"ok": True}) == {"ok": True}                                   # three seconds: not worth a word
    timecheck.reset()


def test_no_time_rule_of_the_host_hinges_on_less_than_five_minutes():
    """The machine's clock ran 131 s fast when this was written, and a job can start minutes after
    its cron minute (a lock, a slow start). Each rule below keeps at least five minutes."""
    from finsent import market_refresh

    ny = lambda h, m: datetime(2026, 12, 7, h, m, tzinfo=host.NEW_YORK)  # noqa: E731
    # the run after New York's close (cron minute 16:30 there) still counts five and ten minutes late; the 16:45 run does not
    assert host.us_open(ny(16, 35)) and host.us_open(ny(16, 40)) and not host.us_open(ny(16, 45))
    cron = (SERVER / "crontab.txt").read_text(encoding="utf-8")
    slot = {l.split()[6]: int(l.split()[1]) * 60 + int(l.split()[0]) for l in cron.splitlines()
            if l.strip() and not l.startswith("#") and len(l.split()) == 7 and l.split()[0].isdigit() and l.split()[1].isdigit()}
    settle = market_refresh.SETTLE_S // 60
    assert slot["daily-bist"] - (18 * 60 + settle) >= 5                                       # the session's bar: continuous trading ends 18:00
    assert slot["daily-instrument"] - (8 * 60 + settle) >= 5                                  # New York's midnight in winter is 08:00 here
    assert slot["research"] > slot["daily-bist"] and slot["evening"] - slot["research"] >= 5
    assert slot["gold"] > slot["daily-instrument"] and slot["morning"] - slot["gold"] >= 5
    # "no session today" is said only well after the first delayed bars can be there (10:15)
    assert (host.LIVE_KNOWN.hour * 60 + host.LIVE_KNOWN.minute) - (10 * 60 + 15) >= 5


# --------------------------------------------------------------------------- the calendar
def test_the_holidays_of_2027_are_weekdays_and_half_days_are_trading_days():
    y27 = sorted(d for d in quality.BIST_HOLIDAYS if d.year == 2027)
    assert y27 == [date(2027, 1, 1), date(2027, 3, 9), date(2027, 3, 10), date(2027, 3, 11), date(2027, 4, 23), date(2027, 5, 17),
                   date(2027, 5, 18), date(2027, 5, 19), date(2027, 7, 15), date(2027, 8, 30), date(2027, 10, 29)]
    assert all(d.weekday() < 5 for d in y27)
    assert not quality.BIST_HALF_DAYS & quality.BIST_HOLIDAYS and all(d.weekday() < 5 for d in quality.BIST_HALF_DAYS)
    assert host.calendar_day(date(2027, 3, 8)) and not host.calendar_day(date(2027, 3, 9)) and host.calendar_day(date(2027, 10, 28))
