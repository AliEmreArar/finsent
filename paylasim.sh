#!/usr/bin/env sh
# Shares FinSent with invited people (docs/paylasim.md). The same as paylasim.bat, for Git Bash,
# macOS and Linux.
#
#   ./paylasim.sh baslat        start sharing; starts the app first when it is not running
#   ./paylasim.sh yayinla       publish the newest main to the people the app is shared with
#   ./paylasim.sh yayinla REF   publish another commit, branch or tag
#   ./paylasim.sh durdur        stop sharing (the app at home keeps running)
#   ./paylasim.sh durum         what is running and which version is published
#
# Two things run while sharing is on (docker compose profile "share"):
#   web-public  the published copy of the app. It serves the code in .release (a git worktree at
#               the published commit) and answers only requests signed by Cloudflare Access.
#   tunnel      the outbound connection to Cloudflare that makes web-public reachable.
# Before the tunnel starts, and after every publish, the script checks the promise sharing rests
# on: without a sign-in the published copy answers nothing. If it ever does, sharing stops.
set -u
cd "$(dirname "$0")" || exit 1

REL=".release"
LOCAL="http://127.0.0.1:8090"
CMD="${1:-}"
REF="${2:-}"

fail() {
  echo "$1" >&2
  exit 1
}
share() { docker compose --profile share "$@"; }

# The three values sharing cannot run without, read from .env without ever printing them.
settings() {
  [ -f .env ] || fail ".env dosyası yok. Önce ./finsent.sh ile uygulamayı bir kez aç."
  missing=""
  for name in CLOUDFLARE_TUNNEL_TOKEN FINSENT_ACCESS_TEAM FINSENT_ACCESS_AUD; do
    grep -Eq "^$name=[^ #]" .env || missing="$missing $name"
  done
  [ -z "$missing" ] || fail ".env dosyasında şu değerler boş:$missing
Nereden alınacakları docs/paylasim.md içinde adım adım yazılı."
}

# The published copy of the code: a git worktree in .release, created the first time.
release() {
  if [ ! -e "$REL/.git" ]; then
    command -v git >/dev/null 2>&1 || fail "git bulunamadı."
    at="${REF:-origin/main}"
    echo "Yayın kopyası hazırlanıyor: $REL"
    git fetch --quiet origin
    git cat-file -e "$at:backend/src/Auth.php" 2>/dev/null || fail "$at sürümünde henüz giriş katmanı yok: paylaşım değişiklikleri main'e birleştirilmemiş.
Birleştirdikten sonra yeniden dene. Denemek için başka bir sürüm de yayınlanabilir: ./paylasim.sh yayinla DAL"
    git worktree add --quiet --detach "$REL" "$at" || fail "Yayın kopyası oluşturulamadı."
  fi
  [ -f "$REL/backend/src/Auth.php" ] || fail "Yayın kopyasındaki sürümde giriş katmanı yok; paylaşım başlatılmadı.
Güncel sürümü yayınla: ./paylasim.sh yayinla"
}

running() { [ -n "$(share ps --status running -q web-public 2>/dev/null)" ]; }

# The promise: without a sign-in the published copy answers nothing (HTTP 401). Anything else
# stops sharing at once, so a wrong version or a missing setting never stays reachable.
closed() {
  tries=0
  code="000"
  while :; do
    code="$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$LOCAL/api/health" 2>/dev/null)"
    [ -n "$code" ] || code="000"
    [ "$code" = "401" ] && return 0
    [ "$code" != "000" ] && break
    tries=$((tries + 1))
    [ "$tries" -ge 45 ] && break
    sleep 2
  done
  share stop tunnel web-public >/dev/null 2>&1
  case "$code" in
    200) fail "UYARI: Yayın kopyası giriş istemeden yanıt verdi. Paylaşım durduruldu." ;;
    503) fail "Yayın kopyası ayarlarını kabul etmedi: FINSENT_ACCESS_TEAM ya da FINSENT_ACCESS_AUD hatalı. Paylaşım durduruldu." ;;
    000) fail "Yayın kopyası yanıt vermedi. Paylaşım durduruldu. Günlüğü: docker compose --profile share logs --tail 30 web-public" ;;
    *) fail "Yayın kopyası beklenmeyen yanıt verdi: HTTP $code. Paylaşım durduruldu." ;;
  esac
}

