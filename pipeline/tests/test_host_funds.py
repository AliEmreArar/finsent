"""The fund jobs of the always-on host: a store that starts in November 2026 writes the returns
table and the report months it holds, and leaves what another machine's longer store wrote."""
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from finsent import alpha, funds, host, host_funds, mysql_sink, takas
from finsent.config import get_settings

from .serving import Serving
from .test_funds import CUSTODIAN, FakeKap, listing

KEYS = {"funds": "code", "fund_monthly": "code, period", "fund_holdings": "code, period, kind, symbol",
        "fund_assets": "code, period, class", "fund_peers": "umbrella"}
FUND_DDL = "".join(f"CREATE TABLE {t} ({', '.join(cols)}, PRIMARY KEY ({KEYS[t]}));\n" for t, cols in funds.TABLE_COLS.items())
WRITES = ("INSERT", "DELETE", "UPDATE", "REPLACE")
COMPANY = "ÖRNEK PORTFÖY YÖNETİMİ A.Ş."


def store_at(tmp_path, name):
    (tmp_path / name).mkdir(exist_ok=True)
    return replace(get_settings(), funds_db_path=str(tmp_path / name / "funds.db"), takas_db_path=str(tmp_path / name / "takas.db"))


@pytest.fixture(autouse=True)
def no_prices(monkeypatch):
    """No price files here: a holding's traded value stays blank, its custody share is read from the custody store."""
    def missing(*args, **kwargs):
        raise RuntimeError("no price data in this test")
    monkeypatch.setattr(alpha, "load_wide", missing)
    monkeypatch.setattr(funds, "market_closes", lambda settings: None)


@pytest.fixture
def db(monkeypatch):
    serving = Serving(FUND_DDL)
    monkeypatch.setattr(mysql_sink, "connect", serving.connect)
    return serving


def text(code, month="Kasım-2026", **changes):
    out = CUSTODIAN.replace("TST-", f"{code}-").replace("Ekim-2026", month)
    for old, new in changes.items():
        out = out.replace(old, new)
    return out


def report(settings, idx, code, month="Kasım-2026", **changes):
    conn = funds.connect(settings)
    funds.store_report(conn, idx, funds.parse_report(text(code, month, **changes)))
    conn.execute("INSERT OR REPLACE INTO raw (idx, file_name, pdf, fetched_at) VALUES (?, 'r.pdf', x'00', 't')", (idx,))
    conn.commit()
    conn.close()


