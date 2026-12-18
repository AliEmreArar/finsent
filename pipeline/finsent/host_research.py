"""The model jobs of the always-on host: direction forecasts with their price ranges, the model
basket, the gold and silver forecast, the weekly retrain and the studies. They used to run only
in the desktop's evening DAG; every one of them reads the local price stores (and little else),
so this host does them itself.

    finsent host research            # nightly(): after the day's bars are stored (daily-bist)
    finsent host gold                # gold(): after metals' and currencies' bars (daily-instrument)
    finsent host research-weekly     # weekly(): Saturday, when no market of ours but crypto trades
    finsent forecast-now | forecast-train | gold-now | model-basket | kap-topics | pattern-track    # the pieces, by hand

research         The newest finished session in the local price stores that the serving database
                 has no forecasts of: the direction forecast with ranges for every stock (the
                 saved models; about half a minute), then the model basket and the day's ranks
                 (a quarter of a minute), then the forecasts older than ``KEEP_DAYS`` are removed.
                 A day that has everything is a run that reads a few rows and writes nothing.
gold             The newest stored day of gold (XAUUSD in the serving table) that has no forecast:
                 the nine series (three from the serving table, one from the local store, five
                 asked of the source), the walk-forward study when it is a week behind, the ranges
                 of ounce and gram gold and silver.
research-weekly  The direction models trained again on the week's data (the evening forecasts use
                 them from Monday), the stock range study, the KAP topic study, the technical
                 signals' track record. Each is skipped when it already reaches the newest
                 session, or is younger than six days.

Every write is additive: REPLACE or upsert by primary key in one transaction opened after the
computing, so a run that fails leaves the serving rows as they were. None of the jobs leaves a
data version: each says one is owed (``host.mark_pending``) and the next of evening / morning /
daily-world leaves one for everything that waited. Model and study files are written whole or
not at all (``model_files``); a host without them builds them in its first run (a minute or two
more), and the forecast is made all the same.

Not here, and why: the three-market scan behind #/tarama (``scripts/world_scan.py --save``) is a
study fixed before its results were seen and dated on its page, run by hand when wanted (two
minutes on this host); the broker and custody studies need years of the local stores this host
does not hold yet; following portfolios is ``host_follow``.
"""
from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock

from . import host, mysql_sink
from .config import Settings

log = logging.getLogger(__name__)

# The boosted trees take every core they find (20 here: 600-700 % CPU for a minute). This machine
# has other users; eight threads cost the jobs seconds. Set before scikit-learn is first imported.
os.environ.setdefault("OMP_NUM_THREADS", "8")

KEEP_DAYS = 30                 # forecasts made longer ago than this before the newest one are removed (every reader takes the newest)
BARS_BY = clock(18, 30)        # after this hour a session's bars should be in the local stores (daily-bist starts at 18:50)
LOOK_BACK = 15                 # days back in which the newest stored session is looked for (a long holiday)
# The KAP topic study is redone by every weekly run unless it is younger than this: the skip is
# only for a second run soon after a fresh study. It was six days, and a study made by hand on a
# Saturday afternoon was 134 hours old at the next Saturday's 04:30 run: skipped, then two weeks
# old and "late" on the status page for days.
TOPICS_FRESH_HOURS = 2 * 24
GOLD_STUDY_LATE = 10           # the weekly job redoes the gold study itself when the gold job left it this many days behind
PROBES = 5                     # how many of the day's most traded stocks are asked for, to learn whether the day has its forecasts


# --------------------------------------------------------------------------- asking the data
def newest_session(settings: Settings, today: date) -> date | None:
    """The newest day up to ``today`` of which the local price stores hold a whole session's bars."""
    return max((d for d in host.stored_sessions(settings, today - timedelta(days=LOOK_BACK)) if d <= today), default=None)


