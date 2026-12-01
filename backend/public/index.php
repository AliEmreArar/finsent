<?php

declare(strict_types=1);

// Warnings and notices go to the log, never into a response: printed there they would break the
// headers that follow (cookies, JSON) and show file paths to whoever is asking.
ini_set('display_errors', '0');
ini_set('log_errors', '1');

require dirname(__DIR__) . '/vendor/autoload.php';

use FinSent\Auth;
use FinSent\Controllers\AccessController;
use FinSent\Controllers\AccountController;
use FinSent\Controllers\AkdController;
use FinSent\Controllers\AlertController;
use FinSent\Controllers\AnalysisController;
use FinSent\Controllers\DisclosureController;
use FinSent\Controllers\DrawingController;
use FinSent\Controllers\FeedbackController;
use FinSent\Controllers\FundController;
use FinSent\Controllers\InstrumentController;
use FinSent\Controllers\MarketController;
use FinSent\Controllers\ModelController;
use FinSent\Controllers\OverviewController;
use FinSent\Controllers\PairController;
use FinSent\Controllers\PaperController;
use FinSent\Controllers\PatternController;
use FinSent\Controllers\SocialController;
use FinSent\Controllers\StrategyController;
use FinSent\Controllers\TakasController;
use FinSent\Controllers\WorldController;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Router;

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

// The doors of a copy that lets people in by the owner's approval: asking to be let in, waiting,
// and the two pages the owner opens from their mail. These are the only things such a copy does
// for somebody who is not signed in.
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

// Who is asking. At home nobody signs in; on a shared copy every request must come from someone
// who was let in (a session the owner approved, or the token Cloudflare Access signs), and a
// request that changes something must come from the app's own pages.
$isApi = str_starts_with($path, '/api/');
try {
    Auth::boot();
    if ($isApi) {
        Auth::checkOrigin($method);
    }
} catch (HttpError $e) {
    if ($isApi) {
        Http::json(['error' => $e->getMessage()], $e->status);
    } elseif ($e->status === 401 && Auth::mode() === 'approval') {
        // not signed in: the one page a stranger gets, where they ask to be let in
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-store');
        readfile(__DIR__ . '/giris.html');
    } else {
        http_response_code($e->status);
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-store');
        echo '<!doctype html><html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>FinSent</title>',
            '<body style="margin:0;display:grid;place-items:center;min-height:100vh;background:#0b0b0c;color:#e8e8ea;font:15px/1.5 system-ui,sans-serif">',
            '<div style="max-width:420px;padding:24px;text-align:center"><h1 style="font-size:20px;margin:0 0 8px">FinSent</h1><p style="margin:0;color:#a0a0a8">',
            htmlspecialchars($e->getMessage(), ENT_QUOTES), ' Bu sayfa yalnızca davet edilen kişilere açık.</p></div></body></html>';
    }
    return;
}

if (!$isApi) {
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-cache');
    // Every script and style carries the time it last changed in its address, so a newly published
    // version is fetched at once, whatever a browser or Cloudflare's edge has kept of the old one.
    echo preg_replace_callback('#(src|href)="(/assets/[A-Za-z0-9_./-]+\.(?:js|css))"#', function (array $m): string {
        $changed = @filemtime(__DIR__ . $m[2]);
        return $m[1] . '="' . $m[2] . ($changed ? '?v=' . $changed : '') . '"';
    }, (string) file_get_contents(__DIR__ . '/app.html'));
    return;
}

// the agent streams NDJSON itself, so it bypasses the JSON router
if ($path === '/api/agent' && $method === 'POST') {
    try {
        FinSent\Controllers\AgentController::stream();
    } catch (HttpError $e) {
        Http::json(['error' => $e->getMessage()], $e->status);
    }
    return;
}

