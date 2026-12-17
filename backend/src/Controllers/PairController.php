<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/** Two-stock comparison: rebased prices, rolling correlation, spread z-score and stored research. */
final class PairController
{
    private const WIN = 60;

    /** @return array<string,mixed> */
    public static function show(string $a, string $b): array
    {
        $a = Http::symbol($a);
        $b = Http::symbol($b);
        if ($a === $b) {
            throw new HttpError(400, 'iki farklı hisse seçin');
        }
        $ranges = ['1y' => '-1 year', '3y' => '-3 years', '5y' => '-5 years', 'all' => '-40 years'];
        $range = Http::query('range', '3y');
        if (!isset($ranges[$range])) {
            throw new HttpError(400, 'range: 1y|3y|5y|all');
        }
        $to = Db::one('SELECT MAX(trade_date) AS d FROM market_daily WHERE symbol = ?', [$a])['d'];
        if (!$to) {
            throw new HttpError(404, "$a için veri yok");
        }
        $from = (new \DateTimeImmutable($to))->modify($ranges[$range])->format('Y-m-d');
        // extra history so the rolling windows are defined from the first charted day
        $warm = (new \DateTimeImmutable($from))->modify('-140 days')->format('Y-m-d');
        $rows = Db::all(
            'SELECT x.trade_date, x.close AS ca, y.close AS cb FROM market_daily x
               JOIN market_daily y ON y.trade_date = x.trade_date AND y.symbol = ?
              WHERE x.symbol = ? AND x.trade_date BETWEEN ? AND ? ORDER BY x.trade_date', [$b, $a, $warm, $to]);
        if (count($rows) < self::WIN + 5) {
            throw new HttpError(404, 'ortak işlem günü yetersiz');
        }
        $la = $lb = $ra = $rb = [];
        foreach ($rows as $i => $r) {
            $la[$i] = log((float) $r['ca']);
            $lb[$i] = log((float) $r['cb']);
            $ra[$i] = $i ? $la[$i] - $la[$i - 1] : null;
            $rb[$i] = $i ? $lb[$i] - $lb[$i - 1] : null;
        }
        $roll = self::rolling($la, $lb, self::WIN);
        $out = ['dates' => [], 'a' => [], 'b' => [], 'corr' => [], 'z' => []];
        $baseA = $baseB = null;
        $shown = [];                                    // the returns of the charted days: the summary describes those
        foreach ($rows as $i => $r) {
            if ($r['trade_date'] < $from) {
                continue;
            }
            $baseA ??= (float) $r['ca'];
            $baseB ??= (float) $r['cb'];
            $out['dates'][] = $r['trade_date'];
            $out['a'][] = round((float) $r['ca'] / $baseA * 100, 3);
            $out['b'][] = round((float) $r['cb'] / $baseB * 100, 3);
            $out['corr'][] = $roll['corr'][$i] !== null ? round($roll['corr'][$i], 4) : null;
            $out['z'][] = $roll['z'][$i] !== null ? round($roll['z'][$i], 3) : null;
            if ($ra[$i] !== null && $rb[$i] !== null) {
                $shown[] = [$ra[$i], $rb[$i]];
            }
        }
        [$fullCorr, $fullBeta] = self::corrBeta(array_column($shown, 0), array_column($shown, 1));
        // the stored research is one row per pair, written in its own order (scripts/pairs_analysis.py): either order finds it,
        // and the card labels it by the pair it names
        $research = Db::one('SELECT payload, updated_at FROM research_results WHERE rkey IN (?, ?) ORDER BY rkey = ? DESC LIMIT 1',
            ["pairs:$a:$b", "pairs:$b:$a", "pairs:$a:$b"]);
        $lastZ = $out['z'] ? end($out['z']) : null;
        $lastCorr = $out['corr'] ? end($out['corr']) : null;
        return [
            'a' => $a, 'b' => $b, 'range' => $range, 'window' => self::WIN, 'series' => $out,
            'summary' => ['corr' => $fullCorr, 'beta' => $fullBeta, 'days' => count($shown), 'last_z' => $lastZ, 'last_corr' => $lastCorr],
            'research' => $research ? json_decode((string) $research['payload'], true) + ['updated_at' => $research['updated_at']] : null,
        ];
    }

    /**
     * The rolling correlation and spread z-score of every day (pure; tested), from the log prices of A and B.
     *
     * Day i fits beta on the last `$win` log returns and builds the spread log(A) - beta x log(B) of each of those
     * days with that one beta; z is where day i's spread sits among them. Building each day's spread with its own
     * beta, as before, compared spreads made with different betas: log prices are 3 to 6, so a beta that moved by
     * 0.02 shifted the spread as much as its whole daily spread, and the z-score swung with the beta alone.
     * @param array<int,float> $la
     * @param array<int,float> $lb
     * @return array{corr: array<int,?float>, z: array<int,?float>}
     */
    public static function rolling(array $la, array $lb, int $win): array
    {
        $n = count($la);
        $corr = $z = array_fill(0, $n, null);
        for ($i = $win + 1; $i < $n; $i++) {
            $ys = $xs = [];
            for ($k = $i - $win + 1; $k <= $i; $k++) {
                $ys[] = $la[$k] - $la[$k - 1];
                $xs[] = $lb[$k] - $lb[$k - 1];
            }
            [$c, $beta] = self::corrBeta($ys, $xs);
            $corr[$i] = $c;
            $sp = [];
            for ($k = $i - $win + 1; $k <= $i; $k++) {
                $sp[] = $la[$k] - $beta * $lb[$k];
            }
            $m = array_sum($sp) / $win;
            $sd = sqrt(array_sum(array_map(fn($v) => ($v - $m) ** 2, $sp)) / ($win - 1));
            $z[$i] = $sd > 1e-12 ? ($sp[$win - 1] - $m) / $sd : null;
        }
        return ['corr' => $corr, 'z' => $z];
    }

    /** Pearson correlation and OLS slope of y on x. @return array{0: ?float, 1: float} */
    private static function corrBeta(array $y, array $x): array
    {
        $n = count($x);
        if ($n < 3) {
            return [null, 1.0];
        }
        $mx = array_sum($x) / $n;
        $my = array_sum($y) / $n;
        $sxy = $sxx = $syy = 0.0;
        for ($i = 0; $i < $n; $i++) {
            $dx = $x[$i] - $mx;
            $dy = $y[$i] - $my;
            $sxy += $dx * $dy;
            $sxx += $dx * $dx;
            $syy += $dy * $dy;
        }
        return [$sxx > 0 && $syy > 0 ? $sxy / sqrt($sxx * $syy) : null, $sxx > 0 ? $sxy / $sxx : 1.0];
    }
}
