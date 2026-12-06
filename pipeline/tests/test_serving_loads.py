"""The serving loads of custody, broker distribution and funds on a machine whose local store is
young: the serving database was filled from another machine's longer store, and a load must not
take away what this store cannot rebuild."""
import json
from dataclasses import replace
from datetime import date, timedelta

import pytest

from finsent import akd, funds, mysql_sink, takas
from finsent.config import get_settings

from .serving import Serving
from .test_takas import reply

AKD_DDL = """
CREATE TABLE brokers (code TEXT PRIMARY KEY, name TEXT, kind TEXT);
CREATE TABLE akd_windows (window_days INT PRIMARY KEY, sessions INT, first_date TEXT, last_date TEXT);
CREATE TABLE akd_flows (symbol TEXT, window_days INT, broker TEXT, buy_lots REAL, sell_lots REAL, buy_value REAL, sell_value REAL,
                        net_lots REAL, net_value REAL, PRIMARY KEY (symbol, window_days, broker));
CREATE TABLE akd_daily (symbol TEXT, trade_date TEXT, lots REAL, value REAL, members INT, net_lots REAL, top5_buy_value REAL,
                        top5_sell_value REAL, top_buyer TEXT, top_buyer_value REAL, top_seller TEXT, top_seller_value REAL,
                        PRIMARY KEY (symbol, trade_date));
CREATE TABLE akd_leaders (symbol TEXT PRIMARY KEY, payload TEXT);
"""
TAKAS_DDL = """
CREATE TABLE brokers (code TEXT PRIMARY KEY, name TEXT, kind TEXT);
CREATE TABLE takas_daily (symbol TEXT, trade_date TEXT, price REAL, total_lots REAL, holders INT, foreign_pct REAL, fund_pct REAL,
                          top1_pct REAL, top5_pct REAL, hhi REAL, foreign_d1 REAL, foreign_w1 REAL, foreign_m1 REAL, foreign_q3 REAL,
                          fund_m1 REAL, top5_m1 REAL, buyers_m1 INT, sellers_m1 INT, PRIMARY KEY (symbol, trade_date));
CREATE TABLE takas_holdings (symbol TEXT, trade_date TEXT, broker TEXT, lots REAL, share_pct REAL, d1 REAL, w1 REAL, m1 REAL, q3 REAL,
                             PRIMARY KEY (symbol, broker));
"""
WEEK = [date(2026, 11, 30) + timedelta(days=i) for i in range(5)]          # Monday to Friday, 4 December


@pytest.fixture
def settings(tmp_path):
    return replace(get_settings(), akd_db_path=str(tmp_path / "akd.db"), takas_db_path=str(tmp_path / "takas.db"))


def serving(monkeypatch, ddl) -> Serving:
    db = Serving(ddl)
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    return db


def akd_store(settings, days):
    """A store with these sessions: YKR buys THYAO from ZRY, a little more each day."""
    conn = akd.connect(settings)
    for i, d in enumerate(days):
        lots = 100.0 + i
        conn.executemany("INSERT INTO trade VALUES (?,?,?,?,?,?,?)",
                         [(d.isoformat(), "THYAO", "YKR", lots, 0.0, lots * 300, 0.0), (d.isoformat(), "THYAO", "ZRY", 0.0, lots, 0.0, lots * 300)])
        conn.execute("INSERT INTO day VALUES (?,?,?,?,?,0,'t')", (d.isoformat(), 2, 1, lots, lots * 300))
    conn.commit()
    conn.close()


def long_history(db: Serving, last="2026-12-03"):
    """What another machine's long store left in the serving database: every window whole, months of days."""
    for w in akd.WINDOWS:
        db.db.execute("INSERT INTO akd_windows VALUES (?,?,?,?)", (w, w, "2026-09-01", last))
        db.db.execute("INSERT INTO akd_flows VALUES ('THYAO',?,'YKR',?,0,0,0,?,0)", (w, 1000.0 * w, 1000.0 * w))
        db.db.execute("INSERT INTO akd_flows VALUES ('OLDCO',?,'ZRY',5,0,0,0,5,0)", (w,))
    for d in ("2026-01-05", "2026-09-01", "2026-11-30", last):
        db.db.execute("INSERT INTO akd_daily VALUES ('THYAO',?,1,1,9,0,0,0,NULL,NULL,NULL,NULL)", (d,))
        db.db.execute("INSERT INTO akd_daily VALUES ('OLDCO',?,1,1,9,0,0,0,NULL,NULL,NULL,NULL)", (d,))
    db.db.execute("INSERT INTO akd_leaders VALUES ('THYAO', ?)", (json.dumps({"dates": ["a long history"], "members": []}),))