def returns_table(settings, as_of, rows):
    """rows: {code: (name, umbrella, r1m)}."""
    conn = funds.connect(settings)
    conn.executemany("INSERT OR REPLACE INTO tefas (as_of, code, name, umbrella, r1m, r3m, r6m, rytd, r1y, r3y, r5y, risk, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(as_of, code, name, umbrella, r1m, 2.0, 3.0, 4.0, 5.0, None, None, 6, "tefas") for code, (name, umbrella, r1m) in rows.items()])
    conn.commit()
    conn.close()


def custody(settings, day):
    """Every stock the sample report holds, with a tenth of it on the investment funds' line."""
    conn = takas.connect(settings)
    for sym in ("AAAAA", "BBBBB", "CCC"):
        conn.execute("INSERT OR REPLACE INTO snapshot VALUES (?,?,?,?,?,?,?)", (sym, day, 1.0, 1e6, 1e6, 2, "t"))
        conn.executemany("INSERT OR REPLACE INTO holding VALUES (?,?,?,?,0,0,0,0)", [(sym, day, "XYA", 1e5), (sym, day, "YKR", 9e5)])
    conn.commit()
    conn.close()


def listed(settings, rows):
    conn = funds.connect(settings)
    funds.record_listing(conn, [listing(idx, code, f"{code} ÖRNEK HİSSE SENEDİ FONU", 11, "02.12.2026 10:00:00") for idx, code in rows])
    conn.close()


def as_another_machine_left_it(db, settings):
    """The serving tables as a full rebuild from ``settings``' store writes them."""
    for table, frame in funds.serving_frames(funds.look_through(settings)).items():
        mysql_sink.upsert(db, table, frame, funds.TABLE_COLS[table])
    db.commit()
    db.statements.clear()


def wrote(db):
    return [s for s in db.statements if s.lstrip().upper().startswith(WRITES)]


# --------------------------------------------------------------------------- the returns table
def test_a_returns_write_changes_the_rows_that_moved_and_nothing_else(tmp_path, db):
    s = store_at(tmp_path, "host")
    names = {f"F{i:02d}": (f"ÖRNEK PORTFÖY {i}. FON", "Değişken Şemsiye Fonu", 1.0 + i) for i in range(10)}
    returns_table(s, "2026-12-03", names | {"AB1": ("ÖRNEK PORTFÖY BİRİNCİ FON", "Hisse Senedi Şemsiye Fonu", 1.5),
                                           "OLD": ("ÖRNEK PORTFÖY ESKİ FON", "Eski Tür", 9.0)})
    report(s, 1, "AB1", "Ekim-2026")
    as_another_machine_left_it(db, s)                           # the returns of 3 December and AB1's October report, from a store that had both
    before = db.rows("SELECT period, nav, founder, founder_key, equity_pct FROM funds WHERE code = 'AB1'")
    assert before == [("2026-10", 10000000.0, COMPANY, "ornek", 49.0)]
    # the next day's table: AB1 moved, a fund is new, OLD is gone, the ten others say what they said
    returns_table(s, "2026-12-04", names | {"AB1": ("ÖRNEK PORTFÖY BİRİNCİ FON", "Hisse Senedi Şemsiye Fonu", 2.5),
                                           "AB2": ("ÖRNEK PORTFÖY İKİNCİ FON", "Hisse Senedi Şemsiye Fonu", 0.5)})
    out = funds.load_returns(s)
    assert (out["funds"], out["changed"], out["new"], out["gone"], out["wrote"]) == (12, 2, 1, 1, True) and "kept" not in out
    assert db.rows("SELECT r1m, returns_as_of FROM funds WHERE code = 'AB1'") == [(2.5, "2026-12-04")]
    assert db.rows("SELECT period, nav, founder, founder_key, equity_pct FROM funds WHERE code = 'AB1'") == before      # no report column moved
    assert db.rows("SELECT r1m, returns_as_of FROM funds WHERE code = 'F03'") == [(4.0, "2026-12-03")]     # the date its figures were first seen with
    # a new fund gets its company from its name, in the spelling the company's other funds carry
    assert db.rows("SELECT name, founder, founder_key, on_tefas, period FROM funds WHERE code = 'AB2'") == [("ÖRNEK PORTFÖY İKİNCİ FON", COMPANY, "ornek", 1, None)]
    # a fund that left the table has no returns to show; the rest of its row stays
    assert db.rows("SELECT name, umbrella, r1m, r1y, returns_as_of, on_tefas FROM funds WHERE code = 'OLD'") == [("ÖRNEK PORTFÖY ESKİ FON", "Eski Tür", None, None, None, 0)]
    assert dict(db.rows("SELECT umbrella, n FROM fund_peers")) == {"Değişken Şemsiye Fonu": 10, "Hisse Senedi Şemsiye Fonu": 2}
    assert db.rows("SELECT COUNT(*) FROM fund_monthly") == [(1,)] and db.rows("SELECT COUNT(*) FROM fund_holdings") == [(4,)]
    assert not [x for x in db.statements if "fund_monthly" in x or "fund_holdings" in x or "fund_assets" in x]
    # the same table again (the evening's second look on a holiday): nothing is written
    db.statements.clear()
    out = funds.load_returns(s)
    assert (out["changed"], out["gone"], out["fund_peers"], out["wrote"]) == (0, 0, 0, False) and not wrote(db)


def test_a_returns_page_that_came_short_changes_nothing(tmp_path, db):
    s = store_at(tmp_path, "host")
    names = {f"F{i:02d}": (f"ÖRNEK PORTFÖY {i}. FON", "Değişken Şemsiye Fonu", 1.0 + i) for i in range(10)}
    returns_table(s, "2026-12-03", names)
    as_another_machine_left_it(db, s)
    returns_table(s, "2026-12-04", {k: (n, u, r + 1) for k, (n, u, r) in list(names.items())[:8]})      # two funds in ten are missing
    out = funds.load_returns(s)
    assert "8 of them" in out["kept"]["funds"] and not out["wrote"] and not wrote(db)
    assert funds.returns_to_write([("A", "n", None, None, 1, 1.0, None, None, None, None, None, None, "d")], {}) \
        == ([("A", "n", None, None, 1, 1.0, None, None, None, None, None, None, "d")], [], None)      # an empty database: a first write


def test_the_returns_job_says_what_happened(tmp_path, monkeypatch):
    s, marks = store_at(tmp_path, "host"), []
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: marks.append(reason))
    monkeypatch.setattr(funds, "refresh_tefas", lambda settings, today=None: {"as_of": str(today), "funds": 2132})
    monkeypatch.setattr(funds, "load_returns", lambda settings: {"funds": 2132, "changed": 2100, "new": 1, "gone": 0, "fund_peers": 9, "wrote": True})
    now = datetime(2026, 12, 7, 11, 20)
    out = host_funds.returns(s, now)
    assert out == {"ok": True, "funds": 2132, "as_of": "2026-12-07", "changed": 2100, "new": 1, "gone": 0, "fund_peers": 9, "wrote": True}
    assert marks == ["funds-returns"]                           # a version is owed: the next evening / morning job leaves it
    monkeypatch.setattr(funds, "load_returns", lambda settings: {"funds": 2132, "changed": 0, "new": 0, "gone": 0, "fund_peers": 0, "wrote": False})
    assert host_funds.returns(s, now)["ok"] and marks == ["funds-returns"]         # nothing written: nothing owed
    monkeypatch.setattr(funds, "load_returns", lambda settings: {"funds": 900, "wrote": False, "kept": {"funds": "came short"}})
    out = host_funds.returns(s, now)
    assert out["ok"] is False and out["kept"] == {"funds": "came short"} and len(marks) == 1

    def down(settings):
        raise ConnectionError("the database is away")
    monkeypatch.setattr(funds, "load_returns", down)
    assert host_funds.returns(s, now)["serving_error"].startswith("ConnectionError")

    def changed_layout(settings, today=None):
        raise RuntimeError("TEFAS returns page gave 0 funds")
    monkeypatch.setattr(funds, "refresh_tefas", changed_layout)
    out = host_funds.returns(s, now)
    assert out["ok"] is False and "0 funds" in out["tefas_error"] and len(marks) == 1


