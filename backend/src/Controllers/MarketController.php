<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Markets;
use FinSent\Sentiment;

final class MarketController
{
    /** @return list<array<string,mixed>> */
    public static function symbols(): array
    {
        $q = Http::query('q');
        $market = Markets::valid(Http::query('market'));
        if ($market !== 'bist') {
            return self::worldSymbols($market, $q);
        }
        $params = [];
        // The list is Borsa İstanbul's stocks only. Gold, FX and the indices used to be in it and, with no
        // disclosures and no market value, sorted last: past the limit, so the search never found them.
        // The pages keep their own short list of them (app.js SEARCH_EXTRA); a prefix search still finds them here.
        $where = 'WHERE ' . Markets::bistRows('m');
        if ($q !== null) {
            $where = "WHERE m.source NOT IN ('crypto', 'us') AND m.symbol LIKE ?";
            $params[] = strtoupper($q) . '%';
        }
        return Db::all(
            "SELECT m.symbol, c.title, m.close, m.pct_change, m.trade_date, m.volume_try,
                    COALESCE(ds.n, 0) AS disclosures, ds.avg_score
               FROM market_daily m
               JOIN (SELECT symbol, MAX(trade_date) AS d FROM market_daily GROUP BY symbol) last
                 ON last.symbol = m.symbol AND last.d = m.trade_date
               LEFT JOIN companies c ON c.symbol = m.symbol
               LEFT JOIN (SELECT d.symbol, COUNT(*) AS n, AVG(s.score) AS avg_score
                            FROM disclosures d JOIN v_sentiment s USING (disclosure_id)
                           GROUP BY d.symbol) ds ON ds.symbol = m.symbol
               $where
              ORDER BY disclosures DESC, m.market_cap_try DESC
              LIMIT 1000",
            $params
        );
    }

    /** The symbols of a crypto / US market that traded on its newest day, most traded first. @return list<array<string,mixed>> */
    private static function worldSymbols(string $market, ?string $q): array
    {
        $last = Markets::lastDay($market);
        if ($last === null) {
            return [];
        }
        $params = [$market, $last];
        $like = '';
        if ($q !== null) {
            $like = ' AND m.symbol LIKE ?';
            $params[] = strtoupper($q) . '%';
        }
        return Db::all(
            "SELECT m.symbol, c.title, m.close, m.pct_change, m.trade_date, 0 AS disclosures, NULL AS avg_score
               FROM market_daily m LEFT JOIN companies c ON c.symbol = m.symbol
              WHERE m.source = ? AND m.trade_date = ?$like
              ORDER BY m.volume_try DESC LIMIT 700",
            $params
        );
    }

    /**
     * GET /api/quote/{symbol}: the price now; when the source fails, the last price known (marked stale, with the
     * header X-FinSent-Stale). quote() itself stays strict: paper fills and alerts never use a stale price.
     * @return array<string,mixed>
     */
    public static function quoteOrLast(string $symbol): array
    {
        $symbol = Http::symbol($symbol);                     // 400 stays 400
        try {
            return self::quote($symbol) + ['stale' => false, 'stale_from' => null, 'as_of' => null];
        } catch (HttpError | \PDOException $e) {
            $last = self::lastKnown($symbol);
            if ($last === null) {
                throw $e;                                    // nothing stored at all: the old answer
            }
            header('X-FinSent-Stale: 1');
            return $last;
        }
    }

