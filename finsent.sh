#!/usr/bin/env sh
# Opens FinSent with one command: starts Docker Desktop if it is not running, brings the services
# up, waits until the app answers and opens it in the browser. Works in Git Bash, on macOS and on
# Linux. On Windows the same thing with a double-click: finsent.bat
# "./finsent.sh sessiz" does the same without opening the browser.
set -u
cd "$(dirname "$0")" || exit 1

URL="http://localhost:8080/app.html"
HEALTH="http://localhost:8080/api/health"
OS="$(uname -s)"

fail() {
  echo "$1" >&2
  exit 1
}

command -v docker >/dev/null 2>&1 || fail "Docker bulunamadı. Önce Docker Desktop'ı kurun: https://www.docker.com/products/docker-desktop/"

if ! docker info >/dev/null 2>&1; then
  echo "Docker çalışmıyor, başlatılıyor. Bir iki dakika sürebilir..."
  case "$OS" in
    MINGW* | MSYS* | CYGWIN*)
      # Through the desktop shell, the way a double-click starts it, never as a child of this
      # shell: started as a child from a tool that keeps its processes in a container of its own,
      # Docker's backend cannot open the socket files of its last session and shows its error
      # window instead of starting (see finsent.bat). explorer.exe always exits with 1.
      explorer.exe 'C:\Program Files\Docker\Docker\Docker Desktop.exe' || true
      ;;
    Darwin) docker desktop start >/dev/null 2>&1 || open -a Docker ;;
    *) docker desktop start >/dev/null 2>&1 || fail "Docker çalışmıyor. Başlatıp yeniden deneyin (ör. sudo systemctl start docker)." ;;
  esac
  tries=0
  until docker info >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -ge 90 ] && fail "Docker 3 dakikada hazır olmadı. Docker Desktop'ı elle açıp yeniden deneyin."
    sleep 2
  done
fi

if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
fi

echo "Servisler başlatılıyor..."
docker compose up -d || fail "Servisler başlatılamadı. Yukarıdaki hataya bakın."

echo "Uygulama bekleniyor..."
tries=0
until curl -s -f -o /dev/null -m 3 "$HEALTH"; do
  tries=$((tries + 1))
  [ "$tries" -ge 90 ] && fail "Uygulama 3 dakikada yanıt vermedi. Durumu görmek için: docker compose ps"
  sleep 2
done

[ "${1:-}" = "sessiz" ] && exit 0       # paylasim.sh: bring the app up, open no browser
echo "Açılıyor: $URL"
case "$OS" in
  Darwin) open "$URL" ;;
  MINGW* | MSYS* | CYGWIN*) cmd //c start "" "$URL" ;;
  *) xdg-open "$URL" >/dev/null 2>&1 || echo "Tarayıcıda açın: $URL" ;;
esac