# --------------------------------------------------------------------------- the rules
def test_a_window_is_written_only_when_the_store_can_rebuild_it():
    have = {1: (1, "2026-12-03"), 5: (5, "2026-12-03"), 21: (21, "2026-12-03"), 63: (63, "2026-12-03")}
    young = {1: (1, "2026-12-04"), 5: (5, "2026-12-04"), 21: (5, "2026-12-04"), 63: (5, "2026-12-04")}
    load, kept = akd.windows_to_load(young, have)
    assert load == [1, 5] and set(kept) == {21, 63} and "5 of the window's 21" in kept[21]
    # nothing there yet: everything the store has, short windows too (a first load)
    assert akd.windows_to_load(young, {}) == ([1, 5, 21, 63], {})
    # the serving window is itself short and the store is at least as long: nothing is lost
    assert akd.windows_to_load({21: (8, "2026-12-04")}, {21: (6, "2026-12-03")}) == ([21], {})
    assert akd.windows_to_load({21: (5, "2026-12-04")}, {21: (6, "2026-12-03")})[0] == []
    # a store that is behind never replaces newer rows, however long it is
    load, kept = akd.windows_to_load({1: (1, "2026-12-02"), 63: (63, "2026-12-02")}, have)
    assert load == [] and "reach 2026-12-03" in kept[63]
    # a long store: as it always was
    assert akd.windows_to_load({w: (w, "2026-12-04") for w in akd.WINDOWS}, have) == ([1, 5, 21, 63], {})


def test_only_days_the_store_holds_are_sent_and_only_those_that_differ():
    store = {"2026-12-01": 600, "2026-12-02": 610, "2026-12-03": 620, "2026-12-04": 630}
    there = {"2026-11-28": 590, "2026-12-01": 600, "2026-12-02": 500, "2026-12-03": 620}
    assert takas.days_to_send(store, there, tail=1) == ["2026-12-02", "2026-12-04"]        # one differs, one is new (and the newest)
    assert takas.days_to_send(store, there, tail=2) == ["2026-12-02", "2026-12-03", "2026-12-04"]
    assert takas.days_to_send(store, store, tail=0) == [] and takas.days_to_send({}, there) == []
    assert "2026-11-28" not in takas.days_to_send(store, there, tail=4)                    # a day the store does not have is never touched


def test_a_stocks_holders_are_replaced_only_by_a_newer_snapshot():
    mine = {"THYAO": ("2026-12-03", 90), "GARAN": ("2026-12-01", 80), "ASELS": ("2026-12-03", 70), "NEWCO": ("2026-12-03", 5)}
    there = {"THYAO": ("2026-12-02", 91), "GARAN": ("2026-12-03", 80), "ASELS": ("2026-12-03", 69), "OLDCO": ("2026-06-30", 12)}
    assert takas.holdings_to_replace(mine, there) == ["ASELS", "NEWCO", "THYAO"]
    assert takas.holdings_to_replace(mine, mine) == []


def test_a_fund_load_that_would_shrink_a_table_is_named():
    have = {"funds": 2100, "fund_monthly": 30000, "fund_holdings": 400000, "fund_assets": 0, "fund_peers": 40}
    assert funds.would_shrink(have, {"funds": 2100, "fund_monthly": 31000, "fund_holdings": 410000, "fund_assets": 5, "fund_peers": 39}) == {}
    lost = funds.would_shrink(have, {"funds": 2100, "fund_monthly": 1100, "fund_holdings": 12000, "fund_peers": 40})
    assert set(lost) == {"fund_monthly", "fund_holdings"} and "30000" in lost["fund_monthly"]
    assert funds.would_shrink({}, {"funds": 10}) == {}                                     # an empty serving database: a first load


