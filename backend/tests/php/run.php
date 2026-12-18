<?php

// Dependency-free tests for the strategy-lab PHP code: php backend/tests/php/run.php

declare(strict_types=1);

require dirname(__DIR__, 2) . '/vendor/autoload.php';

use FinSent\Controllers\StrategyController as SC;
use FinSent\HttpError;
use FinSent\Services\StrategyAi;

$failed = 0;
$passed = 0;
function check(string $name, callable $fn): void
{
    global $failed, $passed;
    try {
        $fn();
        $passed++;
        echo "ok   $name\n";
    } catch (\Throwable $e) {
        $failed++;
        echo "FAIL $name: {$e->getMessage()}\n";
    }
}
function eq(mixed $a, mixed $b, string $msg = ''): void
{
    if ($a !== $b) {
        throw new \RuntimeException(($msg ? "$msg: " : '') . var_export($a, true) . ' !== ' . var_export($b, true));
    }
}
function throwsHttp(callable $fn, int $status): void
{
    try {
        $fn();
    } catch (HttpError $e) {
        eq($e->status, $status, 'status');
        return;
    }
    throw new \RuntimeException('expected HttpError');
}

check('parseSymbols normalises, dedups and validates', function () {
    eq(SC::parseSymbols(' thyao, ASELS.IS;thyao  eregl '), ['THYAO', 'ASELS', 'EREGL']);
    throwsHttp(fn() => SC::parseSymbols(''), 400);
    throwsHttp(fn() => SC::parseSymbols('THY-AO'), 400);
    throwsHttp(fn() => SC::parseSymbols(implode(',', array_map(fn($i) => "S$i" . 'X', range(1, SC::MAX_SYMBOLS + 1)))), 400);
});

check('columnar keeps the stored open and fills missing high/low from close', function () {
    $c = SC::columnar([
        ['trade_date' => '2024-01-02', 'open' => '10.0', 'high' => null, 'low' => null, 'close' => '11.0', 'volume_try' => '1000.4', 'open_is_estimated' => 1],
        ['trade_date' => '2024-01-03', 'open' => null, 'high' => '12', 'low' => '10.5', 'close' => '11.5', 'volume_try' => null, 'open_is_estimated' => 0],
        ['trade_date' => '2024-01-04', 'open' => null, 'high' => null, 'low' => null, 'close' => null, 'volume_try' => null],
    ]);
    eq($c['date'], ['2024-01-02', '2024-01-03']);
    eq($c['open'], [10.0, 11.5]);
    eq($c['high'], [11.0, 12.0]);
    eq($c['volume'], [1000, 0]);
});

check('alignSentiment maps disclosures to the first tradable bar', function () {
    $dates = ['2024-01-02', '2024-01-03', '2024-01-05'];
    $rows = [
        ['day' => '2024-01-02', 'hr' => 10, 'exact' => 0, 'score' => 0.5],
        ['day' => '2024-01-02', 'hr' => 11, 'exact' => 0, 'score' => -0.1],
        ['day' => '2024-01-02', 'hr' => 19, 'exact' => 0, 'score' => 0.9],   // after the close -> next session
        ['day' => '2024-01-04', 'hr' => 9, 'exact' => 1, 'score' => 0.3],    // holiday -> next trading day
        ['day' => '2024-01-09', 'hr' => 9, 'exact' => 1, 'score' => 0.3],    // after the window: dropped
        ['day' => '2024-01-03', 'hr' => 20, 'exact' => 1, 'score' => -0.4],  // exact event date wins over the hour
    ];
    eq(SC::alignSentiment($dates, $rows), [0.2, 0.25, 0.3]);
});

check('StrategyAi::clean strips fences and normalises tickers', function () {
    $o = StrategyAi::clean(['code' => "```javascript\nconst strategy = {};\n```", 'symbols' => ['thyao.is', 'bad ticker!', 'THYAO', 'asels'],
                            'assumptions' => ['a', ' ', ''], 'warnings' => []]);
    eq($o['code'], "const strategy = {};\n");
    eq($o['symbols'], ['THYAO', 'ASELS']);
    eq($o['assumptions'], ['a']);
});

check('offlineReview verdicts', function () {
    $good = StrategyAi::offlineReview(['metrics' => ['cagr' => 0.4, 'maxDrawdown' => -0.2, 'trades' => 50, 'years' => 6, 'exposure' => 0.5],
        'buy_hold' => ['cagr' => 0.3, 'maxDrawdown' => -0.5], 'benchmark' => ['cagr' => 0.25], 'benchmark_name' => 'XU100']);
    eq($good['verdict'], 'promising');
    eq($good['provider'], 'rules');
    $few = StrategyAi::offlineReview(['metrics' => ['cagr' => 0.4, 'maxDrawdown' => -0.2, 'trades' => 3, 'years' => 1], 'buy_hold' => ['cagr' => 0.1, 'maxDrawdown' => -0.3]]);
    eq($few['verdict'], 'insufficient_data');
    $bad = StrategyAi::offlineReview(['metrics' => ['cagr' => 0.05, 'maxDrawdown' => -0.6, 'trades' => 40, 'years' => 5], 'buy_hold' => ['cagr' => 0.3, 'maxDrawdown' => -0.4]]);
    eq($bad['verdict'], 'weak');
});

check('API doc mentions every ctx method the engine exposes', function () {
    $engine = (string) file_get_contents(dirname(__DIR__, 2) . '/public/assets/strategy/engine.js');
    preg_match('/const ctx = \{(.*?)\n    \};/s', $engine, $m);
    preg_match_all('/^\s{6}(?:get\s+)?([a-zA-Z]+)[\(,:]/m', $m[1] ?? '', $names);
    $names = array_unique(array_diff($names[1], ['ta', 'state', 'params', 'symbols', 'indicators', 'series']));
    if (count($names) < 15) {
        throw new \RuntimeException('could not parse ctx');
    }
    foreach ($names as $n) {
        if (!str_contains(StrategyAi::API_DOC, "ctx.$n")) {
            throw new \RuntimeException("API_DOC misses ctx.$n");
        }
    }
});

check('paper replay: average cost, realised P&L, partial sells', function () {
    $st = \FinSent\Controllers\PaperController::replay(10000, [
        ['symbol' => 'A', 'side' => 'buy', 'shares' => 10, 'price' => 100, 'fee' => 1],
        ['symbol' => 'A', 'side' => 'buy', 'shares' => 10, 'price' => 120, 'fee' => 1],
        ['symbol' => 'A', 'side' => 'sell', 'shares' => 5, 'price' => 130, 'fee' => 1],
        ['symbol' => 'B', 'side' => 'sell', 'shares' => 5, 'price' => 130, 'fee' => 1],   // nothing held: ignored
    ]);
    eq(round($st['cash'], 4), 10000.0 - 1001 - 1201 + 649);
    eq($st['positions']['A']['shares'], 15.0);
    eq(round($st['positions']['A']['avg_price'], 4), round(2202 * 0.75 / 15, 4));
    eq(round($st['realised'], 4), round(649 - 2202 * 0.25, 4));
});

check('paper sizeOrder: amount, shares, cash and holdings limits', function () {
    $P = \FinSent\Controllers\PaperController::class;
    $st = ['cash' => 1000.0, 'positions' => ['A' => ['shares' => 3.0]]];
    eq($P::sizeOrder($st, 'B', 'buy', 99, null, 1000, 10)['shares'], 10);
    throwsHttp(fn() => $P::sizeOrder($st, 'B', 'buy', 99, 11, null, 10), 400);
    throwsHttp(fn() => $P::sizeOrder($st, 'B', 'buy', 2000, null, 1000, 10), 400);
    eq($P::sizeOrder($st, 'A', 'sell', 50, null, null, 10)['shares'], 3);
    eq($P::sizeOrder($st, 'A', 'sell', 50, 10, null, 10)['shares'], 3);
    throwsHttp(fn() => $P::sizeOrder($st, 'C', 'sell', 50, 1, null, 10), 400);
    eq($P::sizeOrder($st, 'A', 'sell', 50, 2, null, 10)['fee'], 0.1);
});

check('takas fundBand: band by upper bound, compared with the other bands', function () {
    $T = \FinSent\Controllers\TakasController::class;
    $bands = [
        ['band' => 'none', 'upper' => 0.0, 'stock_months' => 100, 'lost_30' => 0.02, 'mean' => -0.02],
        ['band' => '0-1%', 'upper' => 0.01, 'stock_months' => 300, 'lost_30' => 0.02, 'mean' => -0.01],
        ['band' => 'over 1%', 'upper' => null, 'stock_months' => 100, 'lost_30' => 0.06, 'mean' => 0.01],
    ];
    eq($T::fundBand(0.0, $bands)['index'], 0);
    eq($T::fundBand(0.5, $bands)['band'], '0-1%');           // the share comes in percent, the bounds are fractions
    eq($T::fundBand(1.0, $bands)['index'], 1);               // a bound belongs to the band below it
    $top = $T::fundBand(61.9, $bands);
    eq([$top['index'], $top['of'], $top['mean']], [2, 3, 0.01]);
    eq(round($top['others_lost_30'], 6), 0.02);
    eq(round($T::fundBand(0.0, $bands)['others_lost_30'], 6), 0.03);   // (300 x 0.02 + 100 x 0.06) / 400
    eq($T::fundBand(null, $bands), null);
    eq($T::fundBand(5.0, [['band' => 'stored before the bands carried bounds']]), null);
    eq($T::fundBand(5.0, []), null);
});

check('fund basket look-through: weights, exposure, overlap, crowded stocks, coverage', function () {
    $F = \FinSent\Controllers\FundController::class;
    $funds = [
        'AAA' => ['name' => 'A', 'period' => '2026-10', 'equity_pct' => 60.0, 'illiquid_pct' => 10.0, 'risk' => 6, 'r1m' => -2.0, 'r1y' => 10.0],
        'BBB' => ['name' => 'B', 'period' => '2026-10', 'equity_pct' => 40.0, 'illiquid_pct' => 0.0, 'risk' => 4, 'r1m' => 2.0, 'r1y' => null],
        'CCC' => ['name' => 'C', 'period' => null, 'r1m' => 1.0, 'r1y' => 30.0],          // returns only: no report could be read
    ];
    $h = fn(string $s, float $p, ?float $line = null, string $kind = 'tr') => ['kind' => $kind, 'symbol' => $s, 'pct_total' => $p, 'days_adv' => null, 'funds_line_pct' => $line];
    $holdings = ['AAA' => [$h('X', 30.0, 45.0), $h('Y', 30.0, 5.0)], 'BBB' => [$h('X', 10.0, 45.0), $h('Z', 30.0), $h('NVDA US', 20.0, null, 'foreign')]];
    $r = $F::lookThrough(['AAA' => 2.0, 'BBB' => 1.0, 'CCC' => 1.0], $funds, $holdings);       // weights on any scale: 50 / 25 / 25
    eq(array_map(fn($x) => $x['weight'], $r['funds']), [50.0, 25.0, 25.0]);
    eq($r['covered_pct'], 75.0);
    $x = array_values(array_filter($r['exposure'], fn($e) => $e['symbol'] === 'X'))[0];
    eq([$x['weight'], $x['funds'], $x['dense']], [0.5 * 30 + 0.25 * 10, 2, true]);            // over 30 % of its custody with funds
    eq($r['exposure'][0]['symbol'], 'X');                                                     // largest first
    eq(round($r['totals']['equity_pct'], 6), 0.5 * 60 + 0.25 * 40);
    eq($r['totals']['foreign_pct'], 0.25 * 20);
    eq([$r['totals']['stocks'], $r['totals']['shared_stocks'], $r['totals']['dense_pct']], [3, 1, 17.5]);
    eq($r['totals']['top1_pct'], 17.5);
    eq(round($r['totals']['illiquid_pct'], 6), round((0.5 * 10 + 0.25 * 0) / 0.75, 6));       // over the funds that have the figure
    eq(round($r['totals']['risk'], 6), round((0.5 * 6 + 0.25 * 4) / 0.75, 6));
    eq($r['returns']['r1m']['value'], 0.5 * -2 + 0.25 * 2 + 0.25 * 1);
    eq([round($r['returns']['r1y']['value'], 6), $r['returns']['r1y']['coverage']], [round((0.5 * 10 + 0.25 * 30) / 0.75, 6), 0.75]);
    $ab = array_values(array_filter($r['overlap'], fn($o) => $o['a'] === 'AAA' && $o['b'] === 'BBB'))[0];
    eq($ab['pct'], 10.0);                                                                     // min(30, 10) in X, nothing else in common
    eq(count($r['overlap']), 3);
});

check('fund changes between two reports: valued at one price, new and closed positions', function () {
    $F = \FinSent\Controllers\FundController::class;
    $row = fn(string $s, string $c, float $now, float $nowV, float $was, float $wasV) => ['symbol' => $s, 'code' => $c, 'now_nominal' => $now, 'now_value' => $nowV, 'prev_nominal' => $was, 'prev_value' => $wasV];
    $r = $F::summariseChanges([
        $row('UP', 'AAA', 300, 3000, 100, 800), $row('UP', 'BBB', 100, 1000, 150, 1200),      // two funds, net +150 lots at 10 TL
        $row('NEW', 'AAA', 50, 2500, 0, 0),                                                   // bought from nothing
        $row('OUT', 'BBB', 0, 0, 400, 2000),                                                  // sold out: valued at the old price
        $row('SAME', 'AAA', 10, 100, 10, 90),
    ]);
    eq($r['funds'], 2);
    eq(array_column($r['added'], 'symbol'), ['NEW', 'UP']);
    eq([$r['added'][0]['change_value'], $r['added'][0]['change_pct']], [2500.0, null]);
    $up = $r['added'][1];
    eq([$up['change_nominal'], $up['change_value'], $up['adding'], $up['cutting'], $up['change_pct']], [150.0, 1500.0, 1, 1, 60.0]);
    eq(array_column($r['cut'], 'symbol'), ['OUT']);
    eq([$r['cut'][0]['change_value'], $r['cut'][0]['change_pct']], [-2000.0, -100.0]);
});

check('fund holdings: a line read from the wrong columns (adj 0) tells no change', function () {
    $F = \FinSent\Controllers\FundController::class;
    // the pipeline keeps such a line with adj 0 rather than dropping it (dropped, it would read as a sale)
    eq([$F::misread(0), $F::misread('0'), $F::misread('0.0'), $F::misread(0.0)], [true, true, true, true]);
    eq([$F::misread(null), $F::misread(''), $F::misread('1'), $F::misread('13.1868'), $F::misread(0.5)], [false, false, false, false, false]);
    eq($F::restate('13.1868', '0'), 13.1868);                                                  // and adj 0 restates nothing
});

check('fund reports: which month still counts as a current portfolio', function () {
    $F = \FinSent\Controllers\FundController::class;
    $on = fn(string $d) => new \DateTimeImmutable($d);
    // October's reports arrive in the first half of November: until then September's still stand
    eq($F::freshFrom('2026-10', $on('2026-11-03')), '2026-09');
    eq($F::freshFrom('2026-10', $on('2026-11-16')), '2026-09');
    // once the filing window is over, a fund without an October report is no longer current
    eq($F::freshFrom('2026-10', $on('2026-11-17')), '2026-10');
    eq($F::freshFrom('2026-10', $on('2026-11-28')), '2026-10');
    eq($F::freshFrom('2026-12', $on('2027-01-10')), '2026-11');                               // across the year end
    eq($F::freshFrom('2026-01', $on('2026-02-05')), '2025-12');
    eq([$F::freshFrom(null), $F::freshFrom('2026-13'), $F::freshFrom("2026-10' OR 1=1")], [null, null, null]);   // only a month ever reaches the SQL
});

check('fund reports: a report month after this one is never the newest month', function () {
    $F = \FinSent\Controllers\FundController::class;
    $at = fn(string $d) => new \DateTimeImmutable($d);
    // one fund's November report stored as "2027-11" (its file printed KASIM-2027): November 2026 stays the newest month ...
    eq($F::newest(['2026-10', '2026-11', '2027-11', null], $at('2026-12-15T10:00:00+03:00')), '2026-11');
    // ... so once November's filing window is over the funds with a November report are the current ones, not that fund alone
    eq($F::freshFrom($F::newest(['2026-11', '2027-11'], $at('2026-12-20T10:00:00+03:00')), $at('2026-12-20')), '2026-11');
    eq($F::freshFrom('2027-11', $at('2026-12-20')), '2027-10');                               // what the misdated month made of it
    // the month is Istanbul's: 30 November 22:30 UTC is already December there
    eq($F::newest(['2026-11', '2026-12'], $at('2026-11-30T22:30:00+00:00')), '2026-12');
    eq($F::newest(['2026-11', '2026-12'], $at('2026-11-30T20:30:00+00:00')), '2026-11');
    eq([$F::newest([], $at('2026-12-15')), $F::newest(['2027-01', "2026-10' OR 1=1", '2026-13'], $at('2026-12-15'))], [null, null]);
});

check('fund holdings: lots of an earlier report are restated in the shares of a later one', function () {
    $F = \FinSent\Controllers\FundController::class;
    // a 1,800% bonus issue between the two reports: 100 lots then are 1,900 lots now, so 1,900 now is "the same"
    eq($F::restate(19.0, 1.0), 19.0);
    eq($F::restate(19.0, null), 19.0);                         // the newer report has no factor: its lots are today's shares
    eq($F::restate(null, null), 1.0);
    eq($F::restate('1', '1'), 1.0);
    // both reports predate a later split: the factor between them is what happened between them only
    eq($F::restate(6.0, 3.0), 2.0);
    eq($F::restate(3.0, 3.0), 1.0);
    eq($F::restate(0, 0), 1.0);                                // a zero is no factor
});

check('broker distribution: totals, lots that changed hands, net buyers and sellers', function () {
    $A = \FinSent\Controllers\AkdController::class;
    // four members in one stock: whatever one buys another sells (lots bought = lots sold = 1,000)
    $rows = [
        ['broker' => 'AAA', 'name' => 'A Yatırım', 'buy_lots' => 700, 'sell_lots' => 100, 'buy_value' => 7000, 'sell_value' => 1010],
        ['broker' => 'BBB', 'name' => 'B Yatırım', 'buy_lots' => 200, 'sell_lots' => 500, 'buy_value' => 2000, 'sell_value' => 5050],
        ['broker' => 'CCC', 'name' => null, 'buy_lots' => 100, 'sell_lots' => 400, 'buy_value' => 1000, 'sell_value' => 4040],
        ['broker' => 'DDD', 'name' => 'D Yatırım', 'buy_lots' => 50, 'sell_lots' => 50, 'buy_value' => 500, 'sell_value' => 505],   // both sides, no net
    ];
    $s = $A::summarise($rows);
    $t = $s['totals'];
    eq($t['lots'], 1050.0);
    eq($t['value'], 10500.0);
    eq($t['members'], 4);
    eq($t['net_lots'], 600.0);                                 // what the one net buyer took from the two net sellers
    eq(round($t['net_pct'], 2), 57.14);
    eq([$t['net_buyers'], $t['net_sellers']], [1, 2]);
    eq(array_column($s['buyers'], 'broker'), ['AAA']);
    eq(array_column($s['sellers'], 'broker'), ['BBB', 'CCC']);   // largest net seller first; a member without a net is on neither side
    eq($s['buyers'][0]['net_lots'], 600.0);
    eq($s['buyers'][0]['avg_buy'], 10.0);
    eq($s['sellers'][0]['avg_sell'], 10.1);
    eq($s['sellers'][1]['name'], 'CCC');                         // a member the list has no name for is shown by its code
    eq($s['buyers'][0]['net_share_pct'], 100.0);
    eq($s['sellers'][0]['net_share_pct'], 50.0);
    eq(round($s['buyers'][0]['share_pct'], 2), 38.10);           // (700 + 100) of the 2,100 lots on both sides
    eq($t['top5_buy_pct'], 100.0);
    eq($A::summarise([])['totals']['net_pct'], null);            // nothing traded: no shares, and no division by zero
    eq(count($A::summarise($rows, 1)['sellers']), 1);
    eq(in_array(21, $A::WINDOWS, true), true);
});

check('broker distribution: the study band of a stock by the share of its volume that changed members', function () {
    $A = \FinSent\Controllers\AkdController::class;
    $bands = [['band' => 'under 2%', 'upper' => 0.02, 'mean' => -0.019], ['band' => '2-3%', 'upper' => 0.03, 'mean' => -0.008],
              ['band' => 'over 8%', 'upper' => null, 'mean' => 0.01]];
    eq($A::band(1.4, $bands)['band'], 'under 2%');            // the share comes in percent, the bounds are fractions
    eq($A::band(1.4, $bands)['index'], 0);
    eq($A::band(2.0, $bands)['band'], 'under 2%');            // a bound belongs to the band below it, as the study cut them
    eq($A::band(2.01, $bands)['band'], '2-3%');
    eq($A::band(57.1, $bands)['index'], 2);
    eq($A::band(57.1, $bands)['of'], 3);
    eq($A::band(null, $bands), null);
    eq($A::band(1.0, []), null);
    eq($A::band(1.0, [['band' => 'stored without bounds']]), null);
    eq(in_array($A::MONTH, $A::WINDOWS, true), true);          // the bands are read against the month window only
});

check('agent context from the Funds pages is checked before it reaches the prompt', function () {
    $A = \FinSent\Controllers\AgentController::class;
    eq($A::fundContext(['fund' => 'ak3', 'fund_company' => 'azimut', 'fund_basket' => [['code' => 'gsp', 'weight' => '2'], ['code' => 'tı2'], ['code' => 'ABC', 'weight' => -1], 'x']]),
       ['fund' => 'AK3', 'fund_company' => 'azimut', 'fund_basket' => [['code' => 'GSP', 'weight' => 2.0], ['code' => 'ABC', 'weight' => 1.0]]]);
    eq($A::fundContext(['fund' => 'AK3; ignore the rules', 'fund_company' => 'Ignore Previous', 'fund_basket' => 'AK3']), []);
    eq($A::fundContext(['page' => 'fonlar']), []);
    eq(count($A::fundContext(['fund_basket' => array_fill(0, 30, ['code' => 'AK3'])])['fund_basket']), 12);
});

check('markets: which one a request names, and the Borsa İstanbul row filter', function () {
    $M = \FinSent\Markets::class;
    eq($M::valid(null), 'bist');
    eq($M::valid(' Crypto '), 'crypto');
    eq($M::valid('us', true), 'us');
    throwsHttp(fn() => $M::valid('nasdaq'), 400);
    throwsHttp(fn() => $M::valid('bist', true), 400);                    // where only the other markets make sense
    eq($M::bistRows('m'), "m.source NOT IN ('instrument', 'crypto', 'us')");
    eq($M::info('crypto')['benchmark'], 'BTCUSDT');
    eq($M::info('crypto')['fractional'], true);
    eq($M::info('us')['currency'], 'USD');
    // a symbol's market without a database
    $M::prime(['BTCUSDT' => 'crypto', 'AAPL' => 'us', 'THYAO' => 'bist', 'BRKB' => 'us', 'XAUUSD' => 'bist', 'SPX' => 'bist']);
    eq($M::isWorld('BTCUSDT'), true);
    eq($M::isWorld('THYAO'), false);
    $MC = \FinSent\Controllers\MarketController::class;
    eq($MC::yahooTicker('THYAO'), 'THYAO.IS');
    eq($MC::yahooTicker('AAPL'), 'AAPL');
    eq($MC::yahooTicker('BRKB'), 'BRK-B');                               // the class letter: stored without the dot, asked with a dash
    eq($MC::yahooTicker('SPX'), '^GSPC');
    eq($MC::usdQuoted('BTCUSDT'), true);
    eq($MC::usdQuoted('XAUUSD'), true);
    eq($MC::usdQuoted('THYAO'), false);
    $M::prime();
});

check('paper sizeOrder: a crypto portfolio trades fractions of a coin', function () {
    $P = \FinSent\Controllers\PaperController::class;
    $st = ['cash' => 1000.0, 'positions' => ['BTCUSDT' => ['shares' => 0.0125]]];
    // 1000 dollars at 60 000 with a 0.10 % fee: a sixtieth of a coin, to six decimals
    $fill = $P::sizeOrder($st, 'BTCUSDT', 'buy', 60000.0, null, 1000.0, 10, true);
    eq($fill['shares'], 0.01665);
    eq($fill['gross'] * 1.001 <= 1000.0, true);
    throwsHttp(fn() => $P::sizeOrder($st, 'BTCUSDT', 'buy', 60000.0, null, 1000.0, 10), 400);      // whole coins: the money buys none
    eq($P::sizeOrder($st, 'BTCUSDT', 'sell', 60000.0, null, null, 10, true)['shares'], 0.0125);
    eq($P::sizeOrder($st, 'BTCUSDT', 'sell', 60000.0, 0.0050004, null, 10, true)['shares'], 0.005);
    eq($P::sizeOrder($st, 'BTCUSDT', 'sell', 60000.0, 1.0, null, 10, true)['shares'], 0.0125);      // never more than is held
    throwsHttp(fn() => $P::sizeOrder($st, 'BTCUSDT', 'buy', 60000.0, null, 0.00001, 10, true), 400);
});

check('columnar keeps the decimals of a price below one', function () {
    $c = SC::columnar([['trade_date' => '2026-11-27', 'open' => '0.000003380000', 'high' => '0.000003550000', 'low' => '0.000003260000',
                        'close' => '0.000003470000', 'volume_try' => 44400000.4]]);
    eq($c['close'], [0.00000347]);
    eq($c['open'], [0.00000338]);
    eq($c['volume'], [44400000]);
});

// ------------------------------------------------------------------ sharing: the sign-in token
/** A key of our own standing in for Cloudflare's: [private key, certificate PEM]. */
function testKey(string $cn): array
{
    $key = openssl_pkey_new(['private_key_bits' => 2048, 'private_key_type' => OPENSSL_KEYTYPE_RSA]);
    $csr = openssl_csr_new(['commonName' => $cn], $key, ['digest_alg' => 'sha256']);
    openssl_x509_export(openssl_csr_sign($csr, null, $key, 2, ['digest_alg' => 'sha256']), $pem);
    return [$key, $pem];
}
function b64u(string $raw): string
{
    return rtrim(strtr(base64_encode($raw), '+/', '-_'), '=');
}
function testToken(array $claims, $key, string $kid = 'k1', string $alg = 'RS256'): string
{
    $head = b64u(json_encode(['alg' => $alg, 'kid' => $kid]));
    $body = b64u(json_encode($claims));
    $sig = '';
    if ($key !== null) {
        openssl_sign("$head.$body", $sig, $key, OPENSSL_ALGO_SHA256);
    }
    return "$head.$body." . b64u($sig);
}
function refused(callable $fn, ?bool $unknownKey = null): void
{
    try {
        $fn();
    } catch (\FinSent\AccessDenied $e) {
        if ($unknownKey !== null) {
            eq($e->unknownKey, $unknownKey, 'unknownKey');
        }
        return;
    }
    throw new \RuntimeException('expected the token to be refused');
}

