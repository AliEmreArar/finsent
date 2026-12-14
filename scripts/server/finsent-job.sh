#!/usr/bin/env bash
# scripts/server/finsent-job.sh <job>: one scheduled job of the always-on host, run from cron.
#
#     scripts/server/finsent-job.sh live-bist
#     scripts/server/finsent-job.sh evening
#     scripts/server/finsent-job.sh bootstrap          # once, on a new target
#     scripts/server/finsent-job.sh evening --if-not-done    # a second try: only when today's run did not do its work
#
# Jobs (what each does is in pipeline/finsent/host.py; when each runs is in crontab.txt):
#   live-bist  live-us  live-crypto  live-instrument    the latest delayed quotes (market_live)
#   daily-bist                                          the finished session's bars, and the index's
#   daily-world                                         crypto and US daily bars, then the warm-up
#   daily-instrument                                    metals' and currencies' daily bars, once their day has ended in New York
#   kap-now                                             today's KAP disclosures, scored (every day of the week)
#   research                                            the direction forecast with its ranges and the model basket (predict only)
#   evening                                             the day's complete KAP pass, patterns, broker distribution, X, the brief
#   follow                                              the copy trades the portfolios that follow the model basket
#   bots                                                people's strategies trade their own Binance accounts (sandboxed here, traded by the copy)
#   bots-live                                           the live bots' daemon (1 s to 4 h bars, AI bots): started every minute, runs
#                                                       until stopped; no time limit; a no-op while it runs (host_live.py)
#   funds-returns  funds-reports                        the funds' return table; newly filed fund reports
#   financials                                          companies' newly filed financial statements (İş Yatırım, SEC)
#   viop                                                Borsa İstanbul's futures and options bulletin of the day (VİOP, end of day)
#   x-now                                               which stocks X talks about most (one call)
#   gold                                                the gold and silver forecast
#   morning                                             custody of the previous session, broker distribution once more, then the warm-up
#   research-weekly                                     the weekly retrain and the studies
#   watch                                               freshness and job results for the app's system page; the writer's heartbeat
#   bootstrap                                           first run on a new target; safe to run again
#
# What this wrapper adds:
#   - the environment (env.sh): the target is the cloud database when ~/.finsent-cloud.env exists,
#     the local development MySQL otherwise. This host only ever adds rows: it never runs cloud-push.
#   - on the local target only the jobs that cost nothing and ask no feed run (live-*, daily-*,
#     research, research-weekly, gold, watch): kap-now, evening, morning, x-now, funds-returns,
#     funds-reports, financials, viop, follow and bots (the paid model, KAP, the custody and broker
#     feed, TEFAS, İş Yatırım, SEC or Borsa İstanbul, the copy) are skipped unless FINSENT_LOCAL_ALL_JOBS=1.
#   - one run of a job at a time (a second one leaves at once), and one stream of requests per
#     outside source: jobs that ask the same source wait for each other's lock. "models" is not a
#     source: it keeps the jobs apart that load the whole price history into memory. The job is
#     told which locks it holds (FINSENT_LOCK_FDS) and may give one back when it is done with that
#     source (host.release_lock: the evening job frees KAP after its KAP pass).
#   - an order where one job feeds the next: research waits for a daily-bist that is still running,
#     evening for both, gold and morning for daily-instrument (AFTER in the table below).
#   - a time limit, a log (~/finsent-data/logs/<job>.log, one older file kept) and the last result
#     (~/finsent-data/status/<job>.json: start, end, seconds, exit code, the job's one-line summary).
# Exit code: the job's own (0 fine, 2 a part failed or a source said to slow down, 1 an error),
# 124 when the time limit ended it, 0 when another run of the same job was still going or the job
# is not for this target.
# Secrets are never written to the log or the status file by this script.
set -u
umask 077       # logs, status files, the lake and the stores are the owner's alone (an error text can name the database host)
JOB="${1:-}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# job -> the sources it asks (their locks), how long to wait for each, the time limit (seconds).
# Every job names its locks in ONE order (kap, feed, tefas, yahoo, binance, models), so two jobs
# can never each hold the lock the other waits for. financials takes none: no other job asks
# İş Yatırım or SEC, and its own run lock keeps it to one stream of requests (it reads the KAP
# filings kap-now stored, it does not ask KAP). viop takes yahoo for its one request of BIST 30's close
# and gives it back right after (host.release_lock); no other job asks Borsa İstanbul's site.
# AFTER: the jobs that feed this one. When one of them is still running at this job's hour, this
# start waits for it to end (up to WAIT seconds each) and then runs whatever happened: the hours in
# crontab.txt leave a few minutes between them, and a slow evening must not make a forecast from
# yesterday's bars.
AFTER=""
DAEMON=0        # bots-live: a daemon, not a job; no time limit, quiet while it runs (it is started again every minute)
case "$JOB" in
    live-bist|live-us)   LOCKS="yahoo";               WAIT=120; LIMIT=300 ;;
    live-instrument)     LOCKS="yahoo";               WAIT=120; LIMIT=120 ;;
    live-crypto)         LOCKS="binance";             WAIT=60;  LIMIT=120 ;;
    daily-bist)          LOCKS="yahoo";               WAIT=900; LIMIT=1800 ;;
    daily-world)         LOCKS="yahoo binance";       WAIT=900; LIMIT=3600 ;;
    daily-instrument)    LOCKS="yahoo";               WAIT=300; LIMIT=600 ;;
    kap-now)             LOCKS="kap";                 WAIT=60;  LIMIT=840 ;;
    research)            LOCKS="models";              WAIT=900; LIMIT=1800; AFTER="daily-bist" ;;
    evening)             LOCKS="kap feed";            WAIT=900; LIMIT=5400; AFTER="daily-bist research" ;;
    follow)              LOCKS="";                    WAIT=600; LIMIT=900;  AFTER="research" ;;
    bots)                LOCKS="";                    WAIT=1800; LIMIT=1800; AFTER="daily-world" ;;
    funds-returns)       LOCKS="tefas";               WAIT=120; LIMIT=600 ;;
    funds-reports)       LOCKS="kap feed";            WAIT=900; LIMIT=9000 ;;
    financials)          LOCKS="";                    WAIT=0;   LIMIT=3600 ;;
    viop)                LOCKS="yahoo";               WAIT=300; LIMIT=1800 ;;
    x-now)               LOCKS="";                    WAIT=0;   LIMIT=900 ;;
    gold)                LOCKS="yahoo models";        WAIT=300; LIMIT=900;  AFTER="daily-instrument" ;;
    morning)             LOCKS="feed";                WAIT=900; LIMIT=7200; AFTER="daily-instrument gold" ;;
    research-weekly)     LOCKS="yahoo models";        WAIT=900; LIMIT=3600 ;;
    watch)               LOCKS="";                    WAIT=0;   LIMIT=60 ;;
    bootstrap)           LOCKS="kap yahoo binance";   WAIT=60;  LIMIT=3600 ;;
    bots-live)           DAEMON=1; LOCKS=""; WAIT=0; LIMIT=0 ;;
    *) echo "usage: $(basename "$0") <job> [--if-not-done]" >&2
       echo "jobs: live-bist live-us live-crypto live-instrument daily-bist daily-world daily-instrument kap-now research evening" >&2
       echo "      follow bots bots-live funds-returns funds-reports financials viop x-now gold morning research-weekly watch" >&2
       echo "      bootstrap" >&2
       exit 64 ;;
