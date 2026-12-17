<?php

declare(strict_types=1);

namespace FinSent;

/**
 * Answers kept between requests, on a copy whose data changes only when the owner's machine sends it.
 *
 * The always-on copy reads a database across a network, and that database takes seconds for the
 * questions a page asks about every row. Measured there on 2026-12-03: the opening page's numbers
 * (/api/overview) took 18 s, the list of symbols 5 to 12 s, and each such answer cost thousands
 * of the free tier's monthly request units. Between two pushes those answers cannot change. So the
 * answer to a GET that is the same for every visitor is stored, compressed, in the database itself
 * (the host has no disk and forgets its files whenever it sleeps) under the address that was
 * asked, and served from there until one of three things changes:
 *
 *   - the data: `finsent cloud-push` writes a new `data_version` when it has sent something;
 *   - the code: every deploy has its own stamp;
 *   - the settings an answer shows (which model reads the news).
 *
 * After a push the owner's machine asks for the heavy answers once (POST /api/warm with a key it
 * left in the database a moment before), so the first visitor does not wait for them either.
 *
 * At home none of this runs (FINSENT_CACHE is not set): the pipeline writes there all day.
 * Only routes registered with Router::shared() are kept; see there for what makes an answer shared.
 */
final class Cache
{
    public const TABLE = 'api_cache';
    public const VERSION_KEY = 'data_version';
    public const WARM_KEY = 'warm_key';
    /** an answer is kept when it is at most this many bytes, compressed (the largest today is about 40 KB) */
    private const MAX_BYTES = 600_000;
    /** 27 answers were kept on 2026-12-18; the bound is for the days a crawler walks every symbol and range */
    private const MAX_ROWS = 5_000;

    /** what happened to this request's answer: hit | miss | off (this database has no data version) */
    public static string $state = 'off';
    private static ?string $version = null;
    private static ?string $code = null;

    public static function on(): bool
    {
        return Config::get('FINSENT_CACHE') === '1';
    }

    /**
     * The name an answer is kept under: the path and the parameters in a fixed order, so that
     * ?a=1&b=2 and ?b=2&a=1 are one answer. Null when the request has no such name (a parameter
     * given as a list, an over-long path).
     * @param array<string|int,mixed> $query
     */
    public static function key(string $path, array $query): ?string
    {
        foreach ($query as $v) {
            if (!is_string($v)) {
                return null;
            }
        }
        if ($path === '' || strlen($path) > 150) {
            return null;
        }
        ksort($query, SORT_STRING);
        $q = http_build_query($query);
        $key = $q === '' ? $path : "$path?$q";
        return strlen($key) <= 180 ? $key : $path . '?#' . substr(hash('sha256', $q), 0, 24);
    }

    /** What changes when the code or the settings that show in answers change. */
    public static function code(): string
    {
        if (self::$code === null) {
            $build = self::build();
            $shown = Config::llmProvider() . '|' . (Config::llmEnabled() ? Config::llmModel() : '') . '|' . (Config::grokEnabled() ? '1' : '0');
            self::$code = $build . '.' . substr(md5($shown), 0, 6);
        }
        return self::$code;
    }

    /**
     * The version of the code being served: the deploy's commit, or without one the newest change among the served
     * files, looked up once a minute (walking every file on each request is what GET /api/me used to do).
     */
    public static function build(): string
    {
        $commit = (string) Config::get('RENDER_GIT_COMMIT', '');
        return preg_match('/^[a-f0-9]{7,40}$/', $commit) ? substr($commit, 0, 12) : self::filesVersion();
    }

    private static function filesVersion(): string
    {
        $memo = sys_get_temp_dir() . '/finsent_code_version';
        if (is_file($memo) && time() - (int) @filemtime($memo) < 60) {
            $v = trim((string) @file_get_contents($memo));
            if ($v !== '') {
                return $v;
            }
        }
        $v = Controllers\AccountController::version();
        @file_put_contents($memo, $v, LOCK_EX);
        return $v;
    }

    private static function stamp(string $version): string
    {
        return $version . '|' . self::code();
    }

