"""End-to-end lake steps against an in-memory S3 (moto)."""
from dataclasses import replace
from datetime import date
from unittest import mock

import pytest
from moto import mock_aws

from finsent import jobs
from finsent.config import Settings
from finsent.storage import Lake

from .conftest import make_market


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    return Settings()


@mock_aws
def test_ingest_score_detect_roundtrip(settings):
    mk = make_market(symbols=tuple(f"S{i:02d}" for i in range(5)), start="2024-10-01", days=150)
    start, end = date(2025, 1, 6), date(2025, 2, 28)
    settings = replace(settings, dq_min_symbols_per_day=3)
    with mock.patch("finsent.market.extract_market",
                    side_effect=lambda s, a, b, symbols=None: mk[(mk.trade_date >= a) & (mk.trade_date <= b)]), \
         mock.patch("finsent.quality.BIST_HOLIDAYS", set()):
        m = jobs.ingest_market(settings, start, end, "r1")
        k = jobs.ingest_disclosures(settings, start, end, "r1")
        k2 = jobs.ingest_disclosures(settings, start, end, "r2")   # rerun: all deduped
        sres = jobs.score_sentiment(settings, start, end, "r1")
        p = jobs.detect_patterns(settings, start, end, "r1")

    assert m["dq_status"] in ("pass", "warn") and m["partitions"] > 30
    assert k["new"] > 0 and k2["new"] == 0
    assert sres["scored"] == k["new"] and sres["provider"] == "lexicon"
    assert p["patterns"] > 0
    lake = Lake(settings)
    assert lake.get_json("state/kap_dedup_index.json")["ids"]
    assert lake.list_keys("quality/market/")
    # every sentiment partition must carry the same schema, even days with no key points
    import io
    import pyarrow.parquet as pq
    for key in lake.list_keys("curated/sentiment/"):
        schema = pq.read_schema(io.BytesIO(lake.get_bytes(key)))
        assert str(schema.field("key_points").type) == "list<element: string>", key
    for key in lake.list_keys("raw/market/")[:3]:
        assert pq.read_schema(io.BytesIO(lake.get_bytes(key))).equals(jobs.MARKET_SCHEMA), key


@mock_aws
def test_market_schema_pinned_when_column_all_null(settings):
    mk = make_market(symbols=tuple(f"S{i}" for i in range(3)), start="2025-01-06", days=30)
    mk["market_cap_try"] = None  # e.g. Yahoo has no market cap
    settings = replace(settings, dq_min_symbols_per_day=1)
    with mock.patch("finsent.market.extract_market", return_value=mk), \
         mock.patch("finsent.quality.BIST_HOLIDAYS", set()):
        jobs.ingest_market(settings, date(2025, 1, 6), date(2025, 2, 14), "nulls")
    import io
    import pyarrow.parquet as pq
    lake = Lake(settings)
    key = lake.list_keys("raw/market/")[0]
    assert str(pq.read_schema(io.BytesIO(lake.get_bytes(key))).field("market_cap_try").type) == "double"


@mock_aws
def test_market_dq_failure_blocks_write(settings):
    mk = make_market(symbols=("A", "B"), start="2025-01-06", days=40)
    mk = mk[~((mk.symbol == "A") & (mk.index % 3 == 0))]
    start, end = date(2025, 1, 6), date(2025, 2, 28)
    settings = replace(settings, dq_min_symbols_per_day=1)
    with mock.patch("finsent.market.extract_market", return_value=mk), \
         mock.patch("finsent.quality.BIST_HOLIDAYS", set()):
        with pytest.raises(jobs.DataQualityError):
            jobs.ingest_market(settings, start, end, "bad")
    assert not Lake(settings).list_keys("raw/market/")