esac

# for a test or a one-off run by hand: FINSENT_JOB_WAIT / FINSENT_JOB_LIMIT (seconds) in place of the job's own
WAIT="${FINSENT_JOB_WAIT:-$WAIT}"
LIMIT="${FINSENT_JOB_LIMIT:-$LIMIT}"

# shellcheck disable=SC1091
. "$HERE/env.sh" || exit 1
LOG="$FINSENT_DATA/logs/$JOB.log"
STATUS="$FINSENT_STATUS_DIR/$JOB.json"
MAX_LOG_BYTES=$((5 * 1024 * 1024))

stamp() { date '+%Y-%m-%d %H:%M:%S'; }
note() { echo "$(stamp) [$JOB] $*" >> "$LOG"; }

# the log does not grow without bound: past the limit it becomes <job>.log.1 (the one before that is dropped)
if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG" 2>/dev/null || echo 0)" -gt "$MAX_LOG_BYTES" ]; then
    mv -f "$LOG" "$LOG.1"
fi

# "--if-not-done": the second crontab line of a once-a-day job. It leaves at once when today's run
# did its work, or a source told it to stop; otherwise (the host was off, the database could not be
# reached, the time limit, a part that raised an error) it is the day's second try. The rule is
# host.finished_today; when it cannot be asked, the job runs (every job is safe to repeat).
case "${2:-}" in
    "") ;;
    --if-not-done)
        if (cd "$FINSENT_REPO/pipeline" && "$FINSENT_PY" -c '
import json, sys
from datetime import date
from finsent import host
try:
    status = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):
    status = None
