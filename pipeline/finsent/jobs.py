"""Pipeline steps. Each function is a self-contained, idempotent unit that the
Airflow DAG (or the CLI) calls with a date window and a run id, and returns a
small JSON-serialisable stats dict (pushed to XCom by Airflow)."""
from __future__ import annotations

import logging
from datetime import date, timedelta

import pandas as pd
import pyarrow as pa

from . import kap, market, mysql_sink, patterns, quality
from .config import Settings
from .dedup import DEDUP_INDEX_KEY, dedup_disclosures, dedup_market, known_from_records, merge_index
from .sentiment import analyze_many, get_analyzer
from .storage import Lake

log = logging.getLogger(__name__)


class DataQualityError(RuntimeError):
    pass


MARKET_SCHEMA = pa.schema(
    [("symbol", pa.string()), ("trade_date", pa.date32())]
    + [(c, pa.float64()) for c in market.MARKET_COLUMNS
       if c not in ("symbol", "trade_date", "open_is_estimated", "source")]
    + [("open_is_estimated", pa.bool_()), ("source", pa.string())]
)

SENTIMENT_SCHEMA = pa.schema([
    ("disclosure_id", pa.string()), ("label", pa.string()), ("score", pa.float64()),
    ("confidence", pa.float64()), ("event_type", pa.string()), ("key_points", pa.list_(pa.string())),
    ("rationale", pa.string()), ("provider", pa.string()), ("model", pa.string()),
])


def _days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def _known_symbols(settings: Settings) -> set[str] | None:
    try:
        return market.list_symbols(settings)
    except Exception:  # noqa: BLE001 - optional enrichment only
        return None


# --------------------------------------------------------------------------- market
def ingest_market(settings: Settings, start: date, end: date, run_id: str,
                  symbols: list[str] | None = None) -> dict:
    lake = Lake(settings)
    lake.ensure_bucket()
    df = market.extract_market(settings, start, end, symbols)
    df, dstats = dedup_market(df)

    report = quality.check_market(df, start, end, settings.dq_max_missing_ratio,
                                  settings.dq_min_symbols_per_day).as_dict()
    lake.put_json(f"quality/market/run_date={end}/{run_id}.json", report)
    if report["status"] == "fail":
        failed = [c["name"] for c in report["checks"] if not c["passed"] and c["severity"] == "error"]
        raise DataQualityError(f"market DQ failed for {start}..{end}: {failed}")

    written = 0
    # pinned schema: e.g. market_cap_try is all-NULL for Yahoo days and would otherwise be typed null
    df = df.astype({f.name: "float64" for f in MARKET_SCHEMA if pa.types.is_floating(f.type)})
    df["open_is_estimated"] = df["open_is_estimated"].astype(bool)
    for day, part in df.groupby("trade_date"):
        lake.put_parquet(f"raw/market/trade_date={day}/market.parquet", part[MARKET_SCHEMA.names],
                         schema=MARKET_SCHEMA)
        written += 1
    return {"rows": len(df), "partitions": written, "dedup": dstats.as_dict(),
            "dq_status": report["status"], "dq_report": report}


# --------------------------------------------------------------------------- KAP
def _known_in_lake(lake: Lake, days) -> dict:
    """What the lake's raw files hold of these publication days, as a dedup index (see dedup.py)."""
    return known_from_records(rec for d in sorted(set(days)) for rec in lake.read_jsonl_prefix(f"raw/kap/published_date={d}/"))


