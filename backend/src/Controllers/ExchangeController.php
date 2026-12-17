<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Services\Binance;
use FinSent\Services\BinanceError;
use FinSent\Services\TradeBots;
use FinSent\Vault;

/**
 * The Binance page (#/binance): a person connects their own Binance account with an API key, sees its balances, places
 * market orders by hand and lets their saved strategies trade it (bots, run by TradeBots). Everything is the visitor's
 * own: every query is bound to Auth::owner(), and keys are never sent back to the page (only their last four letters).
 */
final class ExchangeController
{
    private static function network(mixed $n): string
    {
        $n = (string) $n;
        if (!isset(Binance::NETWORKS[$n])) {
            throw new HttpError(400, 'network: testnet|live');
        }
        return $n;
    }

    /** @return array<string,mixed> the visitor's key row of a network (with the encrypted parts), or 404 */
    private static function keyRow(string $network): array
    {
        $row = Db::one('SELECT * FROM exchange_keys WHERE owner = ? AND exchange = ? AND network = ?', [Auth::owner(), 'binance', $network]);
        if (!$row) {
            throw new HttpError(404, ($network === 'live' ? 'Gerçek' : 'Deneme (testnet)') . ' hesabın için kayıtlı Binance anahtarı yok.');
        }
        return $row;
    }

    private static function fail(BinanceError $e): never
    {
        throw new HttpError($e->httpStatus === 0 && $e->binanceCode === 0 ? 502 : 400, $e->getMessage());
    }

