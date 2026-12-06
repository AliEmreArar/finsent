"""Companies' financial statements (financials.py): the two sources' answers read into one shape,
the store that never asks twice, what a run asks for, and the additive write into the serving
database. The fixtures are trimmed real answers (İş Yatırım's MaliTablo for THYAO, AKBNK and an
insurer; SEC's company facts for Apple), so a change of either layout shows here first."""
import json
import re
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from finsent import cloud, financials as fin, mysql_sink
from finsent.config import get_settings

from .serving import Serving

FIX = Path(__file__).parent / "fixtures" / "financials"
TODAY = date(2026, 12, 6)
Q26 = ("2026-09", "2026-06", "2026-03", "2025-12")
Q25 = ("2025-09", "2025-06", "2025-03", "2024-12")
SERVING_DDL = f"""
CREATE TABLE financial_periods ({', '.join(fin.PERIOD_COLS)}, PRIMARY KEY (symbol, period));
CREATE TABLE financial_lines ({', '.join(fin.LINE_COLS)}, PRIMARY KEY (fin_group, code));
CREATE TABLE financial_summary ({', '.join(fin.SUMMARY_COLS)}, PRIMARY KEY (symbol));
"""


def fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def value(name: str, code: str, i: int) -> float:
    """The figure of ``code`` in column ``i`` (1..4) of a fixture, as the source wrote it."""
    row = next(r for r in json.loads(fixture(name))["value"] if r["itemCode"] == code)
    return float(row[f"value{i}"])


@pytest.fixture
def settings(tmp_path):
    return replace(get_settings(), financials_db_path=str(tmp_path / "financials.db"), financials_interval_s=0.0, sec_interval_s=0.0)


@pytest.fixture
def db(monkeypatch):
    serving = Serving(SERVING_DDL)
    monkeypatch.setattr(mysql_sink, "connect", serving.connect)
    return serving


class Resp:
    def __init__(self, status: int, text: str = ""):
        self.status_code, self.text, self.headers = status, text, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeIsy:
    """İş Yatırım as a session: ``companies`` = symbol -> (layout, {period: {code: value}}). Any four
    periods are answered (null where a period has no figures), the wrong layout with no lines.
    ``listed_only``: four periods none of which has figures are answered with no lines too, as the
    real source answers for the quarters before a company was listed. ``broken``: symbols whose
    answer is an error."""

    def __init__(self, companies: dict, status: int = 200, listed_only: bool = False, broken: tuple = ()):
        self.companies, self.status, self.calls, self.headers = companies, status, [], {}
        self.listed_only, self.broken = listed_only, set(broken)

    def get(self, url, params=None, timeout=None):
        assert url == fin.ISY_URL and params["exchange"] == "TRY"
        periods = tuple(f"{params[f'year{i}']}-{int(params[f'period{i}']):02d}" for i in range(1, 5))
        self.calls.append((params["companyCode"], params["financialGroup"], periods))
        if self.status != 200:
            return Resp(self.status)
        if params["companyCode"] in self.broken:
            return Resp(200, '{"ok": false, "errorCode": "E1", "errorDescription": "beklenmeyen hata"}')
        group, data = self.companies.get(params["companyCode"], (None, {}))
        rows = []
        if self.listed_only and not any(p in data for p in periods):
            group = None
        if group == params["financialGroup"]:
            for code in sorted({c for v in data.values() for c in v}):
                rows.append({"itemCode": code, "itemDescTr": f"Kalem {code}", "itemDescEng": None,
                             **{f"value{i + 1}": (str(data[p][code]) if code in data.get(p, {}) else None) for i, p in enumerate(periods)}})
        return Resp(200, json.dumps({"ok": True, "errorCode": None, "errorDescription": None, "value": rows}))


