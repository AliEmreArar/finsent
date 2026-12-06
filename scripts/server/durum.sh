#!/usr/bin/env bash
# scripts/server/durum.sh: the status of the always-on host's jobs, as a table.
#
#     scripts/server/durum.sh           # each job's last run and result; the newest day of each kind of data in the target
#     scripts/server/durum.sh --json    # the same figures as one JSON object
#
# Reads ~/finsent-data/status/*.json (written by finsent-job.sh) and asks the target database a
# few index lookups. Changes nothing.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
. "$HERE/env.sh" || exit 1
cd "$FINSENT_REPO/pipeline" || exit 1
"$FINSENT_PY" -m finsent.cli host status "$@" 2>/dev/null
code=$?
if [ "${1:-}" != "--json" ]; then
    echo
    if crontab -l 2>/dev/null | grep -q '^# >>> finsent server jobs'; then
        echo "Zamanlayıcı: kurulu (crontab). Kayıtlar: $FINSENT_DATA/logs/"
    else
        echo "Zamanlayıcı: kurulu değil. Kurmak için: scripts/server/install-cron.sh"
    fi
fi
exit "$code"
