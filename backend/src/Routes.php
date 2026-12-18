<?php

declare(strict_types=1);

namespace FinSent;

use FinSent\Controllers\AccessController;
use FinSent\Controllers\AccountController;
use FinSent\Controllers\AgentController;
use FinSent\Controllers\AkdController;
use FinSent\Controllers\AlertController;
use FinSent\Controllers\AnalysisController;
use FinSent\Controllers\DisclosureController;
use FinSent\Controllers\DrawingController;
use FinSent\Controllers\ExchangeController;
use FinSent\Controllers\FeedbackController;
use FinSent\Controllers\FinancialsController;
use FinSent\Controllers\FundController;
use FinSent\Controllers\HostController;
use FinSent\Controllers\InstrumentController;
use FinSent\Controllers\LiveController;
use FinSent\Controllers\MarketController;
use FinSent\Controllers\MemoryController;
use FinSent\Controllers\ModelController;
use FinSent\Controllers\OverviewController;
use FinSent\Controllers\PairController;
use FinSent\Controllers\PaperController;
use FinSent\Controllers\PatternController;
use FinSent\Controllers\ProfileController;
use FinSent\Controllers\ScreenController;
use FinSent\Controllers\SocialController;
use FinSent\Controllers\StrategyController;
use FinSent\Controllers\TakasController;
use FinSent\Controllers\ViopController;
use FinSent\Controllers\WatchlistController;
use FinSent\Controllers\WorldController;
use FinSent\Services\Screener;

/**
 * Every address of the JSON API. `shared` marks the answers that are the same for every visitor
 * until the data changes (Router::shared says what that asks of a handler); `get` and `post` are
 * everything else.
 */
