<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;

/** Gold, silver, FX and index tiles, a gold-centred cross-asset analysis, and the precious-metals page. */
final class InstrumentController
{
    private const TILES = ['ALTIN' => 'Gram altın', 'XAUUSD' => 'Ons altın', 'GUMUS' => 'Gram gümüş', 'USDTRY' => 'Dolar/TL', 'EURTRY' => 'Euro/TL'];

    /** Last price, changes and a 3-month sparkline for each instrument. @return list<array<string,mixed>> */
    public static function tiles(): array
    {
        $out = [];
        foreach (self::TILES as $sym => $name) {
            $rows = Db::all('SELECT trade_date, close FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 260', [$sym]);
            if (!$rows) {
                continue;
            }
            $c = array_map(fn($r) => (float) $r['close'], $rows);
            $chg = fn(int $k) => isset($c[$k]) && $c[$k] > 0 ? $c[0] / $c[$k] - 1 : null;
            // one year = the close on or before the same date a year ago, as on the metals page and the gold card
            // (a count of rows drifts: currencies have weekend rows, futures do not)
            $then = Db::one('SELECT close FROM market_daily WHERE symbol = ? AND trade_date <= DATE_SUB(?, INTERVAL 1 YEAR) ORDER BY trade_date DESC LIMIT 1',
                [$sym, $rows[0]['trade_date']]);
            $year = $then && (float) $then['close'] > 0 ? $c[0] / (float) $then['close'] - 1 : $chg(min(250, count($c) - 1));
            $out[] = ['symbol' => $sym, 'name' => $name, 'as_of' => $rows[0]['trade_date'], 'close' => $c[0],
                      'change_1d' => $chg(1), 'change_1m' => $chg(21), 'change_1y' => $year,
                      'spark' => array_reverse(array_slice($c, 0, 63)), 'usd_quoted' => in_array($sym, MarketController::USD_QUOTED, true)];
        }
        return $out;
    }

    /** Aligned daily closes for several symbols (only days where all exist). @return array<string, array<string,float>> */
    private static function closes(array $symbols, string $from): array
    {
        $in = implode(',', array_fill(0, count($symbols), '?'));
        $rows = Db::all("SELECT symbol, trade_date, close FROM market_daily WHERE symbol IN ($in) AND trade_date >= ? ORDER BY trade_date",
                        [...$symbols, $from]);
        $by = [];
        foreach ($rows as $r) {
            $by[$r['trade_date']][$r['symbol']] = (float) $r['close'];
        }
        return array_filter($by, fn($d) => count($d) === count($symbols));
    }

