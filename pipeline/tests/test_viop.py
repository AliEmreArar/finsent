"""VİOP (viop.py): Borsa İstanbul's daily futures and options bulletin read into rows, the figures
derived from them, what a run asks for, the store that never asks twice, and the write of what
changed into the serving database. The fixtures are trimmed real bulletins (both header lines and
a selection of rows, byte for byte: 2019 in the 23-column layout, 2024 to 2026 in the 28-column
one), so a change of the layout shows here first."""
import re
import time
import weakref
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from finsent import cloud, mysql_sink, snapshot, viop
from finsent.config import get_settings

from .serving import Serving

FIX = Path(__file__).parent / "fixtures" / "viop"
D09, D10, D11 = date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11)
NOW = datetime(2026, 12, 10, 20, 30)
# XU030 13660.0 is illustrative (no 2026-12-10 spot exists offline); USDTRY and THYAO as the host's store held them
SPOTS = {"XU030": (13660.0, "yahoo"), "USDTRY": (51.0929, "usd_try"), "THYAO": (314.0, "close")}
SERVING_DDL = f"""
CREATE TABLE viop_futures ({', '.join(viop.FUTURES_COLS)}, PRIMARY KEY (asset, trade_date, code));
CREATE TABLE viop_options ({', '.join(viop.OPTIONS_COLS)}, PRIMARY KEY (asset, trade_date, code));
CREATE TABLE viop_assets ({', '.join(viop.ASSET_COLS)}, PRIMARY KEY (asset, trade_date));
CREATE TABLE market_daily (symbol, trade_date, close, usd_try, source, PRIMARY KEY (symbol, trade_date));
"""
ROW_KEYS = {"code", "form", "market", "segment", "underlying", "root", "asset", "grp", "quote", "kind", "flex", "adj", "expiry", "days",
            "contract_month", "cp", "strike", "settle", "prev_settle", "chg", "low", "high", "vwap", "value_tl", "premium_tl", "volume",
            "trades", "oi", "oi_change"}


def raw(name: str) -> bytes:
    return (FIX / name).read_bytes()


def bulletin(day: date) -> bytes:
    return raw(f"viop_{day:%Y%m%d}.csv")


def dated(day: date, data: bytes, new: date) -> bytes:
    """A bulletin of ``day`` as if it were ``new``'s (the trade date of every row)."""
    return re.sub(rb"(?m)^" + day.isoformat().encode() + rb";", new.isoformat().encode() + b";", data)


def edit_row(data: bytes, code: str, column: str, value: str) -> bytes:
    """``data`` with one field of one row replaced."""
    lines = data.decode().split("\n")
    ix = [h.strip() for h in lines[1].split(";")].index(column)
    for n, line in enumerate(lines[2:], 2):
        fields = line.split(";")
        if len(fields) > 1 and fields[1] == code:
            fields[ix] = value
            lines[n] = ";".join(fields)
    return "\n".join(lines).encode()


def add_row(data: bytes, like: str, code: str) -> bytes:
    """``data`` with a copy of the row of ``like`` under the code ``code``, right after it."""
    lines = data.decode().split("\n")
    n = next(n for n, line in enumerate(lines) if f";{like};" in line)
    return "\n".join(lines[:n + 1] + [lines[n].replace(f";{like};", f";{code};")] + lines[n + 1:]).encode()


def new_grammar(day: date) -> bytes:
    """D10's bulletin as ``day``'s with 4 of its 267 codes in a form no regex reads: it passes
    ``check`` (and is stored), ``parse`` refuses it (more than 1 % unknown)."""
    data = dated(D10, bulletin(D10), day)
    for code in ("F_HALKB1226", "F_HALKB0127", "F_HALKB0227", "F_VAKBN1226"):
        data = data.replace(f";{code};".encode(), f";W_{code};".encode())
    return data


@pytest.fixture(autouse=True)
def small(monkeypatch):
    """The fixtures are a few hundred rows: the floors a real bulletin must reach are lowered."""
    monkeypatch.setattr(viop, "MIN_ROWS", 2)
    monkeypatch.setattr(viop, "MIN_FUTURES", 1)


@pytest.fixture
def settings(tmp_path):
    return replace(get_settings(), viop_db_path=str(tmp_path / "viop.db"), viop_interval_s=0.0, viop_since="", viop_history_days=20,
                   viop_announce=True, lake_dir=str(tmp_path / "lake"))


@pytest.fixture
def db(monkeypatch):
    serving = Serving(SERVING_DDL)
    monkeypatch.setattr(mysql_sink, "connect", serving.connect)
    return serving


def derived(day: date = D10, spots: dict | None = None, data: bytes | None = None) -> dict:
    out = viop.derive(viop.parse(data or bulletin(day), day), day, SPOTS if spots is None else spots)
    return {"assets": {a["asset"]: a for a in out["assets"]}, "futures": {r["code"]: r for r in out["futures"]}, "raw": out}


def put(settings, *days: date, data: dict | None = None) -> None:
    """Bulletins into the store, as a fetch would leave them."""
    conn = viop.connect(settings)
    for d in days:
        viop.store_bulletin(conn, d, (data or {}).get(d) or bulletin(d), NOW)
    conn.commit()
    conn.close()


class Resp:
    def __init__(self, status: int, content: bytes = b"", headers: dict | None = None):
        self.status_code, self.content, self.headers = status, content, headers or {}


