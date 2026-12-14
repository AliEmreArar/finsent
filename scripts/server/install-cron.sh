#!/usr/bin/env bash
# scripts/server/install-cron.sh: puts the jobs of crontab.txt into this user's crontab.
#
#     scripts/server/install-cron.sh              # install, or replace what an earlier run installed
#     scripts/server/install-cron.sh --print      # show the crontab that would result; change nothing
#     scripts/server/install-cron.sh --check      # is the installed block what crontab.txt says now? (exit 0 yes, 1 older, 2 not installed)
#     scripts/server/install-cron.sh --uninstall  # take the jobs out again
#
# Only the block between the two marker lines below is ever written or removed; every other line
# of the crontab stays as it is. Running it twice gives the same crontab as running it once, and
# running it again after crontab.txt changed (new jobs, new hours) replaces the block with the new one.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BEGIN="# >>> finsent server jobs (scripts/server/install-cron.sh) >>>"
END="# <<< finsent server jobs <<<"
MODE="${1:-install}"
case "$MODE" in
    install|--print|--check|--uninstall) ;;
    *) echo "usage: $(basename "$0") [--print | --check | --uninstall]" >&2; exit 64 ;;
esac
command -v crontab >/dev/null || { echo "crontab is not available on this machine" >&2; exit 1; }
[ -x "$HERE/finsent-job.sh" ] || { echo "$HERE/finsent-job.sh is missing or not executable" >&2; exit 1; }

current="$(crontab -l 2>/dev/null || true)"
# the crontab without our block (the marker lines included)
rest="$(printf '%s\n' "$current" | awk -v b="$BEGIN" -v e="$END" '$0 == b {skip = 1; next} $0 == e {skip = 0; next} !skip')"
# drop the empty lines at its end, so repeated runs do not pile them up
rest="$(printf '%s\n' "$rest" | sed -e :a -e '/^\n*$/{$d;N;ba' -e '}')"
job="$HERE/finsent-job.sh"
case "$job" in *[[:space:]%]*) echo "the repository path holds a space or a % sign, which a crontab line cannot carry: $job" >&2; exit 1 ;; esac
block="$(sed -e "s|@JOB@|$(printf '%s' "$job" | sed 's/[&|\\]/\\&/g')|g" "$HERE/crontab.txt")"

if [ "$MODE" = "--check" ]; then
    printf '%s\n' "$current" | grep -qxF "$BEGIN" || exit 2
    installed="$(printf '%s\n' "$current" | awk -v b="$BEGIN" -v e="$END" '$0 == b {on = 1; next} $0 == e {on = 0} on')"
    [ "$installed" = "$block" ] && exit 0
    exit 1
fi
if [ "$MODE" = "--uninstall" ]; then
    new="$rest"
else
    new="$(printf '%s\n%s\n%s\n%s\n' "$rest" "$BEGIN" "$block" "$END" | sed '1{/^$/d}')"
fi

if [ "$MODE" = "--print" ]; then
    printf '%s\n' "$new"
    exit 0
fi
printf '%s\n' "$new" | crontab -
if [ "$MODE" = "--uninstall" ]; then
    echo "FinSent jobs removed from the crontab of $(id -un)."
else
    echo "FinSent jobs installed in the crontab of $(id -un): $(printf '%s\n' "$block" | grep -c '^[^#]' ) lines."
    echo "Status: scripts/server/durum.sh    Logs: ~/finsent-data/logs/"
    [ -f "${FINSENT_DATA_DIR:-$HOME/finsent-data}/status/bootstrap.json" ] || \
        echo "Note: bootstrap has not run on this host yet: scripts/server/finsent-job.sh bootstrap"
    # which database the jobs write to, as the jobs' own environment decides it (nothing of it is printed)
    target="$(bash -c '. "$1/env.sh" >/dev/null 2>&1; printf "%s" "${FINSENT_TARGET:-}"' _ "$HERE" || true)"
    if [ "$target" != "cloud" ]; then
        echo "Note: no cloud database is set up yet (scripts/server/tidb-kur.sh), so the target is the local development"
        echo "      database: only the free jobs run there (prices, research, research-weekly, gold, watch). kap-now, evening,"
        echo "      morning, x-now, funds-returns, funds-reports, financials, viop, follow and bots, which call the paid model,"
        echo "      ask KAP, the custody feed, TEFAS, İş Yatırım, SEC or Borsa İstanbul, or drive the copy, are skipped until then"
        echo "      (FINSENT_LOCAL_ALL_JOBS=1 runs them too)."
    fi
    # the files that hold keys should be the owner's alone
    for secret in "$HERE/../../.env" "$HERE/../../grok"; do
        if [ -f "$secret" ] && [ -n "$(find "$secret" -maxdepth 0 -perm /077 2>/dev/null)" ]; then
            echo "Note: $(cd "$(dirname "$secret")" && pwd)/$(basename "$secret") can be read by other accounts of this machine: chmod 600 it"
            case "$secret" in */.env) echo "      (unless another account runs the Docker stack from this folder and has to read it)." ;; esac
        fi
    done
fi