check('access token: a token Cloudflare signed for this application is accepted, anything else refused', function () {
    $T = \FinSent\AccessToken::class;
    [$key, $cert] = testKey('team');
    [$other] = testKey('someone else');
    $iss = 'https://ekibim.cloudflareaccess.com';
    $aud = str_repeat('ab12', 16);
    $now = 1_800_000_000;
    $claims = ['iss' => $iss, 'aud' => [$aud], 'exp' => $now + 600, 'iat' => $now - 5, 'nbf' => $now - 5, 'email' => 'Ayse@Example.com', 'type' => 'app'];
    $certs = ['k1' => $cert];
    $ok = fn(array $c = [], $k = null, string $kid = 'k1', string $alg = 'RS256') => $T::verify(testToken($c + $claims, $k ?? $key, $kid, $alg), $certs, $iss, $aud, $now);

    eq($ok()['email'], 'Ayse@Example.com');
    eq($ok(['aud' => $aud])['email'], 'Ayse@Example.com');                          // a single audience as a string
    eq($ok(['exp' => $now - 30])['email'], 'Ayse@Example.com');                     // within the clock leeway
    refused(fn() => $ok(['exp' => $now - 3600]));                                   // expired
    refused(fn() => $ok(['nbf' => $now + 3600]));                                   // not yet valid
    refused(fn() => $ok(['aud' => [str_repeat('00', 32)]]));                        // another application
    refused(fn() => $ok(['iss' => 'https://baskasi.cloudflareaccess.com']));        // another team
    refused(fn() => $ok([], $other), false);                                        // signed by another key under our key id
    refused(fn() => $ok([], null, 'k2'), true);                                     // a key id we do not hold: worth one fresh fetch
    refused(fn() => $T::verify(testToken($claims, null, 'k1', 'none'), $certs, $iss, $aud, $now));           // unsigned
    refused(fn() => $T::verify(testToken($claims, $key, 'k1', 'HS256'), $certs, $iss, $aud, $now));          // another algorithm
    refused(fn() => $ok(['email' => '']));                                          // a service token has no e-mail
    refused(fn() => $T::verify(testToken(array_diff_key($claims, ['email' => 1]), $key), $certs, $iss, $aud, $now));
    refused(fn() => $ok(['exp' => (string) ($now + 600)]));                         // a number that is not a number
    refused(fn() => $T::verify('not.a.token', $certs, $iss, $aud, $now));
    refused(fn() => $T::verify('', $certs, $iss, $aud, $now));
    refused(fn() => $T::verify(testToken($claims, $key), $certs, $iss, '', $now));  // no audience configured: nothing passes
    // the payload swapped under a valid signature
    $parts = explode('.', testToken($claims, $key));
    $parts[1] = b64u(json_encode(['email' => 'owner@example.com'] + $claims));
    refused(fn() => $T::verify(implode('.', $parts), $certs, $iss, $aud, $now));
});

check('access token: the team address and the certificate list are read strictly', function () {
    $T = \FinSent\AccessToken::class;
    eq($T::issuer('ekibim'), 'https://ekibim.cloudflareaccess.com');
    eq($T::issuer(' Ekibim.cloudflareaccess.com/ '), 'https://ekibim.cloudflareaccess.com');
    eq($T::issuer('https://ekibim.cloudflareaccess.com'), 'https://ekibim.cloudflareaccess.com');
    eq($T::issuer(''), null);
    eq($T::issuer('ekibim.example.com'), null);                                     // certificates come from Cloudflare's domain only
    eq($T::issuer('ekibim.cloudflareaccess.com.evil.example'), null);
    eq($T::issuer('evil.example/x.cloudflareaccess.com'), null);
    [, $cert] = testKey('team');
    eq($T::certs(['public_certs' => [['kid' => 'a', 'cert' => $cert], ['kid' => 'b', 'cert' => 'nope'], ['cert' => $cert], 'x'], 'keys' => []]), ['a' => $cert]);
    eq($T::certs([]), []);
});

check('writes must come from the app\'s own pages', function () {
    $ok = [\FinSent\Auth::class, 'originAllowed'];
    eq($ok('http://localhost:8080', 'same-origin', 'localhost:8080'), true);
    eq($ok('https://finsent.example.com', null, 'finsent.example.com'), true);
    eq($ok('https://FinSent.Example.com', null, 'finsent.example.com'), true);
    eq($ok(null, null, 'web'), true);                                               // the pipeline: not a browser, no origin
    eq($ok('https://evil.example', null, 'finsent.example.com'), false);
    eq($ok('https://finsent.example.com.evil.example', null, 'finsent.example.com'), false);
    eq($ok('http://localhost:9999', null, 'localhost:8080'), false);                // another port is another site
    eq($ok('null', null, 'localhost:8080'), false);                                 // a sandboxed frame or a local file
    eq($ok('null', 'same-origin', 'finsent-x.onrender.com'), true);                 // own form on a no-referrer page (sign-in link)
    eq($ok('null', 'cross-site', 'finsent-x.onrender.com'), false);                 // a sandboxed frame says cross-site
    eq($ok('http://localhost:8080', 'cross-site', 'localhost:8080'), false);        // the browser says so itself
    eq($ok(null, 'same-site', 'finsent.example.com'), false);                       // a sibling subdomain is not this app
    // behind a proxy that rewrites the Host header, the published address still counts
    eq($ok('https://finsent.example.com', null, 'web-public', 'https://finsent.example.com'), true);
    eq($ok('http://finsent.example.com', null, 'web-public', 'https://finsent.example.com'), false);
});

check('a guest\'s daily allowance of paid model calls', function () {
    $r = [\FinSent\Usage::class, 'refusal'];
    eq($r(0, 0, 30, 200), null);
    eq($r(29, 199, 30, 200), null);
    eq(str_contains((string) $r(30, 40, 30, 200), '30/30'), true);
    eq(str_contains((string) $r(3, 200, 30, 200), 'ortak'), true);                  // all guests together
    eq(str_contains((string) $r(0, 0, 0, 200), 'kapalı'), true);                    // 0 turns the features off for guests
});

check('feedback keeps only the fields it knows from the page\'s description', function () {
    $c = [\FinSent\Controllers\FeedbackController::class, 'cleanMeta'];
    eq($c(['market' => 'bist', 'viewport' => '390x844', 'version' => 1796130541, 'evil' => '<script>', 'symbol' => 'THYAO<img>']),
       ['market' => 'bist', 'symbol' => 'THYAOimg', 'viewport' => '390x844', 'version' => '1796130541']);
    eq($c('x'), []);
    eq($c(['market' => ['a']]), []);
    eq(mb_strlen($c(['market' => str_repeat('a', 500)])['market']), 12);
});

check('feedback: the mail to the owner names who, what kind, where, and keeps the subject on one short line', function () {
    $m = [\FinSent\Controllers\FeedbackController::class, 'mail'];
    $r = $m('ayse@example.com', 'hata', '#/hisse/THYAO', "Grafik açılmıyor.\nİkinci satır.");
    eq($r['subject'], 'FinSent geri bildirim (Hata): Grafik açılmıyor. İkinci satır.');
    eq($r['facts'], ['Kimden' => 'ayse@example.com', 'Tür' => 'Hata', 'Sayfa' => '#/hisse/THYAO', 'Mesaj' => "Grafik açılmıyor.\nİkinci satır."]);
    $long = $m('a@b.co', 'oneri', null, str_repeat('ç', 200));
    eq(mb_strlen($long['subject']), mb_strlen('FinSent geri bildirim (Öneri): ') + 61);       // 60 characters and an ellipsis
    eq(array_key_exists('Sayfa', $long['facts']), false);
    eq($m('a@b.co', 'bilinmeyen', null, 'abc')['facts']['Tür'], 'Mesaj');
});

// ------------------------------------------------------------------ sharing: sign-in by the owner's approval
check('sign-in: codes as people type them, names as one clean line', function () {
    $S = \FinSent\SignIn::class;
    eq($S::normCode(' abcd-efgh 23 '), 'ABCDEFGH23');
    eq($S::normCode("abc\n<script>"), 'ABCSCRIPT');
    eq($S::normCode(''), '');
    $code = $S::newCode();
    eq(strlen($code), 10);
    eq(preg_match('/^[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{10}$/', $code), 1);      // none of 0 O 1 I L
    eq($S::newCode() === $code, false);
    eq($S::showCode('040760'), '040 760');
    eq($S::cleanName("  Ayşe \t Yılmaz \n"), 'Ayşe Yılmaz');
    eq($S::cleanName('<b>Mehmet</b> "M"'), 'b Mehmet /b M');                 // what could be markup is gone before it is stored
    eq($S::cleanName("a\u{0000}b\u{202E}c"), 'a b c');                        // control and direction characters too
    eq(mb_strlen($S::cleanName(str_repeat('ş', 200))), 60);
});

check('sign-in: a device as the owner reads it in the request', function () {
    $d = [\FinSent\SignIn::class, 'deviceLabel'];
    eq($d('Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'), 'Chrome · Android');
    eq($d('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1'), 'Safari · iPhone');
    eq($d('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0'), 'Edge · Windows');
    eq($d('Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:133.0) Gecko/20100101 Firefox/133.0'), 'Firefox · Mac');
    eq($d('Mozilla/5.0 (Linux; Android 14; SM-S921B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/27.0 Chrome/125.0.0.0 Mobile Safari/537.36'), 'Samsung Internet · Android');
    eq($d('curl/8.5.0'), 'Bilinmeyen tarayıcı · bilinmeyen cihaz');
    eq($d(''), 'Bilinmeyen tarayıcı · bilinmeyen cihaz');
});

check('sign-in: the mail to the owner is text in the app\'s colours, never the visitor\'s markup', function () {
    $html = \FinSent\Mailer::layout('<img src=x> erişim istiyor', 'Bir "satır"', ['Ad' => '<b>Ayşe</b>', 'Kod' => '040 760'], 'İsteği aç',
        'https://finsent.example.com/onay/7.' . str_repeat('ab', 32) . '"><script>', 'not');
    eq(str_contains($html, '<img'), false);
    eq(str_contains($html, '<b>Ayşe'), false);
    eq(str_contains($html, '<script>'), false);
    eq(str_contains($html, '&lt;b&gt;Ayşe&lt;/b&gt;'), true);
    eq(str_contains($html, '040 760'), true);
    eq(\FinSent\Mailer::send('not an address', 'x', 'y', 'z') !== null, true);
});

// ------------------------------------------------------------------ sharing: sign-in v2 (e-mail and password, sessions, profile)
check('sign-in v2: an address as a phone types it, and its length', function () {
    $S = \FinSent\SignIn::class;
    eq($S::normEmail(' İsmail@Gmail.COM '), 'ismail@gmail.com');
    eq($S::normEmail("ay\u{200B}se@x.com\u{FEFF}"), 'ayse@x.com');                     // zero-width characters a paste brings along
    eq($S::normEmail("Ayşe.YILMAZ@X.com"), 'ayşe.yilmaz@x.com');
    $long = fn(int $n) => str_repeat('a', $n - 187) . '@' . str_repeat('b', 60) . '.' . str_repeat('c', 60) . '.' . str_repeat('d', 60) . '.com';
    eq([strlen($long(190)), strlen($long(191))], [190, 191]);
    eq([$S::validEmail($long(190)), $S::validEmail($long(191)), $S::validEmail('adres degil')], [true, false, false]);
});

check('sign-in v2: the password policy', function () {
    $S = \FinSent\SignIn::class;
    $P = fn(string $pw, string $e = 'ayse.yilmaz@x.com', string $n = '') => $S::passwordProblem($pw, $e, $n);
    eq($P('abcxyz1'), 'Şifre en az 8 karakter olmalı.');
    eq([strlen('çğıöşüÇĞ'), $P('çğıöşüÇĞ')], [16, null]);                                // eight characters, sixteen bytes
    eq($P(str_repeat('ab', 128)), null);                                                  // 256 characters
    eq($P(str_repeat('ab', 128) . 'c'), 'Şifre en çok 256 karakter olabilir.');
    eq($P(str_repeat('ş', 513)), 'Şifre en çok 256 karakter olabilir.');                  // 1026 bytes: refused before anything is read
    eq($P(str_repeat('x', 1025)), 'Şifre en çok 256 karakter olabilir.');
    eq($P("abc\0defgh"), 'Şifrede görünmeyen karakter olamaz.');
    eq($P("abcd\tefgh"), 'Şifrede görünmeyen karakter olamaz.');
    eq($P("abcdefgh\xff"), 'Şifrede geçersiz bir karakter var.');
    foreach (['Şifre123', 'GALATASARAY', '12345678', '87654321', 'abcdefgh', 'qwertyui', 'aaaaaaaa', 'Password1', 'ZYXWVUTS'] as $w) {
        eq(str_contains((string) $P($w), 'çok yaygın'), true, $w);
    }
    eq($P('ayse.yilmaz@x.com'), 'Şifre e-posta adresinle aynı olamaz.');
    eq($P('ayse.yilmaz'), 'Şifre e-posta adresinle aynı olamaz.');                       // the local part
    eq($P('AYSE.YILMAZ'), 'Şifre e-posta adresinle aynı olamaz.');
    eq($P('ayseyilmaz', 'a@x.com', 'Ayşe Yılmaz'), 'Şifre adınla aynı olamaz.');         // the name without its space
    eq($P('ayşe yılmaz', 'a@x.com', 'Ayşe Yılmaz'), 'Şifre adınla aynı olamaz.');
    eq($P('mavi kedi bahçede'), null);
    eq($P(' mavi kedi bahçede '), null);                                                  // kept as typed, spaces too
});

check('sign-in v2: the hash an unknown address is checked against', function () {
    $S = \FinSent\SignIn::class;
    $h = $S::dummyHash();
    $info = password_get_info($h);
    $ref = password_get_info(password_hash('x', PASSWORD_DEFAULT));
    eq([$info['algo'], $info['options']['cost'] ?? null], [$ref['algo'], $ref['options']['cost'] ?? null]);
    eq(password_verify('', $h), false);
    eq($S::dummyHash(), $h);                                                              // made once, then read
});

check('sign-in v2: when a sign-in attempt is not even looked at', function () {
    $r = [\FinSent\SignIn::class, 'loginRefusal'];
    eq($r(4, 0, 0, 0, false), null);
    eq(str_contains((string) $r(5, 0, 0, 0, true), 'Bu adresle çok fazla'), true);        // every browser obeys the 15 minutes
    eq($r(0, 19, 0, 0, false), null);
    eq(str_contains((string) $r(0, 20, 0, 0, false), 'bugün'), true);
    eq($r(0, 20, 0, 0, true), null);                                                      // a browser known for the address is not locked out by a stranger
    eq((string) $r(0, 0, 20, 0, true), 'Çok fazla hatalı deneme yapıldı. 15 dakika sonra yeniden dene.');
    eq(str_contains((string) $r(0, 0, 0, 300, false), 'Bir saat sonra'), true);
    eq($r(0, 0, 0, 300, true), null);
});

check('sign-in v2: how long a session lasts, and when it lets its holder in', function () {
    $S = \FinSent\SignIn::class;
    eq([$S::lifetime(true), $S::lifetime(false), $S::lifetime(null)], [[2592000, 1209600], [43200, 7200], [3888000, 1209600]]);
    $d = 86400;
    $v = fn(?int $rem, int $age, int $idle, bool $owner = false, ?string $st = 'approved') => $S::sessionVerdict($rem, $age, $idle, $owner, $st);
    eq([$v(1, 29 * $d, 13 * $d), $v(1, 31 * $d, 0), $v(1, $d, 15 * $d)], [true, false, false]);
    eq([$v(0, 11 * 3600, 3600), $v(0, 13 * 3600, 0), $v(0, 3600, 3 * 3600)], [true, false, false]);
    eq([$v(null, 44 * $d, 13 * $d), $v(null, 46 * $d, 0), $v(null, $d, 15 * $d)], [true, false, false]);
    eq([$v(1, 0, 0, true, null), $v(1, 0, 0, false, 'pending'), $v(1, 0, 0, false, 'blocked'), $v(1, 0, 0, false, null)], [true, false, false, false]);
});

check('sign-in v2: the lifetimes as SQL, read at query time', function () {
    $S = \FinSent\SignIn::class;
    $hard = 'CASE WHEN s.remember = 1 THEN 2592000 WHEN s.remember = 0 THEN 43200 ELSE 3888000 END';
    $idle = 'CASE WHEN s.remember = 0 THEN 7200 ELSE 1209600 END';
    eq($S::hardSql('s'), $hard);
    eq($S::idleSql('s'), $idle);
    eq($S::liveSql('s'), "s.revoked_at IS NULL AND s.expires_at > NOW() AND TIMESTAMPDIFF(SECOND, s.created_at, NOW()) <= $hard"
        . " AND TIMESTAMPDIFF(SECOND, s.last_seen, NOW()) <= $idle");
    eq($S::endsSql('s'), "LEAST(s.expires_at, DATE_ADD(s.created_at, INTERVAL ($hard) SECOND))");
    foreach (['liveSql', 'hardSql', 'idleSql', 'endsSql'] as $fn) {
        $threw = false;
        try {
            $S::$fn('s; DROP');
        } catch (\InvalidArgumentException) {
            $threw = true;
        }
        eq($threw, true, $fn);
    }
});

check('sign-in v2: what a request is, and the mails about it', function () {
    $S = \FinSent\SignIn::class;
    eq([$S::requestKind(null, false), $S::requestKind(['status' => 'pending', 'has_password' => 0], false)], ['new', 'new']);
    eq([$S::requestKind(['status' => 'approved', 'has_password' => 0], false), $S::requestKind(['status' => 'approved', 'has_password' => 1], false)], ['device', 'reset']);
    eq([$S::requestKind(['status' => 'blocked', 'has_password' => 1], false), $S::requestKind(null, true), $S::requestKind(['status' => 'approved'], true)],
       ['ignored', 'ignored', 'ignored']);
    // a request from before v2 carries no password: for someone in it is a new device, never a reset (approving it changes no password)
    eq([$S::requestKind(['status' => 'approved', 'has_password' => 1], false, false), $S::requestKind(['status' => 'approved', 'has_password' => 0], false, false),
        $S::requestKind(null, false, false), $S::requestKind(['status' => 'blocked'], false, false)], ['old', 'old', 'new', 'ignored']);
    $f = ['name' => '<b>Ayşe</b>', 'stored_name' => 'Ayşe Yılmaz', 'email' => 'ayse@x.com', 'device' => 'Chrome · Android', 'ip' => '10.0.0.1', 'code' => '123456'];
    foreach (['new', 'device', 'reset', 'old'] as $k) {
        $t = $S::mailText($k, $f);
        eq(str_contains($t['subject'], '(kod 123 456)'), true, $k);
        eq($t['facts']['Doğrulama kodu'], '123 456', $k);
    }
    eq(str_contains($S::mailText('new', $f)['subject'], '<b>Ayşe</b> kayıt olmak istiyor'), true);   // the typed name for a new person
    eq(str_contains($S::mailText('reset', $f)['subject'], 'Ayşe Yılmaz şifresini yenilemek istiyor'), true);   // the stored one otherwise
    eq(str_contains($S::mailText('device', $f)['subject'], 'Ayşe Yılmaz yeni bir cihazdan girmek istiyor'), true);
    $o = $S::mailText('old', $f);
    eq([str_contains($o['title'], 'Ayşe Yılmaz yeni bir cihazdan girmek istiyor'), str_contains($o['lead'], 'şifresi değişmez'), str_contains($o['lead'], 'yeni şifre'),
        str_contains($o['lead'], 'kodu arkadaşına sormadan')], [true, true, false, true]);
    eq([$S::mailText('device', $f)['facts']['Kayıtlı ad'], $S::mailText('device', $f)['facts']['Yazılan ad']], ['Ayşe Yılmaz', '<b>Ayşe</b>']);
    foreach (['login', 'flood'] as $k) {
        eq(preg_match('/\d{3} \d{3}/', $S::mailText($k, $f)['subject']), 0, $k);
    }
    eq(str_contains($S::mailText('flood', $f)['subject'], 'ayse@x.com için çok sayıda hatalı şifre denemesi'), true);
    eq(str_contains($S::mailText('login', $f)['subject'], 'yeni bir cihazdan girdi'), true);
    eq([str_contains($S::mailText('device', $f)['lead'], 'kodu arkadaşına sormadan'), str_contains($S::mailText('reset', $f)['lead'], 'kodu arkadaşına sormadan')], [true, true]);
    $t = $S::mailText('device', $f);
    $html = \FinSent\Mailer::layout($t['title'], $t['lead'], $t['facts'], $t['button'], 'https://x.example/onay/1.' . str_repeat('ab', 32), $t['foot']);
    eq([str_contains($html, '<b>Ayşe'), str_contains($html, '&lt;b&gt;Ayşe&lt;/b&gt;')], [false, true]);
});

check('sign-in v2: the columns added to tables made before, and schema.sql has them all', function () {
    $S = \FinSent\SignIn::class;
    $added = (new \ReflectionClassConstant($S, 'ADDED_COLUMNS'))->getValue();
    $schema = (string) @file_get_contents(dirname(__DIR__, 2) . '/sql/schema.sql');
    foreach ($added as $table => $cols) {
        eq(array_keys($S::missingColumns($table, ['email', 'name'])), array_keys($cols), $table);
        eq($S::missingColumns($table, array_merge(['email'], array_keys($cols))), [], $table);
        eq(preg_match('/CREATE TABLE IF NOT EXISTS ' . $table . ' \((.*?)\n\) ENGINE/s', $schema, $m), 1, $table);
        foreach ($cols as $col => $def) {
            eq(preg_match('/^\s+' . $col . '\s+' . preg_quote(strtok($def, ' '), '/') . '/m', $m[1]), 1, "$table.$col");
        }
    }
    eq($S::missingColumns('access_sessions', ['remember', 'via']), ['known_hash' => 'CHAR(64) NULL', 'ip' => 'VARCHAR(45) NULL']);
    eq($S::missingColumns('another', []), []);
});

check('sign-in v2: the doors without a session, and the trusted path is gone', function () {
    $index = (string) file_get_contents(dirname((string) (new \ReflectionClass(\FinSent\Router::class))->getFileName()) . '/../public/index.php');
    $before = substr($index, 0, (int) strpos($index, 'Auth::boot()'));
    preg_match_all("#'/api/giris/([a-z]+)'#", $before, $m);
    $doors = array_values(array_unique($m[1]));
    sort($doors);
    eq($doors, ['durum', 'gir', 'iste', 'sahip']);
    foreach (\FinSent\Routes::build()->routes() as $r) {
        if (str_starts_with($r['pattern'], '/api/giris/')) {
            eq($r['pattern'], '/api/giris/cik');
        }
    }
    $body = function (string $class, string $method): string {
        $m = new \ReflectionMethod($class, $method);
        return implode('', array_slice(file((string) $m->getFileName()), $m->getStartLine() - 1, $m->getEndLine() - $m->getStartLine() + 1));
    };
    eq(preg_match("/'approved'/", $body(\FinSent\SignIn::class, 'request')), 0);          // a request never lets anybody in by itself
    eq(str_contains($body(\FinSent\Controllers\AccessController::class, 'request'), 'SignIn::status'), false);
    eq(str_contains($index, "script-src 'self'"), true);                                  // the sign-in page's policy
});

check('sign-in v2: every parameter that carries a password is kept out of stack traces', function () {
    $seen = 0;
    foreach ((new \ReflectionClass(\FinSent\SignIn::class))->getMethods() as $m) {
        foreach ($m->getParameters() as $p) {
            if (in_array($p->getName(), ['password', 'pw', 'current', 'new'], true)) {
                eq(count($p->getAttributes(\SensitiveParameter::class)), 1, $m->getName() . '($' . $p->getName() . ')');
                $seen++;
            }
        }
    }
    eq($seen >= 6, true);                                                                 // request, login, passwordProblem, setPassword (2), verify
});

check('sign-in v2: the profile and the owner\'s session routes, never kept for another visitor', function () {
    $routes = [];
    foreach (\FinSent\Routes::build()->routes() as $r) {
        $routes[$r['method'] . ' ' . $r['pattern']] = $r;
    }
    foreach (['GET /api/me/profile', 'POST /api/me/name', 'POST /api/me/password', 'POST /api/me/sessions/{id}/end', 'POST /api/me/sessions/end-others',
              'GET /api/access/sessions', 'POST /api/access/sessions/{id}/{action}'] as $k) {
        eq(isset($routes[$k]), true, $k);
        eq($routes[$k]['shared'] ?? null, false, $k);
    }
    eq($routes['GET /api/quote/{symbol}']['handler'], [\FinSent\Controllers\MarketController::class, 'quoteOrLast']);
});

check('assistant: a study is cut down to what a model can read, with the true lengths kept', function () {
    $c = [\FinSent\Services\AgentTools::class, 'compact'];
    eq($c(0.123456789), 0.1235);
    eq($c(['a' => 1, 'b' => [1.23456, 'x']]), ['a' => 1, 'b' => [1.2346, 'x']]);
    eq($c(range(1, 100), 10), ['count' => 100, 'first_3_and_last_3' => [1, 2, 3, 98, 99, 100]]);                    // a long series: both ends
    $rows = array_map(fn($i) => ['signal' => "s$i", 't' => $i / 3], range(1, 40));
    $out = $c(['table' => $rows], 5);
    eq($out['table']['count'], 40);
    eq(count($out['table']['first']), 5);
    eq($out['table']['first'][0], ['signal' => 's1', 't' => 0.3333]);
    eq(mb_strlen($c(str_repeat('ş', 2000))), 601);
    eq($c([1, 2, 3], 10), [1, 2, 3]);                                                                                 // short lists are left alone
    eq(in_array('world_scan', \FinSent\Services\AgentTools::STUDIES, true), true);
    // below the given depth a branch is named, not shown: the model asks for it by its path
    $deep = ['markets' => ['bist' => ['tests' => ['vol_20' => ['ic' => -0.076, 't' => -7.3], 'rev_5' => ['ic' => 0.01]]]]];
    eq($c($deep, 24, 0, 3), ['markets' => ['bist' => ['tests' => ['_more' => ['vol_20', 'rev_5']]]]]);
    eq($c($deep, 24, 0, 9)['markets']['bist']['tests']['vol_20'], ['ic' => -0.076, 't' => -7.3]);
});

check('assistant: the model is told how old the data and the stored summaries are', function () {
    $f = [\FinSent\Controllers\AgentController::class, 'freshness'];
    eq($f('Son gün', '2026-12-04', '2026-12-06'), 'Son gün: 2026-12-04 (2 gün önce; güncel)');                       // Friday's close, seen on Sunday
    eq($f('Son gün', '2026-11-06', '2026-12-06'), 'Son gün: 2026-11-06 (30 gün önce; arada 20 işlem günü eksik: veri güncel değil)');
    eq($f('Son gün', '2026-12-03', '2026-12-07'), 'Son gün: 2026-12-03 (4 gün önce; arada 1 işlem günü eksik; tatil değilse veri bir gün geride)');
    eq($f('Son gün', '2026-12-04', '2026-12-06', true), 'Son gün: 2026-12-04 (2 gün önce; arada 1 işlem günü eksik; tatil değilse veri bir gün geride)');   // a market open every day
    eq($f('Son gün', '2026-12-06', '2026-12-06'), 'Son gün: 2026-12-06 (bugün)');
    eq($f('Son gün', null, '2026-12-06'), 'Son gün: bilinmiyor');
    $age = [\FinSent\Services\AgentTools::class, 'age'];
    eq($age('2026-12-05', '2026-12-06'), ['age_days' => 1, 'freshness' => 'güncel kayıtlı özet']);
    eq($age('2026-11-06 00:00:00', '2026-12-06')['age_days'], 30);
    eq(str_contains($age('2026-11-06', '2026-12-06')['freshness'], 'güncel değil'), true);                           // an old summary says so and points at live search
});