    /**
     * Answers a shared GET: from what is kept when that is still good, otherwise by computing it
     * (and keeping it). Where nothing is kept (at home), it only computes.
     * @param callable():mixed $compute
     */
    public static function answer(string $path, callable $compute): void
    {
        $key = self::on() ? self::key($path, $_GET) : null;
        $kept = $key === null ? null : self::get($key);
        if ($kept !== null) {
            header('X-FinSent-Cache: hit');
            Http::kept($kept);
            return;
        }
        Http::$read = [];
        $json = Http::encode($compute());
        if ($key !== null) {
            if (!self::unread($_GET, Http::$read)) {
                self::put($key, $json);
            }
            header('X-FinSent-Cache: ' . self::$state);
        }
        Http::text($json);
    }

    /**
     * The parameters of a request its handler never read (pure; tested). An answer with any is served but not kept:
     * it is the answer without them, and keeping it under their name would let ?x=1, ?x=2, ... each add a row.
     * @param array<string|int,mixed> $query
     * @param array<string,true> $read
     * @return list<string>
     */
    public static function unread(array $query, array $read): array
    {
        return array_values(array_map('strval', array_diff(array_keys($query), array_keys($read))));
    }

    /** The kept answer to `$key` (gzip-compressed JSON) when it was made from today's data by today's code. */
    public static function get(string $key): ?string
    {
        self::$state = 'off';
        self::$version = null;
        try {
            $row = self::read($key);
        } catch (\PDOException $e) {
            if (!self::missingTable($e)) {
                error_log('[finsent] cache: ' . $e->getMessage());
                return null;
            }
            try {                               // a database from before answers were kept: make room, ask again
                self::ensureTables();
                $row = self::read($key);
            } catch (\PDOException $e2) {
                error_log('[finsent] cache: ' . $e2->getMessage());
                return null;
            }
        }
        if ($row === null || (string) $row['version'] === '') {
            return null;                        // nobody has pushed to this database: its data may change at any moment
        }
        self::$version = (string) $row['version'];
        self::$state = 'miss';
        if ($row['body'] === null || $row['stamp'] !== self::stamp(self::$version)) {
            return null;
        }
        self::$state = 'hit';
        return (string) $row['body'];
    }

