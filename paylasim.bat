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
rem   paylasim.bat durum        what is running, the link to hand out, who waits
rem
rem What runs while sharing is on:
rem   web-public    the published copy of the app. It serves the code in .release (a git worktree
rem                 at the published commit) and answers nothing to somebody who was not let in.
rem   tunnel        with CLOUDFLARE_TUNNEL_TOKEN in .env: a Cloudflare Tunnel on your own domain.
rem   tunnel-quick  without it: a Cloudflare Quick Tunnel. No account, no domain, but a temporary
rem                 address that changes on every start.
rem Before a tunnel starts, and after every publish, the script checks the promise sharing rests
rem on: without a sign-in the published copy answers nothing. If it ever does, sharing stops.
cd /d "%~dp0"

set "REL=.release"
set "LOCAL=http://127.0.0.1:8090"
set "ALL=--profile share --profile share-quick"
set "CLI=docker compose %ALL% exec -T web-public php /var/www/html/src/cli.php"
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
docker compose %ALL% up -d web-public
if errorlevel 1 goto :compose_failed
call :closed
if errorlevel 1 goto :fail
if defined NAMED goto :start_named

echo Geçici bağlantı açılıyor...
docker compose --profile share-quick up -d tunnel-quick
if errorlevel 1 goto :compose_failed
call :quick_address
if errorlevel 1 goto :fail
goto :started

:start_named
echo Tünel başlatılıyor...
docker compose --profile share up -d tunnel
if errorlevel 1 goto :compose_failed

