"""How far this machine's clock is from the world's, measured from answers a job receives anyway.

Every HTTP answer carries the sender's time (the ``Date`` header, to the second). The clients a
host job already uses hand that header to ``note`` (``world.Http``, the KAP client, the warm-up),
so no request is made for it. ``ahead_s`` is the middle of what one run saw; ``annotate`` puts it
into the job's one-line result when it is more than half a minute, where the owner reads it
(scripts/server/durum.sh, the log), and ``save`` keeps the last measurement beside the job status
files for the watch job.

Why it matters: cron starts jobs by this clock and several rules compare "now" with a time of the
source (a bar is finished half an hour after the close; which day is it). The clock of the first
host ran 131 s fast. No rule of ours may hinge on less than five minutes (see ``host.py``), and
ages shown to people are computed from the database's clock, not this one.
"""
from __future__ import annotations

import json
import logging
import os
import statistics
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

log = logging.getLogger(__name__)

LIMIT_S = 30.0                    # an offset beyond this is said in the job's result
KEEP = 200                        # measurements kept in one process (a job makes hundreds of requests)
FILE = "clock.json"               # in the status folder: the last measurement of any job
_seen: list[tuple[float, str]] = []
_lock = threading.Lock()


# --------------------------------------------------------------------------- pure pieces (tested)
def http_date(value) -> datetime | None:
    """A ``Date`` header as an aware UTC time; None when it is missing or not a date."""
    try:
        when = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def offset_s(date_header, received: datetime, age=None) -> float | None:
    """Seconds this machine is ahead of the sender (negative: behind). ``received`` is this
    machine's time when the answer arrived (aware). The header is cut to the whole second, so the
    sender's clock was half a second past it on average. An answer served from a cache carries the
    time it was first made and its ``Age`` in seconds: the sender's "now" is the sum."""
    sent = http_date(date_header)
    if sent is None:
        return None
    try:
        waited = max(0.0, float(age)) if age not in (None, "") else 0.0
    except (TypeError, ValueError):
        waited = 0.0
    return (received.astimezone(timezone.utc) - sent).total_seconds() - waited - 0.5


def middle(values: list[float]) -> float | None:
    """The median: one answer from a cache without an Age, or a slow one, does not move it."""
    return round(statistics.median(values), 1) if values else None


def worth_saying(ahead: float | None, limit: float = LIMIT_S) -> bool:
    return ahead is not None and abs(ahead) > limit


# --------------------------------------------------------------------------- what the clients call
def note(headers, source: str = "", received: datetime | None = None) -> None:
    """Records one measurement from an answer's headers (anything with ``.get``). Never raises:
    the answer is what the caller came for."""
    try:
        ahead = offset_s(headers.get("Date"), received or datetime.now(timezone.utc), headers.get("Age"))
    except Exception:  # noqa: BLE001 - a header object of another shape
        return
    if ahead is None:
        return
    with _lock:
        _seen.append((ahead, source))
        del _seen[:-KEEP]


def ahead_s() -> float | None:
    """This run's measurement: seconds this machine is ahead of the sources it asked; None when it asked nobody."""
    with _lock:
        return middle([a for a, _ in _seen])


def reset() -> None:
    with _lock:
        _seen.clear()


def annotate(out: dict, limit: float = LIMIT_S) -> dict:
    """Adds ``clock_ahead_s`` to a job's result when the clock is off by more than ``limit`` seconds."""
    ahead = ahead_s()
    if worth_saying(ahead, limit) and isinstance(out, dict):
        out["clock_ahead_s"] = round(ahead)
        log.warning("clock: this machine is %d s %s the sources it asked (%d answers)", abs(round(ahead)),
                    "ahead of" if ahead > 0 else "behind", len(_seen))
    return out


def save(status_dir: Path | str | None = None, now: datetime | None = None) -> dict | None:
    """Keeps this run's measurement in the status folder (whole or not at all). None when there is none."""
    ahead = ahead_s()
    if ahead is None:
        return None
    folder = Path(status_dir or os.environ.get("FINSENT_STATUS_DIR") or Path.home() / "finsent-data" / "status")
    with _lock:
        sources = sorted({s for _, s in _seen if s})
        n = len(_seen)
    record = {"ahead_s": ahead, "at": f"{(now or datetime.now()):%Y-%m-%d %H:%M:%S}", "answers": n, "sources": sources[:6]}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"{FILE}.{os.getpid()}.part"
        tmp.write_text(json.dumps(record), encoding="utf-8")
        os.replace(tmp, folder / FILE)
    except OSError as exc:
        log.info("clock: the measurement was not kept: %s", exc)
    return record


def last(status_dir: Path | str | None = None) -> dict | None:
    """The last measurement any job kept: {"ahead_s", "at", "answers", "sources"}; None when there is none."""
    folder = Path(status_dir or os.environ.get("FINSENT_STATUS_DIR") or Path.home() / "finsent-data" / "status")
    try:
        record = json.loads((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and isinstance(record.get("ahead_s"), (int, float)) else None
