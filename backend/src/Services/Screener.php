<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Db;
use FinSent\HttpError;
use FinSent\Markets;

/**
 * The stock screener: every Borsa İstanbul stock on the newest price day, filtered and sorted. One
 * query serves both the page (GET /api/screen, the #/tarayici page) and the assistant (screen_stocks).
 *
 * The day's rows (about 630) are joined once with what a filter can ask about: the price 5 and 20
 * sessions before, the traded value's 20-session average, the newest financial summary (market value,
 * P/E and P/B are computed from the day's close and `shares`, as FinancialsController::ratios does)
 * and the forecast model's rank. The filters and the sort then work on the named columns of that
 * derived table, so a filter is a column, an operator and a number, and nothing a visitor sends
 * reaches the SQL text: names come from the lists below, numbers are bound.
 */
final class Screener
{
    /**
     * The number filters: query name => [column, operator]. Percent columns are in percent
     * (3 = 3 %), money in million TL, ranks 0..100 (100 = the model's best).
     */
    public const RANGES = [
        'min_price' => ['close', '>='], 'max_price' => ['close', '<='],
        'min_change_pct' => ['change_pct', '>='], 'max_change_pct' => ['change_pct', '<='],
        'min_change_5d' => ['change_5d_pct', '>='], 'max_change_5d' => ['change_5d_pct', '<='],
        'min_change_20d' => ['change_20d_pct', '>='], 'max_change_20d' => ['change_20d_pct', '<='],
        'rsi_above' => ['rsi', '>'], 'rsi_below' => ['rsi', '<'],
        'min_volume_mn' => ['volume_mn_try', '>='],
        'min_volume_ratio' => ['volume_ratio', '>='],
        'min_rank_5d' => ['forecast_rank_5d_pct', '>='], 'min_rank_20d' => ['forecast_rank_20d_pct', '>='],
        'max_pe' => ['pe', '<='], 'max_pb' => ['pb', '<='],
        'min_mcap_mn' => ['mcap_mn_try', '>='], 'max_mcap_mn' => ['mcap_mn_try', '<='],
        'min_roe' => ['roe_pct', '>='],
    ];
    /** yes/no filters: name => condition on the derived table */
    public const FLAGS = [
        'above_sma50' => 's.pct_vs_sma50 > 0', 'below_sma50' => 's.pct_vs_sma50 < 0',
        'above_sma200' => 's.pct_vs_sma200 > 0', 'below_sma200' => 's.pct_vs_sma200 < 0',
    ];
    /**
     * The kind of company, by the layout its statements are filed in (financial_summary.fin_group):
     * the only grouping the data has. There is no sector list for Borsa İstanbul in the database.
     */
    public const KINDS = ['bank' => 'UFRS_K', 'insurer' => 'UFRS', 'company' => 'XI_29'];
    /** sort name => [column, the direction it is read in when none is asked] */
    public const SORTS = [
        'symbol' => ['symbol', 'asc'], 'price' => ['close', 'desc'],
        'change' => ['change_pct', 'desc'], 'change_5d' => ['change_5d_pct', 'desc'], 'change_20d' => ['change_20d_pct', 'desc'],
        'rsi' => ['rsi', 'asc'], 'volume' => ['volume_mn_try', 'desc'], 'volume_ratio' => ['volume_ratio', 'desc'],
        'sma50' => ['pct_vs_sma50', 'desc'], 'sma200' => ['pct_vs_sma200', 'desc'],
        'forecast_5d' => ['forecast_rank_5d_pct', 'desc'], 'forecast_20d' => ['forecast_rank_20d_pct', 'desc'],
        'pe' => ['pe', 'asc'], 'pb' => ['pb', 'asc'], 'mcap' => ['mcap_mn_try', 'desc'], 'roe' => ['roe_pct', 'desc'],
    ];
    /** the page asks for the whole market at once (about 630 stocks) and sorts it in the browser */
    public const MAX_LIMIT = 1000;
    /** the other query names the page may send */
    private const OTHER = ['kind', 'pattern', 'sort', 'dir', 'limit'];
    /**
     * The screens whose answers are kept (GET /api/screen is shared only for these and the bare address,
     * and the warm-up asks for them: pipeline/finsent/cloud.py WARM): the page's preset chips, as the page
     * sends them (screener.js SCR_PRESETS through scrQuery without the sort). Any other screen is computed
     * each time: its numbers are free, so its addresses have no end.
     */
    public const PRESETS = [
        'min_volume_mn=10&max_pe=10', 'rsi_below=30', 'min_volume_mn=10&min_volume_ratio=2', 'min_rank_20d=90',
        'min_volume_mn=10&above_sma200=1', 'min_volume_mn=10&max_pb=1',
    ];

