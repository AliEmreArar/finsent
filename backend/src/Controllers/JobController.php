<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\JobToken;
use FinSent\Services\BasketFollow;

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
}
