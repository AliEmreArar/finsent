"""The files the models keep between runs (``<data>/models``): written whole or not at all.

A model or a study is written to a file beside the target and renamed into place, so a run that
fails or is ended while saving leaves the file of the run before it as it was. (Before: a failed
``joblib.dump`` left a two-byte ``forecast_v2.joblib`` behind, and every forecast after it failed
on reading it until the file looked old enough to be trained again.) A file that cannot be read
counts as missing: its owner builds it again.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from .config import Settings

log = logging.getLogger(__name__)

PART = ".part"


def models_dir(settings: Settings) -> Path:
    """Beside the market folder of the data directory, as every model has always found its file."""
    return Path(settings.market_updates_path).parent.parent / "models"


def _replace(tmp: Path, path: Path) -> None:
    with open(tmp, "rb") as f:
        os.fsync(f.fileno())
    os.replace(tmp, path)


def dump(obj, path: Path) -> None:
    """``joblib.dump`` to a file beside ``path``, then renamed over it. A failure raises and leaves ``path`` untouched."""
    import joblib

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + PART)
    try:
        joblib.dump(obj, tmp)
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load(path: Path, loader=None):
    """What ``dump`` wrote, or None when there is no file or it cannot be read (cut short, written by another version)."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        if loader is None:
            import joblib

            return joblib.load(path)
        return loader(path)
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, the owner builds it again
        log.warning("%s cannot be read (%s: %s): it counts as missing", path.name, type(exc).__name__, str(exc)[:120])
        return None


def write_json(path: Path, obj, **dumps) -> None:
    """A study file, the same way."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + PART)
    try:
        tmp.write_text(json.dumps(obj, **dumps), encoding="utf-8")
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path: Path):
    """A study file, or None when there is none or it is not whole."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
