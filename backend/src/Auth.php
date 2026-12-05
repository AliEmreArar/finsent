<?php

declare(strict_types=1);

namespace FinSent;

use GuzzleHttp\Client;

/**
 * Who is asking.
 *
 * The app runs in one of two ways:
 *
 *  - **at home** (the default): no sign-in. Whoever reaches it is the owner. This is the copy on
 *    http://localhost:8080 that the owner develops on.
 *  - **shared** (FINSENT_REQUIRE_LOGIN=1): the copy invited people reach. Every request must come
 *    from someone who was let in; nobody else gets a page or a row of data. The e-mail address of
 *    the visitor says whose portfolios, strategies, alarms and drawings the request may touch.
 *    There are two ways of being let in (FINSENT_SIGNIN):
 *      - `approval` (the default): the owner approves each person's device from an e-mail or from
 *        the app (FinSent\SignIn). Needs no outside service and no domain.
 *      - `access`: Cloudflare Access in front; every request carries the token it signs once the
 *        visitor proved their address, and the app verifies that token itself.
 *
 * The owner's own addresses (FINSENT_OWNER_EMAILS) see the owner's data through the shared copy
 * too; everybody else is a guest with data of their own.
 */
final class Auth
{
    private const CERTS_TTL = 3600;
    private const CERTS_RETRY = 60;

    /** @var array{email: string, owner: bool}|null */
    private static ?array $user = null;

    /** none (at home) | approval | access */
    public static function mode(): string
    {
        if (Config::get('FINSENT_REQUIRE_LOGIN') !== '1') {
            return 'none';
        }
        return Config::get('FINSENT_SIGNIN', 'approval') === 'access' ? 'access' : 'approval';
    }

    public static function required(): bool
    {
        return self::mode() !== 'none';
    }

    /** Settles who this request is from, or refuses it. */
    public static function boot(): void
    {
        if (!self::required()) {
            // Development: FINSENT_ACT_AS=someone@example.com shows the home copy as that guest would
            // see it. It only ever takes powers away (at home the visitor is the owner anyway), and a
            // shared copy never reads it: there only a signed token counts.
            $as = mb_strtolower(trim((string) Config::get('FINSENT_ACT_AS', '')));
            self::$user = $as !== '' && filter_var($as, FILTER_VALIDATE_EMAIL) !== false
                ? ['email' => $as, 'owner' => false]
                : ['email' => '', 'owner' => true];
            return;
        }
        if (self::mode() === 'approval') {
            $u = SignIn::sessionUser($_COOKIE[SignIn::SESSION_COOKIE] ?? null);
            if ($u === null) {
                throw new HttpError(401, 'Giriş gerekli.');
            }
            self::$user = ['email' => $u['email'], 'owner' => in_array($u['email'], self::ownerEmails(), true)];
            return;
        }
        $issuer = AccessToken::issuer((string) Config::get('FINSENT_ACCESS_TEAM', ''));
        $audience = trim((string) Config::get('FINSENT_ACCESS_AUD', ''));
        if ($issuer === null || !preg_match('/^[A-Za-z0-9_-]{16,200}$/', $audience)) {
            throw new HttpError(503, 'Paylaşım ayarları eksik: FINSENT_ACCESS_TEAM ve FINSENT_ACCESS_AUD tanımlı değil.');
        }
        $jwt = $_SERVER['HTTP_CF_ACCESS_JWT_ASSERTION'] ?? '';
        if (!is_string($jwt) || $jwt === '') {
            throw new HttpError(401, 'Giriş gerekli.');
        }
        try {
            try {
                $claims = AccessToken::verify($jwt, self::certs($issuer), $issuer, $audience, time());
            } catch (AccessDenied $e) {
                if (!$e->unknownKey) {
                    throw $e;
                }
                // Cloudflare rotates its signing keys: ask once more before refusing
                $claims = AccessToken::verify($jwt, self::certs($issuer, true), $issuer, $audience, time());
            }
        } catch (AccessDenied $e) {
            error_log('[finsent] sign-in token refused: ' . $e->getMessage());
            throw new HttpError(401, 'Giriş doğrulanamadı: belirteç ' . $e->getMessage() . '.');
        }
        $email = mb_strtolower(trim((string) $claims['email']));
        self::$user = ['email' => $email, 'owner' => in_array($email, self::ownerEmails(), true)];
    }

