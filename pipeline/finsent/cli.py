"""Command line entry point: run pipeline steps without Airflow.

    python -m finsent.cli run --start 2025-10-01 --end 2025-11-21
    python -m finsent.cli analyze "Şirketimiz 50 milyon USD tutarında ihale kazanmıştır."
    python -m finsent.cli patterns --symbol ASELS --start 2025-09-01 --end 2025-11-21
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from datetime import date, datetime

from . import jobs, market, patterns
from .config import get_settings
from .sentiment import get_analyzer


def _d(s: str) -> date:
    return date.fromisoformat(s)


def reset_disclosures(settings, source: str, allow_remote: bool = False) -> dict:
    """Remove disclosures (and everything derived from them) from MySQL and the lake.

    Market data, patterns and DQ history are kept. Delta tables are dropped
    entirely; the lakehouse DAG rebuilds them from the raw zone. A serving database that is
    not this machine's own (the always-on copy's) is refused before connecting.
    """
    from . import mysql_sink
    from .storage import Lake

    mysql_sink.require_local(settings, "reset-disclosures", allow_remote)
    out = {}
    with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
        where = "" if source == "all" else " WHERE source = %s"
        params = () if source == "all" else (source,)
        out["mysql_disclosures"] = cur.execute("DELETE FROM disclosures" + where, params)  # cascades
        cur.execute("DELETE FROM llm_insights")
        cur.execute("DELETE FROM model_evaluations")
        cur.execute("DELETE FROM companies WHERE symbol NOT IN (SELECT DISTINCT symbol FROM disclosures)")
    lake = Lake(settings)
    keys = [k for p in ("raw/kap/", "curated/sentiment/", "delta/") for k in lake.list_keys(p)]
    keys.append("state/kap_dedup_index.json")
    out["lake_objects_deleted"] = lake.delete_keys(keys)
    return out


def backfill_kap(settings, start: date, end: date, scorer: str = "lexicon", chunk_days: int = 14,
                 interval_s: float = 6.0, windows: list[tuple[date, date]] | None = None,
                 rate_limit_wait_s: int = 300, tries: int = 4) -> dict:
    """Pull historical KAP disclosures newest-first in small windows (list data only, no notice
    texts), score them (lexicon by default - free) and load them into the serving DB.

    Safe to stop and restart: dedup skips everything already ingested."""
    import time
    from dataclasses import replace
    from datetime import timedelta

    s = replace(settings, kap_mode="live", kap_fetch_body="none", llm_provider=scorer,
                kap_request_interval_s=interval_s)
    totals = {"windows": 0, "new": 0, "scored": 0, "failed": []}
    log = logging.getLogger("finsent.backfill")
    if windows is None:  # newest first, two-week windows
        windows, b = [], end
        while b >= start:
            a = max(start, b - timedelta(days=chunk_days - 1))
            windows.append((a, b))
            b = a - timedelta(days=1)
    for a, b in windows:
        run_id = f"kap_hist_{a:%Y%m%d}_{b:%Y%m%d}"
        for attempt in range(1, tries + 1):
            try:
                k = jobs.ingest_disclosures(s, a, b, run_id)
                sc = jobs.score_sentiment(s, a, b, run_id) if k["new"] else {"scored": 0}
                # load even when nothing was new: an earlier attempt may have stopped after ingesting
                jobs.load_serving_db(s, a, b, run_id, {"kap": k})
                totals["windows"] += 1
                totals["new"] += k["new"]
                totals["scored"] += sc.get("scored", 0)
                log.info("KAP %s..%s: %d new (total %d)", a, b, k["new"], totals["new"])
                break
            except Exception as e:  # noqa: BLE001 - KAP throttling is expected on long runs
                limited = "rate limit" in str(e).lower() or "429" in str(e)
                log.warning("KAP %s..%s attempt %d failed: %s", a, b, attempt, str(e)[:160])
                if attempt == tries:
                    totals["failed"].append(f"{a}..{b}")
                    log.warning("KAP %s..%s failed", a, b)
                elif limited:
                    time.sleep(rate_limit_wait_s)  # let KAP's window reset before retrying the same range
    return totals


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="finsent")
    sub = ap.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="run the full pipeline for a window")
    run.add_argument("--start", type=_d, required=True)
    run.add_argument("--end", type=_d, required=True)
    run.add_argument("--skip-mysql", action="store_true")

    an = sub.add_parser("analyze", help="score one text")
    an.add_argument("text")

    pt = sub.add_parser("patterns", help="detect patterns for one symbol")
    pt.add_argument("--symbol", required=True)
    pt.add_argument("--start", type=_d, required=True)
    pt.add_argument("--end", type=_d, required=True)

    rs = sub.add_parser("reset-disclosures",
                        help="delete disclosure-derived data (lake + MySQL) so KAP can be re-ingested")
    rs.add_argument("--source", default="sample", help="sample (default) or all")
    rs.add_argument("--yes", action="store_true")
    rs.add_argument("--allow-remote", action="store_true",
                    help="the serving database is the always-on copy's (TLS, FINSENT_TARGET=cloud) and deleting there is meant")

    bk = sub.add_parser("backfill-kap", help="historical KAP disclosures (list data), newest first")
    bk.add_argument("--start", type=_d, required=True)
    bk.add_argument("--end", type=_d, required=True)
    bk.add_argument("--scorer", default="lexicon", choices=["lexicon", "xai", "anthropic"])
    bk.add_argument("--retry-from-log", help="first re-run the windows a previous backfill log reported as failed")

    lk = sub.add_parser("rebuild-lake", help="rewrite the S3 lake from MySQL + market sources (after losing the object store)")
    lk.add_argument("--start", type=_d, required=True)
    lk.add_argument("--end", type=_d, required=True)
    lk.add_argument("--parts", default="market,kap,patterns,index", help="comma list: market,kap,patterns,index")

    ex = sub.add_parser("export-snapshot", help="maintainer: dump serving DB + market files into a release folder")
    ex.add_argument("--out", default="data/snapshot_release")

    sd = sub.add_parser("seed", help="download the newest data-* GitHub release and load MySQL, market files and the lake")
    sd.add_argument("--tag", help="a specific release tag (default: newest data-*)")
    sd.add_argument("--no-lake", action="store_true", help="skip rebuilding the S3 lake")
    sd.add_argument("--keep-downloads", action="store_true")
    sd.add_argument("--from-dir", type=Path, help="load a local export-snapshot folder (e.g. copied with scp) instead of a release")
    sd.add_argument("--allow-remote", action="store_true",
                    help="the serving database is the always-on copy's (TLS, FINSENT_TARGET=cloud) and emptying its tables is meant")

    sub.add_parser("jarvis-push", help="upload a compact snapshot to the Jarvis assistant (JARVIS_URL/JARVIS_TOKEN)")
    kt = sub.add_parser("kap-topics", help="KAP event-type study (reaction and 20-day drift by topic) -> research_results; prices from the local stores, Borsa İstanbul only")
    kt.add_argument("--force", action="store_true", help="write the study also when it has far fewer events than the stored one (refused by default)")
    pt = sub.add_parser("pattern-track", help="what each technical signal did over the next 5 and 20 sessions against the average stock "
                                              "-> research_results 'pattern_track' (#/sinyaller keeps an arrow only where this backs it)")
    pt.add_argument("--force", action="store_true", help="write the record also when it has far fewer signals than the stored one (refused by default)")
    pt.add_argument("--dry-run", action="store_true", help="compute and print the rows; write nothing")
    fn = sub.add_parser("forecast-now", help="the direction forecast with price ranges for the newest stored session -> forecasts (the saved models; "
                                             "trained first when there are none); a day that has its forecasts is left alone")
    fn.add_argument("--day", type=_d, help="another session than the newest in the local price stores")
    fn.add_argument("--retrain", action="store_true", help="train the models again before forecasting (a minute more, 3 GB)")
    fn.add_argument("--force", action="store_true", help="also when the day has its forecasts already (the same rows are written again)")
    ft = sub.add_parser("forecast-train", help="train the direction models on the history up to the newest stored session and redo the range study; "
                                               "writes the model files only, no forecast (the weekly job)")
    ft.add_argument("--day", type=_d, help="train on the history up to this day")
    ft.add_argument("--force-save", action="store_true", help="save the new models also when they look worse than the saved ones (refused by default)")
    gn = sub.add_parser("gold-now", help="the gold and silver price ranges for the newest stored day of gold -> forecasts (five requests; "
                                         "the study is redone when a week behind); a day that has its forecasts is left alone")
    gn.add_argument("--study", action="store_true", help="redo the walk-forward study whatever its age (half a minute)")
    gn.add_argument("--force", action="store_true", help="also when the day has its forecasts already")
    rn = sub.add_parser("research-now", help="the host's research job by hand: forecast, model basket and ranks for a session, old forecasts removed (host_research.nightly)")
    rn.add_argument("--day", type=_d, help="another session than the newest in the local price stores")
    rn.add_argument("--force", action="store_true", help="also when the day has its rows already")
    rn.add_argument("--weekly", action="store_true", help="the weekly job instead: retrain, range study, gold study, KAP topic study (with --force: all of them, whatever their age)")
    sub.add_parser("paper-follow", help="apply today's signals of linked strategies to their paper portfolios (needs the strategy-runner service)")

    mb = sub.add_parser("model-basket", help="score the liquid universe with the walk-forward model; refresh the basket, its evidence and model_scores")
    mb.add_argument("--end", type=_d)
    mb.add_argument("--refit", action="store_true", help="discard the cached yearly models")
    mb.add_argument("--full-history", action="store_true", help="rewrite every score since the first test year")
    mb.add_argument("--no-follow", action="store_true", help="do not place orders for paper portfolios that follow the basket")

    cu = sub.add_parser("catch-up", help="replay the daily steps for trading days the serving DB missed (stack was off)")
    cu.add_argument("--end", type=_d, help="last day to consider (default: today)")
    cu.add_argument("--max-days", type=int, default=45)

    tb = sub.add_parser("takas-backfill", help="historical custody (takas) holdings per broker; resumable, politely spaced")
    tb.add_argument("--start", type=_d, required=True)
    tb.add_argument("--end", type=_d, required=True)
    tb.add_argument("--freq", default="M", choices=["M", "W", "D"], help="last session of each month / week, or every session")
    tb.add_argument("--top", type=int, default=300, help="most traded stocks as of each day")
    tu = sub.add_parser("takas-update", help="fetch the recent sessions that are missing and refresh the serving tables")
    tu.add_argument("--end", type=_d)
    tu.add_argument("--no-serving", action="store_true", help="only fetch into the local store")
    sub.add_parser("takas-status", help="what the local custody store holds")
    sub.add_parser("takas-load", help="(re)load the custody tables of the serving DB from the local store")

    ab = sub.add_parser("akd-backfill", help="broker distribution (who bought and sold) for every finished session of a range; resumable, politely spaced")
    ab.add_argument("--start", type=_d, required=True)
    ab.add_argument("--end", type=_d, required=True)
    au = sub.add_parser("akd-update", help="fetch the recent finished sessions that are missing and refresh the serving tables")
    au.add_argument("--end", type=_d)
    au.add_argument("--no-serving", action="store_true", help="only fetch into the local store")
    am = sub.add_parser("akd-months", help="broker distribution of whole months, one sum per member and month (for the study); resumable")
    am.add_argument("--start", required=True, help="first month, YYYY-MM")
    am.add_argument("--end", required=True, help="last month, YYYY-MM")
    sub.add_parser("akd-status", help="what the local broker-distribution store holds")
    sub.add_parser("akd-load", help="(re)load the broker-distribution tables of the serving DB from the local store")

    wu = sub.add_parser("world-update", help="crypto (Binance spot) and US stocks (S&P 500): new daily bars, then the serving tables; resumable")
    wu.add_argument("--market", default="all", choices=["all", "crypto", "us"])
    wu.add_argument("--full", action="store_true", help="take every history again instead of the new days")
    wu.add_argument("--no-serving", action="store_true", help="only fetch into the local store")
    wl = sub.add_parser("world-load", help="(re)load the two markets into the serving DB from the local store")
    wl.add_argument("--full", action="store_true", help="rewrite every row instead of the new days")
    sub.add_parser("world-status", help="what the local store of the two markets holds")

    lp = sub.add_parser("live-prices", help="the latest delayed quotes into market_live of the serving database (every few minutes on an always-on host)")
    lp.add_argument("--market", default="all", choices=["all", "bist", "us", "crypto", "instrument"])
    lp.add_argument("--dry-run", action="store_true", help="fetch and print, write nothing")
    ac = sub.add_parser("alerts-check", help="every active price/RSI alert against the live prices; the ones that fired recorded in alert_events "
                                             "(add-only; the app tells their owners on their next visit)")
    ac.add_argument("--dry-run", action="store_true", help="print what would fire, write nothing")
    dp = sub.add_parser("daily-prices", help="finished daily bars straight into the serving database, adding only (an always-on host; never cloud-push)")
    dp.add_argument("--market", default="all", choices=["all", "bist", "instrument", "crypto", "us"])
    dp.add_argument("--no-mark", action="store_true", help="do not leave a new data version after adding a day (the copy keeps serving what it kept)")

    kn = sub.add_parser("kap-now", help="today's KAP list -> what is new -> Grok score -> serving DB (every 15 minutes on an always-on host)")
    kn.add_argument("--day", type=_d, help="another day than today")
    kn.add_argument("--force", action="store_true", help="also when the data says the day is not a trading day")
    kd = sub.add_parser("kap-day", help="a day's complete KAP pass (texts, scores, patterns, the last days loaded again); missed days before it as one list-only window")
    kd.add_argument("--day", "--end", dest="day", type=_d, help="the day (default: today)")
    kd.add_argument("--start", type=_d, help="fill every day from here up to the day before --day as one window, list data only")
    kd.add_argument("--fill-days", type=int, help="how far back to look for sessions without a complete pass (default 7; 0: only the day itself)")
    kd.add_argument("--no-texts", action="store_true", help="list data only for the day itself too (a day from the past)")
    kd.add_argument("--no-mark", action="store_true", help="do not leave a new data version")
    sn = sub.add_parser("social-now", help="what X says about the day's watchlist (FINSENT_SOCIAL_TOP_N stocks, one Grok search each)")
    sn.add_argument("--day", type=_d)
    sn.add_argument("--symbols", help="only these stocks, comma-separated, instead of the watchlist")
    sn.add_argument("--force", action="store_true", help="also when the day has its rows already")
    sl = sub.add_parser("social-list", help="which stocks X talks about most: our own candidates, one Grok search, the ranked list (host_social)")
    sl.add_argument("--evening", action="store_true", help="the evening look: the list, then a detailed read of the first FINSENT_SOCIAL_TOP_N stocks")
    sl.add_argument("--dry-run", action="store_true", help="the candidates and the window only: no model is asked, nothing is written")
    sl.add_argument("--force", action="store_true", help="ask X again although the slot holds today's list from X already")
    bn = sub.add_parser("brief-now", help="the day's market brief (one Grok call with web and X search)")
    bn.add_argument("--day", type=_d)
    bn.add_argument("--force", action="store_true", help="also when the session has its brief already")
    hj = sub.add_parser("host", help="a job of the always-on host (scripts/server/finsent-job.sh), its status table, or a check of the target")
    hj.add_argument("job", choices=["live-bist", "live-us", "live-crypto", "live-instrument", "daily-bist", "daily-world", "daily-instrument",
                                    "kap-now", "research", "evening", "follow", "bots", "funds-returns", "funds-reports", "financials", "viop", "x-now",
                                    "gold", "morning", "research-weekly", "watch", "bootstrap", "schema",
                                    "status", "check"])     # host.JOBS, the schema step, and the two that only look
    hj.add_argument("--reprime", action="store_true", help="bootstrap: write the lake's index and last month again from the serving database")
    hj.add_argument("--json", action="store_true", help="status: the figures instead of the table")

    bl = sub.add_parser("bots-live", help="the live bots' daemon: Binance klines by websocket, strategies in a sandbox, Grok for AI bots, "
                                          "weights to the copy when they change (host_live; started every minute by cron, one instance)")
    bl.add_argument("--once-plan", action="store_true", help="ask the copy for the plan once and print the counts; nothing runs or trades")

    sub.add_parser("cloud-init", help="create the tables in the cloud database of the always-on copy (FINSENT_CLOUD_DB_* in .env)")
    cp = sub.add_parser("cloud-push", help="send what changed in the shared tables to the cloud database; safe to stop and run again")
    cp.add_argument("--since", help="only months from YYYY-MM on for now (the recent years first); a later push without it sends the rest")
    cp.add_argument("--tables", help="only these tables, comma-separated")
    cp.add_argument("--dry-run", action="store_true", help="say what would be sent, send nothing")
    cp.add_argument("--allow-drop", action="store_true", help="also remove there the parts this database no longer holds (held back by default)")
    cp.add_argument("--force", action="store_true", help="also replace the parts of which this database holds far fewer rows than were sent (held back by default); "
                                                         "and push although another machine is the writer of the cloud database (refused by default)")
    sub.add_parser("cloud-status", help="what a push would send now and how much the cloud database holds")
    cw = sub.add_parser("cloud-warm", help="have the always-on copy prepare its heavy pages (done after every push; run it after a deploy)")
    cw.add_argument("--url", help="the copy's address; default: FINSENT_CLOUD_URL, else what the copy recorded in its database")
    co = sub.add_parser("cloud-owner-link", help="a one-time sign-in link for the owner on the always-on copy (no mail service needed)")
    co.add_argument("--url", help="the copy's address, e.g. https://finsent-abcd.onrender.com; default: what the copy recorded in its database")
    co.add_argument("--email", required=True, help="the owner's e-mail address (must be in that copy's FINSENT_OWNER_EMAILS)")
    cf = sub.add_parser("cloud-feedback", help="what people wrote on the always-on copy; mark a message or answer it")
    cf.add_argument("--all", action="store_true", help="also the messages marked done")
    cf.add_argument("--mark", type=int, help="the id of the message to change")
    cf.add_argument("--status", help="with --mark: yeni | okundu | tamam")
    cf.add_argument("--reply", help="with --mark: the answer its writer sees (empty text removes it)")

    fr = sub.add_parser("funds-reports", help="fetch a month's fund portfolio reports from KAP (holdings per fund); resumable")
    fr.add_argument("--period", required=True, help="report month, YYYY-MM")
    fr.add_argument("--all", action="store_true", help="also money-market, FX, gold and foreign funds")
    fr.add_argument("--limit", type=int, help="at most this many reports in this run")
    sub.add_parser("funds-tefas", help="refresh the public TEFAS returns table (one request)")
    fx = sub.add_parser("funds-extract", help="extract the text of stored report PDFs that have none yet (several processes)")
    fx.add_argument("--batch", type=int, default=20, help="texts written per transaction (raise it while a download is running)")
    rp = sub.add_parser("funds-reparse", help="run the report parser again over the stored reports")
    rp.add_argument("--unread", action="store_true", help="only the reports that could not be read before")
    rp.add_argument("--dry-run", action="store_true", help="say which (fund, month) readings would change, and keep the store as it is")
    sub.add_parser("funds-recheck", help="ask KAP once more about the disclosures that gave no report (another attachment, the filer's note)")
    fo = sub.add_parser("funds-ocr", help="read the stored reports that are pictures of pages with OCR (needs rapidocr-onnxruntime); then run funds-reparse --unread")
    fo.add_argument("--workers", type=int, default=3, help="processes side by side")
    fo.add_argument("--limit", type=int, help="at most this many files in this run")
    fo.add_argument("--again", type=int, nargs="+", metavar="IDX", help="read these files again although they have an OCR text (after the OCR settings changed)")
    sub.add_parser("funds-custody", help="fetch the period-end custody snapshot of the held stocks that have none")
    fl = sub.add_parser("funds-load", help="(re)load the fund tables of the serving DB from the local store")
    fl.add_argument("--force", action="store_true", help="also when the local store would leave a table clearly smaller than it is (refused by default)")
    fl.add_argument("--returns", action="store_true", help="only the returns table: the rows whose figures moved, nothing else (what the host's funds-returns job writes)")
    fl.add_argument("--months", action="store_true", help="only the report months the store holds, fund by fund; older months and other funds stay (the host's funds-reports job)")
    fl.add_argument("--since", help="with --months: the first month written, YYYY-MM (default: funds.HOST_FROM)")
    fl.add_argument("--dry-run", action="store_true", help="only with --months (and without --returns): compare and say what would be written, write nothing")
    fa = sub.add_parser("funds-restate", help="bring the serving holdings' lot restatement (adj) up to the bonus issues and splits seen since their month was loaded")
    fa.add_argument("--dry-run", action="store_true", help="say which rows would change, write nothing")
    sub.add_parser("funds-status", help="what the local fund store holds")

    fb = sub.add_parser("financials-backfill", help="companies' financial statements (İş Yatırım for BIST, SEC for US) into the local store; resumable, politely spaced")
    fb.add_argument("--market", default="bist", choices=["bist", "us"])
    fb.add_argument("--symbols", help="comma-separated; default: every symbol of the market with recent bars in the serving database")
    fb.add_argument("--years", type=int, default=5, help="quarters of this many years (BIST); US company facts hold the whole history")
    fb.add_argument("--budget", type=int, default=3000, help="at most this many requests in this run")
    fb.add_argument("--load", action="store_true", help="then write the store into the serving database (what the host's financials job does)")
    sub.add_parser("financials-load", help="write the financial statements of the local store into the serving database (new and changed only)")
    sub.add_parser("financials-status", help="what the local financial statements store holds")

    vb = sub.add_parser("viop-backfill", help="Borsa İstanbul's VİOP bulletins (futures and options, end of day) of past sessions into the local store; "
                                              "one request a session, 3 s apart; resumable")
    vb.add_argument("--start", type=_d, help="the first session (default: two years back, never before 2021-01-04)")
    vb.add_argument("--end", type=_d, help="the last session (default: yesterday)")
    vb.add_argument("--budget", type=int, default=600, help="at most this many requests in this run")
    vb.add_argument("--load", action="store_true", help="then write what was stored into the serving database (what the host's viop job does)")
    vb.add_argument("--no-mark", action="store_true", help="with --load: leave no data version and no owed mark")
    vl = sub.add_parser("viop-load", help="write the VİOP sessions of the local store into the serving database (what changed only); no request")
    vw = vl.add_mutually_exclusive_group()
    vw.add_argument("--days", type=int, default=5, help="the newest stored sessions derived and compared again (default 5)")
    vw.add_argument("--all", action="store_true", help="every stored session (after a parser fix)")
    vl.add_argument("--force", action="store_true", help="write every row of those sessions, also what did not change")
    vl.add_argument("--no-mark", action="store_true", help="leave no data version and no owed mark")
    vi = sub.add_parser("viop-import", help="VİOP bulletin files at hand (viop_YYYYMMDD.csv) into the local store, checked as if fetched; no request")
    vi.add_argument("files", nargs="+", help="the files")
    vi.add_argument("--load", action="store_true", help="then write them into the serving database")
    vi.add_argument("--no-mark", action="store_true", help="with --load: leave no data version and no owed mark")
    sub.add_parser("viop-status", help="what the local VİOP store holds, and the newest session in the serving database")

    args = ap.parse_args(argv)
    settings = get_settings()

    if args.cmd.startswith("funds-"):
        from . import funds
        if args.cmd == "funds-reports":
            out = funds.update(settings, args.period, everything=args.all, limit=args.limit)
        elif args.cmd == "funds-tefas":
            out = funds.refresh_tefas(settings)
        elif args.cmd == "funds-extract":
            out = funds.extract_texts(settings, batch=args.batch)
        elif args.cmd == "funds-reparse":
            out = funds.reparse(settings, only_unread=args.unread, dry_run=args.dry_run)
        elif args.cmd == "funds-recheck":
            out = funds.recheck(settings)
        elif args.cmd == "funds-ocr":
            out = funds.ocr_scans(settings, workers=args.workers, limit=args.limit, again=args.again)
        elif args.cmd == "funds-restate":
            out = funds.restate_serving(settings, dry_run=args.dry_run)
            if out.get("updated"):
                from . import host
                host.mark_pending(settings, "funds-restate")
        elif args.cmd == "funds-custody":
            out = funds.fill_custody(settings)
        elif args.cmd == "funds-load":
            # only the months load knows a dry run: without --months this would be the full rebuild (or the
            # returns write), a real write under a flag that promises none
            if args.dry_run and (not args.months or args.returns):
                ap.error("funds-load --dry-run works only with --months, and not with --returns")
            if args.returns or args.months:           # the additive writes of the always-on host; the full rebuild is the default
                out = {}
                if args.returns:
                    out["returns"] = funds.load_returns(settings)
                if args.months:
                    out["months"] = funds.load_months(settings, args.since or funds.HOST_FROM, dry_run=args.dry_run)
                if any(part.get("wrote") for part in out.values()):      # as the host's jobs do: the next data version shows it
                    from . import host
                    host.mark_pending(settings, "funds-load")
            else:
                out = funds.load_serving_db(settings, force=args.force)
        else:
            out = funds.status(settings)
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return

    if args.cmd.startswith("financials-"):
        from . import financials
        if args.cmd == "financials-backfill":
            if args.symbols:
                symbols = sorted({x.strip().upper() for x in args.symbols.split(",") if x.strip()})
            else:
                from . import host_financials
                bist, us, _filers = host_financials.serving_inputs(settings, date.today())
                symbols = bist if args.market == "bist" else us
            out = financials.backfill(settings, args.market, symbols, years=args.years, budget=args.budget)
            if args.load:
                out["load"] = financials.load_serving(settings)
        elif args.cmd == "financials-load":
            out = financials.load_serving(settings)
        else:
            out = financials.status(settings)
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return

    if args.cmd.startswith("viop-"):
        from . import host_viop, viop
        load = None                                    # (days, newest): the sessions written into the serving database afterwards
        if args.cmd == "viop-backfill":
            out = viop.backfill(settings, start=args.start, end=args.end, budget=args.budget)
            if args.load:
                load = (out.get("stored") or [], viop.RELOAD_DAYS)
        elif args.cmd == "viop-import":
            out = viop.import_files(settings, args.files)
            if args.load:
                load = (out["stored"], viop.RELOAD_DAYS)
        elif args.cmd == "viop-load":
            if args.all:
                conn = viop.connect(settings)
                try:
                    newest = len(viop.held_days(conn))
                finally:
                    conn.close()
            else:
                newest = args.days
            load, out = ([], newest), {}
        else:
            out = viop.status(settings)
        if load is not None:
            with viop.store_lock(settings):            # not beside the host's job or another run by hand
                res = viop.load_serving(settings, days=load[0], newest=load[1], force=getattr(args, "force", False))
            if args.cmd == "viop-load":
                out = res
            else:
                out["load"] = res
            if not args.no_mark:
                host_viop.publish(out, settings, res)
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return

    if args.cmd.startswith("world-"):
        from . import world
        if args.cmd == "world-update":
            markets = world.MARKETS if args.market == "all" else (args.market,)
            out = world.run(settings, markets, full=args.full, serving=not args.no_serving)
        elif args.cmd == "world-load":
            out = world.load_serving_db(settings, full=args.full)
        else:
            out = world.status(settings)
        print(json.dumps(out, indent=2, default=str))
        return

    if args.cmd in ("kap-now", "kap-day", "social-now", "brief-now", "host"):
        from . import host
        try:
            if args.cmd == "kap-now":
                out = host.kap_now(settings, args.day, force=args.force)
            elif args.cmd == "kap-day":
                out = host.kap_day(settings, args.day, start=args.start, texts=not args.no_texts,
                                   **({} if args.fill_days is None else {"fill_days": args.fill_days}))
                if out.get("changed") and not args.no_mark:
                    from .storage import Lake
                    out["data_version"] = host.mark_now(settings, Lake(settings))
            elif args.cmd == "social-now":
                out = host.social_now(settings, args.day, symbols=args.symbols, force=args.force)
            elif args.cmd == "brief-now":
                out = host.brief_now(settings, args.day, force=args.force)
            elif args.job == "status":
                st = host.status(settings)
                print(json.dumps(st, default=str, ensure_ascii=False) if args.json else host.status_text(st))
                return
            elif args.job == "check":           # can the target be reached, and what does it hold (dates only)
                from . import mysql_sink
                with mysql_sink.connect(settings) as conn:
                    out = {"ok": True, **host.target_state(conn)}
            elif args.job == "schema":          # the tables schema.sql has and the serving database lacks (never an ALTER)
                from . import mysql_sink
                with mysql_sink.connect(settings) as conn:
                    out = {"ok": True, **host.ensure_schema(conn)}
            elif args.job == "bootstrap":
                out = host.bootstrap(settings, reprime=args.reprime)
            else:
                out = host.run_job(args.job, settings)
        except Exception as exc:  # noqa: BLE001 - the scheduler reads the last line: a failure is one too
            logging.getLogger("finsent.host").exception("%s failed", args.cmd if args.cmd != "host" else args.job)
            print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}, ensure_ascii=False))
            raise SystemExit(1)
        if args.cmd == "host":                  # this machine's clock against the sources the job asked anyway (no request of its own)
            from . import timecheck
            timecheck.annotate(out)
            timecheck.save()
        print(json.dumps(host.brief(out), default=str, ensure_ascii=False))         # one line: a log reads as one entry a run
        if out.get("ok") is False or out.get("errors"):
            raise SystemExit(2)
        return

    if args.cmd == "bots-live":
        import os

        from . import host_live
        host_live.setup_logging(None if args.once_plan else os.environ.get("FINSENT_LIVE_LOG"))
        out = host_live.run(settings, plan_only=args.once_plan)
        print(json.dumps(out, default=str, ensure_ascii=False))         # one line: the wrapper keeps it as the status
        if out.get("ok") is False:
            raise SystemExit(2)
        return

    if args.cmd == "social-list":
        from . import host_social
        out = host_social.run(settings, datetime.now(), "evening" if args.evening else "noon", reads=args.evening,
                              force=args.force, dry_run=args.dry_run)
        print(json.dumps(out, default=str, ensure_ascii=False, indent=2 if args.dry_run else None))
        if out.get("ok") is False:
            raise SystemExit(2)
        return

    if args.cmd == "live-prices":
        from . import live
        out = live.run(settings, live.MARKETS if args.market == "all" else (args.market,), dry_run=args.dry_run)
        print(json.dumps(out, default=str, ensure_ascii=False))         # one line: a cron log reads as one entry a run
        if not out["ok"]:
            raise SystemExit(2)
        return

    if args.cmd == "alerts-check":
        from . import alerts
        print(json.dumps(alerts.run(settings, dry_run=args.dry_run), default=str, ensure_ascii=False))
        return

    if args.cmd == "daily-prices":
        from . import daily
        out = daily.run(settings, daily.MARKETS if args.market == "all" else (args.market,), mark=not args.no_mark)
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        if not out["ok"]:
            raise SystemExit(2)
        return

    if args.cmd.startswith("cloud-"):
        from . import cloud
        try:
            if args.cmd == "cloud-init":
                out = cloud.init(settings)
            elif args.cmd == "cloud-owner-link":
                try:
                    out = cloud.owner_link(args.url, args.email)
                except ValueError as exc:
                    raise SystemExit(str(exc))
            elif args.cmd == "cloud-feedback":
                try:
                    out = cloud.feedback(everything=args.all, mark=args.mark, status=args.status, reply=args.reply)
                except ValueError as exc:
                    raise SystemExit(str(exc))
            elif args.cmd == "cloud-warm":
                try:
                    out = cloud.warm(args.url)
                except ValueError as exc:
                    raise SystemExit(str(exc))
            elif args.cmd == "cloud-push":
                out = cloud.push(settings, tables=[t.strip() for t in args.tables.split(",")] if args.tables else None,
                                 since=args.since, dry_run=args.dry_run, allow_drop=args.allow_drop, force=args.force)
            else:
                out = cloud.status(settings)
        except cloud.NotWriter as exc:          # the always-on host is the writer now: the reason, then what to do in the owner's language
            raise SystemExit(f"{exc}\n\n{cloud.NOT_WRITER_HINT}")
        except (cloud.NotConfigured, cloud.Refused) as exc:
            raise SystemExit(str(exc))
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return

    if args.cmd.startswith("takas-"):
        from . import takas
        if args.cmd == "takas-backfill":
            out = takas.backfill(settings, args.start, args.end, args.freq, args.top)
        elif args.cmd == "takas-update":
            out = takas.update(settings, args.end) if args.no_serving else takas.run(settings, args.end)
        elif args.cmd == "takas-load":
            out = takas.load_serving_db(settings, everything=True)
        else:
            out = takas.status(settings)
        print(json.dumps(out, indent=2, default=str))
        return

    if args.cmd.startswith("akd-"):
        from . import akd
        if args.cmd == "akd-backfill":
            out = akd.backfill(settings, args.start, args.end)
        elif args.cmd == "akd-months":
            out = akd.months(settings, args.start, args.end)
        elif args.cmd == "akd-update":
            out = akd.update(settings, args.end) if args.no_serving else akd.run(settings, args.end)
        elif args.cmd == "akd-load":
            out = akd.load_serving_db(settings, everything=True)
        else:
            out = akd.status(settings)
        print(json.dumps(out, indent=2, default=str))
        return

    if args.cmd == "model-basket":
        from . import alpha
        out = alpha.run(settings, args.end, refit=args.refit, full_history=True if args.full_history else None)
        if not args.no_follow:
            from . import basket_follow
            out["follow"] = basket_follow.run()
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        return
    if args.cmd == "catch-up":
        end = args.end or date.today()
        run_id = f"cli__{datetime.now():%Y%m%dT%H%M%S}"
        refreshed = jobs.refresh_market(settings, end, end, run_id)   # top up the Yahoo bars first
        out = {"refresh": {k: v for k, v in refreshed.items() if k != "missing_symbols"},
               **jobs.catch_up(settings, end, run_id, args.max_days, include_end=True)}
        print(json.dumps(out, indent=2, default=str))
        return
    if args.cmd == "kap-topics":
        from .kap_topics import run as kap_topics_run
        print(json.dumps(kap_topics_run(settings, force=args.force), indent=2, default=str))
        return
    if args.cmd == "pattern-track":
        from .pattern_track import run as pattern_track_run
        print(json.dumps(pattern_track_run(settings, force=args.force, dry_run=args.dry_run), indent=2, default=str))
        return
    if args.cmd in ("forecast-now", "forecast-train", "gold-now", "research-now"):
        from . import host_research
        now = datetime.now()
        if args.cmd == "research-now":
            out = host_research.weekly(settings, now, force=args.force) if args.weekly else host_research.nightly(settings, now, day=args.day, force=args.force)
        elif args.cmd == "gold-now":
            out = host_research.gold(settings, now, force=args.force, study=args.study)
        else:
            day = args.day or host_research.newest_session(settings, now.date())
            if day is None:
                raise SystemExit("finsent: the local price stores hold no whole session in the last days: nothing to forecast from")
            if args.cmd == "forecast-train":
                out = {"ok": True, "day": str(day), "models": host_research._train(settings, day, force=True, force_save=args.force_save),
                       "ranges": host_research._ranges(settings, day, force=True)}
            else:
                out = {"ok": True, "day": str(day), "forecast": host_research.forecast_step(settings, day, force=args.force, retrain=args.retrain)}
                written = out["forecast"].pop("_written", [])
                if out["forecast"].get("wrote"):
                    from . import host
                    host.mark_pending(settings, "forecast-now")
                    out["prune"] = host_research.prune_step(settings, written, day)
            out["ok"] = not any(isinstance(v, dict) and v.get("ok") is False for v in out.values())
        print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
        if out.get("ok") is False:
            raise SystemExit(2)
        return
    if args.cmd == "paper-follow":
        from .paper_follow import run as follow
        print(json.dumps(follow(), indent=2, default=str))
        return
    if args.cmd == "jarvis-push":
        from .jarvis_push import push
        print(json.dumps(push(settings), indent=2, default=str))
        return
    if args.cmd == "export-snapshot":
        from .snapshot import export
        print(json.dumps(export(settings, Path(args.out)), indent=2))
        return
    if args.cmd == "seed":
        from .snapshot import seed
        from .mysql_sink import NotLocal
        try:
            print(json.dumps(seed(settings, tag=args.tag, lake=not args.no_lake, keep_downloads=args.keep_downloads,
                                             from_dir=args.from_dir, allow_remote=args.allow_remote),
                             indent=2, default=str))
        except NotLocal as exc:
            raise SystemExit(f"finsent: {exc}")
        return
    if args.cmd == "rebuild-lake":
        from .lake_rebuild import rebuild
        print(json.dumps(rebuild(settings, args.start, args.end, parts=tuple(args.parts.split(","))), indent=2))
        return

    if args.cmd == "backfill-kap":
        import re
        from datetime import timedelta
        wins = []
        if args.retry_from_log:
            text = open(args.retry_from_log, encoding="utf-8", errors="ignore").read()
            done = set(re.findall(r"KAP (\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d): \d+ new", text))
            failed = set(re.findall(r"KAP (\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)(?: attempt \d+)? failed", text)) - done
            wins += sorted(((_d(a), _d(b)) for a, b in failed), reverse=True)
        b = args.end
        while b >= args.start:
            a = max(args.start, b - timedelta(days=13))
            wins.append((a, b))
            b = a - timedelta(days=1)
        print(json.dumps(backfill_kap(settings, args.start, args.end, args.scorer, windows=wins), indent=2, default=str))
    elif args.cmd == "reset-disclosures":
        if not args.yes:
            raise SystemExit("refusing without --yes")
        from .mysql_sink import NotLocal
        try:
            print(json.dumps(reset_disclosures(settings, args.source, allow_remote=args.allow_remote), indent=2))
        except NotLocal as exc:
            raise SystemExit(f"finsent: {exc}")
    elif args.cmd == "analyze":
        print(get_analyzer(settings).analyze(args.text).model_dump_json(indent=2))
    elif args.cmd == "patterns":
        from datetime import timedelta
        hist = market.extract_market(settings, args.start - timedelta(days=120), args.end, [args.symbol])
        out = patterns.detect_patterns(hist, only_from=args.start)
        print(out.to_string(index=False))
    elif args.cmd == "run":
        run_id = f"cli__{datetime.now():%Y%m%dT%H%M%S}"
        stats = {
            "market": jobs.ingest_market(settings, args.start, args.end, run_id),
            "kap": jobs.ingest_disclosures(settings, args.start, args.end, run_id),
        }
        stats["sentiment"] = jobs.score_sentiment(settings, args.start, args.end, run_id)
        stats["patterns"] = jobs.detect_patterns(settings, args.start, args.end, run_id)
        if not args.skip_mysql:
            stats["serving"] = jobs.load_serving_db(settings, args.start, args.end, run_id, stats)
        for s in stats.values():
            s.pop("dq_report", None)
        print(json.dumps(stats, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