# --------------------------------------------------------------------------- the report months
def two_machines(tmp_path, db):
    """The desktop's store (October for AB1 and AB2, November for AB2) as it left the serving
    tables, and this host's store: November for both, the same reading of AB2."""
    desk, here = store_at(tmp_path, "desk"), store_at(tmp_path, "host")
    table = {"AB1": ("ÖRNEK PORTFÖY BİRİNCİ FON", "Hisse Senedi Şemsiye Fonu", 1.5), "AB2": ("ÖRNEK PORTFÖY İKİNCİ FON", "Hisse Senedi Şemsiye Fonu", 2.5),
             "AB3": ("ÖRNEK PORTFÖY ÜÇÜNCÜ FON", "Değişken Şemsiye Fonu", 3.5)}
    for s in (desk, here):
        returns_table(s, "2026-12-04", table)
        custody(s, "2026-11-30")
    custody(desk, "2026-10-30")
    report(desk, 1, "AB1", "Ekim-2026")
    report(desk, 2, "AB2", "Ekim-2026")
    report(desk, 3, "AB2")
    listed(desk, [(3, "AB2"), (4, "AB1")])                      # AB1's November report is listed there, not fetched
    as_another_machine_left_it(db, desk)
    report(here, 3, "AB2")
    report(here, 4, "AB1", **{"10.000.000,00": "11.000.000,00"})
    listed(here, [(3, "AB2"), (4, "AB1")])
    return here


def test_a_month_is_written_fund_by_fund_and_the_history_stays(tmp_path, db):
    here = two_machines(tmp_path, db)
    assert db.rows("SELECT code, period, report_status FROM funds ORDER BY code") == [("AB1", "2026-10", "pending"), ("AB2", "2026-11", "read"), ("AB3", None, "not_filed")]
    db.db.execute("UPDATE funds SET r1m = 99.9, name = 'the returns table''s name' WHERE code = 'AB1'")
    history = {t: db.rows(f"SELECT * FROM {t} WHERE period < '2026-11' ORDER BY 1, 2, 3, 4") for t in ("fund_monthly", "fund_holdings", "fund_assets")}
    ab2 = {t: db.rows(f"SELECT * FROM {t} WHERE code = 'AB2' ORDER BY 1, 2, 3, 4") for t in ("fund_monthly", "fund_holdings", "fund_assets")}
    out = funds.load_months(here)
    assert out["months"] == ["2026-11"] and out["replaced"] == {"2026-11": 1} and out["same"] == 1 and "kept" not in out and out["wrote"]
    assert (out["fund_monthly"], out["fund_holdings"], out["fund_assets"], out["funds"]) == (1, 4, 3, 1)
    # AB1's November: its month row, its holdings with the custody share, its asset classes ...
    assert db.rows("SELECT nav, period_end FROM fund_monthly WHERE code = 'AB1' AND period = '2026-11'") == [(11000000.0, "2026-11-30")]
    assert db.rows("SELECT symbol, custody_pct, funds_line_pct FROM fund_holdings WHERE code = 'AB1' AND period = '2026-11' AND kind = 'tr' ORDER BY 1") \
        == [("AAAAA", pytest.approx(0.9), pytest.approx(10.0)), ("BBBBB", pytest.approx(40.0), pytest.approx(10.0)), ("CCC", pytest.approx(5.0), pytest.approx(10.0))]
    # ... and its row in funds: the report columns follow the newest report, the returns table's columns are not this load's
    assert db.rows("SELECT period, period_end, report_status, nav, founder_key, r1m, name FROM funds WHERE code = 'AB1'") \
        == [("2026-11", "2026-11-30", "read", 11000000.0, "ornek", 99.9, "the returns table's name")]
    # October is exactly what the other machine left, and so is the fund whose November reads the same here
    assert {t: db.rows(f"SELECT * FROM {t} WHERE period < '2026-11' ORDER BY 1, 2, 3, 4") for t in history} == history
    assert {t: db.rows(f"SELECT * FROM {t} WHERE code = 'AB2' ORDER BY 1, 2, 3, 4") for t in ab2} == ab2
    assert not [x for x in wrote(db) if x.lstrip().upper().startswith("DELETE")]          # nothing was there to take away for a new unit
    # the same store again: nothing is written
    db.statements.clear()
    out = funds.load_months(here)
    assert not out["wrote"] and out["same"] == 2 and not wrote(db)
    # a report read again differently (a better parser, a corrected filing): that unit alone is replaced, as one
    report(here, 4, "AB1", **{"10.000.000,00": "12.000.000,00", "CCC TL": "DDD TL"})
    out = funds.load_months(here)
    assert out["replaced"] == {"2026-11": 1} and (out["fund_monthly"], out["fund_holdings"]) == (1, 4)
    assert [r[0] for r in db.rows("SELECT symbol FROM fund_holdings WHERE code = 'AB1' AND period = '2026-11' AND kind = 'tr' ORDER BY 1")] == ["AAAAA", "BBBBB", "DDD"]
    deletes = [x for x in wrote(db) if x.lstrip().upper().startswith("DELETE")]
    assert len(deletes) == 3 and all("WHERE period = %s AND code IN (%s)" in x for x in deletes)
    assert {t: db.rows(f"SELECT * FROM {t} WHERE period < '2026-11' ORDER BY 1, 2, 3, 4") for t in history} == history