    private static bool $sealed = false;

    /**
     * Runs `$fn` with the visitor's identity out of reach. An answer that is the same for every
     * visitor (Router::shared) may be kept and handed to the next one: a handler that asks who is
     * there while computing it fails here, loudly, instead of giving one person's answer to all.
     * @template T
     * @param callable():T $fn
     * @return T
     */
    public static function sealed(callable $fn): mixed
    {
        $was = self::$sealed;
        self::$sealed = true;
        try {
            return $fn();
        } finally {
            self::$sealed = $was;
        }
    }

    /** @return array{email: string, owner: bool} */
    private static function user(): array
    {
        if (self::$sealed) {
            throw new \LogicException('a shared answer asked who the visitor is: register its route with get(), not shared()');
        }
        if (self::$user === null) {
            if (self::required()) {
                throw new HttpError(401, 'Giriş gerekli.');
            }
            self::$user = ['email' => '', 'owner' => true];
        }
        return self::$user;
    }

    /** The signed-in address; empty at home, where nobody signs in. */
    public static function email(): string
    {
        return self::user()['email'];
    }

    public static function isOwner(): bool
    {
        return self::user()['owner'];
    }

    /** What the `owner` column of a personal row holds for this visitor: '' for the app's owner, the e-mail for a guest. */
    public static function owner(): string
    {
        $u = self::user();
        return $u['owner'] ? '' : $u['email'];
    }

    /** A personal row is the visitor's own, or the visitor is the owner (the daily pipeline acts on every portfolio). */
    public static function canAccess(?string $rowOwner): bool
    {
        return (string) $rowOwner === self::owner() || self::isOwner();
    }

    public static function requireOwner(): void
    {
        if (!self::isOwner()) {
            throw new HttpError(403, 'Bu bölüm yalnızca uygulamanın sahibine açık.');
        }
    }

    /** For tests: act as this visitor. */
    public static function actAs(string $email, bool $owner): void
    {
        self::$user = ['email' => $email, 'owner' => $owner];
    }

    /** @return list<string> */
    public static function ownerEmails(): array
    {
        $raw = mb_strtolower((string) Config::get('FINSENT_OWNER_EMAILS', ''));
        return array_values(array_filter(preg_split('/[\s,;]+/', $raw) ?: []));
    }

    // ------------------------------------------------------------------ writes come from our own pages
    /**
     * A request that changes something must come from the app's own pages. Without this, a page on
     * another site could post a form with the visitor's session (their sign-in cookie at Cloudflare,
     * or simply their browser's reach to localhost) and place orders or delete portfolios in their name.
     */
    public static function checkOrigin(string $method): void
    {
        if (in_array($method, ['GET', 'HEAD', 'OPTIONS'], true)) {
            return;
        }
        $ok = self::originAllowed($_SERVER['HTTP_ORIGIN'] ?? null, $_SERVER['HTTP_SEC_FETCH_SITE'] ?? null,
            (string) ($_SERVER['HTTP_HOST'] ?? ''), Config::get('FINSENT_PUBLIC_URL'));
        if (!$ok) {
            throw new HttpError(403, 'Bu istek uygulamanın kendi sayfasından gelmiyor.');
        }
    }