# --------------------------------------------------------------------------- broker distribution, with a store
def test_a_week_old_store_leaves_the_long_windows_and_the_older_days_alone(settings, monkeypatch):
    db = serving(monkeypatch, AKD_DDL)
    long_history(db)
    akd_store(settings, WEEK)
    before = {w: db.rows("SELECT * FROM akd_flows WHERE window_days = ? ORDER BY 1, 3", (w,)) for w in (21, 63)}
    out = akd.load_serving_db(settings)

    assert out["windows"] == [1, 5] and set(out["kept"]) == {"21", "63", "leaders"}
    meta = {w: (n, last) for w, n, _f, last in db.rows("SELECT * FROM akd_windows")}
    assert meta == {1: (1, "2026-12-04"), 5: (5, "2026-12-04"), 21: (21, "2026-12-03"), 63: (63, "2026-12-03")}
    # the two windows the store covers are its own now, whole: the other machine's rows of them are gone, OLDCO's too
    assert db.rows("SELECT symbol, broker, net_lots FROM akd_flows WHERE window_days = 5 ORDER BY broker") == [("THYAO", "YKR", 510.0), ("THYAO", "ZRY", -510.0)]
    # the two it cannot rebuild are exactly what they were
    assert {w: db.rows("SELECT * FROM akd_flows WHERE window_days = ? ORDER BY 1, 3", (w,)) for w in (21, 63)} == before
    assert db.rows("SELECT payload FROM akd_leaders") == [(json.dumps({"dates": ["a long history"], "members": []}),)]
    # per day: the store's five sessions are written; the older days stay; only the day outside the table's window went
    days = dict(db.rows("SELECT trade_date, members FROM akd_daily WHERE symbol = 'THYAO'"))
    assert days == {"2026-09-01": 9, "2026-11-30": 2, "2026-12-01": 2, "2026-12-02": 2, "2026-12-03": 2, "2026-12-04": 2}
    assert [d for (d,) in db.rows("SELECT trade_date FROM akd_daily WHERE symbol = 'OLDCO' ORDER BY 1")] == ["2026-09-01", "2026-11-30", "2026-12-03"]
    assert out["changed"] and out["akd_daily"] == 5
    # no statement emptied a table
    assert not [s for s in db.statements if s.strip().upper().startswith("DELETE") and "WHERE" not in s.upper()]


def test_an_empty_serving_database_gets_everything_the_store_has(settings, monkeypatch):
    db = serving(monkeypatch, AKD_DDL)
    akd_store(settings, WEEK)
    out = akd.load_serving_db(settings)
    assert out["windows"] == [1, 5, 21, 63] and "kept" not in out
    assert {w: n for w, n, *_ in db.rows("SELECT * FROM akd_windows")} == {1: 1, 5: 5, 21: 5, 63: 5}       # short windows: what there is
    assert db.rows("SELECT COUNT(*) FROM akd_leaders") == [(1,)] and db.rows("SELECT COUNT(*) FROM akd_daily") == [(5,)]


def test_a_store_that_is_behind_changes_nothing_but_its_own_days(settings, monkeypatch):
    db = serving(monkeypatch, AKD_DDL)
    long_history(db, last="2026-12-04")
    akd_store(settings, WEEK[:3])                               # to Wednesday; the serving rows reach Friday
    flows = db.rows("SELECT * FROM akd_flows ORDER BY 1, 2, 3")
    out = akd.load_serving_db(settings)
    assert out["windows"] == [] and set(out["kept"]) == {"1", "5", "21", "63", "leaders"}
    assert db.rows("SELECT * FROM akd_flows ORDER BY 1, 2, 3") == flows
    # not even the table's old end is trimmed by a store that is behind
    assert db.rows("SELECT COUNT(*) FROM akd_daily WHERE trade_date = '2026-01-05'") == [(2,)]


def test_a_run_that_fetched_nothing_writes_nothing_twice(settings, monkeypatch):
    db = serving(monkeypatch, AKD_DDL)
    akd_store(settings, WEEK)
    akd.load_serving_db(settings)
    db.statements.clear()
    out = akd.load_serving_db(settings, force=False)
    assert out["windows"] == [] and out["days"] == [] and not out["changed"]
    assert not [s for s in db.statements if "akd_flows" in s and s.lstrip().upper().startswith(("DELETE", "INSERT"))]
    db.db.execute("DELETE FROM akd_daily WHERE trade_date = '2026-12-02'")      # another writer took a day away: it comes back
    db.db.execute("DELETE FROM akd_flows WHERE window_days = 5")
    db.db.execute("DELETE FROM akd_windows WHERE window_days = 5")
    out = akd.load_serving_db(settings, force=False)
    assert out["windows"] == [5] and out["days"] == ["2026-12-02"] and out["changed"]