class Site:
    """The exchange's site as a session: ``answers`` = day -> status or bytes (404 for any other day)."""

    def __init__(self, answers: dict | None = None):
        self.answers, self.urls, self.headers = answers or {}, [], {}

    def get(self, url, timeout=None):
        self.urls.append(url)
        day = datetime.strptime(re.search(r"viop_(\d{8})\.csv$", url).group(1), "%Y%m%d").date()
        answer = self.answers.get(day, 404)
        if isinstance(answer, Exception):
            raise answer
        return Resp(200, answer) if isinstance(answer, bytes) else Resp(answer, b"<!DOCTYPE html>")


def client(site: Site) -> viop.Http:
    http = viop.Http("finsent/1.0 (personal research project)", 3.0, session=site)
    http.interval = 0.0                     # no waiting in tests (the floor itself is tested in test_http_client)
    return http


# --------------------------------------------------------------------------- reading the file
def test_both_layouts_parse_to_the_same_keys():
    old = viop.parse(bulletin(date(2019, 1, 2)), date(2019, 1, 2))
    new = viop.parse(bulletin(D10), D10)
    assert (old["rows"], old["unmatched"], new["rows"], new["unmatched"]) == (25, 0, 267, 0)
    assert {frozenset(r) for r in old["futures"] + old["options"] + new["futures"] + new["options"]} == {frozenset(ROW_KEYS)}
    xu = next(r for r in new["futures"] if r["code"] == "F_XU0301226")
    assert (xu["settle"], xu["prev_settle"], xu["chg"], xu["low"], xu["high"], xu["volume"], xu["trades"], xu["oi"], xu["oi_change"]) == (
        13893.0, 13919.0, -0.001868, 13710.0, 14009.0, 328653, 109637, 571902, 1214)
    assert (xu["asset"], xu["grp"], xu["quote"], xu["kind"], xu["expiry"], xu["days"]) == ("XU030", "endeks", "puan", "F", date(2026, 12, 31), 21)
    old_xu = next(r for r in old["futures"] if r["code"] == "F_XU0300219")
    assert (old_xu["asset"], old_xu["settle"], old_xu["prev_settle"], old_xu["contract_month"]) == ("XU030", 115.575, 118.025, "2019-02")
    assert viop.contract_size("INF", "XU030", date(2019, 1, 2)) == 100.0 and viop.contract_size("INF", "XU030", D10) == 10.0   # the 2020 rescale


def test_a_bom_crlf_a_missing_last_newline_or_an_extra_column_change_nothing():
    data = bulletin(D10)
    base = viop.parse(data, D10)
    lines = data.decode().rstrip("\n").split("\n")
    wider = "\n".join([lines[0] + ";YENI SUTUN", lines[1] + ";NEW COLUMN"] + [line + ";7" for line in lines[2:]]) + "\n"
    for variant in (b"\xef\xbb\xbf" + data, data.replace(b"\n", b"\r\n"), data.rstrip(b"\n"), wider.encode()):
        assert viop.parse(variant, D10) == base
    assert viop.check(b"\xef\xbb\xbf" + data, D10).startswith("TARIH;")


def test_what_is_not_a_bulletin_is_refused(monkeypatch):
    data = bulletin(D10)
    lines = data.decode().split("\n")

    def refused(blob: bytes, day: date = D10, match: str = "") -> str:
        with pytest.raises(viop.BulletinError, match=match):
            viop.parse(blob, day)
        return "refused"

    refused(raw("not_found.html"), match="not a bulletin")
    refused("\n".join([lines[0]] + lines[2:]).encode(), match="English header")
    refused("\n".join(lines[:5] + [lines[5].rsplit(";", 1)[0]] + lines[6:]).encode(), match="fields")
    refused(data, D11, match="not 2026-12-11")                                             # the file of another day
    refused("\n".join(lines[:4] + [lines[3]] + lines[4:]).encode(), match="duplicate code")
    unknown = data
    for code in ("F_HALKB1226", "F_HALKB0127", "F_HALKB0227"):                              # 3 of 267 rows: more than 1 %
        unknown = unknown.replace(f";{code};".encode(), f";X_{code};".encode())
    refused(unknown, match="unknown codes")
    one = data.replace(b";F_HALKB1226;", b";X_F_HALKB1226;")                               # 1 of 267: left out and counted
    assert viop.parse(one, D10)["unmatched"] == 1 and viop.check(unknown, D10)
    with pytest.raises(viop.BulletinError, match="not a number"):
        viop.parse(edit_row(data, "F_XU0301226", "SETTLEMENT PRICE", "INF"), D10)          # never float() of a text: INF is a segment
    # the size limits, with the module's own floors, on a 600-row copy (one futures row, 600 codes)
    monkeypatch.setattr(viop, "MIN_ROWS", 1000)
    monkeypatch.setattr(viop, "MIN_FUTURES", 100)
    template = next(line for line in lines[2:] if ";F_XU0301226;" in line)
    copy = "\n".join(lines[:2] + [template.replace("F_XU0301226", f"F_S{n:04d}X1226") for n in range(600)]) + "\n"
    refused(copy.encode(), match="600 rows, fewer than 1000")
    monkeypatch.setattr(viop, "MIN_ROWS", 500)
    assert viop.check(copy.encode(), D10)
    options = copy.replace("D_IX_FUT", "D_IX_ECO", 550)
    refused(options.encode(), match="50 futures rows, fewer than 100")
    refused(copy.encode() + b"9" * viop.MAX_BYTES, match="more than 5000000")