    /** @return array<string,mixed>|null */
    private static function read(string $key): ?array
    {
        return Db::one('SELECT v.v AS version, c.stamp, c.body FROM app_settings v LEFT JOIN ' . self::TABLE . ' c ON c.k = ?
                         WHERE v.k = ?', [$key, self::VERSION_KEY]);
    }

    /** Keeps an answer under the data version get() just read. Never fails a request: a problem is logged. */
    public static function put(string $key, string $json): bool
    {
        if (self::$version === null || $json === '') {
            return false;
        }
        $gz = gzencode($json, 6);
        if ($gz === false || strlen($gz) > self::MAX_BYTES) {
            return false;
        }
        try {
            Db::exec('INSERT INTO ' . self::TABLE . ' (k, stamp, body) VALUES (?, ?, ?)
                      ON DUPLICATE KEY UPDATE stamp = VALUES(stamp), body = VALUES(body), created_at = CURRENT_TIMESTAMP',
                     [$key, self::stamp(self::$version), $gz]);
        } catch (\Throwable $e) {
            error_log('[finsent] cache: could not keep ' . $key . ': ' . $e->getMessage());
            return false;
        }
        if (random_int(1, 200) === 1) {
            try {
                self::prune();
            } catch (\Throwable $e) {
                error_log('[finsent] cache: ' . $e->getMessage());
            }
        }
        return true;
    }

    /**
     * Keeps the table within its bound: beyond it the oldest answers go, down to nine tenths of it, in one statement.
     * The owner's machine empties the table whenever it has sent new data, and an answer made by older code is
     * overwritten when it is asked for again; this is for the days in between. Answers with parameters a handler
     * never read are not kept at all (answer()), so what fills the table is real addresses.
     */
    public static function prune(): void
    {
        $n = (int) (Db::one('SELECT COUNT(*) AS n FROM ' . self::TABLE)['n'] ?? 0);
        $drop = self::overflow($n);
        if ($drop > 0) {
            Db::exec('DELETE FROM ' . self::TABLE . ' ORDER BY created_at LIMIT ' . $drop);
        }
    }

    /** How many of `$n` kept answers prune() deletes (pure; tested): none within the bound, else down to 90 % of it. */
    public static function overflow(int $n): int
    {
        return $n > self::MAX_ROWS ? $n - intdiv(self::MAX_ROWS * 9, 10) : 0;
    }

    public static function ensureTables(): void
    {
        Settings::get(self::VERSION_KEY);       // creates app_settings where it is missing
        Db::exec('CREATE TABLE IF NOT EXISTS ' . self::TABLE . ' (
            k          VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
            stamp      VARCHAR(96)  NOT NULL,
            body       MEDIUMBLOB   NOT NULL,
            created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_cache_created (created_at)
        ) ENGINE=InnoDB');
    }

    private static function missingTable(\PDOException $e): bool
    {
        return $e->getCode() === '42S02' || (int) ($e->errorInfo[1] ?? 0) === 1146;
    }

    // ------------------------------------------------------------------ warming after a push
    /**
     * A warm-up request names one address to compute and keep. It comes from the owner's machine
     * right after a push, with a key that machine wrote into the database a moment before
     * (app_settings.warm_key holds the key's SHA-256 and the time it ends): whoever can write to the
     * database is the owner anyway, and nobody else can make this copy do heavy work.
     * Returns the address asked for; refuses everything else.
     */
    public static function warmPath(): string
    {
        $key = (string) ($_SERVER['HTTP_X_FINSENT_WARM'] ?? '');
        if (!self::on() || !preg_match('/^[a-f0-9]{64}$/', $key)) {
            throw new HttpError(403, 'forbidden');
        }
        [$hash, $until] = array_pad(explode(':', (string) Settings::get(self::WARM_KEY), 2), 2, '');
        if (!preg_match('/^[a-f0-9]{64}$/', $hash) || !hash_equals($hash, hash('sha256', $key)) || (int) $until < time()) {
            throw new HttpError(403, 'forbidden');
        }
        $path = Http::body()['path'] ?? null;
        if (!is_string($path) || !preg_match('#^/api/[A-Za-z0-9_./%?&=,+:-]{1,300}$#', $path)) {
            throw new HttpError(400, 'path: an address of this app, like /api/overview');
        }
        return $path;
    }

    /**
     * Computes the answer to one shared address and keeps it, as a visitor's request would have.
     * @return array<string,mixed>
     */
    public static function warm(Router $router, string $target): array
    {
        $path = rtrim((string) parse_url($target, PHP_URL_PATH), '/');
        parse_str((string) parse_url($target, PHP_URL_QUERY), $query);
        $_GET = $query;                         // the handlers read their parameters from the request
        [$handler, $args, $shared, $when] = $router->find('GET', $path);
        $key = self::key($path, $query);
        if (!$shared || ($when !== null && !$when()) || $key === null) {
            throw new HttpError(400, 'not an answer that is kept: ' . $path);
        }
        $t0 = microtime(true);
        if (self::get($key) !== null) {
            return ['path' => $target, 'kept' => 'already'];
        }
        if (self::$version === null) {
            throw new HttpError(409, 'this database has no data version yet: nothing is kept');
        }
        Http::$read = [];
        $json = Http::encode(Auth::sealed(fn() => $handler(...array_map('urldecode', $args))));
        if ($unread = self::unread($query, Http::$read)) {
            throw new HttpError(400, 'parameters this address does not read: ' . implode(', ', $unread));
        }
        if (!self::put($key, $json)) {
            throw new HttpError(500, 'the answer could not be kept: ' . $path);
        }
        return ['path' => $target, 'kept' => 'stored', 'ms' => (int) round((microtime(true) - $t0) * 1000), 'bytes' => strlen($json)];
    }
}
