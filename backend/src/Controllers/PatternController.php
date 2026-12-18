<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

final class PatternController
{
    /** What the list can be narrowed to by `direction`: a label, every pattern that names one, or those whose record backs it. */
    public const DIRECTIONS = ['bullish', 'bearish', 'neutral', 'directional', 'supported'];

    /** @return array<string,mixed> */
    public static function list(): array
    {
        $where = [];
        $params = [];
        if ($s = Http::query('symbol')) {
            $where[] = 'p.symbol = ?';
            $params[] = Http::symbol($s);
        }
        $track = self::track();
        if ($dir = Http::query('direction')) {
            [$w, $p] = self::directionWhere($dir, $track);
            $where[] = $w;
            array_push($params, ...$p);
        }
        if ($pat = Http::query('pattern')) {
            $where[] = 'p.pattern = ?';
            $params[] = $pat;
        }
        $date = Http::dateQuery('date');
        $from = Http::dateQuery('from');
        $to = Http::dateQuery('to');
        if ($date) {
            $where[] = 'p.trade_date = ?';
            $params[] = $date;
        } elseif ($from || $to) {
            $where[] = 'p.trade_date BETWEEN ? AND ?';
            $params[] = $from ?? '1900-01-01';
            $params[] = $to ?? '2999-12-31';
        } elseif (!Http::query('symbol')) {
            $where[] = 'p.trade_date = (SELECT MAX(trade_date) FROM patterns)';
        }
        $minStrength = (float) (Http::query('min_strength') ?? 0);
        $where[] = 'p.strength >= ?';
        $params[] = $minStrength;
        $limit = Http::intQuery('limit', 200, 1, 2000);
        $rows = Db::all(
            'SELECT p.symbol, p.trade_date, p.pattern, p.category, p.direction, p.strength, p.detail, m.close, m.pct_change
               FROM patterns p LEFT JOIN market_daily m ON m.symbol = p.symbol AND m.trade_date = p.trade_date
              WHERE ' . implode(' AND ', $where) . "
              ORDER BY p.trade_date DESC, p.strength DESC LIMIT $limit",
            $params
        );
        foreach ($rows as &$r) {
            $r['detail'] = json_decode((string) $r['detail'], true);
        }
        $summary = Db::all('SELECT pattern, direction, COUNT(*) AS n FROM patterns p WHERE '
            . implode(' AND ', $where) . ' GROUP BY pattern, direction ORDER BY n DESC', $params);
        // the summary has no LIMIT: the page counts from it, and says when the list shows only the first rows
        $total = array_sum(array_map(static fn ($x) => (int) $x['n'], $summary));
        return ['items' => $rows, 'summary' => $summary, 'total' => $total, 'track' => $track];
    }

    /**
     * The condition of a `direction` filter. `directional` is every pattern that names a direction; `supported` those
     * whose record (pipeline/finsent/pattern_track.py) backs their label. Without a record `supported` is `directional`:
     * nothing has been measured, and the page says so.
     * @param array<string,mixed>|null $track self::track()
     * @return array{0:string,1:list<string>}
     */
    public static function directionWhere(string $dir, ?array $track): array
    {
        if (!in_array($dir, self::DIRECTIONS, true)) {
            throw new HttpError(400, 'direction must be ' . implode('|', self::DIRECTIONS));
        }
        if ($dir === 'directional' || ($dir === 'supported' && !$track)) {
            return ["p.direction <> 'neutral'", []];
        }
        if ($dir === 'supported') {
            $keys = array_keys(array_filter($track['rows'], static fn ($r) => ($r['verdict'] ?? '') === 'agrees'));
            if (!$keys) {
                return ['1 = 0', []];
            }
            // the record was measured on signals of at least its min_strength: a weaker one of the same pattern has none
            return ["CONCAT(p.pattern, '|', p.direction) IN (" . implode(', ', array_fill(0, count($keys), '?')) . ') AND p.strength >= ?',
                    [...array_map('strval', $keys), (string) $track['min_strength']]];
        }
        return ['p.direction = ?', [$dir]];
    }

    /**
     * Each pattern's record, keyed "pattern|direction": what its signals did over the next 5 and 20 sessions against
     * the same day's average stock, and whether that backs the label's arrow. Null when the study has not run.
     * @param array<string,mixed>|null $payload research_results['pattern_track']
     * @return array<string,mixed>|null
     */
    public static function trackOf(?array $payload, ?string $updatedAt = null): ?array
    {
        if (!$payload || empty($payload['rows']) || !is_array($payload['rows'])) {
            return null;
        }
        $rows = [];
        foreach ($payload['rows'] as $r) {
            if (!isset($r['pattern'], $r['direction'])) {
                continue;
            }
            $rows["{$r['pattern']}|{$r['direction']}"] = [
                'n' => (int) ($r['n5'] ?? 0), 'ex5' => $r['ex5'] ?? null, 't5' => $r['t5'] ?? null, 'right5' => $r['right5'] ?? null,
                'ex20' => $r['ex20'] ?? null, 't20' => $r['t20'] ?? null,
                'verdict' => in_array($r['verdict'] ?? '', ['agrees', 'reversed'], true) ? $r['verdict'] : 'none',
            ];
        }
        return $rows ? ['from' => $payload['from'] ?? null, 'to' => $payload['to'] ?? null, 'updated_at' => $updatedAt,
                        't_min' => $payload['t_min'] ?? 2, 'min_strength' => (float) ($payload['min_strength'] ?? 0.5),
                        'min_edge' => $payload['min_edge'] ?? null, 'rows' => $rows] : null;
    }

    /**
     * Pattern rows with their pattern's record, for readers that are not the page (the assistant, the insight's context):
     * a model reading "bullish" with nothing beside it takes the label for an edge most patterns never had. A signal
     * weaker than the record's min_strength was not measured: its record is null, as for a pattern never studied.
     * @param list<array<string,mixed>> $rows each with pattern, direction and strength
     * @param array<string,mixed>|null $track self::track()
     * @return list<array<string,mixed>>
     */
    public static function withRecord(array $rows, ?array $track): array
    {
        if (!$track) {
            return $rows;
        }
        $reading = ['agrees' => 'its past signals backed the label', 'reversed' => 'its past signals went the opposite way of the label',
                    'none' => 'no measured edge: its past signals did about as well as the average stock'];
        foreach ($rows as &$r) {
            $t = (float) ($r['strength'] ?? 0) + 1e-9 >= $track['min_strength'] ? ($track['rows']["{$r['pattern']}|{$r['direction']}"] ?? null) : null;
            $r['record'] = $t ? ['excess_return_5d_vs_average_stock' => $t['ex5'], 't' => $t['t5'], 'signals' => $t['n'],
                                 'verdict' => $t['verdict'], 'reading' => $reading[$t['verdict']]] : null;
        }
        return $rows;
    }

    /** @return array<string,mixed>|null */
    public static function track(): ?array
    {
        static $kept = false;
        if ($kept === false) {
            $row = Db::one('SELECT payload, updated_at FROM research_results WHERE rkey = ?', ['pattern_track']);
            $kept = $row ? self::trackOf(json_decode((string) $row['payload'], true) ?: null, (string) $row['updated_at']) : null;
        }
        return $kept;
    }
}
