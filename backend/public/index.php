<?php

declare(strict_types=1);

// Warnings and notices go to the log, never into a response: printed there they would break the
// headers that follow (cookies, JSON) and show file paths to whoever is asking.
ini_set('display_errors', '0');
ini_set('log_errors', '1');

require dirname(__DIR__) . '/vendor/autoload.php';

use FinSent\Auth;
use FinSent\Brand;
use FinSent\Cache;
use FinSent\Controllers\AccessController;
use FinSent\Controllers\JobController;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Routes;
use FinSent\SignIn;

$path = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

header('Referrer-Policy: same-origin');
header('X-Frame-Options: SAMEORIGIN');
if (Auth::required()) {
    header('X-Robots-Tag: noindex, nofollow');     // a shared copy is for invited people, not for search engines
}

// The strategy sandbox: engine + worker in one script, so its CSP can forbid every script source
// ('unsafe-eval' only: the engine compiles strategy code with new Function). No network, no
// nested workers, no import() or importScripts from strategy code.
if ($path === '/assets/strategy/sandbox.js') {
    header('Content-Type: application/javascript; charset=utf-8');
    header("Content-Security-Policy: default-src 'none'; script-src 'unsafe-eval'; connect-src 'none'; worker-src 'none'");
    header('Cache-Control: no-cache');
    $dir = __DIR__ . '/assets/strategy/';
    echo file_get_contents($dir . 'engine.js'), "\n;\n", file_get_contents($dir . 'worker.js');
    return;
}

if (Auth::required()) {
    SignIn::rememberUrl();      // where this copy is, for the owner's machine (a file check after the first time)
}

// The doors of a copy that lets people in with an e-mail address and a password, behind the owner's
// approval: signing up (or asking for a new password) with the invite code (iste), waiting for the
// owner (durum), signing in (gir), the owner asking for a sign-in link (sahip), and the two pages the
// owner opens from their mail (/onay/..., /gir/...). These are the only things such a copy does for
// somebody who is not signed in; signing out (cik) goes through the router like every signed-in call.
if (Auth::mode() === 'approval') {
    try {
        if ($path === '/api/giris/iste' && $method === 'POST') {
            Auth::checkOrigin($method);
            Http::json(AccessController::request());
            return;
        }
        if ($path === '/api/giris/durum' && $method === 'GET') {
            Http::json(AccessController::status());
            return;
        }
        if ($path === '/api/giris/gir' && $method === 'POST') {
            Auth::checkOrigin($method);
            Http::json(AccessController::login());
            return;
        }
        if ($path === '/api/giris/sahip' && $method === 'POST') {
            Auth::checkOrigin($method);
            Http::json(AccessController::ownerRequest());
            return;
        }
        if (preg_match('#^/(onay|gir)/(\d{1,18})\.([a-f0-9]{64})$#', $path, $m) && in_array($method, ['GET', 'POST'], true)) {
            $m[1] === 'onay' ? AccessController::approvalPage($method, (int) $m[2], $m[3]) : AccessController::ownerPage($method, (int) $m[2], $m[3]);
            return;
        }
    } catch (HttpError $e) {
        Http::json(['error' => $e->getMessage()], $e->status);
        return;
    } catch (\Throwable $e) {
        error_log('[finsent] sign-in: ' . $e);
        Http::json(['error' => 'internal error'], 500);
        return;
    }
}

// The owner's machine, right after it sent new data: one address to compute and keep, so that the
// first visitor does not wait for it (FinSent\Cache). The key in its header is checked against the
// one that machine left in the database; no visitor is signed in for this request, and a handler
// that asked for one would fail.
$warm = null;
if ($path === '/api/warm' && $method === 'POST') {
    try {
        Auth::checkOrigin($method);
        $warm = Cache::warmPath();
    } catch (HttpError $e) {
        Http::json(['error' => $e->getMessage()], $e->status);
        return;
    } catch (\Throwable $e) {
        error_log('[finsent] warm: ' . $e);
        Http::json(['error' => 'internal error'], 500);
        return;
    }
}

// The always-on host, after it rebuilt the model basket: this copy trades the portfolios that follow
// it. Nobody is signed in for this request either; what lets it through is a one-time token whose
// hash that host wrote into the database a moment before (FinSent\JobToken). Anything else gets 403.
$jobs = ['/api/jobs/basket-follow' => 'basketFollow', '/api/jobs/bots-plan' => 'botsPlan', '/api/jobs/bots-run' => 'botsRun',
         '/api/jobs/live-plan' => 'livePlan', '/api/jobs/live-run' => 'liveRun'];