def test_a_month_before_the_hosts_first_is_never_touched(tmp_path, db):
    here = two_machines(tmp_path, db)
    report(here, 9, "AB1", "Ekim-2026", **{"10.000.000,00": "77.000.000,00"})      # a stray October file in this store, read differently
    before = db.rows("SELECT * FROM fund_monthly WHERE period = '2026-10' ORDER BY 1")
    out = funds.load_months(here)
    assert out["months"] == ["2026-11"] and db.rows("SELECT * FROM fund_monthly WHERE period = '2026-10' ORDER BY 1") == before
    # FINSENT_FUNDS_FROM moves the first month back, and then October is judged like any other: one fund of two is not the month
    out = funds.load_months(here, since="2026-10")
    assert out["kept"] == {"2026-10": "the serving database holds 2 funds of 2026-10, the local store 1"}
    assert db.rows("SELECT * FROM fund_monthly WHERE period = '2026-10' ORDER BY 1") == before
    report(here, 2, "AB2", "Ekim-2026")                         # ... once this store holds the month whole, it is its to write
    assert funds.load_months(here, since="2026-10")["replaced"]["2026-10"] == 2
    assert db.rows("SELECT nav FROM fund_monthly WHERE code = 'AB1' AND period = '2026-10'") == [(77000000.0,)]


def test_a_store_that_lost_its_custody_snapshots_replaces_nothing(tmp_path, db, monkeypatch):
    here = two_machines(tmp_path, db)
    monkeypatch.setattr(funds, "GUARD_SAMPLE", 5)               # two funds, six BIST holdings: enough to judge on in a test
    funds.load_months(here)
    rows = db.rows("SELECT * FROM fund_holdings ORDER BY 1, 2, 3, 4")
    monkeypatch.setattr(funds, "_custody_day", lambda conn, end: None)        # the period end's snapshot is not in the custody store
    db.statements.clear()
    out = funds.load_months(here)
    assert "custody_pct of 2026-11" in out["kept"]["2026-11"] and "on 6 of 6 holdings" in out["kept"]["2026-11"] and "on 0 of 6" in out["kept"]["2026-11"]
    assert not out["wrote"] and not wrote(db) and db.rows("SELECT * FROM fund_holdings ORDER BY 1, 2, 3, 4") == rows
    # the full rebuild's guard counts the same columns
    assert set(funds.would_shrink({"fund_holdings": 8, "fund_holdings.custody_pct": 6}, {"fund_holdings": 8, "fund_holdings.custody_pct": 0})) == {"fund_holdings.custody_pct"}


def test_a_month_this_store_holds_a_fraction_of_is_left_alone(tmp_path, db):
    here = two_machines(tmp_path, db)
    for i in range(10):                                         # the serving database has November of twelve funds, this store of two
        db.db.execute("INSERT INTO fund_monthly (code, period, period_end, nav) VALUES (?, '2026-11', '2026-11-30', 1)", (f"X{i:02d}",))
    db.db.commit()
    out = funds.load_months(here)
    assert out["kept"] == {"2026-11": "the serving database holds 11 funds of 2026-11, the local store 2"} and not out["wrote"] and not wrote(db)
    assert db.rows("SELECT period, report_status FROM funds WHERE code = 'AB1'") == [("2026-10", "pending")]


def test_units_are_compared_and_a_later_week_there_stands():
    row = lambda code, end, nav: (code, "2026-11", end, "week", nav, *[None] * 10)                  # noqa: E731
    hold = lambda code, custody: (code, "2026-11", "tr", "AAAAA", "", 1.0, 2.0, 3.0, 4.0, 5.0, custody, 6.0, 1.0)   # noqa: E731
    mine = funds.month_units([row("A", "2026-11-20", 1.0), row("B", "2026-11-27", 1.0), row("C", "2026-11-27", 1.0)],
                             [hold("A", 1.0), hold("B", 1.0), hold("C", 1.0)], [])
    have = funds.month_units([row("A", "2026-11-27", 9.0), row("B", "2026-11-27", 1.0)], [hold("A", 1.0), hold("B", 1.0)], [])
    write, kept, counts = funds.months_to_write(mine, have)
    assert write == {"2026-11": ["C"]} and kept == {} and counts == {"same": 1, "later_there": 1}
    assert funds.plain(1.0000000000001) == funds.plain(1) and funds.plain("") is None and funds.plain(date(2026, 11, 30)) == "2026-11-30"
    assert funds.plain(float("nan")) is None and funds.plain(pd.NaT) is None and funds.plain(10000000.25) != funds.plain(10000000.26)


def test_a_fund_without_a_report_gets_the_newest_months_status(tmp_path, db):
    here = two_machines(tmp_path, db)
    listed(here, [(5, "AB3")])                                  # AB3 filed for November; this store has not fetched it yet
    out = funds.load_months(here)
    assert out["statuses"] == 1 and db.rows("SELECT report_status, period, r1m FROM funds WHERE code = 'AB3'") == [("pending", None, 3.5)]
    db.statements.clear()
    assert funds.load_months(here)["statuses"] == 0 and not wrote(db)


