"""The lake as a folder (FINSENT_LAKE_DIR): the same answers an object store gives."""
from dataclasses import replace

import pandas as pd
import pytest
from moto import mock_aws

from finsent.config import Settings
from finsent.storage import TMP_SUFFIX, Lake


@pytest.fixture
def lake(tmp_path):
    return Lake(replace(Settings(), lake_dir=str(tmp_path / "lake")))


def fill(lake):
    lake.ensure_bucket()
    for key in ("raw/kap/published_date=2026-12-04/now__20261204T101500.jsonl",
                "raw/kap/published_date=2026-12-04/now__20261204T103000.jsonl",
                "raw/kap/published_date=2026-12-04/eve__20261204T191000.jsonl",
                "raw/kap/published_date=2026-12-03/eve__20261203T191000.jsonl",
                "raw/kapital/x.jsonl", "state/kap_dedup_index.json"):
        lake.put_bytes(key, b"{}", "application/json")


def test_a_prefix_is_matched_as_a_string_not_as_a_folder(lake):
    fill(lake)
    day = "raw/kap/published_date=2026-12-04/"
    assert lake.list_keys(day) == sorted(day + n for n in ("now__20261204T101500.jsonl", "now__20261204T103000.jsonl", "eve__20261204T191000.jsonl"))
    # a run's files are found by the start of its id, with no slash at the end
    assert lake.list_keys(day + "now__20261204T1015") == [day + "now__20261204T101500.jsonl"]
    assert lake.list_keys(day + "now__") == [day + "now__20261204T101500.jsonl", day + "now__20261204T103000.jsonl"]
    # "raw/kap" also starts "raw/kapital": that is what S3 answers
    assert len(lake.list_keys("raw/kap")) == 5 and len(lake.list_keys("raw/kap/")) == 4
    assert len(lake.list_keys("")) == 6
    assert lake.list_keys("nothing/here") == [] and lake.list_keys("raw/kap/published_date=2030") == []


@mock_aws
def test_the_folder_lists_what_an_object_store_lists(lake, monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("FINSENT_LAKE_DIR", raising=False)
    s3 = Lake(Settings())
    assert s3.root is None
    for one in (lake, s3):
        fill(one)
    for prefix in ("", "raw/", "raw/kap", "raw/kap/", "raw/kap/published_date=2026-12-04/now__", "state/kap", "zzz"):
        assert lake.list_keys(prefix) == s3.list_keys(prefix), prefix
    for one in (lake, s3):
        assert one.delete_keys(["raw/kapital/x.jsonl", "state/kap_dedup_index.json", "never/there.json"]) == 3
    assert lake.list_keys("") == s3.list_keys("") and len(lake.list_keys("")) == 4


def test_what_is_written_is_read_back_and_a_missing_key_is_none(lake):
    lake.ensure_bucket()
    assert lake.get_bytes("state/none.json") is None and lake.get_json("state/none.json", default={"a": 1}) == {"a": 1}
    assert lake.read_parquet("raw/market/trade_date=2026-12-04/market.parquet").empty
    assert lake.put_json("state/x.json", {"ş": "ğ"}).startswith("file://")
    assert lake.get_json("state/x.json") == {"ş": "ğ"}
    df = pd.DataFrame({"symbol": ["THYAO", "GARAN"], "close": [317.25, 140.1]})
    lake.put_parquet("curated/p/a.parquet", df)
    lake.put_parquet("curated/p/b.parquet", df)
    assert len(lake.read_parquet_prefix("curated/p/")) == 4
    lake.put_jsonl("raw/kap/d/r1.jsonl", [{"a": 1}, {"a": 2}])
    assert lake.read_jsonl_prefix("raw/kap/d/r") == [{"a": 1}, {"a": 2}]
    lake.put_json("state/x.json", {"v": 2})                    # written over, whole
    assert lake.get_json("state/x.json") == {"v": 2}
    assert not [p for p in lake.root.rglob("*") if p.name.endswith(TMP_SUFFIX)]


def test_a_file_still_being_written_is_not_a_key(lake):
    fill(lake)
    (lake.root / "state" / f"half.json.1.2{TMP_SUFFIX}").write_bytes(b"{")
    assert lake.list_keys("state/") == ["state/kap_dedup_index.json"]


def test_deleting_removes_keys_and_the_folders_left_empty(lake):
    fill(lake)
    lake.delete_keys(lake.list_keys("raw/kap/"))
    assert lake.list_keys("raw/") == ["raw/kapital/x.jsonl"]
    assert not (lake.root / "raw" / "kap").exists() and lake.root.exists()
    lake.delete_keys(["raw/kapital/x.jsonl", "state/kap_dedup_index.json"])
    assert lake.list_keys("") == [] and lake.root.is_dir()


def test_a_key_cannot_leave_the_folder(lake):
    lake.ensure_bucket()
    for key in ("../outside.json", "raw/../../outside.json", "", "raw/"):
        with pytest.raises(ValueError):
            lake.put_bytes(key, b"x", "text/plain")
    assert not (lake.root.parent / "outside.json").exists()


def test_without_the_setting_the_lake_is_an_object_store(monkeypatch):
    monkeypatch.delenv("FINSENT_LAKE_DIR", raising=False)
    assert Settings().lake_dir is None
    monkeypatch.setenv("FINSENT_LAKE_DIR", "/somewhere")
    assert Settings().lake_dir == "/somewhere"
    # a client handed in (the tests' in-memory store) wins over the folder
    assert Lake(Settings(), client=object()).root is None