def ingest_disclosures(settings: Settings, start: date, end: date, run_id: str, index: str = "full",
                       texts_from: date | None = None) -> dict:
    """The window's KAP list, what is new in it written to the lake (with the notice texts worth having).

    ``index`` says what "new" is compared with. "full": the big dedup file and the raw files of the
    days at hand; the file is written when it learned something. "days": the raw files of those
    days alone, the file neither read nor written (a look at today's list every few minutes).
    ``texts_from``: texts are downloaded only for rows published on that day or later; older rows
    are a gap being filled and keep their list data."""
    lake = Lake(settings)
    lake.ensure_bucket()
    df = kap.extract_disclosures(settings, start, end)

    report = quality.check_disclosures(df, start, end, _known_symbols(settings)).as_dict()
    lake.put_json(f"quality/kap/run_date={end}/{run_id}.json", report)
    if report["status"] == "fail":
        failed = [c["name"] for c in report["checks"] if not c["passed"] and c["severity"] == "error"]
        raise DataQualityError(f"KAP DQ failed for {start}..{end}: {failed}")

    # the days of the window and, should the list hand back a row dated outside it, that row's own day
    days = set(_days(start, end)) | (set(pd.to_datetime(df["published_at"]).dt.date) if not df.empty else set())
    seen = _known_in_lake(lake, days)
    stored = lake.get_json(DEDUP_INDEX_KEY, default=None) if index == "full" else None
    new, known, dstats = dedup_disclosures(df, merge_index(stored, seen) if index == "full" else seen)
    bodies, limited = 0, False
    if settings.kap_mode == "live" and not new.empty:
        # download full texts only for disclosures we have never seen (dedup runs first)
        from .kap_live import KapLiveClient
        client = KapLiveClient(settings)
        fresh = new if texts_from is None else new[pd.to_datetime(new["published_at"]).dt.date >= texts_from]
        if not fresh.empty:
            got, cache = client.enrich_bodies(fresh)
            new.loc[got.index, "body"] = got["body"]
            bodies = len(cache)
        limited = client.rate_limited
    for day, part in new.groupby(pd.to_datetime(new["published_at"]).dt.date):
        lake.put_jsonl(f"raw/kap/published_date={day}/{run_id}.jsonl", kap.to_records(part))
    # Persist the index only after the raw data is safely written, and only when it learned something
    # (27 MB after six years: a run that found nothing new leaves it alone).
    if index == "full" and (stored is None or len(known["ids"]) != len(stored["ids"]) or len(known["hashes"]) != len(stored["hashes"])):
        lake.put_json(DEDUP_INDEX_KEY, known)
    return {"fetched": len(df), "new": len(new), "bodies_downloaded": bodies, "rate_limited": limited, "dedup": dstats.as_dict(),
            "dq_status": report["status"], "dq_report": report}


def _read_raw_disclosures(lake: Lake, start: date, end: date, run_id: str | None = None) -> pd.DataFrame:
    records = []
    for d in _days(start, end):
        prefix = f"raw/kap/published_date={d}/"
        if run_id:
            prefix += run_id
        records.extend(lake.read_jsonl_prefix(prefix))
    df = pd.DataFrame(records)
    if not df.empty:
        from .kap_live import NOISE_SUBJECTS

        df["published_at"] = pd.to_datetime(df["published_at"])
        # raw files written before a subject joined the noise list may still contain it
        df = df[~df["subject"].isin(NOISE_SUBJECTS)].reset_index(drop=True)
    return df


# --------------------------------------------------------------------------- sentiment
def _read_sentiment(lake: Lake, start: date, end: date) -> pd.DataFrame:
    """Every reading the lake holds for the window's publication days (all runs, all providers)."""
    return pd.concat([lake.read_parquet_prefix(f"curated/sentiment/published_date={d}/") for d in _days(start, end)], ignore_index=True)


def score_frame(settings: Settings, lake: Lake, df: pd.DataFrame, run_id: str) -> pd.DataFrame:
    """Scores these disclosures (raw rows) and writes the readings under the run's name, one file
    per publication day. Returns the readings, with ``published_date``."""
    analyzer = get_analyzer(settings)
    items = [{"text": f"{r.subject}. {r.summary}. {r.body}", "symbol": r.symbol, "subject": r.subject, "company": r.company_title}
             for r in df.itertuples()]
    results = analyze_many(analyzer, items)
    scored = pd.DataFrame([r.model_dump() for r in results])
    scored.insert(0, "disclosure_id", df["disclosure_id"].values)
    scored["published_date"] = pd.to_datetime(df["published_at"]).dt.date.values
    for day, part in scored.groupby("published_date"):
        lake.put_parquet(f"curated/sentiment/published_date={day}/{run_id}.parquet",
                         part.drop(columns="published_date"), schema=SENTIMENT_SCHEMA)
    return scored


