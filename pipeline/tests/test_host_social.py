"""What X talks about (host_social): the free candidate pool, the check of Grok's list, the
fallbacks, the day's budget and the reads that are skipped. No network and no database: the
model is a stand-in and the serving database a few dicts."""
import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime

import pytest

from finsent import host_social as hs
from finsent.config import Settings
from finsent.sentiment import grok as grok_mod
from finsent.sentiment.grok import GrokAnalyzer, GrokClient, GrokError

FRI, SUN = date(2026, 12, 4), date(2026, 12, 6)


def bar(symbol, turnover, pct):
    return {"symbol": symbol, "turnover": turnover, "pct": pct}


# twenty stocks, the most traded first; two moved hard, one of them too thin to count
BARS = [bar(f"S{i:02d}", (30 - i) * 1e9, 0.5) for i in range(20)] + [
    bar("LIMIT", 2.5e8, 9.95), bar("DROP", 1.5e8, -9.9), bar("THIN", 4e7, 10.0), bar("QUIET", 9e7, 0.1)]


# --------------------------------------------------------------------------- the pool
def test_the_pool_takes_the_most_traded_the_large_moves_and_the_strong_news():
    news = {"S15": 0.7, "QUIET": -0.8, "S16": 0.3, "NOBARS": 0.9}
    got = hs.pool(BARS, news)
    by = {c["symbol"]: c for c in got}
    assert [s for s in by if "turnover" in by[s]["why"]] == [f"S{i:02d}" for i in range(12)]
    assert {s for s in by if "move" in by[s]["why"]} == {"LIMIT", "DROP"}            # THIN moved 10% on 40 mn TL: not listed
    assert {s for s in by if "news" in by[s]["why"]} == {"S15", "QUIET"}              # 0.3 is too weak; a code without bars is unknown
    assert len(got) == len(by) == 16
    # dealt out in turn: three by turnover, a mover, one with news
    assert [c["symbol"] for c in got[:10]] == ["S00", "S01", "S02", "LIMIT", "S15", "S03", "S04", "S05", "DROP", "QUIET"]
    assert by["LIMIT"]["turnover_rank"] == 21 and by["S00"]["turnover_rank"] == 1


def test_a_stock_that_qualifies_twice_is_listed_once_with_both_reasons():
    got = hs.pool([bar("KTLEV", 8.3e9, 9.95), bar("TUPRS", 8.1e9, 2.5)], {"KTLEV": 0.7})
    assert [c["symbol"] for c in got] == ["KTLEV", "TUPRS"] and got[0]["why"] == ["turnover", "move", "news"]
    assert hs.pool_reason(got[0]) == ("Son seansın en çok işlem gören 1. hissesi (8,3 milyar TL); son seansta %9,9 yükseldi; "
                                      "olumlu bulunan bir KAP bildirimi var.")
    assert hs.pool_reason(got[1]) == "Son seansın en çok işlem gören 2. hissesi (8,1 milyar TL)."


def test_while_a_session_runs_the_quotes_say_who_moved():
    live = {"S05": -8.2, "LIMIT": 0.3, "THIN": 9.0}
    got = {c["symbol"]: c for c in hs.pool(BARS, {}, live)}
    assert "move" in got["S05"]["why"] and got["S05"]["pct"] == -8.2 and got["S05"]["live"]
    assert "LIMIT" not in got and "THIN" not in got                                   # yesterday's move is not today's; thin stays out
    assert "gün içinde %8,2 geriledi" in hs.pool_reason(got["S05"])


def test_the_pool_of_an_empty_store_is_empty():
    assert hs.pool([]) == [] and hs.pool([bar("A", 0, 5.0)]) == []


