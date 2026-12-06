"""kap-now (finsent.host.kap_now): the look at KAP that runs every few minutes on every day of the
week. What it writes and what it leaves alone, what it repairs, which days it asks, how it stops
when KAP says so; and the comment a model writes under a disclosure (sentiment.comment). The
host, its lake and the stand-in serving database are test_host's (no network)."""
import json
from datetime import date, datetime, timedelta
from unittest import mock

import pytest

from finsent import cloud, host, jobs, mysql_sink
from finsent.kap_live import KapRateLimited
from finsent.sentiment import comment
from finsent.sentiment.grok import GrokAnalyzer
from finsent.sentiment.llm import SENTIMENT_SYSTEM, disclosure_prompt
from finsent.sentiment.schema import SentimentResult
from finsent.storage import Lake

from .test_host import D1, D2, D3, NOW, world  # noqa: F401 - the fixture
from .test_kap_live_grok_market import FakeGrok


# --------------------------------------------------------------------------- which days
def test_today_and_whatever_had_not_ended_at_the_last_look():
    at = lambda text: datetime.fromisoformat(text)                              # noqa: E731
    sat = date(2026, 12, 5)
    assert host.kap_days(at("2026-12-05T13:00"), at("2026-12-05T12:45")) == [sat]                    # a Saturday like any day
    # the first look after midnight asks the day that has just ended once more: its last minutes came after the look before
    assert host.kap_days(at("2026-12-06T00:10"), at("2026-12-05T23:45")) == [sat, date(2026, 12, 6)]
    assert host.kap_days(at("2026-12-06T01:10"), at("2026-12-06T00:10")) == [date(2026, 12, 6)]      # and the next one does not
    # a look in the first minutes of a day did not see the day before whole (this host's clock runs two minutes fast)
    assert host.kap_days(at("2026-12-06T01:10"), at("2026-12-06T00:02")) == [sat, date(2026, 12, 6)]
    assert host.kap_days(at("2026-12-06T09:00"), None) == [sat, date(2026, 12, 6)]                   # a new host
    # a host that was off for a week: two days back, no further (the evening pass fills sessions as one window)
    assert host.kap_days(at("2026-12-06T09:00"), at("2026-11-29T09:00")) == [date(2026, 12, 4), sat, date(2026, 12, 6)]
    assert host.kap_days(at("2026-12-06T09:00"), at("2026-12-07T09:00")) == [date(2026, 12, 6)]      # a look "tomorrow" (a clock set back): today