address() {
  url="$(grep -E '^FINSENT_PUBLIC_URL=' .env 2>/dev/null | head -n 1 | cut -d= -f2- | sed 's/[[:space:]]*#.*$//' | tr -d '\r')"
  [ -n "$url" ] && echo "Adres: $url"
  return 0
}

version() {
  [ -e "$REL/.git" ] || return 0
  echo "Yayındaki sürüm: $(git -C "$REL" log -1 '--format=%h  %s  (%cd)' --date=short 2>/dev/null)"
}

case "$CMD" in
  baslat)
    settings
    ./finsent.sh sessiz || exit 1
    release
    echo "Yayın kopyası başlatılıyor..."
    share up -d web-public || fail "Docker komutu başarısız oldu."
    closed
    echo "Tünel başlatılıyor..."
    share up -d tunnel || fail "Docker komutu başarısız oldu."
    echo
    echo "Paylaşım açık."
    address
    version
    echo "Bağlantının kurulduğunu görmek için: ./paylasim.sh durum"
    ;;
  yayinla)
    ref="${REF:-origin/main}"
    command -v git >/dev/null 2>&1 || fail "git bulunamadı."
    echo "GitHub'dan son sürüm alınıyor..."
    git fetch --quiet origin || fail "GitHub'a ulaşılamadı; yayın kopyası değişmedi."
    git rev-parse --verify --quiet "$ref^{commit}" >/dev/null || fail "Böyle bir sürüm yok: $ref"
    # A version from before sharing existed has no sign-in layer: it would answer everybody.
    git cat-file -e "$ref:backend/src/Auth.php" 2>/dev/null || fail "$ref sürümünde giriş katmanı yok; yayınlanmadı.
Paylaşım değişikliklerini içeren bir sürüm seç ya da önce onları main'e birleştir."
    REF="$ref"
    release
    git -C "$REL" checkout --quiet --detach "$ref" || fail "Yayın kopyası güncellenemedi. $REL klasöründe elle yapılmış değişiklik olabilir."
    if running; then
      closed
      echo "Yayınlandı; açık sayfalarda \"yeni sürüm\" bildirimi birkaç dakika içinde çıkar."
    else
      echo "Yayın kopyası güncellendi. Paylaşım şu an kapalı; açmak için: ./paylasim.sh baslat"
    fi
    version
    ;;
  durdur)
    share stop tunnel web-public || fail "Docker komutu başarısız oldu."
    echo "Paylaşım durduruldu. Ev kopyası çalışmaya devam ediyor: http://localhost:8080"
    ;;
  durum)
    share ps tunnel web-public
    echo
    if ! running; then
      echo "Paylaşım kapalı."
      version
      exit 0
    fi
    closed
    echo "Yayın kopyası giriş istemeyen isteklere kapalı: tamam."
    if share logs --tail 200 tunnel 2>/dev/null | grep -q "Registered tunnel connection"; then
      echo "Tünel Cloudflare'e bağlı."
    else
      echo "Tünel henüz Cloudflare'e bağlanmamış görünüyor. Günlüğü: docker compose --profile share logs --tail 30 tunnel"
    fi
    address
    version
    if [ -e "$REL/.git" ] && command -v git >/dev/null 2>&1; then
      git fetch --quiet origin 2>/dev/null
      ahead="$(git rev-list --count "$(git -C "$REL" rev-parse HEAD)..origin/main" 2>/dev/null || echo 0)"
      [ "${ahead:-0}" != "0" ] && echo "main'de yayınlanmamış $ahead değişiklik var. Yayınlamak için: ./paylasim.sh yayinla"
    fi
    exit 0
    ;;
  *)
    echo "Kullanım: ./paylasim.sh baslat | yayinla [ref] | durdur | durum"
    echo "Kurulum ve ayrıntılar: docs/paylasim.md"
    [ -z "$CMD" ] && exit 0
    exit 1
    ;;
esac
