#!/usr/bin/env bash
# scripts/server/tidb-kur.sh: points this host's jobs at the cloud database (TiDB Cloud).
#
#     bash scripts/server/tidb-kur.sh
#
# Asks for the values of TiDB Cloud's "Connect" window (host, user, password; port and database
# name have defaults), tests the connection over TLS, and only then writes ~/.finsent-cloud.env
# (mode 600). From then on scripts/server/finsent-job.sh writes to the cloud database instead of
# the local development one. Deleting that file switches back.
#
# - The questions are read from the terminal itself (/dev/tty), so the script also works when it
#   is pasted as one line together with other text. The password is not shown while typed, is
#   never printed, and goes nowhere but that file.
# - A value that is empty or holds a space or a non-ASCII character is refused (a pasted value
#   often brings one along).
# - The test prints dates only: the newest day of market_daily and of disclosures.
# - Nothing is sent to the cloud database by this script. The jobs only ever add rows; this host
#   never runs cloud-push.
# - The bootstrap it offers at the end makes this host the database's writer: it creates the
#   tables schema.sql has and the database lacks, and leaves this host's name there (app_settings
#   "writer"), after which a cloud-push from the desktop is refused. The script then says, in
#   Turkish, what runs here from now on and that the desktop's push is to be switched off.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# the file the jobs read: env.sh decides (the repository's .env may name another path than the default)
TARGET="$(bash -c '. "$1/env.sh" >/dev/null 2>&1; printf "%s" "${FINSENT_CLOUD_ENV:-}"' _ "$HERE")"
[ -n "$TARGET" ] || TARGET="${FINSENT_CLOUD_ENV:-$HOME/.finsent-cloud.env}"
TTY="${FINSENT_TTY:-/dev/tty}"

if ! exec 3<"$TTY"; then
    echo "Bu betik soruları terminalden sorar; terminal bulunamadı ($TTY)." >&2
    exit 1
fi
say() { printf '%s\n' "$*" >&2; }

ascii() {       # printable ASCII without spaces, at least one character
    local LC_ALL=C
    [[ "$1" =~ ^[!-~]+$ ]]
}

ask() {         # ask <question> <default or ""> [secret]  -> the answer in $REPLY_VALUE
    local question="$1" default="$2" secret="${3:-}" value
    while true; do
        if [ -n "$default" ]; then printf '%s [%s]: ' "$question" "$default" >&2; else printf '%s: ' "$question" >&2; fi
        if [ -n "$secret" ]; then
            IFS= read -r -s -u 3 value || { say ""; say "Giriş kesildi."; exit 1; }
            say ""
        else
            IFS= read -r -u 3 value || { say ""; say "Giriş kesildi."; exit 1; }
        fi
        value="${value%$'\r'}"
        [ -z "$value" ] && value="$default"
        if [ -z "$value" ]; then
            say "  Boş bırakılamaz."
        elif ! ascii "$value"; then
            say "  Boşluk ya da Türkçe/özel karakter içeriyor. TiDB Cloud'un \"Connect\" penceresinden yeniden kopyala."
        else
            REPLY_VALUE="$value"
            return 0
        fi
    done
}

yes_no() {      # yes_no <question> <default: e|h>
    local answer
    printf '%s ' "$1" >&2
    IFS= read -r -u 3 answer || answer=""
    answer="${answer:-$2}"
    case "$answer" in e|E|evet|Evet|y|Y) return 0 ;; *) return 1 ;; esac
}

say "FinSent · bulut veritabanı (TiDB Cloud) bağlantısı"
say "Değerler TiDB Cloud'da kümenin \"Connect\" penceresinde yazar. Şifre ekranda görünmez."
say ""
if [ -f "$TARGET" ]; then
    yes_no "$TARGET zaten var. Üzerine yazılsın mı? [e/H]" h || { say "Değiştirilmedi."; exit 0; }
fi

while true; do
    ask "Host (ör. gateway01.eu-central-1.prod.aws.tidbcloud.com)" ""
    case "$REPLY_VALUE" in
        *://*|*/*|*:*) say "  Yalnızca sunucu adı: başında https:// ya da sonunda :4000 olmadan." ;;
        *.*) DB_HOST="$REPLY_VALUE"; break ;;
        *) say "  Bu bir sunucu adına benzemiyor." ;;
    esac