    /** @return array<string,mixed> */
    public static function goldAnalysis(): array
    {
        $syms = ['ALTIN', 'XAUUSD', 'USDTRY', 'EURTRY', 'XU100', 'GUMUS', 'XAGUSD'];
        $all = self::closes($syms, '2005-01-01');
        $dates = array_keys($all);
        $last = end($dates);
        $at = function (string $date) use ($all, $dates): ?array {   // last row on or before $date
            $best = null;
            foreach ($dates as $d) {
                if ($d > $date) break;
                $best = $d;
            }
            return $best ? $all[$best] : null;
        };
        $periods = ['1 ay' => '-1 month', '3 ay' => '-3 months', '1 yıl' => '-1 year', '3 yıl' => '-3 years', '5 yıl' => '-5 years', '10 yıl' => '-10 years'];
        $now = $all[$last];
        $table = [];
        foreach ($periods as $label => $mod) {
            $then = $at((new \DateTimeImmutable($last))->modify($mod)->format('Y-m-d'));
            if (!$then) continue;
            $r = fn(string $s) => $now[$s] / $then[$s] - 1;
            $table[] = ['period' => $label, 'ALTIN' => $r('ALTIN'), 'XAUUSD' => $r('XAUUSD'), 'USDTRY' => $r('USDTRY'),
                        'EURTRY' => $r('EURTRY'), 'XU100' => $r('XU100'),
                        'XU100_in_gold' => ($now['XU100'] / $now['ALTIN']) / ($then['XU100'] / $then['ALTIN']) - 1,
                        'XU100_in_usd' => ($now['XU100'] / $now['USDTRY']) / ($then['XU100'] / $then['USDTRY']) - 1];
        }
        // weekly series for long-horizon ratio charts
        $weekly = [];
        foreach ($all as $d => $v) {
            $weekly[(new \DateTimeImmutable($d))->format('o-W')] = [$d, $v];
        }
        $series = ['dates' => [], 'xu100_grams' => [], 'gold_silver' => [], 'gram_gold' => []];
        foreach ($weekly as [$d, $v]) {
            $series['dates'][] = $d;
            $series['xu100_grams'][] = round($v['XU100'] / $v['ALTIN'], 3);   // BIST 100 priced in grams of gold
            $series['gold_silver'][] = round($v['XAUUSD'] / $v['XAGUSD'], 2);
            $series['gram_gold'][] = round($v['ALTIN'], 2);
        }
        // 1-year daily return correlations
        $yr = array_slice($all, -252, null, true);
        $ret = [];
        $prev = null;
        foreach ($yr as $v) {
            if ($prev) {
                foreach ($syms as $s) {
                    $ret[$s][] = $v[$s] / $prev[$s] - 1;
                }
            }
            $prev = $v;
        }
        $corr = function (array $x, array $y): float {
            $n = count($x); $mx = array_sum($x) / $n; $my = array_sum($y) / $n;
            $sxy = $sxx = $syy = 0.0;
            for ($i = 0; $i < $n; $i++) { $sxy += ($x[$i] - $mx) * ($y[$i] - $my); $sxx += ($x[$i] - $mx) ** 2; $syy += ($y[$i] - $my) ** 2; }
            return $sxx && $syy ? $sxy / sqrt($sxx * $syy) : 0.0;
        };
        $vol = fn(array $x) => sqrt(array_sum(array_map(fn($r) => $r * $r, $x)) / count($x) * 252);
        return [
            'as_of' => $last, 'now' => $now,
            'decomposition' => ['gram_gold_change_1y' => $table[2]['ALTIN'] ?? null,
                                'from_ounce' => $table[2]['XAUUSD'] ?? null, 'from_usdtry' => $table[2]['USDTRY'] ?? null],
            'returns' => $table,
            'correlations_1y' => ['ALTIN~USDTRY' => $corr($ret['ALTIN'], $ret['USDTRY']), 'ALTIN~XU100' => $corr($ret['ALTIN'], $ret['XU100']),
                                  'XAUUSD~XU100' => $corr($ret['XAUUSD'], $ret['XU100']), 'XAUUSD~XAGUSD' => $corr($ret['XAUUSD'], $ret['XAGUSD'])],
            'volatility_1y' => ['ALTIN' => $vol($ret['ALTIN']), 'XAUUSD' => $vol($ret['XAUUSD']), 'XU100' => $vol($ret['XU100']), 'USDTRY' => $vol($ret['USDTRY'])],
            'series' => $series,
        ];
    }

    /**
     * The precious-metals page, in the order it shows them: gram prices in lira with the dollar, then
     * ounce prices in dollars with the euro. Platinum and palladium are there once the pipeline has
     * loaded them (finsent.instruments); a symbol with no rows is left out.
     */
    private const METALS = [
        'ALTIN' => ['Gram altın', 'TRY', 'gold'], 'GUMUS' => ['Gram gümüş', 'TRY', 'silver'],
        'PLATIN' => ['Gram platin', 'TRY', 'platinum'], 'PALADYUM' => ['Gram paladyum', 'TRY', 'palladium'], 'USDTRY' => ['Dolar/TL', 'TRY', 'fx'],
        'XAUUSD' => ['Ons altın', 'USD', 'gold'], 'XAGUSD' => ['Ons gümüş', 'USD', 'silver'],
        'XPTUSD' => ['Platin ons', 'USD', 'platinum'], 'XPDUSD' => ['Paladyum ons', 'USD', 'palladium'], 'EURTRY' => ['Euro/TL', 'TRY', 'fx'],
    ];
    /**
     * Turkish gold coins as the mint (Darphane) strikes them: gross weight in grams, 22 carat
     * (916 thousandths fine). What a jeweller asks is this much fine gold plus workmanship and a
     * spread, which no public source we may use carries; the page shows the bullion value only.
     */
    private const COINS = [
        ['key' => 'ceyrek', 'name' => 'Çeyrek altın', 'gross_g' => 1.754],
        ['key' => 'yarim', 'name' => 'Yarım altın', 'gross_g' => 3.508],
        ['key' => 'tam', 'name' => 'Tam altın', 'gross_g' => 7.016],
        ['key' => 'cumhuriyet', 'name' => 'Cumhuriyet altını (Ata lira)', 'gross_g' => 7.216],
    ];
    private const COIN_FINENESS = 0.916;
    private const METAL_YEARS = 5;