    /**
     * @param string|null $origin    the Origin header (browsers send it with every write)
     * @param string|null $fetchSite the Sec-Fetch-Site header, where the browser sends it
     * @param string      $host      the Host header the request arrived with
     * @param string|null $publicUrl the address the shared copy is published at, if set
     */
    public static function originAllowed(?string $origin, ?string $fetchSite, string $host, ?string $publicUrl = null): bool
    {
        if ($fetchSite !== null && $fetchSite !== '' && !in_array($fetchSite, ['same-origin', 'none'], true)) {
            return false;
        }
        if ($origin === null || $origin === '') {
            return true;                       // not a browser page: the pipeline, a script
        }
        // A page sent with "Referrer-Policy: no-referrer" (the sign-in and approval pages, whose address
        // is their key) makes the browser send "Origin: null" with its own form. Sec-Fetch-Site is set by
        // the browser and cannot be forged by a page; a sandboxed frame gets "cross-site", not this.
        if ($origin === 'null' && $fetchSite === 'same-origin') {
            return true;
        }
        $o = parse_url($origin);
        if (!is_array($o) || empty($o['host'])) {
            return false;                      // "null": a sandboxed frame or a local file
        }
        $at = fn(array $u): string => strtolower((string) $u['host']) . (isset($u['port']) ? ':' . $u['port'] : '');
        if ($host !== '' && $at($o) === strtolower($host)) {
            return true;
        }
        $p = $publicUrl ? parse_url($publicUrl) : null;
        return is_array($p) && !empty($p['host']) && $at($o) === $at($p) && ($o['scheme'] ?? '') === ($p['scheme'] ?? '');
    }

    // ------------------------------------------------------------------ Cloudflare's signing certificates
    /**
     * The team's signing certificates by key id, kept for an hour in the temp folder. A token signed
     * with a key we do not hold triggers one fresh fetch (at most once a minute); when Cloudflare
     * cannot be reached the last certificates stay in use.
     * @return array<string,string>
     */
    private static function certs(string $issuer, bool $refresh = false): array
    {
        $file = sys_get_temp_dir() . '/finsent-access-' . md5($issuer) . '.json';
        $cache = is_file($file) ? json_decode((string) @file_get_contents($file), true) : null;
        $age = is_array($cache) ? time() - (int) ($cache['fetched_at'] ?? 0) : PHP_INT_MAX;
        if (is_array($cache) && !empty($cache['certs']) && $age < ($refresh ? self::CERTS_RETRY : self::CERTS_TTL)) {
            return $cache['certs'];
        }
        // nothing to fall back on and the last attempt just failed: do not make every request wait for another one
        if (is_array($cache) && empty($cache['certs']) && time() - (int) ($cache['failed_at'] ?? 0) < self::CERTS_RETRY / 2) {
            throw new HttpError(503, 'Giriş doğrulama servisine ulaşılamıyor. Biraz sonra yeniden deneyin.');
        }
        try {
            $res = (new Client(['timeout' => 6, 'connect_timeout' => 4]))->get($issuer . '/cdn-cgi/access/certs');
            $certs = AccessToken::certs((array) json_decode((string) $res->getBody(), true));
            if (!$certs) {
                throw new \RuntimeException('no certificates in the answer');
            }
            $tmp = $file . '.' . bin2hex(random_bytes(4));
            file_put_contents($tmp, json_encode(['fetched_at' => time(), 'certs' => $certs]));
            rename($tmp, $file);
            return $certs;
        } catch (\Throwable $e) {
            error_log('[finsent] could not fetch the Access certificates: ' . $e->getMessage());
            if (is_array($cache) && !empty($cache['certs'])) {
                return $cache['certs'];
            }
            @file_put_contents($file, json_encode(['fetched_at' => 0, 'certs' => [], 'failed_at' => time()]));
            throw new HttpError(503, 'Giriş doğrulama servisine ulaşılamıyor. Biraz sonra yeniden deneyin.');
        }
    }

    // ------------------------------------------------------------------ personal rows
    /** @var array<string,bool> */
    private static array $columns = [];

    /**
     * Personal tables carry an `owner` column: '' for the app's owner, the e-mail for a guest.
     * Databases created before sharing existed get it here; what they already hold stays the owner's.
     */
    public static function ownerColumn(string $table): void
    {
        if (isset(self::$columns[$table]) || !preg_match('/^[a-z_]+$/', $table)) {
            return;
        }
        if (!Db::one("SHOW COLUMNS FROM `$table` LIKE 'owner'")) {
            try {
                Db::exec("ALTER TABLE `$table` ADD COLUMN owner VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
                          ADD KEY idx_{$table}_owner (owner)");
            } catch (\PDOException $e) {
                if (!str_contains($e->getMessage(), 'Duplicate column')) {     // another request added it a moment ago
                    throw $e;
                }
            }
        }
        self::$columns[$table] = true;
    }
}
