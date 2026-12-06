<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Controllers\StrategyController;
use FinSent\Db;
use FinSent\Vault;

/**
 * Binance followers ("botlar"): a saved Strategy Lab strategy trading a person's own Binance account.
 *
 * Who does what:
 *  - The always-on host runs the strategies, once a day after the daily crypto candle has closed: it asks this copy for
 *    the work (POST /api/jobs/bots-plan: each active bot's code, settings and daily bars up to yesterday, UTC), runs each
 *    in a sandbox with no network, no secrets and no file access (strategy-runner/runner.js --stdin), and hands back only
 *    what each strategy wants to hold: weights per coin (POST /api/jobs/bots-run). Strategy code never runs here.
 *  - This copy alone holds the means to trade (the keys, encrypted with FINSENT_VAULT_KEY: \FinSent\Vault). It checks the
 *    weights, decrypts the bot's key, and brings the bot's part of the account to them with market orders, sells first.
 *
 * A bot trades only its own money: the budget its owner gave it (`cash_usdt` at the start) and the coins it bought itself
 * (`bot_positions`). It never sells a coin the person held before, nor spends more than its cash, the account's free USDT
 * or its largest order (`max_order_usdt`). Each day's weights are kept once per bot (`bot_signals`, one row per day): a
 * second request for the same day finds the row and does nothing, and a day whose run was interrupted stays "running"
 * and is never retried by itself.
 */
final class TradeBots
{
    public const MAX_BOTS = 5;
    public const MAX_SYMBOLS = 10;
    public const MIN_BUDGET = 20.0;
    private static bool $ensured = false;

