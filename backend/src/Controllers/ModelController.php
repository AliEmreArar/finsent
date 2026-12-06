<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * The walk-forward ranking model (pipeline/finsent/alpha.py): its evidence, the basket in force
 * and each stock's daily rank. Everything is computed by the pipeline; this only serves it.
 */
final class ModelController
{
    /** @return array<string,mixed> */
    public static function payload(): array
    {
        $row = Db::one('SELECT payload, updated_at FROM research_results WHERE rkey = ?', ['model_basket']);
        if (!$row) {
            throw new HttpError(404, 'Model sepeti henüz hesaplanmadı (akşam veri akışı çalışınca oluşur)');
        }
        return json_decode((string) $row['payload'], true) + ['updated_at' => $row['updated_at']];
    }

    /** GET /api/model-basket @return array<string,mixed> */
    public static function basket(): array
    {
        $p = self::payload();
        unset($p['ranks_today']);
        $syms = array_values(array_unique(array_merge(
            array_column($p['basket'] ?? [], 'symbol'), array_column($p['avoid'] ?? [], 'symbol'),
            array_column($p['today_top'] ?? [], 'symbol'))));
        $titles = [];
        $fund = [];
        $invest = [];
        if ($syms) {
            $in = implode(',', array_fill(0, count($syms), '?'));
            foreach (Db::all("SELECT symbol, title FROM companies WHERE symbol IN ($in)", $syms) as $r) {
                $titles[$r['symbol']] = $r['title'];
            }
            try {   // the share of each stock's custody held by funds, from its newest snapshot (information only)
                foreach (Db::all("SELECT t.symbol, t.fund_pct FROM takas_daily t
                                    JOIN (SELECT symbol, MAX(trade_date) AS d FROM takas_daily WHERE symbol IN ($in) GROUP BY symbol) l
                                      ON l.symbol = t.symbol AND l.d = t.trade_date", $syms) as $r) {
                    $fund[$r['symbol']] = $r['fund_pct'] !== null ? (float) $r['fund_pct'] : null;
                }
                foreach (Db::all("SELECT symbol, share_pct FROM takas_holdings WHERE broker = ? AND lots > 0 AND symbol IN ($in)",
                                 array_merge([TakasController::INVESTMENT_FUNDS], $syms)) as $r) {
                    $invest[$r['symbol']] = (float) $r['share_pct'];
                }
            } catch (\PDOException) {
                // custody tables are created by the first pipeline load
            }
        }
        $study = $fund ? (TakasController::overlay() ?? []) : [];
        foreach (['basket', 'avoid', 'today_top'] as $k) {
            foreach ($p[$k] ?? [] as $i => $r) {
                $sym = $r['symbol'];
                $p[$k][$i]['title'] = $titles[$sym] ?? null;
                $pct = $fund[$sym] ?? null;
                $p[$k][$i]['fund_pct'] = $pct;
                // "dense": investment funds hold over the top band's bound; "low": hardly any fund holds it
                $all = TakasController::fundBand($pct, $study['by_level'] ?? []);
                $inv = $pct === null ? null : TakasController::fundBand($invest[$sym] ?? 0.0, $study['by_investment'] ?? []);
                $p[$k][$i]['fund_flag'] = $inv && $inv['index'] === $inv['of'] - 1 ? 'dense' : ($all && $all['index'] <= 1 ? 'low' : null);
            }
        }
        PaperController::ensureTables();
        $p['followers'] = Db::all('SELECT id, name FROM paper_accounts WHERE model_basket = 1 AND owner = ? ORDER BY id', [\FinSent\Auth::owner()]);
        return $p;
    }

    /** GET /api/model-score/{symbol}: today's rank among the liquid universe and one year of history. @return array<string,mixed> */
    public static function score(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        try {
            $rows = Db::all('SELECT trade_date, rank_pct, liq_rank FROM model_scores
                              WHERE symbol = ? AND trade_date >= DATE_SUB(CURDATE(), INTERVAL 400 DAY) ORDER BY trade_date', [$symbol]);
        } catch (\PDOException) {
            $rows = [];   // table not created yet
        }
        $lastDay = \FinSent\Markets::lastDay('bist');
        $last = $rows ? end($rows) : null;
        $p = Db::one('SELECT payload FROM research_results WHERE rkey = ?', ['model_basket']);
        $pl = $p ? json_decode((string) $p['payload'], true) : null;
        // In the universe = ranked when the model last ran (or within a week before it). Measured against the model's
        // own day, not the last session: when the model itself is behind, the page names the rank's day and says it
        // is dated (model.js, as the forecast card does) instead of the strip vanishing without a word.
        $modelDay = isset($pl['as_of']) ? substr((string) $pl['as_of'], 0, 10) : null;
        $ref = $modelDay !== null && ($lastDay === null || $modelDay < $lastDay) ? $modelDay : $lastDay;
        $inUniverse = $last !== null && $ref !== null && (string) $last['trade_date'] >= date('Y-m-d', strtotime($ref . ' -7 day'));
        return [
            'symbol' => $symbol,
            'in_universe' => $inUniverse,
            'as_of' => $last['trade_date'] ?? null,
            'last_day' => $lastDay,
            'model_as_of' => $modelDay,
            'rank_pct' => $inUniverse ? (float) $last['rank_pct'] : null,
            'liq_rank' => $inUniverse && $last['liq_rank'] !== null ? (int) $last['liq_rank'] : null,
            'in_basket' => $pl ? in_array($symbol, array_column($pl['basket'] ?? [], 'symbol'), true) : false,
            'history' => array_map(fn($r) => ['d' => $r['trade_date'], 'v' => (float) $r['rank_pct']], $rows),
            'universe' => $pl['rules']['universe_top'] ?? 200,
            'quintiles' => $pl['backtest']['quintiles'] ?? null,
            'hold_sessions' => $pl['rules']['hold_sessions'] ?? 20,
        ];
    }
}