def test_every_code_family_and_its_asset_key():
    rows = {}
    for day in (D10, date(2025, 6, 2), date(2019, 1, 2), date(2024, 1, 2), date(2026, 1, 5)):
        p = viop.parse(bulletin(day), day)
        rows |= {r["code"]: r for r in p["futures"] + p["options"]}
    for code in rows:                                                                       # each code is read by exactly one regex
        assert sum(1 for _, rx in viop.FORMS if rx.match(code)) == 1, code
    assert viop.RE_FUT_STD.match("F_XU0300227").group("root") == "XU030"                   # not XU0 and a day 30
    r = rows["F_XU0300227"]
    assert (r["asset"], r["form"], r["contract_month"]) == ("XU030", "fut_std", "2027-02")
    r = rows["TM_F_USDTRY111226"]
    assert (r["asset"], r["flex"], r["contract_month"], r["expiry"], r["days"]) == ("USDTRY", True, None, date(2026, 12, 11), 1)
    assert (rows["F_P_USDTRY1226"]["asset"], rows["F_P_USDTRY1226"]["grp"]) == ("USDTRYP", "diger")
    assert (rows["F_TRT131130T14_1226"]["asset"], rows["F_TRT131130T14_1226"]["form"]) == ("TRT131130T14", "fut_bond")
    assert (rows["F_ELCBASQ127"]["asset"], rows["F_ELCBASQ127"]["contract_month"]) == ("ELCBAS", None)
    r = rows["O_USDTRYKE1226P52000"]
    assert (r["asset"], r["cp"], r["strike"], r["grp"], r["kind"]) == ("USDTRY", "P", 52.0, "doviz", "O")       # per dollar, not per 1,000
    assert (r["settle"], r["prev_settle"], r["premium_tl"]) == (pytest.approx(0.4099), pytest.approx(0.4776), 1046810.0)   # 409.9 / 477.6 per 1,000
    assert {r["asset"] for c, r in rows.items() if c.startswith("O_P_USDTRYKE1226")} == {"USDTRYP"}
    assert rows["F_KOZAL0625"]["asset"] == "TRALT"                                          # the code the app knows today
    assert (rows["F_BIMAS0625N1"]["adj"], rows["F_BIMAS0625N1"]["asset"]) == (1, "BIMAS")
    assert rows["O_THYAOE1226C330.00"]["strike"] == 330.0 and rows["O_THYAOE1226C330.00"]["asset"] == "THYAO"
    assert all(viop.KEY_RE.match(r["asset"]) for r in rows.values())


def test_zero_and_empty_fields():
    rows = {}
    for day in (D10, date(2024, 1, 2), date(2026, 1, 5)):
        p = viop.parse(bulletin(day), day)
        rows |= {r["code"]: r for r in p["futures"] + p["options"]}
    r = rows["F_P_USDTRY1226"]                                                              # listed, never traded: a stale settlement
    assert (r["low"], r["high"], r["vwap"], r["chg"], r["volume"]) == (None, None, None, 0.0, 0)
    r = rows["O_VAKBNE1226C28.00"]                                                          # its first day
    assert (r["prev_settle"], r["chg"], r["volume"]) == (None, None, 75)
    r = rows["O_SISEE0124P44.00"]                                                           # off the order book: volume, no prices
    assert (r["volume"], r["premium_tl"], r["low"], r["high"]) == (10000, 400000.0, None, None)
    r = rows["TM_O_TUPRSE050126C210.00"]                                                    # its expiry day
    assert (r["settle"], r["chg"], r["days"], r["oi"]) == (0.0, None, 0, 1000)


# --------------------------------------------------------------------------- the derived figures
def test_tenor_prefers_the_plain_series_and_skips_flexible_ones():
    d = derived()
    assert {c: r["tenor"] for c, r in d["futures"].items() if c.startswith("F_XU030")} == {"F_XU0301226": 1, "F_XU0300227": 2, "F_XU0300427": 3}
    assert {r["tenor"] for c, r in d["futures"].items() if c.startswith("TM_F_USDTRY")} == {None}
    assert d["assets"]["USDTRY"]["near_code"] == "F_USDTRY1226" and d["assets"]["USDTRY"]["next_code"] == "F_USDTRY0127"
    june = derived(date(2025, 6, 2), {"BIMAS": (499.0, "close")})
    bimas = june["assets"]["BIMAS"]
    assert (bimas["near_code"], bimas["basis"], bimas["size"], bimas["notional_tl"]) == ("F_BIMAS0625N1", None, 99.0, 49440.6)
    assert bimas["spot"] == 499.0 and june["futures"]["F_BIMAS0625N1"]["basis"] is None    # an adjusted series has no basis
    assert june["assets"]["BIMAS"]["cal_carry"] is None                                    # ... nor a calendar spread
    # a plain series listed beside the adjusted one of the same expiry is the contract, though it holds less open interest
    both = edit_row(add_row(bulletin(date(2025, 6, 2)), "F_BIMAS0625N1", "F_BIMAS0625"), "F_BIMAS0625", "OPEN POSITION", "500")
    plain = derived(date(2025, 6, 2), {"BIMAS": (499.0, "close")}, data=both)
    assert {c: r["tenor"] for c, r in plain["futures"].items() if c.startswith("F_BIMAS")} == {"F_BIMAS0625": 1, "F_BIMAS0625N1": None,
                                                                                            "F_BIMAS0725N1": 2, "F_BIMAS0825": 3}
    assert (plain["assets"]["BIMAS"]["near_code"], plain["assets"]["BIMAS"]["size"], plain["assets"]["BIMAS"]["near_oi"]) == ("F_BIMAS0625", 100.0, 500)