    /**
     * Whether the answer to this request is kept: the bare screener or a preset, asked as the page asks for it.
     * @param array<string|int,mixed> $q the query string
     */
    public static function kept(array $q): bool
    {
        foreach ($q as $v) {
            if (!is_string($v)) {
                return false;
            }
        }
        ksort($q);                                      // in any order, as Cache::key keeps it
        foreach (['', ...self::PRESETS] as $p) {
            parse_str($p, $want);
            ksort($want);
            if ($q === $want) {
                return true;
            }
        }
        return false;
    }

    /**
     * The filters of a request, checked: an unknown name, a number that is not one or a value
     * outside its list is refused (400), so a typo never quietly widens a screen and the kept answers
     * (FinSent\Cache, by address) are only those of real screens. A number is written the one way the
     * page writes it ("10", "2.5", "-3": no thousands dots, no decimal comma, no trailing zero), so "10.000"
     * can never be read as ten here when a Turkish reader meant ten thousand, and one screen has one address.
     * @param array<string,mixed> $q the query string
     * @return array<string,mixed>
     */
    public static function fromQuery(array $q): array
    {
        $f = [];
        foreach ($q as $k => $v) {
            $k = (string) $k;
            if (!is_string($v)) {
                throw new HttpError(400, "$k: tek değer olmalı");
            }
            $v = trim($v);
            if ($v === '') {
                continue;                                       // an emptied field of the form: no filter
            }
            if (isset(self::RANGES[$k])) {
                if (!preg_match('/^-?(0|[1-9]\d{0,14})(\.\d{0,8}[1-9])?$/', $v) || $v === '-0') {
                    throw new HttpError(400, "$k: sayı olmalı, nokta ondalık ayracı ve binlik ayraçsız (10, 2.5, -3)");
                }
                $f[$k] = (float) $v;
            } elseif (isset(self::FLAGS[$k])) {
                if (!in_array($v, ['1', '0', 'true', 'false'], true)) {
                    throw new HttpError(400, "$k: 1 ya da 0 olmalı");
                }
                $f[$k] = $v === '1' || $v === 'true';
            } elseif ($k === 'limit') {
                if (!ctype_digit($v)) {
                    throw new HttpError(400, 'limit: tam sayı olmalı');
                }
                $f[$k] = (int) $v;
            } elseif (in_array($k, self::OTHER, true)) {
                $f[$k] = $v;
            } else {
                throw new HttpError(400, "bilinmeyen filtre: $k");
            }
        }
        self::check($f);
        return $f;
    }

    /**
     * The assistant's arguments (JSON: numbers and true/false) as a request's filters, checked as
     * fromQuery checks a request.
     * @param array<string,mixed> $a
     * @return array<string,mixed>
     */
    public static function fromArgs(array $a): array
    {
        $q = [];
        foreach ($a as $k => $v) {
            if (is_bool($v)) {
                $v = $v ? '1' : '0';
            }
            if (is_int($v) || is_float($v)) {
                $q[(string) $k] = is_finite((float) $v) ? self::num((float) $v) : 'x';   // written as the page writes it
            } elseif (is_string($v)) {
                $q[(string) $k] = $v;
            }
        }
        return self::fromQuery($q);
    }

    /**
     * Checked filters as the page's query string, in a fixed order (the page writes the same one:
     * screener.js scrQuery): every name fromQuery takes but `limit` (the page asks for the whole market).
     * @param array<string,mixed> $f
     */
    public static function query(array $f): string
    {
        $q = [];
        foreach (array_merge(array_keys(self::RANGES), array_keys(self::FLAGS), ['kind', 'pattern', 'sort', 'dir']) as $k) {
            if (!isset($f[$k]) || $f[$k] === false) {
                continue;
            }
            $v = $f[$k];
            $q[$k] = $v === true ? '1' : (is_float($v) || is_int($v) ? self::num((float) $v) : (string) $v);
        }
        return http_build_query($q);
    }

    /** A number the one way fromQuery takes it (screener.js scrNumStr writes the same): 10, 2.5, -0.125 */
    public static function num(float $v): string
    {
        $s = rtrim(rtrim(sprintf('%.8F', $v), '0'), '.');
        return $s === '-0' ? '0' : $s;
    }