def test_kap_now_asks_on_a_weekend_and_in_the_night(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    asked = []
    real = jobs.ingest_disclosures
    with mock.patch.object(jobs, "ingest_disclosures", side_effect=lambda s, a, b, rid, **kw: asked.append((str(a), str(b), kw)) or real(s, a, b, rid, **kw)):
        out = host.kap_now(settings, now=datetime(2025, 11, 22, 3, 10))                       # Saturday, ten past three at night
    # asked, not skipped as "not a trading day"; a new host asks the day before too, and Friday's rows arrive
    assert (out["ok"], out["day"], out["from"]) == (True, "2025-11-22", "2025-11-21") and out["new"] == out["loaded"] > 0 and "skipped" not in out
    assert asked == [("2025-11-21", "2025-11-22", {"index": "days", "texts_from": date(2025, 11, 21)})]
    with mock.patch.object(jobs, "ingest_disclosures", side_effect=lambda s, a, b, rid, **kw: asked.append((str(a), str(b))) or real(s, a, b, rid, **kw)):
        later = host.kap_now(settings, now=datetime(2025, 11, 22, 4, 10))
    assert asked[-1] == ("2025-11-22", "2025-11-22")                                           # the look an hour later: today alone
    assert later == {"ok": True, "day": "2025-11-22", "new": 0, "fetched": 0}                  # nothing on the sample's Saturday


# --------------------------------------------------------------------------- what it writes
def test_kap_now_writes_its_new_rows_only_and_leaves_no_version(world, monkeypatch):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    lake = Lake(settings)
    index = lake.get_bytes("state/kap_dedup_index.json")
    out = host.kap_now(settings, D2, now=NOW)
    assert out["new"] > 0 and out["scored"] == out["new"] == out["loaded"] and out["provider"] == "lexicon"
    assert db.rows("SELECT COUNT(*) FROM disclosures WHERE published_at >= '2025-11-19'") == [(out["new"],)]
    assert db.rows("SELECT COUNT(*) FROM disclosure_sentiment") == [(out["new"],)] and db.rows("SELECT COUNT(*) FROM event_returns") == [(out["new"],)]
    # no data version: the pages read new rows from /api/kap-live. That one is owed is noted for the next job that leaves one
    assert "data_version" not in out and cloud.setting(db, cloud.VERSION_KEY) is None
    assert host.waiting(lake) == ["kap-now"]
    # the notice text stays in the lake; the serving database gets the link, the subject and summary, the class
    in_lake = [r for r in lake.read_jsonl_prefix(f"raw/kap/published_date={D2}/") if r["body"]]
    assert in_lake and db.rows("SELECT COUNT(*) FROM disclosures WHERE published_at >= '2025-11-19' AND body IS NOT NULL") == [(0,)]
    assert db.rows("SELECT COUNT(*) FROM disclosures WHERE published_at >= '2025-11-19' AND url <> '' AND subject <> '' AND disclosure_class <> ''") == [(out["new"],)]
    # the big dedup file was neither read nor written
    assert lake.get_bytes("state/kap_dedup_index.json") == index

    # a second day's arrival writes that day's rows, not the first day's again
    written = []
    real = mysql_sink.upsert
    monkeypatch.setattr(mysql_sink, "upsert", lambda conn, table, df, cols, **kw: written.append((table, len(df))) or real(conn, table, df, cols, **kw))
    nxt = host.kap_now(settings, D3, now=NOW)
    assert nxt["new"] > 0 and dict(written)["disclosures"] == nxt["new"] == dict(written)["disclosure_sentiment"] == dict(written)["event_returns"]
    # the same day again: all of it is known, nothing is scored, nothing is written
    written.clear()
    with mock.patch.object(jobs, "score_frame", side_effect=AssertionError("nothing is new: nothing to score")):
        again = host.kap_now(settings, D3, now=NOW)
    assert again == {"ok": True, "day": str(D3), "new": 0, "fetched": again["fetched"]} and written == []
    # the evening's pass knows what the looks took (from the day's files) and scores none of it again
    with mock.patch.object(jobs, "score_sentiment", side_effect=AssertionError("known from the day's files")):
        eve = host.kap_day(settings, D3, now=NOW, fill_days=0)
    assert eve["kap"]["new"] == 0
    # and the version it leaves pays what the looks owed
    host.mark_now(settings, lake)
    assert host.waiting(lake) == []


# --------------------------------------------------------------------------- what it repairs
def test_rows_a_dead_run_left_unscored_are_scored_by_the_next_look(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    left = jobs.ingest_disclosures(settings, D2, D2, "now__20251119T101500", index="days")       # fetched; the run was ended before scoring
    assert left["new"] > 0 and db.rows("SELECT COUNT(*) FROM disclosures WHERE published_at >= '2025-11-19'") == [(0,)]
    out = host.kap_now(settings, D2, now=NOW)
    assert out["new"] == 0 and out["scored"] == out["scored_late"] == out["loaded"] == left["new"]
    assert db.rows("SELECT COUNT(*) FROM disclosure_sentiment") == [(left["new"],)]
    assert "scored" not in host.kap_now(settings, D2, now=NOW)                                   # once


def test_a_model_that_did_not_answer_is_asked_again_three_times_in_all(world, monkeypatch):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    monkeypatch.setattr(host, "llm_wanted", lambda s: True)        # a model is configured, yet the rows come back from the lexicon
    first = host.kap_now(settings, D2, now=NOW)
    assert first["ok"] is False and first["lexicon_fallbacks"] == first["new"] > 0 and first["loaded"] == first["new"]      # loaded all the same
    second = host.kap_now(settings, D2, now=NOW + timedelta(minutes=15))
    assert second["new"] == 0 and second["scored_late"] == first["new"] and second["ok"] is False
    third = host.kap_now(settings, D2, now=NOW + timedelta(minutes=30))
    assert third["scored_late"] == first["new"]
    assert "scored" not in host.kap_now(settings, D2, now=NOW + timedelta(minutes=45))            # three tries: left to `python -m finsent.rescore`
    monkeypatch.setattr(host, "llm_wanted", lambda s: False)                                      # no model wanted: nothing to report, nothing owed
    out = host.kap_now(settings, D3, now=NOW)
    assert out["ok"] and "lexicon_fallbacks" not in out


def test_rows_scored_while_the_database_was_away_are_written_by_the_next_look(world, monkeypatch):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    real = mysql_sink.connect

    def away(_settings):
        raise ConnectionError("the serving database did not answer")

    monkeypatch.setattr(mysql_sink, "connect", away)
    with pytest.raises(ConnectionError):
        host.kap_now(settings, D2, now=NOW)
    owed = Lake(settings).get_json(host.KAP_STATE_KEY)["unloaded"]
    assert owed and db.rows("SELECT COUNT(*) FROM disclosures WHERE published_at >= '2025-11-19'") == [(0,)]
    monkeypatch.setattr(mysql_sink, "connect", real)
    with mock.patch.object(jobs, "score_frame", side_effect=AssertionError("scored already: not paid for twice")):
        out = host.kap_now(settings, D2, now=NOW + timedelta(minutes=15))
    assert out["new"] == 0 and out["loaded"] == len(owed)
    assert db.rows("SELECT COUNT(*) FROM disclosure_sentiment") == [(len(owed),)]
    assert "unloaded" not in Lake(settings).get_json(host.KAP_STATE_KEY)


# --------------------------------------------------------------------------- when KAP says to slow down
def test_kap_now_stops_and_pauses_when_kap_says_too_many_requests(world):
    settings, db, n = world
    host.bootstrap(settings, now=NOW)
    asked = []

    def limited(*a, **kw):
        asked.append(1)
        raise KapRateLimited("KAP rate limit persists for the list")

    with mock.patch.object(jobs, "ingest_disclosures", side_effect=limited):
        out = host.kap_now(settings, D2, now=NOW)
        assert out["ok"] is False and "rate limit" in out["stopped"] and "new" not in out
        # the next looks ask nothing for an hour
        soon = host.kap_now(settings, D2, now=NOW + timedelta(minutes=15))
        assert soon == {"ok": True, "day": str(D2), "skipped": "KAP asked for a pause: no look before 20:10"} and asked == [1]
    out = host.kap_now(settings, D2, now=NOW + timedelta(minutes=61))                            # then as before
    assert out["ok"] and out["new"] > 0

    # the list was read, a text request was refused: the rows are in (scored from the list), and the pause is the same
    real = jobs.ingest_disclosures
    with mock.patch.object(jobs, "ingest_disclosures", side_effect=lambda *a, **kw: real(*a, **kw) | {"rate_limited": True}):
        out = host.kap_now(settings, D3, now=NOW + timedelta(hours=2))
    assert out["ok"] is False and out["loaded"] == out["new"] > 0 and "notice texts" in out["stopped"]
    assert "pause" in host.kap_now(settings, D3, now=NOW + timedelta(hours=2, minutes=15))["skipped"]
    assert host.kap_now(settings, D3, now=NOW + timedelta(hours=2, minutes=15), force=True)["new"] == 0       # asked by hand: looked at


# --------------------------------------------------------------------------- the model's comment
NOTICE = "İhale Sonucu. Şirketimiz ihaleyi kazanmıştır. Sözleşme bedeli 12.152.423,50 TL'dir."


def test_the_breaks_that_matter_are_seen_in_the_comment_itself():
    ok = "Şirket, 12,15 milyon TL'lik ihaleyi kazandı. Bu iş önümüzdeki dönem gelirine katkı yapabilir."
    assert comment.flaws(ok, NOTICE) == [] and comment.flaws("", NOTICE) == [] and comment.flaws(None, None) == []
    one = lambda text, source=NOTICE, company=None: len(comment.flaws(text, source, company))      # noqa: E731
    assert one(ok + " Tutar şirketin ölçeğine göre anlamlı.") == 1 and one(ok + " Bu tutar yıllık cirosuna yakın.") == 1
    assert one(ok + " Tutar yıllık cirosuna yakın.", NOTICE + " Bu tutar 2025 ciromuzun %40'ıdır.") == 0      # the notice says so itself
    assert one("Şirket 20 Ağustos 2026 vadeli kira sertifikasını geri aldı.") == 1
    assert one("Şirket 2027 vadeli tahvilini geri aldı.", "2027 VADELİ tahvil geri alınmıştır.") == 0          # folded the Turkish way
    assert one("Bu işin gelire orta vadede katkı yapması beklenir.") == 0                                      # a term, not a maturity
    assert one(ok + " Yatırımcı için alım fırsatı olabilir.") == 1 and one(ok + " Hedef fiyat yükselebilir.") == 1
    assert one("Rutin bir duyurudur, nötr kabul edilir.") == 1
    assert one(" ".join(["kelime"] * 46)) == 1 and one(" ".join(["kelime"] * 45)) == 0
    agency = "SAHA KURUMSAL YÖNETİM VE KREDİ DERECELENDİRME HİZMETLERİ A.Ş."
    assert one("Şirket kendi kurumsal yönetim derecelendirme notunu bildirdi.", "Not Bildirimleri", agency) == 1
    assert one("Şirket kendi kurumsal yönetim derecelendirme notunu bildirdi.", "Not Bildirimleri", "HEKTAŞ TİCARET T.A.Ş.") == 0
    assert one("Bildirim kendi notu değil, müşterisi için rutin bir duyurudur.", "Not", agency) == 0
    assert comment.fold("İHRAÇ TAVANI") == "ihraç tavanı"
    assert "- " in comment.retry_note(["a", "b"]) and comment.retry_note(["a"]).count("\n- ") == 1


def reading(rationale: str, **more) -> dict:
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
        {"label": "positive", "score": 0.4, "confidence": 0.8, "event_type": "new_business", "key_points": ["ihale"], "rationale": rationale} | more,
        ensure_ascii=False)}}], "usage": {"cost_in_usd_ticks": 12_000_000}}