def test_reasons_are_plain_turkish_without_advice():
    row = {"symbol": "X", "why": ["move", "news"], "turnover": 2e8, "turnover_rank": 40, "pct": -7.5, "score": -0.8, "live": False}
    assert hs.pool_reason(row) == "Son seansta %7,5 geriledi; olumsuz bulunan bir KAP bildirimi var."
    assert hs.pool_reason({**row, "why": ["turnover"], "turnover": 6.5e8, "turnover_rank": 9}) == "Son seansın en çok işlem gören 9. hissesi (650 milyon TL)."
    assert hs.tr_num(10.0) == "10" and hs.tr_num(9.95) == "9,9" and hs.tr_num(8.25) == "8,2" and hs.tr_num(650.4, 0) == "650"


def test_hints_group_the_pool_by_kind():
    h = hs.hints(hs.pool(BARS, {"S15": 0.7}))
    assert h["en_cok_islem_gorenler"][:2] == ["S00", "S01"] and h["en_cok_yukselenler"] == ["LIMIT %9,9"]
    assert h["en_cok_dusenler"] == ["DROP %9,9"] and h["olumlu_ya_da_olumsuz_kap_bildirimi_olanlar"] == ["S15"]
    assert "en_cok_yukselenler" not in hs.hints(hs.pool(BARS[:5]))


# --------------------------------------------------------------------------- Grok's list, checked
def stock(symbol, **kw):
    return {"symbol": symbol, "name_seen": "Uydurma A.Ş.", "volume": "high", "posts_seen": 9, "stance": "mixed",
            "reason": "Tavan  kapanışı\nkonuşuluyor.", "example_urls": ["https://x.com/someone/status/2129208384553435619"]} | kw


def test_codes_are_normalised_and_unknown_ones_dropped_and_counted():
    universe = {"THYAO", "ISCTR", "KTLEV", "ASELS"}
    rows, dropped = hs.validate([stock("$thyao"), stock("#KTLEV"), stock("AAPL"), stock("İSCTR.IS"), stock("THYAO"), stock("XU100"),
                                 stock("UYDUR"), "junk", stock("ASELS")], universe, 12)
    assert [r["symbol"] for r in rows] == ["THYAO", "KTLEV", "ISCTR", "ASELS"]       # Grok's order kept
    assert dropped == {"unknown": ["AAPL", "XU100", "UYDUR"], "repeated": 1, "no_link": 0}
    assert rows[0]["reason"] == "Tavan kapanışı konuşuluyor." and "name_seen" not in rows[0]      # the name Grok saw is never kept
    assert hs.normalize(" $garan ") == "GARAN" and hs.normalize("isctr.is") == "ISCTR" and hs.normalize(None) == ""


def test_only_x_status_links_are_kept_and_odd_values_do_not_break_a_row():
    rows, dropped = hs.validate([
        stock("A", example_urls=["https://x.com/a/status/1", "https://evil.example/x.com/a/status/2", "https://twitter.com/b/status/3",
                                 "https://x.com/c/status/4"]),
        stock("B", example_urls=["javascript:alert(1)"], posts_seen="çok", volume="huge", stance="up"),
        stock("C", example_urls=None, example_url="https://x.com/i/status/77"),
    ], {"A", "B", "C"}, 12)
    assert rows[0]["links"] == ["https://x.com/a/status/1", "https://twitter.com/b/status/3"]
    assert rows[1] == {"symbol": "B", "posts": None, "volume": None, "mood": None, "reason": "Tavan kapanışı konuşuluyor.", "links": []}
    assert rows[2]["links"] == ["https://x.com/i/status/77"] and dropped["no_link"] == 1


def test_the_list_is_cut_at_its_limit():
    rows, dropped = hs.validate([stock(f"S{i}") for i in range(20)], {f"S{i}" for i in range(20)}, 12)
    assert len(rows) == 12 and dropped["unknown"] == []
    assert hs.validate(None, {"A"}, 5) == ([], {"unknown": [], "repeated": 0, "no_link": 0})


