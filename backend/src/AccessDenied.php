<?php

declare(strict_types=1);

namespace FinSent;

/** A sign-in token that did not verify. `unknownKey`: its key is not among the certificates we hold (they may have rotated). */
final class AccessDenied extends \RuntimeException
{
    public function __construct(string $message, public readonly bool $unknownKey = false)
    {
        parent::__construct($message);
    }
}