def test_a_partly_asked_session_is_in_no_window_and_on_no_page(settings, monkeypatch):
    """A run that stopped halfway (a member that failed, the time limit, an interrupted backfill)
    leaves a session's rows in the store without the session being whole. Its figures are those of
    the members that happened to answer: they belong to no window, no day row and no leader chart,
    and they must not replace the whole session the serving database may hold."""
    db = serving(monkeypatch, AKD_DDL)
    akd_store(settings, WEEK[:2] + WEEK[3:])                    # Wednesday is missing from the whole sessions ...
    conn = akd.connect(settings)
    conn.executemany("INSERT INTO trade VALUES (?,?,?,?,?,?,?)",
                     [("2026-12-02", "THYAO", "YKR", 9000.0, 0.0, 9e6, 0.0),        # ... one member of it answered,
                      ("2026-12-07", "THYAO", "YKR", 7000.0, 0.0, 7e6, 0.0)])       # and one of the session after the newest whole one
    conn.executemany("INSERT INTO asked VALUES (?,?,?,?)", [("2026-12-02", "YKR", 1, "t"), ("2026-12-07", "YKR", 1, "t")])
    conn.commit()
    conn.close()
    db.db.execute("INSERT INTO akd_daily VALUES ('THYAO','2026-12-02',55,1,9,0,0,0,NULL,NULL,NULL,NULL)")   # the whole Wednesday, from a longer store
    db.db.commit()

    flow, meta = akd.flows(settings)
    assert dict(zip(meta["window_days"], meta["sessions"])) == {1: 1, 5: 4, 21: 4, 63: 4}
    assert set(meta["last_date"]) == {"2026-12-04"}
    lots = {(r.window_days, r.broker): r.buy_lots for r in flow.itertuples()}
    assert lots[(1, "YKR")] == 103.0 and lots[(5, "YKR")] == 100.0 + 101.0 + 102.0 + 103.0       # 9,000 and 7,000 are in neither
    days = akd.daily(settings)
    assert [str(d) for d in days["trade_date"]] == ["2026-11-30", "2026-12-01", "2026-12-03", "2026-12-04"]
    chart = json.loads(akd.leaders(settings)["payload"].iloc[0])
    assert chart["dates"] == ["2026-11-30", "2026-12-01", "2026-12-03", "2026-12-04"]
    assert chart["members"][0] == {"broker": "YKR", "net": [100, 101, 102, 103]}

    out = akd.load_serving_db(settings)
    assert "2026-12-02" not in out["days"] and "2026-12-07" not in out["days"]
    assert db.rows("SELECT lots, members FROM akd_daily WHERE trade_date = '2026-12-02'") == [(55.0, 9)]     # the serving row of that day stands
    assert db.rows("SELECT COUNT(*) FROM akd_daily WHERE trade_date = '2026-12-07'") == [(0,)]
    assert db.rows("SELECT last_date FROM akd_windows WHERE window_days = 1") == [("2026-12-04",)]


def test_the_long_windows_are_written_as_soon_as_the_store_covers_them(settings, monkeypatch):
    """After the history was fetched (``akd-backfill``) the store holds the 63 sessions the widest
    window needs: the next daily run replaces what another machine's store left, the leaders with
    it, also when that run fetched no new session (``force`` false)."""
    db = serving(monkeypatch, AKD_DDL)
    long_history(db, last="2026-12-03")
    sessions = [d for d in (date(2026, 9, 1) + timedelta(days=i) for i in range(95)) if d.weekday() < 5]      # 69 sessions to 4 December
    akd_store(settings, sessions)
    out = akd.load_serving_db(settings, force=False)
    assert out["windows"] == [1, 5, 21, 63] and "kept" not in out and out["changed"]
    assert {w: n for w, n, *_ in db.rows("SELECT * FROM akd_windows")} == {1: 1, 5: 5, 21: 21, 63: 63}
    assert db.rows("SELECT DISTINCT symbol FROM akd_flows") == [("THYAO",)]                # the other machine's sums are replaced whole
    chart = json.loads(db.rows("SELECT payload FROM akd_leaders WHERE symbol = 'THYAO'")[0][0])
    assert len(chart["dates"]) == 63 and chart["dates"][-1] == "2026-12-04"
    assert db.rows("SELECT COUNT(DISTINCT trade_date) FROM akd_daily WHERE symbol = 'THYAO' AND members = 2") == [(len(sessions),)]