    public static function ensureTables(): void
    {
        if (self::$ensured) {
            return;
        }
        $owner = "owner VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL";
        Db::exec("CREATE TABLE IF NOT EXISTS exchange_keys (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            $owner,
            exchange    VARCHAR(16)  NOT NULL DEFAULT 'binance',
            network     VARCHAR(8)   NOT NULL,
            key_enc     TEXT         NOT NULL,
            secret_enc  TEXT         NOT NULL,
            key_hint    VARCHAR(16)  NOT NULL,
            permissions JSON         NULL,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            checked_at  TIMESTAMP    NULL,
            UNIQUE KEY uq_exchange_keys (owner, exchange, network)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
        Db::exec("CREATE TABLE IF NOT EXISTS trade_bots (
            id             BIGINT AUTO_INCREMENT PRIMARY KEY,
            $owner,
            key_id         BIGINT       NOT NULL,
            strategy_id    BIGINT       NOT NULL,
            name           VARCHAR(120) NOT NULL,
            symbols        VARCHAR(400) NOT NULL,
            budget_usdt    DOUBLE       NOT NULL,
            cash_usdt      DOUBLE       NOT NULL,
            max_order_usdt DOUBLE       NOT NULL,
            status         VARCHAR(10)  NOT NULL DEFAULT 'active',
            last_as_of     DATE         NULL,
            last_status    VARCHAR(400) NULL,
            last_run_at    TIMESTAMP    NULL,
            created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_trade_bots_owner (owner),
            KEY idx_trade_bots_status (status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
        Db::exec("CREATE TABLE IF NOT EXISTS bot_positions (
            bot_id      BIGINT       NOT NULL,
            symbol      VARCHAR(20)  NOT NULL,
            qty         DOUBLE       NOT NULL,
            cost_usdt   DOUBLE       NOT NULL DEFAULT 0,
            PRIMARY KEY (bot_id, symbol)
        ) ENGINE=InnoDB");
        Db::exec("CREATE TABLE IF NOT EXISTS bot_signals (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            bot_id      BIGINT       NOT NULL,
            as_of       DATE         NOT NULL,
            targets     JSON         NOT NULL,
            status      VARCHAR(10)  NOT NULL DEFAULT 'running',
            result      JSON         NULL,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_bot_signals (bot_id, as_of)
        ) ENGINE=InnoDB");
        Db::exec("CREATE TABLE IF NOT EXISTS exchange_orders (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            $owner,
            key_id      BIGINT       NOT NULL,
            network     VARCHAR(8)   NOT NULL,
            bot_id      BIGINT       NULL,
            symbol      VARCHAR(20)  NOT NULL,
            side        VARCHAR(4)   NOT NULL,
            qty         DOUBLE       NULL,
            quote_usdt  DOUBLE       NULL,
            price       DOUBLE       NULL,
            status      VARCHAR(16)  NOT NULL,
            order_id    VARCHAR(32)  NULL,
            note        VARCHAR(255) NULL,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_exchange_orders_owner (owner, id),
            KEY idx_exchange_orders_bot (bot_id, id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
        self::$ensured = true;
    }

    // ------------------------------------------------------------------ keys
    public static function context(string $owner, string $network, string $field): string
    {
        return "binance|$owner|$network|$field";
    }

    /** The Binance client of a stored key row (throws when the key cannot be read with this copy's vault key). */
    public static function client(array $keyRow): Binance
    {
        $o = (string) $keyRow['owner'];
        $n = (string) $keyRow['network'];
        $k = Vault::decrypt((string) $keyRow['key_enc'], self::context($o, $n, 'key'));
        $s = Vault::decrypt((string) $keyRow['secret_enc'], self::context($o, $n, 'secret'));
        if ($k === null || $s === null) {
            throw new BinanceError('Kayıtlı anahtar bu sunucunun şifre anahtarıyla açılamadı (FINSENT_VAULT_KEY değişmiş olabilir): anahtarı yeniden ekle.', 0, 0);
        }
        return new Binance($n, $k, $s);
    }

    /**
     * Whether a key's permissions are ones the app accepts (pure; tested): it may trade spot and must not be able to
     * withdraw or move money between accounts. '' when fine, otherwise why not.
     * @param array<string,mixed> $p apiRestrictions
     */
    public static function refuseKey(array $p): string
    {
        if (!empty($p['enableWithdrawals'])) {
            return 'Bu anahtarın para çekme izni açık. Güvenlik için kabul edilmiyor: Binance\'te para çekme izni kapalı yeni bir anahtar oluştur.';
        }
        if (!empty($p['enableInternalTransfer']) || !empty($p['permitsUniversalTransfer'])) {
            return 'Bu anahtar hesaplar arası para aktarabiliyor. Güvenlik için kabul edilmiyor: yalnızca "Spot ve Marjin İşlemi" izni olan bir anahtar oluştur.';
        }
        if (empty($p['enableSpotAndMarginTrading'])) {
            return 'Bu anahtarın spot işlem izni kapalı: Binance\'te anahtarın "Spot ve Marjin İşlemini Etkinleştir" kutusunu işaretle.';
        }
        return '';
    }

    // ------------------------------------------------------------------ the plan (pure; tested)
    /** The coin of a USDT pair ("BTCUSDT" -> "BTC"), or null for anything else. */
    public static function baseOf(string $symbol): ?string
    {
        return preg_match('/^([A-Z0-9]{2,15})USDT$/', $symbol, $m) ? $m[1] : null;
    }

    /**
     * Weights from the sandbox as this copy accepts them: only the bot's own coins, each 0..1, together at most 1
     * (pure; tested). null when the answer is not such a list.
     * @param list<string> $symbols
     * @return array<string,float>|null
     */
    public static function cleanTargets(mixed $targets, array $symbols): ?array
    {
        if (!is_array($targets)) {
            return null;
        }
        $out = [];
        foreach ($targets as $sym => $w) {
            if (!is_string($sym) || !in_array($sym, $symbols, true) || !is_numeric($w) || !is_finite((float) $w)) {
                return null;
            }
            $w = (float) $w;
            if ($w < 0 || $w > 1.0001) {
                return null;
            }
            if ($w > 0) {
                $out[$sym] = min(1.0, $w);
            }
        }
        $sum = array_sum($out);
        if ($sum > 1.0001) {
            return null;
        }
        ksort($out);
        return $out;
    }

    /**
     * The orders that bring the bot to its weights (pure; tested). Sells first, then buys: run once with $side 'sell',
     * carry them out, then again with 'buy' and the cash they left.
     *
     * @param array<string,float> $targets  weight per symbol (missing: 0)
     * @param array<string,float> $held     the bot's own quantity per symbol
     * @param array<string,float> $prices   last price per symbol
     * @param array<string,array> $rules    Binance::filters per symbol
     * @param array<string,float> $free     the account's free balance per asset (USDT and the coins)
     * @return list<array{symbol:string, side:string, qty:?string, quote:?string, value:float, why:string}>
     */
    public static function plan(string $side, array $targets, array $held, float $cash, array $prices, array $rules, array $free, float $maxOrder): array
    {
        $symbols = array_values(array_unique([...array_keys($targets), ...array_keys($held)]));
        sort($symbols);
        $equity = $cash;
        foreach ($held as $sym => $q) {
            $equity += $q * ($prices[$sym] ?? 0);
        }
        if ($equity <= 0) {
            return [];
        }
        $out = [];
        $spend = min($cash, (float) ($free['USDT'] ?? 0) * 0.998);              // a little left for rounding on Binance's side
        foreach ($symbols as $sym) {
            $px = (float) ($prices[$sym] ?? 0);
            $r = $rules[$sym] ?? null;
            if ($px <= 0 || !$r || !$r['trading']) {
                continue;
            }
            $have = (float) ($held[$sym] ?? 0) * $px;
            $want = $equity * (float) ($targets[$sym] ?? 0);
            $diff = $want - $have;
            $band = max((float) $r['min_notional'], 0.01 * $equity);              // a smaller difference is left alone
            if ($side === 'sell' && $diff < -$band) {
                $all = ($targets[$sym] ?? 0) <= 0;
                $q = $all ? (float) $held[$sym] : min((float) $held[$sym], -$diff / $px);
                $q = min($q, (float) ($free[(string) $r['base']] ?? 0));       // never more than the account holds
                $txt = Binance::floorStep($q, (string) $r['step']);
                $value = (float) $txt * $px;
                if ((float) $txt <= 0 || (float) $txt < (float) $r['min_qty'] || $value < (float) $r['min_notional']) {
                    continue;
                }
                $out[] = ['symbol' => $sym, 'side' => 'sell', 'qty' => $txt, 'quote' => null, 'value' => round($value, 2),
                          'why' => $all ? 'strateji çıkış dedi' : 'hedef ağırlığın üstünde'];
            } elseif ($side === 'buy' && $diff > $band) {
                $amount = floor(min($diff, $maxOrder, $spend) * 100) / 100;
                if ($amount < max((float) $r['min_notional'], 1.0)) {
                    continue;
                }
                $spend -= $amount;
                $out[] = ['symbol' => $sym, 'side' => 'buy', 'qty' => null, 'quote' => number_format($amount, 2, '.', ''), 'value' => $amount,
                          'why' => ($held[$sym] ?? 0) > 0 ? 'hedef ağırlığın altında' : 'strateji giriş dedi'];
            }
        }
        return $out;
    }

    /** UTC yesterday: the last daily crypto candle that has closed, the day a bot's signals are of. */
    public static function signalDay(?int $now = null): string
    {
        return gmdate('Y-m-d', ($now ?? time()) - 86400);
    }

    /** The lab's engine settings for a saved strategy (mirrors engineConfig in lab.js and paper_follow.engine_config). */
    public static function engineConfig(array $cfg, string $from): array
    {
        return ['lotSize' => 1e-6, 'initialCapital' => (float) ($cfg['initialCapital'] ?? 100000) ?: 100000.0,
                'commissionBps' => isset($cfg['commissionBps']) ? (float) $cfg['commissionBps'] : 10.0,
                'slippageBps' => isset($cfg['slippageBps']) ? (float) $cfg['slippageBps'] : 5.0,
                'fill' => (string) ($cfg['fill'] ?? 'next_open'), 'adjustCorporateActions' => false, 'startDate' => $from,
                'timeframe' => (string) ($cfg['timeframe'] ?? '1d'), 'cashRatePct' => 0.0];
    }

    // ------------------------------------------------------------------ the host's two requests
    /**
     * POST /api/jobs/bots-plan: the strategies to run for the signal day, one job per active bot that has no signal of
     * that day yet. Strategy code and market data only: nothing of the keys, the account or its owner.
     * @return array<string,mixed>
     */
    public static function jobs(): array
    {
        self::ensureTables();
        $day = self::signalDay();
        $from = (new \DateTimeImmutable($day))->modify('-365 days')->format('Y-m-d');
        $bots = Db::all("SELECT b.id, b.symbols, s.code, s.config FROM trade_bots b JOIN strategies s ON s.id = b.strategy_id AND s.owner = b.owner
                          WHERE b.status = 'active' AND (b.last_as_of IS NULL OR b.last_as_of < ?) ORDER BY b.id", [$day]);
        $jobs = [];
        foreach ($bots as $b) {
            $cfg = json_decode((string) $b['config'], true) ?: [];
            $symbols = array_values(array_filter(explode(',', (string) $b['symbols'])));
            try {
                $data = StrategyController::dataFor($symbols, 'USD', $from, $day, (int) (['1w' => 1800, '1mo' => 4500][$cfg['timeframe'] ?? '1d'] ?? 420), false, 'NONE');
            } catch (\Throwable $e) {
                self::note((int) $b['id'], 'Veri hazırlanamadı: ' . mb_substr($e->getMessage(), 0, 200));
                continue;
            }
            $last = null;
            foreach ($data['series'] as $s) {
                $last = max($last ?? '', (string) end($s['date']));
            }
            if ($last !== $day) {                       // yesterday's candle is not in the database yet: tried again at the next run
                self::note((int) $b['id'], "Dünün ($day) günlük mumu veritabanında yok; bir sonraki çalışmada denenecek.");
                continue;
            }
            $jobs[] = ['bot' => (int) $b['id'], 'code' => (string) $b['code'], 'params' => $cfg['params'] ?? new \stdClass(),
                       'config' => self::engineConfig($cfg, $data['from']), 'data' => $data['series'],
                       'account' => ['value' => 0, 'positions' => []]];
        }
        return ['as_of' => $day, 'jobs' => $jobs];
    }

    /**
     * POST /api/jobs/bots-run {as_of, results: [{bot, ok, targets | error}]}: each bot is brought to its weights.
     * @return array<string,mixed> counts only
     */
    public static function runAll(array $body): array
    {
        self::ensureTables();
        $day = self::signalDay();
        if (($body['as_of'] ?? null) !== $day) {
            return ['status' => 'stale', 'as_of' => $day];
        }
        $n = ['bots' => 0, 'traded' => 0, 'unchanged' => 0, 'failed' => 0, 'orders' => 0];
        foreach (array_slice(is_array($body['results'] ?? null) ? $body['results'] : [], 0, 500) as $r) {
            if (!is_array($r) || !is_numeric($r['bot'] ?? null)) {
                continue;
            }
            $n['bots']++;
            $res = self::runOne((int) $r['bot'], $day, $r);
            $n[$res['status'] === 'traded' ? 'traded' : ($res['status'] === 'unchanged' ? 'unchanged' : 'failed')]++;
            $n['orders'] += $res['orders'] ?? 0;
        }
        return ['status' => 'done', 'as_of' => $day] + $n;
    }

    private static function note(int $bot, string $text, ?string $asOf = null): void
    {
        Db::exec('UPDATE trade_bots SET last_status = ?, last_run_at = CURRENT_TIMESTAMP' . ($asOf ? ', last_as_of = ?' : '') . ' WHERE id = ?',
            $asOf ? [mb_substr($text, 0, 400), $asOf, $bot] : [mb_substr($text, 0, 400), $bot]);
    }

    /** @return array{status:string, orders?:int} */
    public static function runOne(int $botId, string $day, array $r): array
    {
        $bot = Db::one("SELECT b.*, k.owner AS key_owner, k.network, k.key_enc, k.secret_enc FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id
                         WHERE b.id = ? AND b.status = 'active'", [$botId]);
        if (!$bot || $bot['key_owner'] !== $bot['owner']) {
            return ['status' => 'skipped'];
        }
        $symbols = array_values(array_filter(explode(',', (string) $bot['symbols'])));
        if (empty($r['ok'])) {
            self::note($botId, 'Strateji çalışmadı: ' . mb_substr((string) ($r['error'] ?? 'bilinmeyen hata'), 0, 300), $day);
            return ['status' => 'failed'];
        }
        $targets = self::cleanTargets($r['targets'] ?? null, $symbols);
        if ($targets === null) {
            self::note($botId, 'Stratejinin hedefleri geçersiz geldi; işlem yapılmadı.', $day);
            return ['status' => 'failed'];
        }
        // one row per bot and day, written before anything is traded: a second request for the day stops here
        try {
            Db::exec("INSERT INTO bot_signals (bot_id, as_of, targets, status) VALUES (?, ?, ?, 'running')", [$botId, $day, json_encode($targets ?: new \stdClass())]);
        } catch (\PDOException $e) {
            if (str_contains($e->getMessage(), 'Duplicate') || $e->getCode() === '23000') {
                return ['status' => 'skipped'];
            }
            throw $e;
        }
        $signalId = (int) Db::pdo()->lastInsertId();
        try {
            $res = self::rebalance($bot, $targets, "s$signalId");
        } catch (\Throwable $e) {
            $msg = $e instanceof BinanceError ? $e->getMessage() : 'Beklenmeyen hata: ' . mb_substr($e->getMessage(), 0, 200);
            Db::exec("UPDATE bot_signals SET status = 'failed', result = ? WHERE id = ?", [json_encode(['error' => $msg], JSON_UNESCAPED_UNICODE), $signalId]);
            self::note($botId, $msg, $day);
            return ['status' => 'failed'];
        }
        $failed = count(array_filter($res['orders'], fn($o) => !$o['ok']));
        Db::exec('UPDATE bot_signals SET status = ?, result = ? WHERE id = ?', [$failed ? 'partial' : 'done', json_encode($res, JSON_UNESCAPED_UNICODE), $signalId]);
        $done = count($res['orders']) - $failed;
        $firstError = (string) (current(array_filter($res['orders'], fn($o) => !$o['ok'])) ?: ['error' => ''])['error'];
        self::note($botId, $res['orders'] ? "$day: $done emir verildi" . ($failed ? ", $failed emir olmadı: $firstError" : '')
            : "$day: strateji aynı pozisyonda kaldı, emir gerekmedi.", $day);
        return ['status' => $res['orders'] ? ($failed && !$done ? 'failed' : 'traded') : 'unchanged', 'orders' => $done];
    }

    /**
     * Brings one bot to its weights on Binance: sells, then buys with what the sells left. Also used for "sell all"
     * (empty weights) from the page.
     * @param array<string,mixed> $bot a trade_bots row joined with its key (network, key_enc, secret_enc)
     * @param array<string,float> $targets
     * @return array{orders: list<array<string,mixed>>}
     */
    public static function rebalance(array $bot, array $targets, string $tag): array
    {
        $botId = (int) $bot['id'];
        $client = self::client(['owner' => $bot['owner'], 'network' => $bot['network'], 'key_enc' => $bot['key_enc'], 'secret_enc' => $bot['secret_enc']]);
        if ($bot['network'] === 'live') {                   // the permissions are asked again each time: they can be changed on Binance's side
            $why = self::refuseKey($client->restrictions());
            if ($why !== '') {
                throw new BinanceError($why, 0, 0);
            }
        }
        $held = [];
        foreach (Db::all('SELECT symbol, qty FROM bot_positions WHERE bot_id = ?', [$botId]) as $p) {
            $held[(string) $p['symbol']] = (float) $p['qty'];
        }
        $symbols = array_values(array_unique([...array_keys($targets), ...array_keys($held)]));
        if (!$symbols) {
            return ['orders' => []];
        }
        $rules = $client->rules($symbols);
        $orders = [];
        foreach (['sell', 'buy'] as $side) {
            $prices = $client->prices($symbols);
            $free = [];
            foreach ($client->account()['balances'] ?? [] as $b) {
                $free[(string) $b['asset']] = (float) $b['free'];
            }
            $cash = (float) Db::one('SELECT cash_usdt FROM trade_bots WHERE id = ?', [$botId])['cash_usdt'];
            foreach (self::plan($side, $targets, $held, $cash, $prices, $rules, $free, (float) $bot['max_order_usdt']) as $i => $o) {
                $res = self::place($client, $bot, $o, "fs{$tag}{$side[0]}{$i}");
                $orders[] = $res;
                if ($res['ok']) {
                    $held[$o['symbol']] = ($held[$o['symbol']] ?? 0) + ($o['side'] === 'buy' ? $res['qty'] : -$res['qty']);
                }
            }
        }
        return ['orders' => $orders];
    }

    /**
     * One market order for a bot, kept with what it did to the bot's cash and coins (in one transaction with its record).
     * @param array<string,mixed> $o a row of plan()
     * @return array<string,mixed>
     */
    public static function place(Binance $client, array $bot, array $o, string $clientId): array
    {
        $base = (string) self::baseOf($o['symbol']);
        try {
            $ans = $client->marketOrder($o['symbol'], $o['side'], $o['quote'], $o['qty'], $clientId);
        } catch (BinanceError $e) {
            self::record($bot, $o['symbol'], $o['side'], null, $o['quote'] !== null ? (float) $o['quote'] : null, null, 'rejected', null, $e->getMessage());
            return ['ok' => false, 'symbol' => $o['symbol'], 'side' => $o['side'], 'error' => $e->getMessage()];
        }
        $f = Binance::fillOf($ans + ['side' => strtoupper($o['side'])], $base, 'USDT');
        $pdo = Db::pdo();
        $pdo->beginTransaction();
        try {
            $botId = isset($bot['id']) ? (int) $bot['id'] : null;
            if ($botId) {
                if ($o['side'] === 'buy') {
                    Db::exec('INSERT INTO bot_positions (bot_id, symbol, qty, cost_usdt) VALUES (?, ?, ?, ?)
                              ON DUPLICATE KEY UPDATE qty = qty + VALUES(qty), cost_usdt = cost_usdt + VALUES(cost_usdt)', [$botId, $o['symbol'], $f['qty'], $f['quote']]);
                    Db::exec('UPDATE trade_bots SET cash_usdt = cash_usdt - ? WHERE id = ?', [$f['quote'], $botId]);
                } else {
                    $pos = Db::one('SELECT qty, cost_usdt FROM bot_positions WHERE bot_id = ? AND symbol = ?', [$botId, $o['symbol']]);
                    $left = max(0.0, (float) ($pos['qty'] ?? 0) - $f['qty']);
                    $cost = (float) ($pos['qty'] ?? 0) > 0 ? (float) $pos['cost_usdt'] * $left / (float) $pos['qty'] : 0.0;
                    if ($left * ($f['price'] ?: 1) < 0.5) {      // what is left is dust: the position is closed
                        Db::exec('DELETE FROM bot_positions WHERE bot_id = ? AND symbol = ?', [$botId, $o['symbol']]);
                    } else {
                        Db::exec('UPDATE bot_positions SET qty = ?, cost_usdt = ? WHERE bot_id = ? AND symbol = ?', [$left, $cost, $botId, $o['symbol']]);
                    }
                    Db::exec('UPDATE trade_bots SET cash_usdt = cash_usdt + ? WHERE id = ?', [$f['quote'], $botId]);
                }
            }
            self::record($bot, $o['symbol'], $o['side'], $f['qty'], $f['quote'], $f['price'], (string) ($ans['status'] ?? 'FILLED'),
                isset($ans['orderId']) ? (string) $ans['orderId'] : null, trim(($o['why'] ?? '') . ($f['fee_other'] !== '' ? " · komisyon {$f['fee_other']}" : '')));
            $pdo->commit();
        } catch (\Throwable $e) {
            $pdo->rollBack();
            error_log('[finsent] bot order kept badly: ' . $e->getMessage());
            throw $e;
        }
        return ['ok' => true, 'symbol' => $o['symbol'], 'side' => $o['side'], 'qty' => $f['qty'], 'quote' => round($f['quote'], 2), 'price' => $f['price']];
    }

    public static function record(array $bot, string $symbol, string $side, ?float $qty, ?float $quote, ?float $price, string $status, ?string $orderId, ?string $note): void
    {
        Db::exec('INSERT INTO exchange_orders (owner, key_id, network, bot_id, symbol, side, qty, quote_usdt, price, status, order_id, note)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [$bot['owner'], (int) $bot['key_id'], $bot['network'], isset($bot['id']) ? (int) $bot['id'] : null, $symbol, $side, $qty, $quote, $price,
             mb_substr($status, 0, 16), $orderId, $note !== null ? mb_substr($note, 0, 255) : null]);
    }
}