:started
echo.
echo Paylaşım açık.
call :link copy
call :version
if not defined NAMED echo Bu adres geçicidir: paylaşım her yeniden başladığında değişir ve içeridekilerin yeniden onay alması gerekir.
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
git cat-file -e "%REF%:backend/src/SignIn.php" 2>nul
if errorlevel 1 (
  echo %REF% sürümünde giriş katmanı yok; yayınlanmadı.
  echo Paylaşım değişikliklerini içeren bir sürüm seç ya da önce onları main'e birleştir.
  goto :fail
)
rem Nor one from before the password sign-in: there an approved friend's address alone let anybody in.
git grep -q "const PASSWORD_SIGNIN" "%REF%" -- backend/src/SignIn.php 2>nul
if errorlevel 1 (
  echo %REF% şifreli girişten önceki bir sürüm; yayınlanmadı.
  echo O sürümde onaylı bir arkadaşının e-posta adresini yazan herkes şifresiz girer. Daha yeni bir sürüm seç.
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
rem a temporary address dies with its tunnel: forget it, so no link to it is handed out
call :quick_running
if not errorlevel 1 %CLI% public-url - >nul 2>&1
docker compose %ALL% stop tunnel tunnel-quick web-public
if errorlevel 1 goto :compose_failed
echo Paylaşım durduruldu. Ev kopyası çalışmaya devam ediyor: http://localhost:8080
goto :done

rem ------------------------------------------------------------------ status
:durum
docker compose %ALL% ps tunnel tunnel-quick web-public
echo.
call :running
if errorlevel 1 (
  echo Paylaşım kapalı.
  call :version
  goto :done
)
call :closed
if errorlevel 1 goto :fail
echo Yayın kopyası giriş yapmamış isteklere kapalı: tamam.
call :quick_running
if not errorlevel 1 (
  echo Geçici bağlantı açık.
  goto :durum_rest
)
docker compose --profile share logs --tail 200 tunnel 2>nul | findstr /c:"Registered tunnel connection" >nul
if errorlevel 1 (
  echo Tünel Cloudflare'e bağlı görünmüyor. Günlüğü: docker compose --profile share logs --tail 30 tunnel
) else (
  echo Tünel Cloudflare'e bağlı.
)
:durum_rest
call :link
set "WAIT="
for /f %%n in ('%CLI% pending 2^>nul') do set "WAIT=%%n"
if defined WAIT if not "%WAIT%"=="0" echo Erişim bekleyen: %WAIT% kişi. Onaylamak için uygulamada Sistem sayfası.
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
rem What .env says about sharing, read without ever printing a value.
rem   NAMED   defined when a tunnel token is set (your own domain); otherwise a temporary address
:settings
if not exist ".env" (
  echo .env dosyası yok. Önce finsent.bat ile uygulamayı bir kez aç.
  exit /b 1
)
set "NAMED="
call :has CLOUDFLARE_TUNNEL_TOKEN
if not errorlevel 1 set "NAMED=1"
findstr /r /b /c:"FINSENT_SIGNIN=access" .env >nul 2>&1
if errorlevel 1 goto :settings_approval

rem sign-in left to Cloudflare Access: the tunnel and the two Access values are needed
set "MISSING="
if not defined NAMED set "MISSING= CLOUDFLARE_TUNNEL_TOKEN"
call :has FINSENT_ACCESS_TEAM
if errorlevel 1 set "MISSING=%MISSING% FINSENT_ACCESS_TEAM"
call :has FINSENT_ACCESS_AUD
if errorlevel 1 set "MISSING=%MISSING% FINSENT_ACCESS_AUD"
if not defined MISSING exit /b 0
echo .env dosyasında FINSENT_SIGNIN=access yazıyor ama şu değerler boş:%MISSING%
echo Nereden alınacakları docs\paylasim.md içinde yazılı.
exit /b 1

:settings_approval
call :has FINSENT_OWNER_EMAILS
if errorlevel 1 echo Not: .env içinde FINSENT_OWNER_EMAILS boş. Onay e-postası gönderilemez; istekleri evdeki uygulamadan, Sistem sayfasından onaylarsın.
call :has RESEND_API_KEY
if errorlevel 1 echo Not: .env içinde RESEND_API_KEY boş. Onay istekleri e-postayla gelmez; yalnızca uygulamadaki Sistem sayfasında görünür.
if defined NAMED call :has FINSENT_PUBLIC_URL
if defined NAMED if errorlevel 1 echo Not: .env içinde FINSENT_PUBLIC_URL boş. Alan adındaki adresi oraya yaz; davet bağlantısı ve e-postalardaki bağlantılar onu kullanır.
exit /b 0

rem errorlevel 0 when .env has a non-empty value for %1
:has
findstr /r /b /c:"%~1=[^ #]" .env >nul 2>&1
exit /b %errorlevel%

rem The published copy of the code: a git worktree in .release, created the first time.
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
git cat-file -e "%AT%:backend/src/SignIn.php" 2>nul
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
if exist "%REL%\backend\src\SignIn.php" exit /b 0
echo Yayın kopyasındaki sürümde giriş katmanı yok; paylaşım başlatılmadı.
echo Güncel sürümü yayınla: paylasim.bat yayinla
exit /b 1

rem errorlevel 0 when the published copy is running
:running
set "UP="
for /f %%i in ('docker compose %ALL% ps --status running -q web-public 2^>nul') do set "UP=%%i"
if defined UP exit /b 0
exit /b 1

rem errorlevel 0 when the temporary tunnel is running
:quick_running
set "QUP="
for /f %%i in ('docker compose --profile share-quick ps --status running -q tunnel-quick 2^>nul') do set "QUP=%%i"
if defined QUP exit /b 0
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
docker compose %ALL% stop tunnel tunnel-quick web-public >nul 2>&1
echo.
if "%CODE%"=="200" echo UYARI: Yayın kopyası giriş istemeden yanıt verdi. Paylaşım durduruldu.
if "%CODE%"=="503" echo Yayın kopyası ayarlarını kabul etmedi: FINSENT_ACCESS_TEAM ya da FINSENT_ACCESS_AUD hatalı. Paylaşım durduruldu.
if "%CODE%"=="000" echo Yayın kopyası yanıt vermedi. Paylaşım durduruldu. Günlüğü: docker compose %ALL% logs --tail 30 web-public
if not "%CODE%"=="200" if not "%CODE%"=="503" if not "%CODE%"=="000" echo Yayın kopyası beklenmeyen yanıt verdi: HTTP %CODE%. Paylaşım durduruldu.
exit /b 1

rem The temporary tunnel prints its address in its log. It is read there and recorded in the app,
rem so the invite link and the links in the owner's mail point at it.
:quick_address
set /a tries=0
:quick_wait
set "ADDR="
for /f "delims=" %%u in ('docker compose --profile share-quick logs --no-log-prefix tunnel-quick 2^>^&1 ^| %CLI% tunnel-url 2^>nul') do set "ADDR=%%u"
if defined ADDR exit /b 0
set /a tries+=1
if %tries% geq 30 goto :quick_bad
ping -n 3 127.0.0.1 >nul
goto :quick_wait
:quick_bad
echo Geçici bağlantı kurulamadı (internet bağlantısı ya da Cloudflare). Günlüğü: docker compose --profile share-quick logs --tail 30 tunnel-quick
docker compose --profile share-quick stop tunnel-quick >nul 2>&1
exit /b 1

rem The link to hand out (the address with the invite code). "call :link copy" also puts it on the clipboard.
:link
set "LINK="
for /f "delims=" %%u in ('%CLI% invite-link 2^>nul') do set "LINK=%%u"
if not defined LINK exit /b 0
if /i not "%LINK:~0,4%"=="http" (
  echo %LINK% - adres henüz bilinmiyor
  exit /b 0
)
echo Arkadaşlarına vereceğin bağlantı:
echo   %LINK%
rem on the clipboard only when sharing was just started: a status check must not replace what the user copied
if not "%~1"=="copy" exit /b 0
echo %LINK%| clip >nul 2>&1
if not errorlevel 1 echo (panoya kopyalandı)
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
