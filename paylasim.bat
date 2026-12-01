@echo off
setlocal EnableExtensions
chcp 65001 >nul
title FinSent paylaşım
rem Shares FinSent with invited people (docs/paylasim.md).
rem
rem   paylasim.bat              a small menu (what a double-click shows)
rem   paylasim.bat baslat       start sharing; starts the app first when it is not running
rem   paylasim.bat yayinla      publish the newest main to the people the app is shared with
rem   paylasim.bat yayinla REF  publish another commit, branch or tag
rem   paylasim.bat durdur       stop sharing (the app at home keeps running)
rem   paylasim.bat durum        what is running and which version is published
rem
rem Two things run while sharing is on (docker compose profile "share"):
rem   web-public  the published copy of the app. It serves the code in .release (a git worktree
rem               at the published commit) and answers only requests signed by Cloudflare Access.
rem   tunnel      the outbound connection to Cloudflare that makes web-public reachable.
rem Before the tunnel starts, and after every publish, the script checks the promise sharing
rem rests on: without a sign-in the published copy answers nothing. If it ever does, sharing stops.
cd /d "%~dp0"

set "REL=.release"
set "LOCAL=http://127.0.0.1:8090"
set "CMD=%~1"
set "REF=%~2"
set "MENU="
if not "%CMD%"=="" goto :dispatch

:menu
set "MENU=1"
echo.
echo   FinSent paylaşım
echo.
echo     1  Paylaşımı başlat
echo     2  Yeni sürümü yayınla
echo     3  Paylaşımı durdur
echo     4  Durum
echo     0  Çıkış
echo.
set "PICK="
set /p "PICK=  Seçim: "
if "%PICK%"=="1" set "CMD=baslat"
if "%PICK%"=="2" set "CMD=yayinla"
if "%PICK%"=="3" set "CMD=durdur"
if "%PICK%"=="4" set "CMD=durum"
if "%PICK%"=="0" exit /b 0
if "%CMD%"=="" exit /b 0
echo.

:dispatch
if /i "%CMD%"=="baslat" goto :baslat
if /i "%CMD%"=="yayinla" goto :yayinla
if /i "%CMD%"=="durdur" goto :durdur
if /i "%CMD%"=="durum" goto :durum
echo Bilinmeyen komut: %CMD%
echo Kullanım: paylasim.bat [baslat ^| yayinla [ref] ^| durdur ^| durum]
goto :fail

rem ------------------------------------------------------------------ start
:baslat
call :settings
if errorlevel 1 goto :fail
call "%~dp0finsent.bat" sessiz
if errorlevel 1 exit /b 1
call :release
if errorlevel 1 goto :fail
echo Yayın kopyası başlatılıyor...
docker compose --profile share up -d web-public
if errorlevel 1 goto :compose_failed
call :closed
if errorlevel 1 goto :fail
echo Tünel başlatılıyor...
docker compose --profile share up -d tunnel
if errorlevel 1 goto :compose_failed
echo.
echo Paylaşım açık.
call :address
call :version
echo Bağlantının kurulduğunu görmek için: paylasim.bat durum
goto :done

rem ------------------------------------------------------------------ publish
:yayinla
if "%REF%"=="" set "REF=origin/main"
where git >nul 2>&1
if errorlevel 1 (
  echo git bulunamadı.
  goto :fail
)
echo GitHub'dan son sürüm alınıyor...
git fetch --quiet origin
if errorlevel 1 (
  echo GitHub'a ulaşılamadı; yayın kopyası değişmedi.
  goto :fail
)
git rev-parse --verify --quiet "%REF%^{commit}" >nul
if errorlevel 1 (
  echo Böyle bir sürüm yok: %REF%
  goto :fail
)
rem A version from before sharing existed has no sign-in layer: it would answer everybody.
git cat-file -e "%REF%:backend/src/Auth.php" 2>nul
if errorlevel 1 (
  echo %REF% sürümünde giriş katmanı yok; yayınlanmadı.
  echo Paylaşım değişikliklerini içeren bir sürüm seç ya da önce onları main'e birleştir.
  goto :fail
)
call :release
if errorlevel 1 goto :fail
git -C "%REL%" checkout --quiet --detach "%REF%"
if errorlevel 1 (
  echo Yayın kopyası güncellenemedi. %REL% klasöründe elle yapılmış değişiklik olabilir.
  goto :fail
)
call :running
if errorlevel 1 goto :published_idle
call :closed
if errorlevel 1 goto :fail
echo Yayınlandı; açık sayfalarda "yeni sürüm" bildirimi birkaç dakika içinde çıkar.
call :version
goto :done

:published_idle
echo Yayın kopyası güncellendi. Paylaşım şu an kapalı; açmak için: paylasim.bat baslat
call :version
goto :done

rem ------------------------------------------------------------------ stop
:durdur
docker compose --profile share stop tunnel web-public
if errorlevel 1 goto :compose_failed
echo Paylaşım durduruldu. Ev kopyası çalışmaya devam ediyor: http://localhost:8080
goto :done