def test_basis_carry_and_calendar_carry():
    d = derived()
    a, f = d["assets"], d["futures"]
    ap = lambda v: pytest.approx(v, abs=1e-6)  # noqa: E731
    xu = a["XU030"]
    assert (xu["near_code"], xu["basis"], xu["carry"], xu["cal_carry"], xu["near_chg"], xu["size"], xu["notional_tl"]) == (
        "F_XU0301226", ap(0.017057), ap(0.296469), ap(0.311579), ap(-0.001868), 10.0, ap(138930.0))
    assert (xu["spot"], xu["spot_src"], xu["quote"], xu["name"], xu["grp"]) == (13660.0, "yahoo", "puan", "BIST 30", "endeks")
    usd = a["USDTRY"]
    assert (usd["near_code"], usd["basis"], usd["carry"], usd["cal_carry"]) == ("F_USDTRY1226", ap(0.017245), ap(0.299736), ap(0.314813))
    assert (f["F_USDTRY0127"]["basis"], f["F_USDTRY0127"]["carry"]) == (ap(0.042689), ap(0.311629))
    assert (f["F_USDTRY1227"]["basis"], f["F_USDTRY1227"]["carry"], f["F_USDTRY1227"]["cal_carry"]) == (ap(0.34827), ap(0.329322), ap(0.325413))
    th = a["THYAO"]
    assert (th["basis"], th["carry"], th["cal_carry"], th["near_chg"], th["notional_tl"], th["name"]) == (
        ap(0.02086), ap(0.362564), ap(0.349453), ap(0.010561), ap(32055.0), "THYAO")
    assert (a["XAUTRY"]["spot"], a["XAUTRY"]["basis"], a["XAUTRY"]["cal_carry"]) == (None, None, ap(0.384198))   # no spot for metals
    assert (a["XAUTRY"]["name"], a["USDTRY"]["name"], a["TRT131130T14"]["name"]) == ("Gram altın", "Dolar/TL", "Devlet tahvili TRT131130T14")
    assert (a["XAUUSD"]["quote"], a["XAUUSD"]["notional_tl"], a["TLREF1M"]["quote"]) == ("USD", None, "oran")


def test_no_carry_in_the_last_ten_days_no_basis_on_untraded_or_adjusted_rows():
    data = edit_row(bulletin(D10), "F_XU0301226", "EXPIRATION DATE", "2026-12-17")
    d = derived(data=data, spots=SPOTS | {"USDTRYP": (51.0929, "usd_try")})
    xu = d["futures"]["F_XU0301226"]
    assert (xu["days"], xu["basis"], xu["carry"]) == (7, pytest.approx(0.017057, abs=1e-6), None)
    assert d["assets"]["XU030"]["carry"] is None and d["assets"]["XU030"]["basis"] is not None
    phys = d["futures"]["F_P_USDTRY1226"]                                                   # its spot is accepted, but it never traded
    assert d["assets"]["USDTRYP"]["spot"] == 51.0929 and (phys["basis"], phys["carry"], phys["cal_carry"]) == (None, None, None)
    assert all(r["basis"] is None for c, r in d["futures"].items() if r["volume"] == 0)


def test_a_spot_out_of_line_with_the_settlement_is_not_used():
    d = derived(spots=SPOTS | {"THYAO": (160.0, "close")})                                 # a close from before a split, say
    th = d["assets"]["THYAO"]
    assert (th["spot"], th["spot_src"], th["basis"], th["carry"]) == (None, None, None, None)
    assert th["cal_carry"] == pytest.approx(0.349453, abs=1e-6)                             # the calendar spread needs no spot
    assert d["raw"]["rejected"] == ["THYAO"] and all(r["basis"] is None for c, r in d["futures"].items() if r["asset"] == "THYAO")


def test_option_aggregates_floors_and_top_strikes():
    d = derived()
    xu = d["assets"]["XU030"]
    assert (xu["opt_series"], xu["opt_traded"], xu["call_oi"], xu["put_oi"], xu["pc_oi"], xu["pc_volume"], xu["opt_expiry"],
            xu["call_top_strike"], xu["put_top_strike"]) == (82, 20, 73067, 59144, 0.809449, 1.123073, date(2026, 12, 31), 14250.0, 15500.0)
    assert (xu["fut_oi"], xu["fut_oi_change"], xu["fut_value_tl"], xu["fut_series"]) == (601313, 1754, 46967767250.0, 3)
    assert (d["assets"]["THYAO"]["pc_oi"], d["assets"]["THYAO"]["pc_volume"]) == (0.315467, None)
    halkb = d["assets"]["HALKB"]                                                            # puts only in the fixture
    assert (halkb["pc_oi"], halkb["call_top_strike"], halkb["put_top_strike"]) == (None, None, 32.0)
    assert (d["assets"]["USDTRY"]["call_top_strike"], d["assets"]["USDTRY"]["put_top_strike"]) == (62.0, 52.0)
    assert d["assets"]["XAUTRY"]["opt_series"] == 0 and d["assets"]["XAUTRY"]["pc_oi"] is None
    assert (len(d["raw"]["options"]), len(d["raw"]["futures"]), len(d["raw"]["assets"])) == (141, 60, 14)
    assert all(r["oi"] > 0 or r["volume"] > 0 for r in d["raw"]["options"])
    assert all(list(r) == viop.OPTIONS_COLS for r in d["raw"]["options"]) and all(list(r) == viop.FUTURES_COLS for r in d["raw"]["futures"])
    assert all(list(r) == viop.ASSET_COLS[:-2] for r in d["raw"]["assets"])
    # a tie goes to the strike nearest the reference, then the lower one
    rows = [{"cp": "C", "expiry": D10, "strike": k, "oi": 60} for k in (90.0, 110.0, 120.0)]
    assert viop._top_strike(rows, "C", D10, 108.0) == 110.0 and viop._top_strike(rows, "C", D10, 100.0) == 90.0
    assert viop._top_strike(rows[:1], "C", D10, 100.0) is None                              # under 100 contracts


