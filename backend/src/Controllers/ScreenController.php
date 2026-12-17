<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Services\Screener;

/**
 * GET /api/screen: the stock screener of the #/tarayici page (Services\Screener). Shared (the same
 * for everyone until the data changes), so a screen asked once is kept on the always-on copy; the
 * page asks for the whole market with its filters and sorts the answer itself.
 */
final class ScreenController
{
    /** @return array<string,mixed> */
    public static function run(): array
    {
        $r = Screener::run(Screener::fromQuery($_GET));
        // the whole market is about 630 rows: as columns and rows it is under half the size of a list of objects
        $cols = $r['stocks'] ? array_keys($r['stocks'][0]) : [];
        $r['columns'] = $cols;
        $r['rows'] = array_map('array_values', $r['stocks']);
        unset($r['stocks']);
        return $r + ['kinds' => array_keys(Screener::KINDS), 'sorts' => array_keys(Screener::SORTS)];
    }
}
