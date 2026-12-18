<?php

declare(strict_types=1);

namespace FinSent\Services;

use GuzzleHttp\Client;
use GuzzleHttp\Exception\GuzzleException;
use GuzzleHttp\Exception\RequestException;

/**
 * A small client of Binance's spot API, signed with a person's own key (HMAC-SHA256 of the query, the way Binance
 * asks). Two networks: "testnet" (testnet.binance.vision: play money, its own keys) and "live" (api.binance.com).
 * Only what the app does: read the account and the key's permissions, read prices and trading rules, and place
 * market orders. Nothing here can move money out of the account: withdrawals are not part of the spot API at all,
 * and a key that would allow them is refused before it is saved (ExchangeController).
 */
final class Binance
{
    public const NETWORKS = ['testnet' => 'https://testnet.binance.vision', 'live' => 'https://api.binance.com'];
    private const RECV_WINDOW = 10000;
    private static int $offsetMs = 0;          // Binance's clock minus ours, learnt when it says our timestamp is off

    private Client $http;

    public function __construct(private string $network, private string $key, private string $secret, ?Client $http = null)
    {
        if (!isset(self::NETWORKS[$network])) {
            throw new \InvalidArgumentException('network: testnet|live');
        }
        $this->http = $http ?? new Client(['base_uri' => self::NETWORKS[$network], 'timeout' => 20, 'connect_timeout' => 8,
            'headers' => ['User-Agent' => 'finsent/1.0']]);
    }

    /** The signature of a query string (pure; tested against Binance's documented example). */
    public static function sign(string $query, string $secret): string
    {
        return hash_hmac('sha256', $query, $secret);
    }

    /** Whether a text looks like a Binance API key or secret (64 letters and digits). */
    public static function keyShape(string $s): bool
    {
        return (bool) preg_match('/^[A-Za-z0-9]{64}$/', $s);
    }

    /** @param array<string,mixed> $params @return array<mixed> */
    private function call(string $method, string $path, array $params = [], bool $signed = false, bool $retried = false): array
    {
        $headers = $signed ? ['X-MBX-APIKEY' => $this->key] : [];      // the key goes only where it is needed
        if ($signed) {
            $params['recvWindow'] = self::RECV_WINDOW;
            $params['timestamp'] = (int) round(microtime(true) * 1000) + self::$offsetMs;
        }
        $query = http_build_query($params, '', '&', PHP_QUERY_RFC3986);
        if ($signed) {
            $query .= ($query === '' ? '' : '&') . 'signature=' . self::sign($query, $this->secret);
        }
        try {
            $res = $this->http->request($method, $path . ($query !== '' ? '?' . $query : ''), ['headers' => $headers]);
            $out = json_decode((string) $res->getBody(), true);
            return is_array($out) ? $out : [];
        } catch (RequestException $e) {
            $status = $e->getResponse()?->getStatusCode() ?? 0;
            $body = $e->getResponse() ? json_decode((string) $e->getResponse()->getBody(), true) : null;
            $code = is_array($body) ? (int) ($body['code'] ?? 0) : 0;
            $msg = is_array($body) ? (string) ($body['msg'] ?? '') : '';
            if ($code === -1021 && !$retried) {             // our clock is off: learn Binance's and try once more
                $t = json_decode((string) $this->http->request('GET', '/api/v3/time')->getBody(), true);
                if (isset($t['serverTime'])) {
                    self::$offsetMs = (int) $t['serverTime'] - (int) round(microtime(true) * 1000);
                    return $this->call($method, $path, array_diff_key($params, ['timestamp' => 1, 'recvWindow' => 1]), $signed, true);
                }
            }
            throw new BinanceError(self::explain($status, $code, $msg), $code, $status);
        } catch (GuzzleException $e) {
            throw new BinanceError('Binance\'e ulaşılamadı. Biraz sonra yeniden dene.', 0, 0);
        }
    }