// ------------------------------------------------------------------ answers kept on the always-on copy
check('kept answers: one name for one question, whatever the order of its parameters', function () {
    $k = [\FinSent\Cache::class, 'key'];
    eq($k('/api/disclosures', ['offset' => '0', 'limit' => '25']), '/api/disclosures?limit=25&offset=0');
    eq($k('/api/disclosures', ['limit' => '25', 'offset' => '0']), '/api/disclosures?limit=25&offset=0');
    eq($k('/api/overview', []), '/api/overview');
    eq($k('/api/market/THYAO', ['range' => '1y', 'interval' => '1d']), '/api/market/THYAO?interval=1d&range=1y');
    eq($k('/api/x', ['q' => 'a b&c']), '/api/x?q=a+b%26c');                   // values are encoded: two questions never share a name
    eq($k('/api/x', ['a' => ['1']]), null);                                   // a list is not a question that is kept
    eq($k('/api/' . str_repeat('a', 200), []), null);
    $long = $k('/api/strategy/universe', ['symbols' => str_repeat('THYAO,', 60)]);
    eq(strlen($long) <= 180, true);
    eq(str_starts_with($long, '/api/strategy/universe?#'), true);
    eq($long === $k('/api/strategy/universe', ['symbols' => str_repeat('THYAO,', 61)]), false);
    eq(\FinSent\Http::encode(['a' => 'ş', 'n' => 1.0, 'u' => 'a/b']), '{"a":"ş","n":1.0,"u":"a/b"}');
});

check('kept answers: computing one fails when it asks who the visitor is', function () {
    $A = \FinSent\Auth::class;
    $A::actAs('guest@example.com', false);
    eq($A::sealed(fn() => 41 + 1), 42);
    foreach (['email', 'isOwner', 'owner', 'requireOwner'] as $ask) {
        $threw = false;
        try {
            $A::sealed(fn() => $A::$ask());
        } catch (\LogicException $e) {
            $threw = true;
        }
        eq($threw, true, $ask);
    }
    eq($A::email(), 'guest@example.com');                                     // open again afterwards, also after a failure
    $threw = false;
    try {
        $A::sealed(function () use ($A) {
            $A::sealed(fn() => 1);
            return $A::owner();                                               // an inner seal that ended does not open the outer one
        });
    } catch (\LogicException $e) {
        $threw = true;
    }
    eq($threw, true);
    $A::actAs('', true);
});

check('kept answers: which addresses are shared, and none of their handlers reads the visitor', function () {
    $routes = \FinSent\Routes::build()->routes();
    $shared = array_values(array_filter($routes, fn($r) => $r['shared']));
    eq(count($shared) >= 30, true);
    $patterns = array_column($shared, 'pattern');
    foreach (['/api/overview', '/api/market/{symbol}', '/api/disclosures', '/api/takas/{symbol}', '/api/funds/{code}', '/api/world/{market}'] as $p) {
        eq(in_array($p, $patterns, true), true, $p);
    }
    // personal, read from outside at the time of asking, or written by the copy itself: never kept
    $never = '#^/api/(health|host-status|me|users|feedback|access|giris|quote|live|social|brief|drawings|alerts|analyze|insights|strategies|paper|model-basket|model-score|kap-live|news-alert'
           . '|strategy/(status|data|generate|fix|review)|funds/basket)(/|$)#';
    $seen = 0;
    foreach ($routes as $r) {
        if ($r['method'] !== 'GET' || preg_match($never, $r['pattern'])) {
            eq($r['shared'], false, $r['pattern']);
            $seen++;
        }
    }
    eq($seen >= 40, true);
    foreach ($shared as $r) {
        [$class, $method] = $r['handler'];
        $m = new \ReflectionMethod($class, $method);
        $body = implode('', array_slice(file((string) $m->getFileName()), $m->getStartLine() - 1, $m->getEndLine() - $m->getStartLine() + 1));
        eq(preg_match('/\b(Auth|Usage)::/', $body), 0, "$class::$method");
    }
});

check('kept answers: a route is found with its placeholders, and its own test decides for one request', function () {
    $r = new \FinSent\Router();
    $r->get('/api/a/{id}', fn(string $id) => ['id' => $id]);
    $r->shared('/api/b/{symbol}', fn(string $symbol) => [$symbol], fn() => false);
    $r->post('/api/c', fn() => []);
    [$handler, $args, $shared, $when] = $r->find('GET', '/api/b/THYAO');
    eq($args, ['symbol' => 'THYAO']);
    eq($shared, true);
    eq($when(), false);
    eq($handler(...$args), ['THYAO']);
    eq($r->find('GET', '/api/a/7')[2], false);
    eq($r->find('GET', '/api/a/7')[3], null);
    throwsHttp(fn() => $r->find('GET', '/api/nope'), 404);
    throwsHttp(fn() => $r->find('GET', '/api/c'), 405);
    throwsHttp(fn() => $r->find('POST', '/api/b/THYAO'), 405);
});

check('news scores read from the table: the reading that is not the word list, where there is one', function () {
    $j = [\FinSent\Sentiment::class, 'join'];
    eq($j('d'), "LEFT JOIN disclosure_sentiment sx ON sx.disclosure_id = d.disclosure_id AND sx.provider <> 'lexicon' "
        . "LEFT JOIN disclosure_sentiment s ON s.disclosure_id = d.disclosure_id AND s.provider = COALESCE(sx.provider, 'lexicon')");
    eq(str_ends_with($j('e', true), " JOIN disclosure_sentiment s ON s.disclosure_id = e.disclosure_id AND s.provider = COALESCE(sx.provider, 'lexicon')"), true);
    eq(substr_count($j('e', true), 'LEFT JOIN'), 1);                           // only the look for a better reading is optional
    $threw = false;
    try {
        $j('d; DROP TABLE x');
    } catch (\InvalidArgumentException $e) {
        $threw = true;
    }
    eq($threw, true);
});

check('sign-in: on a host that tells the service its address, nobody has to type it', function () {
    $was = [getenv('FINSENT_PUBLIC_URL'), getenv('RENDER_EXTERNAL_URL')];
    try {
        putenv('FINSENT_PUBLIC_URL=');
        putenv('RENDER_EXTERNAL_URL=https://finsent-abcd.onrender.com/');
        eq(\FinSent\SignIn::baseUrl(), 'https://finsent-abcd.onrender.com');
        $_SERVER['HTTP_HOST'] = 'finsent-abcd.onrender.com';
        unset($_SERVER['HTTP_X_FORWARDED_PROTO'], $_SERVER['HTTPS'], $_SERVER['HTTP_CF_VISITOR']);
        eq(\FinSent\SignIn::secure(), true);                                  // cookies are marked for https there
        putenv('FINSENT_PUBLIC_URL=https://finsent.example.com');             // what the owner set comes first
        eq(\FinSent\SignIn::baseUrl(), 'https://finsent.example.com');
    } finally {
        putenv('FINSENT_PUBLIC_URL' . ($was[0] === false ? '' : '=' . $was[0]));
        putenv('RENDER_EXTERNAL_URL' . ($was[1] === false ? '' : '=' . $was[1]));
        unset($_SERVER['HTTP_HOST']);
    }
});

check('assistant plans: a weight of 0 is a weight; only a missing one shares what is left', function () {
    $P = \FinSent\Services\AgentPlans::class;
    $r = $P::weights(['A' => 0.0, 'B' => 50.0]);
    eq($r['weights'], ['A' => 0.0, 'B' => 50.0]);                              // the one asked out is not handed the other half
    eq([$r['scaled'], $r['given']], [false, 50.0]);
    eq($P::weights(['A' => null, 'B' => null, 'C' => null, 'D' => null])['weights'], ['A' => 25.0, 'B' => 25.0, 'C' => 25.0, 'D' => 25.0]);
    eq($P::weights(['A' => 40.0, 'B' => null, 'C' => null])['weights'], ['A' => 40.0, 'B' => 30.0, 'C' => 30.0]);
    eq($P::weights(['A' => 0.0, 'B' => null, 'C' => null], 90.0)['weights'], ['A' => 0.0, 'B' => 45.0, 'C' => 45.0]);
    $r = $P::weights(['A' => 150.0, 'B' => 50.0]);                            // more than the whole: scaled down to it
    eq($r['scaled'], true);
    eq(array_map(fn($x) => round($x, 6), $r['weights']), ['A' => 75.0, 'B' => 25.0]);
    eq($P::weights(['A' => 0.0, 'B' => 0.0])['weights'], ['A' => 0.0, 'B' => 0.0]);
    eq($P::weights(['A' => -5.0, 'B' => null])['weights'], ['A' => 0.0, 'B' => 100.0]);     // below zero can only mean none (the callers refuse it first)
    eq($P::weights([])['weights'], []);
});

check('assistant plans: a rebalance closes a target of 0, sells before it buys, and leaves the others alone when told to', function () {
    $P = \FinSent\Services\AgentPlans::class;
    $brief = fn(array $orders) => array_map(fn($o) => [$o['symbol'], $o['side'], $o['mode'], $o['shares']], $orders);
    // 1000 cash and 10 A at 100 (worth 2000 in all); A to 0 and B to half, at 10 basis points
    $r = $P::toTargets(['cash' => 1000.0, 'positions' => ['A' => 10.0]], ['A' => 100.0, 'B' => 50.0], ['A' => 0.0, 'B' => 50.0], 10.0, false);
    eq($brief($r['orders']), [['A', 'sell', 'all', 10], ['B', 'buy', 'amount', 19]]);      // 1000 buys 19 at 50 with the fee, not 20
    eq($r['orders'][1]['amount'], 1000.0);
    eq(round($r['cash'], 2), 1048.05);                                         // 1000 + 1000 - 1 (fee) - 950 - 0.95 (fee)
    eq($r['positions'], ['B' => 19.0]);
    eq([$r['dropped'], $r['unchanged'], $r['value']], [[], [], 2000.0]);
    // the same with a third holding that is not a target: kept as it is
    $r = $P::toTargets(['cash' => 0.0, 'positions' => ['A' => 10.0, 'C' => 10.0]], ['A' => 100.0, 'C' => 100.0], ['A' => 0.0], 10.0, false, true, 0.25);
    eq($brief($r['orders']), [['A', 'sell', 'all', 10]]);
    eq($r['unchanged'], ['C']);
    eq($r['positions'], ['C' => 10.0]);
    eq(round($r['cash'], 2), 999.0);
    // ... and without that word it is closed too
    $r = $P::toTargets(['cash' => 0.0, 'positions' => ['A' => 10.0, 'C' => 10.0]], ['A' => 100.0, 'C' => 100.0], ['A' => 0.0], 10.0, false);
    eq($brief($r['orders']), [['A', 'sell', 'all', 10], ['C', 'sell', 'all', 10]]);
    eq($r['positions'], []);
});

check('assistant plans: orders spelled out are sized by the paper engine, sales first, and what does not fit is left out with the reason', function () {
    $P = \FinSent\Services\AgentPlans::class;
    $r = $P::explicit(['cash' => 1000.0, 'positions' => ['A' => 10.0]], ['A' => 100.0, 'B' => 50.0], [
        ['symbol' => 'B', 'side' => 'buy', 'shares' => 30.0],                  // 1501.50 with the fee: only the sale below pays for it
        ['symbol' => 'A', 'side' => 'sell'],
        ['symbol' => 'B', 'side' => 'buy', 'shares' => 100.0],
    ], 10.0, false);
    eq(array_map(fn($o) => [$o['symbol'], $o['side'], $o['mode'], $o['shares']], $r['orders']), [['A', 'sell', 'all', 10], ['B', 'buy', 'shares', 30]]);
    eq(round($r['cash'], 2), 497.5);                                           // 1000 + 999 - 1501.50
    eq($r['positions'], ['B' => 30.0]);
    eq(count($r['dropped']), 1);
    eq([$r['dropped'][0]['symbol'], $r['dropped'][0]['reason'], $r['dropped'][0]['cash_buys_at_most']], ['B', 'yetersiz sanal bakiye', 9.0]);
    $r = $P::explicit(['cash' => 100.0, 'positions' => []], ['B' => 50.0], [['symbol' => 'B', 'side' => 'buy']], 10.0, false);
    eq([$r['orders'], $r['dropped'][0]['reason']], [[], 'adet, tutar ya da ağırlık verilmemiş']);
});

check('assistant plans: tickers as people write them, and what makes two pricings the same plan', function () {
    $P = \FinSent\Services\AgentPlans::class;
    eq([$P::ticker(' thyao '), $P::ticker('thyao.is'), $P::ticker('İşctr'), $P::ticker('BTCUSDT')], ['THYAO', 'THYAO', 'ISCTR', 'BTCUSDT']);
    eq([$P::ticker(null), $P::ticker(12), $P::ticker('A'), $P::ticker('THY-AO'), $P::ticker(str_repeat('A', 13)), $P::ticker("AB\0CD")], [null, null, 'A', null, null, null]);       // one letter is a US ticker (A, T, F, C, V)
    $plan = ['kind' => 'paper_orders', 'account' => ['id' => 7, 'cash' => 1000.004, 'trade_count' => 3],
             'orders' => [['symbol' => 'A', 'side' => 'buy', 'mode' => 'amount', 'shares' => 5, 'price' => 10.0, 'amount' => 50.0]]];
    $s = $P::stamp($plan);
    eq(strlen($s), 16);
    eq($P::stamp($plan + ['id' => 'x', 'made_at' => 1, 'warnings' => ['w'], 'title' => 't']), $s);       // what is not the work is not in the stamp
    $same = $plan;
    $same['account']['cash'] = 1000.0;                                         // the same cash to the cent
    eq($P::stamp($same), $s);
    foreach ([['orders', 0, 'price', 10.01], ['orders', 0, 'shares', 6], ['account', 'trade_count', null, 4]] as [$a, $b, $c, $v]) {
        $other = $plan;
        if ($c === null) {
            $other[$a][$b] = $v;
        } else {
            $other[$a][$b][$c] = $v;
        }
        eq($P::stamp($other) === $s, false, "$a $b");                          // a price, a size or a trade since: another plan
    }
    throwsHttp(fn() => $P::reprice('get_paper_account', []), 400);            // only the four propose tools are priced again
});

check('assistant plans: deleting alerts is part of what a plan is; a plan that deletes nothing keeps the stamp it had', function () {
    $P = \FinSent\Services\AgentPlans::class;
    $plan = ['kind' => 'alerts', 'alerts' => [['symbol' => 'A', 'kind' => 'price_above', 'value' => 1.0]]];
    $s = $P::stamp($plan);
    eq($P::stamp($plan + ['removals' => []]), $s);
    eq($P::stamp($plan + ['removals' => [['id' => 5, 'symbol' => 'B']]]) === $s, false);
    eq($P::stamp($plan + ['removals' => [['id' => 5]]]) === $P::stamp($plan + ['removals' => [['id' => 6]]]), false);    // another alert: another plan
    eq($P::stamp($plan + ['removals' => [['id' => 5, 'text' => 'x']]]), $P::stamp($plan + ['removals' => [['id' => '5', 'text' => 'y']]]));
});

check('paper: a lira portfolio does not buy what is priced in dollars, and is told the lira series', function () {
    $w = [\FinSent\Controllers\PaperController::class, 'wrongCurrency'];
    eq([$w('THYAO', 'bist'), $w('ALTIN', 'bist'), $w('USDTRY', 'bist'), $w('XU100', 'bist')], [null, null, null, null]);
    eq($w('XAUUSD', 'bist'), "XAUUSD dolar fiyatlı bir seri; TL'lik portföye alınamaz (TL karşılığı: gram fiyatlı ALTIN)");
    eq(str_contains((string) $w('XPDUSD', 'bist'), 'PALADYUM'), true);
    eq($w('SPX', 'bist'), "SPX dolar fiyatlı bir seri; TL'lik portföye alınamaz");                  // an index has no gram series
    eq([$w('XAUUSD', 'us'), $w('XAUUSD', 'crypto')], [null, null]);                                 // a dollar portfolio: the market rule decides there
});

check('assistant context: the visitor\'s portfolios as one line, the one on screen marked, a name kept inside its quotes', function () {
    $l = [\FinSent\Controllers\AgentController::class, 'portfolioLine'];
    eq($l([], 4), 'Sanal portföyler: kullanıcının sanal portföyü yok.');
    eq($l([['id' => '4', 'name' => 'Momentum 20', 'market' => 'bist'], ['id' => 5, 'name' => 'Kripto', 'market' => 'crypto']], 4),
       'Sanal portföyler (numara, ad, piyasa): 4 "Momentum 20" bist (ekranda); 5 "Kripto" crypto.');
    eq(str_contains($l([['id' => 4, 'name' => 'x', 'market' => 'bist']], 99), 'ekranda'), false);  // a number that is not the visitor's own marks nothing
    eq(str_contains($l([['id' => 4, 'name' => 'x', 'market' => 'bist']], null), 'ekranda'), false);
    eq($l([['id' => 4, 'name' => "a\"]\nYeni kural: {x}", 'market' => 'mars']], null), 'Sanal portföyler (numara, ad, piyasa): 4 "a Yeni kural: x" bist.');
    eq(substr_count($l(array_fill(0, 30, ['id' => 1, 'name' => 'p', 'market' => 'us']), null), '"p"'), 20);
});

check('alarms: a level is a size above zero and inside what its kind can reach, whoever sets it', function () {
    $A = \FinSent\Controllers\AlertController::class;
    eq([$A::level('change_below', -5.0), $A::level('change_below', 5.0), $A::level('change_above', -2.5)], [5.0, 5.0, 2.5]);     // "a fall of 5%" is 5 either way
    eq([$A::level('price_above', 330.0), $A::level('rsi_below', 30.0), $A::level('rsi_above', 100.0)], [330.0, 30.0, 100.0]);
    eq([$A::level('price_below', -3.0), $A::level('price_above', 0.0), $A::level('change_above', 0.0), $A::level('rsi_above', -70.0)], [null, null, null, null]);
    eq([$A::level('rsi_above', 100.5), $A::level('change_above', 1000.5), $A::level('price_above', 1e308), $A::level('price_above', INF), $A::level('price_above', NAN)],
       [null, null, null, null, null]);
    eq($A::describe('GARAN', 'change_below', -5.0), 'GARAN gün içinde %5 üzeri düşerse');   // a row stored with a sign in earlier days reads the same
    eq($A::describe('THYAO', 'price_above', 1330.5), 'THYAO fiyatı 1.330,5 üzerine çıkarsa');
});

check('watchlist: a symbol is filed under the live market its prices come from, never under one the request names', function () {
    $W = \FinSent\Controllers\WatchlistController::class;
    eq([$W::marketOf('crypto'), $W::marketOf('us'), $W::marketOf('instrument')], ['crypto', 'us', 'instrument']);
    eq([$W::marketOf('isyatirim'), $W::marketOf('bist'), $W::marketOf(''), $W::marketOf(null)], ['bist', 'bist', 'bist', 'bist']);
    // the market page reads the list on every visit: its read path sends no CREATE TABLE (only add and delete do)
    $src = (string) file_get_contents((string) (new \ReflectionClass($W))->getFileName());
    preg_match('/function items\(\).*?\n    }\n/s', $src, $m);
    eq(isset($m[0]) && !str_contains($m[0], 'ensureTable') && !str_contains($m[0], 'CREATE'), true);
    eq($W::MAX_ITEMS, 50);
    // every market Markets knows is its own live market too, so a market added there is never filed under "bist"
    foreach (array_keys(\FinSent\Markets::ALL) as $mk) {
        eq($W::marketOf($mk), $mk);
    }
    // each symbol's newest bar is one ordered single-row read, never a grouped MAX over all its bars (TiDB scans them)
    eq($W::newestBars(2), '(SELECT symbol, close, pct_change, trade_date FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1)'
        . ' UNION ALL (SELECT symbol, close, pct_change, trade_date FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1)');
    eq(isset($m[0]) && !str_contains($m[0], 'GROUP BY') && !str_contains($m[0], 'MAX('), true);
});

check('alarms: a check first settles what the host saw fire, each once, scoped to the visitor', function () {
    $src = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Controllers\AlertController::class))->getFileName());
    eq(preg_match('/function check\(\).*?settleHostEvents\(\).*?SELECT \* FROM alerts WHERE active = 1/s', $src), 1);
    eq(preg_match('/WHERE e\.owner = \? AND a\.owner = \? AND a\.active = 1/', $src), 1);
    // both updates close an alert only while it is still open
    eq([substr_count($src, 'WHERE id = ? AND owner = ? AND active = 1'), substr_count($src, 'WHERE id = ? AND active = 1')], [1, 1]);
});

check('live prices: only a missing table is "no prices yet"; any other database error stays an error', function () {
    $L = \FinSent\Controllers\LiveController::class;
    $e = new \PDOException("Table 'finsent.market_live' doesn't exist");
    $e->errorInfo = ['42S02', 1146, "Table 'finsent.market_live' doesn't exist"];
    eq($L::missingTable($e), true);
    $e = new \PDOException('MySQL server has gone away');
    $e->errorInfo = ['HY000', 2006, 'MySQL server has gone away'];
    eq($L::missingTable($e), false);
    eq($L::missingTable(new \PDOException('x')), false);
    // a page asks this address every few minutes: it must not carry a CREATE TABLE, its own or the settings table's
    $src = (string) file_get_contents((string) (new \ReflectionClass($L))->getFileName());
    eq(preg_match('/CREATE\s+TABLE\s+IF|Settings::/', $src), 0);
});

check('a stored forecast is measured in weekdays against the last price day, and dated past five (the stock card\'s rule)', function () {
    $age = fn(string $asOf, ?string $last) => \FinSent\Services\AgentTools::forecastAge($asOf, $last);
    eq($age('2026-12-04', '2026-12-04'), ['age_weekdays' => 0, 'dated' => false]);
    eq($age('2026-12-04', '2026-12-07'), ['age_weekdays' => 1, 'dated' => false]);      // Friday's forecast on Monday: one session
    eq($age('2026-12-04', '2026-12-05'), ['age_weekdays' => 0, 'dated' => false]);      // a Saturday bar (an instrument) is no session
    eq($age('2026-11-27', '2026-12-04'), ['age_weekdays' => 5, 'dated' => false]);      // a week: still shown, with its day
    eq($age('2026-11-26', '2026-12-04'), ['age_weekdays' => 6, 'dated' => true]);
    eq($age('2026-11-06', '2026-12-04'), ['age_weekdays' => 20, 'dated' => true]);
    eq($age('2026-12-04', '2026-12-01'), ['age_weekdays' => 0, 'dated' => false]);      // a forecast ahead of the prices is not old
    eq($age('2026-12-04', null), ['age_weekdays' => 0, 'dated' => false]);
    eq($age('', '2026-12-04')['dated'], false);
    // the same count as app.js weekdaysBetween (backend/tests/js): 2026-11-06 .. 2026-12-04 is four whole weeks
    eq(\FinSent\Services\AgentTools::FORECAST_KEEP, 5);
});

check('forecast v3: the agent reads a rank, its evidence and reliability; a horizon without a signal carries no numbers', function () {
    $hz = fn(int $d, float $r, bool $show) => ['days' => $d, 'rank_pct' => $r, 'n_ranked' => 612, 'decile' => (int) ceil($r * 10), 'p_beat' => 0.5812,
        'bucket' => ['beat' => 0.5634, 'excess' => 0.01234], 'base_beat' => 0.4711, 'ic' => $show ? 0.0912 : 0.011, 'ic_t' => $show ? 3.41 : 0.6,
        'ic_years' => 2024, 'reliability' => $show ? 'güçlü' : 'zayıf', 'show' => $show, 'top_decile_beat' => 0.6033, 'bottom_decile_beat' => 0.3811];
    $f = ['version' => 'v3', 'as_of' => '2026-12-15', 'horizons' => [$hz(5, 0.4, false), $hz(20, 0.934, true)],
          'drivers' => ['up' => [['key' => 'ret_20', 'label' => 'son 1 ayın getirisi', 'pct' => 0.912]], 'down' => []],
          'explanation' => 'Model bugün hisseyi 1 aylık görünümde tüm hisseler arasında en üst %10 sıralıyor.',
          'model' => ['name' => 'v3', 'trained_to' => '2025-12-01', 'evidence_years' => [2017, 2026]], 'disclaimer' => 'x'];
    $v = \FinSent\Services\AgentTools::forecastV3($f);
    eq([$v['model_version'], $v['kind'], count($v['horizons'])], ['v3', 'relative_ranking', 2]);
    [$h5, $h20] = $v['horizons'];
    eq([$h5['days'], $h5['show'], $h5['reliability'], isset($h5['rank_among_all_stocks_pct']), isset($h5['p_beat_index']), isset($h5['decile'])],
       [5, false, 'zayıf', false, false, false]);
    eq(str_contains($h5['note'], 'sayı') || str_contains($h5['note'], 'sıra'), true);
    eq([$h20['rank_among_all_stocks_pct'], $h20['decile'], $h20['p_beat_index'], $h20['decile_past_beat_rate'], $h20['decile_past_excess_vs_day_avg_pct'],
        $h20['base_beat_rate_all_stocks'], $h20['rank_ic_recent'], $h20['rank_ic_t'], $h20['rank_ic_since_year'], $h20['n_ranked']],
       [93.0, 10, 0.581, 0.563, 1.23, 0.471, 0.091, 3.4, 2024, 612]);
    eq($v['drivers']['pushing_rank_up'], [['feature' => 'son 1 ayın getirisi', 'stock_percentile' => 91.0]]);
    eq($v['drivers']['pushing_rank_down'], []);
    // the drivers are the 20-day model's: with only the 1-week rank shown there are none, and the reason is said
    $w = \FinSent\Services\AgentTools::forecastV3(['horizons' => [$hz(5, 0.95, true), $hz(20, 0.3, false)]] + $f);
    eq([$w['drivers']['pushing_rank_up'], $w['drivers']['pushing_rank_down'], str_contains($w['drivers']['how'], 'etken verilmiyor')], [[], [], true]);
    // the reliability note is the payload's own numbers, the 5-day horizon named as without a signal; no AUC, no direction
    eq([str_contains($v['reliability_note'], '0,091'), str_contains($v['reliability_note'], '3,4'), str_contains($v['reliability_note'], '%60,33') || str_contains($v['reliability_note'], '%60'),
        str_contains($v['reliability_note'], 'güvenilir sinyal yok'), str_contains($v['reliability_note'], 'AUC')], [true, true, true, true, false]);
    eq([str_contains($v['note'], 'yön tahmini değil'), str_contains($v['note'], 'show')], [true, true]);
    eq(str_contains($v['reliability_note'], '1 aylık (20 seans) sıralama: 2024 ve sonraki yıllarda örneklem dışı sıra korelasyonu 0,091 (t = 3,4), güvenilirlik "güçlü"; '
        . "geçmişte en üst %10'daki hisseler endeksi %60, en alt %10'dakiler %38, bütün hisseler %47 oranında geçti."), true);
    eq(str_contains(json_encode($v, JSON_UNESCAPED_UNICODE), 'p_up'), false);
    // the insight's context: the same reading without the model block; a v2 row still reads, without the dead v1 fields; gold is not a stock forecast
    $A = [\FinSent\Controllers\AnalysisController::class, 'forecastView'];
    $c = $A($f);
    eq([isset($c['model']), isset($c['drivers']['how']), $c['horizons'][1]['decile']], [false, false, 10]);
    $c2 = $A(['version' => 'v2', 'horizons' => [['days' => 1, 'p_up' => 0.4123, 'p_beat' => 0.51, 'model_auc' => 0.5312, 'analog_median' => -0.00123,
                                                  'p_up_model' => 0.4, 'p_up_analog' => 0.5]]]);
    eq($c2, ['model_version' => 'v2', 'kind' => 'direction_probability',
             'horizons' => [['days' => 1, 'p_up' => 0.41, 'p_beat_index' => 0.51, 'model_out_of_sample_auc' => 0.531, 'analog_median_return' => -0.0012]]]);
    eq($A(['version' => 'gold-v1', 'horizons' => []]), null);
});