def test_digest_is_stable_and_moves_with_a_late_spot():
    def digests(spots):
        out = viop.derive(viop.parse(bulletin(D10), D10), D10, spots)
        return {a["asset"]: viop.digest(a, [r for r in out["futures"] if r["asset"] == a["asset"]]) for a in out["assets"]}

    first, again = digests({}), digests({})
    assert first == again and all(re.fullmatch(r"[0-9a-f]{16}", g) for g in first.values())
    late = digests({"XU030": (13660.0, "yahoo")})
    assert late["XU030"] != first["XU030"] and {a for a in late if late[a] != first[a]} == {"XU030"}


# --------------------------------------------------------------------------- what a run asks for
def test_plan():
    now = datetime(2026, 12, 10, 20, 25)
    since = date(2026, 10, 1)
    sessions = {date(2026, 10, 1) + timedelta(days=n) for n in range(80)}
    sessions = {d for d in sessions if d.weekday() < 5 and d <= D10}
    held = {date(2026, 12, 8)}
    asked = {date(2026, 12, 7): {"state": "closed", "tries": 1, "last_at": now, "note": None}}
    out = viop.plan(now, sessions, held, asked, None, 3, since)
    assert date(2026, 12, 8) not in out and date(2026, 12, 7) not in out                   # held and closed days are never asked
    recent = [d for d in sorted(sessions, reverse=True) if d >= D10 - timedelta(days=10) and d not in held and d not in asked]
    older = [d for d in sorted(sessions, reverse=True) if d < D10 - timedelta(days=10)]
    assert out == recent + older[:3] and out[0] == D10                                    # recent first, then older ones newest first, cut
    assert viop.plan(now.replace(hour=19, minute=59), sessions, held, asked, None, 3, since)[0] == date(2026, 12, 9)   # before 20:05
    assert min(viop.plan(now, sessions, held, asked, None, 500, date(2026, 11, 2))) == date(2026, 11, 2)                 # the floor
    tired = {date(2026, 12, 9): {"state": "failed", "tries": 3, "last_at": now - timedelta(days=2), "note": "x"}}
    assert date(2026, 12, 9) not in viop.plan(now, sessions, held, tired, None, 3, since)                                # it rests
    tired[date(2026, 12, 9)]["last_at"] = now - timedelta(days=8)
    assert date(2026, 12, 9) in viop.plan(now, sessions, held, tired, None, 3, since)                                    # ... a week
    tired[date(2026, 12, 9)] |= {"tries": 2, "last_at": now}
    assert date(2026, 12, 9) in viop.plan(now, sessions, held, tired, None, 3, since)
    assert viop.plan(now, sessions, held, asked, now - timedelta(days=3), 3, since) == [D10]                             # after a refusal
    assert viop.plan(now.replace(hour=19), sessions, held, asked, now - timedelta(days=3), 3, since) == []
    assert viop.plan(now, sessions, held, asked, now - timedelta(days=8), 3, since) == out


def test_http_client(monkeypatch):
    slept, clock = [], [100.0]
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s) or clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    class Session:
        def __init__(self, answers):
            self.answers, self.calls, self.headers = list(answers), 0, {}

        def get(self, url, timeout=None):
            self.calls += 1
            return self.answers.pop(0)

    s = Session([Resp(200, b"TARIH;", {"Date": "Thu, 10 Dec 2026 17:30:00 GMT"}), Resp(404)])
    http = viop.Http("finsent/1.0 (personal research project)", 0.5, session=s)
    assert s.headers["User-Agent"] == "finsent/1.0 (personal research project)" and s.headers["Accept"] == "text/csv,*/*"
    assert http.interval == 2.0                                                             # never under two seconds
    assert http.get(viop.url(D10)) == b"TARIH;" and http.get(viop.url(D09)) is None
    assert slept == [2.0] and http.requests == 2                                            # the second start waited the interval
    for status in (403, 418, 429):
        s = Session([Resp(status), Resp(200, b"x")])
        with pytest.raises(viop.SourceRefused) as caught:
            viop.Http("ua", 3.0, session=s).get(viop.url(D10))
        assert caught.value.status == status and s.calls == 1                              # no retry
    s = Session([Resp(503), Resp(200, b"TARIH;")])
    assert viop.Http("ua", 3.0, session=s).get(viop.url(D10)) == b"TARIH;" and s.calls == 2
    s = Session([Resp(503)] * 3)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        viop.Http("ua", 3.0, session=s).get(viop.url(D10))
    assert viop.url(D10) == "https://www.borsaistanbul.com/data/vadeli/viop_20261210.csv"


