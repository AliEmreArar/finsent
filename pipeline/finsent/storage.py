"""S3 data-lake helpers (works against AWS S3 or any S3-compatible store (SeaweedFS locally) via AWS_ENDPOINT_URL).

Without an object store (a small always-on host): ``FINSENT_LAKE_DIR`` names a folder, and the
lake is that folder, a key being a path under it. Only the primitives differ (``ensure_bucket``,
``put_bytes``, ``get_bytes``, ``list_keys``, ``delete_keys``); the typed helpers and every caller
are the same. ``list_keys`` keeps S3's meaning there too: a prefix is matched as a string, not as
a directory (callers ask for ``.../published_date=D/<run_id>`` without a trailing slash).

Lake layout::

    raw/market/trade_date=YYYY-MM-DD/market.parquet       one object per day (idempotent overwrite)
    raw/kap/published_date=YYYY-MM-DD/<run_id>.jsonl      only *new* disclosures (post-dedup)
    curated/sentiment/published_date=YYYY-MM-DD/<run_id>.parquet
    curated/patterns/trade_date=YYYY-MM-DD/patterns.parquet
    quality/<dataset>/run_date=YYYY-MM-DD/<run_id>.json   data-quality reports
    state/kap_dedup_index.json                            content-hash -> disclosure_id
"""
from __future__ import annotations

import io
import json
import logging
import os
import threading
from pathlib import Path

import pandas as pd

from .config import Settings

log = logging.getLogger(__name__)


TMP_SUFFIX = ".part"              # a file being written in the folder form: never listed, never read


class Lake:
    def __init__(self, settings: Settings, client=None):
        self.settings = settings
        self.bucket = settings.s3_bucket
        # the folder form: chosen by FINSENT_LAKE_DIR, unless a client was handed in (tests)
        self.root: Path | None = Path(settings.lake_dir).expanduser() if settings.lake_dir and client is None else None
        if self.root is not None:
            self.s3 = None
            return
        import boto3
        from botocore.config import Config

        # custom endpoints (SeaweedFS, MinIO, LocalStack) are addressed path-style: http://host:9000/bucket/key
        cfg = Config(s3={"addressing_style": "path"}) if settings.s3_endpoint_url else None
        self.s3 = client or boto3.client(
            "s3", endpoint_url=settings.s3_endpoint_url, region_name=settings.aws_region, config=cfg
        )

    # --- bucket -------------------------------------------------------------
    def ensure_bucket(self) -> None:
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)
            return
        from botocore.exceptions import ClientError

        try:
            self.s3.head_bucket(Bucket=self.bucket)
        except ClientError:
            kwargs = {"Bucket": self.bucket}
            if self.settings.aws_region != "us-east-1":
                kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self.settings.aws_region}
            self.s3.create_bucket(**kwargs)
            log.info("created bucket s3://%s", self.bucket)

    # --- primitives ---------------------------------------------------------
    def _path(self, key: str) -> Path:
        """Where a key lives in the folder form. A key that would leave the folder is refused."""
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root.resolve()) or not key or key.endswith("/"):
            raise ValueError(f"not a lake key: {key!r}")
        return p

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        if self.root is not None:
            p = self._path(key)
            p.parent.mkdir(parents=True, exist_ok=True)
            # whole or not at all, as an object store's put is: written beside, then moved into place
            tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}{TMP_SUFFIX}")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, p)
            finally:
                tmp.unlink(missing_ok=True)
            return f"file://{p}"
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        return f"s3://{self.bucket}/{key}"

    def get_bytes(self, key: str) -> bytes | None:
        if self.root is not None:
            try:
                return self._path(key).read_bytes()
            except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
                return None
        from botocore.exceptions import ClientError

        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise

    def list_keys(self, prefix: str) -> list[str]:
        """Every key that starts with ``prefix``, in key order (what an object store's listing gives)."""
        if self.root is not None:
            # the deepest folder the prefix names whole; what is left of it is matched as a string
            base = self.root / prefix if prefix.endswith("/") or not prefix else (self.root / prefix).parent
            if not base.is_dir():
                return []
            keys = (p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file() and not p.name.endswith(TMP_SUFFIX))
            return sorted(k for k in keys if k.startswith(prefix))
        keys: list[str] = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys.extend(o["Key"] for o in page.get("Contents", []))
        return keys

    def delete_keys(self, keys: list[str]) -> int:
        """Remove these keys; one that is not there is not an error (as in S3). Returns how many were asked."""
        keys = list(keys)
        if self.root is not None:
            for key in keys:
                p = self._path(key)
                p.unlink(missing_ok=True)
                for parent in p.parents:           # folders left empty are not keys: tidy them, up to the lake's own
                    if parent == self.root.resolve() or not parent.is_relative_to(self.root.resolve()):
                        break
                    try:
                        parent.rmdir()
                    except OSError:
                        break
            return len(keys)
        for i in range(0, len(keys), 1000):
            self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]]})
        return len(keys)

    # --- typed helpers --------------------------------------------------------
    def put_parquet(self, key: str, df: pd.DataFrame, schema=None) -> str:
        """``schema`` (pyarrow) pins column types so every partition file agrees -
        e.g. a list column that happens to be all-empty would otherwise be typed null."""
        buf = io.BytesIO()
        df.to_parquet(buf, index=False, schema=schema)
        return self.put_bytes(key, buf.getvalue(), "application/vnd.apache.parquet")

    def read_parquet(self, key: str) -> pd.DataFrame:
        data = self.get_bytes(key)
        return pd.read_parquet(io.BytesIO(data)) if data else pd.DataFrame()

    def read_parquet_prefix(self, prefix: str) -> pd.DataFrame:
        frames = [self.read_parquet(k) for k in self.list_keys(prefix) if k.endswith(".parquet")]
        frames = [f for f in frames if not f.empty]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def put_jsonl(self, key: str, records: list[dict]) -> str:
        body = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in records)
        return self.put_bytes(key, body.encode("utf-8"), "application/x-ndjson")

    def read_jsonl_prefix(self, prefix: str) -> list[dict]:
        out: list[dict] = []
        for key in self.list_keys(prefix):
            if key.endswith(".jsonl"):
                text = (self.get_bytes(key) or b"").decode("utf-8")
                out.extend(json.loads(line) for line in text.splitlines() if line.strip())
        return out

    def put_json(self, key: str, obj) -> str:
        return self.put_bytes(
            key, json.dumps(obj, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
            "application/json",
        )

    def get_json(self, key: str, default=None):
        data = self.get_bytes(key)
        return json.loads(data) if data else default
