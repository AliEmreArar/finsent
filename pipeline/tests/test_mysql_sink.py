"""How the serving database is reached (mysql_sink.connect): plain at home, over TLS and on the
app's clock when it is the always-on copy's database. No test opens a connection."""
from dataclasses import replace

import pymysql
import pytest

from finsent import mysql_sink
from finsent.config import get_settings

NAMES = ("MYSQL_TLS", "MYSQL_SSL_CA", "MYSQL_TIME_ZONE")


def test_without_the_variables_the_connection_is_what_it_always_was(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    s = get_settings()
    assert (s.mysql_tls, s.mysql_ssl_ca, s.mysql_time_zone) == (False, None, None)
    assert mysql_sink.connect_options(s) == ({}, None)                             # no TLS, the server's own time zone
    monkeypatch.setenv("MYSQL_TLS", "0")
    monkeypatch.setenv("MYSQL_SSL_CA", "")                                         # an empty value in .env is no value
    assert mysql_sink.connect_options(get_settings()) == ({}, None)


def test_tls_checks_the_certificate_and_the_host_and_keeps_the_apps_clock(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MYSQL_TLS", "1")
    extra, zone = mysql_sink.connect_options(get_settings())
    assert extra["ssl_verify_cert"] is True and extra["ssl_verify_identity"] is True
    assert extra["ssl_ca"].endswith(".pem") and "certifi" in extra["ssl_ca"]       # the bundle that ships with the package
    assert zone == "+03:00"                                                        # a cloud database's clock is UTC; the app's is Istanbul's

    monkeypatch.delenv("MYSQL_TLS")
    monkeypatch.setenv("MYSQL_SSL_CA", "/etc/ssl/certs/ca-certificates.crt")       # naming a CA file turns TLS on by itself (as the PHP side reads it)
    extra, zone = mysql_sink.connect_options(get_settings())
    assert extra["ssl_ca"] == "/etc/ssl/certs/ca-certificates.crt" and extra["ssl_verify_identity"] is True and zone == "+03:00"

    monkeypatch.setenv("MYSQL_TIME_ZONE", "+00:00")                                # another offset, when asked for
    assert mysql_sink.connect_options(get_settings())[1] == "+00:00"
    for word, on in (("true", True), ("YES", True), ("on", True), ("0", False), ("no", False), ("", False)):
        monkeypatch.setenv("MYSQL_TLS", word)
        assert get_settings().mysql_tls is on


def test_a_time_zone_can_be_set_without_tls():
    s = replace(get_settings(), mysql_tls=False, mysql_ssl_ca=None, mysql_time_zone="+03:00")
    assert mysql_sink.connect_options(s) == ({}, "+03:00")


# --------------------------------------------------------------------------- commands that empty tables
LOCAL = dict(mysql_host="127.0.0.1", mysql_port=3307, mysql_tls=False, mysql_ssl_ca=None)


def test_a_database_is_remote_by_its_target_its_tls_or_the_cloud_address():
    home = replace(get_settings(), **LOCAL)
    assert mysql_sink.remote_target(home, env={}) is None
    assert mysql_sink.remote_target(replace(home, mysql_host="mysql", mysql_port=3306), env={"FINSENT_CLOUD_DB_HOST": "gw.example.com"}) is None   # the desktop: a cloud database is named, MYSQL_* is not it
    assert "FINSENT_TARGET=cloud" in mysql_sink.remote_target(home, env={"FINSENT_TARGET": "cloud"})          # what scripts/server/env.sh exports
    assert mysql_sink.remote_target(home, env={"FINSENT_TARGET": "local"}) is None
    assert "TLS" in mysql_sink.remote_target(replace(home, mysql_tls=True), env={})
    assert "TLS" in mysql_sink.remote_target(replace(home, mysql_ssl_ca="/etc/ssl/certs/ca-certificates.crt"), env={})
    gateway = replace(home, mysql_host="Gateway01.EU.example.com.", mysql_port=4000)
    assert "cloud database's own" in mysql_sink.remote_target(gateway, env={"FINSENT_CLOUD_DB_HOST": "gateway01.eu.example.com"})     # the port defaults to 4000
    assert mysql_sink.remote_target(gateway, env={"FINSENT_CLOUD_DB_HOST": "gateway01.eu.example.com", "FINSENT_CLOUD_DB_PORT": "4001"}) is None
    # a test copy on this machine under two ports is two databases
    assert mysql_sink.remote_target(home, env={"FINSENT_CLOUD_DB_HOST": "localhost", "FINSENT_CLOUD_DB_PORT": "4000"}) is None
    assert mysql_sink.remote_target(home, env={"FINSENT_CLOUD_DB_HOST": "localhost", "FINSENT_CLOUD_DB_PORT": "3307"}) is not None


def test_seed_and_reset_refuse_the_always_on_database_before_connecting(monkeypatch, tmp_path):
    """`finsent seed` TRUNCATEs every snapshot table and `reset-disclosures` deletes the disclosures:
    in a shell of the always-on host (MYSQL_* = the cloud database) both stop before a connection
    is opened, a file downloaded or a market file replaced."""
    from finsent import cli, snapshot

    def no_connection(*args, **kwargs):
        raise AssertionError("refused before any connection is opened")
    monkeypatch.setattr(pymysql, "connect", no_connection)
    monkeypatch.setattr(snapshot, "latest_release", no_connection)
    monkeypatch.setattr(snapshot, "_download", no_connection)
    host = replace(get_settings(), mysql_host="gw.example.com", mysql_port=4000, mysql_tls=True,
                   market_updates_path=str(tmp_path / "data" / "market" / "bist_updates.db"))
    with pytest.raises(mysql_sink.NotLocal, match="--allow-remote"):
        snapshot.seed(host, lake=False)
    with pytest.raises(mysql_sink.NotLocal, match="Nothing was done"):
        snapshot.load_tables(host, tmp_path)
    with pytest.raises(mysql_sink.NotLocal, match="reset-disclosures"):
        cli.reset_disclosures(host, "all")
    assert not (tmp_path / "data").exists()
    monkeypatch.setenv("FINSENT_TARGET", "cloud")                                  # the target's name alone is enough
    with pytest.raises(mysql_sink.NotLocal):
        snapshot.load_tables(replace(host, mysql_tls=False), tmp_path)
    # said in so many words, the command goes on: here as far as the connection this test forbids
    with pytest.raises(AssertionError, match="refused before any connection"):
        snapshot.load_tables(host, tmp_path, allow_remote=True)
    with pytest.raises(AssertionError, match="refused before any connection"):
        cli.reset_disclosures(host, "all", allow_remote=True)


# --------------------------------------------------------------------------- a connection that fails
class _Conn:
    def __init__(self, dead: bool = False):
        self.dead, self.did = dead, []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        self.did.append(sql)

    def commit(self):
        self.did.append("commit")

    def rollback(self):
        if self.dead:
            raise pymysql.err.InterfaceError(0, "")                               # what pymysql says on a connection that is gone
        self.did.append("rollback")

    def close(self):
        if self.dead:
            raise pymysql.err.Error("Already closed")
        self.did.append("close")


def test_a_lost_connection_reports_the_error_that_lost_it(monkeypatch):
    conn = _Conn(dead=True)
    monkeypatch.setattr(mysql_sink, "open_connection", lambda settings: conn)
    with pytest.raises(pymysql.err.OperationalError, match="Lost connection"):     # not InterfaceError (0, '') from the cleanup
        with mysql_sink.connect(get_settings()):
            raise pymysql.err.OperationalError(2013, "Lost connection to MySQL server during query")
    alive = _Conn()
    monkeypatch.setattr(mysql_sink, "open_connection", lambda settings: alive)
    with pytest.raises(ValueError):
        with mysql_sink.connect(get_settings()):
            raise ValueError("the caller's own error")
    assert alive.did == ["rollback", "close"]                                      # a live connection is still rolled back and closed
    mysql_sink.quiet_rollback(conn)                                                # in a handler: never a second error


def test_a_tls_connection_that_does_not_open_is_tried_again_and_a_refused_login_is_not(monkeypatch):
    remote = replace(get_settings(), mysql_tls=True, mysql_ssl_ca=None, mysql_time_zone=None)
    calls, waits = [], []

    def flaky(**kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise pymysql.err.OperationalError(2003, "Can't connect to MySQL server (timed out)")
        return _Conn()
    monkeypatch.setattr(pymysql, "connect", flaky)
    conn = mysql_sink.open_connection(remote, wait=waits.append)
    assert len(calls) == 3 and waits == [5.0, 10.0] and conn.did == ["SET time_zone = %s"]
    assert calls[0]["ssl_verify_identity"] is True                                # every try checks the certificate

    calls.clear()

    def down(**kwargs):
        calls.append(kwargs)
        raise pymysql.err.OperationalError(2003, "Can't connect")
    monkeypatch.setattr(pymysql, "connect", down)
    with pytest.raises(pymysql.err.OperationalError):
        mysql_sink.open_connection(remote, wait=waits.append)
    assert len(calls) == mysql_sink.CONNECT_TRIES                                 # then the job fails, as before

    calls.clear()

    def wrong_password(**kwargs):
        calls.append(kwargs)
        raise pymysql.err.OperationalError(1045, "Access denied")
    monkeypatch.setattr(pymysql, "connect", wrong_password)
    with pytest.raises(pymysql.err.OperationalError, match="Access denied"):
        mysql_sink.open_connection(remote, wait=waits.append)
    assert len(calls) == 1                                                         # trying again cannot help, and repeated bad logins get an address blocked

    calls.clear()
    monkeypatch.setattr(pymysql, "connect", down)
    with pytest.raises(pymysql.err.OperationalError):
        mysql_sink.open_connection(replace(remote, mysql_tls=False), wait=waits.append)
    assert len(calls) == 1                                                         # the local database: at once, as it always was