# --------------------------------------------------------------------------- windows, budget, who is read
def test_the_window_follows_the_session():
    mon = date(2026, 12, 7)
    assert hs.window(mon, mon, True, "evening") == (mon, mon)
    assert hs.window(mon, FRI, True, "noon") == (SUN, mon)                            # yesterday's evening is this morning's talk
    assert hs.window(SUN, FRI, False, "noon") == (FRI, SUN) == hs.window(SUN, FRI, False, "evening")
    assert hs.window(SUN, date(2026, 11, 20), False, "noon") == (date(2026, 12, 2), SUN)      # a long gap: four days back at most
    assert hs.window(SUN, None, False, "noon") == (date(2026, 12, 2), SUN)
    assert hs.asked(SUN, FRI, False, "noon") == "bugün 6 Aralık 2026 Pazar; son seans 4 Aralık 2026 Cuma"
    assert hs.asked(mon, FRI, True, "noon") == "bugün 7 Aralık 2026 Pazartesi; seans sürüyor"
    assert hs.asked(mon, mon, True, "evening").endswith("son seans bugün, kapandı")


def test_a_call_is_made_only_when_its_reserve_fits_under_the_days_ceiling():
    assert hs.affordable(0.0, 0.5, 3.0) and hs.affordable(2.5, 0.5, 3.0)
    assert not hs.affordable(2.51, 0.5, 3.0) and not hs.affordable(0.0, 0.5, 0.01) and not hs.affordable(0.0, 0.0, 0.0)


def test_who_is_read_in_detail():
    rows = [{"symbol": "A", "volume": "high"}, {"symbol": "B", "volume": "low"}, {"symbol": "C", "volume": "medium"},
            {"symbol": "D", "volume": "high"}, {"symbol": "E", "volume": "medium"}]
    assert hs.to_read(rows, "x", 3, set()) == (["A", "C", "D"], [])                   # a stock X barely mentions is not paid for
    assert hs.to_read(rows, "x", 3, {"C"}) == (["A", "D"], ["C"])                     # read lately: skipped, not replaced by the next
    assert hs.to_read([{"symbol": s, "volume": None} for s in "ABCDEF"], "pool", 5, set()) == (list("ABCDE"), [])
    assert hs.to_read(rows, "x", 5, {"GARAN"}, explicit=["THYAO", "GARAN", "THYAO"]) == (["THYAO"], ["GARAN"])
    assert hs.to_read(rows, "x", 0, set()) == ([], [])


# --------------------------------------------------------------------------- the run, against a stand-in database and model
class Store:
    """The serving database as the run sees it."""

    def __init__(self):
        self.lists, self.reads, self.ledger, self.fresh, self.have = {}, [], [], set(), (None, [])

    def install(self, monkeypatch, bars=BARS, live=None, last=FRI):
        @contextmanager
        def session(_settings=None):
            yield self

        monkeypatch.setattr(hs.mysql_sink, "connect", session)
        monkeypatch.setattr(hs, "ensure_tables", lambda conn: None)
        monkeypatch.setattr(hs, "last_bars", lambda settings, today: (last, bars))
        monkeypatch.setattr(hs, "live_moves", lambda conn, today: ({b["symbol"] for b in bars}, live))
        monkeypatch.setattr(hs, "scored_news", lambda conn, a, b: {"S15": 0.7})
        monkeypatch.setattr(hs, "stored_list", lambda conn, day, slot: self.have)
        monkeypatch.setattr(hs, "spent", lambda conn, day: {"host": 0, "web": 0, "total": round(sum(u for _, u in self.ledger), 4)})
        monkeypatch.setattr(hs, "read_lately", lambda conn, symbols: self.fresh & set(symbols))
        monkeypatch.setattr(hs, "titles", lambda conn, symbols: {s: f"{s} A.Ş." for s in symbols})
        monkeypatch.setattr(hs, "record_spend", lambda cur, day, kind, usd: self.ledger.append((kind, usd or 0)))

        def store_list(conn, day, slot, rows, source, start, end, meta=None):
            self.lists[(str(day), slot)] = {"rows": rows, "source": source, "window": (start, end), "meta": meta or {}}
            if (meta or {}).get("paid"):
                self.ledger.append(("discover", meta.get("cost_usd") or 0))
            return len(rows)

        def store_read(conn, day, row):
            self.reads.append(row)
            self.ledger.append(("read", row.get("cost_usd") or 0))

        monkeypatch.setattr(hs, "store_list", store_list)
        monkeypatch.setattr(hs, "store_read", store_read)
        return self

    def cursor(self):
        return self

    def commit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Model:
    def __init__(self, stocks=None, fail=None, read_fail=(), cost=0.3, read_cost=0.2):
        self.stocks, self.fail, self.read_fail, self.cost, self.read_cost = stocks, fail, set(read_fail), cost, read_cost
        self.discoveries, self.read = [], []

    def discussed(self, start, end, asked, hints, max_stocks, max_searches):
        self.discoveries.append({"start": start, "end": end, "asked": asked, "hints": hints, "max": max_stocks, "searches": max_searches})
        if self.fail:
            raise self.fail
        return {"stocks": self.stocks, "note": "hafta sonu, az gönderi", "model": "grok-test", "posts_fetched": 60, "searches": 7, "cost_usd": self.cost}

    def social_sentiment(self, symbol, company, start, end):
        if symbol in self.read_fail:
            raise GrokError("xAI HTTP 500")
        self.read.append((symbol, company, start, end))
        return {"label": "mixed", "score": 0.1, "bullish_share": 0.5, "bearish_share": 0.3, "post_volume": "high", "summary": "özet",
                "themes": ["a"], "notable_posts": [], "citations": [], "provider": "xai", "model": "grok-test", "posts_fetched": 40,
                "cost_usd": self.read_cost}