    /** @param array<string,mixed> $f */
    private static function check(array $f): void
    {
        if (isset($f['kind']) && !isset(self::KINDS[$f['kind']])) {
            throw new HttpError(400, 'kind: ' . implode('|', array_keys(self::KINDS)));
        }
        if (isset($f['sort']) && !isset(self::SORTS[$f['sort']])) {
            throw new HttpError(400, 'sort: ' . implode('|', array_keys(self::SORTS)));
        }
        if (isset($f['dir']) && !in_array($f['dir'], ['asc', 'desc'], true)) {
            throw new HttpError(400, 'dir: asc|desc');
        }
        if (isset($f['pattern']) && !preg_match('/^[a-z0-9_]{1,40}$/', (string) $f['pattern'])) {
            throw new HttpError(400, 'pattern: küçük harf, rakam ve _');
        }
    }

    /**
     * The SQL of a screen and its parameters. Pure: the days come from the caller.
     * @param array<string,mixed> $f checked filters (fromQuery, or the assistant's arguments)
     * @param list<string> $days the price days up to $asOf, newest first ($days[0] = $asOf)
     * @param bool $financials whether the database has the financial tables (the host's first load creates them)
     * @return array{0:string,1:list<mixed>}
     */
    public static function sql(array $f, array $days, ?string $fcDay, int $limit, bool $financials = true): array
    {
        // the days come from the database; still only a date is written into the text (a missing one matches no row)
        $q = fn(?string $d) => "'" . (preg_match('/^\d{4}-\d{2}-\d{2}$/', (string) $d) ? $d : '1970-01-01') . "'";
        $asOf = $days[0];
        $d5 = $days[5] ?? null;
        $d20 = $days[20] ?? null;
        $avgFrom = $days[min(20, count($days) - 1)] ?? $asOf;
        $rank = fn(int $h) => AgentTools::forecastRankSql('fc.payload', $h);
        $kind = "CASE fs.fin_group WHEN 'UFRS_K' THEN 'bank' WHEN 'UFRS' THEN 'insurer' WHEN 'XI_29' THEN 'company' END";
        $cap = 'CASE WHEN fs.shares > 0 THEN m.close * fs.shares END';
        $fs = $financials ? 'financial_summary'
            : '(SELECT NULL AS symbol, NULL AS market, NULL AS fin_group, NULL AS period, NULL AS shares, NULL AS net_profit_ttm, NULL AS equity, NULL AS roe FROM DUAL WHERE 1 = 0)';
        $inner = "SELECT m.symbol, ROUND(m.close, 2) AS close, ROUND(m.pct_change * 100, 2) AS change_pct,
                         ROUND((m.close / NULLIF(m5.close, 0) - 1) * 100, 2) AS change_5d_pct,
                         ROUND((m.close / NULLIF(m20.close, 0) - 1) * 100, 2) AS change_20d_pct,
                         ROUND(m.rsi_14, 1) AS rsi,
                         ROUND((m.close / NULLIF(m.sma_50, 0) - 1) * 100, 1) AS pct_vs_sma50,
                         ROUND((m.close / NULLIF(m.sma_200, 0) - 1) * 100, 1) AS pct_vs_sma200,
                         ROUND(m.volume_try / 1e6, 1) AS volume_mn_try,
                         ROUND(m.volume_try / NULLIF(v.avg_value, 0), 2) AS volume_ratio,
                         ROUND({$rank(5)} * 100) AS forecast_rank_5d_pct, ROUND({$rank(20)} * 100) AS forecast_rank_20d_pct,
                         $kind AS kind, fs.period AS fin_period,
                         ROUND($cap / 1e6) AS mcap_mn_try,
                         ROUND(CASE WHEN fs.net_profit_ttm > 0 THEN $cap / fs.net_profit_ttm END, 2) AS pe,
                         ROUND(CASE WHEN fs.equity > 0 THEN $cap / fs.equity END, 2) AS pb,
                         ROUND(fs.roe * 100, 1) AS roe_pct
                    FROM market_daily m
                    LEFT JOIN market_daily m5 ON m5.symbol = m.symbol AND m5.trade_date = {$q($d5)}
                    LEFT JOIN market_daily m20 ON m20.symbol = m.symbol AND m20.trade_date = {$q($d20)}
                    LEFT JOIN (SELECT symbol, AVG(volume_try) AS avg_value FROM market_daily
                                WHERE trade_date >= {$q($avgFrom)} AND trade_date < {$q($asOf)} AND " . Markets::BIST_ROWS . "
                                GROUP BY symbol) v ON v.symbol = m.symbol
                    LEFT JOIN $fs fs ON fs.symbol = m.symbol AND fs.market = 'bist'
                    LEFT JOIN forecasts fc ON fc.symbol = m.symbol AND fc.as_of = {$q($fcDay)}
                   WHERE " . Markets::bistRows('m') . " AND m.trade_date = {$q($asOf)}
                     AND m.volume_try > 0";                            // a stock not traded that day (halted) has no price of the day to screen
        $where = ['1 = 1'];
        $p = [];
        foreach (self::RANGES as $k => [$col, $op]) {
            if (isset($f[$k])) {
                $where[] = "s.$col $op ?";                      // NULL never passes: a loss-maker has no P/E to be low
                $p[] = (float) $f[$k];
            }
        }
        foreach (self::FLAGS as $k => $cond) {
            if (!empty($f[$k])) {
                $where[] = $cond;
            }
        }
        if (isset($f['kind'], self::KINDS[$f['kind']])) {
            $where[] = 's.kind = ?';
            $p[] = (string) $f['kind'];
        }
        if (!empty($f['pattern'])) {
            $where[] = 'EXISTS (SELECT 1 FROM patterns pt WHERE pt.symbol = s.symbol AND pt.trade_date = ' . $q($asOf) . ' AND pt.pattern = ?)';
            $p[] = (string) $f['pattern'];
        }
        [$col, $dir] = self::SORTS[$f['sort'] ?? 'volume'] ?? self::SORTS['volume'];
        $dir = in_array($f['dir'] ?? null, ['asc', 'desc'], true) ? $f['dir'] : $dir;
        $dir = strtoupper($dir);
        // the empty ones last whichever way it is sorted: a stock without a P/E is not the cheapest one
        $order = $col === 'symbol' ? "s.symbol $dir" : "s.$col IS NULL, s.$col $dir, s.symbol";
        $limit = max(1, min(self::MAX_LIMIT + 1, $limit));
        return ["SELECT s.* FROM ($inner) s WHERE " . implode(' AND ', $where) . " ORDER BY $order LIMIT $limit", $p];
    }