def bars_owed(settings: Settings, day: date | None, now: datetime) -> str | None:
    """Why this evening's run cannot be the day's last: today is a session whose bars the local
    stores do not hold yet although the hour has come (daily-bist failed or is late). None
    otherwise. The answer goes out as ``owed``: the second crontab line then tries again."""
    today = now.date()
    if (day is not None and day >= today) or today.weekday() >= 5 or now.time() < BARS_BY:
        return None
    try:
        with mysql_sink.connect(settings) as conn:
            ok, who = host.is_session(settings, today, now, conn)
    except Exception as exc:  # noqa: BLE001 - the calendar still knows
        log.warning("research: the delayed quotes could not be asked (%s)", str(exc)[:120])
        ok, who = host.is_session(settings, today, now)
    return f"today's bars are not in the local price stores yet ({who}: today is a session)" if ok else None


def _probes(settings: Settings, day: date) -> list[str]:
    """The day's most traded stocks, from the local stores."""
    from . import market

    bars = market.extract_market(settings, day, day)
    return list(bars.sort_values("volume_try", ascending=False)["symbol"].head(PROBES))


def forecasts_there(settings: Settings, day: date) -> bool:
    """Whether the serving database holds the direction forecasts of ``day``: a few rows asked by
    primary key. (A day's forecasts are written in one transaction: any of them means all.)"""
    probes = _probes(settings, day)
    if not probes:
        return False
    marks = ", ".join(["%s"] * len(probes))
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM forecasts WHERE as_of = %s AND symbol IN ({marks})", (day, *probes))
        return bool(cur.fetchone()[0])


def basket_there(settings: Settings, day: date) -> bool:
    """Whether the stored model basket is of ``day`` and the day's ranks are there (one row by key, one index entry)."""
    from . import alpha

    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT JSON_UNQUOTE(JSON_EXTRACT(payload, '$.as_of')) FROM research_results WHERE rkey = %s", (alpha.RKEY,))
        row = cur.fetchone()
        if not row or str(row[0])[:10] != day.isoformat():
            return False
        try:
            cur.execute("SELECT 1 FROM model_scores WHERE trade_date = %s LIMIT 1", (day,))
            return cur.fetchone() is not None
        except Exception:  # noqa: BLE001 - no score table yet: the run creates it
            mysql_sink.quiet_rollback(conn)
            return False


# --------------------------------------------------------------------------- the pieces
def forecast_step(settings: Settings, day: date, force: bool = False, retrain: bool = False) -> dict:
    """The stock forecast (v3: the rank among stocks, forecast3.py) with ranges for ``day``, written to ``forecasts``
    unless the day has them. The yearly models are kept; a missing year (the first run of a year) is trained here
    (a few minutes); ``retrain`` recomputes the out-of-sample evidence as well."""
    from . import forecast3

    if not force and not retrain and forecasts_there(settings, day):
        return {"skipped": f"{day} has its forecasts already"}
    res = forecast3.run(settings, as_of=day, refresh_evidence=retrain)
    out = {k: res[k] for k in ("as_of", "symbols", "ranges", "evidence_as_of") if k in res}
    out["trained"] = bool(res.get("new_models"))
    out["ic_20d"] = (res.get("ic") or {}).get("20")
    out["wrote"] = bool(res.get("symbols"))
    out["_written"] = res.get("written", [])
    return out


def basket_step(settings: Settings, day: date, force: bool = False) -> dict:
    """The model basket, its evidence and the day's ranks (``research_results['model_basket']``,
    ``model_scores``) unless they are of ``day`` already."""
    from . import alpha

    if not force and basket_there(settings, day):
        return {"skipped": f"the basket is of {day} already"}
    res = alpha.run(settings, as_of=day)
    signal = res.get("signal") or {}
    return {"wrote": True, "as_of": res["as_of"], "scores_written": res["scores_written"], "signal": signal.get("date"),
            "next": signal.get("next_date"), "stocks": len(res.get("basket") or []), "excess_t": res.get("excess_t")}


def prune_step(settings: Settings, symbols: list[str], day: date) -> dict:
    """Decision of 6 Dec 2026: every symbol keeps its forecasts of the last ``KEEP_DAYS`` days. A
    DELETE by primary key (the symbols just written, days before the cut), after the new rows
    were committed. Nothing reads an older forecast: every page and tool takes a symbol's newest."""
    from . import forecast

    before = day - timedelta(days=KEEP_DAYS)
    return {"removed": forecast.prune(settings, symbols, before), "before": str(before)}


