@echo off
setlocal EnableExtensions
chcp 65001 >nul
title FinSent
rem Opens FinSent with one double-click: starts Docker Desktop if it is not running, brings the
rem services up, waits until the app answers and opens it in the default browser.
rem The window closes by itself when all went well and stays open with the reason when not.
rem "finsent.bat sessiz" does the same without opening the browser (paylasim.bat uses it).
cd /d "%~dp0"

set "URL=http://localhost:8080/app.html"
set "HEALTH=http://localhost:8080/api/health"

where docker >nul 2>&1
if errorlevel 1 (
  echo Docker bulunamadı. Önce Docker Desktop'ı kurun: https://www.docker.com/products/docker-desktop/
  goto :fail
)

docker info >nul 2>&1
if not errorlevel 1 goto :docker_ready
echo Docker çalışmıyor, başlatılıyor. Bir iki dakika sürebilir...
rem Docker Desktop is started through the desktop shell (explorer), the way a double-click on its
rem icon starts it, and never as a child of this window. Started as a child ("docker desktop
rem start", or "start" on the exe) it inherits whatever this window runs in. Run from a tool
rem that keeps its processes in a container of its own (Claude's desktop app does), Docker's
rem backend then cannot open the socket files its last session left behind, stops with "The file
rem cannot be accessed by the system" and shows its error window instead of starting.
set "DD=%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
if not exist "%DD%" set "DD=%LOCALAPPDATA%\Programs\Docker\Docker\Docker Desktop.exe"
if exist "%DD%" goto :start_docker
echo Docker Desktop bulunamadı. Elle açıp yeniden deneyin.
goto :fail

:start_docker
explorer.exe "%DD%"
set /a tries=0

:wait_docker
docker info >nul 2>&1
if not errorlevel 1 goto :docker_ready
set /a tries+=1
if %tries% geq 90 (
  echo Docker 3 dakikada hazır olmadı. Docker Desktop'ı elle açıp yeniden deneyin.
  goto :fail
)
ping -n 3 127.0.0.1 >nul
goto :wait_docker

:docker_ready
if not exist ".env" if exist ".env.example" copy /y ".env.example" ".env" >nul

echo Servisler başlatılıyor...
docker compose up -d
if errorlevel 1 (
  echo Servisler başlatılamadı. Yukarıdaki hataya bakın.
  goto :fail
)

echo Uygulama bekleniyor...
set /a tries=0

:wait_web
curl -s -f -o nul -m 3 "%HEALTH%"
if not errorlevel 1 goto :open
set /a tries+=1
if %tries% geq 90 (
  echo Uygulama 3 dakikada yanıt vermedi. Durumu görmek için bu klasörde: docker compose ps
  goto :fail
)
ping -n 3 127.0.0.1 >nul
goto :wait_web

:open
if /i "%~1"=="sessiz" exit /b 0
echo Açılıyor: %URL%
start "" "%URL%"
exit /b 0

:fail
echo.
pause
exit /b 1