    /**
     * The last price known for a symbol: the newer of the last quote file (any age) and the always-on host's
     * market_live row, or else the last daily close; null when there is none of them.
     * @return array<string,mixed>|null
     */
    private static function lastKnown(string $symbol): ?array
    {
        $file = self::readJson(sys_get_temp_dir() . "/finsent_quote_$symbol.json");
        $cached = $file !== null && isset($file['price']) ? self::fromCache($file, $symbol) : null;
        $live = null;
        try {
            $row = Db::one('SELECT price, prev_close, change_pct, day_high, day_low, volume, bar_time FROM market_live WHERE symbol = ?', [$symbol]);
            $live = $row ? self::fromLive($row, $symbol) : null;
        } catch (\PDOException $e) {
            if (!LiveController::missingTable($e)) {
                error_log('[finsent] last known price: ' . $e->getMessage());     // the database is down: the file may still answer
            }
        }
        $pick = self::newer($cached, $live);
        if ($pick !== null) {
            return $pick;
        }
        try {
            $row = Db::one('SELECT trade_date, close, high, low, pct_change FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        } catch (\PDOException $e) {
            error_log('[finsent] last known price: ' . $e->getMessage());
            return null;
        }
        return $row ? self::fromClose($row, $symbol) : null;
    }

    /** A kept quote, as the last known price (pure). @param array<string,mixed> $q @return array<string,mixed> */
    public static function fromCache(array $q, string $symbol): array
    {
        $keys = ['symbol' => $symbol, 'price' => null, 'previous_close' => null, 'change_pct' => null, 'day_high' => null, 'day_low' => null,
                 'volume' => null, 'market_time' => null, 'name' => self::NAMES[$symbol] ?? null, 'source' => null, 'intraday' => []];
        $out = [];
        foreach ($keys as $k => $default) {
            $out[$k] = array_key_exists($k, $q) ? $q[$k] : $default;
        }
        return $out + ['cached' => true, 'stale' => true, 'stale_from' => 'cache', 'as_of' => $out['market_time']];
    }

    /**
     * The always-on host's last price (market_live, written every 15 minutes from its own address, so independent of
     * what the source does to this copy's), in the quote's shape (pure; tested). bar_time is Istanbul wall-clock time.
     * @param array<string,mixed> $row
     * @return array<string,mixed>
     */
    public static function fromLive(array $row, string $symbol): array
    {
        $num = fn($v): ?float => $v === null ? null : (float) $v;
        $at = $row['bar_time'] !== null ? (new \DateTimeImmutable((string) $row['bar_time'], new \DateTimeZone('Europe/Istanbul')))->format('c') : null;
        return ['symbol' => $symbol, 'price' => (float) $row['price'], 'previous_close' => $num($row['prev_close']), 'change_pct' => $num($row['change_pct']),
                'day_high' => $num($row['day_high']), 'day_low' => $num($row['day_low']), 'volume' => $num($row['volume']), 'market_time' => $at,
                'name' => self::NAMES[$symbol] ?? null, 'source' => "FinSent sunucusu (15 dk'da bir)", 'intraday' => [], 'cached' => false,
                'stale' => true, 'stale_from' => 'live', 'as_of' => $at];
    }

    /**
     * The last daily close, in the quote's shape (pure; tested). market_daily.pct_change is a fraction (0.0125 for
     * +1.25 %: the pipeline's pandas pct_change), the quote's change_pct is in percent. No market_time: the page
     * then draws no live candle and keeps its header.
     * @param array<string,mixed> $row
     * @return array<string,mixed>
     */
    public static function fromClose(array $row, string $symbol): array
    {
        $close = (float) $row['close'];
        $pct = $row['pct_change'] !== null ? (float) $row['pct_change'] : null;
        return ['symbol' => $symbol, 'price' => $close, 'previous_close' => $pct !== null && $pct > -1 ? round($close / (1 + $pct), 6) : null,
                'change_pct' => $pct !== null ? round($pct * 100, 4) : null, 'day_high' => $row['high'] !== null ? (float) $row['high'] : null,
                'day_low' => $row['low'] !== null ? (float) $row['low'] : null, 'volume' => null, 'market_time' => null,
                'name' => self::NAMES[$symbol] ?? null, 'source' => 'Günlük kapanış', 'intraday' => [], 'cached' => false,
                'stale' => true, 'stale_from' => 'close', 'as_of' => (string) $row['trade_date']];
    }

    /** The more recent of two last-known prices by market_time (pure; tested). @return array<string,mixed>|null */
    public static function newer(?array $a, ?array $b): ?array
    {
        if ($a === null || $b === null) {
            return $a ?? $b;
        }
        $ta = is_string($a['market_time'] ?? null) ? strtotime($a['market_time']) : false;
        $tb = is_string($b['market_time'] ?? null) ? strtotime($b['market_time']) : false;
        if ($ta === false || $tb === false) {
            return $ta !== false ? $a : ($tb !== false ? $b : $a);
        }
        return $tb > $ta ? $b : $a;
    }

    /** A cache file's data, or null: an empty, half-written or corrupt file is a miss, never an error. @return array<mixed>|null */
    public static function readJson(string $file): ?array
    {
        $d = is_file($file) ? json_decode((string) @file_get_contents($file), true) : null;
        return is_array($d) ? $d : null;
    }

    /** Writes a cache file whole or not at all (another request may be reading it). */
    public static function writeJson(string $file, array $data): void
    {
        $tmp = $file . '.' . getmypid() . '.tmp';
        if (@file_put_contents($tmp, json_encode($data, JSON_UNESCAPED_UNICODE)) !== false) {
            @rename($tmp, $file);
        }
    }

    /** How long a failing source is left alone (pure): five minutes after it said "slow down" (429, 418), else one. */
    public static function downSeconds(string $held): int
    {
        return in_array(trim($held), ['418', '429'], true) ? 300 : 60;
    }

    /** Before calling a source out: a failure a moment ago answers at once, without paying the time-out again. */
    private static function checkSource(string $source, string $what): void
    {
        $mark = sys_get_temp_dir() . "/finsent_down_$source";
        if (is_file($mark) && time() - (int) @filemtime($mark) < self::downSeconds((string) @file_get_contents($mark))) {
            throw new HttpError(502, $what);
        }
    }

    /**
     * A source failed: why goes to the log (its status or the kind of error, never a body), and when the source itself
     * is down or says "slow down" (no answer, 5xx, 418, 429) it is left alone a while. A 404 or 400 is about the one
     * symbol asked for, not the source: other symbols are still asked.
     */
    private static function sourceFailed(string $source, string $detail, \Throwable $e): void
    {
        $status = $e instanceof \GuzzleHttp\Exception\RequestException && $e->getResponse() ? $e->getResponse()->getStatusCode() : null;
        error_log("[finsent] $source $detail: " . ($status ?? get_class($e)));
        if ($status === null || $status >= 500 || in_array($status, [418, 429], true)) {
            @file_put_contents(sys_get_temp_dir() . "/finsent_down_$source", in_array($status, [418, 429], true) ? (string) $status : '');
        }
    }

    /**
     * The price now. Borsa İstanbul and US stocks: Yahoo Finance's chart API (free; BIST about
     * 15 minutes behind). Crypto: Binance's public ticker (live). Cached for 60 s in a temp file.
     * @return array<string,mixed>
     */
    public static function quote(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        $cache = self::quoteFile($symbol);
        if (is_file($cache) && time() - filemtime($cache) < 60 && ($kept = self::readJson($cache)) !== null) {
            return $kept + ['cached' => true];
        }
        if (!self::known($symbol)) {
            throw new HttpError(404, "$symbol bulunamadı");          // a made-up symbol is never sent to the source
        }
        if (Markets::of($symbol) === 'crypto') {
            $out = self::cryptoQuote($symbol);
            self::writeJson($cache, $out);
            return $out + ['cached' => false];
        }
        $data = self::rowsFor($symbol, '5m', '1d', 60, 8);
        $res = ['meta' => $data['meta'], 'timestamp' => array_column($data['rows'], 0),
                'indicators' => ['quote' => [['close' => array_column($data['rows'], 4)]]]];
        if (!empty($res['meta']['chartPreviousClose']) && isset($res['meta']['regularMarketPrice']) && empty($res['meta']['regularMarketChangePercent'])) {
            $res['meta']['regularMarketChangePercent'] = ($res['meta']['regularMarketPrice'] / $res['meta']['chartPreviousClose'] - 1) * 100;
        }
        $m = $res['meta'];
        $closes = $res['indicators']['quote'][0]['close'] ?? [];
        $points = [];
        foreach ($res['timestamp'] ?? [] as $i => $ts) {
            if (isset($closes[$i])) {
                $points[] = ['t' => date('c', $ts), 'p' => round((float) $closes[$i], 4)];
            }
        }
        $out = [
            'symbol' => $symbol,
            'price' => $m['regularMarketPrice'] ?? null,
            'previous_close' => $m['chartPreviousClose'] ?? $m['previousClose'] ?? null,
            'change_pct' => $m['regularMarketChangePercent'] ?? null,
            'day_high' => $m['regularMarketDayHigh'] ?? null,
            'day_low' => $m['regularMarketDayLow'] ?? null,
            'volume' => $m['regularMarketVolume'] ?? null,
            'market_time' => isset($m['regularMarketTime']) ? date('c', (int) $m['regularMarketTime']) : null,
            'name' => self::NAMES[$symbol] ?? $m['longName'] ?? $m['shortName'] ?? null,
            'source' => Markets::of($symbol) === 'us' ? 'Yahoo Finance' : 'Yahoo Finance (gecikmeli)',
            'intraday' => $points,
        ];
        self::writeJson($cache, $out);
        return $out + ['cached' => false];
    }

    private static function quoteFile(string $symbol): string
    {
        return sys_get_temp_dir() . "/finsent_quote_$symbol.json";
    }

    /** Seconds since this symbol's quote file was written, or null when there is none (the alert check's turn order). */
    public static function quoteAge(string $symbol): ?int
    {
        $file = self::quoteFile(Http::symbol($symbol));
        $at = is_file($file) ? @filemtime($file) : false;
        return $at === false ? null : max(0, time() - $at);
    }

    /** The kept quote of a symbol, whatever its age (the caller looked at quoteAge), or null. @return array<string,mixed>|null */
    public static function keptQuote(string $symbol): ?array
    {
        $q = self::readJson(self::quoteFile(Http::symbol($symbol)));
        return $q !== null && isset($q['price']) ? $q + ['cached' => true] : null;
    }

    /**
     * Whether a symbol is one the app knows: an instrument, or a row in companies or market_daily (both by key). A
     * database that cannot be asked does not stop a quote: the source is the fallback for exactly that case.
     */
    private static function known(string $symbol): bool
    {
        if (self::isInstrument($symbol)) {
            return true;
        }
        try {
            return Db::one('SELECT 1 AS k FROM companies WHERE symbol = ? UNION ALL SELECT 1 FROM market_daily WHERE symbol = ? LIMIT 1',
                [$symbol, $symbol]) !== null;
        } catch (\PDOException $e) {
            error_log('[finsent] quote: ' . $e->getMessage());
            return true;
        }
    }

    /** Latest direction forecast (analogs + model) written by the pipeline. @return array<string,mixed> */
    public static function forecast(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        $row = Db::one('SELECT as_of, payload, created_at FROM forecasts WHERE symbol = ? ORDER BY as_of DESC LIMIT 1', [$symbol]);
        if (!$row) {
            throw new HttpError(404, "$symbol için tahmin yok");
        }
        return ['symbol' => $symbol, 'created_at' => $row['created_at']] + json_decode((string) $row['payload'], true);
    }

    /** Binance's 24-hour ticker and the last day of 5-minute closes, in the shape of a Yahoo quote. @return array<string,mixed> */
    private static function cryptoQuote(string $symbol): array
    {
        $t = self::binance('/api/v3/ticker/24hr', ['symbol' => $symbol], 30);
        $points = [];
        foreach (self::binance('/api/v3/klines', ['symbol' => $symbol, 'interval' => '5m', 'limit' => 288], 60) as $k) {
            $points[] = ['t' => date('c', intdiv((int) $k[0], 1000)), 'p' => (float) $k[4]];
        }
        return [
            'symbol' => $symbol,
            'price' => (float) $t['lastPrice'],
            'previous_close' => (float) $t['openPrice'],
            'change_pct' => (float) $t['priceChangePercent'],
            'day_high' => (float) $t['highPrice'],
            'day_low' => (float) $t['lowPrice'],
            'volume' => (float) $t['quoteVolume'],
            'market_time' => date('c', intdiv((int) $t['closeTime'], 1000)),
            'name' => Db::one('SELECT title FROM companies WHERE symbol = ?', [$symbol])['title'] ?? null,
            'source' => 'Binance (canlı, son 24 saat)',
            'intraday' => $points,
        ];
    }

    /** A cached GET on Binance's public market-data API (no key). @return array<int|string,mixed> */
    private static function binance(string $path, array $query, int $ttl): array
    {
        $cache = sys_get_temp_dir() . '/finsent_bn_' . md5($path . json_encode($query)) . '.json';
        if (is_file($cache) && time() - filemtime($cache) < $ttl && ($kept = self::readJson($cache)) !== null) {
            return $kept;
        }
        self::checkSource('binance', 'Binance verisi alınamadı');
        $client = new \GuzzleHttp\Client(['timeout' => 15, 'headers' => ['User-Agent' => 'finsent/1.0 (personal research project)']]);
        try {
            $resp = $client->get('https://api.binance.com' . $path, ['query' => $query]);
        } catch (\GuzzleHttp\Exception\GuzzleException $e) {
            self::sourceFailed('binance', $path, $e);
            throw new HttpError(502, 'Binance verisi alınamadı');
        }
        $data = json_decode((string) $resp->getBody(), true);
        if (!is_array($data)) {
            throw new HttpError(502, 'Binance yanıtı okunamadı');
        }
        self::writeJson($cache, $data);
        return $data;
    }

    /** Non-equity instruments (gold, silver, FX, indices): Yahoo tickers and derived gram prices. */
    public const YAHOO = ['XAUUSD' => 'GC=F', 'XAGUSD' => 'SI=F', 'XPTUSD' => 'PL=F', 'XPDUSD' => 'PA=F',
                          'USDTRY' => 'USDTRY=X', 'EURTRY' => 'EURTRY=X', 'XU100' => 'XU100.IS', 'SPX' => '^GSPC'];
    public const DERIVED = ['ALTIN' => ['XAUUSD', 'USDTRY'], 'GUMUS' => ['XAGUSD', 'USDTRY'],
                            'PLATIN' => ['XPTUSD', 'USDTRY'], 'PALADYUM' => ['XPDUSD', 'USDTRY']];
    public const USD_QUOTED = ['XAUUSD', 'XAGUSD', 'XPTUSD', 'XPDUSD', 'SPX'];
    /** What the instruments are called on screen (a future's own name at the source is "Gold Feb 27"). */
    public const NAMES = [
        'ALTIN' => 'Gram altın (TL)', 'GUMUS' => 'Gram gümüş (TL)', 'PLATIN' => 'Gram platin (TL)', 'PALADYUM' => 'Gram paladyum (TL)',
        'XAUUSD' => 'Ons altın (USD)', 'XAGUSD' => 'Ons gümüş (USD)', 'XPTUSD' => 'Platin ons (USD)', 'XPDUSD' => 'Paladyum ons (USD)',
        'USDTRY' => 'Dolar / TL', 'EURTRY' => 'Euro / TL', 'XU100' => 'BIST 100 endeksi', 'SPX' => 'S&P 500 endeksi',
    ];
    public const OZ = 31.1034768;       // grams in a troy ounce
    /** How long the source's 404 for a ticker (unknown or delisted) is believed. */
    private const NO_DATA_SECONDS = 600;

    public static function isInstrument(string $symbol): bool
    {
        return isset(self::YAHOO[$symbol]) || isset(self::DERIVED[$symbol]);
    }

    /** Priced in dollars: the dollar instruments, crypto pairs (USDT) and US stocks. */
    public static function usdQuoted(string $symbol): bool
    {
        return in_array($symbol, self::USD_QUOTED, true) || Markets::isWorld($symbol);
    }

    public static function yahooTicker(string $symbol): string
    {
        if (isset(self::YAHOO[$symbol])) {
            return self::YAHOO[$symbol];
        }
        return Markets::of($symbol) === 'us' ? (Markets::US_YAHOO[$symbol] ?? $symbol) : "$symbol.IS";
    }

    /** Raw Yahoo chart rows [ts, o, h, l, c, v], cached. $timeout: 20 s for the long histories; the quote path asks for 8. */
    private static function yahooRaw(string $ticker, string $yInt, string $yRange, int $ttl = 600, int $timeout = 20): array
    {
        $cache = sys_get_temp_dir() . '/finsent_bars_' . preg_replace('/[^A-Za-z0-9]/', '_', $ticker) . "_{$yInt}_{$yRange}.json";
        if (is_file($cache) && time() - filemtime($cache) < $ttl && ($kept = self::readJson($cache)) !== null) {
            return $kept;
        }
        // a ticker the source does not know (its 404: unknown or delisted) is not asked again for a while
        $miss = $cache . '.none';
        if (is_file($miss) && time() - (int) @filemtime($miss) < self::NO_DATA_SECONDS) {
            throw new HttpError(404, "$ticker için veri yok");
        }
        self::checkSource('yahoo', 'Yahoo Finance verisi alınamadı');
        $client = new \GuzzleHttp\Client(['timeout' => $timeout, 'headers' => ['User-Agent' => 'finsent/1.0 (personal research project)']]
            + ($timeout < 20 ? ['connect_timeout' => 4] : []));
        try {
            $resp = $client->get('https://query1.finance.yahoo.com/v8/finance/chart/' . rawurlencode($ticker),
                ['query' => ['interval' => $yInt, 'range' => $yRange]]);
        } catch (\GuzzleHttp\Exception\GuzzleException $e) {
            if ($e instanceof \GuzzleHttp\Exception\RequestException && $e->getResponse()?->getStatusCode() === 404) {
                @touch($miss);                                       // about this ticker, not the source: others are still asked
                throw new HttpError(404, "$ticker için veri yok");
            }
            self::sourceFailed('yahoo', $ticker, $e);
            throw new HttpError(502, 'Yahoo Finance verisi alınamadı');
        }
        $res = json_decode((string) $resp->getBody(), true)['chart']['result'][0] ?? null;
        if (!$res || empty($res['timestamp'])) {
            // No mark here: an empty answer for a real ticker (a day before its first delayed bar, a one-off) passes
            // within a minute, and the quote's 5m/1d request shares this file; ten minutes without a price would
            // leave paper orders and alerts with nothing at the open.
            throw new HttpError(404, "$ticker için gün içi veri yok");
        }
        $q = $res['indicators']['quote'][0];
        $raw = [];
        foreach ($res['timestamp'] as $i => $ts) {
            if (isset($q['close'][$i])) {
                $raw[] = [$ts, $q['open'][$i], $q['high'][$i], $q['low'][$i], $q['close'][$i], $q['volume'][$i] ?? 0];
            }
        }
        self::writeJson($cache, ['meta' => $res['meta'], 'rows' => $raw]);
        return ['meta' => $res['meta'], 'rows' => $raw];
    }

    /** Rows for any symbol; a gram price (gold, silver, platinum, palladium) = ounce x USD/TRY / 31.1 on matching timestamps. */
    private static function rowsFor(string $symbol, string $yInt, string $yRange, int $ttl = 600, int $timeout = 20): array
    {
        if (!isset(self::DERIVED[$symbol])) {
            return self::yahooRaw(self::yahooTicker($symbol), $yInt, $yRange, $ttl, $timeout);
        }
        [$oz, $fx] = self::DERIVED[$symbol];
        $a = self::yahooRaw(self::yahooTicker($oz), $yInt, $yRange, $ttl, $timeout);
        $b = self::yahooRaw(self::yahooTicker($fx), $yInt, $yRange, $ttl, $timeout);
        $fxRows = $b['rows'];
        $k = 0;
        $rate = null;
        $rows = [];
        foreach ($a['rows'] as [$ts, $o, $h, $l, $c, $v]) {
            while ($k < count($fxRows) && $fxRows[$k][0] <= $ts) {
                $rate = $fxRows[$k++][4];
            }
            $rate ??= $fxRows[0][4] ?? null;
            if ($rate) {
                $f = $rate / self::OZ;
                $rows[] = [$ts, $o * $f, $h * $f, $l * $f, $c * $f, 0];
            }
        }
        $meta = $a['meta'];
        $fxNow = (float) ($b['meta']['regularMarketPrice'] ?? end($fxRows)[4]);
        // Yesterday's gram price is yesterday's ounce at yesterday's rate. Scaling both ends by today's
        // rate, as this once did, left the dollar's own move out of the day's change.
        $fxPrev = (float) ($b['meta']['chartPreviousClose'] ?? $b['meta']['previousClose'] ?? 0) ?: $fxNow;
        foreach (['regularMarketPrice' => $fxNow, 'regularMarketDayHigh' => $fxNow, 'regularMarketDayLow' => $fxNow,
                  'chartPreviousClose' => $fxPrev, 'previousClose' => $fxPrev] as $f => $rate) {
            if (isset($meta[$f])) {
                $meta[$f] = $meta[$f] * $rate / self::OZ;
            }
        }
        unset($meta['regularMarketChangePercent']);        // the ounce's own, if the source sent one
        if (!empty($meta['chartPreviousClose']) && isset($meta['regularMarketPrice'])) {
            $meta['regularMarketChangePercent'] = ($meta['regularMarketPrice'] / $meta['chartPreviousClose'] - 1) * 100;
        }
        $meta['longName'] = self::NAMES[$symbol] ?? $symbol;
        return ['meta' => $meta, 'rows' => $rows];
    }

    public const RANGES = ['1m' => '-1 month', '3m' => '-3 months', '6m' => '-6 months', '1y' => '-1 year',
                           '3y' => '-3 years', '5y' => '-5 years', 'all' => '-40 years'];
    public const INTERVALS = ['15m', '1h', '4h', '1d', '1w', '1mo'];

    /**
     * Candles for any interval / currency (shared by the chart API and the agent tools).
     * @return array{bars: list<array<string,mixed>>, from: string, to: string}
     */
    public static function loadBars(string $symbol, string $interval = '1d', string $range = '6m',
                                    string $currency = 'TRY', ?string $from = null, ?string $to = null): array
    {
        $to ??= Db::one('SELECT MAX(trade_date) AS d FROM market_daily WHERE symbol = ?', [$symbol])['d'];
        if ($to === null) {
            throw new HttpError(404, "$symbol için piyasa verisi yok");
        }
        if (!isset(self::RANGES[$range])) {
            throw new HttpError(400, 'range must be one of ' . implode(', ', array_keys(self::RANGES)));
        }
        $currency = strtoupper($currency);
        if (!in_array($interval, self::INTERVALS, true) || !in_array($currency, ['TRY', 'USD'], true)) {
            throw new HttpError(400, 'interval: 15m|1h|4h|1d|1w|1mo, currency: TRY|USD');
        }
        $from ??= (new \DateTimeImmutable($to))->modify(self::RANGES[$range])->format('Y-m-d');
        if (in_array($interval, ['15m', '1h', '4h'], true)) {
            // intraday history is limited by Yahoo: ~3 years of hourly, ~60 days of 15-minute bars
            $bars = self::intradayBars($symbol, $interval);
            $from = $bars ? substr($bars[0]['trade_date'], 0, 10) : $from;
        } else {
            $bars = Db::all(
                'SELECT trade_date, open, high, low, close, volume_try, usd_try, open_is_estimated
                   FROM market_daily WHERE symbol = ? AND trade_date BETWEEN ? AND ? ORDER BY trade_date',
                [$symbol, $from, $to]
            );
            if ($interval !== '1d') {
                $bars = self::aggregate($bars, $interval);
            }
        }
        $usdQuoted = self::usdQuoted($symbol);
        if ($currency === 'USD' && !$usdQuoted) {
            $bars = self::toUsd($bars, $from, $to, $symbol);
        } elseif ($currency === 'TRY' && $usdQuoted) {
            $bars = self::toUsd($bars, $from, $to, 'USDTRY', true);
        }
        return ['bars' => $bars, 'from' => $from, 'to' => $to];
    }

    /** @return array<string,mixed> */
    public static function series(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        $range = Http::query('range', '6m');
        $interval = Http::query('interval', '1d');
        $currency = strtoupper(Http::query('currency', self::usdQuoted($symbol) ? 'USD' : 'TRY'));
        ['bars' => $bars, 'from' => $from, 'to' => $to] = self::loadBars(
            $symbol, $interval, $range, $currency, Http::dateQuery('from'), Http::dateQuery('to'));
        $events = Db::all(
            'SELECT d.disclosure_id, d.published_at, d.subject, s.label, s.score, e.event_date, e.car_1d, e.car_3d
               FROM disclosures d ' . Sentiment::join('d') . '
               LEFT JOIN event_returns e ON e.disclosure_id = d.disclosure_id
              WHERE d.symbol = ? AND d.published_at BETWEEN ? AND DATE_ADD(?, INTERVAL 1 DAY)
              ORDER BY d.published_at',
            [$symbol, $from, $to]
        );
        $company = Db::one('SELECT title FROM companies WHERE symbol = ?', [$symbol]);
        return ['symbol' => $symbol, 'title' => $company['title'] ?? null, 'from' => $from, 'to' => $to,
                'range' => $range, 'interval' => $interval, 'currency' => $currency,
                'instrument' => self::isInstrument($symbol), 'usd_quoted' => self::usdQuoted($symbol), 'market' => Markets::of($symbol),
                'bars' => $bars, 'events' => $events, 'stats' => self::stats($symbol, $to)];
    }

    /** Daily bars -> weekly / monthly OHLCV (open first, close last, high max, low min, volume sum). */
    private static function aggregate(array $bars, string $interval): array
    {
        $out = [];
        foreach ($bars as $b) {
            $d = new \DateTimeImmutable($b['trade_date']);
            $key = $interval === '1w' ? $d->modify('monday this week')->format('Y-m-d') : $d->format('Y-m-01');
            if (!isset($out[$key])) {
                $out[$key] = ['trade_date' => $key, 'open' => $b['open'] ?? $b['close'], 'high' => $b['high'], 'low' => $b['low'],
                              'close' => $b['close'], 'volume_try' => 0.0, 'usd_try' => $b['usd_try'], 'open_is_estimated' => 0];
            }
            $o = &$out[$key];
            $o['high'] = max((float) $o['high'], (float) $b['high']);
            $o['low'] = min((float) $o['low'], (float) $b['low']);
            $o['close'] = $b['close'];
            $o['usd_try'] = $b['usd_try'] ?? $o['usd_try'];
            $o['volume_try'] += (float) $b['volume_try'];
            unset($o);
        }
        return array_values($out);
    }

    /** Convert OHLC to USD with each bar's day USD/TRY (intraday bars use their day's rate). */
    private static function toUsd(array $bars, string $from, string $to, string $symbol = 'XU100', bool $multiply = false): array
    {
        // USD/TRY is the same for every stock: read it from one symbol via the primary key (fast)
        $fx = [];
        foreach (Db::all('SELECT trade_date, usd_try FROM market_daily WHERE symbol = ? AND trade_date BETWEEN DATE_SUB(?, INTERVAL 10 DAY) AND ?
                           AND usd_try IS NOT NULL ORDER BY trade_date', [$symbol, $from, $to]) as $r) {
            $fx[$r['trade_date']] = (float) $r['usd_try'];
        }
        $days = array_keys($fx);
        $k = 0;
        $last = null;
        $out = [];
        foreach ($bars as $b) {   // bars are in time order: carry the latest known rate forward
            $day = substr($b['trade_date'], 0, 10);
            while ($k < count($days) && $days[$k] <= $day) {
                $last = $fx[$days[$k++]];
            }
            $rate = (float) ($b['usd_try'] ?? 0) ?: $last;
            if (!$rate) {
                continue;
            }
            $last = $rate;
            $k2 = $multiply ? $rate : 1 / $rate;   // USD -> TRY for USD-quoted instruments
            foreach (['open', 'high', 'low', 'close'] as $field) {
                $b[$field] = $b[$field] !== null ? (float) $b[$field] * $k2 : null;
            }
            $b['volume_try'] = (float) $b['volume_try'] * $k2;
            $out[] = $b;
        }
        return $out;
    }

    /** Hourly / 15-minute bars from Yahoo's chart API, 4h built from hourly. Cached 10 minutes. */
    private static function intradayBars(string $symbol, string $interval): array
    {
        $tz = new \DateTimeZone('Europe/Istanbul');
        if (Markets::of($symbol) === 'crypto') {       // Binance has every candle size itself: the last 1000 bars
            $bars = [];
            foreach (self::binance('/api/v3/klines', ['symbol' => $symbol, 'interval' => $interval, 'limit' => 1000], 300) as $k) {
                $dt = (new \DateTimeImmutable('@' . intdiv((int) $k[0], 1000)))->setTimezone($tz);
                $bars[] = ['trade_date' => $dt->format('Y-m-d H:i'), 'open' => (float) $k[1], 'high' => (float) $k[2], 'low' => (float) $k[3],
                           'close' => (float) $k[4], 'volume_try' => (float) $k[7], 'usd_try' => null, 'open_is_estimated' => 0];
            }
            return $bars;
        }
        [$yInt, $yRange] = $interval === '15m' ? ['15m', '60d'] : ['60m', '730d'];
        $raw = self::rowsFor($symbol, $yInt, $yRange)['rows'];
        $bars = [];
        foreach ($raw as [$ts, $o, $h, $l, $c, $v]) {
            $dt = (new \DateTimeImmutable("@$ts"))->setTimezone($tz);
            // 4h: two sessions per day (morning / afternoon), labelled 10:00 and 14:00
            if ($interval === '4h') {
                // BIST stocks: morning / afternoon session; round-the-clock instruments: 4-hour blocks
                $key = (self::isInstrument($symbol) && $symbol !== 'XU100') || Markets::of($symbol) === 'us'
                    ? $dt->format('Y-m-d ') . sprintf('%02d:00', intdiv((int) $dt->format('H'), 4) * 4)
                    : $dt->format('Y-m-d') . ((int) $dt->format('H') < 14 ? ' 10:00' : ' 14:00');
            } else {
                $key = $dt->format('Y-m-d H:i');
            }
            if (!isset($bars[$key])) {
                $bars[$key] = ['trade_date' => $key, 'open' => $o, 'high' => $h, 'low' => $l, 'close' => $c, 'volume_try' => 0.0,
                               'usd_try' => null, 'open_is_estimated' => 0];
            }
            $b = &$bars[$key];
            $b['high'] = max($b['high'], $h);
            $b['low'] = min($b['low'], $l);
            $b['close'] = $c;
            $b['volume_try'] += $v * $c;
            unset($b);
        }
        return array_values($bars);
    }

    /** Headline numbers for the symbol page, independent of the charted range. @return array<string,mixed> */
    public static function stats(string $symbol, string $to): array
    {
        $last = Db::one('SELECT close, pct_change, rsi_14, sma_50, sma_200, volume_try FROM market_daily
                          WHERE symbol = ? AND trade_date = ?', [$symbol, $to]);
        $ret = function (string $interval) use ($symbol, $to, $last): ?float {
            $row = Db::one("SELECT close FROM market_daily WHERE symbol = ? AND trade_date <= DATE_SUB(?, INTERVAL $interval)
                             ORDER BY trade_date DESC LIMIT 1", [$symbol, $to]);
            return $row && $last && (float) $row['close'] > 0 ? (float) $last['close'] / (float) $row['close'] - 1 : null;
        };
        $year = Db::one('SELECT MAX(high) AS hi, MIN(low) AS lo, AVG(volume_try) AS avg_vol FROM market_daily
                          WHERE symbol = ? AND trade_date > DATE_SUB(?, INTERVAL 1 YEAR)', [$symbol, $to]);
        return [
            'close' => $last ? (float) $last['close'] : null,
            'change_1d' => $last['pct_change'] ?? null,
            'change_1w' => $ret('7 DAY'), 'change_1m' => $ret('1 MONTH'),
            'change_3m' => $ret('3 MONTH'), 'change_1y' => $ret('1 YEAR'),
            'high_52w' => $year['hi'] !== null ? (float) $year['hi'] : null,
            'low_52w' => $year['lo'] !== null ? (float) $year['lo'] : null,
            'avg_volume_1y' => $year['avg_vol'] !== null ? (float) $year['avg_vol'] : null,
            'rsi_14' => $last['rsi_14'] ?? null,
            'above_sma_50' => $last && $last['sma_50'] !== null ? $last['close'] > $last['sma_50'] : null,
            'above_sma_200' => $last && $last['sma_200'] !== null ? $last['close'] > $last['sma_200'] : null,
        ];
    }
}