if (isset($jobs[$path]) && $method === 'POST') {
    try {
        Auth::checkOrigin($method);
        Http::json(JobController::{$jobs[$path]}());
    } catch (HttpError $e) {
        Http::json(['error' => $e->getMessage()], $e->status);
    } catch (\Throwable $e) {
        error_log('[finsent] job: ' . $e);
        Http::json(['error' => 'internal error'], 500);
    }
    return;
}

// Who is asking. At home nobody signs in; on a shared copy every request must come from someone
// who was let in (a session the owner approved, or the token Cloudflare Access signs), and a
// request that changes something must come from the app's own pages.
$isApi = str_starts_with($path, '/api/');
try {
    if ($warm === null) {
        Auth::boot();
    }
    if ($isApi) {
        Auth::checkOrigin($method);
    }
} catch (HttpError $e) {
    if ($isApi) {
        Http::json(['error' => $e->getMessage()], $e->status);
    } elseif ($e->status === 401 && Auth::mode() === 'approval') {
        // not signed in: the one page a stranger gets, where they sign in or ask to be let in. It takes passwords:
        // no script but its own files (the same policy .htaccess sends with the static /giris.html)
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-store');
        header("Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; manifest-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");
        readfile(__DIR__ . '/giris.html');
    } else {
        http_response_code($e->status);
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-store');
        echo '<!doctype html><html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>FinSent</title>', Brand::HEAD,
            '<body style="margin:0;display:grid;place-items:center;min-height:100vh;background:#0a0a0b;color:#f4f4f2;font:15px/1.5 system-ui,sans-serif">',
            '<div style="max-width:420px;padding:24px;text-align:center"><h1 style="display:flex;align-items:center;justify-content:center;gap:8px;font-size:20px;line-height:26px;letter-spacing:-.01em;margin:0 0 10px">',
            Brand::MARK, 'FinSent</h1><p style="margin:0;color:#a3a29d">',
            htmlspecialchars($e->getMessage(), ENT_QUOTES), ' Bu sayfa yalnızca davet edilen kişilere açık.</p></div></body></html>';
    }
    return;
}

if (!$isApi) {
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-cache');
    // Every script and style carries the time it last changed in its address, so a newly published
    // version is fetched at once, whatever a browser or Cloudflare's edge has kept of the old one. A meta
    // tag's content is a script's address that a page script loads itself, later (the indicator engine).
    echo preg_replace_callback('#(src|href|content)="(/assets/[A-Za-z0-9_./-]+\.(?:js|css))"#', function (array $m): string {
        $changed = @filemtime(__DIR__ . $m[2]);
        return $m[1] . '="' . $m[2] . ($changed ? '?v=' . $changed : '') . '"';
    }, (string) file_get_contents(__DIR__ . '/app.html'));
    return;
}

// the agent streams NDJSON itself, so it bypasses the JSON router
if ($path === '/api/agent' && $method === 'POST') {
    try {
        FinSent\Controllers\AgentController::stream();
    } catch (\Throwable $e) {
        // before the stream starts the answer is JSON like any other; after it, one more line of the stream
        $public = $e instanceof HttpError ? $e->getMessage()
            : ($e instanceof \PDOException && Db::unreachable($e) ? 'Veritabanına şu an ulaşılamıyor.' : 'Asistan şu an yanıt veremiyor; biraz sonra yeniden dene.');
        if (!$e instanceof HttpError) {
            error_log('[finsent] agent: ' . $e);
        }
        if (headers_sent()) {
            echo json_encode(['type' => 'error', 'text' => $public], JSON_UNESCAPED_UNICODE), "\n";
        } else {
            Http::json(['error' => $public], $e instanceof HttpError ? $e->status
                : ($e instanceof \PDOException && Db::unreachable($e) ? 503 : 500));
        }
    }
    return;
}

$router = Routes::build();

try {
    if ($warm !== null) {
        Http::json(Cache::warm($router, $warm));
    } else {
        $router->dispatch($method, rtrim($path, '/') ?: '/');
    }
} catch (HttpError $e) {
    Http::json(['error' => $e->getMessage()], $e->status);
} catch (\PDOException $e) {
    error_log('[finsent] db error: ' . $e->getMessage());
    // the database being away is a 503; a statement it refused (a bad value, a missing column) is this code's fault
    [$status, $error] = Db::unreachable($e) ? [503, 'database unavailable'] : [500, 'internal error'];
    Http::json(['error' => $error], $status);
} catch (\Throwable $e) {
    error_log('[finsent] ' . $e);
    Http::json(['error' => 'internal error'], 500);
}