class Answers(FakeGrok):
    """One prepared answer after another."""

    def __init__(self, *answers):
        super().__init__(None)
        self.answers = list(answers)

    def post(self, path, body):
        self.bodies.append((path, body))
        return self.answers.pop(0)


def test_a_comment_that_breaks_a_rule_is_asked_for_once_more():
    good = "Şirket, 12,15 milyon TL'lik ihaleyi kazandı. Bu iş gelirine katkı yapabilir."
    bad = good + " Tutar şirketin ölçeğine göre anlamlı."
    fake = Answers(reading(bad), reading(good))
    grok = GrokAnalyzer("grok-fast", client=fake)
    r = grok.analyze(NOTICE, symbol="KPEKS", subject="İhale Süreci / Sonucu", company="KAPLAMİN AMBALAJ A.Ş.")
    assert r.rationale == good and grok.calls == 2 and grok.asked_again == 1 and grok.cost_ticks == 24_000_000
    first, second = (body for _, body in fake.bodies)
    assert first["temperature"] == 0 and second["temperature"] == 0                    # the same notice gets the same label tomorrow
    assert first["messages"][0]["content"] == SENTIMENT_SYSTEM
    assert first["messages"][1]["content"].startswith("Hisse: KPEKS (KAPLAMİN AMBALAJ A.Ş.)\nBildirim konusu: İhale Süreci / Sonucu\nBildirim metni:")
    assert "ölçeğiyle karşılaştırma" in second["messages"][1]["content"] and "ölçeğiyle" not in first["messages"][1]["content"]
    # a second answer that is no better is not taken, and there is no third call
    fake = Answers(reading(bad), reading(bad + " Hedef fiyat yükselir."))
    grok = GrokAnalyzer("grok-fast", client=fake)
    assert grok.analyze(NOTICE).rationale == bad and grok.calls == 2
    # a clean comment costs one call
    fake = Answers(reading(good))
    assert GrokAnalyzer("grok-fast", client=fake).analyze(NOTICE).rationale == good and len(fake.bodies) == 1