    /** GET /api/exchange: what is connected, the bots and the last orders. */
    public static function overview(): array
    {
        TradeBots::ensureTables();
        $owner = Auth::owner();
        $keys = array_map(fn(array $k) => ['id' => (int) $k['id'], 'network' => $k['network'], 'hint' => $k['key_hint'],
            'permissions' => $k['permissions'] !== null ? json_decode((string) $k['permissions'], true) : null,
            'created_at' => $k['created_at'], 'checked_at' => $k['checked_at']],
            Db::all('SELECT id, network, key_hint, permissions, created_at, checked_at FROM exchange_keys WHERE owner = ? ORDER BY network', [$owner]));
        $bots = Db::all('SELECT b.id, b.key_id, b.strategy_id, b.name, b.symbols, b.budget_usdt, b.cash_usdt, b.max_order_usdt, b.status, b.last_as_of,
                                b.last_status, b.last_run_at, b.created_at, b.`mode`, b.bar_interval, b.prompt, b.news, b.stop_loss_pct, b.max_trades_day,
                                b.last_bar_at, b.last_reason, b.initial_budget_usdt, b.rebased_at, k.network, s.name AS strategy_name
                           FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id LEFT JOIN strategies s ON s.id = b.strategy_id AND s.owner = b.owner
                          WHERE b.owner = ? AND b.status <> ? ORDER BY b.id', [$owner, 'deleted']);
        $ids = array_map(fn($b) => (int) $b['id'], $bots);
        $pos = $ids ? Db::all('SELECT bot_id, symbol, qty, cost_usdt FROM bot_positions WHERE bot_id IN (' . implode(',', $ids) . ')') : [];
        foreach ($bots as &$b) {
            $b['symbols'] = array_values(array_filter(explode(',', (string) $b['symbols'])));
            $b['positions'] = array_values(array_map(fn($p) => ['symbol' => $p['symbol'], 'qty' => (float) $p['qty'], 'cost_usdt' => (float) $p['cost_usdt']],
                array_filter($pos, fn($p) => (int) $p['bot_id'] === (int) $b['id'])));
            // budget_usdt on the page is the budget the bot was started with (the gain is measured from it); stop_base_usdt
            // is what the stop-loss is measured from, moved to the cash left by a resume after a stop-loss
            $b['stop_base_usdt'] = (float) $b['budget_usdt'];
            $b['budget_usdt'] = TradeBots::startBudget($b);
            unset($b['initial_budget_usdt']);
            foreach (['cash_usdt', 'max_order_usdt'] as $k) {
                $b[$k] = (float) $b[$k];
            }
            $b['interval'] = $b['bar_interval'];
            unset($b['bar_interval']);
            $b['news'] = (int) $b['news'] === 1;
            $b['stop_loss_pct'] = $b['stop_loss_pct'] !== null ? (float) $b['stop_loss_pct'] : null;
            $b['max_trades_day'] = (int) $b['max_trades_day'];
            $b['last_bar_at'] = TradeBots::isoOf($b['last_bar_at']);
            // the gain so far, from the host's first and last value marks (the chart and the drawdown: GET .../history)
            $ends = Db::all("(SELECT at, value_usdt, prices FROM bot_marks WHERE bot_id = ? AND value_usdt IS NOT NULL ORDER BY at ASC LIMIT 1)
                             UNION ALL (SELECT at, value_usdt, prices FROM bot_marks WHERE bot_id = ? AND value_usdt IS NOT NULL ORDER BY at DESC LIMIT 1)",
                [(int) $b['id'], (int) $b['id']]);
            $perf = TradeBots::performance(TradeBots::marksOf($ends), $b['budget_usdt'], $b['symbols']);
            if ($perf !== null) {
                unset($perf['series'], $perf['max_drawdown_pct'], $perf['marks']);
            }
            $b['perf'] = $perf;
            if ($b['mode'] === 'daily') {
                $sig = Db::one('SELECT as_of, targets, status FROM bot_signals WHERE bot_id = ? ORDER BY as_of DESC LIMIT 1', [(int) $b['id']]);
                $b['last_signal'] = $sig ? ['as_of' => $sig['as_of'], 'targets' => json_decode((string) $sig['targets'], true), 'status' => $sig['status']] : null;
                $b['ticks'] = [];
            } else {
                $b['last_signal'] = null;
                $b['ticks'] = array_map(fn($t) => ['bar_at' => TradeBots::isoOf($t['bar_at']), 'targets' => json_decode((string) $t['targets'], true) ?: new \stdClass(),
                    'status' => $t['status'], 'reason' => $t['reason'], 'orders' => self::tickOrders($t['result']), 'error' => self::tickError($t['result'])],
                    Db::all('SELECT bar_at, targets, status, reason, result FROM bot_ticks WHERE bot_id = ? ORDER BY id DESC LIMIT 10', [(int) $b['id']]));
            }
        }
        unset($b);
        $orders = Db::all('SELECT id, network, bot_id, symbol, side, qty, quote_usdt, price, status, note, created_at FROM exchange_orders
                            WHERE owner = ? ORDER BY id DESC LIMIT 50', [$owner]);
        $setting = TradeBots::liveSetting();
        $why = TradeBots::liveRefusal(Auth::isOwner(), $setting);
        $age = Auth::sessionAge();
        $live = ['allowed' => $why === '', 'why' => $why !== '' ? $why : null, 'setting' => $setting,
                 'fresh_session' => $age === null || self::recentEnough(time() - $age, time()), 'max_usdt' => TradeBots::liveMaxUsdt()];
        return ['vault' => Vault::enabled(), 'keys' => $keys, 'bots' => $bots, 'orders' => $orders, 'engine' => self::engine(), 'live' => $live,
                'limits' => ['bots' => TradeBots::MAX_BOTS, 'symbols' => TradeBots::MAX_SYMBOLS, 'min_budget' => TradeBots::MIN_BUDGET,
                             'ai_bots' => TradeBots::MAX_AI_BOTS, 'ai_symbols' => TradeBots::MAX_AI_SYMBOLS,
                             'live_intervals' => TradeBots::LIVE_INTERVALS, 'ai_intervals' => TradeBots::AI_INTERVALS,
                             'max_trades_day' => TradeBots::DEFAULT_MAX_TRADES]];
    }

    /** How many orders a tick's result placed (its orders that went through). */
    private static function tickOrders(?string $result): int
    {
        $r = $result !== null ? json_decode($result, true) : null;
        return is_array($r['orders'] ?? null) ? count(array_filter($r['orders'], fn($o) => !empty($o['ok']))) : 0;
    }

    private static function tickError(?string $result): ?string
    {
        $r = $result !== null ? json_decode($result, true) : null;
        if (is_string($r['error'] ?? null)) {
            return $r['error'];
        }
        foreach (is_array($r['orders'] ?? null) ? $r['orders'] : [] as $o) {
            if (empty($o['ok']) && is_string($o['error'] ?? null)) {
                return $o['error'];
            }
        }
        return null;
    }

    /**
     * Whether the host's live daemon is running: it writes app_settings.bots_live once a minute ({at, bots, streams,
     * workers, errors_last_hour, version}). Its age is measured with the database's own clock (updated_at), so the
     * two machines' clocks do not matter.
     * @return array{alive:bool, at:?string, bots:int, streams:int}
     */
    private static function engine(): array
    {
        try {
            $row = Db::one('SELECT v, TIMESTAMPDIFF(SECOND, updated_at, NOW()) AS age FROM app_settings WHERE k = ?', ['bots_live']);
        } catch (\PDOException) {
            $row = null;
        }
        return self::engineState($row ? (string) $row['v'] : null, $row ? (int) $row['age'] : null);
    }

    /**
     * The heartbeat as the page gets it (pure; tested): alive when it is younger than three minutes. The daemon writes a
     * last heartbeat with "stopped" when it shuts down and says "off" while the kill switch keeps it idle: neither trades,
     * so neither is alive, however fresh the row.
     * @return array{alive:bool, at:?string, bots:int, streams:int}
     */
    public static function engineState(?string $json, ?int $ageSeconds): array
    {
        $h = $json !== null ? json_decode($json, true) : null;
        $h = is_array($h) ? $h : [];
        return ['alive' => $ageSeconds !== null && $ageSeconds >= -60 && $ageSeconds < 180 && $h !== []
                           && empty($h['stopped']) && empty($h['off']),
                'at' => is_string($h['at'] ?? null) ? mb_substr($h['at'], 0, 40) : null,
                'bots' => (int) ($h['bots'] ?? 0), 'streams' => (int) ($h['streams'] ?? 0)];
    }

    /** Whether a session opened at $openedAt is fresh enough to connect a live key: at most 30 minutes old (pure; tested). */
    public static function recentEnough(int $openedAt, int $now): bool
    {
        return $now - $openedAt <= 1800;
    }

    /** The real network's gate for new exposure (a live key, a buy, a new or resumed bot): 403 with the reason. */
    private static function liveGate(): void
    {
        $why = TradeBots::liveRefusal(Auth::isOwner(), TradeBots::liveSetting());
        if ($why !== '') {
            throw new HttpError(403, $why);
        }
    }

    /**
     * POST /api/exchange/keys {network, api_key, api_secret, ack}: checked with Binance, then kept encrypted. A live key
     * passes the real network's gate, the owner's acknowledgement of the warnings (ack "canli-v1") and a fresh session
     * first, before anything else is looked at.
     */
    public static function saveKey(): array
    {
        TradeBots::ensureTables();
        $b = Http::body();
        $network = self::network($b['network'] ?? '');
        if ($network === 'live') {
            self::liveGate();
            if (($b['ack'] ?? null) !== 'canli-v1') {
                throw new HttpError(400, 'Gerçek hesabı bağlamadan önce uyarıları okuyup üç kutuyu işaretle.');
            }
            // a stolen session must not connect a key that trades real money: at home there is no session to steal
            $age = Auth::sessionAge();
            if ($age !== null && !self::recentEnough(time() - $age, time())) {
                throw new HttpError(403, 'Güvenlik için gerçek hesap anahtarını yalnızca son 30 dakikada açılmış bir oturumdan ekleyebilirsin. Yeniden giriş yapıp tekrar dene.');
            }
        }
        if (!Vault::enabled()) {
            throw new HttpError(503, 'Bu kurulumda Binance bağlantısı kapalı: uygulamanın sahibi FINSENT_VAULT_KEY ayarını eklemeli.');
        }
        $key = trim((string) ($b['api_key'] ?? ''));
        $secret = trim((string) ($b['api_secret'] ?? ''));
        if (!Binance::keyShape($key) || !Binance::keyShape($secret)) {
            throw new HttpError(400, 'API anahtarı ve gizli anahtar 64 harf ve rakamdan oluşur; ikisini de Binance\'teki gibi eksiksiz yapıştır.');
        }
        $client = new Binance($network, $key, $secret);
        $perm = null;
        try {
            $acct = $client->account();
            if ($network === 'live') {
                $perm = $client->restrictions();
                $why = TradeBots::refuseKey($perm);
                if ($why !== '') {
                    throw new HttpError(400, $why);
                }
                $perm = array_intersect_key($perm, array_flip(['ipRestrict', 'enableReading', 'enableSpotAndMarginTrading', 'enableWithdrawals',
                    'enableInternalTransfer', 'enableMargin', 'enableFutures', 'permitsUniversalTransfer', 'enableVanillaOptions',
                    'enablePortfolioMarginTrading']));
                $perm += ['ack' => 'canli-v1', 'ack_at' => date('c')];      // the owner read the warnings and ticked the three boxes
            } elseif (empty($acct['canTrade'])) {
                throw new HttpError(400, 'Bu deneme anahtarıyla işlem yapılamıyor (canTrade kapalı).');
            }
        } catch (BinanceError $e) {
            self::fail($e);
        }
        $owner = Auth::owner();
        Db::exec('INSERT INTO exchange_keys (owner, exchange, network, key_enc, secret_enc, key_hint, permissions, checked_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                  ON DUPLICATE KEY UPDATE key_enc = VALUES(key_enc), secret_enc = VALUES(secret_enc), key_hint = VALUES(key_hint),
                                          permissions = VALUES(permissions), checked_at = CURRENT_TIMESTAMP',
            [$owner, 'binance', $network, Vault::encrypt($key, TradeBots::context($owner, $network, 'key')),
             Vault::encrypt($secret, TradeBots::context($owner, $network, 'secret')), '…' . substr($key, -4),
             $perm !== null ? json_encode($perm) : null]);
        return ['saved' => true, 'network' => $network, 'ip_restricted' => $perm['ipRestrict'] ?? null];
    }

    /** POST /api/exchange/keys/{network}/delete: the key is removed; its bots stop. */
    public static function deleteKey(string $network): array
    {
        TradeBots::ensureTables();
        $row = self::keyRow(self::network($network));
        Db::exec("UPDATE trade_bots SET status = 'deleted' WHERE key_id = ? AND owner = ?", [(int) $row['id'], Auth::owner()]);
        Db::exec('DELETE FROM exchange_keys WHERE id = ? AND owner = ?', [(int) $row['id'], Auth::owner()]);
        return ['deleted' => true];
    }

    /** GET /api/exchange/account?network=: the account's balances, with their value in USDT where Binance prices them. */
    public static function account(): array
    {
        TradeBots::ensureTables();
        $row = self::keyRow(self::network(Http::query('network', 'testnet')));
        try {
            $client = TradeBots::client($row);
            $acct = $client->account();
            $balances = [];
            foreach ($acct['balances'] ?? [] as $b) {
                $free = (float) $b['free'];
                $locked = (float) $b['locked'];
                if ($free + $locked > 0) {
                    $balances[] = ['asset' => (string) $b['asset'], 'free' => $free, 'locked' => $locked];
                }
            }
            try {
                $prices = $client->allPrices();   // one request: a list of pairs fails whole if one is unknown
            } catch (BinanceError) {
                $prices = [];
            }
            foreach ($balances as &$b) {
                $px = $b['asset'] === 'USDT' ? 1.0 : (($prices[$b['asset'] . 'USDT'] ?? 0.0) > 0 ? $prices[$b['asset'] . 'USDT'] : null);
                $b['price'] = $px;
                $b['usdt'] = $px !== null ? round(($b['free'] + $b['locked']) * $px, 2) : null;
                $b['pair'] = $b['asset'] !== 'USDT' && $px !== null;      // it can be bought and sold against USDT here
            }
            unset($b);
            usort($balances, fn($x, $y) => ($y['usdt'] ?? -1) <=> ($x['usdt'] ?? -1));
        } catch (BinanceError $e) {
            self::fail($e);
        }
        Db::exec('UPDATE exchange_keys SET checked_at = CURRENT_TIMESTAMP WHERE id = ?', [(int) $row['id']]);
        $usdt = 0.0;
        foreach ($balances as $b) {
            if ($b['asset'] === 'USDT') {
                $usdt = $b['free'];
            }
        }
        return ['network' => $row['network'], 'can_trade' => (bool) ($acct['canTrade'] ?? false), 'balances' => array_slice($balances, 0, 600),
                'total_usdt' => round(array_sum(array_map(fn($b) => $b['usdt'] ?? 0, $balances)), 2), 'free_usdt' => $usdt,
                'pairs' => self::usdtBases($prices)];
    }

    /**
     * The coins that have a USDT pair with a price on this network, for the order box's suggestions (pure; tested).
     * A delisted pair still answers with a price of 0: it is left out.
     * @param array<string,float> $prices symbol => last price
     * @return list<string>
     */
    public static function usdtBases(array $prices): array
    {
        $out = [];
        foreach ($prices as $symbol => $px) {
            $base = TradeBots::baseOf((string) $symbol);
            if ($base !== null && $px > 0) {
                $out[] = $base;
            }
        }
        sort($out);
        return $out;
    }

    public static function order(): array
    {
        TradeBots::ensureTables();
        $b = Http::body();
        $row = self::keyRow(self::network($b['network'] ?? ''));
        $symbol = strtoupper(trim((string) ($b['symbol'] ?? '')));
        $base = TradeBots::baseOf($symbol);
        $side = ($b['side'] ?? '') === 'sell' ? 'sell' : (($b['side'] ?? '') === 'buy' ? 'buy' : null);
        if ($base === null || $side === null) {
            throw new HttpError(400, 'Bir USDT paritesi (ör. BTCUSDT) ve yön (al/sat) gerekli.');
        }
        $liveBuy = $row['network'] === 'live' && $side === 'buy';      // a sale is always open: whoever is exposed can get out
        if ($liveBuy) {
            self::liveGate();
        }
        $all = $side === 'sell' && !empty($b['all']);
        $quote = is_numeric($b['quote_usdt'] ?? null) ? floor((float) $b['quote_usdt'] * 100) / 100 : 0.0;
        if (!$all && ($quote <= 0 || $quote > 1_000_000)) {
            throw new HttpError(400, 'USDT olarak bir tutar gir.');
        }
        if ($liveBuy && $quote > TradeBots::liveMaxUsdt()) {
            throw new HttpError(400, TradeBots::liveCapText());
        }
        try {
            $client = TradeBots::client($row);
            if ($row['network'] === 'live') {
                $why = TradeBots::refuseKey($client->restrictions());
                if ($why !== '') {
                    throw new HttpError(400, $why);
                }
            }
            $rules = $client->rules([$symbol])[$symbol] ?? null;
            if (!$rules || !$rules['trading']) {
                throw new HttpError(400, "$symbol şu an Binance'te işlem görmüyor.");
            }
            $qty = null;
            // A sale by hand leaves the coins of the key's bots alone unless the person says otherwise (override_bots):
            // a bot whose coins are sold here would be valued, and stop-lossed, with coins it no longer has.
            $override = !empty($b['override_bots']);
            $bots = $side === 'sell' ? array_map(fn($r) => ['name' => (string) $r['name'], 'qty' => (float) $r['qty']],
                Db::all("SELECT b.name, p.qty FROM bot_positions p JOIN trade_bots b ON b.id = p.bot_id
                          WHERE b.key_id = ? AND b.status IN ('active','paused') AND p.symbol = ? AND p.qty > 0 ORDER BY b.id", [(int) $row['id'], $symbol])) : [];
            $botQty = array_sum(array_column($bots, 'qty'));
            $free = 0.0;
            if ($all || $botQty > 0) {
                foreach ($client->account()['balances'] ?? [] as $x) {
                    if ($x['asset'] === $base) {
                        $free = (float) $x['free'];
                    }
                }
            }
            $mayFree = self::manualFree($free, $botQty, $override);
            if ($all) {
                $qty = Binance::floorStep($mayFree, (string) $rules['step']);
                if ((float) $qty <= 0) {
                    throw new HttpError($botQty > 0 && $free > 0 ? 409 : 400, $botQty > 0 && $free > 0 ? self::botCoinsText($base, $bots) : "Hesapta satılacak serbest $base yok.");
                }
                $px = $client->prices([$symbol])[$symbol] ?? 0.0;
                if ($px > 0 && (float) $qty * $px < (float) $rules['min_notional']) {
                    throw new HttpError(400, "Serbest $base bakiyesinin değeri yaklaşık " . number_format((float) $qty * $px, 2, ',', '.')
                        . ' USDT; Binance bu paritede en az ' . rtrim(rtrim(number_format((float) $rules['min_notional'], 2, '.', ''), '0'), '.')
                        . ' USDT\'lik işlem kabul ediyor. Bu kadar küçük bakiye ("toz") satılamaz.');
                }
            } elseif ($quote < (float) $rules['min_notional']) {
                throw new HttpError(400, "$symbol için en küçük işlem tutarı " . rtrim(rtrim(number_format((float) $rules['min_notional'], 2, '.', ''), '0'), '.') . ' USDT.');
            } elseif ($side === 'sell' && $botQty > 0 && !$override) {
                $px = $client->prices([$symbol])[$symbol] ?? 0.0;
                if ($px > 0 && $quote / $px > $mayFree) {
                    throw new HttpError(409, self::botCoinsText($base, $bots));
                }
            }
            $o = ['symbol' => $symbol, 'side' => $side, 'qty' => $qty, 'quote' => $qty === null ? number_format($quote, 2, '.', '') : null, 'why' => 'elle verilen emir'];
            $res = TradeBots::place($client, ['owner' => Auth::owner(), 'key_id' => (int) $row['id'], 'network' => $row['network']], $o, 'fsm' . bin2hex(random_bytes(6)));
        } catch (BinanceError $e) {
            self::fail($e);
        }
        if (!$res['ok']) {
            throw new HttpError(400, $res['error']);
        }
        return $res;
    }

    // ------------------------------------------------------------------ bots
    /**
     * POST /api/exchange/bots: a bot starts trading.
     *   {network, mode: "daily", strategy_id, budget_usdt, max_order_usdt}: a saved strategy, once a day (as before);
     *   {network, mode: "live", strategy_id, interval, symbols?, ...}: the strategy on 1s..4h candles (symbols default to
     *     the strategy's own);
     *   {network, mode: "ai", prompt, symbols, interval, news?, name?, ...}: Grok decides from the person's words.
     * All take stop_loss_pct (1..90, optional), max_trades_day (1..1000, default 100) and confirm_live on the live network.
     */
    public static function createBot(): array
    {
        TradeBots::ensureTables();
        StrategyController::ensureTable();
        $b = Http::body();
        $owner = Auth::owner();
        $row = self::keyRow(self::network($b['network'] ?? ''));
        if ($row['network'] === 'live') {
            self::liveGate();
        }
        $mode = (string) ($b['mode'] ?? 'daily');
        $strategy = $mode === 'ai' ? null
            : Db::one('SELECT id, name, config FROM strategies WHERE id = ? AND owner = ?', [(int) ($b['strategy_id'] ?? 0), $owner]);
        $counts = Db::one("SELECT COUNT(*) AS n, COALESCE(SUM(`mode` = 'ai'), 0) AS ai FROM trade_bots WHERE owner = ? AND status IN ('active','paused')", [$owner]);
        $in = self::botInput($b, $strategy, (int) $counts['n'], (int) $counts['ai'], (string) $row['network']);
        if ($row['network'] === 'live' && empty($b['confirm_live'])) {
            throw new HttpError(400, 'Gerçek hesapta bot açmak için onay kutusunu işaretle.');
        }
        if ($in['mode'] !== 'daily') {                      // any coin with a USDT pair priced on this network, as the order box offers
            try {
                $bases = self::usdtBases(TradeBots::client($row)->allPrices());
            } catch (BinanceError $e) {
                self::fail($e);
            }
            $missing = self::missingPairs($in['symbols'], $bases);
            if ($missing) {
                throw new HttpError(400, ($row['network'] === 'live' ? 'Binance\'te' : 'Deneme ağında') . ' fiyatı olan USDT paritesi değil: ' . implode(', ', $missing) . '.');
            }
        }
        Db::exec('INSERT INTO trade_bots (owner, key_id, strategy_id, name, symbols, budget_usdt, initial_budget_usdt, cash_usdt, max_order_usdt, `mode`, bar_interval,
                                          prompt, news, stop_loss_pct, max_trades_day) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [$owner, (int) $row['id'], $strategy ? (int) $strategy['id'] : 0, $in['name'], implode(',', $in['symbols']), $in['budget'], $in['budget'], $in['budget'], $in['max_order'],
             $in['mode'], $in['interval'], $in['prompt'], $in['news'] ? 1 : 0, $in['stop_loss_pct'], $in['max_trades_day']]);
        return ['id' => (int) Db::pdo()->lastInsertId(), 'mode' => $in['mode'], 'symbols' => $in['symbols'], 'interval' => $in['interval']];
    }

    /**
     * A new bot's settings from the form, checked (pure; tested): HttpError 400 (404 for a missing strategy) with words
     * a person can act on, otherwise the settings as they are kept. The pairs' existence on the network is checked by
     * the caller (it needs Binance).
     * @param array<string,mixed> $b the request body
     * @param array<string,mixed>|null $strategy the visitor's saved strategy {id, name, config} (null for an AI bot, or when not found)
     * @param int $bots the visitor's active and paused bots; $aiBots of them AI bots
     * @param string $network the key's network: on the real one ('live') live and AI bots need a stop-loss, and the
     *               budget is capped (TradeBots::liveMaxUsdt)
     * @return array{mode:string, interval:?string, symbols:list<string>, prompt:?string, news:bool, name:string, budget:float,
     *               max_order:float, stop_loss_pct:?float, max_trades_day:int}
     */
    public static function botInput(array $b, ?array $strategy, int $bots, int $aiBots, string $network = 'testnet'): array
    {
        $mode = (string) ($b['mode'] ?? 'daily');
        if (!in_array($mode, TradeBots::MODES, true)) {
            throw new HttpError(400, 'mode: daily|live|ai');
        }
        if ($bots >= TradeBots::MAX_BOTS) {
            throw new HttpError(400, 'En çok ' . TradeBots::MAX_BOTS . ' bot çalıştırabilirsin; önce birini sil.');
        }
        if ($mode === 'ai' && $aiBots >= TradeBots::MAX_AI_BOTS) {
            throw new HttpError(400, 'En çok ' . TradeBots::MAX_AI_BOTS . ' Grok botu çalıştırabilirsin; önce birini sil.');
        }
        $interval = null;
        $prompt = null;
        if ($mode !== 'ai') {
            if (!$strategy) {
                throw new HttpError(404, 'Strateji bulunamadı: önce Strateji Laboratuvarı\'nda kaydet.');
            }
            $cfg = json_decode((string) ($strategy['config'] ?? ''), true) ?: [];
            $own = self::pairs($cfg['symbols'] ?? [], false);
            if (!$own) {
                throw new HttpError(400, 'Bu strateji kripto paritesi (ör. BTCUSDT) işlemiyor. Laboratuvarda kripto piyasasını seçip USDT pariteleriyle kaydet.');
            }
            if ($mode === 'daily') {
                $symbols = $own;
                if (($cfg['timeframe'] ?? '1d') !== '1d') {
                    throw new HttpError(400, 'Günlük botlar günlük mumla çalışan stratejileri işletir (stratejinin zaman dilimi: günlük). Başka zaman dilimi için "Canlı strateji" seç.');
                }
            } else {
                $interval = (string) ($b['interval'] ?? '');
                if (!TradeBots::intervalAllowed('live', $interval)) {
                    throw new HttpError(400, 'Mum süresi şunlardan biri olmalı: ' . implode(', ', TradeBots::LIVE_INTERVALS) . '.');
                }
                $symbols = self::pairs($b['symbols'] ?? null) ?: $own;
            }
            $name = (string) $strategy['name'];
            $maxSymbols = TradeBots::MAX_SYMBOLS;
        } else {
            $prompt = TradeBots::cleanPrompt($b['prompt'] ?? null);
            if ($prompt === null) {
                throw new HttpError(400, 'Stratejini 20 ile 4000 harf arasında yaz: hangi durumda alsın, hangi durumda satsın, ne kadar risk alsın.');
            }
            $interval = (string) ($b['interval'] ?? '');
            if (!TradeBots::intervalAllowed('ai', $interval)) {
                throw new HttpError(400, 'Grok botu şu mum sürelerinden birinde çalışır: ' . implode(', ', TradeBots::AI_INTERVALS) . '.');
            }
            $symbols = self::pairs($b['symbols'] ?? null);
            $given = trim((string) preg_replace('/\s+/u', ' ', (string) ($b['name'] ?? '')));
            $first = trim((string) preg_replace('/\s+/u', ' ', $prompt));
            $name = $given !== '' ? $given : 'Grok · ' . (mb_strlen($first) > 48 ? mb_substr($first, 0, 47) . '…' : $first);
            $maxSymbols = TradeBots::MAX_AI_SYMBOLS;
        }
        if (!$symbols) {
            throw new HttpError(400, 'En az bir USDT paritesi seç (ör. BTCUSDT).');
        }
        if (count($symbols) > $maxSymbols) {
            throw new HttpError(400, ($mode === 'ai' ? 'Bir Grok botu' : 'Bir bot') . " en çok $maxSymbols parite işler.");
        }
        $budget = is_numeric($b['budget_usdt'] ?? null) ? round((float) $b['budget_usdt'], 2) : 0.0;
        $max = is_numeric($b['max_order_usdt'] ?? null) && (float) $b['max_order_usdt'] > 0 ? round((float) $b['max_order_usdt'], 2) : $budget;
        if ($budget < TradeBots::MIN_BUDGET || $budget > 1_000_000) {
            throw new HttpError(400, 'Bütçe en az ' . TradeBots::MIN_BUDGET . ' USDT olmalı.');
        }
        if ($max < 5 || $max > $budget) {
            throw new HttpError(400, 'Tek emir sınırı 5 USDT ile bütçe arasında olmalı.');
        }
        if ($network === 'live' && $budget > TradeBots::liveMaxUsdt()) {
            throw new HttpError(400, TradeBots::liveCapText());
        }
        $stop = null;
        if ($mode !== 'daily' && ($b['stop_loss_pct'] ?? null) !== null && $b['stop_loss_pct'] !== '') {     // a daily bot's would never be checked
            $stop = is_numeric($b['stop_loss_pct']) ? round((float) $b['stop_loss_pct'], 2) : -1.0;
            if ($stop < 1 || $stop > 90) {
                throw new HttpError(400, 'Zarar durdur yüzdesi 1 ile 90 arasında olmalı (boş bırakılabilir).');
            }
        }
        if ($network === 'live' && $mode !== 'daily' && $stop === null) {
            throw new HttpError(400, 'Gerçek hesapta canlı ve Grok botları için zarar durdur yüzdesi gerekli.');
        }
        $trades = TradeBots::DEFAULT_MAX_TRADES;
        if (($b['max_trades_day'] ?? null) !== null && $b['max_trades_day'] !== '') {
            $trades = is_numeric($b['max_trades_day']) && (float) $b['max_trades_day'] == (int) $b['max_trades_day'] ? (int) $b['max_trades_day'] : 0;
            if ($trades < 1 || $trades > 1000) {
                throw new HttpError(400, 'Günlük en çok işlem sayısı 1 ile 1000 arasında olmalı.');
            }
        }
        return ['mode' => $mode, 'interval' => $interval, 'symbols' => $symbols, 'prompt' => $prompt, 'news' => $mode === 'ai' && !empty($b['news']),
                'name' => mb_substr($name, 0, 120), 'budget' => $budget, 'max_order' => $max, 'stop_loss_pct' => $stop, 'max_trades_day' => $trades];
    }

    /**
     * USDT pairs from a list or a comma-separated text (pure; tested): upper-cased, "BTC" taken as "BTCUSDT" when
     * $loose (what a person typed; a strategy's own list is taken strictly, as the daily bots always did: its "THYAO" is
     * a stock, not a coin), anything else left out, each once, in the order given.
     * @return list<string>
     */
    public static function pairs(mixed $list, bool $loose = true): array
    {
        if (is_string($list)) {
            $list = preg_split('/[\s,;]+/', $list) ?: [];
        }
        $out = [];
        foreach (is_array($list) ? $list : [] as $s) {
            if (!is_string($s)) {
                continue;
            }
            $s = strtoupper(trim($s));
            if ($loose && $s !== '' && !str_ends_with($s, 'USDT')) {
                $s .= 'USDT';
            }
            if (TradeBots::baseOf($s) !== null && !in_array($s, $out, true)) {
                $out[] = $s;
            }
        }
        return $out;
    }

    /** The pairs whose coin has no priced USDT pair on the network (pure; tested). @param list<string> $symbols @param list<string> $bases @return list<string> */
    public static function missingPairs(array $symbols, array $bases): array
    {
        $have = array_flip($bases);
        return array_values(array_filter($symbols, fn($s) => !isset($have[(string) TradeBots::baseOf($s)])));
    }

    /** @return array<string,mixed> the visitor's bot joined with its key */
    private static function bot(string $id): array
    {
        $bot = Db::one("SELECT b.*, k.network, k.key_enc, k.secret_enc FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id
                         WHERE b.id = ? AND b.owner = ? AND k.owner = b.owner AND b.status <> 'deleted'", [(int) $id, Auth::owner()]);
        if (!$bot) {
            throw new HttpError(404, 'Bot bulunamadı.');
        }
        return $bot;
    }

    /**
     * GET /api/exchange/bots/{id}/history: how the bot has done (value against its budget and against holding its coins,
     * the largest fall, the value over time), a Grok bot's last decisions (holds included) and the bot's last orders.
     */
    public static function botHistory(string $id): array
    {
        TradeBots::ensureTables();
        $bot = self::bot($id);
        $botId = (int) $bot['id'];
        $symbols = array_values(array_filter(explode(',', (string) $bot['symbols'])));
        // the newest 20000 marks (208 days of quarter hours) and the first one, for the baselines (twice when fewer: harmless)
        $rows = Db::all('SELECT * FROM ((SELECT at, value_usdt, prices FROM bot_marks WHERE bot_id = ? AND value_usdt IS NOT NULL ORDER BY at DESC LIMIT 20000)
                          UNION ALL (SELECT at, value_usdt, prices FROM bot_marks WHERE bot_id = ? AND value_usdt IS NOT NULL ORDER BY at ASC LIMIT 1)) m ORDER BY at ASC',
            [$botId, $botId]);
        $aiRows = Db::all("SELECT at, targets, reason, confidence, value_usdt FROM bot_marks WHERE bot_id = ? AND kind = 'ai' ORDER BY at DESC LIMIT 60", [$botId]);
        $decisions = array_map(fn($r) => ['at' => TradeBots::isoOf($r['at']), 'targets' => $r['targets'] !== null ? (json_decode((string) $r['targets'], true) ?: new \stdClass()) : null,
            'reason' => $r['reason'], 'confidence' => $r['confidence'] !== null ? (float) $r['confidence'] : null,
            'value' => $r['value_usdt'] !== null ? round((float) $r['value_usdt'], 2) : null], $aiRows);
        // the bars the host's quiet-bar gate kept from Grok (kind 'gate'): not decisions of Grok, so they are folded
        // into runs between the decisions, over the same span (all of them while there are fewer than 60 decisions)
        $since = count($aiRows) >= 60 ? (string) end($aiRows)['at'] : null;
        $gates = array_map(fn($r) => TradeBots::isoOf($r['at']),
            Db::all("SELECT at FROM bot_marks WHERE bot_id = ? AND kind = 'gate'" . ($since !== null ? ' AND at >= ?' : '') . ' ORDER BY at DESC LIMIT 5000',
                $since !== null ? [$botId, $since] : [$botId]));
        $orders = Db::all('SELECT symbol, side, qty, quote_usdt, price, status, note, created_at FROM exchange_orders WHERE bot_id = ? ORDER BY id DESC LIMIT 100', [$botId]);
        $filled = Db::one("SELECT COUNT(*) AS n, COALESCE(SUM(quote_usdt), 0) AS volume FROM exchange_orders WHERE bot_id = ? AND status = 'FILLED'", [$botId]);
        $budget = TradeBots::startBudget($bot);
        return ['bot' => $botId, 'budget_usdt' => $budget, 'stop_base_usdt' => (float) $bot['budget_usdt'],
                'rebased_at' => $bot['rebased_at'] ?? null, 'symbols' => $symbols,
                'perf' => TradeBots::performance(TradeBots::marksOf($rows), $budget, $symbols),
                'decisions' => TradeBots::withGates($decisions, $gates), 'gated' => count($gates), 'orders' => $orders,
                'filled' => ['orders' => (int) $filled['n'], 'volume_usdt' => round((float) $filled['volume'], 2)]];
    }

    /** POST /api/exchange/bots/{id}/{action}: pause | resume | sell (everything the bot bought, at market) | delete. */
    public static function botAction(string $id, string $action): array
    {
        TradeBots::ensureTables();
        $bot = self::bot($id);
        switch ($action) {
            case 'pause':
                Db::exec("UPDATE trade_bots SET status = 'paused' WHERE id = ?", [(int) $bot['id']]);
                return ['status' => 'paused'];
            case 'resume':
                if ($bot['network'] === 'live') {
                    self::liveGate();
                }
                // A bot stopped by its stop-loss and left with nothing but cash starts again from what it has: its stop-loss
                // base (budget_usdt) becomes that cash, so the stop is measured from here and does not fire again at once.
                // The budget it was started with is kept first (initial_budget_usdt, set before budget_usdt moves): its
                // gain is still measured from that, so the loss that stopped it stays on the page. The last weights are
                // forgotten (live and AI bots): the next bar's weights are traded whatever they are.
                $rebase = str_starts_with((string) $bot['last_status'], 'Zarar durdur')
                    && !Db::one('SELECT 1 FROM bot_positions WHERE bot_id = ? AND qty > 0 LIMIT 1', [(int) $bot['id']]);
                Db::exec("UPDATE trade_bots SET status = 'active', last_targets = NULL"
                    . ($rebase ? ', initial_budget_usdt = COALESCE(initial_budget_usdt, budget_usdt), budget_usdt = cash_usdt, rebased_at = CURRENT_TIMESTAMP' : '')
                    . ' WHERE id = ?', [(int) $bot['id']]);
                return ['status' => 'active', 'rebased' => $rebase];
            case 'sell':
                // The bot's lease (TradeBots::lease): a live rebalance under way would otherwise buy after this sale,
                // from the status it read before the pause, and leave the paused bot holding coins.
                if (!TradeBots::lease((int) $bot['id'], false)) {
                    throw new HttpError(409, 'Bot şu an işlem yapıyor; birkaç saniye sonra yeniden dene.');
                }
                try {
                    Db::exec("UPDATE trade_bots SET status = 'paused', last_targets = NULL WHERE id = ?", [(int) $bot['id']]);
                    try {
                        $res = TradeBots::rebalance($bot, [], 'x' . bin2hex(random_bytes(4)));
                    } catch (BinanceError $e) {
                        self::fail($e);
                    }
                } finally {
                    TradeBots::release((int) $bot['id']);
                }
                return ['status' => 'paused', 'orders' => $res['orders']];
            case 'delete':
                $holds = fn() => (bool) Db::one('SELECT 1 FROM bot_positions WHERE bot_id = ? AND qty > 0 LIMIT 1', [(int) $bot['id']]);
                if ($holds() && empty(Http::body()['keep_coins'])) {
                    self::syncQuietly($bot);                // coins sold outside the bot no longer hold up its deletion
                }
                if ($holds() && empty(Http::body()['keep_coins'])) {
                    throw new HttpError(409, 'Botun elinde coin var: önce "Hepsini sat" de, ya da coinler hesabında kalsın diye silmeyi onayla.');
                }
                Db::exec("UPDATE trade_bots SET status = 'deleted' WHERE id = ?", [(int) $bot['id']]);
                return ['status' => 'deleted'];
        }
        throw new HttpError(400, 'action: pause|resume|sell|delete');
    }

    /** The bot's coins brought to the account (TradeBots::syncHeld) under its lease; a busy bot or a failed request: left as they are. */
    private static function syncQuietly(array $bot): void
    {
        if (!TradeBots::lease((int) $bot['id'], false)) {
            return;
        }
        try {
            TradeBots::syncHeld($bot, TradeBots::client($bot));
        } catch (\Throwable $e) {
            error_log('[finsent] bot ' . (int) $bot['id'] . ': coins not checked against the account: ' . $e->getMessage());
        } finally {
            TradeBots::release((int) $bot['id']);
        }
    }

    /**
     * What a sale by hand may take of a coin's free balance (pure; tested): what the bots of the key do not hold, or all
     * of it when the person said to sell the bots' share too ($override). A bot's coins sold here would stay in its
     * books until its next trade corrects them.
     */
    public static function manualFree(float $free, float $botQty, bool $override): float
    {
        return $override ? max(0.0, $free) : max(0.0, $free - max(0.0, $botQty));
    }

    /** The words when a sale by hand would take a bot's coins (pure; tested). @param list<array{name:string, qty:float}> $bots */
    public static function botCoinsText(string $base, array $bots): string
    {
        $who = implode(', ', array_map(fn($b) => '"' . $b['name'] . '" ' . rtrim(rtrim(number_format((float) $b['qty'], 8, ',', '.'), '0'), ','), $bots));
        return "Bu $base bakiyesinin bir kısmı botlarına ait ($who $base tutuyor). Botun coinlerini bot kartındaki \"Hepsini sat\" ile sat; "
            . 'burada satarsan bot onları hâlâ elinde sanır, bir sonraki işleminde düzeltir.';
    }
}