def score_stats(scored: pd.DataFrame) -> dict:
    if scored.empty:
        return {"scored": 0}
    return {"scored": len(scored), "provider": scored["provider"].mode().iat[0],
            "labels": scored["label"].value_counts().to_dict()}


def score_sentiment(settings: Settings, start: date, end: date, run_id: str) -> dict:
    """Score only the disclosures this run ingested (dedup means nothing is re-scored)."""
    lake = Lake(settings)
    df = _read_raw_disclosures(lake, start, end, run_id)
    if df.empty:
        return {"scored": 0}
    return score_stats(score_frame(settings, lake, df, run_id))


def unscored_disclosures(lake: Lake, start: date, end: date, llm: bool = False, tries: int = 3) -> pd.DataFrame:
    """The window's raw rows that the lake holds no reading of. A run that was ended between
    fetching and scoring (the time limit, a crash) leaves them known but unscored, and no later
    run would see them as new.

    With ``llm`` (a model is configured) also the rows only the offline lexicon has scored: that
    is what the analyzers fall back to, without a word, when the model does not answer. They are
    owed a model reading and are tried again, ``tries`` times in all (each try that falls back
    again leaves one more lexicon row in the lake, which is what is counted).

    Only rows this lake's own runs fetched count. What was written into the lake from the serving
    database (``lake_rebuild``: the ``rebuild.jsonl`` files) was fetched and scored elsewhere, and
    is neither scored nor paid for here."""
    from .kap_live import NOISE_SUBJECTS

    records = [rec for d in _days(start, end) for key in lake.list_keys(f"raw/kap/published_date={d}/")
               if not key.endswith("/rebuild.jsonl") for rec in lake.read_jsonl_prefix(key)]
    disc = pd.DataFrame(records)
    if disc.empty:
        return disc
    disc["published_at"] = pd.to_datetime(disc["published_at"])
    disc = disc[~disc["subject"].isin(NOISE_SUBJECTS)].drop_duplicates("disclosure_id", keep="last")
    sent = _read_sentiment(lake, start, end)
    if sent.empty:
        return disc.reset_index(drop=True)
    owed = ~disc["disclosure_id"].isin(set(sent["disclosure_id"]))
    if llm:
        real = set(sent.loc[sent["provider"] != "lexicon", "disclosure_id"])
        lexicon = sent[sent["provider"] == "lexicon"].groupby("disclosure_id").size()
        owed |= disc["disclosure_id"].isin({i for i, n in lexicon.items() if i not in real and n < tries})
    return disc[owed].reset_index(drop=True)


# --------------------------------------------------------------------------- patterns
def detect_patterns(settings: Settings, start: date, end: date, run_id: str) -> dict:
    """Needs ~60 trading days of history for rolling windows, read from the source DB."""
    hist = market.extract_market(settings, start - timedelta(days=120), end)
    pats = patterns.detect_patterns(hist, only_from=start)
    lake = Lake(settings)
    for day, part in pats.groupby("trade_date"):
        lake.put_parquet(f"curated/patterns/trade_date={day}/patterns.parquet", part)
    return {"patterns": len(pats), "by_pattern": pats["pattern"].value_counts().head(20).to_dict()}


