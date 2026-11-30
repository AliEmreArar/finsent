<?php

declare(strict_types=1);

namespace FinSent;

/**
 * The markets the app shows. Borsa İstanbul is the home market, with everything that is built on
 * it (KAP, custody, broker distribution, funds, the model). Crypto pairs (Binance spot) and US
 * stocks (S&P 500 members) live in the same price table, told apart by `source`; their prices and
 * their traded value (the `volume_try` column, the name notwithstanding) are in US dollars.
 */
final class Markets
{
    /** benchmark: what a portfolio of the market is compared with; min_value: traded value (in the
     *  market's currency) below which a mover is not listed; year: bars in a year. */
    public const ALL = [
        'bist' => ['name' => 'BIST', 'long' => 'Borsa İstanbul', 'benchmark' => 'XU100', 'currency' => 'TRY',
                   'fractional' => false, 'min_value' => 5e7, 'year' => 252],
        'crypto' => ['name' => 'Kripto', 'long' => 'Kripto paralar', 'benchmark' => 'BTCUSDT', 'currency' => 'USD',
                     'fractional' => true, 'min_value' => 5e6, 'year' => 365],
        'us' => ['name' => 'ABD', 'long' => 'ABD hisseleri', 'benchmark' => 'SPX', 'currency' => 'USD',
                 'fractional' => false, 'min_value' => 1e8, 'year' => 252],
    ];
    /** SQL: a row of a Borsa İstanbul stock (not an instrument, not a row of another market). */
    public const BIST_ROWS = "source NOT IN ('instrument', 'crypto', 'us')";
    /** US tickers with a class letter are stored without the dot; Yahoo writes them with a dash. */
    public const US_YAHOO = ['BRKB' => 'BRK-B', 'BFB' => 'BF-B'];

    /** @var array<string,string> */
    private static array $cache = [];

    public static function bistRows(string $alias = ''): string
    {
        return ($alias !== '' ? "$alias." : '') . self::BIST_ROWS;
    }

    /** The market named in a request ("bist" when none is). */
    public static function valid(?string $market, bool $worldOnly = false): string
    {
        $m = strtolower(trim((string) ($market ?? '')));
        $m = $m === '' ? 'bist' : $m;
        if (!isset(self::ALL[$m]) || ($worldOnly && $m === 'bist')) {
            throw new HttpError(400, 'market: ' . implode('|', array_keys($worldOnly ? array_diff_key(self::ALL, ['bist' => 1]) : self::ALL)));
        }
        return $m;
    }

    /** The market a symbol trades in, by its newest stored row. Instruments (gold, FX, indices) count as "bist". */
    public static function of(string $symbol): string
    {
        if (isset(self::$cache[$symbol])) {
            return self::$cache[$symbol];
        }
        $row = Db::one('SELECT source FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        $src = (string) ($row['source'] ?? '');
        return self::$cache[$symbol] = isset(self::ALL[$src]) && $src !== 'bist' ? $src : 'bist';
    }

    /** @return array{name:string,long:string,benchmark:string,currency:string,fractional:bool,min_value:float,year:int} */
    public static function info(string $market): array
    {
        return self::ALL[$market] ?? self::ALL['bist'];
    }

    public static function isWorld(string $symbol): bool
    {
        return self::of($symbol) !== 'bist';
    }

    /** For tests: forget what was looked up, or say what a symbol's market is without a database. */
    public static function prime(array $map = []): void
    {
        self::$cache = $map;
    }
}