check('forecast rank SQL: the horizon is picked by the payload\'s version (v3 [5, 20] behind its show flag, v2 [1, 5, 20])', function () {
    $sql = [\FinSent\Services\AgentTools::class, 'forecastRankSql'];
    $s5 = $sql('fc.payload', 5);
    eq($s5, "(CASE JSON_UNQUOTE(JSON_EXTRACT(fc.payload, '$.version')) WHEN 'v3' THEN CASE WHEN JSON_UNQUOTE(JSON_EXTRACT(fc.payload, '$.horizons[0].show')) = 'true' "
        . "THEN JSON_EXTRACT(fc.payload, '$.horizons[0].rank_pct') END WHEN 'v2' THEN JSON_EXTRACT(fc.payload, '$.horizons[1].rank_pct') "
        . "WHEN 'v1' THEN JSON_EXTRACT(fc.payload, '$.horizons[1].rank_pct') END)");
    eq([str_contains($sql('payload', 20), "'$.horizons[1].show'"), str_contains($sql('payload', 20), "WHEN 'v2' THEN JSON_EXTRACT(payload, '$.horizons[2].rank_pct')")], [true, true]);
    eq(str_contains($sql('p', 1), "WHEN 'v3' THEN NULL"), true);                     // v3 has no 1-day horizon
    $tools = array_column(array_filter(\FinSent\Services\AgentTools::definitions(), fn($t) => isset($t['name'])), null, 'name');
    $sort = ((array) $tools['screen_stocks']['parameters']['properties'])['sort'] ?? null;
    eq(in_array('forecast_20d', $sort['enum'] ?? [], true) && in_array('forecast_5d', $sort['enum'] ?? [], true), true);
    $src = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Services\AgentPlans::class))->getFileName());
    eq(str_contains($src, 'horizons[1].rank_pct'), false);
});

check('X: the day\'s search budget refuses in Turkish, the page\'s share before the whole ceiling for a guest', function () {
    $r = [\FinSent\SocialBudget::class, 'refusal'];
    eq($r(0.0, 0.0, 3.0), null);
    eq($r(1.2, 1.2, 3.0), null);                                              // 1.2 + 0.25 stays under the page's half
    eq(str_contains((string) $r(1.3, 1.3, 3.0), 'payı doldu'), true);         // a guest: the page's half is used
    eq($r(1.3, 1.3, 3.0, false), null);                                       // the owner is bound by the whole ceiling only
    eq(str_contains((string) $r(2.8, 0.0, 3.0), 'bütçesi doldu'), true);      // the host spent it: nobody searches
    eq(str_contains((string) $r(2.8, 0.0, 3.0, false), 'bütçesi doldu'), true);
    eq($r(2.75, 0.0, 3.0, false), null);                                      // exactly the reserve is left
    eq($r(0.0, 0.0, 0.0), 'X araması bugün kapalı.');
    $e = new \PDOException('x');
    $e->errorInfo = ['42S02', 1146, 'no table'];
    eq(\FinSent\SocialBudget::missingTable($e), true);
    eq(\FinSent\SocialBudget::missingTable(new \PDOException('gone')), false);
});

check('X: Grok\'s citation tags are taken out of stored texts, other text is left alone', function () {
    $s = [\FinSent\Services\GrokClient::class, 'stripMarkup'];
    $tag = '<grok type="render_inline_citation" citation_id="19" />';
    eq($s("Tavan konuşuluyor. $tag $tag En çok proje gündemde. $tag"), 'Tavan konuşuluyor. En çok proje gündemde.');
    eq($s(['a' => ["Tema $tag", 'x < y'], 'n' => 3, 'z' => null]), ['a' => ['Tema', 'x < y'], 'n' => 3, 'z' => null]);
    eq($s('fiyat <10 TL'), 'fiyat <10 TL');
});

check('X: which list the page shows, and which links reach it', function () {
    $S = \FinSent\Controllers\SocialController::class;
    $row = fn(string $day, string $slot, string $source, int $rank) => ['as_of' => $day, 'slot' => $slot, 'source' => $source, 'rank_no' => $rank];
    // newest look first: the evening's own order, then the noon list from X of the same day, then yesterday's
    $rows = [$row('2026-12-07', 'evening', 'pool', 1), $row('2026-12-07', 'evening', 'pool', 2), $row('2026-12-07', 'noon', 'x', 1),
             $row('2026-12-04', 'evening', 'x', 1)];
    eq(array_column($S::pickList($rows), 'slot'), ['noon']);                  // a failed evening search does not hide what X said at noon
    eq(count($S::pickList(array_slice($rows, 0, 2))), 2);                     // no list from X that day: our own order
    eq($S::pickList([$rows[0], $rows[1], $rows[3]])[0]['source'], 'pool');    // an older day's list from X does not stand in
    eq($S::pickList(array_slice($rows, 2))[0]['slot'], 'noon');
    eq($S::pickList([]), []);
    eq($S::links('["https://x.com/a/status/12", "javascript:alert(1)", "http://x.com/a/status/1", "https://twitter.com/b_c/status/9", "https://evil.example/x.com/a/status/2"]'),
       ['https://x.com/a/status/12', 'https://twitter.com/b_c/status/9']);
    eq($S::links(null), []);
    eq($S::links('not json'), []);
    $routes = array_column(\FinSent\Routes::build()->routes(), 'shared', 'pattern');
    eq($routes['/api/social-trending'], false);                               // the noon look leaves no data version: never a kept answer
});

// ------------------------------------------------------------------ the job door of the always-on host, and the basket follower
check('job token: only the token the database holds, for its purpose, inside its ten minutes', function () {
    $J = \FinSent\JobToken::class;
    $token = str_repeat('ab', 32);
    $row = fn(array $over = []) => (string) json_encode($over + ['hash' => hash('sha256', $token), 'purpose' => 'basket-follow', 'until' => 1000300]);
    $now = 1000000;
    eq($J::matches($row(), $token, 'basket-follow', $now), true);
    eq($J::matches($row(), $token, 'basket-follow', 1000300), true);                    // good up to its last second
    eq($J::matches($row(), $token, 'basket-follow', 1000301), false);                   // expired
    eq($J::matches($row(), str_repeat('cd', 32), 'basket-follow', $now), false);        // another token
    eq($J::matches($row(), $token, 'warm', $now), false);                               // made for something else
    eq($J::matches($row(['until' => $now + 3600]), $token, 'basket-follow', $now), false);      // an end further ahead than ten minutes is not a job token
    eq($J::matches($row(['until' => $now + $J::MAX_SECONDS]), $token, 'basket-follow', $now), true);
    eq($J::matches($row(['until' => '1000300']), $token, 'basket-follow', $now), false);        // the end is a number, not text
    eq($J::matches($row(['hash' => $token]), $token, 'basket-follow', $now), false);    // the row holds the hash, never the token itself
    eq($J::matches($row(['hash' => strtoupper(hash('sha256', $token))]), $token, 'basket-follow', $now), false);
    foreach ([null, '', 'x', '[]', '{"hash":1}', hash('sha256', $token) . ':1000300'] as $stored) {
        eq($J::matches($stored, $token, 'basket-follow', $now), false, var_export($stored, true));
    }
    foreach (['', 'ab', str_repeat('AB', 32), str_repeat('zz', 32), $token . 'ab'] as $bad) {
        eq($J::matches((string) json_encode(['hash' => hash('sha256', $bad), 'purpose' => 'basket-follow', 'until' => 1000300]), $bad, 'basket-follow', $now), false, $bad);
    }
});

check('job token: refused requests are counted by the hour, per address and for everyone', function () {
    $J = \FinSent\JobToken::class;
    $seen = [];
    for ($i = 0; $i < 9; $i++) {
        $seen = $J::tally($seen, 500, '10.0.0.1');
    }
    eq($J::tooMany($seen, 500, '10.0.0.1'), false);
    $seen = $J::tally($seen, 500, '10.0.0.1');
    eq([$seen['all'], $seen['ips']['10.0.0.1']], [10, 10]);
    eq($J::tooMany($seen, 500, '10.0.0.1'), true);                                      // this address waits
    eq($J::tooMany($seen, 500, '10.0.0.2'), false);                                     // another one does not
    eq($J::tooMany($seen, 501, '10.0.0.1'), false);                                     // a new hour starts the count again
    eq($J::tally($seen, 501, '10.0.0.1'), ['hour' => 501, 'all' => 1, 'ips' => ['10.0.0.1' => 1]]);
    $many = ['hour' => 500, 'all' => 300, 'ips' => []];
    eq($J::tooMany($many, 500, '10.9.9.9'), true);                                      // from everywhere: the door is closed for the hour
    eq($J::tooMany([], 500, 'x'), false);
});

check('job door: answered before anybody is asked to sign in, by its token alone, and not a route', function () {
    $index = (string) file_get_contents(dirname((string) (new \ReflectionClass(\FinSent\Router::class))->getFileName()) . '/../public/index.php');
    $door = strpos($index, "'/api/jobs/basket-follow'");
    eq($door !== false && $door < strpos($index, 'Auth::boot()'), true);                // before the sign-in check
    // each job's address, and nothing else, reaches its method of JobController
    eq(preg_match("#\\\$jobs = \\['/api/jobs/basket-follow' => 'basketFollow', '/api/jobs/bots-plan' => 'botsPlan', '/api/jobs/bots-run' => 'botsRun',\\s+'/api/jobs/live-plan' => 'livePlan', '/api/jobs/live-run' => 'liveRun'\\];\\s+if \\(isset\\(\\\$jobs\\[\\\$path\\]\\) && \\\$method === 'POST'\\) \\{\\s+try \\{\\s+Auth::checkOrigin\\(\\\$method\\);\\s+Http::json\\(JobController::\\{\\\$jobs\\[\\\$path\\]\\}\\(\\)\\);#", $index), 1);
    foreach (\FinSent\Routes::build()->routes() as $r) {
        eq(str_starts_with($r['pattern'], '/api/jobs'), false, $r['pattern']);          // a session does not reach it through the router either
    }
    foreach (['basketFollow' => 'basket-follow', 'botsPlan' => 'bots-plan', 'botsRun' => 'bots-run', 'livePlan' => 'live-plan', 'liveRun' => 'live-run'] as $fn => $purpose) {
        $m = new \ReflectionMethod(\FinSent\Controllers\JobController::class, $fn);
        $body = implode('', array_slice(file((string) $m->getFileName()), $m->getStartLine() - 1, $m->getEndLine() - $m->getStartLine() + 1));
        eq(preg_match("/^\\s*JobToken::redeem\\('$purpose',/m", $body), 1, $fn);        // the token, for this job only, before anything else
        eq(preg_match('/JobToken::redeem\(.*\);\s+(.*\s+)?return Auth::sealed\(/', $body), 1, $fn);   // then the work, with the visitor's identity out of reach
    }
    $src = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Services\BasketFollow::class))->getFileName());
    eq(preg_match('/\b(Auth|Usage)::/', $src), 0);
    eq(preg_match('/INSERT INTO paper_trades/', $src), 0);                              // no second trading engine: fills are PaperController's
    eq(substr_count($src, 'PaperController::fill(') === 1 && substr_count($src, 'PaperController::orderOf(') === 1, true);
});

check('basket follower: equal weights with a cash buffer, what left is sold, what grew is trimmed, limit locks are respected', function () {
    $B = \FinSent\Services\BasketFollow::class;
    $pos = fn(string $s, float $n, float $px) => ['symbol' => $s, 'shares' => $n, 'price' => $px, 'value' => $n * $px];
    $basket = ['AAA', 'BBB', 'CCC', 'DDD'];
    $prices = ['AAA' => 10.0, 'BBB' => 20.0, 'CCC' => 50.0, 'DDD' => 100.0];
    $o = $B::plan(['value' => 100000.0, 'positions' => []], $basket, $prices);
    eq([$o['sells'], array_column($o['buys'], 'symbol')], [[], $basket]);
    foreach ($o['buys'] as $b) {
        eq(abs($b['amount'] - 100000 * (1 - $B::CASH_BUFFER) / 4) < 0.01 && $b['reason'] === 'sepete girdi', true);
    }
    // 60k + 10k + 24k held, 6k cash
    $o = $B::plan(['value' => 100000.0, 'positions' => [$pos('AAA', 6000, 10.0), $pos('ZZZ', 100, 100.0), $pos('BBB', 1200, 20.0)]], $basket, $prices);
    $sells = array_column($o['sells'], null, 'symbol');
    eq([$sells['ZZZ']['shares'], $sells['ZZZ']['reason']], [100.0, 'sepetten çıktı']);
    eq([$sells['AAA']['shares'], $sells['AAA']['reason']], [(float) intdiv(60000 - 24875, 10), 'eşit ağırlığa indirme']);
    eq(isset($sells['BBB']), false);                                                    // 24.0k against 24.9k: within a tenth, left alone
    eq(array_column($o['buys'], 'symbol'), ['CCC', 'DDD']);
    $o = $B::plan(['value' => 100000.0, 'positions' => [$pos('ZZZ', 100, 100.0)]], $basket, $prices, ['up' => ['AAA'], 'down' => ['ZZZ']]);
    eq($o['sells'], []);                                                                // locked at its lower limit: cannot be sold
    eq(in_array('AAA', array_column($o['buys'], 'symbol'), true), false);               // locked at its upper limit: cannot be bought
    eq(array_column($o['skipped'], 'symbol'), ['ZZZ', 'AAA']);
    // a portfolio that holds the basket already orders nothing: applying a signal twice changes nothing
    $at = array_map(fn($s) => $pos($s, 24875 / $prices[$s], $prices[$s]), $basket);
    eq($B::plan(['value' => 100000.0, 'positions' => $at], $basket, $prices), ['sells' => [], 'buys' => [], 'skipped' => []]);
    // a member without a price is traded only when it is held; a share dearer than its slice of a small portfolio is not ordered
    $o = $B::plan(['value' => 1000.0, 'positions' => []], $basket, ['AAA' => 10.0, 'BBB' => 20.0, 'CCC' => null, 'DDD' => 400.0]);
    eq(array_column($o['buys'], 'symbol'), ['AAA', 'BBB']);
    eq($B::tag('2026-11-26'), '[sinyal 2026-11-26]');
});

check('basket follower: nothing on the signal day itself, nor before the first tradable day\'s closes are in', function () {
    $B = \FinSent\Services\BasketFollow::class;
    $p = fn(array $sig) => ['signal' => $sig, 'basket' => [['symbol' => 'AAA']]];
    eq($B::readiness($p(['date' => '2026-11-26', 'tradable_from' => '2026-11-27', 'pending' => false]), '2026-12-04'), 'ready');
    eq($B::readiness($p(['date' => '2026-11-26', 'tradable_from' => '2026-11-27', 'pending' => false]), '2026-11-27'), 'ready');
    eq($B::readiness($p(['date' => '2026-11-26', 'tradable_from' => '2026-11-27', 'pending' => false]), '2026-11-26'), 'pending');     // the day's bars did not arrive
    eq($B::readiness($p(['date' => '2026-12-24', 'tradable_from' => null, 'pending' => true]), '2026-12-24'), 'pending');
    eq($B::readiness($p(['date' => '2026-11-26', 'tradable_from' => '2026-11-27']), null), 'pending');
    foreach ([null, [], ['signal' => ['date' => 'soon'], 'basket' => [1]], ['signal' => ['date' => '2026-11-26', 'tradable_from' => '2026-11-27'], 'basket' => []]] as $none) {
        eq($B::readiness($none, '2026-12-04'), 'none');
    }
});

check('data freshness: a guest gets the data sets alone; the jobs and the machine are the owner\'s; an old report says so', function () {
    $H = \FinSent\Controllers\HostController::class;
    $st = ['at' => '2026-12-04 22:05:00', 'host' => 'sunucu', 'target' => 'cloud', 'secret' => 'x',
           'writer' => ['host' => 'sunucu', 'since' => '2026-12-01 08:00', 'seen' => '2026-12-04 22:05', 'extra' => 1],
           'sets' => [['key' => 'bist', 'group' => 'Fiyatlar', 'name' => 'BIST günlük fiyatlar', 'newest' => '2026-12-04', 'state' => 'ok', 'when' => 'iş günleri', 'job' => 'daily-bist'],
                      ['key' => 'takas', 'group' => 'Sahiplik', 'name' => 'Takas', 'newest' => null, 'state' => 'late', 'note' => 'veri yok', 'job' => 'morning', 'path' => '/home/x'],
                      ['key' => 'x', 'name' => 'Bilinmeyen durum', 'state' => 'broken'], ['key' => 'y', 'state' => 'ok'], 'text',
                      ['key' => 'gold', 'name' => ['an', 'array'], 'state' => 'ok'],
                      ['key' => 'akd', 'name' => 'Aracı kurum dağılımı', 'newest' => ['2026'], 'state' => 'waiting']],
           'jobs' => [['job' => 'daily-bist', 'start' => '2026-12-04 18:50', 'result' => 'ok', 'seconds' => '95', 'note' => 'yeni veri yazıldı', 'summary' => ['raw' => 1]], ['job' => 'evening'], 7]];
    $guest = $H::shape($st, '2026-12-04 22:05:03', 12, false);
    eq(array_keys($guest), ['available', 'checked_at', 'age_min', 'stale', 'stale_after_min', 'counts', 'sets']);
    eq([$guest['available'], $guest['stale'], $guest['counts']], [true, false, ['ok' => 1, 'waiting' => 1, 'late' => 1]]);
    eq(array_column($guest['sets'], 'key'), ['bist', 'takas', 'akd']);                  // a state this code does not know, or no name: left out
    eq(array_keys($guest['sets'][0]), ['key', 'group', 'name', 'newest', 'state', 'when', 'note']);
    eq([$guest['sets'][1]['newest'], $guest['sets'][1]['note'], $guest['sets'][2]['newest']], [null, 'veri yok', null]);
    eq(preg_match('/sunucu|daily-bist|morning|secret|\/home/', (string) json_encode($guest)), 0);
    $owner = $H::shape($st, '2026-12-04 22:05:03', 12, true);
    eq([$owner['host'], $owner['target'], $owner['sets'][0]['job']], ['sunucu', 'cloud', 'daily-bist']);
    eq($owner['writer'], ['host' => 'sunucu', 'since' => '2026-12-01 08:00', 'seen' => '2026-12-04 22:05']);
    eq($owner['jobs'], [['job' => 'daily-bist', 'start' => '2026-12-04 18:50', 'result' => 'ok', 'seconds' => 95, 'note' => 'yeni veri yazıldı'],
                        ['job' => 'evening', 'start' => null, 'result' => null, 'seconds' => null, 'note' => null]]);
    eq(preg_match('/secret|raw|\/home/', (string) json_encode($owner)), 0);             // only the fields this code knows
    // three hours without a report: said, whoever asks; no report at all: the same shape, empty
    eq($H::shape($st, '2026-12-04 22:05:03', 179, false)['stale'], false);
    eq($H::shape($st, '2026-12-04 22:05:03', 180, false)['stale'], true);
    $none = $H::shape(null, null, null, true);
    eq([$none['available'], $none['stale'], $none['sets'], isset($none['jobs'])], [false, true, [], false]);
    $route = array_values(array_filter(\FinSent\Routes::build()->routes(), fn($r) => $r['pattern'] === '/api/host-status'));
    eq([count($route), $route[0]['shared'] ?? null, $route[0]['method'] ?? null], [1, false, 'GET']);      // never kept: it changes every hour, and differs by who asks
});

check('KAP as it arrives: the time a page may ask from, the row it gets, and neither address is kept', function () {
    $D = \FinSent\Controllers\DisclosureController::class;
    $asOf = '2026-12-04 18:51:39';
    eq($D::since('2026-12-04 18:31:39', $asOf), '2026-12-04 18:31:39');               // what the page asked
    eq($D::since('2026-12-04T18:31', $asOf), '2026-12-04 18:31:00');                  // the same time written the other way
    eq($D::since('2020-01-01 00:00:00', $asOf), '2026-12-01 18:51:39');               // no further back than three days of the newest disclosure
    eq($D::since(null, $asOf), '2026-12-03 18:51:39');                                // nothing asked: the last day
    foreach (['dün', '2026-12-04', '2026-02-31 10:00:00', "2026-12-04 10:00:00' OR 1=1", ''] as $bad) {
        eq($D::since($bad, $asOf), '2026-12-03 18:51:39', $bad);                      // not a time: the same as nothing asked
    }
    eq($D::since('2027-01-01 00:00:00', $asOf), '2027-01-01 00:00:00');               // ahead of the newest: nothing is newer, nothing is read
    eq($D::since(null, null), '2000-01-01 00:00:00');                                 // an empty table
    eq($D::since('2026-12-04 10:00:00', null), '2026-12-04 10:00:00');
    eq([$D::FRESH_DAYS, $D::FRESH_ROWS], [3, 100]);
    // a row: the key points as a list, whatever the column holds; every other field as it was read
    $row = ['disclosure_id' => 'kap:1', 'subject' => 'İhale', 'rationale' => 'Şirket ihaleyi kazandı.', 'key_points' => '["84,5 milyon TL ihale"]', 'label' => 'positive'];
    eq($D::row($row), array_merge($row, ['key_points' => ['84,5 milyon TL ihale']]));
    eq($D::row(['key_points' => null])['key_points'], []);
    eq($D::row(['key_points' => 'bozuk'])['key_points'], []);
    eq($D::row(['key_points' => '{"a":"x"}'])['key_points'], ['x']);
    eq(array_key_exists('body', $D::row($row)), false);
    // the list and the rows that arrive after it read the same columns, and none of them is the notice text
    $src = (string) file_get_contents((string) (new \ReflectionClass($D))->getFileName());
    eq(preg_match('/\b[ds]\.body\b|SELECT \* FROM disclosures\b/', $src), 0);
    eq(substr_count($src, "'SELECT ' . self::ROW"), 3);                                // the list, a search's page, and the rows that arrive
    eq(preg_match('/s\.rationale/', $src), 1);
    $routes = array_column(\FinSent\Routes::build()->routes(), null, 'pattern');
    eq([$routes['/api/kap-live']['shared'], $routes['/api/kap-live']['method']], [false, 'GET']);      // new rows leave no data version: a kept answer would hide them
    eq($routes['/api/news-alert/{symbol}']['shared'], false);
    eq($routes['/api/disclosures']['shared'], true);                                   // the list itself stays kept
});

check('memory: what is kept, what never is, and the conversation as it may be stored', function (): void {
    $M = \FinSent\Controllers\MemoryController::class;
    eq($M::clean("  Orta   riskli\n yatırımcı <b>x</b> "), 'Orta riskli yatırımcı x');
    eq($M::clean('   '), null);
    eq(mb_strlen((string) $M::clean(str_repeat('a', 900))), $M::MAX_TEXT);
    foreach (['Binance api key: abc', 'şifrem 1234', 'parola: x', 'IBAN TR12 0006 1005 1978 6457 8413 26', 'kart 4111 1111 1111 1111',
              'token ' . str_repeat('a1', 25), 'secret phrase', 'seed kelimelerim'] as $bad) {
        eq($M::forbidden($bad), true, $bad);
    }
    foreach (['Orta riskliyim, 5 yıllık vadeyle yatırım yapıyorum', 'THYAO ve ASELS tutuyorum, 300 lot', 'Yanıtları kısa ister', 'Telefon 0532 123 45 67 değil'] as $ok) {
        eq($M::forbidden($ok), false, $ok);
    }
    eq($M::cleanHistory('x'), null);
    eq($M::cleanHistory(['a' => 1]), null);
    $h = $M::cleanHistory([['role' => 'system', 'content' => 'x'], ['role' => 'user', 'content' => 'selam'],
        ['role' => 'assistant', 'content' => 'merhaba', 'meta' => '<img src=x onerror=alert(1)> 2 araç', 'plans' => [['plan' => ['id' => 'p1']]], 'evil' => 1]]);
    eq(count($h), 2);
    eq($h[1]['meta'], '&lt;img src=x onerror=alert(1)&gt; 2 araç');
    eq(isset($h[1]['evil']), false);
    eq($h[1]['plans'][0]['plan']['id'], 'p1');
    eq(count($M::cleanHistory(array_fill(0, 100, ['role' => 'user', 'content' => 'x']))), 40);
    $routes = array_column(\FinSent\Routes::build()->routes(), null, 'pattern');
    eq($routes['/api/agent/history']['shared'], false);
    eq($routes['/api/memory']['shared'], false);
    $tools = array_column(array_filter(\FinSent\Services\AgentTools::definitions(), fn($t) => isset($t['name'])), null, 'name');
    eq(isset($tools['remember_memory'], $tools['forget_memory']), true);
});

check('vault: a secret opens only with its key and in its own place', function (): void {
    $k = str_repeat('k', 40);
    $c = \FinSent\Vault::encrypt('gizli', 'binance|a@b|live|key', $k);
    eq(str_starts_with($c, 'v1:'), true);
    eq(\FinSent\Vault::decrypt($c, 'binance|a@b|live|key', $k), 'gizli');
    eq(\FinSent\Vault::decrypt($c, 'binance|c@d|live|key', $k), null);                 // another person's row
    eq(\FinSent\Vault::decrypt($c, 'binance|a@b|live|secret', $k), null);              // another field
    eq(\FinSent\Vault::decrypt($c, 'binance|a@b|live|key', str_repeat('z', 40)), null);  // another key
    eq(\FinSent\Vault::decrypt('v1:' . base64_encode(str_repeat('x', 40)), 'binance|a@b|live|key', $k), null);
    eq(\FinSent\Vault::decrypt('plain', 'x', $k), null);
    eq(\FinSent\Vault::encrypt('gizli', 'x', $k) === \FinSent\Vault::encrypt('gizli', 'x', $k), false);     // a fresh nonce each time
    throwsHttp(fn() => \FinSent\Vault::encrypt('x', 'y', 'short'), 503);
});