# --------------------------------------------------------------------------- serving
def _prepare_disclosures(lake: Lake, settings: Settings, start: date, end: date, ids=None,
                         sentiment: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]:
    """What a load of the window's disclosures writes, read and computed before any connection is
    opened: the rows, their readings, the price reaction measured so far. ``ids`` keeps those
    disclosures only (a run that loads what it has just scored, not the whole day again);
    ``sentiment`` is their readings when the caller holds them (else every reading in the lake)."""
    disc = _read_raw_disclosures(lake, start, end)
    if ids is not None and not disc.empty:
        disc = disc[disc["disclosure_id"].isin(set(ids))].reset_index(drop=True)
    if disc.empty:
        return {}
    sent = _read_sentiment(lake, start, end) if sentiment is None else sentiment
    if not sent.empty:
        sent = sent.drop_duplicates(["disclosure_id", "provider"], keep="last")
        sent = sent[sent["disclosure_id"].isin(disc["disclosure_id"])]
    # Event returns need prices after the event, so read a little past the window.
    mk_ext = market.extract_market(settings, start - timedelta(days=15), end + timedelta(days=15))
    ev = patterns.event_returns(disc, mk_ext)
    for c in mysql_sink.EVENT_COLS:
        if c not in ev.columns:
            ev[c] = None
    return {"disclosures": disc, "sentiment": sent, "event_returns": ev}


def _write_disclosures(conn, frames: dict[str, pd.DataFrame], body: bool = True) -> dict[str, int]:
    """Upserts what ``_prepare_disclosures`` made, in the caller's transaction. Without ``body``
    the notice text is not written (the column is left as it is for a row already there): the
    always-on host keeps texts in its lake, the serving database holds the link, KAP's subject
    and summary, the class and the model's reading."""
    counts: dict[str, int] = {}
    if not frames:
        return counts
    disc = frames["disclosures"]
    # a content hash already stored under another id would make the upsert rewrite that
    # row's primary key (and break child rows): keep the stored one, skip the newcomer
    with conn.cursor() as cur:
        hashes = list(disc["content_hash"].unique())
        taken = {}
        for i in range(0, len(hashes), 1000):
            chunk = hashes[i:i + 1000]
            cur.execute("SELECT content_hash, disclosure_id FROM disclosures WHERE content_hash IN "
                        f"({','.join(['%s'] * len(chunk))})", chunk)
            taken.update(dict(cur.fetchall()))
    clash = disc["content_hash"].map(taken).notna() & (disc["content_hash"].map(taken) != disc["disclosure_id"])
    if clash.any():
        log.warning("skipping %d disclosures whose content is already stored under another id", int(clash.sum()))
        disc = disc[~clash]
    companies = disc[["symbol", "company_title"]].drop_duplicates("symbol")
    mysql_sink.upsert(conn, "companies", companies.rename(columns={"company_title": "title"}),
                      ["symbol", "title"])
    columns = mysql_sink.DISCLOSURE_COLS if body else [c for c in mysql_sink.DISCLOSURE_COLS if c != "body"]
    counts["disclosures"] = mysql_sink.upsert(conn, "disclosures", disc, columns)
    sent = frames["sentiment"]
    if not sent.empty:
        sent = sent[sent["disclosure_id"].isin(disc["disclosure_id"])]
        counts["disclosure_sentiment"] = mysql_sink.upsert(
            conn, "disclosure_sentiment", sent, mysql_sink.SENTIMENT_COLS)
    ev = frames["event_returns"]
    counts["event_returns"] = mysql_sink.upsert(conn, "event_returns", ev[ev["disclosure_id"].isin(disc["disclosure_id"])],
                                                mysql_sink.EVENT_COLS)
    return counts


def _load_disclosures(conn, lake: Lake, settings: Settings, start: date, end: date, ids=None, body: bool = True) -> dict[str, int]:
    """Disclosures of the window from the lake into the serving DB, with their sentiment and the
    price reaction measured so far. Shared by the daily load and the intraday KAP feed."""
    return _write_disclosures(conn, _prepare_disclosures(lake, settings, start, end, ids), body)