    /**
     * Everything the precious-metals page shows that comes from the daily closes: each symbol's last
     * close with its changes over a day, a week, a month, three months, a year and five years, RSI,
     * where it stands against its 200-day average and its 52-week range, five years of closes for
     * the charts (daily for the last year, weekly before it), the gold/silver and gold/platinum
     * ratios, and the fine-gold content of the coins. The price of the moment is not here: the page
     * lays /api/live over this. GET /api/metals @return array<string,mixed>
     */
    public static function metals(): array
    {
        $keep = self::METAL_YEARS * 262 + 90;          // trading days in the window, with room for the day five years back
        $closes = [];                                  // symbol => [date => close], oldest first
        $symbols = [];
        foreach (self::METALS as $sym => [$name, $currency, $kind]) {
            $rows = array_reverse(Db::all('SELECT trade_date, close, high, low, rsi_14, sma_200 FROM market_daily
                                            WHERE symbol = ? AND close IS NOT NULL ORDER BY trade_date DESC LIMIT ' . $keep, [$sym]));
            // the currency source now and then sends a Saturday row that repeats Friday: not a day of trading
            $rows = array_values(array_filter($rows, fn(array $r) => (int) (new \DateTimeImmutable((string) $r['trade_date']))->format('N') <= 5));
            if (count($rows) < 2) {
                continue;
            }
            $last = $rows[count($rows) - 1];
            $asOf = (string) $last['trade_date'];
            $close = (float) $last['close'];
            $prev = (float) $rows[count($rows) - 2]['close'];
            $series = [];
            foreach ($rows as $r) {
                $series[(string) $r['trade_date']] = (float) $r['close'];
            }
            $closes[$sym] = $series;
            $dates = array_keys($series);
            $back = function (string $modify) use ($asOf, $dates, $series, $close): ?float {       // the change since the last close on or before that day
                $mark = (new \DateTimeImmutable($asOf))->modify($modify)->format('Y-m-d');
                if ($dates[0] > $mark) {
                    return null;
                }
                $then = null;
                foreach ($dates as $d) {
                    if ($d > $mark) {
                        break;
                    }
                    $then = $series[$d];
                }
                return $then ? $close / $then - 1 : null;
            };
            $yearAgo = (new \DateTimeImmutable($asOf))->modify('-1 year')->format('Y-m-d');
            $hi = $lo = null;
            foreach ($rows as $r) {
                if ((string) $r['trade_date'] <= $yearAgo) {
                    continue;
                }
                $h = (float) ($r['high'] ?? $r['close']);
                $l = (float) ($r['low'] ?? $r['close']);
                $hi = $hi === null ? $h : max($hi, $h);
                $lo = $lo === null || ($l > 0 && $l < $lo) ? $l : $lo;
            }
            $sma = $last['sma_200'] !== null ? (float) $last['sma_200'] : null;
            $symbols[] = [
                'symbol' => $sym, 'name' => $name, 'title' => MarketController::NAMES[$sym] ?? $name, 'currency' => $currency, 'kind' => $kind,
                'as_of' => $asOf, 'close' => $close, 'prev_close' => $prev,
                'change_1d' => $prev > 0 ? $close / $prev - 1 : null,
                'change_1w' => $back('-7 days'), 'change_1m' => $back('-1 month'), 'change_3m' => $back('-3 months'),
                'change_1y' => $back('-1 year'), 'change_5y' => $back('-5 years'),
                'rsi_14' => $last['rsi_14'] !== null ? (float) $last['rsi_14'] : null,
                'sma_200' => $sma, 'vs_sma_200' => $sma ? $close / $sma - 1 : null,
                'high_52w' => $hi, 'low_52w' => $lo, 'from_high_52w' => $hi ? $close / $hi - 1 : null,
                'spark' => array_slice(array_values($series), -63),
            ];
        }
        if (!$symbols) {
            return ['as_of' => null, 'symbols' => [], 'series' => ['dates' => []], 'ratios' => [], 'coins' => self::coins(), 'forecasts' => []];
        }
        $asOf = max(array_column($symbols, 'as_of'));
        // one calendar for every symbol: the days any of them traded in the window, each carrying its last close forward
        $from = (new \DateTimeImmutable($asOf))->modify('-' . self::METAL_YEARS . ' years')->modify('-7 days')->format('Y-m-d');
        $days = [];
        foreach ($closes as $series) {
            foreach ($series as $d => $_) {
                if ($d >= $from) {
                    $days[$d] = true;
                }
            }
        }
        ksort($days);
        $days = array_keys($days);
        $filled = [];                                   // symbol => list aligned with $days (null before its first row)
        foreach ($closes as $sym => $series) {
            $v = null;
            foreach ($series as $d => $c) {             // the last close before the window opens
                if ($d >= $from) {
                    break;
                }
                $v = $c;
            }
            $col = [];
            foreach ($days as $d) {
                $v = $series[$d] ?? $v;
                $col[] = $v;
            }
            $filled[$sym] = $col;
        }
        // the charts: every day of the last year, the last day of each week before it
        $yearAgo = (new \DateTimeImmutable($asOf))->modify('-1 year')->modify('-7 days')->format('Y-m-d');
        $pick = [];
        foreach ($days as $i => $d) {
            if ($d >= $yearAgo) {
                $pick[] = $i;
                continue;
            }
            $week = (new \DateTimeImmutable($d))->format('o-W');
            $next = $days[$i + 1] ?? null;
            if ($next === null || $next >= $yearAgo || (new \DateTimeImmutable($next))->format('o-W') !== $week) {
                $pick[] = $i;
            }
        }
        $out = ['dates' => array_map(fn(int $i) => $days[$i], $pick)];
        foreach ($filled as $sym => $col) {
            $out[$sym] = array_map(fn(int $i) => $col[$i] === null ? null : round($col[$i], $col[$i] < 100 ? 4 : 2), $pick);
        }
        $ratio = function (string $a, string $b) use ($filled, $days, $yearAgo): ?array {
            if (!isset($filled[$a], $filled[$b])) {
                return null;
            }
            $all = $year = [];
            foreach ($days as $i => $d) {
                if ($filled[$a][$i] !== null && $filled[$b][$i]) {
                    $all[] = $x = $filled[$a][$i] / $filled[$b][$i];
                    if ($d >= $yearAgo) {
                        $year[] = $x;
                    }
                }
            }
            if (!$all) {
                return null;
            }
            $now = $all[count($all) - 1];
            return ['a' => $a, 'b' => $b, 'now' => $now, 'avg_1y' => $year ? array_sum($year) / count($year) : null,
                    'avg_5y' => array_sum($all) / count($all), 'min_5y' => min($all), 'max_5y' => max($all),
                    'pctile_5y' => count(array_filter($all, fn(float $x) => $x <= $now)) / count($all)];
        };
        // which of them the range model covers (pipeline: gold_forecast), so the page can say "no model" without asking four times
        $in = implode(',', array_fill(0, count(self::METALS), '?'));
        $forecasts = array_column(Db::all("SELECT symbol, MAX(as_of) AS as_of FROM forecasts WHERE symbol IN ($in) GROUP BY symbol",
                                          array_keys(self::METALS)), 'as_of', 'symbol');
        return [
            'as_of' => $asOf,
            'symbols' => $symbols,
            'series' => $out,
            'ratios' => array_filter(['gold_silver' => $ratio('XAUUSD', 'XAGUSD'), 'gold_platinum' => $ratio('XAUUSD', 'XPTUSD')]),
            'coins' => self::coins(),
            'forecasts' => $forecasts,
            'ounce_grams' => MarketController::OZ,
        ];
    }

    /** @return list<array<string,mixed>> */
    private static function coins(): array
    {
        return array_map(fn(array $c) => $c + ['fineness' => self::COIN_FINENESS, 'fine_g' => round($c['gross_g'] * self::COIN_FINENESS, 4)], self::COINS);
    }
}