def quarters(newest: str, n: int, base: float = 100.0) -> dict:
    """``n`` quarters of a small company in the companies' layout, newest first."""
    return {fin.shift(newest, -i): {"1BL": base + i, "2O": 50.0 + i, "2OA": 10.0, "3C": 20.0 * (int(fin.shift(newest, -i)[5:]) // 3),
                                    "3Z": 2.0 * (int(fin.shift(newest, -i)[5:]) // 3)} for i in range(n)}


# --------------------------------------------------------------------------- periods
def test_quarter_ends_and_the_windows_a_run_looks_at():
    assert fin.quarter_end_before(date(2026, 11, 10)) == "2026-09" and fin.quarter_end_before(date(2026, 1, 5)) == "2025-12"
    assert fin.quarter_end_before(date(2026, 10, 1)) == "2026-09" and fin.quarter_end_before(date(2026, 9, 30)) == "2026-06"
    assert fin.shift("2026-03", -1) == "2025-12" and fin.shift("2025-12", 1) == "2026-03" and fin.shift("2026-09", -8) == "2024-09"
    assert fin.month_end("2024-02") == date(2024, 2, 29) and fin.chunk("2026-03") == ("2026-03", "2025-12", "2025-09", "2025-06")
    assert fin.latest_period(date(2026, 10, 5)) == "2026-06" and fin.latest_period(date(2026, 10, 8)) == "2026-09"      # a week to settle
    assert fin.sweep_period(TODAY) == "2026-06"                     # September's deadlines (40-70 days) are not all over on 6 December
    assert fin.sweep_period(date(2026, 12, 20)) == "2026-09"        # 81 days after: they are
    assert fin.fiscal_year(date(2025, 9, 28)) == 2026 and fin.fiscal_year(date(2026, 1, 1)) == 2026 and fin.fiscal_year(date(2025, 1, 4)) == 2025


# --------------------------------------------------------------------------- İş Yatırım
def test_the_companies_layout_is_read_line_by_line_with_its_statements_and_indentation():
    p = fin.parse_isy(fixture("isy_thyao_2026.json"), Q26)
    assert not p["empty"] and set(p["values"]) == set(Q26)
    lines = {code: tuple(row) for code, *row in fin.isy_lines("XI_29", p["lines"])}
    assert lines["1BL"][1:4] == ("bs", 0, "TOPLAM VARLIKLAR") and lines["1AA"][1:3] == ("bs", 1)
    assert lines["1AI"][1:4] == ("bs", 2, "(Ara Toplam)")                  # four spaces: two levels in
    assert (lines["3C"][1], lines["4C"][1], lines["4CAI"][1], lines["4B"][1], lines["4BE"][1]) == ("is", "cf", "cf", "ex", "ex")
    assert lines["1AA"][4] == "Cash and Cash Equivalents"                  # the source's no-break spaces are plain spaces
    assert p["values"]["2026-09"]["1BL"] == 2_583_379_000_000 and p["values"]["2026-09"]["3Z"] == 80_330_000_000
    assert p["values"]["2025-12"]["1BL"] == 2_482_297_808_574
    assert p["values"]["2026-09"]["1BM"] == 0                              # a heading line: zero, kept in the store


def test_banks_and_insurers_have_layouts_of_their_own_and_the_wrong_one_answers_nothing():
    bank = fin.parse_isy(fixture("isy_akbnk.json"), Q26)
    rows = {code: tuple(row) for code, *row in fin.isy_lines("UFRS_K", bank["lines"])}
    assert rows["1Z"][1:4] == ("bs", 0, "AKTİF TOPLAMI") and rows["1AAC"][2] == 2 and rows["1A"][2] == 0
    assert {r[1] for r in rows.values()} == {"bs", "is"}                   # no cash-flow lines in this layout
    insurer = fin.isy_lines("UFRS", fin.parse_isy(fixture("isy_aksgr.json"), Q26)["lines"])
    depth = {code: d for code, _pos, _st, d, *_ in insurer}
    assert (depth["1H"], depth["1A"], depth["1AC"]) == (0, 1, 2)
    assert fin.parse_isy(fixture("isy_akbnk_wronggroup.json"), Q26) == {"empty": True, "lines": [], "values": {}}
    with pytest.raises(ValueError, match="error"):
        fin.parse_isy('{"ok": false, "errorDescription": "geçersiz"}', Q26)


def test_a_reply_is_stored_once_with_its_periods_and_the_periods_it_lacked(settings):
    conn = fin.connect(settings)
    old = ("2010-12", "2010-09", "2010-06", "2010-03")
    out = fin.store_isy(conn, "THYAO", "XI_29", old, fixture("isy_thyao_2010.json"), now=datetime(2026, 12, 6, 22, 20))
    conn.commit()
    assert out == {"empty": False, "stored": 2, "missing": 2}
    h = fin.holdings(conn, "bist")["THYAO"]
    assert h.group == "XI_29" and h.periods == {"2010-12", "2010-09"} and set(h.gaps) == {"2010-06", "2010-03"}
    assert conn.execute("SELECT COUNT(*) FROM raw").fetchone()[0] == 1
    fin.store_isy(conn, "THYAO", "XI_29", old, fixture("isy_thyao_2010.json"))       # the same answer again changes no document
    assert conn.execute("SELECT MIN(fetched_at) FROM period").fetchone()[0] == "2026-12-06 22:20:00"
    assert fin.holdings(conn, "bist")["THYAO"].gaps["2010-06"][1] == 2 and conn.execute("SELECT COUNT(*) FROM raw").fetchone()[0] == 2
    conn.close()


def test_the_key_figures_of_a_company_from_its_last_two_years(settings):
    conn = fin.connect(settings)
    fin.store_isy(conn, "THYAO", "XI_29", Q26, fixture("isy_thyao_2026.json"))
    fin.store_isy(conn, "THYAO", "XI_29", Q25, fixture("isy_thyao_2025.json"))
    conn.commit()
    conn.close()
    s = {r["symbol"]: r for r in fin.store_frames(settings, today=TODAY)["summary"]}["THYAO"]
    a, b = "isy_thyao_2026.json", "isy_thyao_2025.json"
    # nine months of 2026, plus 2025, less nine months of 2025: the parent's share
    assert s["period"] == "2026-09" and s["net_profit_ttm"] == pytest.approx(value(a, "3Z", 1) + value(a, "3Z", 4) - value(b, "3Z", 1))
    assert s["revenue_ttm"] == pytest.approx(value(a, "3C", 1) + value(a, "3C", 4) - value(b, "3C", 1))
    debt = sum(value(a, c, 1) for c in ("2AA", "2AAG", "2BA", "2BB"))
    assert s["financial_debt"] == debt and s["net_debt"] == pytest.approx(debt - value(a, "1AA", 1) - value(a, "1AB", 1))
    assert s["equity"] == value(a, "2O", 1) and s["paid_capital"] == s["shares"] == 1_380_000_000
    assert s["roe"] == pytest.approx(s["net_profit_ttm"] / s["equity"]) and s["net_margin"] == pytest.approx(s["net_profit_ttm"] / s["revenue_ttm"])
    assert s["ebitda_ttm"] == pytest.approx(s["operating_profit_ttm"] + value(a, "4B", 1) + value(a, "4B", 4) - value(b, "4B", 1))
    assert s["currency"] == "TRY" and s["market"] == "bist" and s["fin_group"] == "XI_29"


def test_a_zero_in_the_parents_share_falls_back_to_the_total():
    # a company that leaves the parent / minority split empty: İş Yatırım writes 0 in 3Z and 2O
    assert fin._first({"3Z": 0.0, "3L": 5.0}, ("3Z", "3L")) == 5.0 and fin._first({"2O": 0.0, "2N": 7.0}, ("2O", "2N")) == 7.0
    assert fin._first({"3Z": 0.0}, ("3Z", "3L")) is None and fin._first({"3Z": 4.0, "3L": 5.0}, ("3Z", "3L")) == 4.0
    assert fin._first({"3Z": 0.0, "3L": 0.0}, ("3Z", "3L")) == 0.0          # the last candidate's zero is a zero
    solo = [{"period": p, "months": int(p[5:]), "fiscal_year": int(p[:4]), "period_end": str(fin.month_end(p)),
             "items": {"3C": 100.0 * int(p[5:]), "3Z": 0.0, "3L": 10.0 * int(p[5:]), "2O": 0.0, "2N": 400.0, "1BL": 900.0}}
            for p in ("2026-09", "2025-12", "2025-09")]
    s = fin.summarize("SOLO", "bist", "XI_29", solo)
    assert s["net_profit_ttm"] == 90.0 + 120.0 - 90.0 and s["equity"] == 400.0
    assert s["roe"] == pytest.approx(120.0 / 400.0) and s["net_margin"] == pytest.approx(120.0 / 1200.0)
    assert fin.EQUITY_BASIS["UFRS_K"] == fin.EQUITY_BASIS["UFRS"] == "total" and fin.EQUITY_BASIS["XI_29"] == "parent"


def test_a_banks_figures_have_no_net_debt_and_no_margins(settings):
    conn = fin.connect(settings)
    fin.store_isy(conn, "AKBNK", "UFRS_K", Q26, fixture("isy_akbnk.json"))
    conn.commit()
    conn.close()
    s = fin.store_frames(settings, today=TODAY)["summary"][0]
    assert s["fin_group"] == "UFRS_K" and s["equity"] == value("isy_akbnk.json", "2O", 1) and s["total_assets"] == value("isy_akbnk.json", "1Z", 1)
    assert s["net_debt"] is None and s["gross_margin"] is None and s["revenue_ttm"] is None
    assert s["net_profit_ttm"] is None                   # one year in the store: no twelve months to count yet
    assert fin.ttm({(2026, 9): {"items": {"3ZA": 9.0}}, (2025, 12): {"items": {"3ZA": 10.0}}, (2025, 9): {"items": {"3Z": 7.0}}},
                   (2026, 9), ("3ZA", "3Z")) == 12.0     # the parent's share first, the total where a document lacks it


# --------------------------------------------------------------------------- SEC
def test_us_company_facts_become_cumulative_periods_of_the_fiscal_year():
    docs = {d["period"]: d for d in fin.parse_sec(fixture("sec_aapl.json"))}
    q1, q3, fy = docs["2025-12"], docs["2026-06"], docs["2026-09"]
    assert (q1["months"], q1["fiscal_year"], q3["months"], fy["months"], fy["fiscal_year"]) == (3, 2026, 9, 12, 2026)
    assert q1["items"]["NetIncome"] == 42_097_000_000 and q3["items"]["NetIncome"] == 101_464_000_000 and fy["items"]["NetIncome"] == 132_175_000_000
    assert q3["items"]["Revenue"] == 364_357_000_000 and fy["items"]["Assets"] == 404_548_000_000 and fy["period_end"] == "2026-09-26"
    assert fy["items"]["Capex"] == -9_041_000_000 and fy["items"]["FCF"] == fy["items"]["OperatingCF"] - 9_041_000_000
    assert fy["items"]["CostOfRevenue"] < 0 < fy["items"]["GrossProfit"]
    assert fy["items"]["Shares"] == 14_532_182_000 and "Shares" not in q3["items"]          # the cover page's count, on the newest period
    assert "2023-09" not in docs and docs["2024-09"]["months"] == 12                          # the first year end has none before it
    # the current portion of long-term debt and commercial paper are both short-term debt
    assert fy["items"]["ShortDebt"] == 9_906_000_000 + 1_997_000_000
    s = fin.summarize("AAPL", "us", fin.US_GROUP, [d for p, d in docs.items() if p <= "2026-06"])
    assert s["net_profit_ttm"] == 101_464_000_000 + 112_010_000_000 - 84_544_000_000 and s["currency"] == "USD"
    assert s["financial_debt"] == docs["2026-06"]["items"]["ShortDebt"] + docs["2026-06"]["items"]["LongDebt"]


def test_short_term_debt_adds_its_parts_and_share_classes_add_up():
    have = lambda d: (lambda c: d.get(c))           # noqa: E731
    assert fin.short_debt(have({"DebtCurrent": 5.0, "LongTermDebtCurrent": 3.0, "CommercialPaper": 1.0})) == 5.0   # the whole, where tagged
    assert fin.short_debt(have({"LongTermDebtCurrent": 3.0, "CommercialPaper": 1.0})) == 4.0
    assert fin.short_debt(have({"LongTermDebtCurrent": 3.0, "ShortTermBorrowings": 2.0, "CommercialPaper": 1.0})) == 5.0   # paper is in the borrowings
    assert fin.short_debt(have({"CommercialPaper": 1.0})) == 1.0 and fin.short_debt(have({})) is None
    # Alphabet-like: one cover-page figure per class in the same filing; an older filing is not counted
    facts = [{"end": "2026-07-20", "val": 5_800_000_000, "accn": "a1", "filed": "2026-07-25"},
             {"end": "2026-10-20", "val": 5_790_000_000, "accn": "a2", "filed": "2026-10-28"},
             {"end": "2026-10-20", "val": 860_000_000, "accn": "a2", "filed": "2026-10-28"},
             {"end": "2026-10-20", "val": 5_450_000_000, "accn": "a2", "filed": "2026-10-28"}]
    assert fin.cover_shares(facts) == 5_790_000_000 + 860_000_000 + 5_450_000_000
    assert fin.cover_shares(facts[:1]) == 5_800_000_000 and fin.cover_shares([]) is None
    data = json.loads(fixture("sec_aapl.json"))
    data["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"].append(
        {"end": "2026-10-23", "val": 1_000_000, "accn": "0000320193-26-000026", "fy": 2026, "fp": "FY", "form": "10-K", "filed": "2026-11-03"})
    newest = fin.parse_sec(json.dumps(data))[-1]
    assert newest["items"]["Shares"] == 14_532_182_000 + 1_000_000


# --------------------------------------------------------------------------- what a run asks for
def H(group="XI_29", periods=(), gaps=None, checked=None, fetched=None, newest=None):
    return fin.Holding(group, checked, fetched, set(periods), dict(gaps or {}), newest)


def test_a_run_asks_the_filers_first_then_late_filers_new_companies_and_history():
    full = [fin.shift("2026-09", -i) for i in range(20)]
    held = {
        "FILED": H(periods=full[1:]),                                      # lacks 2026-09, filed on 4 December
        "DONE": H(periods=full),                                           # filed and already read
        "ASKED": H(periods=full[1:], gaps={"2026-09": ("2026-12-06 09:00:00", 1)}),     # asked earlier today
        "LATE": H(periods=full[:1] + full[2:]),                            # lacks June, whose deadlines are over
        "TRIED": H(periods=full[:1] + full[2:], gaps={"2026-06": ("2026-11-30 22:20:00", 1)}),   # looked for six days ago
        "NONE": H(group="", checked="2026-11-01 22:20:00"),                # the source had nothing a month ago
        "OLDNONE": H(group="", checked="2026-08-01 22:20:00"),
        "HIST": H(periods=full[:6]),                                       # lacks 2025-03 and older
        "HIST2": H(periods=full[:10] + full[11:], gaps={"2024-03": ("2025-02-01 10:00:00", 1)}),   # one gap, asked long after: final
    }
    universe = sorted(held) + ["FRESH"]
    filers = {"FILED": date(2026, 12, 4), "DONE": date(2026, 12, 5), "ASKED": date(2026, 12, 3), "STALE": date(2026, 11, 20),
              "NOTLISTED": date(2026, 12, 5)}
    tasks = fin.plan_bist(TODAY, universe, filers, held, budget=50)
    why = [(t.symbol, t.why) for t in tasks]
    assert why[0] == ("FILED", "filed") and tasks[0].periods == fin.chunk("2026-09") and tasks[0].group == "XI_29"
    assert ("LATE", "sweep") in why and tasks[why.index(("LATE", "sweep"))].periods == fin.chunk("2026-06")
    assert ("FRESH", "new") in why and ("OLDNONE", "new") in why and tasks[why.index(("FRESH", "new"))].group is None
    assert [t.periods[0] for t in tasks if t.symbol == "HIST"] == ["2025-03", "2024-03", "2023-03", "2022-03"]
    for name in ("DONE", "ASKED", "TRIED", "NONE", "STALE", "NOTLISTED", "HIST2"):
        assert name not in {t.symbol for t in tasks}, name
    assert len({t.symbol for t in tasks if t.why != "history"}) == len([t for t in tasks if t.why != "history"])    # one request a company
    assert fin.plan_bist(TODAY, universe, filers, held, budget=2) == tasks[:2]


def test_a_report_filed_just_after_a_quarter_ends_is_the_quarter_before():
    full = [fin.shift("2026-03", -i) for i in range(20)]                  # a late filer: has March, lacks June
    today = date(2026, 10, 3)
    tasks = fin.plan_bist(today, ["LATE"], {"LATE": date(2026, 10, 2)}, {"LATE": H(periods=full)})
    assert [(t.why, t.periods) for t in tasks] == [("filed", fin.chunk("2026-06"))]          # not September, which nobody has yet
    done = {"LATE": H(periods=["2026-06"] + full, gaps={"2026-09": ("2026-10-03 22:20:00", 1)})}
    assert fin.plan_bist(date(2026, 10, 4), ["LATE"], {"LATE": date(2026, 10, 2)}, done) == []


def test_a_company_whose_request_failed_rests():
    full = [fin.shift("2026-09", -i) for i in range(20)]
    base = dict(periods=full[1:])
    filers = {"A": date(2026, 12, 5)}
    assert [t.symbol for t in fin.plan_bist(TODAY, ["A"], filers, {"A": H(**base)})] == ["A"]
    today_failed = H(**base)
    today_failed.failed = ["2026-12-06 22:21:00"]
    assert fin.plan_bist(TODAY, ["A"], filers, {"A": today_failed}) == []                     # not again today
    yesterday = H(**base)
    yesterday.failed = ["2026-12-05 22:21:00"]
    assert [t.symbol for t in fin.plan_bist(TODAY, ["A"], filers, {"A": yesterday})] == ["A"]
    thrice = H(**base)
    thrice.failed = ["2026-12-01 22:21:00", "2026-12-03 22:21:00", "2026-12-05 22:21:00"]
    assert fin.plan_bist(TODAY, ["A"], filers, {"A": thrice}) == [] and fin.resting(thrice, date(2026, 12, 7))
    assert not fin.resting(thrice, date(2026, 12, 8)) and not fin.resting(None, TODAY)        # the oldest is a week old: two left
    us = H(fin.US_GROUP)
    us.failed = ["2026-12-06 10:00:00"]
    assert fin.plan_us(TODAY, ["NEW", "BAD"], {"BAD": us}) == [fin.Task("us", "NEW", (), fin.US_GROUP, "due")]


def test_history_is_asked_newest_gap_first_across_companies():
    held = {s: H(periods=[fin.shift("2026-09", -i) for i in range(3)]) for s in ("AAA", "BBB")}
    tasks = fin.plan_bist(TODAY, ["AAA", "BBB"], {}, held, budget=100, years=3)
    # held: the last three quarters; wanted: twelve; asked: the nine before, four to a request, AAA and BBB in turn
    assert [(t.symbol, t.periods[0]) for t in tasks] == [("AAA", "2025-12"), ("BBB", "2025-12"), ("AAA", "2024-12"), ("BBB", "2024-12"),
                                                         ("AAA", "2023-12"), ("BBB", "2023-12")]
    assert all(t.why == "history" for t in tasks)


def test_us_companies_are_asked_when_their_next_filing_is_due():
    held = {"NEW": None, "FRESH": H(fin.US_GROUP, fetched="2026-11-20", newest="2026-09-27"),
            "DUE": H(fin.US_GROUP, fetched="2026-11-20", newest="2026-06-30"), "ASKED": H(fin.US_GROUP, fetched="2026-12-03", newest="2026-06-30"),
            "STOPPED": H(fin.US_GROUP, fetched="2026-11-20", newest="2025-12-31"), "STOPPED2": H(fin.US_GROUP, fetched="2026-10-20", newest="2025-12-31")}
    held = {k: v for k, v in held.items() if v}
    tasks = fin.plan_us(TODAY, ["NEW", "FRESH", "DUE", "ASKED", "STOPPED", "STOPPED2"], held, per_run=10)
    assert [t.symbol for t in tasks] == ["NEW", "STOPPED2", "DUE"]
    assert fin.plan_us(TODAY, ["NEW", "DUE"], held, per_run=1)[0].symbol == "NEW"


# --------------------------------------------------------------------------- fetching
def test_a_company_s_layout_is_found_once_and_remembered(settings):
    fake = FakeIsy({"AKBNK": ("UFRS_K", quarters("2026-09", 4)), "GONE": (None, {})})
    isy = fin.IsYatirim(settings, session=fake)
    out = fin.fetch(settings, fin.plan_bist(TODAY, ["AKBNK", "GONE"], {}, {}), isy=isy, today=TODAY)
    assert [c[:2] for c in fake.calls] == [("AKBNK", "XI_29"), ("AKBNK", "UFRS_K"), ("GONE", "XI_29"), ("GONE", "UFRS_K"), ("GONE", "UFRS")]
    assert out["requests"] == 5 and out["stored"] == 4 and out["none"] == 1 and out["companies"] == 2
    assert fake.headers["User-Agent"] == settings.financials_user_agent
    with fin.connect(settings) as conn:
        held = fin.holdings(conn, "bist")
    assert held["AKBNK"].group == "UFRS_K" and held["GONE"].group == ""
    nxt = fin.plan_bist(TODAY, ["AKBNK", "GONE"], {"AKBNK": date(2026, 12, 6)}, held)
    assert {t.group for t in nxt} == {"UFRS_K"} and "GONE" not in {t.symbol for t in nxt}


def test_a_failure_is_noted_and_the_company_is_not_asked_again_in_the_next_round(settings):
    fake = FakeIsy({"GOOD": ("XI_29", quarters("2026-09", 4))}, broken=("BAD",))
    isy = fin.IsYatirim(settings, session=fake)
    out = fin.fetch(settings, fin.plan_bist(TODAY, ["BAD", "GOOD"], {}, {}), isy=isy, today=TODAY)
    assert out["failed"] == 1 and out["companies"] == 1
    with fin.connect(settings) as conn:
        held = fin.holdings(conn, "bist")
    assert held["BAD"].failed and held["BAD"].failed[0].startswith("2026-12-06")
    assert "BAD" not in {t.symbol for t in fin.plan_bist(TODAY, ["BAD", "GOOD"], {}, held)}


def test_the_budget_is_looked_at_before_every_layout_tried(settings):
    fake = FakeIsy({})
    out = fin.fetch(settings, [fin.Task("bist", "NEWCO", fin.chunk("2026-09"), None, "new"), fin.Task("bist", "OTHER", fin.chunk("2026-09"), None, "new")],
                    isy=fin.IsYatirim(settings, session=fake), budget=2, today=TODAY)
    assert out["requests"] == len(fake.calls) == 2 and out["left"] == 2 and out["none"] == 0
    with fin.connect(settings) as conn:
        assert "NEWCO" not in fin.holdings(conn, "bist")                 # not concluded to have no statements: it was not asked in every layout


def test_quarters_before_the_listing_get_gaps_and_are_not_asked_again(settings):
    fake = FakeIsy({"NEWCO": ("XI_29", quarters("2026-09", 8))}, listed_only=True)       # listed two years ago
    isy = fin.IsYatirim(settings, session=fake)
    out = fin.backfill(settings, "bist", ["NEWCO"], years=5, today=TODAY, isy=isy)
    with fin.connect(settings) as conn:
        h = fin.holdings(conn, "bist")["NEWCO"]
    assert h.group == "XI_29" and h.periods == set(quarters("2026-09", 8)) and out["stored"] == 8
    assert {"2024-09", "2022-03"} <= set(h.gaps)                      # the years before the listing: asked once, noted
    calls = len(fake.calls)
    assert fin.plan_bist(TODAY, ["NEWCO"], {}, {"NEWCO": h}) == [] and fin.plan_bist(date(2026, 12, 7), ["NEWCO"], {}, {"NEWCO": h}) == []
    again = fin.backfill(settings, "bist", ["NEWCO"], years=5, today=TODAY, isy=isy)
    assert again["requests"] == 0 and len(fake.calls) == calls


def test_a_backfill_uses_one_client_for_all_its_rounds(settings, monkeypatch):
    fake, made = FakeIsy({"THYAO": ("XI_29", quarters("2026-09", 9))}), []
    real = fin.IsYatirim
    monkeypatch.setattr(fin, "IsYatirim", lambda s: made.append(1) or real(s, session=fake))
    out = fin.backfill(settings, "bist", ["THYAO"], years=3, today=TODAY)
    assert out["rounds"] >= 2 and made == [1]


def test_a_source_that_says_stop_ends_the_run_and_failures_in_a_row_too(settings, monkeypatch):
    tasks = [fin.Task("bist", s, fin.chunk("2026-09"), "XI_29", "filed") for s in ("A", "B", "C")]
    out = fin.fetch(settings, tasks, isy=fin.IsYatirim(settings, session=FakeIsy({}, status=429)), today=TODAY)
    assert out["stopped"].startswith("HTTP 429") and out["left"] == 3 and out["requests"] == 1
    monkeypatch.setattr(fin.time, "sleep", lambda s: None)
    many = [fin.Task("bist", f"S{i}", fin.chunk("2026-09"), "XI_29", "filed") for i in range(8)]
    out = fin.fetch(settings, many, isy=fin.IsYatirim(settings, session=FakeIsy({}, status=502)), today=TODAY)
    assert out["aborted"] == "5 requests failed in a row" and out["failed"] == 5 and out["left"] == 3
    with fin.connect(settings) as conn:
        assert conn.execute("SELECT COUNT(*) FROM failed").fetchone()[0] == 5


def test_a_backfill_fills_the_years_and_a_second_one_asks_nothing(settings):
    fake = FakeIsy({"THYAO": ("XI_29", quarters("2026-09", 9))})       # listed two years and a quarter ago
    out = fin.backfill(settings, "bist", ["THYAO"], years=3, today=TODAY, isy=fin.IsYatirim(settings, session=fake))
    with fin.connect(settings) as conn:
        h = fin.holdings(conn, "bist")["THYAO"]
    assert h.periods == set(quarters("2026-09", 9)) and out["stored"] == 9 and out["requests"] == len(fake.calls) == 3
    calls = len(fake.calls)
    again = fin.backfill(settings, "bist", ["THYAO"], years=3, today=TODAY, isy=fin.IsYatirim(settings, session=fake))
    assert again["requests"] == 0 and len(fake.calls) == calls


def test_sec_tickers_are_also_found_without_their_dash(settings):
    class Tickers:
        def tickers(self):
            return json.dumps({"0": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE"}, "1": {"cik_str": 1, "ticker": "ABCD", "title": "A"},
                               "2": {"cik_str": 2, "ticker": "ABC-D", "title": "B"}})

    with fin.connect(settings) as conn:
        ids = fin.ciks(conn, Tickers(), TODAY)
    assert ids["BRK-B"] == ids["BRKB"] == 1067983
    assert ids["ABCD"] == 1 and ids["ABC-D"] == 2                     # a dashless form never hides another company's ticker


def test_us_facts_are_fetched_by_cik_and_an_unknown_ticker_is_noted(settings):
    class FakeSec:
        def __init__(self):
            self.headers, self.urls = {}, []

        def get(self, url, params=None, timeout=None):
            self.urls.append(url)
            if url == fin.SEC_TICKERS_URL:
                return Resp(200, fixture("sec_tickers.json"))
            assert url == fin.SEC_FACTS_URL.format(cik=320193)
            return Resp(200, fixture("sec_aapl.json"))

    fake = FakeSec()
    out = fin.fetch(settings, fin.plan_us(TODAY, ["AAPL", "ZZZZ"], {}), sec=fin.Sec(settings, session=fake), today=TODAY)
    assert fake.urls == [fin.SEC_TICKERS_URL, fin.SEC_FACTS_URL.format(cik=320193)] and out["none"] == 1 and out["stored"] > 0
    assert fin.sec_key("BRK.B") == "BRK-B" and fin.sec_key("BRKB") == "BRK-B" and fin.sec_key("bfb") == "BF-B"
    with fin.connect(settings) as conn:
        held = fin.holdings(conn, "us")
        assert conn.execute("SELECT COUNT(*) FROM raw WHERE market = 'us'").fetchone()[0] == 1
    assert held["AAPL"].newest_end == "2026-09-26" and held["ZZZZ"].group == ""
    assert fin.plan_us(TODAY, ["AAPL", "ZZZZ"], held) == []           # nothing due before the next 10-Q


# --------------------------------------------------------------------------- the serving database
def test_the_serving_tables_get_what_is_new_or_changed_and_keep_everything_else(settings, db):
    conn = fin.connect(settings)
    fin.store_isy(conn, "THYAO", "XI_29", Q26, fixture("isy_thyao_2026.json"))
    fin.store_isy(conn, "THYAO", "XI_29", Q25, fixture("isy_thyao_2025.json"))
    fin.store_isy(conn, "THYAO", "XI_29", ("2010-12", "2010-09", "2010-06", "2010-03"), fixture("isy_thyao_2010.json"))
    conn.commit()
    db.db.execute("INSERT INTO financial_periods (symbol, period, digest) VALUES ('OTHER', '2026-09', 'x')")      # another machine's row
    out = fin.load_serving(settings, today=TODAY)
    assert out["periods"] == 8 and out["summaries"] == 1 and out["lines"] == 30 and out["wrote"] is True      # 2010 is older than five years
    row = db.rows("SELECT market, fin_group, months, fiscal_year, period_end, currency, items, source FROM financial_periods WHERE symbol = 'THYAO' AND period = '2026-09'")[0]
    items = json.loads(row[6])
    assert row[:6] == ("bist", "XI_29", 9, 2026, "2026-09-30", "TRY") and row[7] == "isyatirim"
    assert items["1BL"] == 2_583_379_000_000 and "1BM" not in items                   # zeros are left out
    assert db.rows("SELECT label_tr, statement, depth FROM financial_lines WHERE fin_group = 'XI_29' AND code = '1AA'") == [("Nakit ve Nakit Benzerleri", "bs", 1)]
    assert db.rows("SELECT COUNT(*) FROM financial_periods WHERE symbol = 'OTHER'") == [(1,)]
    db.statements.clear()
    assert fin.load_serving(settings, today=TODAY) == {"periods": 0, "lines": 0, "summaries": 0, "wrote": False}
    assert not [s for s in db.statements if s.lstrip().upper().startswith(("INSERT", "DELETE", "UPDATE"))]
    conn.execute("UPDATE period SET items = json_set(items, '$.\"3Z\"', 1.0) WHERE symbol = 'THYAO' AND period = '2026-09'")      # a correction
    conn.commit()
    conn.close()
    out = fin.load_serving(settings, today=TODAY)
    assert (out["periods"], out["summaries"], out["lines"]) == (1, 1, 0)


def test_the_serving_ddl_mirrors_schema_sql():
    stmts = {re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", s).group(1): s for s in cloud.statements(cloud.schema_file().read_text(encoding="utf-8"))
             if s.startswith("CREATE TABLE")}
    kinds = r"(\w+)\s+(VARCHAR\(\d+\)|CHAR\(\d+\)|TINYINT|SMALLINT|DATETIME|DATE|JSON|DOUBLE)\s+(NOT NULL|NULL)"
    for ddl in fin.SERVING_DDL:
        table = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", ddl).group(1)
        assert re.findall(kinds, ddl) == re.findall(kinds, stmts[table]), table
    cols = {t: [c for c, *_ in re.findall(kinds, stmts[t])] for t in ("financial_periods", "financial_lines", "financial_summary")}
    assert cols == {"financial_periods": fin.PERIOD_COLS, "financial_lines": fin.LINE_COLS, "financial_summary": fin.SUMMARY_COLS}
    assert cloud.FINANCIALS <= cloud.SKIP                       # only the host's store holds them: a push from elsewhere would empty them
