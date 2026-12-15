#!/usr/bin/env sh
# Shares FinSent with invited people (docs/paylasim.md). The same as paylasim.bat, for Git Bash,
# macOS and Linux.
#
#   ./paylasim.sh baslat        start sharing; starts the app first when it is not running
#   ./paylasim.sh yayinla       publish the newest main to the people the app is shared with
#   ./paylasim.sh yayinla REF   publish another commit, branch or tag
#   ./paylasim.sh durdur        stop sharing (the app at home keeps running)
#   ./paylasim.sh durum         what is running, the link to hand out, who waits
#
# What runs while sharing is on:
#   web-public    the published copy of the app. It serves the code in .release (a git worktree
#                 at the published commit) and answers nothing to somebody who was not let in.
#   tunnel        with CLOUDFLARE_TUNNEL_TOKEN in .env: a Cloudflare Tunnel on your own domain.
#   tunnel-quick  without it: a Cloudflare Quick Tunnel. No account, no domain, but a temporary
#                 address that changes on every start.
# Before a tunnel starts, and after every publish, the script checks the promise sharing rests
# on: without a sign-in the published copy answers nothing. If it ever does, sharing stops.
set -u
cd "$(dirname "$0")" || exit 1

REL=".release"
LOCAL="http://127.0.0.1:8090"
CMD="${1:-}"
REF="${2:-}"
NAMED=""

fail() {
  echo "$1" >&2
  exit 1
}
share() { docker compose --profile share --profile share-quick "$@"; }
# MSYS_NO_PATHCONV: Git Bash would rewrite the path inside the container into a Windows path
cli() { MSYS_NO_PATHCONV=1 docker compose --profile share --profile share-quick exec -T web-public php /var/www/html/src/cli.php "$@"; }
has() { grep -Eq "^$1=[^ #]" .env; }

# What .env says about sharing, read without ever printing a value.
settings() {
  [ -f .env ] || fail ".env dosyası yok. Önce ./finsent.sh ile uygulamayı bir kez aç."
  has CLOUDFLARE_TUNNEL_TOKEN && NAMED=1
  if grep -Eq '^FINSENT_SIGNIN=access' .env; then
    # sign-in left to Cloudflare Access: the tunnel and the two Access values are needed
    missing=""
    [ -n "$NAMED" ] || missing=" CLOUDFLARE_TUNNEL_TOKEN"
    for name in FINSENT_ACCESS_TEAM FINSENT_ACCESS_AUD; do
      has "$name" || missing="$missing $name"
    done
    [ -z "$missing" ] || fail ".env dosyasında FINSENT_SIGNIN=access yazıyor ama şu değerler boş:$missing
Nereden alınacakları docs/paylasim.md içinde yazılı."
    return 0
  fi
  has FINSENT_OWNER_EMAILS || echo "Not: .env içinde FINSENT_OWNER_EMAILS boş. Onay e-postası gönderilemez; istekleri evdeki uygulamadan, Sistem sayfasından onaylarsın."
  has RESEND_API_KEY || echo "Not: .env içinde RESEND_API_KEY boş. Onay istekleri e-postayla gelmez; yalnızca uygulamadaki Sistem sayfasında görünür."
  if [ -n "$NAMED" ] && ! has FINSENT_PUBLIC_URL; then
    echo "Not: .env içinde FINSENT_PUBLIC_URL boş. Alan adındaki adresi oraya yaz; davet bağlantısı ve e-postalardaki bağlantılar onu kullanır."
  fi
  return 0
}

# The published copy of the code: a git worktree in .release, created the first time.
release() {
  if [ ! -e "$REL/.git" ]; then
    command -v git >/dev/null 2>&1 || fail "git bulunamadı."
    at="${REF:-origin/main}"
    echo "Yayın kopyası hazırlanıyor: $REL"
    git fetch --quiet origin
    git cat-file -e "$at:backend/src/SignIn.php" 2>/dev/null || fail "$at sürümünde henüz giriş katmanı yok: paylaşım değişiklikleri main'e birleştirilmemiş.
Birleştirdikten sonra yeniden dene. Denemek için başka bir sürüm de yayınlanabilir: ./paylasim.sh yayinla DAL"
    git worktree add --quiet --detach "$REL" "$at" || fail "Yayın kopyası oluşturulamadı."
  fi
  [ -f "$REL/backend/src/SignIn.php" ] || fail "Yayın kopyasındaki sürümde giriş katmanı yok; paylaşım başlatılmadı.
Güncel sürümü yayınla: ./paylasim.sh yayinla"
}