NOW = datetime(2026, 12, 6, 12, 45)
GOOD = [stock("S03", volume="high"), stock("LIMIT", volume="high"), stock("TSLA"), stock("S00", volume="medium"),
        stock("QUIET", volume="low"), stock("S07", volume="medium"), stock("S01", volume="high"), stock("S02", volume="medium")]


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    return replace(Settings(), social_daily_usd=3.0, social_top_n=5, social_list_n=12, social_symbols="", social_discover=True)


def test_discover_stores_the_ranked_list_and_reads_nothing(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD)
    out = hs.run(settings, NOW, "noon", reads=False, grok=model)
    kept = db.lists[("2026-12-06", "noon")]
    assert out["ok"] and out["source"] == "x" and out["list"] == 7 and out["x_unknown"] == ["TSLA"] and out["x_valid"] == 7
    assert [r["symbol"] for r in kept["rows"]] == ["S03", "LIMIT", "S00", "QUIET", "S07", "S01", "S02"] and kept["source"] == "x"
    assert kept["window"] == (FRI, SUN) and kept["meta"]["cost_usd"] == 0.3 and kept["meta"]["note"] == "hafta sonu, az gönderi"
    assert model.read == [] and "reads" not in out and out["cost_usd"] == 0.3 and db.ledger == [("discover", 0.3)]
    asked = model.discoveries[0]
    assert asked["asked"] == "bugün 6 Aralık 2026 Pazar; son seans 4 Aralık 2026 Cuma" and asked["searches"] == hs.DISCOVER_SEARCHES
    assert asked["hints"]["en_cok_islem_gorenler"][0] == "S00" and asked["hints"]["en_cok_yukselenler"] == ["LIMIT %9,9"]


def test_the_evening_reads_the_first_stocks_x_talks_about_and_skips_the_fresh_ones(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD)
    db.fresh = {"LIMIT"}
    out = hs.run(settings, NOW, "evening", reads=True, grok=model)
    assert out["ok"] and out["read"] == ["S03", "S00", "S07", "S01"] and out["read_lately"] == ["LIMIT"]       # QUIET is "low": not among the five
    assert [r["symbol"] for r in db.reads] == out["read"] and db.reads[0]["as_of"] == SUN and db.reads[0]["window_start"] == date(2026, 12, 3)
    assert model.read[0][1] == "S03 A.Ş."                                                 # the title is ours, not the one Grok saw
    assert out["cost_usd"] == pytest.approx(0.3 + 4 * 0.2) and out["spent_today"] == pytest.approx(1.1)


