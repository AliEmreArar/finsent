<?php

declare(strict_types=1);

require dirname(__DIR__) . '/vendor/autoload.php';

use FinSent\Controllers\AkdController;
use FinSent\Controllers\AlertController;
use FinSent\Controllers\AnalysisController;
use FinSent\Controllers\DisclosureController;
use FinSent\Controllers\DrawingController;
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

if (!str_starts_with($path, '/api/')) {
    header('Content-Type: text/html; charset=utf-8');
    readfile(__DIR__ . '/app.html');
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
