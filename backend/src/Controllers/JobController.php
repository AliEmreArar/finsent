<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\JobToken;
use FinSent\Http;
use FinSent\Services\BasketFollow;
use FinSent\Services\TradeBots;

/**
 * Work this copy does when the always-on host asks for it. Nobody is signed in for such a request:
 * what lets it through is a one-time token whose hash the host wrote into the database a moment
 * before (FinSent\JobToken). backend/public/index.php answers these addresses before it asks who
 * the visitor is, and they are not in the router.
 */
final class JobController
{
    /**
     * POST /api/jobs/basket-follow (header X-FinSent-Job): the portfolios that follow the model
     * basket, everyone's, are brought to the basket in force. Counts only in the answer.
     * @return array<string,mixed>
     */
    public static function basketFollow(): array
    {
        JobToken::redeem('basket-follow', (string) ($_SERVER['HTTP_X_FINSENT_JOB'] ?? ''), AccessController::client()['ip']);
        // done for every owner, as nobody: code on the way that asked who the visitor is would fail here, loudly
        return Auth::sealed(fn() => BasketFollow::run());
    }

    /**
     * POST /api/jobs/bots-plan: the Binance followers' strategies to run for yesterday's candle (code, settings and
     * market data; nothing of anybody's keys or accounts). The host runs them in its sandbox.
     * @return array<string,mixed>
     */
    public static function botsPlan(): array
    {
        JobToken::redeem('bots-plan', (string) ($_SERVER['HTTP_X_FINSENT_JOB'] ?? ''), AccessController::client()['ip']);
        return Auth::sealed(fn() => TradeBots::jobs());
    }

    /**
     * POST /api/jobs/bots-run {as_of, results}: what each strategy wants to hold; each bot is brought to it on Binance.
     * @return array<string,mixed> counts only
     */
    public static function botsRun(): array
    {
        JobToken::redeem('bots-run', (string) ($_SERVER['HTTP_X_FINSENT_JOB'] ?? ''), AccessController::client()['ip']);
        $body = Http::body();
        return Auth::sealed(fn() => TradeBots::runAll($body));
    }

    /**
     * POST /api/jobs/live-plan: the live and AI bots the host's daemon should run (asked once a minute). Strategy code,
     * the person's strategy text and each bot's own money and coins; nothing of anybody's keys or who they are.
     * @return array<string,mixed>
     */
    public static function livePlan(): array
    {
        JobToken::redeem('live-plan', (string) ($_SERVER['HTTP_X_FINSENT_JOB'] ?? ''), AccessController::client()['ip']);
        return Auth::sealed(fn() => TradeBots::livePlan());
    }

    /**
     * POST /api/jobs/live-run {results: [{bot, bar_at, ok, targets | error, reason?, stop?}]}: a bar has closed and a bot's
     * weights changed; it is brought to them on Binance after this copy's own checks.
     * @return array<string,mixed> per bot: status and the number of orders
     */
    public static function liveRun(): array
    {
        JobToken::redeem('live-run', (string) ($_SERVER['HTTP_X_FINSENT_JOB'] ?? ''), AccessController::client()['ip']);
        $body = Http::body();
        return Auth::sealed(fn() => TradeBots::liveRun($body));
    }
}
