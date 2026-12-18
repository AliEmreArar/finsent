#!/usr/bin/env bash
# scripts/server/durum.sh: the status of the always-on host's jobs, as a table.
#
#     scripts/server/durum.sh           # each job's last run and result; the newest day of each kind of data in the target;
#                                       # what runs right now (the live-bot engine, jobs in progress, their memory)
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
    # What runs right now: the live-bot engine, any scheduled job in progress (with its whole process tree's
    # memory) and the local Docker ports. Read-only: ps and ss only.
    echo "Şu an çalışanlar"
    echo "----------------------------------------------------------------------------------------------------"
    ps -eo pid=,ppid=,etimes=,rss=,args= | LC_ALL=C awk -v off="$FINSENT_DATA/bots-live.off" '
        { pid[NR]=$1; ppid[$1]=$2; et[$1]=$3; rss[$1]=$4; a=$0; sub(/^ *[0-9]+ +[0-9]+ +[0-9]+ +[0-9]+ +/, "", a); args[$1]=a; n=NR }
        function tree(p,   i, t) { t = rss[p]; for (i = 1; i <= n; i++) if (ppid[pid[i]] == p && pid[i] != p) t += tree(pid[i]); return t }
        function vis(x,   t) { t = x; return length(x) - gsub(/[\200-\277]/, "", t) }   # characters, not bytes
        function lab(x,   k) { k = 25 - vis(x); if (k < 1) k = 1; return x sprintf("%" k "s", "") }
        function age(s) { return s >= 86400 ? int(s/86400) " gün " int(s%86400/3600) " sa" : (s >= 3600 ? int(s/3600) " sa " int(s%3600/60) " dk" : int(s/60) " dk " s%60 " sn") }
        END {
            live = 0
            for (i = 1; i <= n; i++) {
                p = pid[i]; split(args[p], w, " ")
                if (args[p] ~ /-m finsent\.cli bots-live/) {
                    live = 1
                    printf "%sçalışıyor · %s · %.0f MB (süreç %s, bot işçileri dahil)\n", lab("Canlı bot motoru"), age(et[p]), tree(p)/1024, p
                } else if (w[1] ~ /bash$/ && w[2] ~ /finsent-job\.sh$/ && w[3] != "bots-live") {
                    jobs++
                    printf "%sçalışıyor · %s · %.0f MB (süreç %s)\n", lab("İş: " w[3]), age(et[p]), tree(p)/1024, p
                }
            }
            if (!live) printf "%sÇALIŞMIYOR%s\n", lab("Canlı bot motoru"), (system("test -e \"" off "\"") == 0 ? " (bots-live.off ile durduruldu)" : ": zamanlayıcı bir dakika içinde başlatır")
            if (!jobs) printf "%syok\n", lab("Zamanlanmış iş")
        }'
    ports=$(ss -tlnH 2>/dev/null | awk '{print $4}' | grep -E ':(3307|8080|8081|5000|8333|8090)$' | sort -u | tr '\n' ' ')
    echo "Docker (yerel test)      ${ports:-kapalı}"
    if echo "$ports" | grep -qE '(^| )(0\.0\.0\.0|\[::\]):'; then
        echo "UYARI: bir Docker kapısı ağa açık; docker-compose.yml hepsini 127.0.0.1'e bağlar (docs/sunucu.md §5)"
    fi
    LC_ALL=C free -m | awk '/^Mem:/ {printf "Makinenin belleği        %.1f / %.1f GB kullanımda, %.1f GB boş sayılır\n", $3/1024, $2/1024, $7/1024}'
    echo
    "$HERE/install-cron.sh" --check >/dev/null 2>&1
    case $? in
        0) echo "Zamanlayıcı: kurulu ve güncel (crontab). Kayıtlar: $FINSENT_DATA/logs/" ;;
        1) echo "Zamanlayıcı: kurulu ama ESKİ: crontab.txt değişmiş (yeni işler ya da saatler). Güncellemek için: scripts/server/install-cron.sh" ;;
        *) echo "Zamanlayıcı: kurulu değil. Kurmak için: scripts/server/install-cron.sh" ;;
    esac
    # The jobs run the code of this checkout: on another branch a `git pull` never brings main's code to them
    # (read-only: no fetch; "behind" is as of the last fetch)
    branch=$(git -C "$FINSENT_REPO" branch --show-current 2>/dev/null)
    if [ "$branch" != "main" ]; then
        echo "UYARI: işlerin çalıştığı kopya main dalında değil (${branch:-ayrık HEAD}): git pull main'i getirmez. Düzeltmek için: git -C $FINSENT_REPO checkout main && git -C $FINSENT_REPO pull --ff-only"
    elif behind=$(git -C "$FINSENT_REPO" rev-list --count HEAD..origin/main 2>/dev/null) && [ "${behind:-0}" -gt 0 ]; then
        echo "UYARI: işlerin çalıştığı kopya origin/main'in $behind commit gerisinde (son fetch'e göre): git -C $FINSENT_REPO pull --ff-only"
    fi
fi
exit "$code"