def test_a_report_month_after_this_one_is_taken_out_of_the_serving_tables(tmp_path, db):
    # an earlier parser stored AB1's November 2026 report as 2027-11 (its file printed "KASIM-2027") and a load wrote that month
    here = two_machines(tmp_path, db)

    def misdate(month, end):
        conn = funds.connect(here)
        conn.execute("UPDATE report SET period = ?, period_end = ? WHERE code = 'AB1'", (month, end))
        for t in ("holding", "asset"):
            conn.execute(f"UPDATE {t} SET period = ? WHERE code = 'AB1'", (month,))
        conn.commit()
        conn.close()

    misdate("2027-11", "2027-11-30")
    assert funds.load_months(here, today=date(2027, 12, 1))["replaced"] == {"2027-11": 1}      # what such a load wrote
    assert db.rows("SELECT period FROM funds WHERE code = 'AB1'") == [("2027-11",)]
    by_month = "SELECT period, COUNT(*) FROM {} GROUP BY period ORDER BY period"
    before = {t: db.rows(by_month.format(t)) for t in ("fund_monthly", "fund_holdings", "fund_assets")}
    assert before["fund_monthly"] == [("2026-10", 2), ("2026-11", 1), ("2027-11", 1)]
    # a load while the store still holds the month: it is never written, and the serving tables lose it
    db.statements.clear()
    out = funds.load_months(here, today=date(2026, 12, 8))
    assert out["months"] == ["2026-11"] and out["wrote"]
    assert out["removed"] == {"months": ["2027-11"], "fund_holdings": 4, "fund_assets": 3, "fund_monthly": 1, "funds": ["AB1"]}
    assert all(p < "2027" for t in before for p, _ in db.rows(by_month.format(t)))
    assert db.rows("SELECT period, nav, report_status, founder_key, r1m FROM funds WHERE code = 'AB1'") == [(None, None, "read", "ornek", 1.5)]
    # the file read again: its own month is written like any other
    misdate("2026-11", "2026-11-30")
    out = funds.load_months(here, today=date(2026, 12, 8))
    assert "removed" not in out and out["replaced"] == {"2026-11": 1}
    assert db.rows("SELECT period, period_end, nav, report_status FROM funds WHERE code = 'AB1'") == [("2026-11", "2026-11-30", 11000000.0, "read")]
    assert {t: db.rows(by_month.format(t)) for t in before} == {"fund_monthly": [("2026-10", 2), ("2026-11", 2)], "fund_holdings": [("2026-10", 8), ("2026-11", 8)],
                                                                 "fund_assets": [("2026-10", 6), ("2026-11", 6)]}
    db.statements.clear()
    assert not funds.load_months(here, today=date(2026, 12, 8))["wrote"] and not wrote(db)
    assert funds.this_month(date(2026, 12, 31)) == "2026-12" and len(funds.this_month()) == 7


def test_a_month_whose_file_reads_no_more_is_taken_out_of_the_serving_tables(tmp_path, db):
    # a parser that holds a file to more (a picture report whose foreign shares it cannot read) leaves unread what an earlier one read
    here = two_machines(tmp_path, db)
    for idx, code in ((6, "AB4"), (7, "AB5"), (8, "AB6")):     # a month of five funds: losing one, the store still holds the month
        report(here, idx, code)
    listed(here, [(6, "AB4"), (7, "AB5"), (8, "AB6")])
    funds.load_months(here)
    assert db.rows("SELECT period, report_status FROM funds WHERE code = 'AB1'") == [("2026-11", "read")]

    def unread(idx, code, file=True):
        conn = funds.connect(here)
        for t in ("holding", "asset", "report"):
            conn.execute(f"DELETE FROM {t} WHERE code = ? AND period = '2026-11'", (code,))
        conn.execute("INSERT OR REPLACE INTO failed (idx, reason, at) VALUES (?, ?, 't')", (idx, f"{code}: ValueError('the report holds foreign shares')"))
        if file:
            conn.execute("INSERT OR REPLACE INTO raw (idx, file_name, pdf, fetched_at) VALUES (?, 'r.pdf', x'00', 't')", (idx,))
        else:
            conn.execute("DELETE FROM raw WHERE idx = ?", (idx,))
        conn.commit()
        conn.close()

    # no file of it in this store (not fetched here): the serving rows are not this store's to judge, they stay
    unread(4, "AB1", file=False)
    db.statements.clear()
    out = funds.load_months(here)
    assert "withdrawn" not in out and not out["wrote"] and not wrote(db)
    # the file is here and reads no more: its month is taken out, the fund says why it has no portfolio, its October stays
    unread(4, "AB1")
    october = db.rows("SELECT * FROM fund_monthly WHERE period = '2026-10' ORDER BY 1")
    out = funds.load_months(here)
    assert out["withdrawn"] == {"2026-11": ["AB1"]} and out["wrote"] and "kept" not in out
    for t in ("fund_monthly", "fund_holdings", "fund_assets"):
        assert db.rows(f"SELECT COUNT(*) FROM {t} WHERE code = 'AB1' AND period = '2026-11'") == [(0,)], t
    assert db.rows("SELECT period, period_end, nav, equity_pct, manager, inception, report_status, founder_key, r1m FROM funds WHERE code = 'AB1'") \
        == [(None, None, None, None, None, None, "unread", "ornek", 1.5)]
    assert db.rows("SELECT * FROM fund_monthly WHERE period = '2026-10' ORDER BY 1") == october
    assert db.rows("SELECT code FROM fund_monthly WHERE period = '2026-11' ORDER BY 1") == [("AB2",), ("AB4",), ("AB5",), ("AB6",)]
    db.statements.clear()
    assert not funds.load_months(here)["wrote"] and not wrote(db)
    # a month the store holds too little of is not its to write, nor to take funds out of
    for idx, code in ((3, "AB2"), (6, "AB4")):
        unread(idx, code)
    out = funds.load_months(here)
    assert "the local store 2" in out["kept"]["2026-11"] and "withdrawn" not in out and not out["wrote"]
    assert db.rows("SELECT code FROM fund_monthly WHERE period = '2026-11' ORDER BY 1") == [("AB2",), ("AB4",), ("AB5",), ("AB6",)]