final class Routes
{
    public static function build(): Router
    {
        $router = new Router();
        $noSearch = fn(): bool => Http::query('q') === null;        // a free-text search has no end of answers to keep
        $router->get('/api/health', [OverviewController::class, 'health']);
        $router->get('/api/host-status', [HostController::class, 'status']);                // what the always-on host reported an hour ago at most: it changes without a data version, and the owner gets more of it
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
        $router->get('/api/access/sessions', [AccessController::class, 'sessions']);
        $router->post('/api/access/sessions/{id}/{action}', [AccessController::class, 'sessionAction']);   // end | vouch
        // the visitor's own profile: name, password, sessions
        $router->get('/api/me/profile', [ProfileController::class, 'show']);
        $router->post('/api/me/name', [ProfileController::class, 'name']);
        $router->post('/api/me/password', [ProfileController::class, 'password']);
        $router->post('/api/me/sessions/end-others', [ProfileController::class, 'endOthers']);
        $router->post('/api/me/sessions/{id}/end', [ProfileController::class, 'endSession']);
        $router->shared('/api/overview', [OverviewController::class, 'overview']);
        $router->shared('/api/pipeline', [OverviewController::class, 'pipeline']);
        $router->shared('/api/market-summary', [OverviewController::class, 'market']);
        $router->shared('/api/instruments', [InstrumentController::class, 'tiles']);
        $router->shared('/api/gold-analysis', [InstrumentController::class, 'goldAnalysis']);
        $router->shared('/api/metals', [InstrumentController::class, 'metals']);            // the precious-metals page: daily closes only, the price now comes from /api/live
        $router->shared('/api/event-study', [OverviewController::class, 'eventStudy']);
        $router->shared('/api/news-impact', [OverviewController::class, 'newsImpact']);
        $router->shared('/api/kap-topics', [OverviewController::class, 'kapTopics']);
        $router->shared('/api/symbols', [MarketController::class, 'symbols'], $noSearch);
        // daily, weekly and monthly bars come from the database; 15-minute and hourly ones are asked from outside each time
        $router->shared('/api/market/{symbol}', [MarketController::class, 'series'],
            fn(): bool => !in_array(Http::query('interval', '1d'), ['15m', '1h', '4h'], true));
        $router->get('/api/quote/{symbol}', [MarketController::class, 'quoteOrLast']);      // the price now, from outside; when the source fails, the last one known (marked stale)
        $router->get('/api/live', [LiveController::class, 'show']);                         // the latest prices the pipeline wrote: they change between two data versions
        $router->shared('/api/forecast/{symbol}', [MarketController::class, 'forecast']);
        // the social pulse is written by this copy itself when somebody asks for a fresh one
        $router->get('/api/social', [SocialController::class, 'latest']);
        $router->get('/api/social-trending', [SocialController::class, 'trending']);        // the host's ranked list: it changes at noon without a data version
        $router->get('/api/social/{symbol}', [SocialController::class, 'show']);
        $router->post('/api/social/{symbol}', [SocialController::class, 'refresh']);
        $router->get('/api/brief', [SocialController::class, 'brief']);
        $router->shared('/api/disclosures', [DisclosureController::class, 'list'], $noSearch);
        $router->shared('/api/disclosures/{id}', [DisclosureController::class, 'show']);
        $router->shared('/api/sentiment/{symbol}/daily', [DisclosureController::class, 'dailySentiment']);
        $router->get('/api/kap-live', [DisclosureController::class, 'fresh']);               // disclosures newer than a page's kept list: they arrive every few minutes, without a data version
        $router->get('/api/news-alert/{symbol}', [DisclosureController::class, 'newsAlert']);   // not kept: a strongly negative disclosure raises the badge when it arrives
        $router->shared('/api/patterns', [PatternController::class, 'list']);
        // the stock screener (#/tarayici): kept for the bare address and the preset screens only; a screen of typed numbers
        // has no end of addresses (as a search has none), so it is computed each time
        $router->shared('/api/screen', [ScreenController::class, 'run'], fn(): bool => Screener::kept($_GET));
        $router->shared('/api/pair/{a}/{b}', [PairController::class, 'show']);
        $router->get('/api/drawings/{symbol}', [DrawingController::class, 'show']);
        $router->post('/api/drawings/{symbol}', [DrawingController::class, 'save']);
        $router->get('/api/alerts', [AlertController::class, 'list']);
        $router->post('/api/alerts', [AlertController::class, 'createFromBody']);
        $router->post('/api/alerts/check', [AlertController::class, 'check']);
        $router->post('/api/alerts/seen', [AlertController::class, 'markSeen']);
        $router->post('/api/alerts/{id}/delete', [AlertController::class, 'delete']);
        // the symbols a person follows (the star on the stock page, "Takip listem" on the market page)
        $router->get('/api/watchlist', [WatchlistController::class, 'list']);
        $router->post('/api/watchlist', [WatchlistController::class, 'add']);
        $router->post('/api/watchlist/{symbol}/delete', [WatchlistController::class, 'delete']);
        $router->post('/api/analyze', [AnalysisController::class, 'analyze']);
        $router->post('/api/insights/{symbol}', [AnalysisController::class, 'insight']);
        // the assistant's own address (POST /api/agent) streams and is answered before the router; this prices one of its plans anew for the card that applies it
        $router->post('/api/agent/plan', [AgentController::class, 'plan']);
        // what the app keeps of each person: the assistant's conversation (on every device) and its lasting memory
        $router->get('/api/agent/history', [MemoryController::class, 'history']);
        $router->post('/api/agent/history', [MemoryController::class, 'saveHistory']);
        $router->get('/api/memory', [MemoryController::class, 'list']);
        $router->post('/api/memory', [MemoryController::class, 'add']);
        $router->post('/api/memory/{id}/delete', [MemoryController::class, 'delete']);
        // strategy lab (backtests run in the browser; these serve data, Grok and saved strategies)
        $router->get('/api/strategy/status', [StrategyController::class, 'status']);
        $router->get('/api/strategy/data', [StrategyController::class, 'data']);              // any basket, any dates: too many answers, each large
        $router->shared('/api/strategy/universe', [StrategyController::class, 'universe']);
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
        // the visitor's own Binance account: key (kept encrypted), balances, orders by hand, strategies that trade it
        $router->get('/api/exchange', [ExchangeController::class, 'overview']);
        $router->get('/api/exchange/account', [ExchangeController::class, 'account']);
        $router->post('/api/exchange/keys', [ExchangeController::class, 'saveKey']);
        $router->post('/api/exchange/keys/{network}/delete', [ExchangeController::class, 'deleteKey']);
        $router->post('/api/exchange/order', [ExchangeController::class, 'order']);
        $router->post('/api/exchange/bots', [ExchangeController::class, 'createBot']);
        $router->post('/api/exchange/bots/{id}/{action}', [ExchangeController::class, 'botAction']);
        $router->get('/api/exchange/bots/{id}/history', [ExchangeController::class, 'botHistory']);
        // markets beyond Borsa İstanbul: crypto pairs and US stocks
        $router->shared('/api/markets', [WorldController::class, 'markets']);
        $router->shared('/api/world-scan', [WorldController::class, 'scan']);
        $router->shared('/api/world/{market}', [WorldController::class, 'overview']);
        // walk-forward ranking model: evidence, the basket in force (with the visitor's own portfolios that follow it), each stock's rank
        $router->get('/api/model-basket', [ModelController::class, 'basket']);
        $router->get('/api/model-score/{symbol}', [ModelController::class, 'score']);       // a window counted back from today's date
        // custody (takas): who holds each stock
        $router->shared('/api/takas', [TakasController::class, 'overview']);
        $router->shared('/api/takas-study', [TakasController::class, 'study']);
        $router->shared('/api/takas/broker/{code}', [TakasController::class, 'broker']);
        $router->shared('/api/takas/{symbol}', [TakasController::class, 'show']);
        // broker distribution (AKD): who bought and sold
        $router->shared('/api/akd', [AkdController::class, 'overview']);
        $router->shared('/api/akd-study', [AkdController::class, 'study']);
        $router->shared('/api/akd/broker/{code}', [AkdController::class, 'broker']);
        $router->shared('/api/akd/{symbol}', [AkdController::class, 'show']);
        // investment funds: holdings from KAP's monthly portfolio reports, returns from the public TEFAS table
        $router->shared('/api/funds', [FundController::class, 'overview']);
        $router->shared('/api/funds/list', [FundController::class, 'list'], $noSearch);
        $router->post('/api/funds/basket', [FundController::class, 'basket']);
        $router->shared('/api/funds/stock/{symbol}', [FundController::class, 'stock']);
        $router->shared('/api/funds/founder/{key}', [FundController::class, 'founder']);
        $router->shared('/api/funds/{code}', [FundController::class, 'show']);
        // companies' financial statements (Borsa İstanbul from the reports filed with KAP, US stocks from SEC), written by the host
        $router->shared('/api/financials/{symbol}', [FinancialsController::class, 'show']);
        $router->shared('/api/financials/{symbol}/ratios', [FinancialsController::class, 'ratiosOnly']);   // the page's key figures only
        // VİOP (Borsa İstanbul futures and options), end of day from the exchange's daily bulletin; written by the host's viop job
        $router->shared('/api/viop', [ViopController::class, 'overview']);
        $router->shared('/api/viop/{symbol}', [ViopController::class, 'show']);
        return $router;
    }
}