# --------------------------------------------------------------------------- research (nightly)
def nightly(settings: Settings, now: datetime, day: date | None = None, force: bool = False) -> dict:
    """The job ``research``. ``day``: another session than the newest stored one; ``force``: also when the day has its rows."""
    stored = newest_session(settings, now.date())
    day = day or stored
    if day is None:
        return {"ok": False, "error": f"the local price stores hold no whole session in the last {LOOK_BACK} days: nothing to forecast from"}
    out: dict = {"ok": True, "day": str(day)}
    fc = host._step(out, "forecast", forecast_step, settings, day, force)
    written = fc.pop("_written", []) if isinstance(fc, dict) else []
    basket = host._step(out, "basket", basket_step, settings, day, force)
    wrote = [name for name, part in (("forecasts", fc), ("model basket", basket)) if part.get("wrote")]
    if wrote:
        host._step(out, "pending", lambda: {"version_owed": bool(host.mark_pending(settings, "research"))})
    if written:
        host._step(out, "prune", prune_step, settings, written, day)
    out["wrote"] = wrote
    late = bars_owed(settings, stored, now)
    if late:                                   # what could be done was done; the day's own run is still owed
        out |= {"ok": False, "owed": late}
    return out


# --------------------------------------------------------------------------- gold
def _gold_days(settings: Settings) -> tuple[date | None, dict]:
    """(the newest stored day of ounce gold, each target's newest forecast day): five lookups by primary key."""
    from . import gold_forecast as gf

    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT MAX(trade_date) FROM market_daily WHERE symbol = %s AND source = 'instrument'", (gf.STORED["GOLD"],))
        day = cur.fetchone()[0]
        have = {}
        for symbol in gf.TARGETS:
            cur.execute("SELECT MAX(as_of) FROM forecasts WHERE symbol = %s", (symbol,))
            have[symbol] = cur.fetchone()[0]
    return day, have


def _gold_series(settings: Settings, now: datetime, day: date | None = None):
    """The nine series up to ``day`` (None: as far as stored gold goes), and which of them were asked of the source."""
    import pandas as pd

    from . import gold_forecast as gf

    aware = now.astimezone(timezone.utc) if now.tzinfo is None else now
    with mysql_sink.connect(settings) as conn:
        raw = gf.download(settings, conn, now=aware)
    asked = list(raw.attrs.get("asked", []))
    host.release_lock("yahoo")                 # done with the source: the quotes jobs need not wait for the fitting
    if day is not None:
        # gold itself had to be asked (no stored history): its newest bar may be a day the serving table does not show yet
        raw = raw[raw.index <= pd.Timestamp(day)]
    return raw, asked


def _gold_study(raw, why: str) -> dict:
    from . import gold_forecast as gf

    study = gf.save_study(gf.research(raw), raw.index[-1].date())
    return {"redone": why, "as_of": study["as_of"],
            "coverage_90": {t: round(study[t]["range"]["20"]["coverage_90"], 3) for t in gf.TARGETS}, "_study": study}


def gold(settings: Settings, now: datetime, force: bool = False, study: bool = False) -> dict:
    """The job ``gold``: the ranges of ounce and gram gold and silver for the newest stored day
    of gold, unless all four have them. ``study``: redo the walk-forward study whatever its age."""
    from . import gold_forecast as gf

    day, have = _gold_days(settings)
    if day is None:
        return {"ok": False, "error": "the serving database holds no gold bars (XAUUSD): daily-instrument first"}
    out: dict = {"ok": True, "day": str(day)}
    if not force and not study and all(d is not None and d >= day for d in have.values()):
        return out | {"skipped": f"{day} has its forecasts already"}
    raw, asked = _gold_series(settings, now, day)
    if raw.empty or raw.index[-1].date() != day:
        return out | {"ok": False, "error": f"the series end on {None if raw.empty else raw.index[-1].date()}, the stored gold bars on {day}: nothing written"}
    out["asked"] = asked
    kept = gf.load_study()
    why = "asked for" if study else gf.study_stale(kept, day)
    if why:                                    # a failure here leaves the study of the run before: the forecast is still made
        res = host._step(out, "study", _gold_study, raw, why)
        kept = res.pop("_study", kept) if isinstance(res, dict) else kept
    fc = host._step(out, "forecast", lambda: {"wrote": True, **gf.run(kept, raw, settings)})
    if fc.get("wrote"):
        host._step(out, "pending", lambda: {"version_owed": bool(host.mark_pending(settings, "gold"))})
        host._step(out, "prune", prune_step, settings, list(gf.TARGETS), day)
    return out