def test_each_window_is_its_own_transaction_and_a_load_that_stops_leaves_the_rest_whole(settings, monkeypatch):
    """The cloud database bounds the size of a transaction: the windows go one by one, as the push
    sends them. A load that fails at the third leaves the first two new and the last two exactly
    as they were (rows, dates, leaders), and the next run writes what is left."""
    db = serving(monkeypatch, AKD_DDL)
    for w in akd.WINDOWS:                                       # a short history from another machine: every window can be rebuilt
        db.db.execute("INSERT INTO akd_windows VALUES (?,?,?,?)", (w, 3, "2026-11-26", "2026-11-30"))
        db.db.execute("INSERT INTO akd_flows VALUES ('OLDCO',?,'ZRY',5,0,0,0,5,0)", (w,))
    db.db.execute("INSERT INTO akd_leaders VALUES ('OLDCO', '{}')")
    db.db.commit()
    akd_store(settings, WEEK)
    upsert = mysql_sink.upsert

    def stops_at_21(conn, table, df, columns, **kwargs):
        if table == "akd_flows" and set(df["window_days"]) == {21}:
            raise RuntimeError("transaction too large")
        return upsert(conn, table, df, columns, **kwargs)
    monkeypatch.setattr(mysql_sink, "upsert", stops_at_21)
    with pytest.raises(RuntimeError):
        akd.load_serving_db(settings)
    meta = {w: (n, last) for w, n, _f, last in db.rows("SELECT * FROM akd_windows")}
    assert meta == {1: (1, "2026-12-04"), 5: (5, "2026-12-04"), 21: (3, "2026-11-30"), 63: (3, "2026-11-30")}
    assert {w: [r[0] for r in db.rows("SELECT DISTINCT symbol FROM akd_flows WHERE window_days = ?", (w,))] for w in akd.WINDOWS} \
        == {1: ["THYAO"], 5: ["THYAO"], 21: ["OLDCO"], 63: ["OLDCO"]}
    assert db.rows("SELECT symbol FROM akd_leaders") == [("OLDCO",)]                       # the leaders go with the widest window, or not at all

    monkeypatch.setattr(mysql_sink, "upsert", upsert)
    out = akd.load_serving_db(settings, force=False)            # the next run, although it fetched nothing new
    assert out["windows"] == [21, 63] and out["changed"]
    assert db.rows("SELECT DISTINCT symbol FROM akd_flows") == [("THYAO",)] and db.rows("SELECT symbol FROM akd_leaders") == [("THYAO",)]
    assert {n for _w, n, *_ in db.rows("SELECT * FROM akd_windows")} == {1, 5}             # 1 session, and 5 for the three longer windows


