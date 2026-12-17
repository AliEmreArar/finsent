<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Markets;

/**
 * Virtual (paper) portfolios: start with virtual money, buy and sell at the latest price (a live
 * or delayed quote while the market is open, otherwise the last stored close), track positions,
 * P&L and the equity curve against the market's benchmark. Positions are derived from the trade log.
 *
 * A portfolio belongs to one market: Borsa İstanbul (virtual TL, against BIST 100), crypto
 * (virtual dollars, against Bitcoin, fractions of a coin) or US stocks (virtual dollars, against
 * the S&P 500). No order ever leaves this application: nothing here talks to a broker or an exchange.
 *
 * A portfolio belongs to whoever opened it. The owner of the app reaches every portfolio by its
 * id, because the daily pipeline (strategy and model-basket followers) acts as the owner. On the
 * always-on copy the portfolios that follow the model basket are traded by the copy itself
 * (Services\BasketFollow), through the same checks and the same fill as an order from the page.
 */
final class PaperController
{
    public const DEFAULT_FEE_BPS = 10.0;
    public const MAX_ACCOUNTS = 20;
    /** The two tables and the columns added since, made where missing: once per server (Schema::once), not per page. */
    public static function ensureTables(): void
    {
        \FinSent\Schema::once('paper', __FILE__, fn() => self::createTables());
        // ... and to a person (sharing came later; the existing ones are the owner's)
        Auth::ownerColumn('paper_accounts');
    }