rem ------------------------------------------------------------------ status
:durum
docker compose --profile share ps tunnel web-public
echo.
call :running
if errorlevel 1 (
  echo Paylaşım kapalı.
  call :version
  goto :done
)
call :closed
if errorlevel 1 goto :fail
echo Yayın kopyası giriş istemeyen isteklere kapalı: tamam.
docker compose --profile share logs --tail 200 tunnel 2>nul | findstr /c:"Registered tunnel connection" >nul
if errorlevel 1 (
  echo Tünel henüz Cloudflare'e bağlanmamış görünüyor. Günlüğü: docker compose --profile share logs --tail 30 tunnel
) else (
  echo Tünel Cloudflare'e bağlı.
)
call :address
call :version
where git >nul 2>&1
if errorlevel 1 goto :done
if not exist "%REL%\.git" goto :done
git fetch --quiet origin 2>nul
set "AHEAD="
for /f %%n in ('git rev-list --count "%REL_HEAD%..origin/main" 2^>nul') do set "AHEAD=%%n"
if defined AHEAD if not "%AHEAD%"=="0" echo main'de yayınlanmamış %AHEAD% değişiklik var. Yayınlamak için: paylasim.bat yayinla
goto :done

rem ================================================================== helpers
rem The three values sharing cannot run without, read from .env without ever printing them.
:settings
if not exist ".env" (
  echo .env dosyası yok. Önce finsent.bat ile uygulamayı bir kez aç.
  exit /b 1
)
set "MISSING="
call :has CLOUDFLARE_TUNNEL_TOKEN
call :has FINSENT_ACCESS_TEAM
call :has FINSENT_ACCESS_AUD
if not defined MISSING exit /b 0
echo .env dosyasında şu değerler boş:%MISSING%
echo Nereden alınacakları docs\paylasim.md içinde adım adım yazılı.
exit /b 1

:has
findstr /r /b /c:"%~1=[^ #]" .env >nul 2>&1
if errorlevel 1 set "MISSING=%MISSING% %~1"
exit /b 0

rem The published copy of the code: a git worktree in .release, created at origin/main the first time.
:release
if exist "%REL%\.git" goto :release_check
where git >nul 2>&1
if errorlevel 1 (
  echo git bulunamadı.
  exit /b 1
)
echo Yayın kopyası hazırlanıyor: %REL%
set "AT=%REF%"
if "%AT%"=="" set "AT=origin/main"
git fetch --quiet origin
git cat-file -e "%AT%:backend/src/Auth.php" 2>nul
if errorlevel 1 (
  echo %AT% sürümünde henüz giriş katmanı yok: paylaşım değişiklikleri main'e birleştirilmemiş.
  echo Birleştirdikten sonra yeniden dene. Denemek için başka bir sürüm de yayınlanabilir: paylasim.bat yayinla DAL
  exit /b 1
)
git worktree add --quiet --detach "%REL%" "%AT%"
if errorlevel 1 (
  echo Yayın kopyası oluşturulamadı.
  exit /b 1
)
:release_check
if exist "%REL%\backend\src\Auth.php" exit /b 0
echo Yayın kopyasındaki sürümde giriş katmanı yok; paylaşım başlatılmadı.
echo Güncel sürümü yayınla: paylasim.bat yayinla
exit /b 1

rem errorlevel 0 when the published copy is running
:running
set "UP="
for /f %%i in ('docker compose --profile share ps --status running -q web-public 2^>nul') do set "UP=%%i"
if defined UP exit /b 0
exit /b 1

rem The promise: without a sign-in the published copy answers nothing (HTTP 401). Anything else
rem stops sharing at once, so a wrong version or a missing setting never stays reachable.
:closed
set /a tries=0
:closed_wait
set "CODE=000"
for /f %%c in ('curl -s -o nul -m 5 -w "%%{http_code}" "%LOCAL%/api/health" 2^>nul') do set "CODE=%%c"
if "%CODE%"=="401" exit /b 0
if not "%CODE%"=="000" goto :closed_bad
set /a tries+=1
if %tries% geq 45 goto :closed_bad
ping -n 3 127.0.0.1 >nul
goto :closed_wait
:closed_bad
docker compose --profile share stop tunnel web-public >nul 2>&1
echo.
if "%CODE%"=="200" echo UYARI: Yayın kopyası giriş istemeden yanıt verdi. Paylaşım durduruldu.
if "%CODE%"=="503" echo Yayın kopyası ayarlarını kabul etmedi: FINSENT_ACCESS_TEAM ya da FINSENT_ACCESS_AUD hatalı. Paylaşım durduruldu.
if "%CODE%"=="000" echo Yayın kopyası yanıt vermedi. Paylaşım durduruldu. Günlüğü: docker compose --profile share logs --tail 30 web-public
if not "%CODE%"=="200" if not "%CODE%"=="503" if not "%CODE%"=="000" echo Yayın kopyası beklenmeyen yanıt verdi: HTTP %CODE%. Paylaşım durduruldu.
exit /b 1

:address
set "URL="
for /f "usebackq tokens=1,* delims==" %%a in (`findstr /b /c:"FINSENT_PUBLIC_URL=" .env 2^>nul`) do set "URL=%%b"
if defined URL echo Adres: %URL%
exit /b 0

:version
set "REL_HEAD="
if not exist "%REL%\.git" exit /b 0
for /f %%h in ('git -C "%REL%" rev-parse --short HEAD 2^>nul') do set "REL_HEAD=%%h"
for /f "delims=" %%l in ('git -C "%REL%" log -1 "--format=%%h  %%s  (%%cd)" --date^=short 2^>nul') do echo Yayındaki sürüm: %%l
exit /b 0

:compose_failed
echo Docker komutu başarısız oldu. Yukarıdaki hataya bakın.
goto :fail

:done
if defined MENU (
  echo.
  pause
)
exit /b 0

:fail
echo.
pause
exit /b 1