def test_the_command_line_load_owes_a_data_version_when_it_wrote(monkeypatch):
    from finsent import cli

    marks, wrote_now, dry = [], {"wrote": True}, []
    monkeypatch.setattr(funds, "load_months", lambda settings, since, dry_run=False: dry.append(dry_run) or dict(wrote_now, wrote=wrote_now["wrote"] and not dry_run))
    monkeypatch.setattr(host, "mark_pending", lambda settings, reason: marks.append(reason))
    cli.main(["funds-load", "--months"])
    cli.main(["funds-load", "--months", "--dry-run"])         # a dry run writes nothing and owes nothing
    wrote_now["wrote"] = False
    cli.main(["funds-load", "--months"])
    assert marks == ["funds-load"] and dry == [False, True, False]
    restated = {"updated": 2}
    monkeypatch.setattr(funds, "restate_serving", lambda settings, dry_run=False: dry.append(dry_run) or dict(restated, updated=0 if dry_run else 2))
    cli.main(["funds-restate", "--dry-run"])
    cli.main(["funds-restate"])
    assert marks == ["funds-load", "funds-restate"] and dry[-2:] == [True, False]


def test_a_load_dry_run_without_months_is_refused_before_anything_runs(monkeypatch):
    from finsent import cli

    ran = []
    for name in ("load_serving_db", "load_returns", "load_months"):
        monkeypatch.setattr(funds, name, lambda *a, _n=name, **k: ran.append(_n) or {"wrote": True})
    monkeypatch.setattr(host, "mark_pending", lambda settings, reason: ran.append("mark"))
    # alone it would be the full rebuild, with --returns the returns write: neither knows a dry run
    for argv in (["funds-load", "--dry-run"], ["funds-load", "--dry-run", "--force"], ["funds-load", "--returns", "--dry-run"],
                 ["funds-load", "--returns", "--months", "--dry-run"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(argv)
        assert stop.value.code == 2
    assert ran == []


# --------------------------------------------------------------------------- fetching, custody, the job
def test_fetching_stops_when_its_time_is_up_and_says_why_it_stopped(tmp_path, monkeypatch):
    s = store_at(tmp_path, "host")
    monkeypatch.setattr(funds, "pdf_text", lambda pdf: text("AB1") if pdf == b"1" else text("AB2"))
    clock = iter([0.0, 10.0, 20.0])                            # the start, then the look at the clock before each report
    monkeypatch.setattr(funds, "time", SimpleNamespace(time=lambda: next(clock, 60.0)))
    kap = FakeKap({1: b"1", 2: b"2", 3: b"2"})
    out = funds.fetch_reports(s, [(1, "AB1"), (2, "AB2"), (3, "AB2")], kap=kap, deadline=50.0)
    assert (out["stored"], out["left"], out["paused"]) == (2, 1, "the time limit") and kap.asked == [1, 2] and "stopped" not in out

    class Limited(FakeKap):
        def detail(self, idx):
            raise funds.KapRateLimited("429")

    out = funds.fetch_reports(s, [(3, "AB2"), (4, "AB1")], kap=Limited({}))
    assert out["stored"] == 0 and out["left"] == 2 and "rate limit" in out["stopped"]
    assert "left" not in funds.fetch_reports(s, [(3, "AB2")], kap=kap) and funds.status(s)["pdfs"] == 3


def test_custody_is_asked_for_the_period_ends_own_session(tmp_path, monkeypatch):
    """A store that starts later holds an earlier session, or none: the last session up to the
    period end is asked for, and is then the one the reports are read against."""
    s = store_at(tmp_path, "host")
    report(s, 1, "AB1", "Ekim-2026")                            # the month ends on Saturday 31 October
    tc = takas.connect(s)
    for sym, day in (("AAAAA", "2026-10-27"), ("BBBBB", "2026-10-27"), ("CCC", "2026-12-04")):
        tc.execute("INSERT INTO snapshot VALUES (?,?,?,?,?,?,?)", (sym, day, 1.0, 1.0, 1.0, 1, "now"))
    tc.commit()
    tc.close()
    asked = []
    monkeypatch.setattr(takas, "fetch_many", lambda settings, tasks: asked.append(tasks) or {"requested": len(tasks)})
    assert funds.fill_custody(s) == {"requested": 1} and asked == [[("CCC", date(2026, 10, 27))]]      # without prices: the nearest stored session, as before
    days = pd.to_datetime(["2026-10-27", "2026-10-28", "2026-10-30", "2026-11-02"])
    monkeypatch.setattr(funds, "market_closes", lambda settings: funds.Closes(pd.DataFrame({"AAAAA": 1.0}, index=days)))
    funds.fill_custody(s)
    assert asked[-1] == [("AAAAA", date(2026, 10, 30)), ("BBBBB", date(2026, 10, 30)), ("CCC", date(2026, 10, 30))]
    short = pd.to_datetime(["2026-10-27", "2026-10-28"])        # prices that do not reach the period end say nothing about its last session
    monkeypatch.setattr(funds, "market_closes", lambda settings: funds.Closes(pd.DataFrame({"AAAAA": 1.0}, index=short)))
    funds.fill_custody(s)
    assert asked[-1] == [("CCC", date(2026, 10, 27))]


def test_only_this_hosts_months_are_listed_and_only_days_that_are_over():
    days = {d: host_funds.periods_to_list(date.fromisoformat(d)) for d in ("2026-11-28", "2026-11-29", "2026-12-06", "2026-12-15", "2026-12-27", "2027-01-20", "2027-02-20")}
    assert days == {"2026-11-28": [], "2026-11-29": ["2026-11"], "2026-12-06": ["2026-11"], "2026-12-15": ["2026-11"],
                    "2026-12-27": ["2026-11", "2026-12"], "2027-01-20": ["2026-12"], "2027-02-20": ["2027-01"]}
    assert host_funds.periods_to_list(date(2026, 11, 10)) == []                 # October's window is open, and is not this host's
    assert host_funds.periods_to_list(date(2026, 11, 10), since="2026-10") == ["2026-10"]


class ListingKap(FakeKap):
    """KAP with a day's listing: every request for a list is counted."""

    def __init__(self, files, by_day):
        super().__init__(files)
        self.by_day, self.listed = by_day, []

    def list_reports(self, start, end):
        self.listed.append(start.isoformat())
        return self.by_day.get(start.isoformat(), [])


def test_the_reports_job_end_to_end_and_what_counts_as_a_failure(tmp_path, db, monkeypatch):
    here = two_machines(tmp_path, db)
    new = [listing(6, "AB3", "AB3 ÖRNEK HİSSE SENEDİ FONU", 11, "07.12.2026 17:00:00")]
    kap = ListingKap({6: b"ab3"}, {"2026-12-07": new})
    marks, freed = [], []
    monkeypatch.setattr(funds, "KapFunds", lambda settings: kap)
    monkeypatch.setattr(funds, "pdf_text", lambda pdf: text("AB3"))
    monkeypatch.setattr(funds, "ocr_scans", lambda settings, workers=1, limit=None: {"read": 0, "failed": 0})
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: marks.append(reason))
    monkeypatch.setattr(host, "release_lock", lambda name: freed.append(name))
    conn = funds.connect(here)                                  # the days up to the 6th were listed by earlier runs
    conn.executemany("INSERT INTO listed_day VALUES (?, 't')", [(date(2026, 11, 28).fromordinal(date(2026, 11, 28).toordinal() + i).isoformat(),) for i in range(9)])
    conn.commit()
    conn.close()
    out = host_funds.reports(here, datetime(2026, 12, 8, 0, 30))
    assert kap.listed == ["2026-12-07"]                         # one request: the day that just ended; today is the next run's
    assert out["ok"] and (out["listed"], out["to_fetch"], out["fetched"], out["not_read"]) == (1, 1, 1, 0) and "left" not in out
    assert out["months"] == ["2026-11"] and out["replaced"] == {"2026-11": 2} and out["wrote"] and marks == ["funds-reports"]
    assert (out["month"], out["read"]) == ("2026-11", 3) and freed == ["kap", "feed"]
    assert db.rows("SELECT period, report_status FROM funds WHERE code = 'AB3'") == [("2026-11", "read")]
    # the next night: nothing new, nothing asked twice, nothing written, no version owed; a bonus issue seen since
    # October is only reported: an inferred event is not written into the older months unreviewed
    db.statements.clear()
    events = pd.DataFrame([("BBBBB", "2026-11-27", "2026-12-01", 2.0)], columns=["symbol", "ex_date", "step", "ratio"])
    monkeypatch.setattr(funds, "known_events", lambda settings: events)
    out = host_funds.reports(here, datetime(2026, 12, 9, 0, 30))
    assert kap.listed == ["2026-12-07", "2026-12-08"] and out["ok"] and out["to_fetch"] == 0 and not out["wrote"] and not wrote(db) and len(marks) == 1
    assert out["restate_owed"] == 2 and "restated" not in out
    # a store that may not replace what is there: the job did not do its work, and says so
    monkeypatch.setattr(funds, "_custody_day", lambda conn, end: None)
    monkeypatch.setattr(funds, "GUARD_SAMPLE", 5)
    out = host_funds.reports(here, datetime(2026, 12, 10, 0, 30))
    assert out["ok"] is False and "custody_pct" in out["kept"]["2026-11"] and len(marks) == 1
    # a part that raises is named and the others still run
    monkeypatch.undo()
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    monkeypatch.setattr(alpha, "load_wide", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no price data in this test")))
    monkeypatch.setattr(funds, "market_closes", lambda settings: None)
    monkeypatch.setattr(funds, "KapFunds", lambda settings: (_ for _ in ()).throw(ConnectionError("KAP is away")))
    monkeypatch.setattr(funds, "ocr_scans", lambda settings, workers=1, limit=None: {"skipped": "the OCR library is not installed"})
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: marks.append(reason))
    out = host_funds.reports(here, datetime(2026, 12, 11, 0, 30))
    assert out["ok"] is False and out["reports_error"].startswith("ConnectionError") and "OCR" in out["pictures_error"] and out["months"] == ["2026-11"]


def test_the_time_limit_pauses_the_fetch_without_failing_the_job(tmp_path, db, monkeypatch):
    here = two_machines(tmp_path, db)
    listed(here, [(6, "AB3")])
    kap = ListingKap({6: b"ab3"}, {})
    monkeypatch.setattr(funds, "KapFunds", lambda settings: kap)
    monkeypatch.setattr(funds, "ocr_scans", lambda settings, workers=1, limit=None: {"read": 0, "failed": 0})
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: None)
    monkeypatch.setenv("FINSENT_FUNDS_MINUTES", "0")
    out = host_funds.reports(here, datetime(2026, 12, 16, 0, 30))
    assert out["ok"] and (out["to_fetch"], out["fetched"], out["left"], out["paused"]) == (1, 0, 1, "the time limit") and kap.asked == []
    assert out["pending"] == 1                                  # the store's month: one report listed and not fetched yet