def test_fetch_stores_valid_files_once(settings, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)                                     # the retries' pauses
    site = Site({D09: raw("not_found.html"), D10: bulletin(D10)})                          # an HTML page with 200, and the file
    out = viop.fetch(settings, [D10, D09], D10, http=client(site), now=NOW)
    assert out["stored"] == [D10] and out["failed"] == [D09] and "viop_20261209.csv: not a bulletin" in out["errors"]["2026-12-09"]
    conn = viop.connect(settings)
    assert viop.held_days(conn) == [D10] and viop.raw_of(conn, D10) == bulletin(D10)
    assert viop.asked(conn)[D09]["state"] == "failed" and viop.asked(conn)[D09]["tries"] == 1
    again = viop.plan(NOW, {D09, D10}, viop.held_days(conn), viop.asked(conn), viop.refused_at(conn), 20, date(2026, 12, 1))
    assert again == [D09]                                                                   # the stored day is not asked again
    conn.close()
    assert viop.fetch(settings, [], D10, http=client(site)) == {"asked": 0, "stored": [], "not_published": [], "closed": [], "failed": [], "errors": {}}
    # three failures in a row end the run; a refusal ends it at once and starts the pause
    broken = Site({d: ConnectionError("reset") for d in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4))})
    out = viop.fetch(settings, [date(2026, 12, 4), date(2026, 12, 3), date(2026, 12, 2), date(2026, 12, 1)], D10, http=client(broken), now=NOW)
    assert len(out["failed"]) == 3 and out["aborted"].startswith("3 istek üst üste başarısız") and len(broken.urls) == 9    # 3 tries each
    out = viop.fetch(settings, [D11, D09], D11, http=client(Site({D11: 429})), now=NOW)
    assert out["stopped"] == "Borsa İstanbul HTTP 429 yanıtı verdi; bugün başka istek yapılmadı" and out["asked"] == 1
    conn = viop.connect(settings)
    assert viop.refused_at(conn) == NOW.replace(microsecond=0)
    conn.close()


def test_a_404_on_a_past_day_with_a_later_bulletin_closes_it(settings):
    holiday, before = date(2026, 12, 8), date(2026, 12, 4)
    out = viop.fetch(settings, [D10, D09, holiday], D10, http=client(Site({D09: bulletin(D09)})), now=NOW)
    assert out["not_published"] == [D10] and out["stored"] == [D09] and out["closed"] == [holiday]
    conn = viop.connect(settings)
    state = viop.asked(conn)
    assert state[D10]["state"] == "waiting" and state[holiday]["state"] == "closed"         # today: asked again at the second try
    viop.note_asked(conn, before, "waiting", "404", NOW)                                    # no later file held then: it waits
    assert viop.asked(conn)[before]["state"] == "waiting"
    assert viop.plan(NOW, {D10, D09, holiday, before}, viop.held_days(conn), viop.asked(conn), None, 20, date(2026, 12, 1)) == [D10, before]
    conn.close()


# --------------------------------------------------------------------------- the serving database
def test_load_writes_then_an_idle_load_writes_nothing(settings, db):
    put(settings, D09, D10)
    out = viop.load_serving(settings, now=NOW)
    assert (out["loaded"], out["written"], out["newest"], out["advanced"], out["refused_days"]) == (2, 2, "2026-12-10", True, [])
    assert out["day"] == {"futures": 60, "options": 141, "assets": 14} and out["rows"]["assets"] == 28 and out["rows"]["futures"] == 120
    assert db.rows("SELECT COUNT(*) FROM viop_futures WHERE trade_date = '2026-12-10'") == [(60,)]
    row = db.rows("SELECT near_code, near_settle, cal_carry, grp, digest, updated_at FROM viop_assets WHERE asset = 'XU030' AND trade_date = '2026-12-10'")[0]
    assert row[:4] == ("F_XU0301226", 13893.0, pytest.approx(0.311579, abs=1e-6), "endeks") and len(row[4]) == 16 and row[5] == "2026-12-10 20:30:00"
    assert db.rows("SELECT tenor, flex, expiry FROM viop_futures WHERE code = 'TM_F_USDTRY111226' AND trade_date = '2026-12-10'") == [(None, 1, "2026-12-11")]
    db.statements.clear()
    again = viop.load_serving(settings, now=NOW + timedelta(hours=1))
    assert (again["written"], again["advanced"], again["rows"]) == (0, False, {"futures": 0, "assets": 0, "options": 0})
    assert not [s for s in db.statements if s.lstrip().upper().startswith(("INSERT", "DELETE", "UPDATE"))]
    forced = viop.load_serving(settings, newest=1, force=True, now=NOW)
    assert forced["written"] == 1 and forced["rows"] == {"futures": 60, "assets": 14, "options": 141}


def test_options_are_kept_for_the_two_newest_sessions(settings, db):
    put(settings, D09)
    viop.load_serving(settings, now=NOW)
    put(settings, D10)
    viop.load_serving(settings, now=NOW)
    assert db.rows("SELECT trade_date, COUNT(*) FROM viop_options GROUP BY trade_date ORDER BY 1") == [("2026-12-09", 139), ("2026-12-10", 141)]
    put(settings, D11, data={D11: dated(D10, bulletin(D10), D11)})
    out = viop.load_serving(settings, now=NOW + timedelta(days=1))
    assert out["pruned"] == 139 and out["newest"] == "2026-12-11" and out["advanced"] is True
    assert db.rows("SELECT trade_date, COUNT(*) FROM viop_options GROUP BY trade_date ORDER BY 1") == [("2026-12-10", 141), ("2026-12-11", 141)]
    assert db.rows("SELECT COUNT(DISTINCT trade_date) FROM viop_futures") == [(3,)]                  # futures and assets stay


