<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Http;
use FinSent\Services\Screener;

/**
 * GET /api/screen: the stock screener of the #/tarayici page (Services\Screener). Shared (the same
 * for everyone until the data changes); the page asks for the whole market with its filters and sorts
 * the answer itself. Kept on the always-on copy only for the bare address and the preset screens
 * (Screener::kept): screens of typed numbers have no end of addresses.
 */
final class ScreenController
{
    /** @return array<string,mixed> */
    public static function run(): array
    {
        $r = Screener::run(self::filters());
        // the whole market is about 630 rows: as columns and rows it is under half the size of a list of objects
        $cols = $r['stocks'] ? array_keys($r['stocks'][0]) : [];
        $r['columns'] = $cols;
        $r['rows'] = array_map('array_values', $r['stocks']);
        unset($r['stocks']);
        return $r + ['kinds' => array_keys(Screener::KINDS), 'sorts' => array_keys(Screener::SORTS)];
    }

    /**
     * The request's filters, checked (Screener::fromQuery), with every parameter marked as read (Http::$read):
     * FinSent\Cache keeps a shared answer, and the warm-up after a push stores it, only when the handler read every
     * parameter of the address. fromQuery reads $_GET itself, not through Http::query, and refuses (400) any name it
     * does not know, so each name that gets past it was read.
     * @return array<string,mixed>
     */
    public static function filters(): array
    {
        $f = Screener::fromQuery($_GET);
        foreach (array_keys($_GET) as $k) {
            Http::$read[(string) $k] = true;
        }
        return $f;
    }
}