def live_kap(settings: Settings, day: date, run_id: str) -> dict:
    """Intraday KAP feed: fetch today's list (one request), keep what is new, score it and load it
    (the new rows only, not the day again). The evening run stays the complete daily load; this
    only makes news appear during the day. (The always-on host's own version is ``host.kap_now``.)"""
    k = ingest_disclosures(settings, day, day, run_id)
    if not k["new"]:
        return {"new": 0, "fetched": k["fetched"]}
    lake = Lake(settings)
    scored = score_frame(settings, lake, _read_raw_disclosures(lake, day, day, run_id), run_id)
    frames = _prepare_disclosures(lake, settings, day, day, ids=scored["disclosure_id"], sentiment=scored)
    with mysql_sink.connect(settings) as conn:
        counts = _write_disclosures(conn, frames)
    stats = score_stats(scored)
    return {"new": k["new"], "fetched": k["fetched"], "bodies": k["bodies_downloaded"],
            "scored": stats.get("scored", 0), "provider": stats.get("provider"), "labels": stats.get("labels"),
            "loaded": counts.get("disclosures", 0)}


def load_serving_db(settings: Settings, start: date, end: date, run_id: str,
                    stats: dict | None = None) -> dict:
    lake = Lake(settings)
    counts: dict[str, int] = {}
    with mysql_sink.connect(settings) as conn:
        mk = pd.concat([lake.read_parquet(f"raw/market/trade_date={d}/market.parquet")
                        for d in _days(start, end)], ignore_index=True)
        counts["market_daily"] = mysql_sink.upsert(conn, "market_daily", mk, mysql_sink.MARKET_COLS)

        counts.update(_load_disclosures(conn, lake, settings, start, end))

        pats = pd.concat([lake.read_parquet(f"curated/patterns/trade_date={d}/patterns.parquet")
                          for d in _days(start, end)], ignore_index=True)
        counts["patterns"] = mysql_sink.upsert(conn, "patterns", pats, mysql_sink.PATTERN_COLS)

        for key in ("market", "kap"):
            rep = (stats or {}).get(key, {}).get("dq_report")
            if rep:
                mysql_sink.record_dq(conn, run_id, rep)
        mysql_sink.record_run(conn, run_id, "load_serving_db", start, end, "success", counts)
    return counts


# --------------------------------------------------------------------------- catch-up
def missing_days(settings: Settings, end: date, max_days: int = 45) -> list[date]:
    """Trading days in the last ``max_days`` (up to ``end``) for which the serving DB holds no
    stock bars - the days the daily run did not happen (stack switched off, a failed run)."""
    start = end - timedelta(days=max_days)
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT trade_date, COUNT(*) FROM market_daily WHERE trade_date BETWEEN %s AND %s "
                    "AND source <> 'instrument' GROUP BY trade_date", (start, end))
        have = dict(cur.fetchall())
    return [d for d in quality.expected_trading_days(start, end)
            if have.get(d, 0) < settings.dq_min_symbols_per_day]


def catch_up_windows(days: list[date], no_data: set[date], max_len: int = 14) -> list[tuple[date, date]]:
    """Group the missing trading days into windows of at most ``max_len`` calendar days. A window
    never spans a trading day without source bars (the market check would reject it)."""
    windows: list[tuple[date, date]] = []
    start = prev = None
    for d in sorted(days):
        gap = any(x in no_data for x in quality.expected_trading_days(prev, d)) if prev else False
        if start is None or gap or (d - start).days >= max_len:
            if start is not None:
                windows.append((start, prev))
            start = d
        prev = d
    if start is not None:
        windows.append((start, prev))
    return windows