sys.exit(0 if host.finished_today(status, date.today()) else 1)' "$STATUS") 2>> "$LOG"; then
            exit 0
        fi
        note "today's run did not do its work: a second try" ;;
    *) echo "unknown option: $2 (the only one is --if-not-done)" >&2; exit 64 ;;
esac

# one run of this job at a time
exec {own}>"$FINSENT_DATA/locks/job-$JOB.lock"
if ! flock -n "$own"; then
    [ "$DAEMON" = 1 ] || note "still running from an earlier start: this start leaves"     # the daemon: every minute, so not noted
    exit 0
fi

START="$(stamp)"
T0=$(date +%s)
OUT="$(mktemp "$FINSENT_DATA/logs/.$JOB.XXXXXX")"
trap 'rm -f "$OUT"' EXIT

finish() {      # finish <exit code> <result>: the status file, written whole or not at all
    local code="$1" result="$2"
    FJ_JOB="$JOB" FJ_START="$START" FJ_END="$(stamp)" FJ_SECONDS="$(( $(date +%s) - T0 ))" FJ_CODE="$code" FJ_RESULT="$result" \
    FJ_OUT="$OUT" FJ_STATUS="$STATUS" "$FINSENT_PY" - <<'PY' 2>> "$LOG"
import json, os
e = os.environ
lines = [l.strip() for l in open(e["FJ_OUT"], encoding="utf-8", errors="replace").read().splitlines() if l.strip()]
summary = None
if lines:
    try:
        summary = json.loads(lines[-1])
    except ValueError:
        summary = lines[-1][:300]
status = {"job": e["FJ_JOB"], "target": e.get("FINSENT_TARGET"), "start": e["FJ_START"], "end": e["FJ_END"],
          "seconds": int(e["FJ_SECONDS"]), "exit": int(e["FJ_CODE"]), "result": e["FJ_RESULT"], "summary": summary}
tmp = e["FJ_STATUS"] + ".part"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(status, f, ensure_ascii=False, indent=1)
os.replace(tmp, e["FJ_STATUS"])
PY
    [ "${QUIET:-0}" = 1 ] || note "end: $result (exit $code, $(( $(date +%s) - T0 )) s)"
    exit "$code"
}

# On the local development database only the free jobs run by default: prices (live-*, daily-*),
# and what is computed from the local stores alone (research, research-weekly, gold, watch). The
# others call the paid model, ask KAP, the custody and broker feed, TEFAS, İş Yatırım, SEC or Borsa İstanbul, or drive the copy:
# that is for the cloud target, where the rows are shown to people. FINSENT_LOCAL_ALL_JOBS=1 (in
# .env or the environment) runs every job here too. bootstrap is started by hand and is not held back.
if [ "$FINSENT_TARGET" != "cloud" ] && [ "${FINSENT_LOCAL_ALL_JOBS:-0}" != "1" ]; then
    case "$JOB" in
        kap-now|evening|morning|x-now|funds-returns|funds-reports|financials|viop|follow|bots)
            echo '{"ok": true, "skipped": "the target is the local development database: this job runs only on the cloud target (FINSENT_LOCAL_ALL_JOBS=1 runs every job)"}' > "$OUT"
            finish 0 skipped ;;
    esac