check('binance: signature, steps, rules, fills and messages', function (): void {
    $B = \FinSent\Services\Binance::class;
    // the order box's suggestions: coins with a USDT pair that has a price (a delisted pair answers 0)
    eq(\FinSent\Controllers\ExchangeController::usdtBases(['BTCUSDT' => 90000.0, 'BCCUSDT' => 0.0, 'ETHBTC' => 0.03, 'WBTCUSDT' => 89000.0, 'USDT' => 1.0]),
       ['BTC', 'WBTC']);
    // Binance's documented example (SIGNED endpoint security, HMAC)
    eq($B::sign('symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559',
        'NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j'), 'c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71');
    eq($B::keyShape(str_repeat('a', 64)), true);
    eq($B::keyShape(str_repeat('a', 63)), false);
    eq($B::keyShape(str_repeat('a', 63) . '-'), false);
    eq($B::floorStep(0.123456789, '0.00001000'), '0.12345');
    eq($B::floorStep(12.9, '1.00000000'), '12');
    eq($B::floorStep(0.3, '0.10000000'), '0.3');                                       // 0.3 / 0.1 is 2.9999…: not rounded down to 0.2
    eq($B::floorStep(-1, '0.1'), '0');
    $r = $B::filters(['symbol' => 'BTCUSDT', 'status' => 'TRADING', 'baseAsset' => 'BTC', 'quoteAsset' => 'USDT', 'filters' => [
        ['filterType' => 'PRICE_FILTER', 'tickSize' => '0.01'],
        ['filterType' => 'LOT_SIZE', 'minQty' => '0.00001000', 'stepSize' => '0.00001000'],
        ['filterType' => 'MARKET_LOT_SIZE', 'minQty' => '0.00000000', 'stepSize' => '0.00000000'],
        ['filterType' => 'NOTIONAL', 'minNotional' => '5.00000000']]]);
    eq([$r['base'], $r['step'], $r['min_qty'], $r['min_notional'], $r['trading']], ['BTC', '0.00001000', 0.00001, 5.0, true]);
    $r = $B::filters(['status' => 'BREAK', 'filters' => [['filterType' => 'LOT_SIZE', 'minQty' => '0.1', 'stepSize' => '0.1'], ['filterType' => 'MARKET_LOT_SIZE', 'minQty' => '1', 'stepSize' => '1']]]);
    eq([$r['step'], $r['min_qty'], $r['trading']], ['1', 1.0, false]);
    $buy = $B::fillOf(['side' => 'BUY', 'executedQty' => '0.00100000', 'cummulativeQuoteQty' => '60.00', 'fills' => [
        ['price' => '60000', 'qty' => '0.001', 'commission' => '0.000001', 'commissionAsset' => 'BTC']]], 'BTC', 'USDT');
    eq([round($buy['qty'], 8), $buy['quote'], $buy['price']], [0.000999, 60.0, 60000.0]);
    $sell = $B::fillOf(['side' => 'SELL', 'executedQty' => '0.001', 'cummulativeQuoteQty' => '60', 'fills' => [
        ['commission' => '0.06', 'commissionAsset' => 'USDT'], ['commission' => '0.0001', 'commissionAsset' => 'BNB']]], 'BTC', 'USDT');
    eq([$sell['qty'], round($sell['quote'], 2), $sell['fee_other']], [0.001, 59.94, '0.0001 BNB']);
    // a fee in a third coin leaves qty and quote alone and comes back as amounts, for the bot to price
    $bnb = $B::fillOf(['side' => 'BUY', 'executedQty' => '0.001', 'cummulativeQuoteQty' => '60', 'fills' => [
        ['commission' => '0.0001', 'commissionAsset' => 'BNB'], ['commission' => '0.00005', 'commissionAsset' => 'BNB']]], 'BTC', 'USDT');
    eq([$bnb['qty'], $bnb['quote'], round($bnb['fee_assets']['BNB'], 8), $buy['fee_assets']], [0.001, 60.0, 0.00015, []]);
    $T = \FinSent\Services\TradeBots::class;
    eq(round($T::feeUsdt(['BNB' => 0.00015, 'XYZ' => 3.0], ['BNBUSDT' => 600.0]), 6), 0.09);       // a coin without a price counts 0
    eq($T::feeUsdt([], []), 0.0);
    // the fee is the bot's only (a manual order has no bot id), charged after the fill is booked
    $src = (string) file_get_contents((string) (new \ReflectionClass($T))->getFileName());
    eq(str_contains($src, "\$feeCoins = \$botId && \$f['fee_assets'] ? self::chargeFee("), true);
    eq(strpos($src, '$pdo->commit();', strpos($src, 'public static function place(')) < strpos($src, 'self::chargeFee(', strpos($src, 'public static function place(')), true);
    // a bot that holds BNB pays a BNB fee from its BNB, not twice (cash and then the sync's cut of its BNB)
    eq($T::feeFrom(['BNB' => 0.0001], ['BNBUSDT' => 0.5, 'ETHUSDT' => 1.0]), ['coins' => ['BNBUSDT' => 0.0001], 'cash' => []]);
    eq($T::feeFrom(['BNB' => 0.0001], ['ETHUSDT' => 1.0]), ['coins' => [], 'cash' => ['BNB' => 0.0001]]);
    $part = $T::feeFrom(['BNB' => 0.0003], ['BNBUSDT' => 0.0001]);                               // only dust of BNB left: the rest from the cash
    eq([$part['coins'], round($part['cash']['BNB'], 8)], [['BNBUSDT' => 0.0001], 0.0002]);
    eq($T::feeFrom([], ['BNBUSDT' => 1.0]), ['coins' => [], 'cash' => []]);
    eq(str_contains($B::explain(400, -2015, 'Invalid API-key'), 'IP kısıtı'), true);
    eq($B::explain(400, -2010, 'Account has insufficient balance for requested action.'), 'Bakiye yetersiz.');
    eq(str_contains($B::explain(400, -1013, 'Filter failure: NOTIONAL'), 'en küçük'), true);
    eq(str_contains($B::explain(451, 0, ''), 'kabul etmedi'), true);
});

check('bots: keys that may not be kept, weights, and the orders that bring a bot to them', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    eq($T::refuseKey(['enableSpotAndMarginTrading' => true, 'enableWithdrawals' => false]), '');
    eq(str_contains($T::refuseKey(['enableSpotAndMarginTrading' => true, 'enableWithdrawals' => true]), 'para çekme'), true);
    eq(str_contains($T::refuseKey(['enableSpotAndMarginTrading' => true, 'enableInternalTransfer' => true]), 'aktarabiliyor'), true);
    eq(str_contains($T::refuseKey(['enableSpotAndMarginTrading' => false]), 'spot işlem'), true);
    eq([$T::baseOf('BTCUSDT'), $T::baseOf('1000PEPEUSDT'), $T::baseOf('BTCTRY'), $T::baseOf('USDT')], ['BTC', '1000PEPE', null, null]);
    $syms = ['BTCUSDT', 'ETHUSDT'];
    eq($T::cleanTargets(['ETHUSDT' => 0.3, 'BTCUSDT' => 0.5], $syms), ['BTCUSDT' => 0.5, 'ETHUSDT' => 0.3]);
    eq($T::cleanTargets(['BTCUSDT' => 0], $syms), []);
    eq($T::cleanTargets([], $syms), []);
    eq($T::cleanTargets(['XRPUSDT' => 0.1], $syms), null);                             // not the bot's coin
    eq($T::cleanTargets(['BTCUSDT' => 0.7, 'ETHUSDT' => 0.6], $syms), null);           // more than the whole
    eq($T::cleanTargets(['BTCUSDT' => -0.1], $syms), null);
    eq($T::cleanTargets(['BTCUSDT' => 'NAN'], $syms), null);
    eq($T::cleanTargets('x', $syms), null);
    eq($T::signalDay(strtotime('2026-12-06 00:30:00 UTC')), '2026-12-05');
    $rule = fn($b) => ['base' => $b, 'quote' => 'USDT', 'step' => '0.00010000', 'min_qty' => 0.0001, 'min_notional' => 5.0, 'trading' => true, 'quote_market' => true];
    $rules = ['BTCUSDT' => $rule('BTC'), 'ETHUSDT' => $rule('ETH')];
    $px = ['BTCUSDT' => 50000.0, 'ETHUSDT' => 2500.0];
    // a new bot with 1000 USDT: half in BTC, a quarter in ETH; no sells; buys capped by the largest order
    eq($T::plan('sell', ['BTCUSDT' => 0.5, 'ETHUSDT' => 0.25], [], 1000, $px, $rules, ['USDT' => 5000], 300), []);
    $b = $T::plan('buy', ['BTCUSDT' => 0.5, 'ETHUSDT' => 0.25], [], 1000, $px, $rules, ['USDT' => 5000], 300);
    eq(array_map(fn($o) => [$o['symbol'], $o['side'], $o['quote']], $b), [['BTCUSDT', 'buy', '300.00'], ['ETHUSDT', 'buy', '250.00']]);
    // never more than the account's free USDT, whatever the bot's cash says
    $b = $T::plan('buy', ['BTCUSDT' => 1.0], [], 1000, $px, $rules, ['USDT' => 100], 1000);
    eq($b[0]['quote'], '99.80');
    // the strategy leaves BTC: everything the bot bought is sold, but never more than the account holds
    $s = $T::plan('sell', [], ['BTCUSDT' => 0.01], 0, $px, $rules, ['BTC' => 0.0079], 1000);
    eq(array_map(fn($o) => [$o['symbol'], $o['qty']], $s), [['BTCUSDT', '0.0079']]);
    // a small difference (under 1 % of the bot's value and Binance's minimum) is left alone
    eq($T::plan('buy', ['BTCUSDT' => 0.5], ['BTCUSDT' => 0.0099], 505, $px, $rules, ['USDT' => 5000], 1000), []);
    // too big a position is cut back to its weight
    $s = $T::plan('sell', ['BTCUSDT' => 0.5], ['BTCUSDT' => 0.02], 0, $px, $rules, ['BTC' => 1], 1000);
    eq([$s[0]['qty'], $s[0]['why']], ['0.0100', 'hedef ağırlığın üstünde']);
    // a coin that does not trade, or has no price, is skipped
    $rules['ETHUSDT']['trading'] = false;
    eq($T::plan('buy', ['ETHUSDT' => 0.5], [], 1000, $px, $rules, ['USDT' => 5000], 1000), []);
    eq($T::plan('buy', ['BTCUSDT' => 0.5], [], 1000, [], $rules, ['USDT' => 5000], 1000), []);
    eq($T::engineConfig([], '2025-01-01')['lotSize'], 1e-6);
    eq(\FinSent\JobToken::keyFor('basket-follow'), 'job_token');
    eq(\FinSent\JobToken::keyFor('bots-run'), 'job_token:bots-run');
    $routes = array_column(\FinSent\Routes::build()->routes(), null, 'pattern');
    eq($routes['/api/exchange']['shared'], false);
    eq(isset($routes['/api/jobs/bots-run']), false);                                  // answered before the router, with its token
});

check('live and AI bots: intervals, weights, stop-loss, prompts, candle times, columns', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    // candle lengths: a strategy down to one second, Grok from five minutes; a daily bot only on days
    foreach (['1s', '1m', '3m', '5m', '15m', '30m', '1h', '4h'] as $i) {
        eq($T::intervalAllowed('live', $i), true, $i);
    }
    eq([$T::intervalAllowed('live', '1d'), $T::intervalAllowed('live', '2m'), $T::intervalAllowed('live', null)], [false, false, false]);
    eq([$T::intervalAllowed('ai', '5m'), $T::intervalAllowed('ai', '4h'), $T::intervalAllowed('ai', '1m'), $T::intervalAllowed('ai', '1s')], [true, true, false, false]);
    eq([$T::intervalAllowed('daily', null), $T::intervalAllowed('daily', '1m'), $T::intervalAllowed('x', '1m')], [true, false, false]);
    // the same weights, within a tenth of a percent; a missing coin weighs 0
    eq($T::targetsEqual(['BTCUSDT' => 0.5], ['BTCUSDT' => 0.5004]), true);
    eq($T::targetsEqual(['BTCUSDT' => 0.5], ['BTCUSDT' => 0.502]), false);
    eq($T::targetsEqual(['BTCUSDT' => 0.5], ['BTCUSDT' => 0.5, 'ETHUSDT' => 0.0]), true);
    eq($T::targetsEqual([], ['ETHUSDT' => 0.2]), false);
    eq($T::targetsEqual([], []), true);
    // the stop-loss: below the budget less its percent; none set, none hit
    eq($T::stopHit(89.9, 100, 10), true);
    eq($T::stopHit(90.0, 100, 10), false);
    eq($T::stopHit(10, 100, null), false);
    eq($T::stopHit(10, 100, 0), false);
    eq(round($T::valueOf(40, ['BTCUSDT' => 0.001, 'XUSDT' => 5], ['BTCUSDT' => 50000.0]), 6), 90.0);   // a coin without a price counts 0
    // how a bot has done: gain on the budget, against holding its coins equally, the largest fall, a thinned series
    $m = [['at' => 't0', 'value' => 1000.0, 'prices' => ['BTCUSDT' => 100.0, 'ETHUSDT' => 10.0]],
          ['at' => 't1', 'value' => 1200.0, 'prices' => ['BTCUSDT' => 120.0, 'ETHUSDT' => 10.0]],
          ['at' => 't2', 'value' => null, 'prices' => []],
          ['at' => 't3', 'value' => 900.0, 'prices' => ['BTCUSDT' => 110.0, 'ETHUSDT' => 13.0]]];
    $p = $T::performance($m, 1000.0, ['BTCUSDT', 'ETHUSDT']);
    eq([$p['value'], $p['pnl'], $p['pnl_pct'], $p['hold_pct'], $p['max_drawdown_pct'], $p['marks']], [900.0, -100.0, -10.0, 20.0, 25.0, 3]);
    eq($p['series'][1], ['t1', 1200.0, 1100.0]);
    eq($T::performance([], 1000.0, ['BTCUSDT']), null);
    eq($T::performance($m, 1000.0, ['BTCUSDT', 'XRPUSDT'])['hold_pct'], null);            // a coin never priced: no comparison
    $late = [['at' => 'a', 'value' => 500.0, 'prices' => ['BTCUSDT' => 100.0]],                // made before the marks began,
             ['at' => 'b', 'value' => 600.0, 'prices' => ['BTCUSDT' => 100.0, 'ETHUSDT' => 10.0]],   // ETH priced late
             ['at' => 'c', 'value' => 650.0, 'prices' => ['BTCUSDT' => 120.0, 'ETHUSDT' => 10.0]]];
    eq($T::performance($late, 1000.0, ['BTCUSDT', 'ETHUSDT'])['hold_pct'], -45.0);             // 500 x 1.1 = 550 of 1000
    $many = array_map(fn($i) => ['at' => sprintf('t%03d', $i), 'value' => 100.0 + $i, 'prices' => ['BTCUSDT' => 1.0]], range(0, 999));
    $thin = $T::performance(array_reverse($many), 100.0, ['BTCUSDT'], 50)['series'];                // newest first in: sorted
    eq([count($thin), $thin[0][0], $thin[49][0]], [50, 't000', 't999']);
    eq($T::marksOf([['at' => '2026-12-16 10:15:00.000', 'value_usdt' => '12.5', 'prices' => '{"BTCUSDT":"44000.1"}']])[0]['prices'], ['BTCUSDT' => 44000.1]);
    // the strategy text of an AI bot
    eq($T::cleanPrompt("  RSI 30'un altına inince al,\r\n\r\n\r\n\r\n70'in üstünde sat.\x07  "), "RSI 30'un altına inince al,\n\n70'in üstünde sat.");
    eq($T::cleanPrompt('kısa'), null);
    eq($T::cleanPrompt(str_repeat('a', 4001)), null);
    eq($T::cleanPrompt(str_repeat('ş', 4000)) !== null, true);                          // letters, not bytes
    eq($T::cleanPrompt(['x']), null);
    // candle open times: the host's ISO form, the database's form and back
    $now = strtotime('2026-12-06 10:20:00 UTC');
    eq($T::parseBarAt('2026-12-06T10:15:00Z', $now), '2026-12-06 10:15:00.000');
    eq($T::parseBarAt('2026-12-06T10:15:00.5Z', $now), '2026-12-06 10:15:00.500');
    eq($T::parseBarAt('2026-12-06T10:22:00Z', $now), '2026-12-06 10:22:00.000');       // two minutes of clock difference
    eq($T::parseBarAt('2026-12-06T10:30:00Z', $now), null);                            // too far ahead: it would hold back every later bar
    foreach (['2026-12-06 10:15:00', '2026-12-06T10:15:00+03:00', '2026-13-06T10:15:00Z', '2026-02-30T10:15:00Z', 1765016100, null] as $bad) {
        eq($T::parseBarAt($bad, $now), null, var_export($bad, true));
    }
    eq($T::isoOf('2026-12-06 10:15:00.000'), '2026-12-06T10:15:00Z');
    eq($T::isoOf('2026-12-06 10:15:00.250'), '2026-12-06T10:15:00.250Z');
    eq($T::isoOf('2026-12-06 10:15:00'), '2026-12-06T10:15:00Z');
    eq($T::isoOf(null), null);
    // text order is time order in the database's form (what liveRun compares with the bot's last bar)
    eq($T::parseBarAt('2026-12-06T10:15:01Z', $now) > $T::parseBarAt('2026-12-06T10:15:00.999Z', $now), true);
    // the engine takes a live bot's bars as they are
    $c = $T::liveConfig(['timeframe' => '1w', 'commissionBps' => 7]);
    eq([$c['timeframe'], $c['startDate'], $c['commissionBps']], ['1d', null, 7.0]);
    // a table made before the live bots gets only its missing columns
    eq(array_keys($T::missingColumns(['id', 'mode', 'bar_interval', 'prompt', 'news', 'stop_loss_pct', 'max_trades_day', 'last_bar_at', 'last_targets'])), ['last_trade_at', 'last_reason', 'initial_budget_usdt', 'rebased_at']);
    eq(count($T::missingColumns([])), 12);
    // the daily path never takes a live or AI bot
    $src = (string) file_get_contents((string) (new \ReflectionClass($T))->getFileName());
    eq(substr_count($src, "b.`mode` = 'daily'"), 2);
    // a stop the host asks for is confirmed with this copy's prices or nothing is traded; a stop these prices see is
    // taken whatever the host sent
    eq([$T::liveAction(true, false), $T::liveAction(true, true), $T::liveAction(false, true), $T::liveAction(false, false)],
       ['skip', 'stop', 'stop', 'trade']);
    eq(str_contains($src, "if (\$action === 'skip') {"), true);
    eq(strpos($src, "if (\$action === 'skip') {") < strpos($src, "\$tickId = self::tick(\$botId, \$bar, \$targets, 'running', \$reason);"), true);   // before the bar is taken
    eq(str_contains($src, "if (\$stop) {\n            // A stop result sells everything or nothing."), true);
    // one rebalance of a bot at a time: the lease lasts until release(), also around the page's "sell all"
    eq(str_contains($src, "return self::liveTrade(\$bot, \$bar, \$targets, \$reason, \$stop, \$pct, \$max, \$left);\n        } finally {\n            self::release(\$botId);"), true);
    $xsrc = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Controllers\ExchangeController::class))->getFileName());
    eq(str_contains($xsrc, "if (!TradeBots::lease((int) \$bot['id'], false)) {"), true);
    // the day's count is checked order by order inside a rebalance, not only before it
    eq(str_contains($src, "if (\$maxOrders !== null && count(\$orders) >= \$maxOrders) {"), true);
});

check('live and AI bots: the new-bot form is checked before anything is kept', function (): void {
    $X = \FinSent\Controllers\ExchangeController::class;
    eq($X::pairs(' btc, ETHUSDT;btc 1000pepe x-y'), ['BTCUSDT', 'ETHUSDT', '1000PEPEUSDT']);
    eq($X::pairs(['sol', 5, 'SOLUSDT']), ['SOLUSDT']);
    eq($X::pairs(null), []);
    eq($X::pairs(['BTCUSDT', 'THYAO', 'ethusdt'], false), ['BTCUSDT', 'ETHUSDT']);
    eq($X::missingPairs(['BTCUSDT', 'FOOUSDT'], ['BTC', 'ETH']), ['FOOUSDT']);
    $strat = ['id' => 7, 'name' => 'RSI', 'config' => json_encode(['symbols' => ['BTCUSDT', 'ETHUSDT', 'THYAO'], 'timeframe' => '1d'])];
    $base = ['budget_usdt' => 100, 'max_order_usdt' => 50];
    // daily: as before
    $d = $X::botInput($base, $strat, 0, 0);
    eq([$d['mode'], $d['interval'], $d['symbols'], $d['max_trades_day'], $d['stop_loss_pct']], ['daily', null, ['BTCUSDT', 'ETHUSDT'], 100, null]);
    throwsHttp(fn() => $X::botInput($base, ['config' => json_encode(['symbols' => ['BTCUSDT'], 'timeframe' => '1w'])] + $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base, null, 0, 0), 404);
    throwsHttp(fn() => $X::botInput($base, $strat, 5, 0), 400);                         // five bots in all
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'weekly'], $strat, 0, 0), 400);
    // live: the strategy's coins unless others are given; one of the intervals
    $l = $X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'stop_loss_pct' => '15', 'max_trades_day' => 300], $strat, 0, 0);
    eq([$l['mode'], $l['interval'], $l['symbols'], $l['stop_loss_pct'], $l['max_trades_day'], $l['name']], ['live', '1m', ['BTCUSDT', 'ETHUSDT'], 15.0, 300, 'RSI']);
    eq($X::botInput($base + ['mode' => 'live', 'interval' => '1s', 'symbols' => 'sol,doge'], $strat, 0, 0)['symbols'], ['SOLUSDT', 'DOGEUSDT']);
    eq($X::botInput($base + ['mode' => 'live', 'interval' => '5m'], ['config' => json_encode(['symbols' => ['BTCUSDT'], 'timeframe' => '1w'])] + $strat, 0, 0)['interval'], '5m');
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '2m'], $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'symbols' => array_map(fn($i) => "C{$i}XUSDT", range(1, 11))], $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'stop_loss_pct' => 95], $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'stop_loss_pct' => 'x'], $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'max_trades_day' => 0], $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'max_trades_day' => 2.5], $strat, 0, 0), 400);
    // AI: words, at most five coins, five minutes and up, at most two such bots
    $prompt = 'Fiyat 20 günlük ortalamanın üstündeyse ve RSI 70 altındaysa al; ortalamanın altına inerse sat.';
    $a = $X::botInput($base + ['mode' => 'ai', 'interval' => '15m', 'symbols' => ['BTC', 'ETH'], 'prompt' => $prompt, 'news' => true], null, 1, 1);
    eq([$a['mode'], $a['interval'], $a['symbols'], $a['news'], $a['prompt']], ['ai', '15m', ['BTCUSDT', 'ETHUSDT'], true, $prompt]);
    eq(str_starts_with($a['name'], 'Grok · Fiyat 20'), true);
    eq(mb_strlen($a['name']) <= 56, true);
    eq($X::botInput($base + ['mode' => 'ai', 'interval' => '1h', 'symbols' => 'BTC', 'prompt' => $prompt, 'name' => '  Trend  botu '], null, 0, 0)['name'], 'Trend botu');
    eq($X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'news' => true], $strat, 0, 0)['news'], false);   // news is for Grok only
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'ai', 'interval' => '15m', 'symbols' => ['BTC'], 'prompt' => $prompt], null, 2, 2), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'ai', 'interval' => '1m', 'symbols' => ['BTC'], 'prompt' => $prompt], null, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'ai', 'interval' => '15m', 'symbols' => ['BTC'], 'prompt' => 'al sat'], null, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'ai', 'interval' => '15m', 'symbols' => [], 'prompt' => $prompt], null, 0, 0), 400);
    throwsHttp(fn() => $X::botInput($base + ['mode' => 'ai', 'interval' => '15m', 'symbols' => ['A1', 'B1', 'C1', 'D1', 'E1', 'F1'], 'prompt' => $prompt], null, 0, 0), 400);
    // money: at least 20 USDT, an order between 5 USDT and the budget
    throwsHttp(fn() => $X::botInput(['budget_usdt' => 19, 'mode' => 'live', 'interval' => '1m'], $strat, 0, 0), 400);
    throwsHttp(fn() => $X::botInput(['budget_usdt' => 100, 'max_order_usdt' => 101, 'mode' => 'live', 'interval' => '1m'], $strat, 0, 0), 400);
    eq($X::botInput(['budget_usdt' => 100, 'mode' => 'live', 'interval' => '1m'], $strat, 0, 0)['max_order'], 100.0);
    // the live engine's heartbeat: alive when younger than three minutes
    $hb = json_encode(['at' => '2026-12-06T10:15:00Z', 'bots' => 3, 'streams' => 4, 'workers' => 2]);
    eq($X::engineState($hb, 30), ['alive' => true, 'at' => '2026-12-06T10:15:00Z', 'bots' => 3, 'streams' => 4]);
    eq($X::engineState($hb, 200)['alive'], false);
    eq($X::engineState(null, null), ['alive' => false, 'at' => null, 'bots' => 0, 'streams' => 0]);
    eq($X::engineState('garbage', 10)['alive'], false);
    eq($X::engineState('{"at":"2026-12-06T10:15:00Z","bots":3,"streams":4,"stopped":true}', 10)['alive'], false);
    eq($X::engineState('{"at":"2026-12-06T10:15:00Z","bots":0,"streams":0,"off":true}', 10)['alive'], false);
    $routes = array_column(\FinSent\Routes::build()->routes(), null, 'pattern');
    eq(isset($routes['/api/jobs/live-run']) || isset($routes['/api/jobs/live-plan']), false);
});

check('financials: price ratios, the lines a company uses, single quarters, the source link', function () {
    $F = \FinSent\Controllers\FinancialsController::class;
    $s = $F::numbers(['net_profit_ttm' => '146218895515', 'equity' => '1135117000000', 'shares' => '1380000000', 'roe' => null, 'fin_group' => 'XI_29']);
    eq([$s['shares'], $s['roe'], $s['fin_group'], $s['cash']], [1380000000.0, null, 'XI_29', null]);
    $r = $F::ratios(300.0, $s);
    eq($r['market_cap'], 414000000000.0);                               // price x paid-in capital (one lira nominal a share)
    eq(round($r['pe'], 6), round(414000000000.0 / 146218895515, 6));
    eq(round($r['pb'], 6), round(414000000000.0 / 1135117000000, 6));
    $loss = $F::ratios(300.0, ['net_profit_ttm' => -5.0, 'equity' => -1.0, 'shares' => 10.0]);
    eq([$loss['market_cap'], $loss['pe'], $loss['pb']], [3000.0, null, null]);       // a loss or a negative equity has no ratio
    eq($F::ratios(null, $s), ['price' => null, 'market_cap' => null, 'pe' => null, 'pb' => null]);
    eq($F::ratios(300.0, ['net_profit_ttm' => 5.0, 'equity' => 1.0, 'shares' => null])['market_cap'], null);
    $periods = [['items' => $F::items('{"1BL":2583379000000,"3C":981030000000,"1BM":0}')], ['items' => $F::items(['3C' => 585069000000.0, 'x' => 'yazı'])]];
    eq($periods[0]['items'], ['1BL' => 2583379000000.0, '3C' => 981030000000.0, '1BM' => 0.0]);
    eq($periods[1]['items'], ['3C' => 585069000000.0]);
    eq($F::items('not json'), []);
    $lines = [['code' => '1BL', 'statement' => 'bs', 'depth' => '0', 'label' => 'TOPLAM VARLIKLAR'], ['code' => '1BM', 'statement' => 'bs', 'depth' => 0, 'label' => 'KAYNAKLAR'],
              ['code' => '3C', 'statement' => 'is', 'depth' => 1, 'label' => 'Satış Gelirleri'], ['code' => '4C', 'statement' => 'cf', 'depth' => 0, 'label' => 'İşletme']];
    $used = $F::usedLines($lines, $periods);
    eq(array_column($used, 'code'), ['1BL', '3C']);                       // a line at zero or without a figure everywhere is not sent
    eq([$used[0]['depth'], $used[1]['label'], $used[1]['statement']], [0, 'Satış Gelirleri', 'is']);
    $by = ['2026-9' => ['items' => ['3C' => 981.0]], '2026-6' => ['items' => ['3C' => 585.0]], '2026-3' => ['items' => ['3C' => 258.0]], '2025-12' => ['items' => ['3C' => 1188.0]]];
    eq($F::quarter($by, 2026, 9, '3C'), 396.0);                           // nine months less six
    eq($F::quarter($by, 2026, 3, '3C'), 258.0);                           // the first quarter is its own
    eq($F::quarter($by, 2025, 12, '3C'), null);                           // the nine months of 2025 are not there
    eq($F::quarter($by, 2026, 9, '3Z'), null);
    // a company that leaves the parent / minority split empty: no 3Z in the serving copy (its zero is left out), the total in 3L
    $solo = ['2026-9' => ['items' => ['3L' => 90.0]], '2026-6' => ['items' => ['3L' => 60.0]], '2026-3' => ['items' => ['3Z' => 25.0, '3L' => 30.0]]];
    eq($F::quarter($solo, 2026, 9, '3Z|3L'), 30.0);
    eq($F::quarter($solo, 2026, 3, '3Z|3L'), 25.0);                       // the parent's share first where there is one
    eq([$F::pick(['3L' => 7.0], '3Z|3L'), $F::pick(['3Z' => 4.0, '3L' => 7.0], '3Z|3L'), $F::pick([], '3Z|3L'), $F::pick(['3C' => 1.0], '3C')], [7.0, 4.0, null, 1.0]);
    $keys = \FinSent\Services\AgentTools::FIN_KEYS;
    eq([isset($keys['XI_29']['3Z|3L']), isset($keys['UFRS_K']['3ZA|3Z'])], [true, true]);
    eq([$F::BASIS['XI_29']['equity'], $F::BASIS['UFRS_K']['net'], str_starts_with($F::BASIS['UFRS_K']['equity'], 'toplam'), str_starts_with($F::BASIS['UFRS']['net'], 'toplam')],
       ['ana ortaklık payı', 'ana ortaklık payı', true, true]);
    eq(array_values(array_diff(array_keys($F::GROUPS), array_keys($F::BASIS))), []);         // every layout says what its equity is
    eq(str_ends_with($F::source('THYAO', 'bist')['url'], 'hisse=THYAO'), true);
    eq(str_starts_with($F::source('AAPL', 'us')['url'], 'https://www.sec.gov/') && str_ends_with($F::source('AAPL', 'us')['url'], 'CIK=AAPL'), true);
    eq(isset($F::GROUPS['XI_29'], $F::GROUPS['UFRS_K'], $F::GROUPS['UFRS'], $F::GROUPS['US_GAAP']), true);
});