def catch_up(settings: Settings, end: date, run_id: str, max_days: int = 45,
             include_end: bool = False) -> dict:
    """Load the trading days the serving DB missed, the way the history itself was built: the
    whole gap as one window (two-week pieces for long gaps), KAP list data only - one request per
    day, no notice texts - scored in bulk by the LLM. A three-week gap takes a few minutes.

    Never raises: today's run must still happen. A day without bars at the source (a holiday
    missing from the calendar, or Yahoo not there yet) is skipped and picked up by a later run."""
    import time
    from dataclasses import replace

    from .kap_live import KapRateLimited

    try:
        days = [d for d in missing_days(settings, end, max_days) if include_end or d < end]
    except Exception as e:  # noqa: BLE001 - e.g. the serving DB is not reachable yet
        return {"error": str(e)[:200]}
    if not days:
        return {"missing": 0, "windows": [], "skipped_no_source_data": [], "failed": {}}
    src = market.extract_market(settings, days[0], days[-1])
    per_day = src.groupby("trade_date")["symbol"].nunique()
    no_data = {d for d in days if per_day.get(d, 0) < settings.dq_min_symbols_per_day}
    fast = replace(settings, kap_fetch_body="none")     # texts are fetched by the normal daily run only

    def load(a: date, b: date, rid: str) -> dict:
        stats = {"market": ingest_market(fast, a, b, rid), "kap": ingest_disclosures(fast, a, b, rid)}
        scored = score_sentiment(fast, a, b, rid)
        detect_patterns(fast, a, b, rid)
        load_serving_db(fast, a, b, rid, stats)
        return {"bars": stats["market"]["rows"], "new_disclosures": stats["kap"]["new"], "scored": scored.get("scored", 0)}

    done, failed = [], {}
    for a, b in catch_up_windows([d for d in days if d not in no_data], no_data):
        rid, key = f"{run_id}__catchup_{a:%Y%m%d}_{b:%Y%m%d}", f"{a}..{b}"
        try:
            try:
                out = load(a, b, rid)
            except KapRateLimited:
                raise
            except Exception as e:  # noqa: BLE001 - e.g. the object store dropping a connection: once more
                log.warning("catch-up %s: %s; retrying once", key, str(e)[:160])
                time.sleep(20)
                out = load(a, b, rid)
            done.append({"window": key, **out})
            log.info("catch-up %s: %s", key, out)
        except KapRateLimited as e:
            failed[key] = str(e)[:200]
            log.warning("catch-up stopped at %s: KAP rate limit; the remaining days wait for the next run", key)
            break
        except Exception as e:  # noqa: BLE001 - keep going: one bad window must not block the others
            failed[key] = str(e)[:200]
            log.warning("catch-up %s failed: %s", key, str(e)[:200])
    return {"missing": len(days), "windows": done, "skipped_no_source_data": sorted(str(d) for d in no_data),
            "failed": failed}


# --------------------------------------------------------------------------- market refresh
def refresh_market(settings: Settings, start: date, end: date, run_id: str) -> dict:
    """Pull Yahoo bars for days after the original history (no-op inside the history)."""
    if settings.market_source != "auto":
        return {"skipped": f"market source is {settings.market_source}"}
    from . import market_refresh

    hist_end = market_refresh.history_last_date(settings)
    if hist_end and end <= hist_end:
        return {"skipped": f"window inside original history (ends {hist_end})"}
    fetch_start = max(start, hist_end + timedelta(days=1)) if hist_end else start
    # top up any gap since the last stored update as well
    last = market_refresh.updates_last_date(settings)
    if last and last + timedelta(days=1) < fetch_start:
        fetch_start = last + timedelta(days=1)
    # new listings: KAP stock codes seen recently that the history does not know yet
    recent = _read_raw_disclosures(Lake(settings), end - timedelta(days=30), end)
    extra = set(recent["symbol"]) if not recent.empty else set()
    return market_refresh.refresh(settings, fetch_start, end, extra_symbols=extra)