def test_files_the_parser_refuses_leave_the_last_good_options_in_place(settings, db, monkeypatch):
    put(settings, D09, D10)
    viop.load_serving(settings, now=NOW)
    good = [("2026-12-09", 139), ("2026-12-10", 141)]
    d14 = date(2026, 12, 14)
    for day in (D11, d14):                                                                  # a new code grammar from 12-11 on
        put(settings, day, data={day: new_grammar(day)})
        out = viop.load_serving(settings, days=[day], now=datetime.combine(day, NOW.time()))
        assert day.isoformat() in out["refused_days"] and out["pruned"] == 0 and out["newest"] == "2026-12-10"
        assert db.rows("SELECT trade_date, COUNT(*) FROM viop_options GROUP BY trade_date ORDER BY 1") == good    # the page keeps the last good session
    assert viop.status(settings)["unread"] == ["2026-12-11", "2026-12-14"]
    monkeypatch.setattr(viop, "MAX_UNMATCHED", 0.02)                                       # the parser is fixed: viop-load --all
    conn = viop.connect(settings)
    out = viop.load_serving(settings, newest=len(viop.held_days(conn)), now=datetime.combine(d14, NOW.time()))
    conn.close()
    assert out["refused_days"] == [] and out["newest"] == "2026-12-14" and out["pruned"] == 280
    assert db.rows("SELECT trade_date, COUNT(*) FROM viop_options GROUP BY trade_date ORDER BY 1") == [("2026-12-11", 141), ("2026-12-14", 141)]
    assert viop.status(settings)["unread"] == []


def test_a_store_that_holds_less_never_removes_the_serving_options(settings, db, tmp_path):
    put(settings, D09, D10)
    viop.load_serving(settings, now=NOW)
    kept = db.rows("SELECT trade_date, COUNT(*) FROM viop_options GROUP BY trade_date ORDER BY 1")
    db.statements.clear()
    empty = replace(settings, viop_db_path=str(tmp_path / "empty" / "viop.db"))           # a new or replaced store
    assert viop.load_serving(empty, now=NOW)["written"] == 0 and db.statements == []        # not even a connection
    older = replace(settings, viop_db_path=str(tmp_path / "older" / "viop.db"))           # one that holds an older session only
    june = date(2025, 6, 2)
    put(older, june)
    out = viop.load_serving(older, now=NOW)
    assert out["written"] == 1 and out["pruned"] == 0 and not [s for s in db.statements if s.lstrip().upper().startswith("DELETE")]
    assert db.rows("SELECT trade_date, COUNT(*) FROM viop_options WHERE trade_date > '2026-01-01' GROUP BY trade_date ORDER BY 1") == kept


def test_a_stored_session_the_serving_database_lacks_is_written_by_the_next_load(settings, db, monkeypatch):
    days = [d for d in (date(2026, 12, 1) + timedelta(days=n) for n in range(10)) if d.weekday() < 5]        # 8 sessions, 12-01 .. 12-10
    put(settings, *days, data={d: dated(D10, bulletin(D10), d) for d in days})
    real, calls = mysql_sink.upsert, []

    def drops(conn, table, df, cols, batch=2000):                                          # the connection drops at the third day
        calls.append(table)
        if len(calls) == 5:
            raise RuntimeError("(2013, 'Lost connection to MySQL server during query')")
        return real(conn, table, df, cols, batch=batch)

    monkeypatch.setattr(mysql_sink, "upsert", drops)
    with pytest.raises(RuntimeError, match="2013"):
        viop.load_serving(settings, days=days, now=NOW)
    served = lambda: [d for (d,) in db.rows("SELECT DISTINCT trade_date FROM viop_assets ORDER BY 1")]  # noqa: E731
    assert served() == ["2026-12-01", "2026-12-02"] and viop.status(settings)["serving"]["missing"] == 6
    monkeypatch.setattr(mysql_sink, "upsert", real)
    out = viop.load_serving(settings, now=NOW + timedelta(days=1))                         # the next evening: nothing new stored
    assert (out["loaded"], out["missing"], out["written"]) == (6, 1, 6)                     # the five newest, and 12-03 that no run would ask again
    assert served() == [d.isoformat() for d in days] and viop.status(settings)["serving"]["missing"] == 0
    again = viop.load_serving(settings, now=NOW + timedelta(days=1))
    assert (again["loaded"], again["missing"], again["written"]) == (5, 0, 0)
    # a day the parser refused is not read again unless asked for (viop-load --all after a fix)
    conn = viop.connect(settings)
    conn.execute("UPDATE bulletin SET error = 'refused' WHERE day = '2026-12-02'")
    conn.commit()
    conn.close()
    db.db.execute("DELETE FROM viop_assets WHERE trade_date = '2026-12-02'")
    out = viop.load_serving(settings, now=NOW + timedelta(days=1))
    assert (out["loaded"], out["missing"], out["refused_days"]) == (5, 0, []) and viop.status(settings)["serving"]["missing"] == 0


def test_one_parsed_bulletin_is_alive_at_a_time(settings, db, monkeypatch):
    """About 4 MB a parsed bulletin: viop-load --all over two years must not hold them all."""
    real, alive, peak = viop.parse, set(), [0]

    class Parsed(dict):
        pass

    def parse(data, day):
        p = Parsed(real(data, day))
        alive.add(id(p))
        peak[0] = max(peak[0], len(alive))
        weakref.finalize(p, alive.discard, id(p))
        return p

    monkeypatch.setattr(viop, "parse", parse)
    days = [d for d in (date(2026, 12, 1) + timedelta(days=n) for n in range(10)) if d.weekday() < 5]
    put(settings, *days, data={d: dated(D10, bulletin(D10), d) for d in days})
    out = viop.load_serving(settings, days=days, now=NOW)
    assert out["written"] == 8 and out["day"]["options"] == 141 and peak[0] <= 2


