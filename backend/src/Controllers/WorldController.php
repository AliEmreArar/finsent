<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\Markets;

/**
 * The markets beyond Borsa İstanbul: crypto pairs (Binance spot) and US stocks (S&P 500 members).
 * Daily bars come from the pipeline (finsent world-update); prices and traded value are in USD.
 */
final class WorldController
{
    private const PERIODS = ['change_1w' => 7, 'change_1m' => 30, 'change_3m' => 91, 'change_1y' => 365];

    /** The markets the app knows and how fresh each is. GET /api/markets @return array<string,mixed> */
    public static function markets(): array
    {
        $out = [];
        foreach (Markets::ALL as $key => $m) {
            $where = $key === 'bist' ? Markets::BIST_ROWS : 'source = ' . Db::pdo()->quote($key);
            $last = Db::one("SELECT MAX(trade_date) AS d FROM market_daily WHERE $where")['d'] ?? null;
            $n = $last === null ? 0 : (int) Db::one("SELECT COUNT(*) AS n FROM market_daily WHERE trade_date = ? AND $where", [$last])['n'];
            $out[] = ['key' => $key, 'name' => $m['name'], 'long' => $m['long'], 'currency' => $m['currency'],
                      'benchmark' => $m['benchmark'], 'as_of' => $last, 'symbols' => $n];
        }
        return ['markets' => $out];
    }

    /**
     * One market on its newest day: the benchmark's last 400 days, how many rose and fell, the
     * movers, and a row per asset with its returns. GET /api/world/{market}
     * @return array<string,mixed>
     */
    public static function overview(string $market): array
    {
        $market = Markets::valid($market, true);
        $info = Markets::info($market);
        $last = Db::one('SELECT MAX(trade_date) AS d FROM market_daily WHERE source = ?', [$market])['d'] ?? null;
        if ($last === null) {
            return ['market' => $market, 'name' => $info['name'], 'as_of' => null, 'rows' => []];
        }
        $rows = [];
        foreach (Db::all(
            'SELECT m.symbol, c.title, m.close, m.pct_change, m.volume_try, m.rsi_14, m.sma_50, m.sma_200
               FROM market_daily m LEFT JOIN companies c USING (symbol)
              WHERE m.source = ? AND m.trade_date = ?', [$market, $last]) as $r) {
            $close = (float) $r['close'];
            $rows[$r['symbol']] = [
                'symbol' => $r['symbol'], 'title' => $r['title'], 'close' => $close,
                'change_1d' => $r['pct_change'] !== null ? (float) $r['pct_change'] : null,
                'value' => $r['volume_try'] !== null ? (float) $r['volume_try'] : null,
                'rsi_14' => $r['rsi_14'] !== null ? (float) $r['rsi_14'] : null,
                'above_sma_50' => $r['sma_50'] !== null ? $close > (float) $r['sma_50'] : null,
                'above_sma_200' => $r['sma_200'] !== null ? $close > (float) $r['sma_200'] : null,
            ];
        }
        // the return over a week, a month, a quarter and a year: against the newest day on or before each mark
        foreach (self::PERIODS as $key => $days) {
            $ref = Db::one('SELECT MAX(trade_date) AS d FROM market_daily WHERE source = ? AND trade_date <= DATE_SUB(?, INTERVAL ? DAY)',
                           [$market, $last, $days])['d'] ?? null;
            $then = [];
            if ($ref !== null) {
                foreach (Db::all('SELECT symbol, close FROM market_daily WHERE source = ? AND trade_date = ?', [$market, $ref]) as $r) {
                    $then[$r['symbol']] = (float) $r['close'];
                }
            }
            foreach ($rows as $sym => &$row) {
                $row[$key] = isset($then[$sym]) && $then[$sym] > 0 ? $row['close'] / $then[$sym] - 1 : null;
            }
            unset($row);
        }
        foreach (Db::all('SELECT symbol, AVG(volume_try) AS v FROM market_daily WHERE source = ? AND trade_date > DATE_SUB(?, INTERVAL 30 DAY)
                           GROUP BY symbol', [$market, $last]) as $r) {
            if (isset($rows[$r['symbol']])) {
                $rows[$r['symbol']]['value_30d'] = $r['v'] !== null ? (float) $r['v'] : null;
            }
        }
        $rows = array_values($rows);
        usort($rows, fn($a, $b) => ($b['value_30d'] ?? 0) <=> ($a['value_30d'] ?? 0));

        $moved = array_values(array_filter($rows, fn($r) => $r['change_1d'] !== null));
        $breadth = ['up' => 0, 'down' => 0, 'flat' => 0, 'value' => 0.0];
        foreach ($moved as $r) {
            $breadth[$r['change_1d'] > 0 ? 'up' : ($r['change_1d'] < 0 ? 'down' : 'flat')]++;
            $breadth['value'] += (float) ($r['value'] ?? 0);
        }
        // movers among the names that trade enough for the move to mean something
        $liquid = array_values(array_filter($moved, fn($r) => ($r['value'] ?? 0) >= $info['min_value']));
        usort($liquid, fn($a, $b) => $b['change_1d'] <=> $a['change_1d']);
        $active = $moved;
        usort($active, fn($a, $b) => ($b['value'] ?? 0) <=> ($a['value'] ?? 0));
        $pick = fn(array $list) => array_map(fn($r) => ['symbol' => $r['symbol'], 'title' => $r['title'], 'close' => $r['close'],
                                                        'pct_change' => $r['change_1d'], 'value' => $r['value']], $list);
        $bench = Db::all('SELECT trade_date AS d, close AS v FROM market_daily WHERE symbol = ? AND trade_date > DATE_SUB(?, INTERVAL 400 DAY)
                           ORDER BY trade_date', [$info['benchmark'], $last]);
        $title = Db::one('SELECT title FROM companies WHERE symbol = ?', [$info['benchmark']])['title'] ?? $info['benchmark'];
        return [
            'market' => $market, 'name' => $info['name'], 'long' => $info['long'], 'currency' => $info['currency'], 'as_of' => $last,
            'benchmark' => ['symbol' => $info['benchmark'], 'title' => $title, 'series' => $bench],
            'breadth' => $breadth, 'gainers' => $pick(array_slice($liquid, 0, 6)), 'losers' => $pick(array_slice(array_reverse($liquid), 0, 6)),
            'active' => $pick(array_slice($active, 0, 6)), 'min_value' => $info['min_value'], 'rows' => $rows,
        ];
    }

    /**
     * The same simple measures tested in each market (scripts/world_scan.py), as stored by the
     * pipeline. GET /api/world-scan @return array<string,mixed>
     */
    public static function scan(): array
    {
        $row = Db::one("SELECT payload, updated_at FROM research_results WHERE rkey = 'world_scan'");
        if (!$row) {
            return ['available' => false];
        }
        return ['available' => true, 'updated_at' => $row['updated_at']] + (json_decode((string) $row['payload'], true) ?: []);
    }
}
