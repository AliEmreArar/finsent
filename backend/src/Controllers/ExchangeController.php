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
                                b.last_status, b.last_run_at, b.created_at, k.network, s.name AS strategy_name
                           FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id LEFT JOIN strategies s ON s.id = b.strategy_id
                          WHERE b.owner = ? AND b.status <> ? ORDER BY b.id', [$owner, 'deleted']);
        $ids = array_map(fn($b) => (int) $b['id'], $bots);
        $pos = $ids ? Db::all('SELECT bot_id, symbol, qty, cost_usdt FROM bot_positions WHERE bot_id IN (' . implode(',', $ids) . ')') : [];
        foreach ($bots as &$b) {
            $b['symbols'] = array_values(array_filter(explode(',', (string) $b['symbols'])));
            $b['positions'] = array_values(array_map(fn($p) => ['symbol' => $p['symbol'], 'qty' => (float) $p['qty'], 'cost_usdt' => (float) $p['cost_usdt']],
                array_filter($pos, fn($p) => (int) $p['bot_id'] === (int) $b['id'])));
            foreach (['budget_usdt', 'cash_usdt', 'max_order_usdt'] as $k) {
                $b[$k] = (float) $b[$k];
            }
            $sig = Db::one('SELECT as_of, targets, status FROM bot_signals WHERE bot_id = ? ORDER BY as_of DESC LIMIT 1', [(int) $b['id']]);
            $b['last_signal'] = $sig ? ['as_of' => $sig['as_of'], 'targets' => json_decode((string) $sig['targets'], true), 'status' => $sig['status']] : null;
        }
        unset($b);
        $orders = Db::all('SELECT id, network, bot_id, symbol, side, qty, quote_usdt, price, status, note, created_at FROM exchange_orders
                            WHERE owner = ? ORDER BY id DESC LIMIT 50', [$owner]);
        return ['vault' => Vault::enabled(), 'keys' => $keys, 'bots' => $bots, 'orders' => $orders,
                'limits' => ['bots' => TradeBots::MAX_BOTS, 'symbols' => TradeBots::MAX_SYMBOLS, 'min_budget' => TradeBots::MIN_BUDGET]];
    }

    /** POST /api/exchange/keys {network, api_key, api_secret}: checked with Binance, then kept encrypted. */
    public static function saveKey(): array
    {
        TradeBots::ensureTables();
        if (!Vault::enabled()) {
            throw new HttpError(503, 'Bu kurulumda Binance bağlantısı kapalı: uygulamanın sahibi FINSENT_VAULT_KEY ayarını eklemeli.');
        }
        $b = Http::body();
        $network = self::network($b['network'] ?? '');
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
                    'enableInternalTransfer', 'enableMargin', 'enableFutures', 'permitsUniversalTransfer']));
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
        $all = $side === 'sell' && !empty($b['all']);
        $quote = is_numeric($b['quote_usdt'] ?? null) ? floor((float) $b['quote_usdt'] * 100) / 100 : 0.0;
        if (!$all && ($quote <= 0 || $quote > 1_000_000)) {
            throw new HttpError(400, 'USDT olarak bir tutar gir.');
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
            if ($all) {
                $free = 0.0;
                foreach ($client->account()['balances'] ?? [] as $x) {
                    if ($x['asset'] === $base) {
                        $free = (float) $x['free'];
                    }
                }
                $qty = Binance::floorStep($free, (string) $rules['step']);
                if ((float) $qty <= 0) {
                    throw new HttpError(400, "Hesapta satılacak serbest $base yok.");
                }
                $px = $client->prices([$symbol])[$symbol] ?? 0.0;
                if ($px > 0 && (float) $qty * $px < (float) $rules['min_notional']) {
                    throw new HttpError(400, "Serbest $base bakiyesinin değeri yaklaşık " . number_format((float) $qty * $px, 2, ',', '.')
                        . ' USDT; Binance bu paritede en az ' . rtrim(rtrim(number_format((float) $rules['min_notional'], 2, '.', ''), '0'), '.')
                        . ' USDT\'lik işlem kabul ediyor. Bu kadar küçük bakiye ("toz") satılamaz.');
                }
            } elseif ($quote < (float) $rules['min_notional']) {
                throw new HttpError(400, "$symbol için en küçük işlem tutarı " . rtrim(rtrim(number_format((float) $rules['min_notional'], 2, '.', ''), '0'), '.') . ' USDT.');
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
    /** POST /api/exchange/bots {network, strategy_id, budget_usdt, max_order_usdt}: a saved strategy starts trading. */
    public static function createBot(): array
    {
        TradeBots::ensureTables();
        StrategyController::ensureTable();
        $b = Http::body();
        $owner = Auth::owner();
        $row = self::keyRow(self::network($b['network'] ?? ''));
        $strategy = Db::one('SELECT id, name, config FROM strategies WHERE id = ? AND owner = ?', [(int) ($b['strategy_id'] ?? 0), $owner]);
        if (!$strategy) {
            throw new HttpError(404, 'Strateji bulunamadı: önce Strateji Laboratuvarı\'nda kaydet.');
        }
        $cfg = json_decode((string) $strategy['config'], true) ?: [];
        $symbols = array_values(array_unique(array_filter(array_map(fn($s) => strtoupper((string) $s), $cfg['symbols'] ?? []), fn($s) => TradeBots::baseOf($s) !== null)));
        if (!$symbols) {
            throw new HttpError(400, 'Bu strateji kripto paritesi (ör. BTCUSDT) işlemiyor. Laboratuvarda kripto piyasasını seçip USDT pariteleriyle kaydet.');
        }
        if (count($symbols) > TradeBots::MAX_SYMBOLS) {
            throw new HttpError(400, 'Bir bot en çok ' . TradeBots::MAX_SYMBOLS . ' parite işler.');
        }
        if (($cfg['timeframe'] ?? '1d') !== '1d') {
            throw new HttpError(400, 'Botlar şimdilik günlük mumla çalışan stratejileri işletiyor (stratejinin zaman dilimi: günlük).');
        }
        $budget = is_numeric($b['budget_usdt'] ?? null) ? round((float) $b['budget_usdt'], 2) : 0.0;
        $max = is_numeric($b['max_order_usdt'] ?? null) ? round((float) $b['max_order_usdt'], 2) : $budget;
        if ($budget < TradeBots::MIN_BUDGET || $budget > 1_000_000) {
            throw new HttpError(400, 'Bütçe en az ' . TradeBots::MIN_BUDGET . ' USDT olmalı.');
        }
        if ($max < 5 || $max > $budget) {
            throw new HttpError(400, 'Tek emir sınırı 5 USDT ile bütçe arasında olmalı.');
        }
        if ((int) Db::one("SELECT COUNT(*) AS n FROM trade_bots WHERE owner = ? AND status IN ('active','paused')", [$owner])['n'] >= TradeBots::MAX_BOTS) {
            throw new HttpError(400, 'En çok ' . TradeBots::MAX_BOTS . ' bot çalıştırabilirsin; önce birini sil.');
        }
        if ($row['network'] === 'live' && empty($b['confirm_live'])) {
            throw new HttpError(400, 'Gerçek hesapta bot açmak için onay kutusunu işaretle.');
        }
        Db::exec('INSERT INTO trade_bots (owner, key_id, strategy_id, name, symbols, budget_usdt, cash_usdt, max_order_usdt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [$owner, (int) $row['id'], (int) $strategy['id'], mb_substr((string) $strategy['name'], 0, 120), implode(',', $symbols), $budget, $budget, $max]);
        return ['id' => (int) Db::pdo()->lastInsertId(), 'symbols' => $symbols];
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
                Db::exec("UPDATE trade_bots SET status = 'active' WHERE id = ?", [(int) $bot['id']]);
                return ['status' => 'active'];
            case 'sell':
                Db::exec("UPDATE trade_bots SET status = 'paused' WHERE id = ?", [(int) $bot['id']]);
                try {
                    $res = TradeBots::rebalance($bot, [], 'x' . bin2hex(random_bytes(4)));
                } catch (BinanceError $e) {
                    self::fail($e);
                }
                return ['status' => 'paused', 'orders' => $res['orders']];
            case 'delete':
                if (Db::one('SELECT 1 FROM bot_positions WHERE bot_id = ? AND qty > 0 LIMIT 1', [(int) $bot['id']]) && empty(Http::body()['keep_coins'])) {
                    throw new HttpError(409, 'Botun elinde coin var: önce "Hepsini sat" de, ya da coinler hesabında kalsın diye silmeyi onayla.');
                }
                Db::exec("UPDATE trade_bots SET status = 'deleted' WHERE id = ?", [(int) $bot['id']]);
                return ['status' => 'deleted'];
        }
        throw new HttpError(400, 'action: pause|resume|sell|delete');
    }
}