done
while true; do
    ask "Port" "4000"
    case "$REPLY_VALUE" in *[!0-9]*) say "  Port bir sayıdır." ;; *) DB_PORT="$REPLY_VALUE"; break ;; esac
done
ask "Kullanıcı (ör. 3xAbCdEf.root)" ""; DB_USER="$REPLY_VALUE"
ask "Şifre" "" secret; DB_PASSWORD="$REPLY_VALUE"
while true; do
    ask "Veritabanı adı" "finsent"
    case "$REPLY_VALUE" in *[!A-Za-z0-9_]*) say "  Yalnızca harf, rakam ve alt çizgi." ;; *) DB_NAME="$REPLY_VALUE"; break ;; esac
done

# written beside the real file first: the jobs keep their present target until the test has passed
NEW="$TARGET.yeni"
( umask 077
  { printf 'FINSENT_CLOUD_DB_HOST=%s\n' "$DB_HOST"
    printf 'FINSENT_CLOUD_DB_PORT=%s\n' "$DB_PORT"
    printf 'FINSENT_CLOUD_DB_USER=%s\n' "$DB_USER"
    printf 'FINSENT_CLOUD_DB_PASSWORD=%s\n' "$DB_PASSWORD"
    printf 'FINSENT_CLOUD_DB_NAME=%s\n' "$DB_NAME"
  } > "$NEW" ) || { say "$NEW yazılamadı."; exit 1; }
chmod 600 "$NEW"
unset DB_PASSWORD

say ""
say "Bağlantı deneniyor (TLS ile)…"
# The test must be of the file just written: FINSENT_CLOUD_ENV_CHECK names it to env.sh, over
# whatever path the caller's environment or the repository's .env gives (a test that passed against
# another file would say nothing about this one).
RESULT="$(FINSENT_CLOUD_ENV_CHECK="$NEW" bash -c '
. "$1/env.sh" || exit 1
if [ "$FINSENT_CLOUD_ENV" != "$2" ] || [ "${FINSENT_TARGET:-}" != cloud ]; then
    echo "{\"ok\": false, \"error\": \"the test did not read the file that was just written: nothing was changed\"}"
    exit 3
fi
cd "$FINSENT_REPO/pipeline" && "$FINSENT_PY" -m finsent.cli host check 2>/dev/null' _ "$HERE" "$NEW")"
CODE=$?
# only dates and counts leave this block; an error is shown by its kind and the server's own message
SUMMARY="$(printf '%s' "$RESULT" | tail -n 1 | "$HERE/../../pipeline/.venv/bin/python" -c '
import json, sys
try:
    d = json.loads(sys.stdin.read() or "{}")
except ValueError:
    d = {}
if d.get("ok") and d.get("bist"):
    print("TAMAM")
    print("  market_daily   son gün: {}  (o gün {} BIST satırı)".format(d.get("bist"), d.get("bist_rows")))
    print("  disclosures    son bildirim: {}  (o gün {} bildirim)".format(d.get("disclosures") or "yok", d.get("disclosures_that_day") or 0))
elif d.get("ok"):
    print("BOS")
else:
    print("HATA")
    print("  " + str(d.get("error") or "bağlantı kurulamadı")[:300])
')"
case "$(printf '%s\n' "$SUMMARY" | head -n 1)" in
    TAMAM)
        say "Bağlantı kuruldu."
        printf '%s\n' "$SUMMARY" | tail -n +2 >&2
        mv -f "$NEW" "$TARGET" && chmod 600 "$TARGET"
        say ""
        say "Yazıldı: $TARGET (yalnızca sen okuyabilirsin). İşler artık bulut veritabanına yazacak."
        ;;
    BOS)
        rm -f "$NEW"
        say "Bağlantı kuruldu ama bu veritabanında fiyat verisi yok. Bu sunucu yalnızca dolu bir veritabanına"
        say "ekleme yapar; boş bir veritabanı önce verinin durduğu makineden doldurulmalı. Hiçbir şey değiştirilmedi."
        exit 1
        ;;
    *)
        rm -f "$NEW"
        say "Bağlantı kurulamadı (kod $CODE):"
        printf '%s\n' "$SUMMARY" | tail -n +2 >&2
        say "Hiçbir şey değiştirilmedi; değerleri kontrol edip betiği yeniden çalıştır."
        exit 1
        ;;
esac