# --------------------------------------------------------------------------- custody, with a store
def test_custody_keeps_what_the_store_does_not_hold(settings, monkeypatch):
    db = serving(monkeypatch, TAKAS_DDL)
    for d in ("2026-06-30", "2026-12-01"):
        db.db.execute("INSERT INTO takas_daily (symbol, trade_date, holders) VALUES ('THYAO', ?, 99)", (d,))
        db.db.execute("INSERT INTO takas_daily (symbol, trade_date, holders) VALUES ('OLDCO', ?, 99)", (d,))
    db.db.executemany("INSERT INTO takas_holdings (symbol, trade_date, broker, lots) VALUES (?,?,?,?)",
                      [("THYAO", "2026-12-01", "CIY", 1.0), ("THYAO", "2026-12-01", "GONE", 1.0),      # an older snapshot: replaced, whole
                       ("GARAN", "2026-12-04", "CIY", 7.0),                                             # a newer one than the store's: kept
                       ("OLDCO", "2026-06-30", "CIY", 3.0)])                                            # a stock the store does not know: kept
    for d in (date(2026, 12, 2), date(2026, 12, 3)):
        for sym in ("THYAO", "GARAN"):
            store_reply = reply({"CIY": (600, 0, 0, 0, 0), "IYM": (400, 0, 0, 0, 0)})
            conn = takas.connect(settings)
            takas._store(conn, sym, d, store_reply, takas.parse(store_reply))
            conn.commit()
            conn.close()
    out = takas.load_serving_db(settings, since=date(2026, 8, 1))

    assert out["days"] == ["2026-12-02", "2026-12-03"] and out["takas_daily"] == 4 and out["changed"]
    assert dict(db.rows("SELECT trade_date, holders FROM takas_daily WHERE symbol = 'THYAO'")) == {"2026-06-30": 99, "2026-12-01": 99, "2026-12-02": 2, "2026-12-03": 2}
    assert db.rows("SELECT COUNT(*) FROM takas_daily WHERE symbol = 'OLDCO'") == [(2,)]
    held = db.rows("SELECT symbol, trade_date, broker, lots FROM takas_holdings ORDER BY 1, 3")
    assert held == [("GARAN", "2026-12-04", "CIY", 7.0), ("OLDCO", "2026-06-30", "CIY", 3.0),
                    ("THYAO", "2026-12-03", "CIY", 600.0), ("THYAO", "2026-12-03", "IYM", 400.0)]
    assert out["stocks_replaced"] == 1 and out["stocks_kept"] == 1
    assert not [s for s in db.statements if s.strip().upper().startswith("DELETE") and "WHERE" not in s.upper()]
    # again, with nothing new: the newest days are written over, nothing else, and nothing counts as changed
    out = takas.load_serving_db(settings, since=date(2026, 8, 1))
    assert out["stocks_replaced"] == 0 and not out["changed"] and len(db.rows("SELECT * FROM takas_holdings")) == 4


def test_a_day_the_serving_database_holds_more_of_is_not_sent_again_every_run(settings, monkeypatch):
    """A period end fetched for the funds' holdings alone is a day of a few stocks in this store and
    of every stock in the serving database. Its rows are each one stock's own snapshot, so the
    store has nothing to add; a count that differs must not make every run write the day again
    and leave a data version for it. A stock the serving rows of that day lack is still added."""
    db = serving(monkeypatch, TAKAS_DDL)
    for sym in ("THYAO", "GARAN", "ASELS"):                     # 27 November, whole, from a longer store; the newer days too
        for d in ("2026-11-27", "2026-12-02", "2026-12-03"):
            db.db.execute("INSERT INTO takas_daily (symbol, trade_date, holders) VALUES (?, ?, 99)", (sym, d))
    db.db.commit()
    for d, symbols in ((date(2026, 11, 27), ("THYAO",)), (date(2026, 12, 2), ("THYAO", "GARAN", "ASELS")), (date(2026, 12, 3), ("THYAO", "GARAN", "ASELS"))):
        for sym in symbols:
            store_reply = reply({"CIY": (600, 0, 0, 0, 0), "IYM": (400, 0, 0, 0, 0)})
            conn = takas.connect(settings)
            takas._store(conn, sym, d, store_reply, takas.parse(store_reply))
            conn.commit()
            conn.close()
    takas.load_serving_db(settings, since=date(2026, 8, 1))     # the first load brings the newest days and the holders
    out = takas.load_serving_db(settings, since=date(2026, 8, 1))
    assert not out["changed"] and "2026-11-27" not in out["days"]
    assert db.rows("SELECT holders FROM takas_daily WHERE symbol = 'THYAO' AND trade_date = '2026-11-27'") == [(99,)]      # the fuller day's row stands
    conn = takas.connect(settings)                              # the store learns a stock of that day the serving rows do not have
    takas._store(conn, "NEWCO", date(2026, 11, 27), store_reply, takas.parse(store_reply))
    conn.commit()
    conn.close()
    out = takas.load_serving_db(settings, since=date(2026, 8, 1))
    assert out["changed"] and "2026-11-27" in out["days"]
    assert sorted(db.rows("SELECT symbol, holders FROM takas_daily WHERE trade_date = '2026-11-27'")) == [("ASELS", 99), ("GARAN", 99), ("NEWCO", 2), ("THYAO", 99)]
    assert not takas.load_serving_db(settings, since=date(2026, 8, 1))["changed"]
