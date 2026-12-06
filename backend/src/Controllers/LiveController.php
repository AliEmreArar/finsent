<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * The latest known price of every symbol: one row each in `market_live`, written by the pipeline
 * between two daily closes (Borsa İstanbul about 15 minutes behind, crypto and US as fresh as the
 * job that fetches them). Read from the database only, never from outside, and never kept: the
 * rows change every few minutes without the data version changing.
 *
 * This is a read path that every open page asks every few minutes, so it sends no CREATE TABLE:
 * the table is made by backend/sql/schema.sql and by the pipeline (finsent.live.ensure_tables).
 * On a database that has no such table yet the answer is the empty shape.
 */
final class LiveController
{
    public const MARKETS = ['bist', 'us', 'crypto', 'instrument'];
    /** How far behind the source a market's prices are, in minutes, until the pipeline says so itself. */
    private const DELAY = ['bist' => 15, 'us' => 15, 'crypto' => 0, 'instrument' => 15];       // as pipeline/finsent/live.py DELAY_MIN
    public const SETTINGS_KEY = 'live_prices';

    /** GET /api/live?market=bist|us|crypto|instrument[&symbols=A,B,C] @return array<string,mixed> */
    public static function show(): array
    {
        $market = strtolower(trim((string) Http::query('market', 'bist')));
        if (!in_array($market, self::MARKETS, true)) {
            throw new HttpError(400, 'market: ' . implode('|', self::MARKETS));
        }
        $symbols = [];
        foreach (explode(',', (string) Http::query('symbols', '')) as $s) {
            $s = strtoupper(trim($s));
            if ($s !== '' && preg_match('/^[A-Z0-9]{2,12}$/', $s) && count($symbols) < 200) {
                $symbols[$s] = true;
            }
        }
        return self::of($market, array_keys($symbols));
    }

    /**
     * A market's live rows and what the pipeline said about them (app_settings.live_prices); with
     * no rows, the same shape with nulls. @param list<string> $symbols @return array<string,mixed>
     */
    public static function of(string $market, array $symbols = []): array
    {
        $rows = [];
        $newest = null;
        foreach (self::rows($market, $symbols) as $r) {
            $f = fn(string $k): ?float => $r[$k] !== null ? (float) $r[$k] : null;
            $rows[] = ['symbol' => $r['symbol'], 'price' => (float) $r['price'], 'prev_close' => $f('prev_close'), 'change_pct' => $f('change_pct'),
                       'day_high' => $f('day_high'), 'day_low' => $f('day_low'), 'volume' => $f('volume'), 'bar_time' => (string) $r['bar_time']];
            if ($newest === null || (string) $r['bar_time'] > $newest) {
                $newest = (string) $r['bar_time'];
            }
        }
        $meta = self::meta()[$market] ?? [];
        // what the rows themselves say stands in for whatever the pipeline did not write down
        $asOf = $rows ? (string) ($meta['as_of'] ?? $newest) : null;
        if ($asOf !== null && $newest !== null && $symbols === [] && $newest > $asOf) {
            $asOf = $newest;
        }
        return [
            'market' => $market,
            'as_of' => $asOf,
            'day' => $rows ? (string) ($meta['day'] ?? substr((string) $asOf, 0, 10)) : null,
            'session' => $rows && in_array($meta['session'] ?? null, ['open', 'closed'], true) ? $meta['session'] : null,
            'delay_min' => (int) ($meta['delay_min'] ?? self::DELAY[$market]),
            'rows' => $rows,
        ];
    }

    /** @param list<string> $symbols @return list<array<string,mixed>> */
    private static function rows(string $market, array $symbols): array
    {
        $sql = 'SELECT symbol, price, prev_close, change_pct, day_high, day_low, volume, bar_time FROM market_live WHERE market = ?';
        $params = [$market];
        if ($symbols) {
            $sql .= ' AND symbol IN (' . implode(',', array_fill(0, count($symbols), '?')) . ')';
            $params = [...$params, ...$symbols];
        }
        try {
            return Db::all($sql . ' ORDER BY symbol', $params);
        } catch (\PDOException $e) {
            if (!self::missingTable($e)) {
                throw $e;                              // a lost connection, a wrong column: an error like any other (index.php answers 503)
            }
            return [];                                 // a database older than the table: no live prices yet
        }
    }

    /** MySQL's "table doesn't exist" (1146, SQLSTATE 42S02), as FinSent\Cache tells it. */
    public static function missingTable(\PDOException $e): bool
    {
        return $e->getCode() === '42S02' || (int) ($e->errorInfo[1] ?? 0) === 1146;
    }

    /** app_settings.live_prices: {"bist": {"as_of", "day", "session", "delay_min", "n"}, ...} @return array<string,array<string,mixed>> */
    private static function meta(): array
    {
        try {
            // read directly: the settings class first makes sure of its table, a CREATE statement with every poll
            $row = Db::one('SELECT v FROM app_settings WHERE k = ?', [self::SETTINGS_KEY]);
        } catch (\PDOException $e) {
            if (!self::missingTable($e)) {
                error_log('[finsent] live_prices: ' . $e->getMessage());
            }
            return [];                                 // the rows speak for themselves (as_of from bar_time, the default delay)
        }
        $data = $row ? json_decode((string) $row['v'], true) : null;
        return is_array($data) ? array_filter($data, 'is_array') : [];
    }
}