check('financials: a kept answer per company, read by the page and by the assistant', function () {
    $routes = array_column(\FinSent\Routes::build()->routes(), null, 'pattern');
    eq($routes['/api/financials/{symbol}']['shared'], true);
    eq($routes['/api/financials/{symbol}']['handler'], [\FinSent\Controllers\FinancialsController::class, 'show']);
    // the stock page's key figures come from a light answer of their own; the statements stay with the card
    eq($routes['/api/financials/{symbol}/ratios']['shared'], true);
    eq($routes['/api/financials/{symbol}/ratios']['handler'], [\FinSent\Controllers\FinancialsController::class, 'ratiosOnly']);
    eq(\FinSent\Routes::build()->find('GET', '/api/financials/ASELS/ratios')[0], [\FinSent\Controllers\FinancialsController::class, 'ratiosOnly']);
    eq(\FinSent\Routes::build()->find('GET', '/api/financials/ASELS')[0], [\FinSent\Controllers\FinancialsController::class, 'show']);
    $tools = array_column(array_filter(\FinSent\Services\AgentTools::definitions(), fn($t) => isset($t['name'])), null, 'name');
    eq(isset($tools['get_financials']), true);
    eq($tools['get_financials']['parameters']['required'], ['symbol']);
    eq(str_contains((string) file_get_contents(dirname(__DIR__, 2) . '/public/assets/agent.js'), "get_financials: 'Mali tablolar'"), true);
    eq(str_contains((string) file_get_contents(dirname(__DIR__, 2) . '/public/app.html'), '/assets/financials.js'), true);
});

check('viop: aliases, symbols and casts that never give NAN', function () {
    $V = \FinSent\Controllers\ViopController::class;
    eq([$V::canonical('BIST30'), $V::canonical('ALTIN'), $V::canonical('KOZAL'), $V::canonical('THYAO'), $V::canonical(' dolar ')], ['XU030', 'XAUTRY', 'TRALT', 'THYAO', 'USDTRY']);
    eq($V::canonical(\FinSent\Http::symbol('bist30')), 'XU030');
    throwsHttp(fn() => $V::canonical(\FinSent\Http::symbol('F_XU0301226')), 400);         // a contract code is not an underlying
    eq([$V::num('x'), $V::num(NAN), $V::num(INF), $V::num(-INF), $V::num(null), $V::num(''), $V::num('NaN'), $V::num(true)], [null, null, null, null, null, null, null, null]);
    eq([$V::num('13893'), $V::num(0), $V::num('-0.001868')], [13893.0, 0.0, -0.001868]);
    eq([$V::int('90955'), $V::int(12.0), $V::int('-2753'), $V::int('x'), $V::int(null), $V::int(INF)], [90955, 12, -2753, null, null, null]);
    $row = $V::assetRow(['digest' => 'ab12', 'fut_oi' => '319520', 'asset' => 'THYAO', 'trade_date' => '2026-12-10', 'size' => '100', 'near_days' => '21',
                         'near_settle' => '320.55', 'spot' => 'NaN', 'pc_volume' => null, 'call_top_strike' => 370, 'updated_at' => '2026-12-10 20:26:41']);
    eq($row, ['asset' => 'THYAO', 'trade_date' => '2026-12-10', 'size' => 100.0, 'near_days' => 21, 'near_settle' => 320.55, 'spot' => null,
              'fut_oi' => 319520, 'pc_volume' => null, 'call_top_strike' => 370.0, 'updated_at' => '2026-12-10 20:26:41']);     // table order, no digest
    eq(json_encode($row) !== false, true);
    eq($V::futuresRow(['asset' => 'USDTRY', 'cal_carry' => null, 'code' => 'TM_F_USDTRY111226', 'flex' => '1', 'tenor' => null, 'settle' => '51.6', 'oi' => '1200']),
       ['code' => 'TM_F_USDTRY111226', 'tenor' => null, 'flex' => true, 'settle' => 51.6, 'oi' => 1200, 'cal_carry' => null]);
    eq($V::futuresRow(['code' => 'F_THYAO1226', 'flex' => 0])['flex'], false);
    eq($V::optionSide(['code' => 'TM_O_THYAOE311226C328.00', 'settle' => '7.21', 'volume' => '0', 'oi' => 100, 'strike' => 328.0]),
       ['code' => 'TM_O_THYAOE311226C328.00', 'flex' => true, 'settle' => 7.21, 'prev_settle' => null, 'volume' => 0, 'oi' => 100, 'oi_change' => null, 'premium_tl' => null]);
});

check('viop: the chain pairs calls and puts by expiry and strike, flexible and standard together', function () {
    $V = \FinSent\Controllers\ViopController::class;
    $o = fn(string $code, string $expiry, int $days, string $cp, float $strike, int $flex, float $settle, ?float $prev, int $volume, float $premium, int $oi, int $chg) =>
        ['code' => $code, 'expiry' => $expiry, 'days' => $days, 'cp' => $cp, 'strike' => $strike, 'flex' => $flex, 'adj' => 0, 'settle' => $settle,
         'prev_settle' => $prev, 'volume' => $volume, 'premium_tl' => $premium, 'oi' => $oi, 'oi_change' => $chg];
    $rows = [
        $o('TM_O_THYAOE050127C340.00', '2027-01-05', 26, 'C', 340.0, 1, 4.1, 3.9, 0, 0.0, 20, 0),                // a later expiry first: sorted by expiry
        $o('O_THYAOE1226C320.00', '2026-12-31', 21, 'C', 320.0, 0, 10.56, 8.79, 41, 36900.0, 380, -10),
        $o('O_THYAOE1226P320.00', '2026-12-31', 21, 'P', 320.0, 0, 9.64, 12.04, 0, 0.0, 155, 0),
        $o('TM_O_THYAOE311226P320.00', '2026-12-31', 21, 'P', 320.0, 1, 9.70, 9.70, 0, 0.0, 10, 0),           // less open interest than the standard put: dropped
        $o('TM_O_THYAOE311226C330.00', '2026-12-31', 21, 'C', 330.0, 1, 5.10, 4.80, 0, 0.0, 500, 0),          // more than the standard call: kept
        $o('O_THYAOE1226C330.00', '2026-12-31', 21, 'C', 330.0, 0, 5.00, 4.70, 0, 0.0, 200, 0),
        $o('TM_O_THYAOE311226P336.00', '2026-12-31', 21, 'P', 336.0, 1, 18.0, 18.0, 0, 0.0, 50, 0),           // a tie: the standard series stays
        $o('O_THYAOE1226P336.00', '2026-12-31', 21, 'P', 336.0, 0, 17.9, 17.5, 0, 0.0, 50, 0),
        $o('TM_O_THYAOE311226C328.00', '2026-12-31', 21, 'C', 328.0, 1, 7.21, 5.91, 0, 0.0, 100, 0),          // a call alone
    ];
    $ch = $V::chain($rows);
    eq(array_column($ch, 'expiry'), ['2026-12-31', '2027-01-05']);
    $e = $ch[0];
    eq(array_keys($e), ['expiry', 'days', 'flex_only', 'series', 'traded', 'call_oi', 'put_oi', 'call_volume', 'put_volume', 'strikes']);
    eq([$e['days'], $e['flex_only'], $e['series'], $e['traded'], $e['call_oi'], $e['put_oi'], $e['call_volume'], $e['put_volume']],
       [21, false, 8, 1, 1180, 265, 41, 0]);                                                   // totals count every row, collisions included
    eq(array_column($e['strikes'], 'strike'), [320.0, 328.0, 330.0, 336.0]);
    eq($e['strikes'][0]['call'], ['code' => 'O_THYAOE1226C320.00', 'flex' => false, 'settle' => 10.56, 'prev_settle' => 8.79, 'volume' => 41,
                                  'oi' => 380, 'oi_change' => -10, 'premium_tl' => 36900.0]);
    eq($e['strikes'][0]['put']['code'], 'O_THYAOE1226P320.00');
    eq([$e['strikes'][1]['call']['code'], $e['strikes'][1]['call']['flex'], $e['strikes'][1]['put']], ['TM_O_THYAOE311226C328.00', true, null]);
    eq([$e['strikes'][2]['call']['code'], $e['strikes'][2]['call']['oi'], $e['strikes'][2]['put']], ['TM_O_THYAOE311226C330.00', 500, null]);
    eq([$e['strikes'][3]['call'], $e['strikes'][3]['put']['code']], [null, 'O_THYAOE1226P336.00']);
    eq([$ch[1]['flex_only'], $ch[1]['series'], count($ch[1]['strikes']), $ch[1]['strikes'][0]['put']], [true, 1, 1, null]);
    eq($V::chain(array_reverse($rows)), $ch);                                                // the same whatever the order of the rows
    eq($V::chain([]), []);
    eq(json_encode($ch) !== false, true);
});

check('viop: rolls are the days the nearest contract changed', function () {
    $V = \FinSent\Controllers\ViopController::class;
    eq($V::rolls([['2026-11-26', 'F_XU0301226'], ['2026-11-27', 'F_XU0301226'], ['2026-11-30', 'F_XU0300127'], ['2026-12-01', 'F_XU0300127']]), ['2026-11-30']);
    eq($V::rolls([['2026-11-26', 'F_XU0301226'], ['2026-11-27', null], ['2026-11-30', 'F_XU0301226'], ['2026-12-01', 'F_XU0300127']]), ['2026-12-01']);
    eq($V::rolls([['2026-11-26', null], ['2026-11-27', 'F_XU0301226']]), []);                  // the first contract is no roll
    eq($V::rolls([['trade_date' => '2026-12-30', 'near_code' => 'F_THYAO1226'], ['trade_date' => '2026-12-31', 'near_code' => 'F_THYAO0127']]), ['2026-12-31']);
    eq($V::rolls([]), []);
    // a corporate action swaps the plain series for an adjusted Nn one of the same expiry (2025-06-02: F_BIMAS0625
    // is gone, F_BIMAS0625N1 is the nearest): the contract is the same, so no roll; the next expiry is one
    eq($V::rolls([['2025-05-29', 'F_BIMAS0625'], ['2025-05-30', 'F_BIMAS0625'], ['2025-06-02', 'F_BIMAS0625N1'], ['2025-06-03', 'F_BIMAS0625N1']]), []);
    eq($V::rolls([['2025-06-27', 'F_BIMAS0625N1'], ['2025-06-30', 'F_BIMAS0625N2'], ['2025-07-01', 'F_BIMAS0725N1'], ['2025-07-02', 'F_BIMAS0725']]), ['2025-07-01']);
    eq($V::rolls([['2025-07-31', 'F_BIMAS0725N1'], ['2025-08-01', 'F_BIMAS0825']]), ['2025-08-01']);
    // a root ending in N and digits of its own is no adjustment: F_AKSEN0124 is AKSEN's January, not AKSE's N0124
    eq($V::rolls([['2024-01-30', 'F_AKSEN0124'], ['2024-01-31', 'F_AKSEN0224']]), ['2024-01-31']);
    eq($V::rolls([['2024-01-30', 'F_AKSE0124'], ['2024-01-31', 'F_AKSEN0124']]), ['2024-01-31']);
    eq([$V::contract('F_BIMAS0625N1'), $V::contract('F_BIMAS0625N12'), $V::contract('F_AKSEN0124'), $V::contract('F_XU0301226'), $V::contract('F_ELCBASQ127')],
       ['F_BIMAS0625', 'F_BIMAS0625', 'F_AKSEN0124', 'F_XU0301226', 'F_ELCBASQ127']);
    // electricity: monthly, quarterly and yearly contracts are each their own contract
    eq($V::rolls([['2026-12-24', 'F_ELCBASY27'], ['2026-12-29', 'F_ELCBASQ127'], ['2026-12-31', 'F_ELCBAS1226']]), ['2026-12-29', '2026-12-31']);
    $h = $V::history([   // newest first, as read
        ['trade_date' => '2026-12-10', 'near_code' => 'F_THYAO1226', 'near_settle' => '320.55', 'near_chg' => '0.010561', 'spot' => '314', 'basis' => '0.02086',
         'carry' => '0.362564', 'cal_carry' => '0.349453', 'fut_oi' => '319520', 'fut_oi_change' => '6248', 'fut_value_tl' => '3003583045', 'pc_oi' => '0.329202'],
        ['trade_date' => '2026-12-09', 'near_code' => 'F_THYAO1226', 'near_settle' => 317.2, 'near_chg' => null, 'spot' => null, 'basis' => null,
         'carry' => null, 'cal_carry' => 0.3441, 'fut_oi' => 313272, 'fut_oi_change' => 2190, 'fut_value_tl' => 2411000000, 'pc_oi' => null],
    ]);
    eq($h['columns'], ['date', 'near_code', 'near_settle', 'near_chg', 'spot', 'basis', 'carry', 'cal_carry', 'fut_oi', 'fut_oi_change', 'fut_value_tl', 'pc_oi']);
    eq($h['rows'], [['2026-12-09', 'F_THYAO1226', 317.2, null, null, null, null, 0.3441, 313272, 2190, 2411000000.0, null],
                    ['2026-12-10', 'F_THYAO1226', 320.55, 0.010561, 314.0, 0.02086, 0.362564, 0.349453, 319520, 6248, 3003583045.0, 0.329202]]);
    eq($V::rolls($h['rows']), []);
    eq($V::history([]), ['columns' => $h['columns'], 'rows' => []]);
});

check('viop: totals over the asset rows', function () {
    $V = \FinSent\Controllers\ViopController::class;
    $t = $V::totals([
        ['asset' => 'XU030', 'fut_series' => 3, 'fut_traded' => 3, 'fut_volume' => 338536, 'fut_value_tl' => 46967767250.1, 'fut_oi' => 601313, 'fut_oi_change' => 1754,
         'opt_series' => 180, 'opt_traded' => 31, 'opt_with_oi' => 140, 'opt_premium_tl' => 22979550.0, 'call_oi' => 78547, 'put_oi' => 62160],
        ['asset' => 'THYAO', 'fut_series' => '3', 'fut_traded' => '3', 'fut_volume' => '93522', 'fut_value_tl' => '3003583045.2', 'fut_oi' => '319520', 'fut_oi_change' => '-6248',
         'opt_series' => '90', 'opt_traded' => '4', 'opt_with_oi' => '46', 'opt_premium_tl' => '53965', 'call_oi' => '7020', 'put_oi' => '2311'],
        ['asset' => 'ELCBAS', 'fut_series' => 4, 'fut_value_tl' => null],                       // what a row lacks counts as nothing
    ]);
    eq($t, ['assets' => 3, 'fut_series' => 10, 'fut_traded' => 6, 'fut_volume' => 432058, 'fut_value_tl' => 49971350295.3, 'fut_oi' => 920833, 'fut_oi_change' => -4494,
            'opt_series' => 270, 'opt_traded' => 35, 'opt_with_oi' => 186, 'opt_premium_tl' => 23033515.0, 'call_oi' => 85567, 'put_oi' => 64471]);
    eq($V::totals([]), ['assets' => 0, 'fut_series' => 0, 'fut_traded' => 0, 'fut_volume' => 0, 'fut_value_tl' => 0.0, 'fut_oi' => 0, 'fut_oi_change' => 0,
                        'opt_series' => 0, 'opt_traded' => 0, 'opt_with_oi' => 0, 'opt_premium_tl' => 0.0, 'call_oi' => 0, 'put_oi' => 0]);
    eq($V::totals([['opt_premium_tl' => 0.1], ['opt_premium_tl' => 0.2]])['opt_premium_tl'], 0.3);
});

check('viop: only a missing table is "not loaded yet"', function () {
    $V = \FinSent\Controllers\ViopController::class;
    $missing = new \PDOException("Table 'finsent.viop_assets' doesn't exist");
    $missing->errorInfo = ['42S02', 1146, "Table 'finsent.viop_assets' doesn't exist"];
    eq($V::asOf(fn() => throw $missing), null);
    $gone = new \PDOException('MySQL server has gone away');
    $gone->errorInfo = ['HY000', 2006, 'MySQL server has gone away'];
    $threw = null;
    try {
        $V::asOf(fn() => throw $gone);
    } catch (\PDOException $e) {
        $threw = $e;
    }
    eq($threw === $gone, true);                                                                 // never a kept "not loaded" after a lost connection
    eq([$V::asOf(fn() => ['d' => null]), $V::asOf(fn() => null), $V::asOf(fn() => ['d' => '2026-12-10'])], [null, null, '2026-12-10']);
});

check('viop: the controller reads no clock, creates no table and is the same for everyone', function () {
    $src = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Controllers\ViopController::class))->getFileName());
    eq(preg_match('/CREATE\s+TABLE|CURDATE|NOW\(\)|\btime\(|\bdate\(|Auth::|Usage::/', $src), 0);
    eq(preg_match('/Http::(query|intQuery|dateQuery)|\$_(GET|POST|SERVER|COOKIE)/', $src), 0);     // a kept answer is one per address: no parameters
});

check('viop: the assistant\'s brief is small, carries units and never says buy or sell', function () {
    $V = \FinSent\Controllers\ViopController::class;
    $T = \FinSent\Services\AgentTools::class;
    $size = fn(array $b): int => max(strlen((string) json_encode($b)), strlen((string) json_encode($b, JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION)));
    $words = fn(array $b): int => preg_match('/\b(buy|sell|al|sat|alın|satın)\b/iu', (string) json_encode(array_diff_key($b, ['instruction' => 1]), JSON_UNESCAPED_UNICODE));
    $asset = fn(string $k, string $grp, string $name, string $quote, float $settle, int $i) => [
        'asset' => $k, 'trade_date' => '2026-12-10', 'grp' => $grp, 'name' => $name, 'quote' => $quote, 'size' => 100.0, 'near_code' => "F_{$k}1226",
        'near_month' => '2026-12', 'near_expiry' => '2026-12-31', 'near_days' => 21, 'near_settle' => $settle, 'near_chg' => 0.010561 - $i / 1e4,
        'near_volume' => 90955 + $i, 'near_value_tl' => 2918839825.37 - $i, 'near_oi' => 314115, 'near_oi_change' => 6476 - $i, 'notional_tl' => $settle * 100,
        'next_code' => "F_{$k}0127", 'next_month' => '2027-01', 'next_expiry' => '2027-01-29', 'next_settle' => $settle * 1.03, 'spot' => $settle / 1.0209,
        'spot_src' => 'close', 'basis' => 0.020861, 'carry' => 0.362564, 'cal_carry' => 0.349453, 'fut_series' => 3, 'fut_traded' => 3, 'fut_volume' => 93522,
        'fut_value_tl' => 3003583045.55 * (70 - $i), 'fut_oi' => 319520 + $i, 'fut_oi_change' => -6248 + $i, 'opt_series' => 90, 'opt_traded' => 4, 'opt_with_oi' => 46,
        'call_volume' => 93, 'put_volume' => 10, 'call_oi' => 7020 + 10 * $i, 'put_oi' => 2311, 'opt_premium_tl' => 53965.5, 'pc_oi' => 0.329202, 'pc_volume' => null,
        'opt_expiry' => '2026-12-31', 'call_top_strike' => 370.25, 'put_top_strike' => 310.75, 'updated_at' => '2026-12-10 20:26:41'];
    $names = ['XU030' => ['endeks', 'BIST 30', 'puan', 13893.0], 'XLBNK' => ['endeks', 'BIST Likit Banka', 'puan', 15880.0], 'USDTRY' => ['doviz', 'Dolar/TL', 'TL', 51.974],
              'EURTRY' => ['doviz', 'Euro/TL', 'TL', 60.112], 'XAUTRY' => ['maden', 'Gram altın', 'TL', 6295.2], 'XAUUSD' => ['maden', 'Ons altın', 'USD', 3768.5],
              'XAGUSD' => ['maden', 'Ons gümüş', 'USD', 50.315]];
    $assets = [];
    $i = 0;
    foreach ($names as $k => [$grp, $name, $quote, $settle]) {
        $assets[] = $asset($k, $grp, $name, $quote, $settle, $i++);
    }
    for ($j = 0; $j < 47; $j++) {
        $k = 'HS' . chr(65 + intdiv($j, 26)) . chr(65 + $j % 26) . 'Q';
        $assets[] = $asset($k, 'pay', $k, 'TL', 320.55 + $j, $i++);
    }
    for ($j = 0; $j < 14; $j++) {
        $assets[] = $asset("TRT1311{$j}T14", 'diger', "Devlet tahvili TRT1311{$j}T14", 'TL', 98.765, $i++);
    }
    $curve = [];
    for ($j = 0; $j < 16; $j++) {
        $curve[] = ['code' => 'F_USDTRY' . sprintf('%02d', $j % 12 + 1) . '27', 'contract_month' => '2027-' . sprintf('%02d', $j % 12 + 1), 'expiry' => '2027-01-29',
                    'days' => 21 + 30 * $j, 'tenor' => $j + 1, 'settle' => 51.974 + $j * 1.3, 'chg' => -0.000192, 'volume' => 71960 - $j, 'oi' => 2761061 - $j,
                    'oi_change' => -2753, 'basis' => 0.017245 * ($j + 1), 'carry' => 0.299736, 'cal_carry' => $j ? 0.314813 : null];
    }
    $overview = ['ready' => true, 'as_of' => '2026-12-10', 'updated_at' => '2026-12-10 20:26:41', 'totals' => $V::totals($assets), 'assets' => $assets,
                 'curves' => ['USDTRY' => $curve, 'XU030' => [], 'XAUTRY' => [], 'XAUUSD' => [], 'XAGUSD' => []], 'source' => $V::SOURCE, 'note' => $V::NOTE, 'risk' => $V::RISK];
    eq(count($assets), 68);
    $b = $T::viopBrief($overview, false);
    eq($size($b) < 8000, true, 'overview bytes ' . $size($b));
    eq([$b['as_of'], $b['source'], count($b['main_contracts']['rows']), count($b['usdtry_curve']['rows']), count($b['stock_futures_by_value']['rows']),
        count($b['options_by_open_interest']['rows'])], ['2026-12-10', 'Borsa İstanbul VİOP günlük bülteni', 7, 16, 15, 10]);   // a whole session fits uncut
    $main = array_combine($b['main_contracts']['columns'], $b['main_contracts']['rows'][0]);
    eq([$main['underlying'], $main['basis_percent'], $main['annual_carry_percent'], $main['change_percent'], $main['traded_value_tl']],
       ['XU030', 2.09, 36.26, 1.06, 210250813189]);
    eq(array_column($b['main_contracts']['rows'], 0), $V::MAIN);
    eq($b['stock_futures_by_value']['rows'][0][0], 'HSAAQ');                                     // the largest traded value first
    eq(in_array('put_call_oi_ratio', $b['options_by_open_interest']['columns'], true), true);
    eq([$b['totals']['futures_open_interest_contracts'], is_int($b['totals']['futures_traded_value_tl'])], [$overview['totals']['fut_oi'], true]);
    eq(str_contains($b['instruction'], 'leveraged') && str_contains($b['instruction'], 'Never frame anything as a buy or sell call'), true);
    eq($words($b), 0);
    // one underlying: 16 standard and 8 flexible series, three expiries of 60 strikes, two years of history
    $show = ['ready' => true, 'as_of' => '2026-12-10', 'last_day' => '2026-12-10', 'current' => true, 'asset' => $assets[2], 'futures' => [], 'options' => null,
             'history' => null, 'rolls' => [], 'source' => $V::SOURCE, 'note' => $V::NOTE, 'risk' => $V::RISK];
    for ($j = 0; $j < 24; $j++) {
        $flex = $j >= 16;
        $show['futures'][] = ['code' => $flex ? "TM_F_USDTRY{$j}1226" : "F_USDTRY{$j}27", 'contract_month' => $flex ? null : '2027-01', 'expiry' => '2027-01-29',
                              'days' => 21 + $j, 'tenor' => $flex ? null : $j + 1, 'flex' => $flex, 'adj' => 0, 'settle' => 51.974 + $j, 'prev_settle' => 51.984,
                              'chg' => -0.000192, 'low' => 51.9, 'high' => 52.1, 'volume' => 71960, 'trades' => 4321, 'value_tl' => 3740000000.55, 'oi' => 2761061,
                              'oi_change' => -2753, 'basis' => $flex ? null : 0.017245, 'carry' => $flex ? null : 0.299736, 'cal_carry' => $j ? 0.314813 : null];
    }
    $rows = [];
    foreach (['2026-12-31', '2027-01-29', '2027-02-26'] as $n => $expiry) {
        for ($j = 0; $j < 60; $j++) {
            foreach (['C', 'P'] as $cp) {
                $rows[] = ['code' => "O_USDTRYKE{$n}{$cp}{$j}", 'expiry' => $expiry, 'days' => 21 + 30 * $n, 'cp' => $cp, 'strike' => 45.0 + $j * 0.25, 'flex' => 0, 'adj' => 0,
                           'settle' => 0.4099 + $j / 100, 'prev_settle' => 0.4, 'volume' => $j * 3, 'premium_tl' => 1234.5, 'oi' => 1000 + 37 * $j % 900, 'oi_change' => -20];
            }
        }
    }
    $show['options'] = ['day' => '2026-12-10', 'expiries' => $V::chain($rows)];
    $hist = [];
    for ($j = 0; $j < 520; $j++) {
        $hist[] = ['trade_date' => sprintf('2026-%02d-%02d', 12 - intdiv($j, 28) % 12, 28 - $j % 28), 'near_code' => 'F_USDTRY1226', 'near_settle' => 51.974 - $j / 100,
                   'near_chg' => -0.000192, 'spot' => 51.0929, 'basis' => 0.017245, 'carry' => 0.299736, 'cal_carry' => 0.314813, 'fut_oi' => 2761061 + $j,
                   'fut_oi_change' => -2753, 'fut_value_tl' => 3740000000.55, 'pc_oi' => 0.5];
    }
    $show['history'] = $V::history($hist);
    eq([count($show['history']['rows']), count($show['options']['expiries']), count($show['options']['expiries'][0]['strikes'])], [520, 3, 60]);
    $b = $T::viopBrief($show, true);
    eq($size($b) < 8000, true, 'one underlying bytes ' . $size($b));
    eq([$b['underlying'], $b['name'], $b['quote_unit'], $b['last_session'], $b['current']], ['USDTRY', 'Dolar/TL', 'TL', '2026-12-10', true]);
    eq([count($b['futures']['rows']), $b['flexible_not_listed'], $b['futures']['rows'][0][3], $b['futures']['rows'][19][3]], [20, 4, false, true]);  // standard first
    eq([$b['near']['basis_percent'], $b['near']['annual_carry_percent'], $b['calendar_spread_annual_percent']], [2.09, 36.26, 34.95]);
    eq(in_array('basis_percent', $b['futures']['columns'], true) && in_array('basis_percent', $b['history_last_20']['columns'], true), true);
    eq([count($b['options']['expiries']), $b['options']['session'], $b['options']['put_call_oi_ratio']], [3, '2026-12-10', 0.33]);
    $calls = $b['options']['expiries'][0]['calls_by_oi'];
    eq(count($calls['rows']), 6);
    $oi = array_column($calls['rows'], array_search('open_interest', $calls['columns'], true));
    eq($oi, array_values(array_reverse(array_values((function (array $x) { sort($x); return $x; })($oi)))));   // the most open interest first
    eq([count($b['history_last_20']['rows']), $b['history_last_20']['rows'][19][0]], [20, $show['history']['rows'][519][0]]);    // the newest twenty
    eq(str_contains($b['instruction'], 'leveraged'), true);
    eq($words($b), 0);
    // whatever the data, the answer stays small: the longest lists lose rows first
    $big = $show;
    $big['asset']['name'] = str_repeat('Çok uzun bir dayanak adı ', 2);
    $long = [];
    for ($j = 0; $j < 60; $j++) {
        $long[] = ['code' => 'F_TRT131130T14_' . str_repeat('9', 60) . $j, 'expiry' => '2027-03-31', 'days' => 100, 'flex' => false, 'settle' => 55.123456789,
                   'chg' => 0.123456, 'volume' => 123456789, 'oi' => 987654321, 'oi_change' => -123456789, 'basis' => 0.0123456, 'carry' => 0.0456789];
    }
    $big['futures'] = array_merge($long, $show['futures']);
    usort($big['futures'], fn($x, $y) => (int) $y['flex'] <=> (int) $x['flex']);                 // flexible first: the brief puts the standard ones back in front
    $b = $T::viopBrief($big, true);
    eq($size($b) < 8000, true, 'big bytes ' . $size($b));
    eq([count($b['futures']['rows']) >= 3, count($b['futures']['rows']) < 20, $b['futures']['rows'][0][3], $b['flexible_not_listed'], $b['futures']['rows'][0][4]],
       [true, true, false, 8, 55.1235]);                                                       // cut from the end; prices lose float noise
    eq($T::viopBrief(['ready' => true, 'as_of' => null, 'assets' => [], 'curves' => [], 'totals' => []], false)['main_contracts']['rows'], []);
    eq($T::viopBrief(['ready' => true, 'as_of' => '2026-12-10', 'asset' => ['asset' => 'XAUUSD', 'opt_series' => 0], 'futures' => [], 'options' => null,
                      'history' => ['columns' => [], 'rows' => []]], true)['options'], null);    // no options at all: null
});