def test_the_label_follows_the_score():
    fake = Answers(reading("Şirket payını geri aldı.", label="neutral", score=0.25), reading("Rutin duyuru.", label="positive", score=0.1),
                   reading("Dava açıldı.", label="neutral", score=-0.15))
    grok = GrokAnalyzer("grok-fast", client=fake)
    assert [grok.analyze("x").label for _ in range(3)] == ["positive", "neutral", "negative"]
    assert SentimentResult(label="negative", score=3, confidence=2).settle().model_dump(include={"label", "score", "confidence"}) == {"label": "positive", "score": 1.0, "confidence": 1.0}


def test_the_prompt_names_the_filer_and_the_rules_of_the_comment():
    assert disclosure_prompt("metin", "JCRAV", "Kredi Derecelendirmesi", "JCR AVRASYA DERECELENDİRME A.Ş.").splitlines()[0] == "Hisse: JCRAV (JCR AVRASYA DERECELENDİRME A.Ş.)"
    assert disclosure_prompt("metin") == "Bildirim metni:\nmetin"
    for rule in ("Bildirimi yapan şirket her zaman haberin konusu değildir", "En çok iki cümle, toplam 40 kelimeyi geçmez",
                 "alım satım önerisi", "label skorla tutarlı olur"):
        assert rule in SENTIMENT_SYSTEM, rule