    private static function createTables(): void
    {
        Db::exec("CREATE TABLE IF NOT EXISTS paper_accounts (
            id           BIGINT AUTO_INCREMENT PRIMARY KEY,
            name         VARCHAR(120) NOT NULL,
            initial_cash DOUBLE       NOT NULL,
            fee_bps      DOUBLE       NOT NULL DEFAULT 10,
            strategy_id  BIGINT       NULL,
            created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB");
        Db::exec("CREATE TABLE IF NOT EXISTS paper_trades (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            account_id  BIGINT       NOT NULL,
            symbol      VARCHAR(12)  NOT NULL,
            side        ENUM('buy','sell') NOT NULL,
            shares      DOUBLE       NOT NULL,
            price       DOUBLE       NOT NULL,
            fee         DOUBLE       NOT NULL,
            price_source VARCHAR(16) NOT NULL,
            note        VARCHAR(255) NULL,
            traded_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_paper_acc (account_id, traded_at),
            CONSTRAINT fk_paper_acc FOREIGN KEY (account_id) REFERENCES paper_accounts (id) ON DELETE CASCADE
        ) ENGINE=InnoDB");
        // older databases: the account can follow the model basket (pipeline/finsent/basket_follow.py)
        // ... and belongs to a market (crypto and US stocks came later; the existing ones are BIST); one look at the columns for both
        $have = array_map(fn(array $c): string => strtolower((string) $c['Field']), Db::all('SHOW COLUMNS FROM paper_accounts'));
        if (!in_array('model_basket', $have, true)) {
            Db::exec('ALTER TABLE paper_accounts ADD COLUMN model_basket TINYINT(1) NOT NULL DEFAULT 0');
        }
        if (!in_array('market', $have, true)) {
            Db::exec("ALTER TABLE paper_accounts ADD COLUMN market VARCHAR(8) NOT NULL DEFAULT 'bist'");
        }
    }

    /**
     * `basket_signal`: the signal day of the model basket this portfolio was last brought to (NULL: none yet).
     * Asked for only where it is written or read (the follower, linking, a reset), not on every page.
     */
    public static function ensureFollowColumn(): void
    {
        self::ensureTables();
        \FinSent\Schema::once('paper_follow', __FILE__, function (): void {
            if (Db::one("SHOW COLUMNS FROM paper_accounts LIKE 'basket_signal'")) {
                return;
            }
            try {
                Db::exec('ALTER TABLE paper_accounts ADD COLUMN basket_signal DATE NULL');
            } catch (\PDOException $e) {
                if (!str_contains($e->getMessage(), 'Duplicate column')) {     // another request added it a moment ago
                    throw $e;
                }
            }
        });
    }

    // ------------------------------------------------------------------ pure portfolio maths (tested)
    /**
     * Replays trades into cash and positions (average-cost basis, realised P&L per sale).
     * @param list<array{symbol:string,side:string,shares:float|int|string,price:float|int|string,fee:float|int|string}> $trades
     * @return array{cash: float, positions: array<string, array{shares: float, cost: float, avg_price: float}>, realised: float, fees: float}
     */
    public static function replay(float $initialCash, array $trades): array
    {
        $cash = $initialCash;
        $pos = [];
        $realised = 0.0;
        $fees = 0.0;
        foreach ($trades as $t) {
            $sym = $t['symbol'];
            $n = (float) $t['shares'];
            $px = (float) $t['price'];
            $fee = (float) $t['fee'];
            $fees += $fee;
            if ($t['side'] === 'buy') {
                $cash -= $n * $px + $fee;
                $p = $pos[$sym] ?? ['shares' => 0.0, 'cost' => 0.0];
                $p['shares'] += $n;
                $p['cost'] += $n * $px + $fee;
                $pos[$sym] = $p;
            } else {
                $p = $pos[$sym] ?? null;
                if (!$p || $p['shares'] <= 0) {
                    continue;
                }
                $n = min($n, $p['shares']);
                $costPart = $p['cost'] * $n / $p['shares'];
                $cash += $n * $px - $fee;
                $realised += $n * $px - $fee - $costPart;
                $p['shares'] -= $n;
                $p['cost'] -= $costPart;
                if ($p['shares'] <= 1e-9) {
                    unset($pos[$sym]);
                } else {
                    $pos[$sym] = $p;
                }
            }
        }
        foreach ($pos as &$p) {
            $p['avg_price'] = $p['shares'] > 0 ? $p['cost'] / $p['shares'] : 0.0;
        }
        return ['cash' => $cash, 'positions' => $pos, 'realised' => $realised, 'fees' => $fees];
    }

    /**
     * Validates an order against the current state and returns the fill: whole shares, or with
     * `$fractional` (crypto) down to a millionth of a unit.
     * @param array{cash: float, positions: array<string, array{shares: float}>} $state
     * @return array{shares: int|float, fee: float, gross: float}
     */
    public static function sizeOrder(array $state, string $symbol, string $side, float $price, ?float $shares, ?float $amount, float $feeBps,
                                     bool $fractional = false): array
    {
        if ($price <= 0) {
            throw new HttpError(400, 'geçersiz fiyat');
        }
        $k = $feeBps / 1e4;
        $floor = fn(float $x): float => $fractional ? floor($x * 1e6 + 1e-9) / 1e6 : floor($x);
        if ($side === 'buy') {
            $n = $shares !== null ? $floor($shares) : $floor(min((float) $amount, $state['cash']) / ($price * (1 + $k)));
            if ($n <= 0) {
                throw new HttpError(400, $fractional ? 'tutar alım için çok küçük' : 'tutar en az 1 lot almaya yetmiyor');
            }
            $gross = $n * $price;
            if ($gross * (1 + $k) > $state['cash'] + 1e-6) {
                throw new HttpError(400, 'yetersiz sanal bakiye');
            }
        } elseif ($side === 'sell') {
            $held = $state['positions'][$symbol]['shares'] ?? 0.0;
            if ($held <= 0) {
                throw new HttpError(400, "$symbol pozisyonu yok");
            }
            $n = $shares !== null ? $floor($shares) : ($amount !== null ? $floor($amount / $price) : $held);
            $n = min($n, $held);
            if ($n <= 0) {
                throw new HttpError(400, 'satılacak adet 0');
            }
            $gross = $n * $price;
        } else {
            throw new HttpError(400, 'side: buy|sell');
        }
        return ['shares' => $fractional ? (float) $n : (int) $n, 'fee' => round($gross * $k, 4), 'gross' => $gross];
    }

    // ------------------------------------------------------------------ prices
    /**
     * Why a portfolio of `$market` cannot buy `$symbol` although the symbol counts as that market's, or null (pure).
     * The ounce metals and the S&P 500 index are priced in dollars; a Borsa İstanbul portfolio's cash is lira, so
     * "5 x 3,783" would be read as lira. Their lira series (gram prices) can be bought instead.
     */
    public static function wrongCurrency(string $symbol, string $market): ?string
    {
        if (Markets::info($market)['currency'] !== 'TRY' || !in_array($symbol, MarketController::USD_QUOTED, true)) {
            return null;
        }
        $gram = null;
        foreach (MarketController::DERIVED as $tl => $from) {
            $gram = $from[0] === $symbol ? $tl : $gram;
        }
        return "$symbol dolar fiyatlı bir seri; TL'lik portföye alınamaz" . ($gram !== null ? " (TL karşılığı: gram fiyatlı $gram)" : '');
    }

    /**
     * The price an order is filled at. `$live` null: as the request says (?live=0 asks for the stored close);
     * false: the stored close, with no call outside (the basket follower trades at the close).
     * @return array{price: float, source: string, as_of: string}
     */
    public static function price(string $symbol, ?bool $live = null): array
    {
        $last = Db::one('SELECT trade_date, close FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        if (!$last) {
            throw new HttpError(404, "$symbol için fiyat yok");
        }
        if ($live ?? (Http::query('live', '1') !== '0')) {
            try {
                $q = MarketController::quote($symbol);
                if (!empty($q['price']) && !empty($q['market_time']) && substr((string) $q['market_time'], 0, 10) >= (string) $last['trade_date']) {
                    return ['price' => (float) $q['price'], 'source' => Markets::of($symbol) === 'crypto' ? 'canlı' : 'gecikmeli canlı',
                            'as_of' => (string) $q['market_time']];
                }
            } catch (\Throwable) {
                // Yahoo unreachable: fall back to the stored close
            }
        }
        return ['price' => (float) $last['close'], 'source' => 'son kapanış', 'as_of' => (string) $last['trade_date']];
    }

    // ------------------------------------------------------------------ endpoints
    /**
     * The visitor's own portfolios. `?all=1` (owner only) lists everyone's: the daily followers use it.
     * @return array<string,mixed>
     */
    public static function list(): array
    {
        self::ensureTables();
        $everyone = Http::query('all') === '1' && Auth::isOwner();
        $rows = $everyone
            ? Db::all('SELECT * FROM paper_accounts ORDER BY created_at DESC')
            : Db::all('SELECT * FROM paper_accounts WHERE owner = ? ORDER BY created_at DESC', [Auth::owner()]);
        // three queries whatever the number of portfolios and positions: every trade, then every held symbol's close
        $trades = self::tradesFor(array_map(fn(array $a): int => (int) $a['id'], $rows));
        $held = [];
        foreach ($rows as $a) {
            $held += self::replay((float) $a['initial_cash'], $trades[(int) $a['id']] ?? [])['positions'];
        }
        $last = self::lastCloses(array_map('strval', array_keys($held)));
        $out = [];
        foreach ($rows as $a) {
            $out[] = self::summary($a, false, $trades[(int) $a['id']] ?? [], $last);
        }
        return ['accounts' => $out];
    }

    /** @return array<string,mixed> */
    public static function create(): array
    {
        self::ensureTables();
        $b = Http::body();
        $name = trim(Http::str($b, 'name')) ?: 'Sanal portföy';
        $market = Markets::valid(isset($b['market']) ? Http::str($b, 'market') : null);
        $cash = (float) ($b['initial_cash'] ?? ($market === 'bist' ? 100000 : 10000));
        $fee = isset($b['fee_bps']) ? (float) $b['fee_bps'] : self::DEFAULT_FEE_BPS;
        if ($cash < 1000 || $cash > 1e10) {
            throw new HttpError(400, 'başlangıç bakiyesi 1.000 ile 10 milyar arasında olmalı');
        }
        if ($fee < 0 || $fee > 200) {
            throw new HttpError(400, 'komisyon 0-200 binde arası');
        }
        $basket = !empty($b['model_basket']);
        if ($basket && $market !== 'bist') {
            throw new HttpError(400, 'model sepeti yalnızca BIST portföyleri içindir');
        }
        $owner = Auth::owner();
        if ((int) Db::one('SELECT COUNT(*) AS n FROM paper_accounts WHERE owner = ?', [$owner])['n'] >= self::MAX_ACCOUNTS) {
            throw new HttpError(400, 'En çok ' . self::MAX_ACCOUNTS . ' sanal portföy açılabilir; önce birini silin.');
        }
        $sid = !$basket && isset($b['strategy_id']) ? (int) $b['strategy_id'] : null;
        if ($sid !== null) {
            self::ownStrategy($sid);
        }
        Db::exec('INSERT INTO paper_accounts (owner, name, initial_cash, fee_bps, strategy_id, model_basket, market) VALUES (?, ?, ?, ?, ?, ?, ?)',
            [$owner, mb_substr($name, 0, 120), $cash, $fee, $sid, $basket ? 1 : 0, $market]);
        return ['id' => (int) Db::pdo()->lastInsertId(), 'market' => $market];
    }

    /** @return array<string,mixed> */
    private static function account(string $id): array
    {
        self::ensureTables();
        $a = Db::one('SELECT * FROM paper_accounts WHERE id = ?', [(int) $id]);
        if (!$a || !Auth::canAccess($a['owner'] ?? '')) {
            throw new HttpError(404, 'portföy bulunamadı');
        }
        return $a;
    }

    /** A portfolio follows a strategy of the same person only. */
    private static function ownStrategy(int $sid, ?string $owner = null): void
    {
        StrategyController::ensureTable();
        if (!Db::one('SELECT 1 FROM strategies WHERE id = ? AND owner = ?', [$sid, $owner ?? Auth::owner()])) {
            throw new HttpError(404, 'strateji bulunamadı');
        }
    }

    /** @return list<array<string,mixed>> */
    private static function trades(int $id): array
    {
        return self::tradesFor([$id])[$id] ?? [];
    }

    /**
     * The trades of many portfolios in one query, by portfolio, each in the order they were made.
     * @param list<int> $ids
     * @return array<int,list<array<string,mixed>>>
     */
    private static function tradesFor(array $ids): array
    {
        if (!$ids) {
            return [];
        }
        $out = [];
        foreach (Db::all('SELECT account_id, id, symbol, side, shares, price, fee, price_source, note, traded_at FROM paper_trades
                           WHERE account_id IN (' . implode(',', array_fill(0, count($ids), '?')) . ') ORDER BY account_id, traded_at, id', $ids) as $t) {
            $acc = (int) $t['account_id'];
            unset($t['account_id']);
            $out[$acc][] = $t;
        }
        return $out;
    }

    /**
     * The last stored close of many symbols in one query (the market_daily key gives each symbol's newest day).
     * @param list<string> $syms
     * @return array<string,array{trade_date:string,close:mixed,pct_change:mixed}>
     */
    private static function lastCloses(array $syms): array
    {
        if (!$syms) {
            return [];
        }
        $in = implode(',', array_fill(0, count($syms), '?'));
        $out = [];
        foreach (Db::all("SELECT m.symbol, m.trade_date, m.close, m.pct_change FROM market_daily m
                            JOIN (SELECT symbol, MAX(trade_date) AS d FROM market_daily WHERE symbol IN ($in) GROUP BY symbol) x
                              ON m.symbol = x.symbol AND m.trade_date = x.d", $syms) as $r) {
            $out[(string) $r['symbol']] = ['trade_date' => (string) $r['trade_date'], 'close' => $r['close'], 'pct_change' => $r['pct_change']];
        }
        return $out;
    }

    /** @return array<string,mixed> */
    public static function show(string $id): array
    {
        return self::summary(self::account($id), true);
    }

    /**
     * A portfolio row as the API shows it: cash, positions valued at the stored closes, totals. `$trades` and `$closes`
     * (the last close of each held symbol) when the caller has read them for many portfolios at once (list()).
     * @param array<string,mixed> $a
     * @param list<array<string,mixed>>|null $trades
     * @param array<string,array<string,mixed>>|null $closes
     * @return array<string,mixed>
     */
    public static function summary(array $a, bool $full, ?array $trades = null, ?array $closes = null): array
    {
        $id = (int) $a['id'];
        $trades ??= self::trades($id);
        $st = self::replay((float) $a['initial_cash'], $trades);
        $closes ??= self::lastCloses(array_map('strval', array_keys($st['positions'])));
        $positions = [];
        $value = $st['cash'];
        foreach ($st['positions'] as $sym => $p) {
            $last = $closes[(string) $sym] ?? null;
            $px = $last ? (float) $last['close'] : $p['avg_price'];
            $mv = $p['shares'] * $px;
            $value += $mv;
            $positions[] = ['symbol' => $sym, 'shares' => $p['shares'], 'avg_price' => $p['avg_price'], 'cost' => $p['cost'],
                            'price' => $px, 'as_of' => $last['trade_date'] ?? null, 'day_change' => $last['pct_change'] ?? null,
                            'value' => $mv, 'pnl' => $mv - $p['cost'], 'pnl_pct' => $p['cost'] > 0 ? $mv / $p['cost'] - 1 : null];
        }
        usort($positions, fn($x, $y) => $y['value'] <=> $x['value']);
        foreach ($positions as &$p) {
            $p['weight'] = $value > 0 ? $p['value'] / $value : 0;
        }
        unset($p);
        $market = (string) ($a['market'] ?? 'bist');
        $info = Markets::info($market);
        $out = ['id' => $id, 'name' => $a['name'], 'market' => $market, 'currency' => $info['currency'], 'benchmark' => $info['benchmark'],
                'fractional' => $info['fractional'], 'initial_cash' => (float) $a['initial_cash'], 'fee_bps' => (float) $a['fee_bps'],
                'created_at' => $a['created_at'], 'cash' => $st['cash'], 'value' => $value, 'pnl' => $value - (float) $a['initial_cash'],
                'return' => $value / (float) $a['initial_cash'] - 1, 'realised' => $st['realised'], 'fees' => $st['fees'],
                'positions' => $positions, 'trade_count' => count($trades), 'strategy_id' => $a['strategy_id'] !== null ? (int) $a['strategy_id'] : null,
                'model_basket' => !empty($a['model_basket']), 'basket_signal' => isset($a['basket_signal']) ? (string) $a['basket_signal'] : null,
                'last_trade_at' => $trades ? end($trades)['traded_at'] : null];
        if ($full) {
            $out['trades'] = array_reverse($trades);
            $out['history'] = self::history($a, $trades);
        }
        return $out;
    }

    /**
     * Daily equity from the account's start, valued at stored closes, and the market's benchmark
     * (BIST 100, Bitcoin or the S&P 500) rebased.
     * @param array<string,mixed> $a
     * @param list<array<string,mixed>> $trades
     * @return array<string,mixed>
     */
    public static function history(array $a, array $trades): array
    {
        $start = substr((string) $a['created_at'], 0, 10);
        if ($trades) {
            $start = min($start, substr((string) $trades[0]['traded_at'], 0, 10));
        }
        $syms = array_values(array_unique(array_column($trades, 'symbol')));
        $bm = Markets::info((string) ($a['market'] ?? 'bist'))['benchmark'];
        $closes = [];
        $all = array_values(array_unique(array_merge($syms, [$bm])));
        foreach (Db::all('SELECT symbol, trade_date, close FROM market_daily WHERE symbol IN (' . implode(',', array_fill(0, count($all), '?')) . ')
                            AND trade_date >= DATE_SUB(?, INTERVAL 45 DAY) ORDER BY symbol, trade_date', [...$all, $start]) as $r) {
            $closes[(string) $r['symbol']][(string) $r['trade_date']] = (float) $r['close'];
        }
        $bmCloses = $closes[$bm] ?? [];
        $days = array_keys($bmCloses);
        $days = array_values(array_filter($days, fn($d) => $d >= $start));
        $days[] = date('Y-m-d');
        $days = array_values(array_unique($days));
        $dates = $equity = $bench = [];
        $k = 0;
        $lastPx = [];
        $bm0 = null;
        $bmLast = null;
        $applied = [];
        foreach ($days as $d) {
            while ($k < count($trades) && substr((string) $trades[$k]['traded_at'], 0, 10) <= $d) {
                $applied[] = $trades[$k++];
            }
            $st = self::replay((float) $a['initial_cash'], $applied);
            $v = $st['cash'];
            foreach ($st['positions'] as $s => $p) {
                if (isset($closes[$s][$d])) {
                    $lastPx[$s] = $closes[$s][$d];
                }
                $v += $p['shares'] * ($lastPx[$s] ?? $p['avg_price']);
            }
            if (isset($bmCloses[$d])) {
                $bmLast = $bmCloses[$d];
            } elseif ($bmLast === null && $bmCloses) {
                $prev = array_filter(array_keys($bmCloses), fn($x) => $x <= $d);
                $bmLast = $prev ? $bmCloses[max($prev)] : null;
            }
            $bm0 ??= $bmLast;
            $dates[] = $d;
            $equity[] = round($v, 2);
            $bench[] = $bm0 ? round((float) $a['initial_cash'] * $bmLast / $bm0, 2) : null;
        }
        return ['dates' => $dates, 'equity' => $equity, 'benchmark' => $bench, 'benchmark_symbol' => $bm];
    }

    /** POST /api/paper/{id}/order {symbol, side, shares?|amount?, note?, preview?} @return array<string,mixed> */
    public static function order(string $id): array
    {
        $a = self::account($id);
        $b = Http::body();
        $o = self::orderOf($a, $b);
        $px = self::price($o['symbol']);   // outside the transaction: may call Yahoo or Binance
        if (!empty($b['preview'])) {
            return self::fill($a, $o, $px, false) + ['preview' => true];
        }
        $pdo = Db::pdo();
        // serialise orders per account so two simultaneous orders cannot both spend the same cash
        $pdo->beginTransaction();
        try {
            Db::one('SELECT id FROM paper_accounts WHERE id = ? FOR UPDATE', [(int) $a['id']]);
            $res = self::fill($a, $o, $px);
            $pdo->commit();
            return $res;
        } catch (\Throwable $e) {
            if ($pdo->inTransaction()) {
                $pdo->rollBack();
            }
            throw $e;
        }
    }

    /**
     * What an order asks for, checked against the portfolio it is for: a symbol of the portfolio's own
     * market and currency, a side, an amount or a number of shares. No price and no balance yet.
     * @param array<string,mixed> $a the portfolio's row
     * @param array<string,mixed> $b {symbol, side, shares?|amount?, note?}
     * @return array{symbol: string, side: string, shares: ?float, amount: ?float, note: ?string}
     */
    public static function orderOf(array $a, array $b): array
    {
        $symbol = Http::symbol(Http::str($b, 'symbol'));
        $side = Http::str($b, 'side');
        $shares = isset($b['shares']) && $b['shares'] !== '' && $b['shares'] !== null ? (float) $b['shares'] : null;
        $amount = isset($b['amount']) && $b['amount'] !== '' && $b['amount'] !== null ? (float) $b['amount'] : null;
        if ($side === 'buy' && $shares === null && $amount === null) {
            throw new HttpError(400, 'adet veya tutar girin');
        }
        // a portfolio trades its own market only: its cash, its benchmark and its lot size belong to it
        $market = (string) ($a['market'] ?? 'bist');
        if (Markets::of($symbol) !== $market) {
            throw new HttpError(400, sprintf('%s %s piyasasında; bu portföy %s için. O piyasada ayrı bir portföy açın.',
                $symbol, Markets::info(Markets::of($symbol))['name'], Markets::info($market)['name']));
        }
        // ... and its own currency: a holding from before this rule can still be sold
        if ($side === 'buy' && ($why = self::wrongCurrency($symbol, $market)) !== null) {
            throw new HttpError(400, $why . '.');
        }
        return ['symbol' => $symbol, 'side' => $side, 'shares' => $shares, 'amount' => $amount,
                'note' => isset($b['note']) ? mb_substr(Http::str($b, 'note'), 0, 250) : null];
    }

    /**
     * Fills one checked order at `$px` against the portfolio's trade log as it stands: sized by sizeOrder,
     * written as one trade. The caller holds the transaction and the lock on the portfolio's row (the
     * page's order, or the basket follower with all of a portfolio's orders in one). `$write` false
     * only says what the fill would be.
     * @param array<string,mixed> $a the portfolio's row
     * @param array{symbol: string, side: string, shares: ?float, amount: ?float, note: ?string} $o from orderOf()
     * @param array{price: float, source: string, as_of: string} $px from price()
     * @return array<string,mixed>
     */
    public static function fill(array $a, array $o, array $px, bool $write = true): array
    {
        $fractional = Markets::info((string) ($a['market'] ?? 'bist'))['fractional'];
        $st = self::replay((float) $a['initial_cash'], self::trades((int) $a['id']));
        $fill = self::sizeOrder($st, $o['symbol'], $o['side'], $px['price'], $o['shares'], $o['amount'], (float) $a['fee_bps'], $fractional);
        $res = ['symbol' => $o['symbol'], 'side' => $o['side'], 'shares' => $fill['shares'], 'price' => $px['price'], 'price_source' => $px['source'],
                'as_of' => $px['as_of'], 'fee' => $fill['fee'], 'total' => $o['side'] === 'buy' ? $fill['gross'] + $fill['fee'] : $fill['gross'] - $fill['fee']];
        if (!$write) {
            return $res;
        }
        Db::exec('INSERT INTO paper_trades (account_id, symbol, side, shares, price, fee, price_source, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [(int) $a['id'], $o['symbol'], $o['side'], $fill['shares'], $px['price'], $fill['fee'], mb_substr($px['source'], 0, 16), $o['note']]);
        $res['id'] = (int) Db::pdo()->lastInsertId();
        return $res;
    }

    /**
     * Follow a saved strategy, or the model basket ({model_basket: true}), or stop following
     * (strategy_id null / model_basket false). An account follows one thing at a time.
     * @return array<string,mixed>
     */
    public static function link(string $id): array
    {
        $a = self::account($id);
        $b = Http::body();
        $sid = isset($b['strategy_id']) && $b['strategy_id'] !== null && $b['strategy_id'] !== '' ? (int) $b['strategy_id'] : null;
        $basket = !empty($b['model_basket']);
        if ($basket && (string) ($a['market'] ?? 'bist') !== 'bist') {
            throw new HttpError(400, 'model sepeti yalnızca BIST portföyleri içindir');
        }
        if ($basket) {
            $sid = null;
        } elseif ($sid !== null) {
            self::ownStrategy($sid, (string) ($a['owner'] ?? ''));
        }
        // a new link forgets which basket the portfolio was brought to: the follower's next run brings it to the one in force
        self::ensureFollowColumn();
        Db::exec('UPDATE paper_accounts SET strategy_id = ?, model_basket = ?, basket_signal = NULL WHERE id = ?', [$sid, $basket ? 1 : 0, (int) $a['id']]);
        return ['id' => (int) $a['id'], 'strategy_id' => $sid, 'model_basket' => $basket];
    }

    /** @return array<string,mixed> */
    public static function delete(string $id): array
    {
        self::ensureTables();
        $a = Db::one('SELECT id, owner FROM paper_accounts WHERE id = ?', [(int) $id]);
        if (!$a || !Auth::canAccess($a['owner'])) {
            return ['deleted' => false];
        }
        return ['deleted' => Db::exec('DELETE FROM paper_accounts WHERE id = ?', [(int) $a['id']]) > 0];
    }

    /** Clears all trades: back to the initial cash. @return array<string,mixed> */
    public static function reset(string $id): array
    {
        $a = self::account($id);
        self::ensureFollowColumn();
        Db::exec('DELETE FROM paper_trades WHERE account_id = ?', [(int) $a['id']]);
        Db::exec('UPDATE paper_accounts SET created_at = CURRENT_TIMESTAMP, basket_signal = NULL WHERE id = ?', [(int) $a['id']]);
        return ['reset' => true];
    }
}