    /** What Binance said, in words a person can act on (pure; tested). */
    public static function explain(int $status, int $code, string $msg): string
    {
        return match (true) {
            $status === 451 || $status === 403 && $code === 0 => 'Binance bu sunucunun bulunduğu yerden gelen isteği kabul etmedi.',
            $code === -2015, $code === -2014, $code === -1022 => 'Binance anahtarı kabul etmedi: anahtar ya da gizli anahtar yanlış, anahtarın IP kısıtı bu sunucuya izin vermiyor ya da işlem izni kapalı.',
            $code === -2010 && stripos($msg, 'insufficient') !== false => 'Bakiye yetersiz.',
            $code === -2010 => 'Binance emri reddetti: ' . $msg,
            $code === -1013 || stripos($msg, 'NOTIONAL') !== false || stripos($msg, 'LOT_SIZE') !== false => 'Tutar Binance\'in bu parite için en küçük işlem sınırının altında.',
            $code === -1121 => 'Binance bu pariteyi tanımıyor.',
            $code === -1003 || $status === 429 || $status === 418 => 'Binance çok sık istek gönderildiğini söyledi; biraz sonra yeniden dene.',
            default => 'Binance hatası' . ($code ? " ($code)" : ($status ? " (HTTP $status)" : '')) . ($msg !== '' ? ': ' . mb_substr($msg, 0, 160) : ''),
        };
    }

    // ------------------------------------------------------------------ reads
    /** @return array<string,mixed> balances (non-zero), canTrade and the account's permissions */
    public function account(): array
    {
        return $this->call('GET', '/api/v3/account', ['omitZeroBalances' => 'true'], true);
    }

    /**
     * The key's permissions (live only: the testnet has no such address).
     * @return array<string,mixed> ipRestrict, enableReading, enableSpotAndMarginTrading, enableWithdrawals, enableInternalTransfer, …
     */
    public function restrictions(): array
    {
        return $this->call('GET', '/sapi/v1/account/apiRestrictions', [], true);
    }

    /** @param list<string> $symbols @return array<string,array<string,mixed>> each symbol's rules, by symbol */
    public function rules(array $symbols): array
    {
        if (!$symbols) {
            return [];
        }
        $out = [];
        $r = $this->call('GET', '/api/v3/exchangeInfo', ['symbols' => json_encode(array_values($symbols))]);
        foreach ($r['symbols'] ?? [] as $s) {
            $out[(string) $s['symbol']] = self::filters($s);
        }
        return $out;
    }

    /** Every pair's last price (one request, whatever the account holds). @return array<string,float> */
    public function allPrices(): array
    {
        $out = [];
        foreach ($this->call('GET', '/api/v3/ticker/price') as $p) {
            $out[(string) $p['symbol']] = (float) $p['price'];
        }
        return $out;
    }

    /** @param list<string> $symbols @return array<string,float> */
    public function prices(array $symbols): array
    {
        if (!$symbols) {
            return [];
        }
        $out = [];
        foreach ($this->call('GET', '/api/v3/ticker/price', ['symbols' => json_encode(array_values($symbols))]) as $p) {
            $out[(string) $p['symbol']] = (float) $p['price'];
        }
        return $out;
    }

    /**
     * A symbol's trading rules as the planner needs them (pure; tested): the step of a quantity, the smallest
     * quantity and the smallest order value in the quote currency, and whether it trades at all.
     * @param array<string,mixed> $info one entry of exchangeInfo's symbols
     * @return array{base:string, quote:string, step:string, min_qty:float, min_notional:float, trading:bool, quote_market:bool}
     */
    public static function filters(array $info): array
    {
        $out = ['base' => (string) ($info['baseAsset'] ?? ''), 'quote' => (string) ($info['quoteAsset'] ?? ''), 'step' => '0.00000001',
                'min_qty' => 0.0, 'min_notional' => 5.0, 'trading' => ($info['status'] ?? '') === 'TRADING',
                'quote_market' => (bool) ($info['quoteOrderQtyMarketAllowed'] ?? true)];
        $notional = null;
        $steps = [];
        foreach ($info['filters'] ?? [] as $f) {
            $t = $f['filterType'] ?? '';
            $step = (string) ($f['stepSize'] ?? '0');
            if ($t === 'LOT_SIZE' || $t === 'MARKET_LOT_SIZE') {
                $steps[] = $step;                                               // a market order obeys both: the coarser step wins
                $out['min_qty'] = max($out['min_qty'], (float) ($f['minQty'] ?? 0));
            } elseif ($t === 'NOTIONAL' || $t === 'MIN_NOTIONAL') {
                $notional = max($notional ?? 0.0, (float) ($f['minNotional'] ?? 0));
            }
        }
        if ($notional !== null) {
            $out['min_notional'] = $notional;
        }
        foreach ($steps as $st) {
            if ((float) $st > 0 && ((float) $out['step'] === 1e-8 || (float) $st > (float) $out['step'])) {
                $out['step'] = $st;
            }
        }
        return $out;
    }

