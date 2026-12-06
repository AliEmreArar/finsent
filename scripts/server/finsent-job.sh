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
#   kap-now                                             today's KAP disclosures, scored
#   evening                                             the day's complete KAP pass, patterns, broker distribution, X, the brief
#   morning                                             custody of the previous session, broker distribution once more, then the warm-up
#   bootstrap                                           first run on a new target; safe to run again
#
# What this wrapper adds:
#   - the environment (env.sh): the target is the cloud database when ~/.finsent-cloud.env exists,
#     the local development MySQL otherwise. This host only ever adds rows: it never runs cloud-push.
#   - on the local target only the price jobs (live-*, daily-*) run: kap-now, evening and morning
#     (the model, KAP, the custody and broker feed) are skipped unless FINSENT_LOCAL_ALL_JOBS=1.
#   - one run of a job at a time (a second one leaves at once), and one stream of requests per
#     outside source: jobs that ask the same source wait for each other's lock.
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

# job -> the sources it asks (their locks, taken in this order), how long to wait for them, the time limit (seconds)
case "$JOB" in
    live-bist|live-us)   LOCKS="yahoo";               WAIT=120; LIMIT=300 ;;
    live-instrument)     LOCKS="yahoo";               WAIT=120; LIMIT=120 ;;
    live-crypto)         LOCKS="binance";             WAIT=60;  LIMIT=120 ;;
    daily-bist)          LOCKS="yahoo";               WAIT=900; LIMIT=1800 ;;
    daily-world)         LOCKS="yahoo binance";       WAIT=900; LIMIT=3600 ;;
    daily-instrument)    LOCKS="yahoo";               WAIT=300; LIMIT=600 ;;
    kap-now)             LOCKS="kap";                 WAIT=60;  LIMIT=840 ;;
    evening)             LOCKS="kap feed";            WAIT=900; LIMIT=5400 ;;
    morning)             LOCKS="feed";                WAIT=900; LIMIT=7200 ;;
    bootstrap)           LOCKS="kap yahoo binance";   WAIT=60;  LIMIT=3600 ;;
    *) echo "usage: $(basename "$0") <live-bist|live-us|live-crypto|live-instrument|daily-bist|daily-world|daily-instrument|kap-now|evening|morning|bootstrap>" >&2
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
    note "still running from an earlier start: this start leaves"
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
    note "end: $result (exit $code, $(( $(date +%s) - T0 )) s)"
    exit "$code"
}

# On the local development database only the free price jobs (live-*, daily-*) run by default. The
# others call the model, which costs money, and ask KAP and the custody and broker feed: that is for
# the cloud target, where the rows are shown to people. FINSENT_LOCAL_ALL_JOBS=1 (in .env or the
# environment) runs every job here too. bootstrap is started by hand and is not held back.
if [ "$FINSENT_TARGET" != "cloud" ] && [ "${FINSENT_LOCAL_ALL_JOBS:-0}" != "1" ]; then
    case "$JOB" in
        kap-now|evening|morning)
            echo '{"ok": true, "skipped": "the target is the local development database: only the price jobs run there (FINSENT_LOCAL_ALL_JOBS=1 runs every job)"}' > "$OUT"
            finish 0 skipped ;;
    esac
fi

# one stream of requests per source
for name in $LOCKS; do
    exec {fd}>"$FINSENT_DATA/locks/source-$name.lock"
    if ! flock -w "$WAIT" "$fd"; then
        note "the $name lock was busy for $WAIT s: this run is skipped"
        echo '{"ok": true, "skipped": "another job was using the same source"}' > "$OUT"
        finish 0 busy
    fi
done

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