# --------------------------------------------------------------------------- social (Grok X search)
def _social_watchlist(settings: Settings, lake: Lake, start: date, end: date) -> list[tuple[str, str | None]]:
    if settings.social_symbols:
        return [(s.strip().upper(), None) for s in settings.social_symbols.split(",") if s.strip()]
    """Half: stocks with the most non-neutral (LLM-scored) disclosures this week; half: most traded.

    Only symbols with market data qualify, which keeps warrants/certificates out.
    """
    mk = market.extract_market(settings, end - timedelta(days=7), end)
    if mk.empty:
        return []
    liquidity = mk.groupby("symbol")["volume_try"].mean().sort_values(ascending=False)
    titles: dict[str, str] = {}
    newsy: list[str] = []
    disc = _read_raw_disclosures(lake, end - timedelta(days=7), end)
    sent = pd.concat([lake.read_parquet_prefix(f"curated/sentiment/published_date={d}/")
                      for d in _days(end - timedelta(days=7), end)], ignore_index=True)
    if not disc.empty and not sent.empty:
        d = disc.merge(sent[["disclosure_id", "label"]], on="disclosure_id")
        d = d[(d["label"] != "neutral") & d["symbol"].isin(liquidity.index)]
        titles = dict(zip(disc["symbol"], disc["company_title"]))
        counts = d.groupby("symbol").size().to_frame("n").join(liquidity.rename("liq"))
        newsy = counts.sort_values(["n", "liq"], ascending=False).index.tolist()
    half = (settings.social_top_n + 1) // 2
    picked = newsy[:half]
    picked += [s for s in liquidity.index if s not in picked][: settings.social_top_n - len(picked)]
    return [(s, titles.get(s)) for s in picked]


def social_sentiment(settings: Settings, start: date, end: date, run_id: str) -> dict:
    import os

    if not os.environ.get("XAI_API_KEY"):
        return {"skipped": "XAI_API_KEY not set"}
    from .sentiment import get_grok
    from .sentiment.grok import GrokError

    lake = Lake(settings)
    grok = get_grok(settings)
    w_start = end - timedelta(days=settings.social_lookback_days)
    rows, errors = [], {}
    for symbol, title in _social_watchlist(settings, lake, start, end):
        try:
            r = grok.social_sentiment(symbol, title, w_start, end)
        except (GrokError, ValueError, KeyError) as e:
            errors[symbol] = str(e)[:200]
            continue
        rows.append({"symbol": symbol, "as_of": end, "window_start": w_start, "window_end": end, **r})
    if rows:
        df = pd.DataFrame(rows)
        lake.put_json(f"curated/social/as_of={end}/{run_id}.json", rows)
        with mysql_sink.connect(settings) as conn:
            mysql_sink.upsert(conn, "social_sentiment", df, mysql_sink.SOCIAL_COLS)
    cost = round(sum(r.get("cost_usd") or 0 for r in rows), 4)
    return {"symbols": len(rows), "errors": errors, "cost_usd": cost}


def market_brief(settings: Settings, start: date, end: date, run_id: str) -> dict:
    import json as _json
    import os

    if not os.environ.get("XAI_API_KEY"):
        return {"skipped": "XAI_API_KEY not set"}
    from .sentiment import get_grok

    mk = market.extract_market(settings, end - timedelta(days=7), end)
    move = None
    if not mk.empty:
        idx = mk.groupby("trade_date")["bist100"].first().dropna().sort_index()
        if len(idx) >= 2:
            move = {"bist100_close": round(float(idx.iloc[-1]), 2),
                    "bist100_change_pct": round(float(idx.iloc[-1] / idx.iloc[-2] - 1) * 100, 2),
                    "date": str(idx.index[-1])}
        day = idx.index[-1] if len(idx) else end
    else:
        day = end
    brief = get_grok(settings).market_brief(day, move)
    Lake(settings).put_json(f"curated/briefs/as_of={day}/{run_id}.json", brief)
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        cur.execute("REPLACE INTO market_briefs (as_of, mood, summary, payload, model, cost_usd) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (day, brief["mood"], brief["summary"], _json.dumps(brief, ensure_ascii=False),
                     brief["model"], brief.get("cost_usd")))
    return {"as_of": str(day), "mood": brief["mood"], "cost_usd": brief.get("cost_usd")}