# --------------------------------------------------------------------------- a report read from the wrong columns
def prices(monkeypatch, units):
    """Closes equal to the sample report's unit values on every session, and some traded value."""
    def wide(settings, start, end):
        days = pd.bdate_range(start, end)
        close = pd.DataFrame({sym: [u] * len(days) for sym, u in units.items()}, index=days)
        return {"close": close, "volume_try": close * 1e6}
    monkeypatch.setattr(alpha, "load_wide", wide)


def test_a_report_read_from_the_wrong_columns_is_withheld_and_its_serving_rows_withdrawn(tmp_path, db, monkeypatch):
    here = two_machines(tmp_path, db)
    prices(monkeypatch, {"AAAAA": 100.0, "BBBBB": 5.0, "CCC": 40.0})
    conn = funds.connect(here)
    # AB2: every value a percentage (a few liras for hundreds of thousands of lots), as a stray "%" left them
    conn.execute("UPDATE holding SET value = pct_total / 100 WHERE code = 'AB2' AND kind = 'tr'")
    conn.execute("UPDATE holding SET value = 0.27 WHERE code = 'AB1' AND symbol = 'CCC'")       # AB1: one such line
    conn.commit()
    conn.close()
    data = funds.look_through(here)
    assert data["status"]["misread"] == ["AB2 2026-11"] and data["status"]["by_code"]["AB2"] == "unread"
    assert set(data["reports"]["code"]) == {"AB1"} and set(data["holdings"]["code"]) == {"AB1"}
    # AB1 keeps its report and the line, without a value and with adj 0: dropped, CCC would read as sold whole
    tr = data["holdings"][data["holdings"]["kind"] == "tr"].set_index("symbol")
    assert set(tr.index) == {"AAAAA", "BBBBB", "CCC"} and list(tr.loc["CCC", ["adj"]]) == [0.0]
    assert tr.loc["CCC", ["value", "custody_pct", "days_adv"]].isna().all() and tr.loc[["AAAAA", "BBBBB"], "adj"].ne(0).all()
    # a dry run says so and writes nothing
    out = funds.load_months(here, dry_run=True)
    assert out["dry_run"] and out["would"]["withdrawn"] == {"2026-11": ["AB2"]} and not wrote(db)
    out = funds.load_months(here)
    assert out["withdrawn"] == {"2026-11": ["AB2"]} and out["wrote"]
    assert db.rows("SELECT COUNT(*) FROM fund_holdings WHERE code = 'AB2' AND period = '2026-11'") == [(0,)]
    assert db.rows("SELECT period, report_status FROM funds WHERE code = 'AB2'") == [(None, "unread")]       # as drop_unread leaves a fund
    # in serving the line is there with adj 0, which FundController::changes() takes as "leave this fund out of
    # the stock's change": no cut of AB1's whole CCC position
    rows = db.rows("SELECT period, value, adj FROM fund_holdings WHERE code = 'AB1' AND symbol = 'CCC' ORDER BY 1")
    assert [r[0] for r in rows] == ["2026-10", "2026-11"] and rows[1][1:] == (None, 0.0)