    /**
     * Run a screen. `more` says the list was cut at the limit (then a sort in the browser would not
     * be the market's order, and the page asks again with the sort).
     * @param array<string,mixed> $f checked filters
     * @return array<string,mixed>
     */
    public static function run(array $f, int $defaultLimit = 700): array
    {
        $asOf = Markets::lastDay('bist');
        $limit = max(1, min(self::MAX_LIMIT, (int) ($f['limit'] ?? $defaultLimit)));
        if ($asOf === null) {
            return ['as_of' => null, 'forecast_as_of' => null, 'financials' => false, 'count' => 0, 'more' => false, 'stocks' => []];
        }
        // the session days, newest first: the index's own rows, one range of the primary key (45 calendar days hold 21 sessions)
        $days = array_reverse(array_map(fn($r) => (string) $r['d'], Markets::bistIndex($asOf, 45)));
        if (($days[0] ?? null) !== $asOf) {
            array_unshift($days, $asOf);
        }
        // the newest forecast day up to the price day: the evening forecast is written after the day's prices, so for
        // a while the price day has none yet (an exact-day join would then rank nobody)
        $fcDay = Db::one('SELECT MAX(as_of) AS d FROM forecasts WHERE as_of <= ?', [$asOf])['d'] ?? null;
        try {
            $financials = (bool) Db::one('SELECT 1 FROM financial_summary LIMIT 1');
        } catch (\PDOException) {
            $financials = false;
        }
        [$sql, $p] = self::sql($f, $days, $fcDay === null ? null : (string) $fcDay, $limit + 1, $financials);
        $rows = array_map([self::class, 'typed'], Db::all($sql, $p));
        $more = count($rows) > $limit;
        return ['as_of' => $asOf, 'forecast_as_of' => $fcDay, 'financials' => $financials, 'count' => min(count($rows), $limit), 'more' => $more,
                'stocks' => array_slice($rows, 0, $limit)];
    }

    /**
     * A row with numbers as numbers (the drivers hand DECIMAL columns over as strings).
     * @param array<string,mixed> $r
     * @return array<string,mixed>
     */
    public static function typed(array $r): array
    {
        foreach ($r as $k => $v) {
            if (!in_array($k, ['symbol', 'kind', 'fin_period'], true) && $v !== null) {
                $r[$k] = (float) $v;
            }
        }
        return $r;
    }
}
