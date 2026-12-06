<?php

declare(strict_types=1);

namespace FinSent\Services;

/** What Binance refused, in words a person can act on (Binance::explain), with its own code and the HTTP status. */
final class BinanceError extends \RuntimeException
{
    public function __construct(string $message, public readonly int $binanceCode, public readonly int $httpStatus)
    {
        parent::__construct($message);
    }
}