# --------------------------------------------------------------------------- research-weekly
def _train(settings: Settings, day: date, force: bool = False, force_save: bool = False) -> dict:
    """Weekly: the v3 models of every year are there (a missing one is trained) and the out-of-sample evidence the page
    shows is recomputed with the week's outcomes. Nothing is written to the database (the next night's forecast uses
    it). ``force_save`` is kept for the command line; v3 never refuses its own yearly models."""
    from . import forecast3, model_files

    info = model_files.read_json(forecast3.status_path(settings)) or {}
    if not force and str(info.get("evidence_as_of") or "") >= day.isoformat():
        return {"skipped": f"the evidence is of {info['evidence_as_of']} already"}
    res = forecast3.run(settings, as_of=day, write=False, refresh_evidence=True)
    return {"trained": bool(res.get("new_models")), "evidence_as_of": res.get("evidence_as_of"), "ic": res.get("ic")}


def _ranges(settings: Settings, day: date, force: bool = False) -> dict:
    from . import forecast, model_files

    study = model_files.read_json(forecast.range_study_path(settings)) or {}
    if not force and str(study.get("as_of") or "") >= day.isoformat():
        return {"skipped": f"the range study reaches {study['as_of']} already"}
    return forecast.range_study(settings, day)


def _weekly_gold(settings: Settings, now: datetime, force: bool = False) -> dict:
    """The gold job redoes its study itself once it is a week behind (it has the series in hand
    then: no request more). Here only when that did not happen."""
    from . import gold_forecast as gf

    day, _ = _gold_days(settings)
    study = gf.load_study()
    made = str(study.get("as_of") or "")[:10]
    kept_up = bool(day is not None and set(gf.TARGETS) <= set(study) and made
                   and (day - date.fromisoformat(made)).days < GOLD_STUDY_LATE)
    if kept_up and not force:
        return {"skipped": f"the gold job keeps it (reaches {made})"}
    raw, asked = _gold_series(settings, now)
    res = _gold_study(raw, "the gold job left it behind" if not force else "asked for")
    res.pop("_study", None)
    return res | {"asked": asked}


def _topics(settings: Settings, force: bool = False) -> dict:
    from . import kap_topics

    with mysql_sink.connect(settings) as conn:
        had = kap_topics.stored(conn)
    if had and not force and had["prices"] == kap_topics.PRICES and had["age_hours"] < TOPICS_FRESH_HOURS:
        return {"skipped": f"the study is {had['age_hours'] // 24} days old"}
    return {"wrote": True, **kap_topics.run(settings)}


def _pattern_track(settings: Settings, force: bool = False) -> dict:
    from . import pattern_track

    with mysql_sink.connect(settings) as conn:
        had = pattern_track.stored(conn)
    if had and not force and had["age_hours"] < TOPICS_FRESH_HOURS:
        return {"skipped": f"the record is {had['age_hours'] // 24} days old"}
    return {"wrote": True, **pattern_track.run(settings, force=force)}


def weekly(settings: Settings, now: datetime, force: bool = False) -> dict:
    """The job ``research-weekly``: each part on its own, a failed one does not stop the next."""
    day = newest_session(settings, now.date())
    if day is None:
        return {"ok": False, "error": f"the local price stores hold no whole session in the last {LOOK_BACK} days: nothing to train on"}
    out: dict = {"ok": True, "day": str(day)}
    host._step(out, "models", _train, settings, day, force)
    host._step(out, "ranges", _ranges, settings, day, force)
    host._step(out, "gold_study", _weekly_gold, settings, now, force)
    topics = host._step(out, "kap_topics", _topics, settings, force)
    track = host._step(out, "pattern_track", _pattern_track, settings, force)
    if topics.get("wrote") or track.get("wrote"):    # /api/kap-topics and /api/patterns are kept answers; the models and the study files show with the next forecast
        host._step(out, "pending", lambda: {"version_owed": bool(host.mark_pending(settings, "research-weekly"))})
    return out