def test_stock_spot_is_read_fresh_only_and_the_first_read_wins(settings, db):
    june = date(2025, 6, 2)
    db.db.executescript("""
        INSERT INTO market_daily VALUES ('THYAO', '2026-12-10', 314.0, 51.0929, 'yahoo'), ('HALKB', '2026-12-10', 30.0, NULL, 'sqlite'),
                                        ('VAKBN', '2026-12-10', 3.0, NULL, 'yahoo'), ('BIMAS', '2025-06-02', 499.0, 39.0, 'yahoo');
    """)
    put(settings, D10, june)
    out = viop.load_serving(settings, days=[june], now=NOW)
    conn = viop.connect(settings)
    assert viop.spots_on(conn, D10)["THYAO"] == (314.0, "close") and "HALKB" not in viop.spots_on(conn, D10)   # not a row Yahoo gave
    assert "BIMAS" not in viop.spots_on(conn, june)                                         # older than ten days: maybe back-adjusted since
    assert db.rows("SELECT spot, spot_src, basis FROM viop_assets WHERE asset = 'THYAO' AND trade_date = '2026-12-10'") == [
        (314.0, "close", pytest.approx(0.02086, abs=1e-6))]
    assert db.rows("SELECT spot FROM viop_assets WHERE asset = 'VAKBN' AND trade_date = '2026-12-10'") == [(None,)]   # out of the band
    assert out["spots"]["stocks"] == 1 and out["spots"]["rejected"] == 1
    db.db.execute("UPDATE market_daily SET close = 320.0 WHERE symbol = 'THYAO'")
    viop.load_serving(settings, now=NOW + timedelta(days=1))
    assert viop.spots_on(conn, D10)["THYAO"] == (314.0, "close")                           # the first read stays
    conn.close()


def test_usd_rate_is_the_median_of_three_stocks(settings, db):
    db.db.executescript("""
        INSERT INTO market_daily VALUES ('THYAO', '2026-12-10', 314.0, 51.2, 'yahoo'), ('AKBNK', '2026-12-10', 60.0, 51.0929, 'yahoo'),
                                        ('GARAN', '2026-12-10', 120.0, 50.9, 'yahoo'), ('SISE', '2026-12-10', 40.0, 99.0, 'yahoo'),
                                        ('THYAO', '2026-12-09', 310.0, NULL, 'yahoo'), ('AKBNK', '2026-12-09', 59.0, 0, 'yahoo');
    """)
    put(settings, D09, D10)
    out = viop.load_serving(settings, now=NOW)
    conn = viop.connect(settings)
    assert viop.spots_on(conn, D10)["USDTRY"] == (51.0929, "usd_try") and "USDTRY" not in viop.spots_on(conn, D09)
    conn.close()
    assert out["spots"]["USDTRY"] == "usd_try" and out["spots"]["XU030"] is None
    assert db.rows("SELECT basis, carry FROM viop_assets WHERE asset = 'USDTRY' AND trade_date = '2026-12-10'") == [
        (pytest.approx(0.017245, abs=1e-6), pytest.approx(0.299736, abs=1e-6))]


def test_serving_ddl_and_the_tables_stay_out_of_pushes_and_snapshots():
    ddl = viop.serving_ddl()
    names = [re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", s).group(1) for s in ddl]
    assert names == ["viop_futures", "viop_options", "viop_assets"] and set(names) == set(viop.VIOP_TABLES)
    kinds = r"(\w+)\s+(VARCHAR\(\d+\)|CHAR\(\d+\)|TINYINT|SMALLINT|INT|DATETIME|DATE|DOUBLE)\s+(NOT NULL|NULL)"
    cols = {n: [c for c, *_ in re.findall(kinds, s)] for n, s in zip(names, ddl)}
    assert cols == {"viop_futures": viop.FUTURES_COLS, "viop_options": viop.OPTIONS_COLS, "viop_assets": viop.ASSET_COLS}
    assert all("KEY idx_" + n + "_date (trade_date)" in s for n, s in zip(names, ddl))       # every read is a range of the date index
    assert cloud.VIOP == set(names) and cloud.VIOP <= cloud.SKIP
    assert not cloud.VIOP & (set(cloud.PARTS) | set(snapshot.TABLES) | snapshot.PERSONAL)
    assert cloud.WARM[-1] == "/api/viop"


def test_import_and_status(settings, db, tmp_path):
    files = tmp_path / "in"
    files.mkdir()
    (files / "viop_20261210.csv").write_bytes(bulletin(D10))
    (files / "viop_20261209.csv").write_bytes(bulletin(D09))
    (files / "viop_20261208.csv").write_bytes(bulletin(D09))                                # the file of another day
    (files / "bulletin.csv").write_bytes(bulletin(D10))
    out = viop.import_files(settings, sorted(files.iterdir()), now=NOW)
    assert out["stored"] == [D09, D10] and out["held"] == [] and set(out["refused"]) == {"viop_20261208.csv", "bulletin.csv"}
    assert viop.import_files(settings, [files / "viop_20261210.csv"])["held"] == [D10]
    st = viop.status(settings)
    assert (st["held"], st["first"], st["newest"], st["unread"], st["serving"]) == (
        2, "2026-12-09", "2026-12-10", [], {"newest": None, "assets": 0, "futures": 0, "options": 0, "missing": 2})
    assert st["bytes"] == len(bulletin(D09)) + len(bulletin(D10)) and st["store"] == settings.viop_db_path and st["refused_at"] is None
    viop.load_serving(settings, now=NOW)
    st = viop.status(settings)
    assert st["serving"] == {"newest": "2026-12-10", "assets": 14, "futures": 60, "options": 141, "missing": 0}
    with viop.store_lock(settings):                                                         # one run at a time on the store
        with pytest.raises(viop.StoreBusy):
            viop.import_files(settings, [files / "viop_20261210.csv"])
    empty = replace(settings, viop_db_path=str(tmp_path / "nothing" / "viop.db"))
    assert viop.status(empty)["held"] == 0 and not Path(empty.viop_db_path).exists()