running() { [ -n "$(share ps --status running -q web-public 2>/dev/null)" ]; }
quick_running() { [ -n "$(docker compose --profile share-quick ps --status running -q tunnel-quick 2>/dev/null)" ]; }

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
  share stop tunnel tunnel-quick web-public >/dev/null 2>&1
  case "$code" in
    200) fail "UYARI: Yayın kopyası giriş istemeden yanıt verdi. Paylaşım durduruldu." ;;
    503) fail "Yayın kopyası ayarlarını kabul etmedi: FINSENT_ACCESS_TEAM ya da FINSENT_ACCESS_AUD hatalı. Paylaşım durduruldu." ;;
    000) fail "Yayın kopyası yanıt vermedi. Paylaşım durduruldu. Günlüğü: docker compose --profile share logs --tail 30 web-public" ;;
    *) fail "Yayın kopyası beklenmeyen yanıt verdi: HTTP $code. Paylaşım durduruldu." ;;
  esac
}

# The temporary tunnel prints its address in its log. It is read there and recorded in the app,
# so the invite link and the links in the owner's mail point at it.
quick_address() {
  tries=0
  while :; do
    addr="$(docker compose --profile share-quick logs --no-log-prefix tunnel-quick 2>&1 | cli tunnel-url 2>/dev/null)"
    [ -n "$addr" ] && return 0
    tries=$((tries + 1))
    if [ "$tries" -ge 30 ]; then
      docker compose --profile share-quick stop tunnel-quick >/dev/null 2>&1
      fail "Geçici bağlantı kurulamadı (internet bağlantısı ya da Cloudflare). Günlüğü: docker compose --profile share-quick logs --tail 30 tunnel-quick"
    fi
    sleep 2
  done
}

# The link to hand out: the address with the invite code.
link() {
  l="$(cli invite-link 2>/dev/null | tr -d '\r')"
  case "$l" in
    http*) printf 'Arkadaşlarına vereceğin bağlantı:\n  %s\n' "$l" ;;
    ?*) echo "$l (adres henüz bilinmiyor)" ;;
  esac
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
    if [ -n "$NAMED" ]; then
      echo "Tünel başlatılıyor..."
      docker compose --profile share up -d tunnel || fail "Docker komutu başarısız oldu."
    else
      echo "Geçici bağlantı açılıyor..."
      docker compose --profile share-quick up -d tunnel-quick || fail "Docker komutu başarısız oldu."
      quick_address
    fi
    echo
    echo "Paylaşım açık."
    link
    version
    [ -n "$NAMED" ] || echo "Bu adres geçicidir: paylaşım her yeniden başladığında değişir ve içeridekilerin yeniden onay alması gerekir."
    ;;
  yayinla)
    ref="${REF:-origin/main}"
    command -v git >/dev/null 2>&1 || fail "git bulunamadı."
    echo "GitHub'dan son sürüm alınıyor..."
    git fetch --quiet origin || fail "GitHub'a ulaşılamadı; yayın kopyası değişmedi."
    git rev-parse --verify --quiet "$ref^{commit}" >/dev/null || fail "Böyle bir sürüm yok: $ref"
    # A version from before sharing existed has no sign-in layer: it would answer everybody.
    git cat-file -e "$ref:backend/src/SignIn.php" 2>/dev/null || fail "$ref sürümünde giriş katmanı yok; yayınlanmadı.
Paylaşım değişikliklerini içeren bir sürüm seç ya da önce onları main'e birleştir."
    # Nor one from before the password sign-in: there an approved friend's address alone let anybody in.
    git grep -q "const PASSWORD_SIGNIN" "$ref" -- backend/src/SignIn.php 2>/dev/null || fail "$ref şifreli girişten önceki bir sürüm; yayınlanmadı.
O sürümde onaylı bir arkadaşının e-posta adresini yazan herkes şifresiz girer. Daha yeni bir sürüm seç."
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
    # a temporary address dies with its tunnel: forget it, so no link to it is handed out
    quick_running && cli public-url - >/dev/null 2>&1
    share stop tunnel tunnel-quick web-public || fail "Docker komutu başarısız oldu."
    echo "Paylaşım durduruldu. Ev kopyası çalışmaya devam ediyor: http://localhost:8080"
    ;;
  durum)
    share ps tunnel tunnel-quick web-public
    echo
    if ! running; then
      echo "Paylaşım kapalı."
      version
      exit 0
    fi
    closed
    echo "Yayın kopyası giriş yapmamış isteklere kapalı: tamam."
    if quick_running; then
      echo "Geçici bağlantı açık."
    elif docker compose --profile share logs --tail 200 tunnel 2>/dev/null | grep -q "Registered tunnel connection"; then
      echo "Tünel Cloudflare'e bağlı."
    else
      echo "Tünel Cloudflare'e bağlı görünmüyor. Günlüğü: docker compose --profile share logs --tail 30 tunnel"
    fi
    link
    waiting="$(cli pending 2>/dev/null | tr -d '\r')"
    [ -n "$waiting" ] && [ "$waiting" != "0" ] && echo "Erişim bekleyen: $waiting kişi. Onaylamak için uygulamada Sistem sayfası."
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