fi

# The jobs that feed this one: wait for a run of theirs that is still going. Their own run lock is
# taken and given straight back, so a job that is not running costs nothing; for that instant a
# start of the other job would leave ("still running"), which is why a job and one that waits
# for it never share a minute in crontab.txt (tested).
for other in $AFTER; do
    if ! flock -w "$WAIT" "$FINSENT_DATA/locks/job-$other.lock" true; then
        note "$other was still running after $WAIT s: this job starts without waiting longer"
    fi
done

# One stream of requests per source. The descriptors stay open in the job (a lock belongs to the
# open file, which the job inherits), and FINSENT_LOCK_FDS names them ("kap:10 feed:11"): a job
# that is done with a source long before it ends gives that lock back itself (host.release_lock).
# Everything still held is freed when this script and the job have ended.
FINSENT_LOCK_FDS=""
for name in $LOCKS; do
    exec {fd}>"$FINSENT_DATA/locks/source-$name.lock"
    if ! flock -w "$WAIT" "$fd"; then
        note "the $name lock was busy for $WAIT s: this run is skipped"
        echo '{"ok": true, "skipped": "another job was using the same source"}' > "$OUT"
        finish 0 busy
    fi
    FINSENT_LOCK_FDS="$FINSENT_LOCK_FDS$name:$fd "
done
export FINSENT_LOCK_FDS FINSENT_JOB="$JOB"

# The live bots' daemon (pipeline/finsent/host_live.py): it runs until it is stopped, so it gets no time limit, and
# it writes its own size-capped log (FINSENT_LIVE_LOG; this script rotates logs only when a job starts). Started
# every minute by cron; while it runs, the run lock above makes that a silent no-op. Only on the cloud target (it
# drives the copy). ~/finsent-data/bots-live.off keeps it from starting (and makes a running one exit within a minute).
if [ "$DAEMON" = 1 ]; then
    QUIET=1
    if [ -e "$FINSENT_DATA/bots-live.off" ]; then
        echo '{"ok": true, "skipped": "bots-live.off exists"}' > "$OUT"
        finish 0 skipped
    fi
    if [ "$FINSENT_TARGET" = "cloud" ] || [ "${FINSENT_LOCAL_ALL_JOBS:-0}" = "1" ]; then :; else
        echo '{"ok": true, "skipped": "the target is the local development database: the live bots run only on the cloud target"}' > "$OUT"
        finish 0 skipped
    fi
    QUIET=0
    note "start (target: $FINSENT_TARGET)"
    cd "$FINSENT_REPO/pipeline" || finish 1 failed
    # stderr (a crash's traceback) to a file of its own, started afresh each run: the log is renamed by the daemon's
    # own rotation, and a descriptor held for days would end up writing into the removed old file
    FINSENT_LIVE_LOG="$LOG" "$FINSENT_PY" -m finsent.cli bots-live > "$OUT" 2> "$FINSENT_DATA/logs/bots-live.err"
    CODE=$?
    cat "$OUT" >> "$LOG"
    [ -s "$FINSENT_DATA/logs/bots-live.err" ] && tail -n 20 "$FINSENT_DATA/logs/bots-live.err" >> "$LOG"
    [ "$CODE" = 0 ] && finish 0 ok
    finish "$CODE" failed
fi

note "start (target: $FINSENT_TARGET)"
cd "$FINSENT_REPO/pipeline" || finish 1 failed
# the job's log lines (stderr) go to the log as they come; its answer (stdout, one JSON line) is kept for the status file
timeout --signal=TERM --kill-after=30 "$LIMIT" "$FINSENT_PY" -m finsent.cli host "$JOB" > "$OUT" 2>> "$LOG"
CODE=$?
cat "$OUT" >> "$LOG"
case "$CODE" in
    0)       finish 0 ok ;;
    124|137) echo "{\"ok\": false, \"error\": \"ended by the time limit of $LIMIT s\"}" > "$OUT"; finish 124 timeout ;;
    *)       finish "$CODE" failed ;;
esac