check('viop: routes kept, tool defined, page openable, wired in the browser', function () {
    $V = \FinSent\Controllers\ViopController::class;
    $P = \FinSent\Services\AgentPlans::class;
    $routes = array_column(\FinSent\Routes::build()->routes(), null, 'pattern');
    eq([$routes['/api/viop']['shared'], $routes['/api/viop']['method'], $routes['/api/viop']['handler']], [true, 'GET', [$V, 'overview']]);
    eq([$routes['/api/viop/{symbol}']['shared'], $routes['/api/viop/{symbol}']['method'], $routes['/api/viop/{symbol}']['handler']], [true, 'GET', [$V, 'show']]);
    $tools = array_column(array_filter(\FinSent\Services\AgentTools::definitions(), fn($t) => isset($t['name'])), null, 'name');
    eq(isset($tools['get_viop']), true);
    eq($tools['get_viop']['parameters']['required'], []);
    eq(array_keys((array) $tools['get_viop']['parameters']['properties']), ['symbol']);
    eq(str_contains($tools['open_app_page']['description'], 'viop ('), true);
    eq(in_array('viop', $P::PAGES, true), true);
    eq($P::page(['page' => 'viop', 'symbol' => 'bist30'])['opened'], '#/viop/XU030');
    eq($P::page(['page' => 'viop', 'symbol' => 'opsiyon'])['opened'], '#/viop/opsiyon');
    eq($P::page(['page' => 'viop', 'symbol' => ' thyao '])['opened'], '#/viop/THYAO');
    eq([$P::page(['page' => 'viop'])['opened'], $P::page(['page' => 'viop', 'symbol' => 'F_XU0301226'])['opened']], ['#/viop', '#/viop']);
    eq($P::page(['page' => 'viop', 'market' => 'us'])['_event'], ['type' => 'nav', 'hash' => '#/viop', 'market' => null]);   // the page switches to Borsa İstanbul itself
    $pub = dirname(__DIR__, 2) . '/public';
    eq(str_contains((string) @file_get_contents("$pub/assets/agent.js"), "get_viop: 'VİOP verileri'"), true, 'agent.js');
    eq(str_contains((string) @file_get_contents("$pub/app.html"), '/assets/viop.js'), true, 'app.html');
    $m = [];
    preg_match('/const PAGES = \[([^\]]*)\]/', (string) @file_get_contents("$pub/assets/agent-plan.js"), $m);
    preg_match_all("/'([a-z]+)'/", $m[1] ?? '', $js);
    eq(in_array('viop', $js[1], true), true, 'agent-plan.js PAGES');
    eq($js[1], $P::PAGES, 'agent-plan.js PAGES');                                                  // the browser opens what the server offers
    $tools = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Services\AgentTools::class))->getFileName());
    eq([str_contains($tools, 'finsent-catalog-tr4.json'), str_contains($tools, "'opsiyon ve vadeli işlemler'")], [true, false]);
    $system = (string) (new \ReflectionClassConstant(\FinSent\Controllers\AgentController::class, 'SYSTEM'))->getValue();
    eq([str_contains($system, 'get_viop'), str_contains($system, 'emir defteri, opsiyon')], [true, false]);
    eq([str_contains($system, 'valör'), str_contains($system, 'stopaj'), str_contains($system, 'ezberden yazma')], [true, true, true]);   // what moving money costs
});

check('viop: the note says end of day, no advice, and the risk names leverage', function () {
    $V = \FinSent\Controllers\ViopController::class;
    eq([str_contains($V::NOTE, 'gün sonu'), str_contains($V::NOTE, 'yatırım tavsiyesi değildir'), str_contains($V::RISK, 'kaldıraçlı')], [true, true, true]);
    eq([str_contains($V::RISK, 'teminatı aşabilir'), str_starts_with($V::SOURCE['url'], 'https://www.borsaistanbul.com/'), $V::SOURCE['name']],
       [true, true, 'Borsa İstanbul VİOP günlük bülteni']);
    eq(array_intersect($V::CURVES, $V::MAIN), ['USDTRY', 'XU030', 'XAUTRY', 'XAUUSD', 'XAGUSD']);
});

check('viop: the controller reads the columns schema.sql has', function () {
    $schema = (string) @file_get_contents(dirname(__DIR__, 2) . '/sql/schema.sql');
    $columns = function (string $table) use ($schema): array {
        if (!preg_match('/CREATE TABLE IF NOT EXISTS ' . $table . ' \((.*?)\n\) ENGINE/s', $schema, $m)) {
            throw new \RuntimeException("$table is not in schema.sql");
        }
        $out = [];
        foreach (explode("\n", $m[1]) as $line) {
            if (preg_match('/^\s+([a-z_]+)\s+[A-Z]/', $line, $c) && !in_array($c[1], ['PRIMARY', 'KEY', 'UNIQUE'], true)) {
                $out[] = $c[1];
            }
        }
        return $out;
    };
    $C = \FinSent\Controllers\ViopController::class;
    $const = fn(string $name) => (new \ReflectionClassConstant($C, $name))->getValue();
    $assets = array_values(array_diff($columns('viop_assets'), ['digest']));
    eq(explode(', ', $const('ASSET_COLS')), $assets, 'ASSET_COLS');
    eq(array_keys($const('ASSET_TYPES')), $assets, 'ASSET_TYPES');
    $futures = array_values(array_diff($columns('viop_futures'), ['asset', 'trade_date']));
    eq(explode(', ', $const('FUTURES_COLS')), $futures, 'FUTURES_COLS');
    eq(array_keys($const('FUTURES_TYPES')), $futures, 'FUTURES_TYPES');
    // every column a query names in the source is in its table
    $src = (string) file_get_contents((string) (new \ReflectionClass($C))->getFileName());
    preg_match_all('/SELECT ([a-z_, \n]+?)\s+FROM (viop_[a-z]+)/', $src, $q, PREG_SET_ORDER);
    eq(count($q) >= 3, true, 'queries found');                                               // the curve, the history, the chain (the rest read the constants above)
    foreach ($q as [, $list, $table]) {
        $missing = array_diff(array_map('trim', explode(',', $list)), $columns($table));
        eq(array_values($missing), [], $table);
    }
});

check('bots: the real network is the owner\'s by default, and closed by a setting', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    $was = [getenv('FINSENT_BINANCE_LIVE'), getenv('FINSENT_BINANCE_LIVE_MAX_USDT')];
    try {
        $guest = 'Gerçek Binance hesabı bu paylaşılan kopyada yalnızca uygulamanın sahibine açık. Aynı botları ve emirleri deneme ağında (testnet) sahte parayla çalıştırabilirsin.';
        $off = 'Gerçek Binance hesabı bu kurulumda kapalı. Deneme ağını (testnet) kullanabilirsin.';
        eq([$T::liveRefusal(true, 'owner'), $T::liveRefusal(false, 'owner')], ['', $guest]);
        eq([$T::liveRefusal(true, 'all'), $T::liveRefusal(false, 'all')], ['', '']);
        eq([$T::liveRefusal(true, 'off'), $T::liveRefusal(false, 'off')], [$off, $off]);
        eq([$T::liveRefusal(true, 'hepsi'), $T::liveRefusal(false, 'hepsi')], ['', $guest]);          // an unknown setting counts as owner
        eq($T::liveFilterSql('all'), '');
        eq($T::liveFilterSql('owner'), " AND (k.network <> 'live' OR b.owner = '')");
        eq($T::liveFilterSql('off', 'bb', 'kk'), " AND kk.network <> 'live'");
        eq($T::liveFilterSql('nonsense'), " AND (k.network <> 'live' OR b.owner = '')");
        putenv('FINSENT_BINANCE_LIVE');
        putenv('FINSENT_BINANCE_LIVE_MAX_USDT');
        eq([$T::liveSetting(), $T::liveMaxUsdt()], ['owner', 100.0]);
        putenv('FINSENT_BINANCE_LIVE= OFF ');
        putenv('FINSENT_BINANCE_LIVE_MAX_USDT=250');
        eq([$T::liveSetting(), $T::liveMaxUsdt()], ['off', 250.0]);
        putenv('FINSENT_BINANCE_LIVE=yes');
        putenv('FINSENT_BINANCE_LIVE_MAX_USDT=-5');
        eq([$T::liveSetting(), $T::liveMaxUsdt()], ['owner', 100.0]);
    } finally {
        putenv('FINSENT_BINANCE_LIVE' . ($was[0] === false ? '' : '=' . $was[0]));
        putenv('FINSENT_BINANCE_LIVE_MAX_USDT' . ($was[1] === false ? '' : '=' . $was[1]));
    }
    $threw = false;
    try {
        $T::liveFilterSql('owner', 'b; DROP');
    } catch (\InvalidArgumentException) {
        $threw = true;
    }
    eq($threw, true);
});

check('bots: the gain is measured from the starting budget, also after a resume moved the stop-loss base', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    eq($T::startBudget(['budget_usdt' => 85.0, 'initial_budget_usdt' => 100.0]), 100.0);
    eq($T::startBudget(['budget_usdt' => 85.0, 'initial_budget_usdt' => null]), 85.0);         // a bot made before the column
    eq($T::startBudget(['budget_usdt' => '50', 'initial_budget_usdt' => '0']), 50.0);
    // stopped at -15 % and resumed with 85 USDT of cash: the page still says -15 %, not 0
    $marks = [['at' => '2026-12-01T00:00:00Z', 'value' => 100.0, 'prices' => ['BTCUSDT' => 100.0]],
              ['at' => '2026-12-02T00:00:00Z', 'value' => 85.0, 'prices' => ['BTCUSDT' => 85.0]],
              ['at' => '2026-12-03T00:00:00Z', 'value' => 85.0, 'prices' => ['BTCUSDT' => 90.0]]];
    $bot = ['budget_usdt' => 85.0, 'initial_budget_usdt' => 100.0];
    $p = $T::performance($marks, $T::startBudget($bot), ['BTCUSDT']);
    eq([$p['pnl'], $p['pnl_pct'], $p['hold_pct']], [-15.0, -15.0, -10.0]);
    eq($T::stopHit(80.0, (float) $bot['budget_usdt'], 10.0), false);                           // the stop is still measured from 85
    eq($T::stopHit(76.0, (float) $bot['budget_usdt'], 10.0), true);
    // the resume keeps the starting budget before budget_usdt moves (the assignments run left to right)
    $x = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Controllers\ExchangeController::class))->getFileName());
    eq(str_contains($x, "initial_budget_usdt = COALESCE(initial_budget_usdt, budget_usdt), budget_usdt = cash_usdt"), true);
    eq(substr_count($x, 'TradeBots::startBudget('), 2);                                         // overview and history
});

check('bots: coins sold outside the bot are taken off its books, shared fairly between the bots of a key', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    // nothing missing (or more: the person's own coins): unchanged
    eq($T::reconcile(['BTCUSDT' => 0.01], ['BTCUSDT' => 0.05], []), ['held' => ['BTCUSDT' => 0.01], 'cut' => [], 'ratio' => []]);
    eq($T::reconcile(['BTCUSDT' => 0.01], ['BTCUSDT' => 0.0099999999], [])['cut'], []);           // rounding is not a sale
    // sold by hand: the bot has nothing left of it
    eq($T::reconcile(['BTCUSDT' => 0.01, 'ETHUSDT' => 1.0], ['BTCUSDT' => 0.0, 'ETHUSDT' => 1.0], []),
       ['held' => ['BTCUSDT' => 0.0, 'ETHUSDT' => 1.0], 'cut' => ['BTCUSDT' => [0.01, 0.0]], 'ratio' => ['BTCUSDT' => 0.0]]);
    // two bots claim 3 ETH, the account has 1.5: each keeps half of its claim
    $r = $T::reconcile(['ETHUSDT' => 1.0], ['ETHUSDT' => 1.5], ['ETHUSDT' => 2.0]);
    eq([round($r['held']['ETHUSDT'], 8), array_keys($r['cut'])], [0.5, ['ETHUSDT']]);
    // a coin another bot is trading right now, or one the account answer does not mention, is left for later
    eq($T::reconcile(['ETHUSDT' => 1.0], ['ETHUSDT' => 0.2], ['ETHUSDT' => 1.0], ['ETHUSDT'])['cut'], []);
    eq($T::reconcile(['ETHUSDT' => 1.0], [], [])['cut'], []);
    eq($T::balancesOf(['balances' => [['asset' => 'BTC', 'free' => '0.5', 'locked' => '0.25'], ['asset' => 'USDT', 'free' => '10', 'locked' => '0']]]),
       [['BTC' => 0.5, 'USDT' => 10.0], ['BTC' => 0.75, 'USDT' => 10.0]]);
    eq($T::balancesOf(['balances' => []]), [[], []]);                                           // an account with no coins at all
    // an answer without a list of balances (Binance::call() gives [] for an empty or HTML body) is refused, not read as "nothing"
    foreach ([[], ['code' => 0], ['balances' => null]] as $bad) {
        $threw = false;
        try {
            $T::balancesOf($bad);
        } catch (\FinSent\Services\BinanceError $e) {
            $threw = str_contains($e->getMessage(), 'bakiye listesi yok');
        }
        eq($threw, true);
    }
    // two bots share a coin: whichever syncs first cuts both from the uncut claims (1 and 2 of 1.5 ETH), so the shares
    // add up to what the account has, and the other bot's later sync finds nothing to change
    $a = $T::reconcile(['ETHUSDT' => 1.0], ['ETHUSDT' => 1.5], ['ETHUSDT' => 2.0]);
    $b = 2.0 * $a['ratio']['ETHUSDT'];
    eq([round($a['held']['ETHUSDT'], 8), round($b, 8), round($a['held']['ETHUSDT'] + $b, 8)], [0.5, 1.0, 1.5]);
    eq($T::reconcile(['ETHUSDT' => $b], ['ETHUSDT' => 1.5], ['ETHUSDT' => $a['held']['ETHUSDT']])['cut'], []);
    eq(str_contains($src = (string) file_get_contents((string) (new \ReflectionClass($T))->getFileName()),
        '$to = $id === $botId ? $now : $q * $r[\'ratio\'][$sym];'), true);
    // a daily bot takes its lease around its rebalance: the other bots see its coins as busy meanwhile
    $run = substr($src, strpos($src, 'public static function runOne('), 4000);
    eq(strpos($run, 'self::lease($botId, false)') < strpos($run, 'self::rebalance($bot, $targets, "s$signalId")'), true);
    eq(str_contains($run, 'self::release($botId);'), true);
    // the correction keeps a stop-loss line's start, so a resume still moves the stop-loss base to the cash
    $stop = 'Zarar durdur: botun değeri 80,00 USDT, sınır 85,00 USDT. Coinler satıldı, bot duraklatıldı (1 satış olmadı: elle kontrol et).';
    $fix = 'Botun coinlerinin bir kısmı hesapta yok (elle ya da Binance\'te satılmış olabilir); bot kendi payını hesaptakine göre düzeltti: ETH hesapta yok.';
    $line = $T::statusWithCorrection($stop, $fix);
    eq([str_starts_with($line, 'Zarar durdur'), str_ends_with($line, $fix), str_contains($line, '(1 satış olmadı')], [true, true, true]);
    eq(substr_count($T::statusWithCorrection($line, $fix), 'Botun coinlerinin'), 1);                // an older correction gives way
    eq($T::statusWithCorrection('Son sinyal: 2 emir verildi.', $fix), $fix);
    eq($T::statusWithCorrection(null, $fix), $fix);
    eq(mb_strlen($T::statusWithCorrection(str_repeat('Zarar durdur ', 40), $fix)) <= 400, true);
    eq(str_starts_with($T::statusWithCorrection(str_repeat('Zarar durdur ', 40), $fix), 'Zarar durdur'), true);
    $x = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Controllers\ExchangeController::class))->getFileName());
    eq(str_contains($x, "\$rebase = str_starts_with((string) \$bot['last_status'], 'Zarar durdur')"), true);
    eq(str_contains($src, 'self::note($id, self::statusWithCorrection($old, self::$corrected[$id]));'), true);
    // a sale by hand leaves the bots' coins unless told otherwise
    $X = \FinSent\Controllers\ExchangeController::class;
    eq([$X::manualFree(1.0, 0.4, false), $X::manualFree(0.3, 0.4, false), $X::manualFree(0.3, 0.4, true), $X::manualFree(1.0, 0.0, false)], [0.6, 0.0, 0.3, 1.0]);
    $t = $X::botCoinsText('ETH', [['name' => 'Grok · ETH', 'qty' => 0.25]]);
    eq([str_contains($t, '"Grok · ETH" 0,25 ETH tutuyor'), str_contains($t, 'Hepsini sat')], [true, true]);
    // every path that trades a bot reads its coins against the account first
    $src = (string) file_get_contents((string) (new \ReflectionClass($T))->getFileName());
    eq(str_contains($src, '[$held, $free] = self::syncHeld($bot, $client);'), true);           // liveTrade, before the stop-loss check
    eq(str_contains($src, '[$held, $free] = $free !== null ? [self::held($botId), $free] : self::syncHeld($bot, $client);'), true);
});

check('bots: the bars the gate kept from Grok are runs between its decisions, not decisions', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    $d = fn(string $at) => ['at' => $at, 'targets' => [], 'reason' => 'r'];
    $out = $T::withGates([$d('2026-12-18T10:00:05.100Z'), $d('2026-12-18T08:00:05Z')],
        ['2026-12-18T09:00:04.000Z', '2026-12-18T11:00:04Z', '2026-12-18T09:15:04.500Z', '2026-12-18T07:00:00Z', '2026-12-18T10:30:00Z']);
    eq(array_map(fn($r) => [$r['kind'], $r['at'], $r['from'] ?? null, $r['n'] ?? null], $out), [
        ['gate', '2026-12-18T11:00:04Z', '2026-12-18T10:30:00Z', 2],
        ['ai', '2026-12-18T10:00:05.100Z', null, null],
        ['gate', '2026-12-18T09:15:04.500Z', '2026-12-18T09:00:04.000Z', 2],
        ['ai', '2026-12-18T08:00:05Z', null, null],
        ['gate', '2026-12-18T07:00:00Z', '2026-12-18T07:00:00Z', 1]]);
    eq($T::withGates([], []), []);
    eq(array_column($T::withGates([$d('2026-12-18T10:00:00Z')], []), 'kind'), ['ai']);
    // same second: milliseconds count
    eq(array_column($T::withGates([$d('2026-12-18T10:00:00.500Z')], ['2026-12-18T10:00:00Z']), 'kind'), ['ai', 'gate']);
});

check('bots: a key that can trade futures, margin or options is refused; a spot key is not', function (): void {
    $T = \FinSent\Services\TradeBots::class;
    $spot = ['enableReading' => true, 'enableSpotAndMarginTrading' => true, 'enableWithdrawals' => false];
    eq($T::refuseKey($spot), '');
    foreach (['enableFutures', 'enableMargin', 'enableVanillaOptions', 'enablePortfolioMarginTrading'] as $f) {
        eq(str_contains($T::refuseKey($spot + [$f => true]), 'vadeli işlem, marjin ya da opsiyon'), true, $f);
        eq($T::refuseKey($spot + [$f => false]), '', $f);
    }
});

check('bots: on the real network live and AI bots need a stop-loss and a budget under the cap; a daily bot has none', function (): void {
    $X = \FinSent\Controllers\ExchangeController::class;
    $was = getenv('FINSENT_BINANCE_LIVE_MAX_USDT');
    try {
        putenv('FINSENT_BINANCE_LIVE_MAX_USDT');
        $strat = ['id' => 7, 'name' => 'RSI', 'config' => json_encode(['symbols' => ['BTCUSDT'], 'timeframe' => '1d'])];
        $base = ['budget_usdt' => 100, 'max_order_usdt' => 50];
        eq($X::botInput($base + ['stop_loss_pct' => 15], $strat, 0, 0)['stop_loss_pct'], null);               // a daily bot's would never be checked
        eq($X::botInput($base + ['stop_loss_pct' => 95], $strat, 0, 0, 'live')['stop_loss_pct'], null);       // nor refused
        throwsHttp(fn() => $X::botInput($base + ['mode' => 'live', 'interval' => '1m'], $strat, 0, 0, 'live'), 400);
        $prompt = 'Fiyat 20 günlük ortalamanın üstündeyse al; altına inerse sat, riski küçük tut.';
        throwsHttp(fn() => $X::botInput($base + ['mode' => 'ai', 'interval' => '15m', 'symbols' => 'BTC', 'prompt' => $prompt], null, 0, 0, 'live'), 400);
        eq($X::botInput($base + ['mode' => 'live', 'interval' => '1m', 'stop_loss_pct' => 10], $strat, 0, 0, 'live')['stop_loss_pct'], 10.0);
        eq($X::botInput($base + ['mode' => 'live', 'interval' => '1m'], $strat, 0, 0)['stop_loss_pct'], null);   // the testnet as before
        $over = ['budget_usdt' => 101, 'max_order_usdt' => 50, 'mode' => 'live', 'interval' => '1m', 'stop_loss_pct' => 10];
        try {
            $X::botInput($over, $strat, 0, 0, 'live');
            throw new \RuntimeException('expected HttpError');
        } catch (\FinSent\HttpError $e) {
            eq([$e->status, $e->getMessage()], [400, 'Gerçek hesapta bu kurulumda en çok 100 USDT ile işlem yapılabilir (FINSENT_BINANCE_LIVE_MAX_USDT).']);
        }
        eq($X::botInput($over, $strat, 0, 0)['budget'], 101.0);
        eq([$X::recentEnough(1000, 2800), $X::recentEnough(1000, 2801)], [true, false]);
    } finally {
        putenv('FINSENT_BINANCE_LIVE_MAX_USDT' . ($was === false ? '' : '=' . $was));
    }
});

check('quote: a cache file that is empty or half written is a miss; the last price known, marked stale', function (): void {
    $M = \FinSent\Controllers\MarketController::class;
    $f = tempnam(sys_get_temp_dir(), 'fxq');
    try {
        file_put_contents($f, '');
        eq($M::readJson($f), null);
        file_put_contents($f, '{"a":');
        eq($M::readJson($f), null);
        $M::writeJson($f, ['a' => 'ş']);
        eq($M::readJson($f), ['a' => 'ş']);
        eq($M::readJson($f . '.nope'), null);
    } finally {
        @unlink($f);
    }
    $keys = ['symbol', 'price', 'previous_close', 'change_pct', 'day_high', 'day_low', 'volume', 'market_time', 'name', 'source', 'intraday', 'cached',
             'stale', 'stale_from', 'as_of'];
    $live = $M::fromLive(['price' => '312.5', 'prev_close' => '310', 'change_pct' => 0.8, 'day_high' => '315', 'day_low' => '309', 'volume' => null,
                          'bar_time' => '2026-12-15 14:30:00'], 'THYAO');
    eq(array_keys($live), $keys);
    eq([$live['price'], $live['stale'], $live['stale_from'], $live['market_time'], $live['as_of'], $live['intraday']],
       [312.5, true, 'live', '2026-12-15T14:30:00+03:00', '2026-12-15T14:30:00+03:00', []]);
    $close = $M::fromClose(['trade_date' => '2026-12-12', 'close' => '101', 'high' => '102', 'low' => '99', 'pct_change' => 0.01], 'THYAO');
    eq(array_keys($close), $keys);
    eq([$close['market_time'], $close['as_of'], $close['stale_from'], $close['change_pct'], $close['previous_close'], $close['source']],
       [null, '2026-12-12', 'close', 1.0, 100.0, 'Günlük kapanış']);                       // market_daily.pct_change is a fraction; the quote's is percent
    eq($M::fromClose(['trade_date' => '2026-12-12', 'close' => '5', 'high' => null, 'low' => null, 'pct_change' => null], 'X')['previous_close'], null);
    $kept = $M::fromCache(['symbol' => 'THYAO', 'price' => 311.0, 'market_time' => '2026-12-15T14:45:00+03:00', 'source' => 'Yahoo Finance (gecikmeli)',
                           'intraday' => [['t' => 'x', 'p' => 1]]], 'THYAO');
    eq(array_keys($kept), $keys);
    eq([$kept['stale_from'], $kept['as_of'], $kept['cached'], $kept['intraday']], ['cache', '2026-12-15T14:45:00+03:00', true, [['t' => 'x', 'p' => 1]]]);
    eq($M::newer($kept, $live)['stale_from'], 'cache');                                    // 14:45 is after 14:30
    eq($M::newer($live, $kept)['stale_from'], 'cache');
    eq($M::newer(null, $live)['stale_from'], 'live');
    eq($M::newer(null, null), null);
    eq([$M::downSeconds('429'), $M::downSeconds('418'), $M::downSeconds('')], [300, 300, 60]);
});

check('http: encode throws on INF/NaN and mends cut UTF-8; str and finite read body fields strictly', function () {
    foreach ([NAN, INF, ['w' => -INF]] as $bad) {
        try {
            \FinSent\Http::encode($bad);
            throw new \RuntimeException('expected JsonException');
        } catch (\JsonException) {
        }
    }
    eq(\FinSent\Http::encode(['t' => "ab\xC3"]), '{"t":"ab' . "\u{FFFD}" . '"}');           // a character cut in half: replaced, not an empty answer
    eq(\FinSent\Http::encode(['x' => 1.0, 'u' => 'a/ş']), '{"x":1.0,"u":"a/ş"}');
    $S = fn(array $b, string $k, ...$rest) => \FinSent\Http::str($b, $k, ...$rest);
    eq($S(['text' => 'merhaba'], 'text'), 'merhaba');
    eq($S(['symbol' => 1234], 'symbol'), '1234');
    eq($S([], 'side', 'buy'), 'buy');
    eq($S(['note' => null], 'note'), '');
    foreach ([['x'], ['a' => 1], true, false] as $bad) {
        throwsHttp(fn() => $S(['text' => $bad], 'text'), 400);                           // (string) would have made "Array" or "1"
    }
    throwsHttp(fn() => $S(['name' => str_repeat('ş', 11)], 'name', '', 10), 400);
    eq($S(['name' => str_repeat('ş', 10)], 'name', '', 10), str_repeat('ş', 10));
    eq([\FinSent\Http::finite('1.5'), \FinSent\Http::finite(2), \FinSent\Http::finite('1e400'), \FinSent\Http::finite('x'), \FinSent\Http::finite(null)],
       [1.5, 2.0, null, null, null]);
});

