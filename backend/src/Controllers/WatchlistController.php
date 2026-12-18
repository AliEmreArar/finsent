<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Markets;

/**
 * The symbols a person follows ("Takip listem"): a star on the stock / coin page adds or removes one, the market page
 * shows the list with live prices, and the assistant reads it (get_watchlist). Kept in the database like drawings and
 * alerts, in the person's own rows (owner = their address, '' for the app's owner), so the list is the same on the
 * phone and on the computer.
 *
 * `market` is the live market the symbol's prices come from (bist, crypto, us or instrument for gold, FX and the
 * indices): the page asks /api/live for those markets only. It is read from the price table when the symbol is added,
 * never taken from the request, so a symbol cannot be filed under a market it does not trade in.
 */
final class WatchlistController
{
    public const MAX_ITEMS = 50;
    private static bool $ensured = false;

    /**
     * Only the writes send the CREATE TABLE: the market page reads the list on every visit, and a read path that
     * every page asks carries no DDL (LiveController says why). A read before the first write finds no table: an empty list.
     */
    private static function ensureTable(): void
    {
        if (self::$ensured) {
            return;
        }
        Db::exec("CREATE TABLE IF NOT EXISTS watchlist (
            owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
            symbol      VARCHAR(12)  NOT NULL,
            market      VARCHAR(12)  NOT NULL DEFAULT 'bist',
            sort        INT          NOT NULL DEFAULT 0,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (owner, symbol)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
        self::$ensured = true;
    }

    /**
     * The live market of a stored source (pure; tested): a market of Markets::ALL or "instrument" (gold, FX and the
     * indices have their own /api/live market), every other source is a BIST stock. Not Markets::of: that one files the
     * instruments under "bist", whose live answer has no row for them.
     */
    public static function marketOf(?string $source): string
    {
        $src = (string) $source;
        return $src === 'instrument' || isset(Markets::ALL[$src]) ? $src : 'bist';
    }

    /** SQL (pure; tested): the newest daily bar of each of $n symbols, one bound symbol each, as one UNION ALL. */
    public static function newestBars(int $n): string
    {
        return implode(' UNION ALL ', array_fill(0, $n,
            '(SELECT symbol, close, pct_change, trade_date FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1)'));
    }

    /**
     * The person's list, in their order, with each symbol's last daily close and change (the page lays the live price
     * over it once there is one of a later day). @return list<array<string,mixed>>
     */
    public static function items(): array
    {
        try {
            $rows = Db::all('SELECT symbol, market FROM watchlist WHERE owner = ? ORDER BY sort, created_at, symbol', [Auth::owner()]);
        } catch (\PDOException $e) {
            if (LiveController::missingTable($e)) {
                return [];                              // nobody has starred anything on this database yet
            }
            throw $e;
        }
        if (!$rows) {
            return [];
        }
        // Each symbol's newest day, one "ORDER BY trade_date DESC LIMIT 1" per symbol: a reverse range read of one row
        // on the (symbol, trade_date) key. Grouping by symbol for the newest day is not: TiDB has no loose index scan,
        // so it reads every daily bar of every listed symbol (about 300,000 for a full list of 50), on each star too.
        $syms = array_column($rows, 'symbol');
        $last = Db::all('SELECT u.symbol, u.close, u.pct_change, u.trade_date, c.title FROM ('
            . self::newestBars(count($syms)) . ') u LEFT JOIN companies c ON c.symbol = u.symbol', $syms);
        $by = array_column($last, null, 'symbol');
        return array_map(function (array $r) use ($by) {
            $d = $by[$r['symbol']] ?? null;
            return ['symbol' => $r['symbol'], 'market' => $r['market'], 'title' => $d['title'] ?? null,
                    'close' => $d ? (float) $d['close'] : null, 'change_1d' => isset($d['pct_change']) ? (float) $d['pct_change'] : null,
                    'as_of' => $d['trade_date'] ?? null];
        }, $rows);
    }

    // ------------------------------------------------------------------ endpoints
    /** GET /api/watchlist @return array<string,mixed> */
    public static function list(): array
    {
        return ['items' => self::items(), 'max' => self::MAX_ITEMS];
    }

    /** POST /api/watchlist {symbol}: follow one more (following it again changes nothing). @return array<string,mixed> */
    public static function add(): array
    {
        self::ensureTable();
        $b = Http::body();
        $symbol = Http::symbol(is_string($b['symbol'] ?? null) ? $b['symbol'] : '');
        $row = Db::one('SELECT source FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        if (!$row) {
            throw new HttpError(404, "$symbol bulunamadı");
        }
        $owner = Auth::owner();
        if (!Db::one('SELECT 1 FROM watchlist WHERE owner = ? AND symbol = ?', [$owner, $symbol])) {
            $n = Db::one('SELECT COUNT(*) AS n, COALESCE(MAX(sort), -1) AS top FROM watchlist WHERE owner = ?', [$owner]);
            if ((int) $n['n'] >= self::MAX_ITEMS) {
                throw new HttpError(400, 'Takip listesine en çok ' . self::MAX_ITEMS . ' sembol eklenebilir; önce birkaçını çıkarın.');
            }
            // INSERT IGNORE: two taps of the star a moment apart add the symbol once
            Db::exec('INSERT IGNORE INTO watchlist (owner, symbol, market, sort) VALUES (?, ?, ?, ?)',
                [$owner, $symbol, self::marketOf($row['source'] ?? null), (int) $n['top'] + 1]);
        }
        return self::list();
    }

    /** POST /api/watchlist/{symbol}/delete @return array<string,mixed> */
    public static function delete(string $symbol): array
    {
        self::ensureTable();
        Db::exec('DELETE FROM watchlist WHERE owner = ? AND symbol = ?', [Auth::owner(), Http::symbol($symbol)]);
        return self::list();
    }

    /** What the assistant is given (get_watchlist): the symbols with their last close and day's change. @return array<string,mixed> */
    public static function forAgent(): array
    {
        $items = self::items();
        if (!$items) {
            return ['items' => [], 'note' => 'Kullanıcının takip listesi boş. Hisse/coin sayfasındaki yıldızla sembol ekleyebilir.'];
        }
        return ['items' => array_map(fn(array $i) => ['symbol' => $i['symbol'], 'market' => $i['market'], 'title' => $i['title'],
            'close' => $i['close'], 'change_1d_pct' => $i['change_1d'] !== null ? round($i['change_1d'] * 100, 2) : null, 'as_of' => $i['as_of']], $items)];
    }
}