    /** A quantity rounded down to the step Binance accepts, as the decimal text it wants (pure; tested). */
    public static function floorStep(float $qty, string $step): string
    {
        $s = rtrim(rtrim($step, '0'), '.');
        $dec = str_contains($s, '.') ? strlen(substr($s, strpos($s, '.') + 1)) : 0;
        $st = (float) $step;
        if ($st <= 0 || $qty <= 0) {
            return '0';
        }
        $n = floor($qty / $st + 1e-9);
        return number_format($n * $st, $dec, '.', '');
    }

    // ------------------------------------------------------------------ orders
    /**
     * A market order: a buy or a sell for an amount of the quote currency (USDT), or a sell of a quantity of the coin.
     * $clientId lets an order be found again by its own name (fs + the app's numbers).
     * @return array<string,mixed> Binance's full answer (executedQty, cummulativeQuoteQty, fills, status, orderId)
     */
    public function marketOrder(string $symbol, string $side, ?string $quoteQty, ?string $qty, string $clientId): array
    {
        $p = ['symbol' => $symbol, 'side' => $side === 'sell' ? 'SELL' : 'BUY', 'type' => 'MARKET', 'newOrderRespType' => 'FULL',
              'newClientOrderId' => substr(preg_replace('/[^A-Za-z0-9._-]/', '', $clientId) ?? 'fs', 0, 36)];
        if ($qty !== null) {
            $p['quantity'] = $qty;
        } else {
            $p['quoteOrderQty'] = $quoteQty;
        }
        return $this->call('POST', '/api/v3/order', $p, true);
    }

    /**
     * What an order's answer means for the account (pure; tested): the coin received or given (net of a fee taken in
     * the coin), the quote currency paid or received (net of a fee taken in it), and the average price. A fee taken in a
     * third coin (BNB) is given apart, as text for the order's note and as amounts per coin (fee_assets) for the caller
     * to price (TradeBots::place).
     * @param array<string,mixed> $order
     * @return array{qty:float, quote:float, price:float, fee_other:string, fee_assets:array<string,float>}
     */
    public static function fillOf(array $order, string $base, string $quote): array
    {
        $qty = (float) ($order['executedQty'] ?? 0);
        $q = (float) ($order['cummulativeQuoteQty'] ?? 0);
        $feeBase = $feeQuote = 0.0;
        $other = [];
        foreach ($order['fills'] ?? [] as $f) {
            $c = (float) ($f['commission'] ?? 0);
            $a = (string) ($f['commissionAsset'] ?? '');
            if ($a === $base) {
                $feeBase += $c;
            } elseif ($a === $quote) {
                $feeQuote += $c;
            } elseif ($c > 0) {
                $other[$a] = ($other[$a] ?? 0) + $c;
            }
        }
        $buy = ($order['side'] ?? 'BUY') === 'BUY';
        return ['qty' => $buy ? $qty - $feeBase : $qty, 'quote' => $buy ? $q + $feeQuote : $q - $feeQuote,
                'price' => $qty > 0 ? $q / $qty : 0.0,
                'fee_other' => implode(', ', array_map(fn($k, $v) => rtrim(rtrim(number_format($v, 8, '.', ''), '0'), '.') . " $k", array_keys($other), $other)),
                'fee_assets' => $other];
    }
}