$router = new Router();
$router->get('/api/health', [OverviewController::class, 'health']);
// the visitor's session, the people the app is shared with, and what they say about it
$router->get('/api/me', [AccountController::class, 'me']);
$router->get('/api/users', [AccountController::class, 'users']);
$router->get('/api/feedback', [FeedbackController::class, 'list']);
$router->post('/api/feedback', [FeedbackController::class, 'create']);
$router->post('/api/feedback/seen', [FeedbackController::class, 'seen']);
$router->post('/api/feedback/{id}', [FeedbackController::class, 'update']);
// who waits to be let in and who is in (owner), and ending one's own session
$router->get('/api/access', [AccessController::class, 'overview']);
$router->post('/api/access/requests/{id}', [AccessController::class, 'decide']);
$router->post('/api/access/people', [AccessController::class, 'person']);
$router->post('/api/access/invite', [AccessController::class, 'rotate']);
$router->post('/api/access/owner-link', [AccessController::class, 'ownerLink']);
$router->post('/api/giris/cik', [AccessController::class, 'signOut']);
$router->get('/api/overview', [OverviewController::class, 'overview']);
$router->get('/api/pipeline', [OverviewController::class, 'pipeline']);
$router->get('/api/market-summary', [OverviewController::class, 'market']);
$router->get('/api/instruments', [InstrumentController::class, 'tiles']);
$router->get('/api/gold-analysis', [InstrumentController::class, 'goldAnalysis']);
$router->get('/api/event-study', [OverviewController::class, 'eventStudy']);
$router->get('/api/news-impact', [OverviewController::class, 'newsImpact']);
$router->get('/api/kap-topics', [OverviewController::class, 'kapTopics']);
$router->get('/api/symbols', [MarketController::class, 'symbols']);
$router->get('/api/market/{symbol}', [MarketController::class, 'series']);
$router->get('/api/quote/{symbol}', [MarketController::class, 'quote']);
$router->get('/api/forecast/{symbol}', [MarketController::class, 'forecast']);
$router->get('/api/social', [SocialController::class, 'latest']);
$router->get('/api/social/{symbol}', [SocialController::class, 'show']);
$router->post('/api/social/{symbol}', [SocialController::class, 'refresh']);
$router->get('/api/brief', [SocialController::class, 'brief']);
$router->get('/api/disclosures', [DisclosureController::class, 'list']);
$router->get('/api/disclosures/{id}', [DisclosureController::class, 'show']);
$router->get('/api/sentiment/{symbol}/daily', [DisclosureController::class, 'dailySentiment']);
$router->get('/api/news-alert/{symbol}', [DisclosureController::class, 'newsAlert']);
$router->get('/api/patterns', [PatternController::class, 'list']);
$router->get('/api/pair/{a}/{b}', [PairController::class, 'show']);
$router->get('/api/drawings/{symbol}', [DrawingController::class, 'show']);
$router->post('/api/drawings/{symbol}', [DrawingController::class, 'save']);
$router->get('/api/alerts', [AlertController::class, 'list']);
$router->post('/api/alerts', [AlertController::class, 'createFromBody']);
$router->post('/api/alerts/check', [AlertController::class, 'check']);
$router->post('/api/alerts/seen', [AlertController::class, 'markSeen']);
$router->post('/api/alerts/{id}/delete', [AlertController::class, 'delete']);
$router->post('/api/analyze', [AnalysisController::class, 'analyze']);
$router->post('/api/insights/{symbol}', [AnalysisController::class, 'insight']);
// strategy lab (backtests run in the browser; these serve data, Grok and saved strategies)
$router->get('/api/strategy/status', [StrategyController::class, 'status']);
$router->get('/api/strategy/data', [StrategyController::class, 'data']);
$router->get('/api/strategy/universe', [StrategyController::class, 'universe']);
$router->post('/api/strategy/generate', [StrategyController::class, 'generate']);
$router->post('/api/strategy/fix', [StrategyController::class, 'fix']);
$router->post('/api/strategy/review', [StrategyController::class, 'review']);
$router->get('/api/strategies', [StrategyController::class, 'list']);
$router->post('/api/strategies', [StrategyController::class, 'save']);
$router->get('/api/strategies/{id}', [StrategyController::class, 'show']);
$router->post('/api/strategies/{id}/delete', [StrategyController::class, 'delete']);
// virtual (paper) portfolios
$router->get('/api/paper', [PaperController::class, 'list']);
$router->post('/api/paper', [PaperController::class, 'create']);
$router->get('/api/paper/{id}', [PaperController::class, 'show']);
$router->post('/api/paper/{id}/order', [PaperController::class, 'order']);
$router->post('/api/paper/{id}/reset', [PaperController::class, 'reset']);
$router->post('/api/paper/{id}/link', [PaperController::class, 'link']);
$router->post('/api/paper/{id}/delete', [PaperController::class, 'delete']);
// markets beyond Borsa İstanbul: crypto pairs and US stocks
$router->get('/api/markets', [WorldController::class, 'markets']);
$router->get('/api/world-scan', [WorldController::class, 'scan']);
$router->get('/api/world/{market}', [WorldController::class, 'overview']);
// walk-forward ranking model: evidence, the basket in force, each stock's rank
$router->get('/api/model-basket', [ModelController::class, 'basket']);
$router->get('/api/model-score/{symbol}', [ModelController::class, 'score']);
// custody (takas): who holds each stock
$router->get('/api/takas', [TakasController::class, 'overview']);
$router->get('/api/takas-study', [TakasController::class, 'study']);
$router->get('/api/takas/broker/{code}', [TakasController::class, 'broker']);
$router->get('/api/takas/{symbol}', [TakasController::class, 'show']);
// broker distribution (AKD): who bought and sold
$router->get('/api/akd', [AkdController::class, 'overview']);
$router->get('/api/akd-study', [AkdController::class, 'study']);
$router->get('/api/akd/broker/{code}', [AkdController::class, 'broker']);
$router->get('/api/akd/{symbol}', [AkdController::class, 'show']);
// investment funds: holdings from KAP's monthly portfolio reports, returns from the public TEFAS table
$router->get('/api/funds', [FundController::class, 'overview']);
$router->get('/api/funds/list', [FundController::class, 'list']);
$router->post('/api/funds/basket', [FundController::class, 'basket']);
$router->get('/api/funds/stock/{symbol}', [FundController::class, 'stock']);
$router->get('/api/funds/founder/{key}', [FundController::class, 'founder']);
$router->get('/api/funds/{code}', [FundController::class, 'show']);

try {
    $router->dispatch($method, rtrim($path, '/') ?: '/');
} catch (HttpError $e) {
    Http::json(['error' => $e->getMessage()], $e->status);
} catch (\PDOException $e) {
    error_log('[finsent] db error: ' . $e->getMessage());
    Http::json(['error' => 'database unavailable'], 503);
} catch (\Throwable $e) {
    error_log('[finsent] ' . $e);
    Http::json(['error' => 'internal error'], 500);
}
