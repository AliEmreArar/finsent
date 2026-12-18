<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Config;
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
 *
 * Three kinds of bot (`trade_bots.mode`):
 *  - 'daily': the above, once a day (jobs() / runAll()); nothing of the two kinds below reaches that path.
 *  - 'live': the same saved strategy on intraday bars (1s .. 4h, `bar_interval`). The host keeps a daemon running
 *    ("bots-live") that streams Binance's public candles, runs each bot's strategy in its own sandboxed worker when a
 *    bar of the bot's interval closes, and posts the weights to /api/jobs/live-run only when they change.
 *  - 'ai': no strategy code; the person writes a strategy in plain words (`prompt`) and the host asks Grok, at each bar
 *    (5m .. 4h), for the weights. Grok runs on the host, with the host's key; this copy only checks and trades.
 * For both, the daemon asks /api/jobs/live-plan once a minute for the bots it should run (livePlan()); liveRun() takes
 * one result at a time. Its rules are the safety net, whatever the host sends: only a bar newer than the last one the
 * bot traded, one `bot_ticks` row per bot and bar written before anything is traded (a repeated request finds it and
 * does nothing), one rebalance of a bot at a time and at least MIN_SPACING_MS after the last one ended (a lease on
 * `last_trade_at`, also taken by the page's "sell all"), at most `max_trades_day` orders a day, counted order by
 * order (then the bot pauses), and the stop-loss checked with this copy's own prices before every rebalance. A stop
 * the host sends is confirmed with those prices or nothing is traded; its weights are never traded.
 */
final class TradeBots
{
    public const MAX_BOTS = 5;
    public const MAX_SYMBOLS = 10;
    public const MIN_BUDGET = 20.0;
    public const MAX_AI_BOTS = 2;
    public const MAX_AI_SYMBOLS = 5;
    public const MODES = ['daily', 'live', 'ai'];
    /** Candle lengths a live strategy bot may run on (Binance's kline names). */
    public const LIVE_INTERVALS = ['1s', '1m', '3m', '5m', '15m', '30m', '1h', '4h'];
    /** An AI bot's: every decision is a paid Grok call, and a model is no faster trader than its slowest answer. */
    public const AI_INTERVALS = ['5m', '15m', '30m', '1h', '4h'];
    public const DEFAULT_MAX_TRADES = 100;
    public const MIN_SPACING_MS = 3000;
    /** How often a daily bot's run asks for its lease (2 s apart) before it gives up for the day. */
    private const DAILY_LEASE_TRIES = 5;
    /** How long a rebalance may hold its bot at most (lease()): longer than the slowest one (some eight Binance calls of up to 20 s). */
    public const LEASE_S = 180;
    /** Columns added to trade_bots after the first deployment: added where missing (ensureTables). */
    private const BOT_COLUMNS = [
        'mode'           => "VARCHAR(8) NOT NULL DEFAULT 'daily'",
        'bar_interval'   => 'VARCHAR(4) NULL',
        'prompt'         => 'TEXT NULL',
        'news'           => 'TINYINT NOT NULL DEFAULT 0',
        'stop_loss_pct'  => 'DOUBLE NULL',
        'max_trades_day' => 'INT NOT NULL DEFAULT 100',
        'last_bar_at'    => 'DATETIME(3) NULL',
        'last_targets'   => 'JSON NULL',
        'last_trade_at'  => 'TIMESTAMP(3) NULL',
        'last_reason'    => 'VARCHAR(600) NULL',
        // the budget the bot was started with: its gain is measured from it, while budget_usdt (rebased to the cash on
        // a resume after a stop-loss) is only the stop-loss's base; null on a bot made before the column (= budget_usdt)
        'initial_budget_usdt' => 'DOUBLE NULL',
        'rebased_at'     => 'TIMESTAMP NULL',
    ];
    private static bool $ensured = false;
    /** @var array<int,string> what syncHeld() corrected of each bot's coins in this request, kept on the bot's status line */
    private static array $corrected = [];

    /**
     * The tables and columns of the bots, made where missing. Under Apache (Render runs php:8.3-apache) PHP forgets its
     * static variables after every request, and a live bot's requests come every few seconds, each of them otherwise
     * paying the information_schema query and seven CREATE TABLE IF NOT EXISTS round trips to the cloud database.
     * So once they have been made, a marker file in this server's temporary folder says so, named after the database
     * and this file's version: a new deploy (a new container) or a code change makes them again, once.
     */
    public static function ensureTables(): void
    {
        if (self::$ensured) {
            return;
        }
        $mark = self::schemaMark();
        if (is_file($mark)) {
            self::$ensured = true;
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
        Db::exec("CREATE TABLE IF NOT EXISTS bot_ticks (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            bot_id      BIGINT       NOT NULL,
            bar_at      DATETIME(3)  NOT NULL,
            targets     JSON         NOT NULL,
            status      VARCHAR(10)  NOT NULL DEFAULT 'running',
            reason      VARCHAR(600) NULL,
            result      JSON         NULL,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_bot_ticks (bot_id, bar_at),
            KEY idx_bot_ticks_bot (bot_id, id)
        ) ENGINE=InnoDB");
        // written by the host (host_live.py): the bot's value every quarter hour, and every decision of a Grok bot
        Db::exec("CREATE TABLE IF NOT EXISTS bot_marks (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            bot_id      BIGINT       NOT NULL,
            at          DATETIME(3)  NOT NULL,
            kind        VARCHAR(8)   NOT NULL,
            value_usdt  DOUBLE       NULL,
            cash_usdt   DOUBLE       NULL,
            prices      JSON         NULL,
            targets     JSON         NULL,
            reason      VARCHAR(600) NULL,
            confidence  DOUBLE       NULL,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_bot_marks (bot_id, at, kind),
            KEY idx_bot_marks_bot (bot_id, id)
        ) ENGINE=InnoDB");
        self::ensureColumns();
        self::pauseForbiddenLive();
        self::$ensured = true;
        @touch($mark);
    }

    private static function schemaMark(): string
    {
        $db = Config::get('MYSQL_HOST', '') . '|' . Config::get('MYSQL_PORT', '') . '|' . Config::get('MYSQL_DATABASE', '');
        return sys_get_temp_dir() . '/finsent_schema_bots_' . substr(md5($db . '|' . filemtime(__FILE__) . '|' . filesize(__FILE__)), 0, 16);
    }

    /**
     * The columns of the live and AI bots, on a trade_bots table made before they existed: CREATE TABLE IF NOT EXISTS
     * does not touch a table that is there, so each missing column is added by itself (information_schema is asked only
     * when ensureTables has no marker). Two processes may add the same column at the same moment: the loser's
     * "duplicate column" is fine.
     */
    private static function ensureColumns(): void
    {
        $have = array_map(fn($r) => strtolower((string) $r['c']),
            Db::all("SELECT COLUMN_NAME AS c FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'trade_bots'"));
        foreach (self::missingColumns($have) as $col => $def) {
            try {
                Db::exec("ALTER TABLE trade_bots ADD COLUMN `$col` $def");
            } catch (\PDOException $e) {
                if (!str_contains($e->getMessage(), 'Duplicate column') && !str_contains($e->getMessage(), '1060')) {
                    throw $e;
                }
            }
        }
    }

    /**
     * The new columns a trade_bots table with these columns lacks (pure; tested).
     * @param list<string> $have lower-case column names
     * @return array<string,string> name => definition
     */
    public static function missingColumns(array $have): array
    {
        return array_filter(self::BOT_COLUMNS, fn($col) => !in_array($col, $have, true), ARRAY_FILTER_USE_KEY);
    }

    // ------------------------------------------------------------------ the real network (Binance's live one): who may use it
    /** FINSENT_BINANCE_LIVE: owner (the default, also for anything unknown) | all | off. */
    public static function liveSetting(): string
    {
        $s = strtolower(trim((string) Config::get('FINSENT_BINANCE_LIVE', 'owner')));
        return in_array($s, ['owner', 'all', 'off'], true) ? $s : 'owner';
    }

    /**
     * Why this visitor may not open new exposure on the real network (connect a key, buy, start or resume a bot), or ''
     * (pure; tested). Selling, pausing, deleting and reading the account stay open: whoever is exposed can get out.
     */
    public static function liveRefusal(bool $isOwner, string $setting): string
    {
        $s = in_array($setting, ['owner', 'all', 'off'], true) ? $setting : 'owner';
        if ($s === 'off') {
            return 'Gerçek Binance hesabı bu kurulumda kapalı. Deneme ağını (testnet) kullanabilirsin.';
        }
        if ($s === 'owner' && !$isOwner) {
            return 'Gerçek Binance hesabı bu paylaşılan kopyada yalnızca uygulamanın sahibine açık. Aynı botları ve emirleri deneme ağında (testnet) sahte parayla çalıştırabilirsin.';
        }
        return '';
    }

    /** The bots the engine may run under this setting, as SQL on the bot ($b) and key ($k) aliases (pure; tested). */
    public static function liveFilterSql(string $setting, string $b = 'b', string $k = 'k'): string
    {
        foreach ([$b, $k] as $alias) {
            if (!preg_match('/^[a-z]{1,3}$/', $alias)) {
                throw new \InvalidArgumentException('a table alias is one to three small letters');
            }
        }
        return match (in_array($setting, ['owner', 'all', 'off'], true) ? $setting : 'owner') {
            'all' => '',
            'off' => " AND $k.network <> 'live'",
            default => " AND ($k.network <> 'live' OR $b.owner = '')",
        };
    }

    /** FINSENT_BINANCE_LIVE_MAX_USDT: the most a live bot's budget or a live order may be (default 100 USDT). */
    public static function liveMaxUsdt(): float
    {
        $v = Config::get('FINSENT_BINANCE_LIVE_MAX_USDT');
        return is_numeric($v) && (float) $v > 0 ? (float) $v : 100.0;
    }

    /** "Gerçek hesapta ... en çok 100 USDT ...": the cap's words, for a bot's budget and for an order. */
    public static function liveCapText(): string
    {
        return 'Gerçek hesapta bu kurulumda en çok ' . rtrim(rtrim(number_format(self::liveMaxUsdt(), 2, '.', ''), '0'), '.')
            . ' USDT ile işlem yapılabilir (FINSENT_BINANCE_LIVE_MAX_USDT).';
    }

    /**
     * Once per schema mark (a deploy, a code change): the live bots this setting no longer allows are paused, so that
     * no write is needed on every plan request. The engine's queries filter them too (liveFilterSql).
     */
    private static function pauseForbiddenLive(): void
    {
        $s = self::liveSetting();
        if ($s === 'all') {
            return;
        }
        $n = Db::exec("UPDATE trade_bots b JOIN exchange_keys k ON k.id = b.key_id SET b.status = 'paused', b.last_status = ?
                        WHERE k.network = 'live' AND b.status = 'active'" . ($s === 'owner' ? " AND b.owner <> ''" : ''),
            [$s === 'owner' ? 'Gerçek hesap davetlilere kapatıldı' : 'Gerçek hesap bu kurulumda kapatıldı']);
        if ($n > 0) {
            error_log("[finsent] binance: $n live bots paused (FINSENT_BINANCE_LIVE=$s)");
        }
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
        if (!empty($p['enableFutures']) || !empty($p['enableMargin']) || !empty($p['enableVanillaOptions']) || !empty($p['enablePortfolioMarginTrading'])) {
            return 'Bu anahtarda vadeli işlem, marjin ya da opsiyon izni açık. Bu uygulama yalnızca spot işlem yapar: Binance\'te yalnızca "Okumayı Etkinleştir" ve "Spot ve Marjin İşlemini Etkinleştir" açık olan yeni bir anahtar oluştur.';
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
                           JOIN exchange_keys k ON k.id = b.key_id AND k.owner = b.owner
                          WHERE b.status = 'active' AND b.`mode` = 'daily' AND (b.last_as_of IS NULL OR b.last_as_of < ?)" . self::liveFilterSql(self::liveSetting()) . ' ORDER BY b.id', [$day]);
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
        // a correction of the bot's coins made earlier in this request (syncHeld) stays on the card after the newer line
        if (isset(self::$corrected[$bot]) && !str_contains($text, self::$corrected[$bot])) {
            $text = rtrim($text) . ' ' . self::$corrected[$bot];
        }
        Db::exec('UPDATE trade_bots SET last_status = ?, last_run_at = CURRENT_TIMESTAMP' . ($asOf ? ', last_as_of = ?' : '') . ' WHERE id = ?',
            $asOf ? [mb_substr($text, 0, 400), $asOf, $bot] : [mb_substr($text, 0, 400), $bot]);
    }

    /** @return array{status:string, orders?:int} */
    public static function runOne(int $botId, string $day, array $r): array
    {
        $bot = Db::one("SELECT b.*, k.owner AS key_owner, k.network, k.key_enc, k.secret_enc FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id
                         WHERE b.id = ? AND b.status = 'active' AND b.`mode` = 'daily'", [$botId]);
        if (!$bot || $bot['key_owner'] !== $bot['owner']) {
            return ['status' => 'skipped'];
        }
        if ($bot['network'] === 'live' && self::liveRefusal($bot['owner'] === '', self::liveSetting()) !== '') {
            return ['status' => 'skipped'];                 // the real network is closed to this bot's owner (a plan older than the change)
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
        // The bot's lease, as a live bot's rebalance takes it: the other bots of the key see its coins as busy while its
        // orders are filled and not yet booked (syncHeld() would read a sale under way as coins sold outside the bots),
        // and the page's "sell all" waits for it. The page holds the lease only for seconds: waited for a little.
        $leased = false;
        for ($try = 0; $try < self::DAILY_LEASE_TRIES && !($leased = self::lease($botId, false)); $try++) {
            sleep(2);
        }
        if (!$leased) {
            self::note($botId, 'Bot o sırada başka bir işlemdeydi (ör. sayfadan satış); bugünkü sinyal işlenmedi.', $day);
            return ['status' => 'failed'];
        }
        try {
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
        } finally {
            self::release($botId);
        }
        $failed = count(array_filter($res['orders'], fn($o) => !$o['ok']));
        Db::exec('UPDATE bot_signals SET status = ?, result = ? WHERE id = ?', [$failed ? 'partial' : 'done', json_encode($res, JSON_UNESCAPED_UNICODE), $signalId]);
        $done = count($res['orders']) - $failed;
        $firstError = (string) (current(array_filter($res['orders'], fn($o) => !$o['ok'])) ?: ['error' => ''])['error'];
        self::note($botId, $res['orders'] ? "$day: $done emir verildi" . ($failed ? ", $failed emir olmadı: $firstError" : '')
            : "$day: strateji aynı pozisyonda kaldı, emir gerekmedi.", $day);
        return ['status' => $res['orders'] ? ($failed && !$done ? 'failed' : 'traded') : 'unchanged', 'orders' => $done];
    }

    // ------------------------------------------------------------------ live and AI bots: pure pieces (tested)
    /** Whether a bot of this mode may run on this candle length. */
    public static function intervalAllowed(string $mode, ?string $interval): bool
    {
        return match ($mode) {
            'daily' => $interval === null || $interval === '1d',
            'live' => in_array($interval, self::LIVE_INTERVALS, true),
            'ai' => in_array($interval, self::AI_INTERVALS, true),
            default => false,
        };
    }

    /**
     * Two sets of weights are the same when every coin's weight differs by less than a tenth of a percent (a missing
     * coin weighs 0): a smaller change could not move an order past plan()'s band anyway.
     * @param array<string,float> $a
     * @param array<string,float> $b
     */
    public static function targetsEqual(array $a, array $b, float $eps = 0.001): bool
    {
        foreach (array_unique([...array_keys($a), ...array_keys($b)]) as $k) {
            if (abs((float) ($a[$k] ?? 0) - (float) ($b[$k] ?? 0)) >= $eps) {
                return false;
            }
        }
        return true;
    }

    /** Whether a bot's value has fallen past its stop-loss: below its budget less pct percent (no pct: never). */
    public static function stopHit(float $value, float $budget, ?float $pct): bool
    {
        if ($pct === null || $pct <= 0 || $budget <= 0) {
            return false;
        }
        return $value < $budget * (1 - $pct / 100);
    }

    /**
     * The budget a bot's gain is measured from (pure; tested): the one it was started with. A resume after a stop-loss
     * moves budget_usdt to the cash left so the stop does not fire again at once; measuring the gain from that would
     * wipe the loss that stopped it.
     * @param array<string,mixed> $bot a trade_bots row
     */
    public static function startBudget(array $bot): float
    {
        $first = is_numeric($bot['initial_budget_usdt'] ?? null) ? (float) $bot['initial_budget_usdt'] : 0.0;
        return $first > 0 ? $first : (float) ($bot['budget_usdt'] ?? 0);
    }

    /**
     * A bot's coins brought down to what the account still has (pure; tested). Coins sold outside the bot (by hand
     * here with "sell anyway", or on Binance itself) would otherwise stay in bot_positions: the bot would be valued, and
     * its stop-loss judged, with coins it no longer has, and plan() could never sell them (it never sells more than the
     * account holds). Where the account holds less of a coin than the bots of the key claim together, each bot keeps
     * its share of what is there, in proportion to its claim; more than the claims (the person's own coins) changes
     * nothing. A symbol another bot is trading right now ($busy: its sale may be filled and not yet booked) is left
     * for the next look.
     * @param array<string,float> $mine this bot's quantity per symbol
     * @param array<string,float> $account the account's free + locked quantity of each symbol's coin
     * @param array<string,float> $others the other bots of the key: their quantity per symbol
     * @param list<string> $busy
     * @return array{held: array<string,float>, cut: array<string,array{0:float,1:float}>, ratio: array<string,float>}
     *         ratio: what is left of every claim on a cut symbol (have / claims), for the other bots' shares (syncHeld)
     */
    public static function reconcile(array $mine, array $account, array $others, array $busy = []): array
    {
        $held = $mine;
        $cut = $ratio = [];
        foreach ($mine as $sym => $q) {
            $q = (float) $q;
            if ($q <= 0 || in_array($sym, $busy, true) || !array_key_exists($sym, $account)) {
                continue;                                   // a coin missing from the answer is not read as "none"
            }
            $claims = $q + max(0.0, (float) ($others[$sym] ?? 0));
            $have = max(0.0, (float) $account[$sym]);
            if ($have >= $claims * (1 - 1e-6)) {
                continue;
            }
            $share = $have * $q / $claims;
            $held[$sym] = $share;
            $cut[$sym] = [$q, $share];
            $ratio[$sym] = $have / $claims;
        }
        return ['held' => $held, 'cut' => $cut, 'ratio' => $ratio];
    }

    /** The start of the correction syncHeld() writes on a bot's status line (an older one is replaced, not repeated). */
    private const CORRECTION = 'Botun coinlerinin bir kısmı hesapta yok';

    /**
     * A bot's status line after syncHeld() corrected its coins (pure; tested). A line saying the stop-loss stopped the
     * bot keeps that start, with the correction after it: a resume moves the stop-loss base to the cash only when the
     * line starts with "Zarar durdur" (ExchangeController::botAction), and the card says why the bot is paused. An older
     * correction on the line gives way to the new one. Any other line is replaced.
     */
    public static function statusWithCorrection(?string $old, string $correction): string
    {
        $old = (string) $old;
        if (!str_starts_with($old, 'Zarar durdur')) {
            return $correction;
        }
        $at = mb_strpos($old, self::CORRECTION);
        $stop = rtrim($at === false ? $old : mb_substr($old, 0, $at));
        // the stop's own sentence first, cut if need be so the whole line fits the column (400) with the correction
        return mb_substr($stop, 0, max(40, 399 - mb_strlen($correction))) . ' ' . $correction;
    }

    /**
     * Where a fee paid in a third coin (BNB) is taken from (pure; tested): from the bot's own position in that coin as
     * far as it goes (the coin left the account; taking its USDT value off the cash as well would charge it twice, since
     * the next syncHeld() would then find the account short of the bot's BNB and cut it too), the rest from its cash.
     * @param array<string,float> $fees asset => amount
     * @param array<string,float> $held the bot's coins by symbol
     * @return array{coins: array<string,float>, cash: array<string,float>} symbol => amount off the position; asset => amount priced off the cash
     */
    public static function feeFrom(array $fees, array $held): array
    {
        $coins = $cash = [];
        foreach ($fees as $asset => $amount) {
            $amount = (float) $amount;
            $own = max(0.0, (float) ($held[$asset . 'USDT'] ?? 0));
            if ($own > 0 && $amount > 0) {
                $coins[$asset . 'USDT'] = min($own, $amount);
            }
            if ($amount - $own > 1e-12) {
                $cash[$asset] = $amount - min($own, $amount);
            }
        }
        return ['coins' => $coins, 'cash' => $cash];
    }

    /** A bot's value with these prices: its cash and its coins (a coin without a price counts 0). @param array<string,float> $held @param array<string,float> $prices */
    /**
     * How a bot has done, from its value marks (pure; tested). $marks: [{at, value, prices: {SYM: price}}] oldest first.
     * The gain is the last value against the budget; "hold" is what the first mark's value would be worth had it been split
     * equally over the bot's coins at their first prices and left there (as a gain on the budget, like the bot's own); the drawdown is the largest fall of the value
     * from an earlier high. The series is thinned to at most $points points (the first and the last are always kept).
     * @param list<array{at:string, value:float, prices:array<string,float>}> $marks in any order (ISO times)
     * @param list<string> $symbols
     * @return array<string,mixed>|null null without marks
     */
    public static function performance(array $marks, float $budget, array $symbols, int $points = 400): ?array
    {
        $marks = array_values(array_filter($marks, fn($m) => is_numeric($m['value'] ?? null)));
        usort($marks, fn($a, $b) => strcmp((string) $a['at'], (string) $b['at']));     // a UNION keeps no order
        if (!$marks || $budget <= 0) {
            return null;
        }
        // each coin's first price (a coin the host had no price for at the first mark starts at its first known one), and
        // holding starts from the first mark's value: a bot made before the marks began is compared over the same span
        $p0 = [];
        foreach ($marks as $m) {
            foreach ($symbols as $s) {
                if (!isset($p0[$s]) && (float) ($m['prices'][$s] ?? 0) > 0) {
                    $p0[$s] = (float) $m['prices'][$s];
                }
            }
        }
        $v0 = (float) $marks[0]['value'];
        $holdAt = function (array $prices) use ($p0, $symbols, $v0): ?float {
            $r = [];
            foreach ($symbols as $s) {
                if (($p0[$s] ?? 0) > 0 && ($prices[$s] ?? 0) > 0) {
                    $r[] = (float) $prices[$s] / (float) $p0[$s];
                }
            }
            return count($r) === count($symbols) && $r ? $v0 * array_sum($r) / count($r) : null;
        };
        $peak = -INF;
        $dd = 0.0;
        $series = [];
        foreach ($marks as $m) {
            $v = (float) $m['value'];
            $peak = max($peak, $v);
            if ($peak > 0) {
                $dd = max($dd, 1 - $v / $peak);
            }
            $series[] = [$m['at'], round($v, 2), ($h = $holdAt($m['prices'] ?? [])) !== null ? round($h, 2) : null];
        }
        $n = count($series);
        if ($n > $points) {
            $step = ($n - 1) / ($points - 1);
            $thin = [];
            for ($i = 0; $i < $points; $i++) {
                $thin[] = $series[(int) round($i * $step)];
            }
            $series = $thin;
        }
        $last = $marks[$n - 1];
        $value = (float) $last['value'];
        $hold = $holdAt($last['prices'] ?? []);
        return ['value' => round($value, 2), 'pnl' => round($value - $budget, 2), 'pnl_pct' => round(($value / $budget - 1) * 100, 2),
                'hold_pct' => $hold !== null ? round(($hold / $budget - 1) * 100, 2) : null, 'max_drawdown_pct' => round($dd * 100, 2),
                'first_at' => $marks[0]['at'], 'last_at' => $last['at'], 'marks' => $n, 'series' => $series];
    }

    /**
     * A Grok bot's decisions with the bars its quiet-bar gate kept from Grok between them (pure; tested), newest first.
     * A gated bar is no decision of Grok's (the host decided "stay in cash" without asking), so it is not listed as one:
     * each run of gated bars between two decisions becomes one row {kind: 'gate', at: the newest, from: the oldest, n}.
     * @param list<array<string,mixed>> $decisions newest first, each with an ISO 'at'
     * @param list<string|null> $gates ISO times of the gated bars, in any order
     * @return list<array<string,mixed>> the decisions with kind 'ai', and the runs
     */
    public static function withGates(array $decisions, array $gates): array
    {
        // ISO times compare as text once every one has its milliseconds ("…:05Z" would sort after "…:05.300Z")
        $key = fn(string $t) => str_contains($t, '.') ? $t : substr($t, 0, -1) . '.000Z';
        $gates = array_values(array_filter($gates, 'is_string'));
        usort($gates, fn($a, $b) => strcmp($key($b), $key($a)));
        $out = [];
        $g = 0;
        $run = null;
        $flush = function () use (&$run, &$out): void {
            if ($run !== null) {
                $out[] = $run;
                $run = null;
            }
        };
        foreach ([...$decisions, null] as $d) {
            // the gated bars newer than this decision (all that are left after the last one)
            while ($g < count($gates) && ($d === null || strcmp($key($gates[$g]), $key((string) $d['at'])) > 0)) {
                $run = ['kind' => 'gate', 'at' => $run['at'] ?? $gates[$g], 'from' => $gates[$g], 'n' => ($run['n'] ?? 0) + 1];
                $g++;
            }
            $flush();
            if ($d !== null) {
                $out[] = ['kind' => 'ai'] + $d;
            }
        }
        return $out;
    }

    /** Marks as performance() takes them, from bot_marks rows {at, value_usdt, prices}. */
    public static function marksOf(array $rows): array
    {
        return array_map(fn($r) => ['at' => self::isoOf($r['at']), 'value' => $r['value_usdt'] !== null ? (float) $r['value_usdt'] : null,
            'prices' => array_map('floatval', json_decode((string) ($r['prices'] ?? ''), true) ?: [])], $rows);
    }

    public static function valueOf(float $cash, array $held, array $prices): float
    {
        $v = $cash;
        foreach ($held as $sym => $q) {
            $v += $q * (float) ($prices[$sym] ?? 0);
        }
        return $v;
    }

    /**
     * An AI bot's strategy text as it is kept: control characters out (new lines and tabs stay), at most two empty lines
     * in a row, trimmed; null when it is shorter than 20 or longer than 4000 letters.
     */
    public static function cleanPrompt(mixed $text): ?string
    {
        if (!is_string($text)) {
            return null;
        }
        $t = str_replace(["\r\n", "\r"], "\n", $text);
        $t = (string) preg_replace('/[^\P{C}\n\t]/u', '', $t);
        $t = trim((string) preg_replace("/\n{3,}/", "\n\n", $t));
        $n = mb_strlen($t);
        return $n >= 20 && $n <= 4000 ? $t : null;
    }

    /**
     * A candle's open time as the host sends it ("2026-12-06T10:15:00Z", milliseconds allowed) in the database's form
     * ("2026-12-06 10:15:00.000", UTC), or null when it is not such a time or lies more than two minutes ahead of $now
     * (one far ahead would hold back every later candle of the bot).
     */
    public static function parseBarAt(mixed $s, ?int $now = null): ?string
    {
        if (!is_string($s) || !preg_match('/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.(\d{1,3}))?Z$/', $s, $m)) {
            return null;
        }
        $t = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s', "$m[1] $m[2]", new \DateTimeZone('UTC'));
        if (!$t || $t->format('Y-m-d H:i:s') !== "$m[1] $m[2]" || $t->getTimestamp() > ($now ?? time()) + 120) {
            return null;
        }
        return "$m[1] $m[2]." . str_pad($m[3] ?? '0', 3, '0');
    }

    /** A stored candle time (DATETIME(3), UTC) in the host's form: "2026-12-06T10:15:00Z" (milliseconds only when there are any). */
    public static function isoOf(?string $db): ?string
    {
        if ($db === null || !preg_match('/^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(?:\.(\d+))?$/', $db, $m)) {
            return null;
        }
        $ms = substr(str_pad($m[3] ?? '', 3, '0'), 0, 3);
        return "$m[1]T$m[2]" . ($ms !== '000' ? ".$ms" : '') . 'Z';
    }

    /** A stored time in the form parseBarAt() gives, so that the two compare as text. */
    private static function dbTime(?string $db): ?string
    {
        $iso = self::isoOf($db);
        return $iso === null ? null : self::parseBarAt($iso, PHP_INT_MAX - 200);
    }

    /** The lab's engine settings for a live bot: the bars are already the bot's candles, so the engine takes them as they are. */
    public static function liveConfig(array $cfg): array
    {
        return ['startDate' => null, 'timeframe' => '1d'] + self::engineConfig($cfg, '');
    }

    /** @return array<string,float>|null the weights kept as JSON, or null when there are none (unknown) */
    private static function decodeTargets(mixed $json): ?array
    {
        if ($json === null || $json === '') {
            return null;
        }
        $t = json_decode((string) $json, true);
        return is_array($t) ? array_map('floatval', $t) : null;
    }

    // ------------------------------------------------------------------ live and AI bots: the host's two requests
    /**
     * POST /api/jobs/live-plan: the live and AI bots the host's daemon should run now, with what it needs to decide
     * (strategy code or the person's words, the bot's money and coins, its last weights). Nothing of the keys, the
     * account or its owner. Asked once a minute: it also keeps a free Render service awake.
     *
     * `last_targets` is this copy's truth: null after a sell, a resume or a failed trade, meaning "send the weights of
     * the next bar whatever they are".
     * @return array<string,mixed>
     */
    public static function livePlan(): array
    {
        self::ensureTables();
        StrategyController::ensureTable();
        $rows = Db::all("SELECT b.id, b.`mode`, b.bar_interval, b.symbols, b.strategy_id, b.prompt, b.news, b.budget_usdt, b.cash_usdt, b.max_order_usdt,
                                b.last_targets, b.last_bar_at, b.stop_loss_pct, b.last_status, k.network, s.code, s.config
                           FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id AND k.owner = b.owner
                           LEFT JOIN strategies s ON s.id = b.strategy_id AND s.owner = b.owner
                          WHERE b.status = 'active' AND b.`mode` IN ('live', 'ai')" . self::liveFilterSql(self::liveSetting()) . ' ORDER BY b.id LIMIT 500');
        $ids = array_map(fn($b) => (int) $b['id'], $rows);
        $pos = $cost = [];
        if ($ids) {
            foreach (Db::all('SELECT bot_id, symbol, qty, cost_usdt FROM bot_positions WHERE bot_id IN (' . implode(',', $ids) . ')') as $p) {
                $pos[(int) $p['bot_id']][(string) $p['symbol']] = (float) $p['qty'];
                $cost[(int) $p['bot_id']][(string) $p['symbol']] = (float) $p['cost_usdt'];
            }
        }
        $bots = [];
        foreach ($rows as $b) {
            $id = (int) $b['id'];
            $mode = (string) $b['mode'];
            $interval = (string) $b['bar_interval'];
            if (!self::intervalAllowed($mode, $interval)) {
                continue;
            }
            $code = null;
            $params = $config = null;
            if ($mode === 'live') {
                if ($b['code'] === null) {                  // the strategy was deleted from the lab: the bot has nothing to run
                    $why = 'Botun stratejisi silinmiş; bot çalışmıyor. Botu sil ya da stratejiyi yeniden kaydedip yeni bot aç.';
                    if ($b['last_status'] !== $why) {
                        self::note($id, $why);
                    }
                    continue;
                }
                $cfg = json_decode((string) $b['config'], true) ?: [];
                $code = (string) $b['code'];
                $params = ($cfg['params'] ?? null) ?: new \stdClass();
                $config = self::liveConfig($cfg);
            }
            $last = self::decodeTargets($b['last_targets']);
            $bots[] = ['bot' => $id, 'mode' => $mode, 'network' => (string) $b['network'], 'interval' => $interval,
                       'symbols' => array_values(array_filter(explode(',', (string) $b['symbols']))),
                       'code' => $code, 'params' => $params, 'config' => $config,
                       'prompt' => $mode === 'ai' ? (string) $b['prompt'] : null, 'news' => $mode === 'ai' && (int) $b['news'] === 1,
                       'budget' => (float) $b['budget_usdt'], 'cash' => (float) $b['cash_usdt'], 'positions' => ($pos[$id] ?? []) ?: new \stdClass(),
                       'costs' => ($cost[$id] ?? []) ?: new \stdClass(),
                       'max_order' => (float) $b['max_order_usdt'], 'last_targets' => $last === null ? null : ($last ?: new \stdClass()),
                       'last_bar_at' => self::isoOf($b['last_bar_at']), 'stop_loss_pct' => $b['stop_loss_pct'] !== null ? (float) $b['stop_loss_pct'] : null];
        }
        return ['server_time' => gmdate('Y-m-d\TH:i:s\Z'), 'bots' => $bots];
    }

    /**
     * POST /api/jobs/live-run {results: [{bot, bar_at, ok, targets | error, reason?, stop?}]}: each result is checked and
     * its bot brought to the weights (normally one result per request: the host posts as soon as a bar closes).
     * @return array{status:string, results:list<array<string,mixed>>}
     */
    public static function liveRun(array $body): array
    {
        self::ensureTables();
        $out = [];
        foreach (array_slice(is_array($body['results'] ?? null) ? $body['results'] : [], 0, 50) as $r) {
            if (!is_array($r) || !is_numeric($r['bot'] ?? null)) {
                continue;
            }
            try {
                $res = self::liveOne((int) $r['bot'], $r);
            } catch (\Throwable $e) {
                error_log('[finsent] live bot ' . (int) $r['bot'] . ': ' . $e->getMessage());
                $res = ['status' => 'failed', 'orders' => 0, 'error' => 'internal error'];
            }
            $out[] = ['bot' => (int) $r['bot']] + $res;
        }
        return ['status' => 'done', 'results' => $out];
    }

    /** @return array{status:string, orders:int, error?:string} */
    private static function liveOne(int $botId, array $r): array
    {
        $bot = Db::one("SELECT b.*, k.owner AS key_owner, k.network, k.key_enc, k.secret_enc FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id
                         WHERE b.id = ? AND b.status = 'active' AND b.`mode` IN ('live', 'ai')", [$botId]);
        if (!$bot || $bot['key_owner'] !== $bot['owner']) {
            return ['status' => 'skipped', 'orders' => 0, 'error' => 'bot is not active'];
        }
        $bar = self::parseBarAt($r['bar_at'] ?? null);
        if ($bar === null) {
            return ['status' => 'skipped', 'orders' => 0, 'error' => 'bad bar_at'];
        }
        $lastBar = self::dbTime($bot['last_bar_at']);
        if ($lastBar !== null && $bar <= $lastBar) {
            return ['status' => 'skipped', 'orders' => 0, 'error' => 'not newer than the last bar'];
        }
        $symbols = array_values(array_filter(explode(',', (string) $bot['symbols'])));
        $reason = isset($r['reason']) && is_string($r['reason']) ? mb_substr(trim((string) preg_replace('/[^\P{C}\n]/u', '', $r['reason'])), 0, 600) : null;
        $reason = $reason === '' ? null : $reason;
        $who = $bot['mode'] === 'ai' ? 'Grok' : 'Strateji';
        if (empty($r['ok'])) {
            return self::liveFailed($botId, $bar, $reason, "$who çalışmadı: " . mb_substr((string) ($r['error'] ?? 'bilinmeyen hata'), 0, 300));
        }
        $targets = self::cleanTargets($r['targets'] ?? null, $symbols);
        if ($targets === null) {
            return self::liveFailed($botId, $bar, $reason, ($bot['mode'] === 'ai' ? "Grok'un" : 'Stratejinin') . ' hedefleri geçersiz geldi; işlem yapılmadı.');
        }
        $pct = $bot['stop_loss_pct'] !== null ? (float) $bot['stop_loss_pct'] : null;
        $stop = !empty($r['stop']) && $pct !== null;
        if (!$stop && $bot['network'] === 'live' && self::liveRefusal($bot['owner'] === '', self::liveSetting()) !== '') {
            // the real network is closed to this bot's owner: nothing is bought or rebalanced; a stop-loss sale, once
            // this copy's own prices confirm it (liveTrade), is still an exit and goes through
            return ['status' => 'skipped', 'orders' => 0, 'error' => 'live trading is closed for this bot'];
        }
        if ($stop) {
            // A stop result sells everything or nothing. It skips the "unchanged" check and the day's count below, so
            // whatever weights came with it must never be traded under its cover.
            $targets = [];
        }
        $last = self::decodeTargets($bot['last_targets']);
        if (!$stop && $last !== null && self::targetsEqual($targets, $last)) {
            if (!self::tick($botId, $bar, $targets, 'unchanged', $reason)) {
                return ['status' => 'skipped', 'orders' => 0, 'error' => 'bar already handled'];
            }
            self::markBar($botId, $bar, $reason);
            return ['status' => 'unchanged', 'orders' => 0];
        }
        $max = max(1, (int) ($bot['max_trades_day'] ?? self::DEFAULT_MAX_TRADES));
        $left = null;                                       // a stop-loss sale goes through whatever the day's count says
        if (!$stop) {
            $today = self::ordersToday($botId);
            if ($today >= $max) {
                self::pauseForCap($botId, $max);
                return ['status' => 'skipped', 'orders' => 0, 'error' => 'daily trade limit reached; bot paused'];
            }
            $left = $max - $today;
        }
        // The lease: of two requests for this bot only one gets it, and it holds it until its rebalance has ENDED (not
        // just started): a request the host sent again after its own time-out, perhaps with a newer bar, would
        // otherwise rebalance from the same cash and coins while the first is still placing orders, and the bot
        // would buy the same difference twice with the person's other money. "Too soon" makes the host ask again.
        if (!self::lease($botId, true)) {
            return ['status' => 'skipped', 'orders' => 0, 'error' => 'too soon after the last trade'];
        }
        try {
            return self::liveTrade($bot, $bar, $targets, $reason, $stop, $pct, $max, $left);
        } finally {
            self::release($botId);
        }
    }

    /**
     * What a live result leads to once this copy has read its own prices (pure; tested): 'stop' (sell everything and
     * pause), 'trade' (to the weights), or 'skip': a stop the host asked for that these prices do not confirm. The
     * host values a bot from a plan up to a minute old (or older while the plan request fails), so right after a trade
     * it may count coins the bot has already sold; a stop it sends is a request to look, never an order to sell.
     */
    public static function liveAction(bool $stopAsked, bool $stopHit): string
    {
        return $stopHit ? 'stop' : ($stopAsked ? 'skip' : 'trade');
    }

    /** Orders this bot placed (or had refused) since the start of the UTC day: what max_trades_day counts. */
    private static function ordersToday(int $botId): int
    {
        return (int) Db::one('SELECT COUNT(*) AS n FROM exchange_orders WHERE bot_id = ? AND UNIX_TIMESTAMP(created_at) >= ?',
            [$botId, intdiv(time(), 86400) * 86400])['n'];
    }

    private static function pauseForCap(int $botId, int $max): void
    {
        Db::exec("UPDATE trade_bots SET status = 'paused' WHERE id = ?", [$botId]);
        self::note($botId, "Günlük işlem sınırına ($max emir) ulaşıldı; bot duraklatıldı. Yarın (UTC gün başından sonra) 'Sürdür' ile yeniden "
            . 'başlatabilirsin; bugün sürdürürsen ilk işlemde yine durur. Sınırı yükseltmek için yeni bot aç.');
    }

    /**
     * Takes the bot for one rebalance (the lease): last_trade_at is moved LEASE_S ahead, and set back to "now" by
     * release() when the rebalance ends, so a second request finds it taken until then. A request whose process dies
     * half way holds the bot no longer than LEASE_S. $live: the bot must still be active, and the last rebalance
     * must have ended at least MIN_SPACING_MS ago; the page's "sell all" (not live) only waits for a rebalance under way.
     */
    public static function lease(int $botId, bool $live): bool
    {
        $since = $live ? 'CURRENT_TIMESTAMP(3) - INTERVAL ' . (self::MIN_SPACING_MS / 1000) . ' SECOND' : 'CURRENT_TIMESTAMP(3)';
        return Db::exec('UPDATE trade_bots SET last_trade_at = CURRENT_TIMESTAMP(3) + INTERVAL ' . self::LEASE_S . ' SECOND WHERE id = ?'
            . ($live ? " AND status = 'active'" : '') . " AND (last_trade_at IS NULL OR last_trade_at <= $since)", [$botId]) === 1;
    }

    public static function release(int $botId): void
    {
        Db::exec('UPDATE trade_bots SET last_trade_at = CURRENT_TIMESTAMP(3) WHERE id = ?', [$botId]);
    }

    /**
     * One live result, under the bot's lease: this copy's prices first (the stop-loss is judged with them), then the
     * bar's row, then the orders.
     * @param array<string,float> $targets
     * @return array{status:string, orders:int, error?:string}
     */
    private static function liveTrade(array $bot, string $bar, array $targets, ?string $reason, bool $stop, ?float $pct, int $max, ?int $left): array
    {
        $botId = (int) $bot['id'];
        $symbols = array_values(array_filter(explode(',', (string) $bot['symbols'])));
        $tickId = 0;
        try {
            $client = self::client(['owner' => $bot['owner'], 'network' => $bot['network'], 'key_enc' => $bot['key_enc'], 'secret_enc' => $bot['secret_enc']]);
            // the bot's coins as the account has them (a coin sold outside the bot is not valued, nor sold again)
            [$held, $free] = self::syncHeld($bot, $client);
            $prices = $client->prices(array_values(array_unique([...$symbols, ...array_keys($held)])));
            $value = self::valueOf((float) Db::one('SELECT cash_usdt FROM trade_bots WHERE id = ?', [$botId])['cash_usdt'], $held, $prices);
            $action = self::liveAction($stop, self::stopHit($value, (float) $bot['budget_usdt'], $pct));
            if ($action === 'skip') {
                // Nothing traded, no row for the bar, the bar not marked: the strategy's own result for this bar
                // (a stop is sent with the open time of the bar still forming) is taken when it comes. The host
                // looks again after its resend time.
                return ['status' => 'skipped', 'orders' => 0, 'error' => 'stop not confirmed'];
            }
            $tickId = self::tick($botId, $bar, $targets, 'running', $reason);
            if (!$tickId) {
                return ['status' => 'skipped', 'orders' => 0, 'error' => 'bar already handled'];
            }
            self::markBar($botId, $bar, $reason);
            if ($action === 'stop') {
                $res = self::rebalance($bot, [], "t{$tickId}", $client, $prices, null, $free);
                $failed = count(array_filter($res['orders'], fn($o) => !$o['ok']));
                Db::exec("UPDATE trade_bots SET status = 'paused', last_targets = ? WHERE id = ?", [$failed ? null : '{}', $botId]);
                self::endTick($tickId, 'stopped', $res);
                self::note($botId, 'Zarar durdur: botun değeri ' . number_format($value, 2, ',', '.') . ' USDT, sınır '
                    . number_format((float) $bot['budget_usdt'] * (1 - $pct / 100), 2, ',', '.') . ' USDT. Coinler satıldı, bot duraklatıldı'
                    . ($failed ? " ($failed satış olmadı: elle kontrol et)." : '.'));
                return ['status' => 'stopped', 'orders' => count($res['orders']) - $failed];
            }
            $res = self::rebalance($bot, $targets, "t{$tickId}", $client, $prices, $left, $free);
        } catch (\Throwable $e) {
            $msg = $e instanceof BinanceError ? $e->getMessage() : 'Beklenmeyen hata: ' . mb_substr($e->getMessage(), 0, 200);
            if ($stop && !$tickId) {                        // a stop that could not even be checked: asked again by the host
                return ['status' => 'failed', 'orders' => 0, 'error' => mb_substr($msg, 0, 300)];
            }
            if ($tickId) {
                self::endTick($tickId, 'failed', ['error' => $msg]);
            } elseif (self::tick($botId, $bar, [], 'failed', $reason, ['error' => $msg])) {
                self::markBar($botId, $bar, $reason);
            }
            Db::exec('UPDATE trade_bots SET last_targets = NULL WHERE id = ?', [$botId]);
            self::note($botId, $msg);
            return ['status' => 'failed', 'orders' => 0, 'error' => mb_substr($msg, 0, 300)];
        }
        $failed = count(array_filter($res['orders'], fn($o) => !$o['ok']));
        $done = count($res['orders']) - $failed;
        $capped = !empty($res['capped']);
        // the weights count as applied unless every order failed, or the day's count cut the rebalance short: then
        // they are forgotten, and the next bar's weights go again whatever they are
        Db::exec('UPDATE trade_bots SET last_targets = ? WHERE id = ?', [($failed && !$done) || $capped ? null : json_encode($targets ?: new \stdClass()), $botId]);
        self::endTick($tickId, $failed ? ($done ? 'partial' : 'failed') : 'done', $res);
        $firstError = (string) (current(array_filter($res['orders'], fn($o) => !$o['ok'])) ?: ['error' => ''])['error'];
        if ($capped) {
            self::pauseForCap($botId, $max);
        } else {
            self::note($botId, $res['orders'] ? "Son sinyal: $done emir verildi" . ($failed ? ", $failed emir olmadı: $firstError" : '.')
                : 'Son sinyal: hedefe zaten yakın, emir gerekmedi.');
        }
        return $failed && !$done ? ['status' => 'failed', 'orders' => 0, 'error' => mb_substr($firstError, 0, 300)]
            : ['status' => $done ? 'traded' : 'unchanged', 'orders' => $done];
    }

    /** A result that could not be traded (the strategy failed, or its weights were not acceptable): kept and shown. */
    private static function liveFailed(int $botId, string $bar, ?string $reason, string $msg): array
    {
        if (!self::tick($botId, $bar, [], 'failed', $reason, ['error' => $msg])) {
            return ['status' => 'skipped', 'orders' => 0, 'error' => 'bar already handled'];
        }
        self::markBar($botId, $bar, $reason);
        self::note($botId, $msg);
        return ['status' => 'failed', 'orders' => 0, 'error' => mb_substr($msg, 0, 300)];
    }

    /**
     * The bot's row of this bar, written before anything is traded; 0 when there is one already (the bar was handled:
     * a repeated request stops here).
     * @param array<string,float> $targets
     */
    private static function tick(int $botId, string $bar, array $targets, string $status, ?string $reason, ?array $result = null): int
    {
        try {
            Db::exec('INSERT INTO bot_ticks (bot_id, bar_at, targets, status, reason, result) VALUES (?, ?, ?, ?, ?, ?)',
                [$botId, $bar, json_encode($targets ?: new \stdClass()), $status, $reason,
                 $result !== null ? json_encode($result, JSON_UNESCAPED_UNICODE) : null]);
        } catch (\PDOException $e) {
            if (str_contains($e->getMessage(), 'Duplicate') || $e->getCode() === '23000') {
                return 0;
            }
            throw $e;
        }
        return (int) Db::pdo()->lastInsertId();
    }

    private static function endTick(int $tickId, string $status, array $result): void
    {
        Db::exec('UPDATE bot_ticks SET status = ?, result = ? WHERE id = ?', [$status, json_encode($result, JSON_UNESCAPED_UNICODE), $tickId]);
    }

    /** The bar is the bot's last one (a later request for it, or an older one, is skipped); an AI bot's reason is kept with it. */
    private static function markBar(int $botId, string $bar, ?string $reason): void
    {
        Db::exec('UPDATE trade_bots SET last_bar_at = ?, last_reason = COALESCE(?, last_reason) WHERE id = ?', [$bar, $reason, $botId]);
    }

    /**
     * Brings one bot to its weights on Binance: sells, then buys with what the sells left. Also used for "sell all"
     * (empty weights) from the page.
     *
     * Binance calls are counted (one IP for every bot of this copy, and a live bot may trade every few seconds): the
     * trading rules are kept for ten minutes in a file of this server's temporary folder (rulesFor: PHP forgets its
     * static variables after every request under Apache), prices the caller has just read are used for the sells,
     * and when the sells placed nothing the buys plan from the same account, prices and cash (nothing changed in
     * between that the app did). The permissions of a live key are still asked every time.
     *
     * Between the sells and the buys the bot's status is read again: a bot paused meanwhile (the page's pause or
     * "sell all") buys nothing. $maxOrders is what is left of the bot's daily count: no order is placed past it
     * (sells come first, and a stop-loss sale passes null), and 'capped' says the rebalance was cut short.
     * @param array<string,mixed> $bot a trade_bots row joined with its key (network, key_enc, secret_enc)
     * @param array<string,float> $targets
     * @param array<string,float>|null $prices fresh prices of every symbol involved, or null to read them here
     * @param array<string,float>|null $free the account's free balances the caller has just read with syncHeld() (the
     *        bot's coins already brought to the account), or null to read them (and sync the coins) here
     * @return array{orders: list<array<string,mixed>>, capped?: bool}
     */
    public static function rebalance(array $bot, array $targets, string $tag, ?Binance $client = null, ?array $prices = null, ?int $maxOrders = null,
                                     ?array $free = null): array
    {
        $botId = (int) $bot['id'];
        $client ??= self::client(['owner' => $bot['owner'], 'network' => $bot['network'], 'key_enc' => $bot['key_enc'], 'secret_enc' => $bot['secret_enc']]);
        if ($bot['network'] === 'live') {                   // the permissions are asked again each time: they can be changed on Binance's side
            $why = self::refuseKey($client->restrictions());
            if ($why !== '') {
                if (isset($bot['key_id'])) {                // every bot of that key stops, instead of failing on every bar
                    Db::exec("UPDATE trade_bots SET status = 'paused', last_status = CONCAT('Anahtarın izinleri değişti: ', ?) WHERE key_id = ? AND status = 'active'",
                        [mb_substr($why, 0, 360), (int) $bot['key_id']]);
                }
                throw new BinanceError($why, 0, 0);
            }
        }
        [$held, $free] = $free !== null ? [self::held($botId), $free] : self::syncHeld($bot, $client);
        $symbols = array_values(array_unique([...array_keys($targets), ...array_keys($held)]));
        if (!$symbols) {
            return ['orders' => []];
        }
        $rules = self::rulesFor($client, (string) $bot['network'], $symbols);
        $orders = [];
        $first = true;
        $cash = 0.0;
        if ($prices !== null && array_diff($symbols, array_keys($prices))) {
            $prices = null;                                 // not every symbol: read them all again
        }
        foreach (['sell', 'buy'] as $side) {
            if ($side === 'buy' && $targets && (string) (Db::one('SELECT status FROM trade_bots WHERE id = ?', [$botId])['status'] ?? '') !== 'active') {
                break;                                      // paused (or sold out from the page) while the sells ran
            }
            if ($first || count($orders) > 0) {             // first pass, or the sells changed the account
                $prices = ($side === 'sell' ? $prices : null) ?? $client->prices($symbols);
                if (!$first) {
                    $free = self::balancesOf($client->account())[0];
                }
                $cash = (float) Db::one('SELECT cash_usdt FROM trade_bots WHERE id = ?', [$botId])['cash_usdt'];
                $first = false;
            }
            foreach (self::plan($side, $targets, $held, $cash, $prices, $rules, $free, (float) $bot['max_order_usdt']) as $i => $o) {
                if ($maxOrders !== null && count($orders) >= $maxOrders) {
                    return ['orders' => $orders, 'capped' => true];
                }
                $res = self::place($client, $bot, $o, "fs{$tag}{$side[0]}{$i}", $prices);
                if ($res['ok']) {
                    $held[$o['symbol']] = ($held[$o['symbol']] ?? 0) + ($o['side'] === 'buy' ? $res['qty'] : -$res['qty']);
                    foreach ($res['fee_coins'] ?? [] as $sym => $q) {   // a BNB fee taken off the bot's BNB
                        $held[$sym] = max(0.0, ($held[$sym] ?? 0) - $q);
                    }
                }
                unset($res['fee_coins']);
                $orders[] = $res;
            }
        }
        return ['orders' => $orders];
    }

    /** @return array<string,float> what the bot holds, by symbol */
    private static function held(int $botId): array
    {
        $held = [];
        foreach (Db::all('SELECT symbol, qty FROM bot_positions WHERE bot_id = ?', [$botId]) as $p) {
            $held[(string) $p['symbol']] = (float) $p['qty'];
        }
        return $held;
    }

    /**
     * An account answer as [free per asset, free + locked per asset] (pure; tested). An answer with no list of balances
     * is refused: Binance::call() gives [] for a body that is not JSON (an empty or HTML page from a proxy), and read as
     * "the account holds nothing" it would make syncHeld() take every coin off the bots' books.
     * @return array{0: array<string,float>, 1: array<string,float>}
     */
    public static function balancesOf(array $account): array
    {
        if (!isset($account['balances']) || !is_array($account['balances'])) {
            throw new BinanceError('Binance hesap bilgisini eksik verdi (bakiye listesi yok); botun coinlerine dokunulmadı, sonra yeniden denenecek.', 0, 0);
        }
        $free = $total = [];
        foreach ($account['balances'] as $b) {
            $a = (string) ($b['asset'] ?? '');
            $free[$a] = (float) ($b['free'] ?? 0);
            $total[$a] = $free[$a] + (float) ($b['locked'] ?? 0);
        }
        return [$free, $total];
    }

    /**
     * The bot's coins brought to what the account holds (reconcile()), read with one account request; call it only while
     * holding the bot's lease (a daily bot takes it for its run too), since a sale of this bot filled on Binance and not
     * yet booked would look like a shortfall. Where the account is short of a coin, every bot of the key holding it is
     * cut in this one pass, each to its share of the claims as they stood before any cut: cut one bot at a time, the
     * next would weigh its claim against shares already cut, and the shares would add up to more than the account
     * has. A position is changed only if it is still what was read (a trade or another sync in between wins). A cut
     * position keeps its cost in proportion and the person is told on each bot's card.
     * @param array<string,mixed> $bot a trade_bots row (id, key_id)
     * @return array{0: array<string,float>, 1: array<string,float>} [the bot's coins, the account's free balances]
     */
    public static function syncHeld(array $bot, Binance $client): array
    {
        $botId = (int) $bot['id'];
        [$free, $total] = self::balancesOf($client->account());
        $held = self::held($botId);
        if (!$held) {
            return [$held, $free];
        }
        $account = [];
        foreach (array_keys($held) as $sym) {
            $base = self::baseOf((string) $sym);
            $account[$sym] = $base !== null ? (float) ($total[$base] ?? 0) : 0.0;   // omitZeroBalances: a coin not listed is none
        }
        $others = $busy = $rows = [];
        foreach (Db::all("SELECT p.bot_id, p.symbol, p.qty, b.last_trade_at > CURRENT_TIMESTAMP(3) AS busy FROM bot_positions p JOIN trade_bots b ON b.id = p.bot_id
                           WHERE b.key_id = ? AND b.id <> ? AND b.status IN ('active','paused') AND p.qty > 0",
                [(int) ($bot['key_id'] ?? 0), $botId]) as $o) {
            $sym = (string) $o['symbol'];
            $others[$sym] = ($others[$sym] ?? 0) + (float) $o['qty'];
            $rows[$sym][] = [(int) $o['bot_id'], (float) $o['qty']];
            if ((int) $o['busy'] === 1) {
                $busy[] = $sym;
            }
        }
        $r = self::reconcile($held, $account, $others, $busy);
        if (!$r['cut']) {
            return [$held, $free];
        }
        $said = [];                                         // bot id => what was corrected of its coins
        foreach ($r['cut'] as $sym => [$was, $now]) {
            $coin = (string) self::baseOf((string) $sym);
            foreach ([[$botId, $was], ...($rows[$sym] ?? [])] as [$id, $q]) {
                $to = $id === $botId ? $now : $q * $r['ratio'][$sym];
                if (!self::cutPosition($id, (string) $sym, $q, $to)) {
                    if ($id === $botId) {                   // changed meanwhile: this bot goes on with what the table says
                        $r['held'][$sym] = (float) (Db::one('SELECT qty FROM bot_positions WHERE bot_id = ? AND symbol = ?', [$botId, $sym])['qty'] ?? 0);
                    }
                    continue;
                }
                $said[$id][] = $to <= 0 ? "$coin hesapta yok" : "$coin " . self::qtyText($q) . ' yerine ' . self::qtyText($to);
                error_log("[finsent] bot $id: $sym position $q cut to $to (the account holds less; synced by bot $botId)");
            }
            if (($r['held'][$sym] ?? 0) <= 0) {
                unset($r['held'][$sym]);
            }
        }
        foreach ($said as $id => $list) {
            self::$corrected[$id] = self::CORRECTION . ' (elle ya da Binance\'te satılmış olabilir); bot kendi payını hesaptakine göre düzeltti: '
                . implode(', ', $list) . '.';
            $old = Db::one('SELECT last_status FROM trade_bots WHERE id = ?', [$id])['last_status'] ?? null;
            self::note($id, self::statusWithCorrection($old, self::$corrected[$id]));
        }
        return [$r['held'], $free];
    }

    /**
     * One position set from $was to $to (removed at 0), only if it still holds $was: false when a trade or another
     * sync changed it after it was read. The cost follows the quantity.
     */
    private static function cutPosition(int $bot, string $sym, float $was, float $to): bool
    {
        // compared with a tolerance: the quantity went through PHP floats and back to the driver as text
        $same = 'ABS(qty - ?) <= ?';
        $tol = max(1e-12, abs($was) * 1e-9);
        if ($to <= 0) {
            return Db::exec("DELETE FROM bot_positions WHERE bot_id = ? AND symbol = ? AND $same", [$bot, $sym, $was, $tol]) === 1;
        }
        return Db::exec("UPDATE bot_positions SET qty = ?, cost_usdt = cost_usdt * ? WHERE bot_id = ? AND symbol = ? AND $same",
            [$to, $was > 0 ? $to / $was : 1.0, $bot, $sym, $was, $tol]) === 1;
    }

    /** A coin amount for a sentence: up to 8 decimals, no trailing zeros, Turkish decimal comma. */
    private static function qtyText(float $q): string
    {
        $t = rtrim(rtrim(number_format($q, $q >= 1 ? 4 : 8, ',', '.'), '0'), ',');
        return $t === '' ? '0' : $t;
    }

    /**
     * Binance's trading rules of some symbols, kept for ten minutes in a file per network in this server's temporary
     * folder (they change seldom; a wrong step only gets an order refused, which is recorded like any refusal). A
     * static variable would not do: Apache's PHP forgets it after every request, and exchangeInfo weighs 20 of the
     * IP's Binance budget, asked on every live rebalance. Two requests writing at once: the last one wins, both whole
     * (written to a file of its own, then renamed).
     * @param list<string> $symbols
     * @return array<string,array<string,mixed>>
     */
    private static function rulesFor(Binance $client, string $network, array $symbols): array
    {
        $now = time();
        $file = sys_get_temp_dir() . '/finsent_bn_rules_' . preg_replace('/[^a-z]/', '', $network) . '.json';
        $kept = json_decode((string) @file_get_contents($file), true);
        $kept = is_array($kept) ? $kept : [];
        $out = [];
        $missing = [];
        foreach ($symbols as $sym) {
            $hit = $kept[$sym] ?? null;
            if (is_array($hit) && is_array($hit[0] ?? null) && (int) ($hit[1] ?? 0) > $now) {
                $out[$sym] = $hit[0];
            } else {
                $missing[] = $sym;
            }
        }
        if ($missing) {
            foreach ($client->rules($missing) as $sym => $r) {
                $kept[$sym] = [$r, $now + 600];
                $out[$sym] = $r;
            }
            $kept = array_filter($kept, fn($h) => is_array($h) && (int) ($h[1] ?? 0) > $now);
            $tmp = $file . '.' . getmypid() . '.tmp';
            if (@file_put_contents($tmp, (string) json_encode($kept)) !== false) {
                @rename($tmp, $file);
            }
        }
        return $out;
    }

    /**
     * One market order for a bot, kept with what it did to the bot's cash and coins (in one transaction with its record).
     * A manual order ($bot without an id) is only recorded.
     * @param array<string,mixed> $o a row of plan()
     * @param array<string,float>|null $prices prices already read in this rebalance, used to price a fee in BNB
     * @return array<string,mixed>
     */
    public static function place(Binance $client, array $bot, array $o, string $clientId, ?array $prices = null): array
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
            $orderRow = self::record($bot, $o['symbol'], $o['side'], $f['qty'], $f['quote'], $f['price'], (string) ($ans['status'] ?? 'FILLED'),
                isset($ans['orderId']) ? (string) $ans['orderId'] : null, trim(($o['why'] ?? '') . ($f['fee_other'] !== '' ? " · komisyon {$f['fee_other']}" : '')));
            $pdo->commit();
        } catch (\Throwable $e) {
            $pdo->rollBack();
            error_log('[finsent] bot order kept badly: ' . $e->getMessage());
            throw $e;
        }
        // the fill is booked; a fee in a third coin is the bot's in a second, small step (a slow price request here
        // can no longer keep the fill itself from being booked)
        $feeCoins = $botId && $f['fee_assets'] ? self::chargeFee($client, $botId, $orderRow, $o, $f['fee_assets'], $prices) : [];
        return ['ok' => true, 'symbol' => $o['symbol'], 'side' => $o['side'], 'qty' => $f['qty'], 'quote' => round($f['quote'], 2), 'price' => $f['price'],
                'fee_coins' => $feeCoins];
    }

    /**
     * A fee a bot's order paid in a third coin (BNB, with Binance's "pay fees with BNB"), made the bot's cost as much as
     * one taken in USDT: off its own position in that coin where it holds one (feeFrom()), else priced and taken off its
     * cash (on a buy it is part of the coin's cost too). When the price cannot be read, the fee stays in the note only.
     * A failure here is logged and leaves the booked fill as it is.
     * @param array<string,float> $fees asset => amount
     * @param array<string,float>|null $prices
     * @return array<string,float> what was taken off the bot's positions, by symbol
     */
    private static function chargeFee(Binance $client, int $botId, int $orderRow, array $o, array $fees, ?array $prices): array
    {
        try {
            $split = self::feeFrom($fees, self::held($botId));
            $usd = 0.0;
            if ($split['cash']) {
                $pairs = array_map(fn($a) => $a . 'USDT', array_keys($split['cash']));
                if ($prices === null || array_diff($pairs, array_keys($prices))) {
                    $prices = $client->prices($pairs);
                }
                $usd = self::feeUsdt($split['cash'], $prices);
            }
            $pdo = Db::pdo();
            $pdo->beginTransaction();
            try {
                foreach ($split['coins'] as $sym => $q) {
                    $pos = Db::one('SELECT qty FROM bot_positions WHERE bot_id = ? AND symbol = ?', [$botId, $sym]);
                    $was = (float) ($pos['qty'] ?? 0);
                    if ($was <= 0) {
                        continue;
                    }
                    $left = max(0.0, $was - $q);
                    if ($left <= 0) {
                        Db::exec('DELETE FROM bot_positions WHERE bot_id = ? AND symbol = ?', [$botId, $sym]);
                    } else {
                        Db::exec('UPDATE bot_positions SET qty = ?, cost_usdt = cost_usdt * ? WHERE bot_id = ? AND symbol = ?', [$left, $left / $was, $botId, $sym]);
                    }
                }
                if ($usd > 0) {
                    Db::exec('UPDATE trade_bots SET cash_usdt = cash_usdt - ? WHERE id = ?', [$usd, $botId]);
                    if ($o['side'] === 'buy') {
                        Db::exec('UPDATE bot_positions SET cost_usdt = cost_usdt + ? WHERE bot_id = ? AND symbol = ?', [$usd, $botId, $o['symbol']]);
                    }
                }
                $said = implode(', ', array_filter([
                    $split['coins'] ? 'botun ' . implode(', ', array_map(fn($s) => (string) self::baseOf((string) $s), array_keys($split['coins']))) . ' payından düşüldü' : '',
                    $usd > 0 ? '≈ ' . number_format($usd, 4, ',', '.') . ' USDT bottan düşüldü' : '']));
                if ($said !== '' && $orderRow > 0) {
                    Db::exec('UPDATE exchange_orders SET note = ? WHERE id = ?',
                        [mb_substr((string) (Db::one('SELECT note FROM exchange_orders WHERE id = ?', [$orderRow])['note'] ?? '') . " ($said)", 0, 255), $orderRow]);
                }
                $pdo->commit();
            } catch (\Throwable $e) {
                $pdo->rollBack();
                throw $e;
            }
            return $split['coins'];
        } catch (\Throwable $e) {
            error_log("[finsent] bot $botId: fee not charged: " . $e->getMessage());
            return [];
        }
    }

    /**
     * Fees paid in other coins, in USDT at these prices (pure; tested); a coin without a price counts 0.
     * @param array<string,float> $fees asset => amount
     * @param array<string,float> $prices pair (ASSETUSDT) => price
     */
    public static function feeUsdt(array $fees, array $prices): float
    {
        $sum = 0.0;
        foreach ($fees as $asset => $amount) {
            $sum += (float) $amount * (float) ($prices[$asset . 'USDT'] ?? 0);
        }
        return $sum;
    }

    /** One order kept in exchange_orders; @return int its row id */
    public static function record(array $bot, string $symbol, string $side, ?float $qty, ?float $quote, ?float $price, string $status, ?string $orderId, ?string $note): int
    {
        Db::exec('INSERT INTO exchange_orders (owner, key_id, network, bot_id, symbol, side, qty, quote_usdt, price, status, order_id, note)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [$bot['owner'], (int) $bot['key_id'], $bot['network'], isset($bot['id']) ? (int) $bot['id'] : null, $symbol, $side, $qty, $quote, $price,
             mb_substr($status, 0, 16), $orderId, $note !== null ? mb_substr($note, 0, 255) : null]);
        return (int) Db::pdo()->lastInsertId();
    }
}
