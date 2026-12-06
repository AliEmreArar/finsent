#!/usr/bin/env bash
# scripts/server/durum.sh: the status of the always-on host's jobs, as a table.
#
#     scripts/server/durum.sh           # each job's last run and result; the newest day of each kind of data in the target
#     scripts/server/durum.sh --json    # the same figures as one JSON object
#
# Reads ~/finsent-data/status/*.json (written by finsent-job.sh) and asks the target database a
# few index lookups. Changes nothing. The last line says whether the installed crontab is the one
# crontab.txt describes now (after an update of the code it is not, until install-cron.sh runs again).
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
. "$HERE/env.sh" || exit 1
cd "$FINSENT_REPO/pipeline" || exit 1
"$FINSENT_PY" -m finsent.cli host status "$@" 2>/dev/null
code=$?
if [ "${1:-}" != "--json" ]; then
    echo
    "$HERE/install-cron.sh" --check >/dev/null 2>&1
    case $? in
        0) echo "Zamanlayıcı: kurulu ve güncel (crontab). Kayıtlar: $FINSENT_DATA/logs/" ;;
        1) echo "Zamanlayıcı: kurulu ama ESKİ: crontab.txt değişmiş (yeni işler ya da saatler). Güncellemek için: scripts/server/install-cron.sh" ;;
        *) echo "Zamanlayıcı: kurulu değil. Kurmak için: scripts/server/install-cron.sh" ;;
    esac
fi
exit "$code"