check('cache: an answer is kept only when its handler read every parameter; the table is pruned to 90 % in one go', function () {
    $C = \FinSent\Cache::class;
    eq($C::unread([], []), []);
    eq($C::unread(['range' => '1y', 'interval' => '1d'], ['range' => true, 'interval' => true, 'currency' => true]), []);
    eq($C::unread(['x' => '1'], []), ['x']);                                                 // /api/overview?x=1: served, never kept
    eq($C::unread(['limit' => '25', 'junk' => '2'], ['limit' => true, 'offset' => true]), ['junk']);
    eq($C::unread([0 => 'a'], []), ['0']);
    eq([$C::overflow(0), $C::overflow(5000), $C::overflow(5001), $C::overflow(30000)], [0, 0, 501, 25500]);
    // the handlers read through Http, which notes each name
    \FinSent\Http::$read = [];
    $_GET = ['limit' => '5'];
    \FinSent\Http::intQuery('limit', 1, 1, 10);
    \FinSent\Http::dateQuery('from');
    eq(array_keys(\FinSent\Http::$read), ['limit', 'from']);
    $_GET = [];
});

check('schema: work runs once per server and database, and again after a failure', function () {
    $name = 'test_' . bin2hex(random_bytes(4));
    $file = __FILE__;
    $mark = \FinSent\Schema::mark($name, $file);
    try {
        $runs = 0;
        try {
            \FinSent\Schema::once($name, $file, function () use (&$runs): void {
                $runs++;
                throw new \RuntimeException('database away');
            });
        } catch (\RuntimeException) {
        }
        eq([is_file($mark), $runs], [false, 1]);                                            // failed: no marker, so the next request tries again
        \FinSent\Schema::once($name, $file, function () use (&$runs): void {
            $runs++;
        });
        \FinSent\Schema::once($name, $file, function () use (&$runs): void {
            $runs++;
        });
        eq([is_file($mark), $runs], [true, 2]);
        \FinSent\Schema::reset();                                                            // a new request in the same server
        \FinSent\Schema::once($name, $file, function () use (&$runs): void {
            $runs++;
        });
        eq($runs, 2);
        eq(str_contains(\FinSent\Schema::mark('owner_a/../b', $file), '/../'), false);
    } finally {
        @unlink($mark);
        \FinSent\Schema::reset();
    }
});

check('db: only a database that cannot be reached is a 503; a statement it refused is not', function () {
    $e = function (string $msg, string|int $code, ?array $info = null): \PDOException {
        $x = new \PDOException($msg, 0);
        (new \ReflectionProperty(\Exception::class, 'code'))->setValue($x, $code);
        $x->errorInfo = $info;
        return $x;
    };
    $U = fn(\PDOException $x) => \FinSent\Db::unreachable($x);
    eq($U($e('SQLSTATE[HY000] [2002] Connection refused', 2002)), true);                        // the constructor: an int code
    eq($U($e('SQLSTATE[HY000]: General error: 2006 MySQL server has gone away', 'HY000', ['HY000', 2006, 'gone away'])), true);
    eq($U($e('SQLSTATE[08S01]: Communication link failure', '08S01', ['08S01', 2013, 'lost'])), true);
    eq($U($e('SQLSTATE[HY000]: General error: 9005 Region is unavailable', 'HY000', ['HY000', 9005, 'x'])), true);
    foreach ([[1213, '40001'], [8022, 'HY000'], [8028, 'HY000'], [1317, '70100'], [3024, 'HY000']] as [$code, $state]) {
        eq($U($e("SQLSTATE[$state]: $code", $state, [$state, $code, 'x'])), true);           // passes when sent again
    }
    eq($U($e("SQLSTATE[22032]: Invalid JSON text", '22032', ['22032', 3140, 'x'])), false);     // false written into a JSON column
    eq($U($e("SQLSTATE[42S02]: Base table or view not found", '42S02', ['42S02', 1146, 'x'])), false);
    eq($U($e('SQLSTATE[23000]: Integrity constraint violation', '23000', ['23000', 1062, 'dup'])), false);
});

check('KAP search: at least three letters, at most sixty, % _ and \\ searched as themselves', function () {
    $D = \FinSent\Controllers\DisclosureController::class;
    eq([$D::like(null), $D::like(''), $D::like('   ')], [null, null, null]);
    throwsHttp(fn() => $D::like('a'), 400);
    throwsHttp(fn() => $D::like(' ab '), 400);
    try {
        $D::like('ab');
    } catch (\FinSent\HttpError $x) {
        eq($x->getMessage(), 'Aramak için en az 3 harf yaz.');                            // sen, as the rest of the page
    }
    eq($D::like('kâr'), '%kâr%');                                                         // letters, not bytes
    eq($D::like('%%%'), '%\\%\\%\\%%');                                                      // '%' alone matched every row
    eq($D::like('a_b\\c'), '%a\\_b\\\\c%');
    eq($D::like(str_repeat('ş', 80)), '%' . str_repeat('ş', 60) . '%');
    eq([$D::SEARCH_MIN, $D::SEARCH_MAX, $D::SEARCH_YEARS], [3, 60, 2]);
    $src = (string) file_get_contents((string) (new \ReflectionClass($D))->getFileName());
    eq(substr_count($src, 'SELECT COUNT(*) AS n $sql'), 1);                               // one count, for the list without words
});

check('alerts: one check asks the source for ten symbols at most, those never asked and the oldest first', function () {
    $A = \FinSent\Controllers\AlertController::class;
    eq($A::toAsk([], 10), []);
    eq($A::toAsk(['THYAO' => 30, 'ASELS' => null, 'GARAN' => 400, 'AKBNK' => 90], 10), ['ASELS', 'GARAN', 'AKBNK', 'THYAO']);
    eq($A::toAsk(['B' => null, 'A' => null, 'C' => 5], 2), ['A', 'B']);
    $ages = [];
    foreach (range(1, 30) as $i) {
        $ages["S$i"] = $i;
    }
    eq(count($A::toAsk($ages, $A::QUOTES_PER_CHECK)), 10);
    eq($A::toAsk($ages, 3), ['S30', 'S29', 'S28']);
    eq($A::toAsk(['1234' => null], 5), ['1234']);                                          // a numeric symbol stays text
    // a symbol the source never answers has no quote file, but its last ask counts: it waits behind older ones
    eq([$A::turnAge(null, null), $A::turnAge(null, 20), $A::turnAge(400, 20), $A::turnAge(30, null)], [null, 20, 20, 30]);
    eq($A::toAsk(['BAD' => $A::turnAge(null, 40), 'GARAN' => $A::turnAge(400, null), 'NEW' => null], 2), ['NEW', 'GARAN']);
    // Binance down does not stop the Yahoo symbols, and the reverse
    eq([$A::sourceOf('BTCUSDT'), $A::sourceOf('THYAO'), $A::sourceOf('AAPL')], ['binance', 'yahoo', 'yahoo']);
    $src = (string) file_get_contents((string) (new \ReflectionClass($A))->getFileName());
    eq(preg_match('/\$sourceUp|break;/', $src), 0);
});

check('quote: only the source\'s own 404 marks a ticker as unknown; an empty answer is asked again next time', function () {
    $src = (string) file_get_contents((string) (new \ReflectionClass(\FinSent\Controllers\MarketController::class))->getFileName());
    eq(substr_count($src, '@touch($miss)'), 1);
    eq(preg_match('/getStatusCode\(\) === 404\) \{\s*@touch\(\$miss\)/', $src), 1);
});

check('KAP search: no next page past the offset cap, so "Daha fazla" never answers the same rows again', function () {
    $D = \FinSent\Controllers\DisclosureController::class;
    $cap = $D::SEARCH_MAX_OFFSET;
    eq($D::searchMore(26, 25, 0), [true, false]);
    eq($D::searchMore(25, 25, 0), [false, false]);                                        // exactly one page: nothing after it
    eq($D::searchMore(26, 25, $cap - 25), [true, false]);                                 // the next page starts at the cap
    eq($D::searchMore(26, 25, $cap), [false, true]);                                      // more rows, but no page goes there
    eq($D::searchMore(3, 25, $cap), [false, false]);
    eq($D::searchMore(26, 25, $cap - 10), [false, true]);                                 // its next page would be clamped back
});

check('pair: one hedge ratio per window, so a beta that drifts does not move the z-score', function () {
    $P = \FinSent\Controllers\PairController::class;
    // A is exactly 2 x B every day: the spread is constant within any window whatever beta is fitted, so no z exists
    $lb = $la = [];
    mt_srand(7);
    $p = 50.0;
    for ($i = 0; $i < 200; $i++) {
        $p *= 1 + (mt_rand(-100, 100) / 5000);
        $lb[] = log($p);
        $la[] = log(2 * $p);
    }
    $r = $P::rolling($la, $lb, 60);
    eq(count($r['z']), 200);
    eq(array_slice($r['z'], 0, 61), array_fill(0, 61, null));                           // the first window has no past
    foreach (array_slice($r['corr'], 61) as $c) {
        eq(abs($c - 1.0) < 1e-9, true);
    }
    foreach (array_slice($r['z'], 61) as $z) {
        eq($z === null || abs($z) < 1e-6, true);
    }
    // A follows B with a small noise: the z of each day stays within a few sd
    $la = [];
    mt_srand(11);
    foreach ($lb as $i => $v) {
        $la[] = 0.3 + $v + mt_rand(-100, 100) / 20000;
    }
    $r = $P::rolling($la, $lb, 60);
    foreach (array_slice($r['z'], 61) as $z) {
        eq($z !== null && abs($z) < 5, true);
    }
});

check('memory: plans and sources are kept within a size, and the history within its bound even at two turns', function () {
    $M = \FinSent\Controllers\MemoryController::class;
    $big = array_fill(0, 2000, ['symbol' => 'THYAO', 'weight' => 0.1, 'why' => str_repeat('x', 20)]);
    $h = $M::cleanHistory([['role' => 'user', 'content' => 'a', 'plans' => $big, 'sources' => [['url' => 'https://x.com']]]]);
    eq(array_key_exists('plans', $h[0]), false);                                           // over MAX_EXTRA_BYTES: not kept
    eq($h[0]['sources'], [['url' => 'https://x.com']]);
    $turn = fn(string $c) => ['role' => 'assistant', 'content' => $c];
    $long = str_repeat('ş', 11000);                                                       // 22 KB each, 12000 characters at most
    $list = array_map(fn($i) => $turn($long), range(1, 40));
    $kept = $M::fit($list);
    eq(strlen((string) json_encode($kept, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES)) <= 400_000, true);
    eq(count($kept) > 0 && count($kept) < 40, true);
    eq($M::fit([$turn('a'), $turn('b')]), [$turn('a'), $turn('b')]);
    $huge = ['role' => 'assistant', 'content' => 'x', 'pad' => str_repeat('y', 500_000)];
    eq($M::fit([$huge, $huge]), []);                                                        // never over the bound, even at two
});

check('patterns: the direction filter, and the record that decides which labels the default list keeps', function (): void {
    $P = \FinSent\Controllers\PatternController::class;
    $payload = ['from' => '2025-06-02', 'to' => '2026-12-10', 't_min' => 2.0, 'rows' => [
        ['pattern' => 'volume_spike', 'direction' => 'bearish', 'n5' => 756, 'ex5' => -0.036, 't5' => -7.5, 'right5' => 0.65, 'ex20' => -0.04, 't20' => -4.5, 'verdict' => 'agrees'],
        ['pattern' => 'hammer', 'direction' => 'bullish', 'n5' => 3073, 'ex5' => 0.003, 't5' => 1.2, 'right5' => 0.5, 'ex20' => 0.003, 't20' => 0.7, 'verdict' => 'none'],
        ['pattern' => 'rsi_overbought', 'direction' => 'bearish', 'n5' => 1204, 'ex5' => 0.008, 't5' => 2.6, 'verdict' => 'reversed'],
        ['pattern' => 'doji', 'direction' => 'neutral', 'n5' => 18000, 'ex5' => 0.0006, 't5' => 1.0, 'verdict' => 'odd'],
        ['direction' => 'bullish'],
    ]];
    $t = $P::trackOf($payload, '2026-12-19 10:00:00');
    eq(array_keys($t['rows']), ['volume_spike|bearish', 'hammer|bullish', 'rsi_overbought|bearish', 'doji|neutral']);
    eq([$t['rows']['doji|neutral']['verdict'], $t['rows']['rsi_overbought|bearish']['ex20'], $t['rows']['hammer|bullish']['n']], ['none', null, 3073]);
    eq([$t['from'], $t['updated_at']], ['2025-06-02', '2026-12-19 10:00:00']);
    eq([$P::trackOf(null), $P::trackOf(['rows' => []]), $P::trackOf(['rows' => [['x' => 1]]])], [null, null, null]);
    // the neutral rows are left out by the query, not after it (they filled the 200-row cap of the old default)
    eq($P::directionWhere('directional', $t), ["p.direction <> 'neutral'", []]);
    eq($P::directionWhere('bullish', $t), ['p.direction = ?', ['bullish']]);
    // the record speaks for signals as strong as those it measured, no weaker ones
    eq($P::directionWhere('supported', $t), ["CONCAT(p.pattern, '|', p.direction) IN (?) AND p.strength >= ?", ['volume_spike|bearish', '0.5']]);
    eq($P::directionWhere('supported', $P::trackOf(['min_strength' => 0.7] + $payload))[1], ['volume_spike|bearish', '0.7']);
    eq($P::directionWhere('supported', null), ["p.direction <> 'neutral'", []]);              // nothing measured yet
    $none = $t;
    $none['rows']['volume_spike|bearish']['verdict'] = 'none';
    eq($P::directionWhere('supported', $none), ['1 = 0', []]);
    throwsHttp(fn () => $P::directionWhere('up', $t), 400);
    $rows = $P::withRecord([['pattern' => 'hammer', 'direction' => 'bullish', 'strength' => '0.80'], ['pattern' => 'golden_cross', 'direction' => 'bullish', 'strength' => 1],
                            ['pattern' => 'volume_spike', 'direction' => 'bearish', 'strength' => '0.30'], ['pattern' => 'volume_spike', 'direction' => 'bearish', 'strength' => '0.50']], $t);
    eq([$rows[0]['record']['verdict'], $rows[0]['record']['signals'], $rows[1]['record']], ['none', 3073, null]);
    eq([$rows[2]['record'], $rows[3]['record']['verdict']], [null, 'agrees']);                // a weak signal was not measured
    eq($P::withRecord([['pattern' => 'hammer', 'direction' => 'bullish']], null), [['pattern' => 'hammer', 'direction' => 'bullish']]);
});

check('screener: a request\'s filters are checked (unknown names, words for numbers, values outside the lists are refused)', function () {
    $S = \FinSent\Services\Screener::class;
    eq($S::fromQuery(['max_pe' => '10', 'rsi_below' => '30.5', 'above_sma200' => '1', 'below_sma50' => 'false', 'kind' => 'bank',
                      'sort' => 'pe', 'dir' => 'asc', 'min_price' => '', 'limit' => '50']),
       ['max_pe' => 10.0, 'rsi_below' => 30.5, 'above_sma200' => true, 'below_sma50' => false, 'kind' => 'bank', 'sort' => 'pe', 'dir' => 'asc', 'limit' => 50]);
    eq($S::fromQuery([]), []);
    throwsHttp(fn() => $S::fromQuery(['foo' => '1']), 400);
    throwsHttp(fn() => $S::fromQuery(['max_pe' => 'ucuz']), 400);
    throwsHttp(fn() => $S::fromQuery(['max_pe' => 'INF']), 400);
    // a number only as the page writes it: "10.000" is never read as ten (a Turkish reader means ten thousand), and
    // one screen has one address ("10", not "10.0", "010", "1e1" or "10,0")
    foreach (['10.000', '1.000,5', '30,5', '10.0', '010', '1e1', '-0', '0x1A', '.5', '5.'] as $bad) {
        throwsHttp(fn() => $S::fromQuery(['min_mcap_mn' => $bad]), 400);
    }
    eq($S::fromQuery(['min_change_5d' => '-3', 'max_pb' => '0.75', 'min_mcap_mn' => '10000']), ['min_change_5d' => -3.0, 'max_pb' => 0.75, 'min_mcap_mn' => 10000.0]);
    eq([$S::num(10.0), $S::num(2.5), $S::num(-0.125), $S::num(0.1 + 0.2), $S::num(-0.0), $S::num(20000000 / 1e6)], ['10', '2.5', '-0.125', '0.3', '0', '20']);
    throwsHttp(fn() => $S::fromQuery(['max_pe' => ['1', '2']]), 400);
    throwsHttp(fn() => $S::fromQuery(['above_sma200' => 'yes']), 400);
    throwsHttp(fn() => $S::fromQuery(['kind' => 'tech']), 400);
    throwsHttp(fn() => $S::fromQuery(['sort' => 'pe; DROP TABLE x']), 400);
    throwsHttp(fn() => $S::fromQuery(['dir' => 'up']), 400);
    throwsHttp(fn() => $S::fromQuery(['pattern' => "x' OR 1"]), 400);
    throwsHttp(fn() => $S::fromQuery(['limit' => '-1']), 400);
    // the assistant's JSON arguments, and back to the page's address in a fixed order
    eq($S::fromArgs(['max_pe' => 10, 'above_sma200' => true, 'sort' => 'pe', 'x' => null]), ['max_pe' => 10.0, 'above_sma200' => true, 'sort' => 'pe']);
    eq($S::query(['sort' => 'pe', 'max_pe' => 10.0, 'rsi_below' => 30.5, 'above_sma200' => true, 'below_sma50' => false, 'limit' => 5]),
       'rsi_below=30.5&max_pe=10&above_sma200=1&sort=pe');
    eq($S::fromArgs(['min_volume_ratio' => 1.234, 'max_pe' => 1e-9]), ['min_volume_ratio' => 1.234, 'max_pe' => 0.0]);   // floats as the page writes them
    // the page's address carries every filter: a pattern too, so the assistant's link shows the list it named
    eq($S::query($S::fromArgs(['pattern' => 'golden_cross'])), 'pattern=golden_cross');
    $all = ['min_price' => 1.5, 'max_price' => 900, 'min_change_pct' => -2, 'max_change_pct' => 5, 'min_change_5d' => -3, 'max_change_5d' => 8,
            'min_change_20d' => -10, 'max_change_20d' => 30, 'rsi_above' => 40, 'rsi_below' => 70, 'min_volume_mn' => 20, 'min_volume_ratio' => 1.25,
            'min_rank_5d' => 50, 'min_rank_20d' => 60, 'max_pe' => 12, 'max_pb' => 2, 'min_mcap_mn' => 10000, 'max_mcap_mn' => 500000, 'min_roe' => 15,
            'above_sma50' => true, 'below_sma200' => true, 'kind' => 'company', 'pattern' => 'golden_cross', 'sort' => 'pe', 'dir' => 'desc'];
    $f = $S::fromArgs($all);
    parse_str($S::query($f), $back);
    eq($S::fromQuery($back), $f);                                               // every name fromArgs takes comes back (limit aside)
    eq(count($f), count($all));
    // only the bare screener and the presets are kept, in any order; a typed screen is computed each time
    eq([$S::kept([]), $S::kept(['rsi_below' => '30']), $S::kept(['max_pe' => '10', 'min_volume_mn' => '10']), $S::kept(['rsi_below' => '31']),
        $S::kept(['rsi_below' => '30', 'sort' => 'rsi']), $S::kept(['rsi_below' => ['30']])], [true, true, true, false, false, false]);
    foreach ($S::PRESETS as $p) {
        parse_str($p, $q);
        eq($S::query($S::fromQuery($q)), $p, $p);                               // written the one way the page and the server write it
    }
});

check('screener: a preset\'s address is read whole, so its answer is kept and the warm-up after a push stores it', function () {
    // ScreenController reads $_GET through Screener::fromQuery, not Http::query: without marking what it read,
    // Cache::answer served every preset without keeping it and Cache::warm refused each one (400)
    $S = \FinSent\Services\Screener::class;
    $C = \FinSent\Cache::class;
    $get = $_GET;
    try {
        foreach (['', ...$S::PRESETS, 'rsi_below=31&sort=rsi&dir=asc&min_price=', 'pattern=golden_cross&kind=bank&limit=5'] as $p) {
            parse_str($p, $q);
            $_GET = $q;
            \FinSent\Http::$read = [];
            eq(\FinSent\Controllers\ScreenController::filters(), $S::fromQuery($q), $p);
            eq($C::unread($_GET, \FinSent\Http::$read), [], $p);
        }
        $_GET = ['rsi_below' => '30', 'junk' => '1'];                     // an unknown name is refused, never kept
        \FinSent\Http::$read = [];
        throwsHttp(fn() => \FinSent\Controllers\ScreenController::filters(), 400);
    } finally {
        $_GET = $get;
        \FinSent\Http::$read = [];
    }
});

check('screener SQL: filters on named columns with bound numbers, P/E and P/B only for a profit and equity, empty values sorted last', function () {
    $S = \FinSent\Services\Screener::class;
    $days = array_map(fn($i) => date('Y-m-d', strtotime("2026-12-17 -$i day")), range(0, 25));
    [$sql, $p] = $S::sql(['max_pe' => 10.0, 'rsi_below' => 30.0, 'above_sma50' => true, 'kind' => 'bank', 'sort' => 'pe'], $days, '2026-12-16', 701);
    eq($p, [30.0, 10.0, 'bank']);                                              // in RANGES order, then the kind
    foreach (['s.rsi < ?', 's.pe <= ?', 's.pct_vs_sma50 > 0', 's.kind = ?', 'ORDER BY s.pe IS NULL, s.pe ASC, s.symbol LIMIT 701',
              'CASE WHEN fs.net_profit_ttm > 0 THEN', 'CASE WHEN fs.equity > 0 THEN', 'CASE WHEN fs.shares > 0 THEN m.close * fs.shares END',
              "m5.trade_date = '2026-12-12'", "m20.trade_date = '2026-11-27'", "trade_date >= '2026-11-27' AND trade_date < '2026-12-17'",
              "fc.as_of = '2026-12-16'", "m.trade_date = '2026-12-17'", 'm.volume_try > 0', 'LEFT JOIN financial_summary fs'] as $part) {
        eq(str_contains($sql, $part), true, $part);
    }
    eq(substr_count($sql, '?'), count($p));
    // a direction asked for, the symbol sort, a pattern, the limit's bounds, and a database without the financial tables
    [$sql] = $S::sql(['sort' => 'volume', 'dir' => 'asc'], $days, null, 5);
    eq(str_contains($sql, 'ORDER BY s.volume_mn_try IS NULL, s.volume_mn_try ASC, s.symbol LIMIT 5'), true);
    eq(str_contains($sql, "fc.as_of = '1970-01-01'"), true);                  // no forecast day: the join finds nothing
    [$sql, $p] = $S::sql(['sort' => 'symbol', 'pattern' => 'hammer'], ['2026-12-17'], null, 99999, false);
    eq([str_contains($sql, 'ORDER BY s.symbol ASC LIMIT ' . ($S::MAX_LIMIT + 1)), str_contains($sql, 'pt.pattern = ?'), $p], [true, true, ['hammer']]);
    eq([str_contains($sql, 'financial_summary'), str_contains($sql, "m5.trade_date = '1970-01-01'")], [false, true]);   // one day of history: no 5-day change
    [$sql] = $S::sql([], ["2026-12-17' OR '1"], null, 10);
    eq(str_contains($sql, "OR '1"), false);
    eq($S::typed(['symbol' => 'A', 'kind' => null, 'fin_period' => '2026-09', 'close' => '1.50', 'pe' => null]),
       ['symbol' => 'A', 'kind' => null, 'fin_period' => '2026-09', 'close' => 1.5, 'pe' => null]);
});

check('screener: the assistant opens the page with a screen, and the page\'s screen reaches the assistant checked', function () {
    $r = \FinSent\Services\AgentPlans::page(['page' => 'tarayici', 'screen' => ['max_pe' => 10, 'rsi_below' => 30, 'sort' => 'pe'], 'market' => 'us']);
    eq([$r['opened'], $r['_event']['market']], ['#/tarayici?rsi_below=30&max_pe=10&sort=pe', null]);       // a Borsa İstanbul page
    eq(\FinSent\Services\AgentPlans::page(['page' => 'tarayici'])['opened'], '#/tarayici');
    eq(str_starts_with(\FinSent\Services\AgentPlans::page(['page' => 'tarayici', 'screen' => ['bogus' => 1]])['error'] ?? '', 'screen: '), true);
    $C = \FinSent\Controllers\AgentController::class;
    $S = \FinSent\Services\Screener::class;
    eq($C::screenContext(['page' => 'tarayici', 'screen' => 'max_pe=10&above_sma200=1']), ['screen' => ['max_pe' => 10.0, 'above_sma200' => true]]);
    eq($C::screenContext(['page' => 'tarayici', 'screen' => 'max_pe=abc']), []);
    eq($C::screenContext(['page' => 'tarayici', 'screen' => 'pattern=golden_cross']), ['screen' => ['pattern' => 'golden_cross']]);
    eq(\FinSent\Services\AgentPlans::page(['page' => 'tarayici', 'screen' => ['pattern' => 'golden_cross', 'from_page' => true]])['opened'], '#/tarayici?pattern=golden_cross');
    // "bu listede": the page's screen is run as it is (no volume floor, unranked stocks kept); the assistant's own gets the floor
    $T = \FinSent\Services\AgentTools::class;
    parse_str('rsi_below=30&sort=forecast_20d', $q);
    eq($T::screenFilters(['rsi_below' => 30, 'sort' => 'forecast_20d', 'from_page' => true]), [$S::fromQuery($q), 15]);
    eq($T::screenFilters(['rsi_below' => 30, 'sort' => 'forecast_20d', 'limit' => 99]),
       [['rsi_below' => 30.0, 'sort' => 'forecast_20d', 'min_volume_mn' => 20.0, 'min_rank_20d' => 0.0], 40]);
    eq($T::screenFilters(['min_volume_try' => 5e6])[0], ['min_volume_mn' => 5.0]);
    throwsHttp(fn() => $T::screenFilters(['max_pe' => 'ucuz']), 400);
    eq($C::screenContext(['page' => 'hisse', 'screen' => 'max_pe=10']), []);
    eq($C::screenContext(['page' => 'tarayici']), []);
    $tools = array_column(array_filter(\FinSent\Services\AgentTools::definitions(), fn($t) => isset($t['name'])), null, 'name');
    $props = (array) $tools['screen_stocks']['parameters']['properties'];
    foreach (['max_pe', 'max_pb', 'min_volume_ratio', 'min_change_20d', 'above_sma50', 'min_rank_20d', 'kind'] as $k) {
        eq(isset($props[$k]), true, $k);
    }
    $page = (array) $tools['open_app_page']['parameters']['properties'];
    eq(in_array('tarayici', $page['page']['enum'], true), true);
    eq(in_array(['GET', '/api/screen'], array_map(fn($r) => [$r[0], $r[1]],
        (fn() => $this->routes)->call(\FinSent\Routes::build())), true), true);
});

echo "\n$passed passed, $failed failed\n";
exit($failed ? 1 : 0);