def test_a_failed_call_falls_back_to_our_own_order_and_says_so(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(fail=GrokError("xAI HTTP 401: bad key"))
    out = hs.run(settings, NOW, "noon", reads=False, grok=model)
    kept = db.lists[("2026-12-06", "noon")]
    assert out["ok"] is False and out["error"].startswith("discovery: GrokError") and out["source"] == "pool"
    assert kept["source"] == "pool" and [r["symbol"] for r in kept["rows"][:5]] == ["S00", "S01", "S02", "LIMIT", "S15"]
    assert kept["rows"][3]["reason"] == "Son seansta %9,9 yükseldi."
    assert all(r["posts"] is None and r["mood"] is None and r["links"] == [] for r in kept["rows"]) and db.ledger == []


def test_too_few_valid_stocks_fall_back_too_and_the_call_is_still_counted(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model([stock("TSLA"), stock("S00"), stock("NVDA"), stock("S01")])
    out = hs.run(settings, NOW, "evening", reads=True, grok=model)
    assert out["ok"] and out["source"] == "pool" and "fewer than 3" in out["note"] and out["x_valid"] == 2 and out["x_unknown"] == ["TSLA", "NVDA"]
    assert db.ledger[0] == ("discover", 0.3)                                              # paid for, though it bought no list
    assert out["read"] == ["S00", "S01", "S02", "LIMIT", "S15"]                           # our own order's first five


def test_a_failed_second_try_keeps_the_list_from_x(settings, monkeypatch):
    db = Store().install(monkeypatch)
    db.have = ("x", [{"symbol": "S03", "volume": "high"}, {"symbol": "S04", "volume": "medium"}])
    model = Model(GOOD)
    out = hs.run(settings, NOW, "evening", reads=True, grok=model)
    assert model.discoveries == [] and db.lists == {} and str(out["list"]).startswith("kept") and out["read"] == ["S03", "S04"]
    failing = Model(fail=GrokError("timeout"))
    out = hs.run(settings, NOW, "evening", reads=False, force=True, grok=failing)        # asked again on purpose, and it failed
    assert failing.discoveries and db.lists == {} and out["source"] == "x" and out["ok"] is False


def test_the_days_budget_refuses_the_search_and_then_the_reads(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD)
    out = hs.run(replace(settings, social_daily_usd=0.05), NOW, "evening", reads=True, grok=model)
    assert out["ok"] and model.discoveries == [] and model.read == [] and out["cost_usd"] == 0
    assert out["source"] == "pool" and "budget is used" in out["note"] and db.lists[("2026-12-06", "evening")]["source"] == "pool"
    # room for the search and two reads, not for a third
    db2, model2 = Store().install(monkeypatch), Model(GOOD, cost=0.4, read_cost=0.25)
    out = hs.run(replace(settings, social_daily_usd=1.0), NOW, "evening", reads=True, grok=model2)
    assert out["read"] == ["S03", "LIMIT"] and "not read: S00, S07, S01" in out["note"] and out["spent_today"] == pytest.approx(0.9)
    # what the page's own searches cost counts too
    db3, model3 = Store().install(monkeypatch), Model(GOOD)
    db3.ledger.append(("web", 2.8))
    out = hs.run(settings, NOW, "noon", reads=False, grok=model3)
    assert model3.discoveries == [] and out["source"] == "pool" and out["spent_before"] == 2.8


def test_reads_that_fail_are_reported_and_two_in_a_row_stop_the_rest(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD, read_fail={"LIMIT"})
    out = hs.run(settings, NOW, "evening", reads=True, grok=model)
    assert out["ok"] is False and list(out["errors"]) == ["LIMIT"] and out["read"] == ["S03", "S00", "S07", "S01"] and "error" in out
    db, model = Store().install(monkeypatch), Model(GOOD, read_fail={"S03", "LIMIT", "S00"})
    out = hs.run(settings, NOW, "evening", reads=True, grok=model)
    assert list(out["errors"]) == ["S03", "LIMIT"] and out["read"] == [] and "one after the other" in out["note"]


def test_named_stocks_are_read_instead_of_the_lists(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD)
    out = hs.run(replace(settings, social_symbols="thyao, GARAN"), NOW, "evening", reads=True, grok=model)
    assert out["read"] == ["THYAO", "GARAN"] and out["source"] == "x"                     # the list is still X's


def test_without_a_key_or_with_discovery_off_the_list_is_our_own_and_nothing_is_paid(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD)
    out = hs.run(replace(settings, social_discover=False), NOW, "noon", reads=False, grok=model)
    assert out["ok"] and out["source"] == "pool" and model.discoveries == [] and "FINSENT_SOCIAL_DISCOVER" in out["note"]
    monkeypatch.delenv("XAI_API_KEY")
    out = hs.run(settings, NOW, "evening", reads=True, grok=model)
    assert out["ok"] and out["source"] == "pool" and model.read == [] and "XAI_API_KEY" in out["note"] and out["reads"] == 0


def test_a_dry_run_names_the_candidates_and_asks_nobody(settings, monkeypatch):
    db, model = Store().install(monkeypatch), Model(GOOD)
    out = hs.run(settings, NOW, "noon", reads=False, dry_run=True, grok=model)
    assert out["dry_run"] and out["candidates"][0] == "S00 (turnover)" and out["window"] == "2026-12-04..2026-12-06"
    assert model.discoveries == [] and db.lists == {}


def test_no_bars_no_search(settings, monkeypatch):
    db, model = Store().install(monkeypatch, bars=[], last=None), Model(GOOD)
    out = hs.run(settings, NOW, "noon", reads=False, grok=model)
    assert out["ok"] is False and "no session" in out["error"] and model.discoveries == []


def test_a_running_session_is_seen_in_the_quotes(settings, monkeypatch):
    live = {b["symbol"]: 0.2 for b in BARS} | {"S05": -8.0}
    db, model = Store().install(monkeypatch, live=live), Model(GOOD)
    monday = datetime(2026, 12, 7, 12, 45)
    out = hs.run(settings, monday, "noon", reads=False, grok=model)
    assert out["window"] == "2026-12-06..2026-12-07" and model.discoveries[0]["asked"].endswith("seans sürüyor")
    assert model.discoveries[0]["hints"]["en_cok_dusenler"] == ["S05 %8"]


def test_the_two_jobs_are_the_noon_list_and_the_evening_list_with_reads(settings, monkeypatch):
    seen = []
    monkeypatch.setattr(hs, "run", lambda s, now, slot, reads, **kw: seen.append((slot, reads)) or {"ok": True})
    assert hs.discover(settings, NOW) == {"ok": True} == hs.evening(settings, NOW)
    assert seen == [("noon", False), ("evening", True)]


# --------------------------------------------------------------------------- the model call itself
class FakeGrok(GrokClient):
    def __init__(self, payload, refuse_effort=False):
        self.payload, self.bodies, self.refuse_effort = payload, [], refuse_effort

    def post(self, path, body):
        self.bodies.append((path, json.loads(json.dumps(body))))
        if self.refuse_effort and "reasoning" in body:
            raise GrokError("xAI HTTP 400: reasoning is not supported")
        return self.payload


def answer(data, posts=30, searches=5):
    return {"output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(data), "annotations": []}]}],
            "usage": {"cost_in_usd_ticks": posts * 50_000_000,
                      "server_side_tool_usage_details": {"x_posts_fetched": posts, "x_search_calls": searches}}}


def test_the_discovery_call_is_seeded_budgeted_and_at_low_effort():
    fake = FakeGrok(answer({"stocks": [stock("KTLEV")], "note": "hafta sonu"}))
    r = GrokAnalyzer("fast", "grok-4.7", client=fake).discussed(FRI, SUN, "bugün 6 Aralık 2026 Pazar", {"en_cok_islem_gorenler": ["KTLEV"]},
                                                                max_stocks=9, max_searches=10)
    path, body = fake.bodies[0]
    assert path == "/responses" and body["reasoning"] == {"effort": "low"} and body["model"] == "grok-4.7"
    assert body["tools"] == [{"type": "x_search", "from_date": "2026-12-04", "to_date": "2026-12-06"}]
    user = body["input"][0]["content"]
    assert "toplam en çok 10 arama" in user and '"en_cok_islem_gorenler": ["KTLEV"]' in user and "2026-12-04 - 2026-12-06 (bugün 6 Aralık 2026 Pazar)" in user
    assert "En çok 9 hisse" in body["instructions"] and "{max_stocks}" not in body["instructions"] and "kişi adı yazma" in body["instructions"]
    assert body["text"]["format"]["schema"]["properties"]["stocks"]["items"]["required"][-1] == "example_urls"
    assert r["stocks"][0]["symbol"] == "KTLEV" and r["posts_fetched"] == 30 and r["searches"] == 5 and r["cost_usd"] == 0.15 and r["note"] == "hafta sonu"


def test_citation_markup_is_taken_out_of_every_text_of_a_search_answer():
    tag = '<grok type="render_inline_citation" citation_id="19" />'
    data = {"label": "mixed", "score": 0.3, "bullish_share": 0.5, "bearish_share": 0.3, "post_volume": "high",
            "summary": f"Tavan kapanış konuşuluyor. {tag} {tag} En çok proje haberi gündemde. {tag}",
            "themes": [f"Tavan {tag}", "Proje"], "notable_posts": [{"text": f"Hedef 16 TL deniyor.{tag}", "url": "https://x.com/a/status/1", "stance": "bullish"}]}
    r = GrokAnalyzer("fast", "grok-4.7", client=FakeGrok(answer(data))).social_sentiment("KTLEV", None, FRI, SUN)
    assert r["summary"] == "Tavan kapanış konuşuluyor. En çok proje haberi gündemde."
    assert r["themes"] == ["Tavan", "Proje"] and r["notable_posts"][0]["text"] == "Hedef 16 TL deniyor."
    assert grok_mod.strip_markup({"a": [1, None, "x < y"], "b": "2 <3"}) == {"a": [1, None, "x < y"], "b": "2 <3"}     # other text is left alone


def test_the_read_names_its_search_budget_and_takes_its_effort_from_the_environment(monkeypatch):
    data = {"label": "neutral", "score": 0, "bullish_share": 0, "bearish_share": 0, "post_volume": "none", "summary": "yok", "themes": [], "notable_posts": []}
    fake = FakeGrok(answer(data))
    g = GrokAnalyzer("fast", "grok-4.7", client=fake)
    monkeypatch.delenv("FINSENT_SOCIAL_EFFORT", raising=False)
    g.social_sentiment("ASELS", "ASELSAN", FRI, SUN)
    body = fake.bodies[-1][1]
    assert f"toplam en çok {grok_mod.SOCIAL_SEARCHES} arama" in body["input"][0]["content"]
    assert body.get("reasoning", {}).get("effort") == (grok_mod.SOCIAL_EFFORT if grok_mod.SOCIAL_EFFORT in ("low", "medium", "high") else None)
    monkeypatch.setenv("FINSENT_SOCIAL_EFFORT", "default")
    g.social_sentiment("ASELS", "ASELSAN", FRI, SUN)
    assert "reasoning" not in fake.bodies[-1][1]
    monkeypatch.setenv("FINSENT_SOCIAL_EFFORT", "low")
    g.social_sentiment("ASELS", "ASELSAN", FRI, SUN, max_searches=0)
    assert fake.bodies[-1][1]["reasoning"] == {"effort": "low"} and "Arama bütçen" not in fake.bodies[-1][1]["input"][0]["content"]


def test_a_model_that_takes_no_effort_setting_is_asked_again_without_it():
    fake = FakeGrok(answer({"stocks": [], "note": ""}), refuse_effort=True)
    r = GrokAnalyzer("fast", "grok-4.7", client=fake).discussed(FRI, SUN, "bugün", None)
    assert len(fake.bodies) == 2 and "reasoning" in fake.bodies[0][1] and "reasoning" not in fake.bodies[1][1] and r["stocks"] == []