@mock_aws
def test_rebuild_lake_from_serving_db(settings):
    """rebuild-lake rewrites raw KAP, curated sentiment and the dedup index from MySQL rows."""
    import pandas as pd

    from finsent import kap, lake_rebuild

    disc = pd.DataFrame([{c: None for c in kap.DISCLOSURE_COLUMNS} | {
        "disclosure_id": f"d{i}", "disclosure_index": i, "symbol": "THYAO", "subject": "Özel Durum Açıklaması",
        "published_at": pd.Timestamp(2025, 1, 6 + i, 10), "source": "kap", "content_hash": f"h{i}"} for i in range(3)])
    sent = pd.DataFrame([{"disclosure_id": f"d{i}", "label": "positive", "score": 0.5, "confidence": 0.9,
                          "event_type": "other", "key_points": '["a"]' if i else None, "rationale": "r",
                          "provider": "xai", "model": "grok", "published_date": date(2025, 1, 6 + i)} for i in range(3)])

    def fake_query(_s, sql, _args):
        if "FROM disclosure_sentiment" in sql:
            return sent
        if sql.startswith("SELECT disclosure_id, content_hash"):
            return disc[["disclosure_id", "content_hash"]]
        return disc

    with mock.patch.object(lake_rebuild, "_query", side_effect=fake_query):
        out = lake_rebuild.rebuild(settings, date(2025, 1, 1), date(2025, 1, 31), parts=("kap", "index"))
    assert out == {"disclosures": 3, "sentiment_rows": 3, "dedup_index_ids": 3}
    lake = Lake(settings)
    assert len(jobs._read_raw_disclosures(lake, date(2025, 1, 6), date(2025, 1, 8))) == 3
    assert lake.get_json("state/kap_dedup_index.json")["hashes"]["h2"] == "d2"
    assert len(lake.list_keys("curated/sentiment/")) == 3


@mock_aws
def test_live_kap_loads_only_when_something_is_new(settings):
    """The intraday feed: the first run of a day scores and loads the new disclosures (those alone), a repeat does nothing."""
    from contextlib import contextmanager

    day = date(2025, 2, 3)
    loads = []

    @contextmanager
    def fake_db(_settings):
        yield object()

    def fake_write(conn, frames, body=True):
        loads.append((len(frames["disclosures"]), len(frames["sentiment"]), len(frames["event_returns"])))
        return {"disclosures": len(frames["disclosures"])}

    mk = make_market(symbols=("THYAO", "GARAN"), start="2024-10-01", days=150)
    with mock.patch("finsent.mysql_sink.connect", fake_db), mock.patch("finsent.jobs._write_disclosures", side_effect=fake_write), \
         mock.patch("finsent.market.extract_market", side_effect=lambda s, a, b, symbols=None: mk[(mk.trade_date >= a) & (mk.trade_date <= b)]):
        first = jobs.live_kap(settings, day, "live1")
        again = jobs.live_kap(settings, day, "live2")
    assert first["new"] > 0 and first["scored"] == first["new"] == first["loaded"]
    assert again == {"new": 0, "fetched": first["fetched"]}
    assert loads == [(first["new"],) * 3]            # the serving DB is only touched when there is something to load, and with the new rows only


@mock_aws
def test_the_days_own_files_say_what_is_known(settings):
    """A look that compares with the day's raw files alone never touches the big index; a pass
    that reads the big index learns from those files what such a look took."""
    day = date(2025, 2, 3)
    lake = Lake(settings)
    quick = jobs.ingest_disclosures(settings, day, day, "now1", index="days")
    assert quick["new"] > 0 and lake.get_json("state/kap_dedup_index.json", default=None) is None
    assert jobs.ingest_disclosures(settings, day, day, "now2", index="days")["new"] == 0          # known from now1's file
    full = jobs.ingest_disclosures(settings, day, day, "eve1")                                    # the evening's pass: nothing is new to it either
    assert full["new"] == 0 and len(lake.get_json("state/kap_dedup_index.json")["ids"]) == quick["new"]     # and the index has learned the rows
    stamp = lake.get_bytes("state/kap_dedup_index.json")
    with mock.patch.object(Lake, "put_json", side_effect=lambda self, key, obj: (_ for _ in ()).throw(AssertionError(key)) if key.startswith("state/") else None,
                           autospec=True):
        assert jobs.ingest_disclosures(settings, day, day, "eve2")["new"] == 0                    # nothing learned: the 27 MB file is not written again
    assert lake.get_bytes("state/kap_dedup_index.json") == stamp
    # fetched, never scored: owed a reading; scored: not owed
    owed = jobs.unscored_disclosures(lake, day, day)
    assert len(owed) == quick["new"]
    jobs.score_frame(settings, lake, owed, "now3")
    assert jobs.unscored_disclosures(lake, day, day).empty
    # only the lexicon scored them: owed a model's reading while a model is configured, three tries in all
    assert len(jobs.unscored_disclosures(lake, day, day, llm=True)) == quick["new"]
    jobs.score_frame(settings, lake, owed, "now4")
    assert len(jobs.unscored_disclosures(lake, day, day, llm=True)) == quick["new"]
    jobs.score_frame(settings, lake, owed, "now5")
    assert jobs.unscored_disclosures(lake, day, day, llm=True).empty