after_bootstrap() {     # what the bootstrap left: this host as the writer, or the reason it is not
    local status_dir verdict
    status_dir="$(bash -c '. "$1/env.sh" >/dev/null 2>&1; printf "%s" "${FINSENT_STATUS_DIR:-}"' _ "$HERE")"
    verdict="$("$HERE/../../pipeline/.venv/bin/python" -c '
import json, sys
try:
    s = json.load(open(sys.argv[1] + "/bootstrap.json", encoding="utf-8")).get("summary") or {}
except (OSError, ValueError):
    s = {}
writer = (s.get("writer") or {}) if isinstance(s, dict) else {}
print("YAZAR " + str(writer.get("writer")) if isinstance(s, dict) and s.get("ok") and writer.get("writer") else "DEGIL")
if isinstance(s, dict) and (s.get("schema") or {}).get("created"):
    print("TABLO " + ", ".join(s["schema"]["created"]))
' "$status_dir" 2>/dev/null)"
    case "$(printf '%s\n' "$verdict" | head -n 1)" in
        YAZAR*)
            say "Bu sunucu artık bulut veritabanının yazarı ($(printf '%s\n' "$verdict" | head -n 1 | cut -d' ' -f2-))."
            printf '%s\n' "$verdict" | grep '^TABLO ' | sed 's/^TABLO /Veritabanında eksik olan tablolar kuruldu: /' >&2
            say ""
            say "Bundan sonra uygulamanın gösterdiği her şeyi bu sunucu yazar:"
            say "  - Fiyatlar: anlık fiyatlar 15 dakikada bir; günlük çubuklar (BIST 18:50, kripto ve ABD 03:20, altın/döviz 08:35)."
            say "  - KAP bildirimleri: haftanın her günü 07:00-23:45 arasında 15 dakikada bir, gece saatte bir; Grok yorumuyla."
            say "  - Akşam (hafta içi): 18:58 yön tahmini ve model sepeti; 19:10 günün KAP taraması, formasyonlar, aracı kurum"
            say "    dağılımı, X'te en çok konuşulanlar ve günün özeti; 20:15 model sepetini izleyen portföyler."
            say "  - Fonlar: getiri tablosu 11:20 ve 19:40; yeni portföy raporları gece 00:30."
            say "  - Sabah (salı-cumartesi): 08:40 altın ve gümüş tahmini, 08:45 takas verisi."
            say "  - Cumartesi 04:30 modellerin yeniden eğitimi; her saat başı beş geçe veri tazeliği denetimi (#/sistem sayfası)."
            say ""
            say "ÖNEMLİ: Masaüstündeki gece gönderimi (cloud-push) artık kapatılmalı. Masaüstünün .env dosyasında"
            say "FINSENT_CLOUD_DB_HOST satırını boşaltıp Airflow'u yeniden başlatın. Kapatılmazsa veriye bir şey olmaz:"
            say "cloud_push görevi her akşam \"veritabanını başka bir makine yazıyor\" diyerek hata verir ve hiçbir şey göndermez."
            say ""
            say "Zamanlayıcı: scripts/server/install-cron.sh  (daha önce kurulduysa yeniden çalıştırın: yeni işleri alır,"
            say "crontab'daki başka satırlara dokunmaz). Durum: scripts/server/durum.sh"
            ;;
        *)
            say "Bootstrap tamamlanmadı: bu sunucu henüz yazar olarak işaretlenmedi, masaüstünün gönderimi çalışmaya devam eder."
            say "Yukarıdaki tabloda bootstrap satırındaki notu giderip yeniden çalıştırın: scripts/server/finsent-job.sh bootstrap"
            ;;
    esac
}

say ""
say "İlk kurulum (bootstrap): hedefte veri olduğunu doğrular, veritabanında eksik olan tabloları kurar, KAP dizinini"
say "oradan hazırlar (daha önce alınmış bildirimler yeniden puanlanmasın diye), eksikse kripto/ABD deposunu kurar ve bu"
say "sunucuyu veritabanının yazarı olarak işaretler (masaüstünün gönderimi o andan sonra reddedilir). Birkaç dakika sürebilir."
if yes_no "Şimdi çalıştırılsın mı? [E/h]" e; then
    "$HERE/finsent-job.sh" bootstrap
    say ""
    "$HERE/durum.sh" >&2
    say ""
    after_bootstrap
else
    say "Sonra çalıştırmak için: scripts/server/finsent-job.sh bootstrap"
    say "(Bootstrap çalışana dek bu sunucu yazar olarak işaretlenmez; masaüstünün gönderimi engellenmez.)"
fi