def test_the_serving_restatement_writes_only_adj_and_a_dry_run_nothing(tmp_path, db, monkeypatch):
    here = two_machines(tmp_path, db)
    events = pd.DataFrame([("BBBBB", "2026-11-27", "2026-12-01", 2.0)], columns=["symbol", "ex_date", "step", "ratio"])
    monkeypatch.setattr(funds, "known_events", lambda settings: events)
    before = db.rows("SELECT code, period, symbol, adj FROM fund_holdings WHERE symbol = 'BBBBB' ORDER BY 1, 2")
    out = funds.restate_serving(here, dry_run=True)
    assert out["to_update"] == ["AB1 2026-10 BBBBB -> 2", "AB2 2026-10 BBBBB -> 2"] and out["updated"] == 0 and not wrote(db)
    out = funds.restate_serving(here)
    assert out["updated"] == 2 and all(s.lstrip().upper().startswith("UPDATE FUND_HOLDINGS SET ADJ") for s in wrote(db))
    after = db.rows("SELECT code, period, symbol, adj FROM fund_holdings WHERE symbol = 'BBBBB' ORDER BY 1, 2")
    assert [r[3] for r in after] == [2.0 if r[1] == "2026-10" else r[3] for r in before]
    db.statements.clear()
    assert funds.restate_serving(here)["updated"] == 0 and not wrote(db)
