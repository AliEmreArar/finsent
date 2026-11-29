<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * Custody ("takas") holdings: who holds each stock and how that changed. The tables are filled
 * by pipeline/finsent/takas.py; shares are percentages of the lots in custody.
 */
final class TakasController
{
    private static function ready(): bool
    {
        try {
            return (bool) Db::one('SELECT 1 FROM takas_daily LIMIT 1');
        } catch (\PDOException) {
            return false;   // tables are created by the first pipeline load
        }
    }

    /** GET /api/takas/{symbol} @return array<string,mixed> */
    public static function show(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        if (!self::ready()) {
            throw new HttpError(404, 'Takas verisi henüz yüklenmedi');
        }
        $last = Db::one('SELECT * FROM takas_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        if (!$last) {
            throw new HttpError(404, "$symbol için takas verisi yok");
        }
        $holders = Db::all(
            'SELECT h.broker, COALESCE(b.name, h.broker) AS name, COALESCE(b.kind, "broker") AS kind,
                    h.lots, h.share_pct, h.d1, h.w1, h.m1, h.q3
               FROM takas_holdings h LEFT JOIN brokers b ON b.code = h.broker
              WHERE h.symbol = ? AND h.lots > 0 ORDER BY h.lots DESC', [$symbol]);
        $total = array_sum(array_map(fn($h) => (float) $h['lots'], $holders)) ?: 1.0;
        foreach ($holders as &$h) {     // changes as points of the lots in custody, comparable across holders
            foreach (['d1', 'w1', 'm1', 'q3'] as $k) {
                $h[$k . '_pp'] = $h[$k] !== null ? (float) $h[$k] / $total * 100 : null;
            }
        }
        unset($h);
        $history = Db::all('SELECT trade_date, price, foreign_pct, fund_pct, top5_pct, holders
                              FROM takas_daily WHERE symbol = ? ORDER BY trade_date', [$symbol]);
        // where the stock sits in the fund-share study: all funds together, and the two lines the source reports
        $study = self::overlay() ?? [];
        $line = function (string $code) use ($holders): float {
            foreach ($holders as $h) {
                if ($h['broker'] === $code) {
                    return (float) $h['share_pct'];
                }
            }
            return 0.0;
        };
        $lines = [];
        foreach ([['fund', $last['fund_pct'] !== null ? (float) $last['fund_pct'] : null, 'by_level'],
                  ['investment', $line(self::INVESTMENT_FUNDS), 'by_investment'],
                  ['pension', $line(self::PENSION_FUNDS), 'by_pension']] as [$key, $pct, $rows]) {
            $band = self::fundBand($pct, $study[$rows] ?? []);
            $lines[$key] = $band ? ['pct' => $pct] + $band : null;
        }
        return ['symbol' => $symbol, 'as_of' => $last['trade_date'], 'summary' => $last, 'holders' => $holders,
                'history' => $history, 'fund_lines' => $lines, 'note' => self::NOTE];
    }

    /** The two fund lines of the custody file: investment funds and pension funds, each reported as one holder. */
    public const INVESTMENT_FUNDS = 'XYA';
    public const PENSION_FUNDS = 'XEM';

    /** What the share held by funds has meant so far (scripts/takas_overlay_lab.py --save), or null. @return array<string,mixed>|null */
    public static function overlay(): ?array
    {
        try {
            $row = Db::one('SELECT payload FROM research_results WHERE rkey = ?', ['takas_overlay']);
        } catch (\PDOException) {
            return null;
        }
        $data = $row ? json_decode((string) $row['payload'], true) : null;
        return is_array($data) ? $data : null;
    }

    /**
     * The fund-share band a stock falls in, with what that band did in the study.
     *
     * @param list<array<string,mixed>> $bands the study's "by_level" rows, lowest band first; "upper" is the
     *                                         band's upper bound as a fraction, null for the last band
     * @return array<string,mixed>|null the band's row plus its index, the number of bands and how often
     *                                  the other bands lost more than 30 % in a month (all months, and
     *                                  the months before the autumn 2026 sell-off)
     */
    public static function fundBand(?float $fundPct, array $bands): ?array
    {
        if ($fundPct === null) {
            return null;
        }
        foreach ($bands as $i => $b) {
            if (!array_key_exists('upper', $b)) {
                return null;    // a result stored before the bands carried their bounds
            }
            if ($b['upper'] === null || $fundPct / 100 <= (float) $b['upper']) {
                $others = [];
                foreach (['lost_30', 'lost_30_before'] as $k) {
                    $n = 0;
                    $sum = 0.0;
                    foreach ($bands as $j => $o) {
                        if ($j !== $i && isset($o[$k])) {
                            $n += (int) ($o['stock_months'] ?? 0);
                            $sum += (int) ($o['stock_months'] ?? 0) * (float) $o[$k];
                        }
                    }
                    $others['others_' . $k] = $n > 0 ? $sum / $n : null;
                }
                return ['index' => $i, 'of' => count($bands)] + $others + $b;
            }
        }
        return null;
    }

    public const NOTE = 'Takas, hissenin hangi aracı kurum ve saklama hesabında durduğunu gösterir; işlemden iki gün sonra (T+2) '
        . 'yansır. "Yabancı" olarak etiketlenen saklama hesapları yurt dışından işlem yapan yerlileri de içerebilir.';

    /** GET /api/takas: market-wide view on the newest snapshots. @return array<string,mixed> */
    public static function overview(): array
    {
        if (!self::ready()) {
            return ['ready' => false];
        }
        $asOf = (string) Db::one('SELECT MAX(trade_date) AS d FROM takas_daily')['d'];
        // each stock's newest snapshot, if it is recent enough to be compared with the others
        $base = 'FROM takas_daily t
                 JOIN (SELECT symbol, MAX(trade_date) AS d FROM takas_daily GROUP BY symbol) l
                   ON l.symbol = t.symbol AND l.d = t.trade_date
                 LEFT JOIN companies c ON c.symbol = t.symbol
                WHERE t.trade_date >= DATE_SUB(?, INTERVAL 10 DAY)';
        $cols = 't.symbol, c.title, t.trade_date, t.price, t.foreign_pct, t.fund_pct, t.top5_pct, t.foreign_w1, t.foreign_m1, t.foreign_q3, t.fund_m1, t.top5_m1, t.holders';
        $rank = fn(string $order, string $where = '') => Db::all("SELECT $cols $base $where ORDER BY $order LIMIT 12", [$asOf]);
        // net monthly change per holder in TL (lots changed x price), across all stocks
        $flows = Db::all(
            'SELECT h.broker, COALESCE(b.name, h.broker) AS name, COALESCE(b.kind, "broker") AS kind,
                    SUM(h.m1 * t.price) AS net_m1, SUM(h.w1 * t.price) AS net_w1, SUM(h.lots * t.price) AS value, COUNT(*) AS stocks
               FROM takas_holdings h
               JOIN takas_daily t ON t.symbol = h.symbol AND t.trade_date = h.trade_date
               LEFT JOIN brokers b ON b.code = h.broker
              WHERE h.trade_date >= DATE_SUB(?, INTERVAL 10 DAY)
              GROUP BY h.broker, b.name, b.kind HAVING value > 0 ORDER BY value DESC', [$asOf]);
        $n = Db::one("SELECT COUNT(*) AS n $base", [$asOf]);
        $span = Db::one('SELECT MIN(trade_date) AS first, COUNT(DISTINCT trade_date) AS days FROM takas_daily');
        return ['ready' => true, 'as_of' => $asOf, 'stocks' => (int) $n['n'], 'first_date' => $span['first'], 'days' => (int) $span['days'],
                'foreign_up' => $rank('t.foreign_m1 DESC', 'AND t.foreign_m1 IS NOT NULL'),
                'foreign_down' => $rank('t.foreign_m1 ASC', 'AND t.foreign_m1 IS NOT NULL'),
                'foreign_top' => $rank('t.foreign_pct DESC'),
                'concentrating' => $rank('t.top5_m1 DESC', 'AND t.top5_m1 IS NOT NULL'),
                'dispersing' => $rank('t.top5_m1 ASC', 'AND t.top5_m1 IS NOT NULL'),
                'brokers' => $flows, 'note' => self::NOTE];
    }

    /** GET /api/takas-study: do custody changes predict returns? (scripts/takas_study.py --save) @return array<string,mixed> */
    public static function study(): array
    {
        $row = Db::one('SELECT payload, updated_at FROM research_results WHERE rkey = ?', ['takas_study']);
        if (!$row) {
            throw new HttpError(404, 'takas çalışması henüz yapılmadı');
        }
        return json_decode((string) $row['payload'], true) + ['updated_at' => $row['updated_at'], 'overlay' => self::overlay()];
    }

    /** GET /api/takas/broker/{code}: one holder's positions across stocks. @return array<string,mixed> */
    public static function broker(string $code): array
    {
        $code = mb_strtoupper(trim($code));
        if (!preg_match('/^[\p{L}0-9]{2,8}$/u', $code) || !self::ready()) {
            throw new HttpError(404, 'kurum bulunamadı');
        }
        $info = Db::one('SELECT code, name, kind FROM brokers WHERE code = ?', [$code]) ?? ['code' => $code, 'name' => $code, 'kind' => 'broker'];
        $rows = Db::all(
            'SELECT h.symbol, c.title, h.trade_date, h.lots, h.share_pct, t.price, h.lots * t.price AS value,
                    h.w1 * t.price AS net_w1, h.m1 * t.price AS net_m1, h.q3 * t.price AS net_q3
               FROM takas_holdings h
               JOIN takas_daily t ON t.symbol = h.symbol AND t.trade_date = h.trade_date
               LEFT JOIN companies c ON c.symbol = h.symbol
              WHERE h.broker = ? AND h.trade_date >= DATE_SUB((SELECT MAX(trade_date) FROM takas_daily), INTERVAL 10 DAY)
              ORDER BY value DESC', [$code]);
        if (!$rows) {
            throw new HttpError(404, 'bu kurum için güncel takas kaydı yok');
        }
        $by = fn(string $k, int $dir) => array_slice((function () use ($rows, $k, $dir) {
            $r = array_values(array_filter($rows, fn($x) => $x[$k] !== null && $dir * (float) $x[$k] > 0));
            usort($r, fn($a, $b) => $dir * ((float) $b[$k] <=> (float) $a[$k]));
            return $r;
        })(), 0, 15);
        // a holder that sold out still has a row (zero lots, negative change): it belongs in "cut", not in the positions
        $held = array_values(array_filter($rows, fn($r) => (float) $r['lots'] > 0));
        return ['broker' => $info, 'positions' => array_slice($held, 0, 40), 'count' => count($held),
                'value' => array_sum(array_map(fn($r) => (float) $r['value'], $held)),
                'bought_m1' => $by('net_m1', 1), 'sold_m1' => $by('net_m1', -1)];
    }
}
