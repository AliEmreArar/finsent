<?php

declare(strict_types=1);

namespace FinSent;

/**
 * The signed token Cloudflare Access puts on every request it lets through to a shared copy of
 * the app (header Cf-Access-Jwt-Assertion). Checking it here, and not only at Cloudflare's edge,
 * is what keeps the app closed when the Access application is missing or set up wrong: a request
 * without a token that verifies gets nothing.
 *
 * Pure: the caller brings the signing certificates and the clock, so the tests need no network.
 */
final class AccessToken
{
    /** Seconds a clock may differ between Cloudflare and this machine. */
    public const LEEWAY = 60;

    /**
     * @param array<string,string> $certs signing certificates by key id (PEM), from the team's /cdn-cgi/access/certs
     * @param string $issuer   https://<team>.cloudflareaccess.com
     * @param string $audience the Access application's AUD tag
     * @return array<string,mixed> the claims of a token that verified
     * @throws AccessDenied
     */
    public static function verify(string $jwt, array $certs, string $issuer, string $audience, int $now): array
    {
        $parts = explode('.', $jwt);
        if (count($parts) !== 3 || strlen($jwt) > 8192) {
            throw new AccessDenied('biçimi geçersiz');
        }
        [$h, $p, $s] = $parts;
        $header = json_decode(self::decode($h), true);
        $claims = json_decode(self::decode($p), true);
        $signature = self::decode($s);
        if (!is_array($header) || !is_array($claims) || $signature === '') {
            throw new AccessDenied('biçimi geçersiz');
        }
        // one algorithm only: a token that names its own ("none", HS256 with the public key as secret) is refused
        if (($header['alg'] ?? null) !== 'RS256') {
            throw new AccessDenied('imza türü kabul edilmiyor');
        }
        $kid = $header['kid'] ?? null;
        if (!is_string($kid) || !isset($certs[$kid])) {
            throw new AccessDenied('imza anahtarı tanınmıyor', true);
        }
        $key = openssl_pkey_get_public($certs[$kid]);
        if ($key === false || openssl_verify("$h.$p", $signature, $key, OPENSSL_ALGO_SHA256) !== 1) {
            throw new AccessDenied('imza doğrulanamadı');
        }
        if (($claims['iss'] ?? null) !== $issuer) {
            throw new AccessDenied('başka bir kuruluş için düzenlenmiş');
        }
        $aud = $claims['aud'] ?? [];
        if ($audience === '' || !in_array($audience, is_array($aud) ? $aud : [$aud], true)) {
            throw new AccessDenied('başka bir uygulama için düzenlenmiş');
        }
        $exp = $claims['exp'] ?? null;
        if (!is_int($exp) || $exp < $now - self::LEEWAY) {
            throw new AccessDenied('süresi dolmuş');
        }
        foreach (['nbf', 'iat'] as $c) {
            if (isset($claims[$c]) && (!is_int($claims[$c]) || $claims[$c] > $now + self::LEEWAY)) {
                throw new AccessDenied('henüz geçerli değil');
            }
        }
        // a person signed in with their e-mail; service tokens (no e-mail) have no business here
        $email = $claims['email'] ?? null;
        if (!is_string($email) || filter_var($email, FILTER_VALIDATE_EMAIL) === false || strlen($email) > 190) {
            throw new AccessDenied('e-posta adresi yok');
        }
        return $claims;
    }

    /**
     * The certificates of a /cdn-cgi/access/certs answer by key id.
     * @param array<string,mixed> $answer
     * @return array<string,string>
     */
    public static function certs(array $answer): array
    {
        $out = [];
        foreach (is_array($answer['public_certs'] ?? null) ? $answer['public_certs'] : [] as $c) {
            if (is_array($c) && is_string($c['kid'] ?? null) && is_string($c['cert'] ?? null) && str_contains($c['cert'], 'BEGIN CERTIFICATE')) {
                $out[$c['kid']] = $c['cert'];
            }
        }
        return $out;
    }

    /**
     * The team's address as Cloudflare names it in a token, from what the owner typed:
     * "ekibim", "ekibim.cloudflareaccess.com" or the full https address. Null when it is none of these.
     */
    public static function issuer(string $team): ?string
    {
        $t = strtolower(trim($team));
        $t = preg_replace('#^https?://#', '', $t) ?? '';
        $t = rtrim($t, '/');
        if ($t !== '' && !str_contains($t, '.')) {
            $t .= '.cloudflareaccess.com';
        }
        return preg_match('/^[a-z0-9][a-z0-9-]{0,62}\.cloudflareaccess\.com$/', $t) ? "https://$t" : null;
    }

    private static function decode(string $part): string
    {
        if ($part === '' || !preg_match('/^[A-Za-z0-9_-]+$/', $part)) {
            return '';
        }
        $raw = base64_decode(strtr($part, '-_', '+/') . str_repeat('=', (4 - strlen($part) % 4) % 4), true);
        return $raw === false ? '' : $raw;
    }
}
