<?php

declare(strict_types=1);

namespace FinSent;

/**
 * Encryption of the secrets people hand the app (today: their Binance API key and secret).
 *
 * The key lives only in this copy's environment (FINSENT_VAULT_KEY, a long random text set in the host's dashboard),
 * never in the database: someone who reads the database, a backup of it or the always-on host's copy of it finds
 * ciphertext only. AES-256-GCM, a fresh 12-byte nonce each time, the 32-byte key derived from the text with HKDF.
 * Each value is bound to where it belongs (`$context`: the owner and the field), so a ciphertext copied into
 * another person's row, or into another field, does not decrypt.
 *
 * Stored form: "v1:" + base64(nonce . tag . ciphertext).
 */
final class Vault
{
    private const MIN_KEY = 32;

    /** Whether secrets can be kept here: the key is set and long enough. */
    public static function enabled(): bool
    {
        return strlen(trim((string) Config::get('FINSENT_VAULT_KEY', ''))) >= self::MIN_KEY;
    }

    private static function key(?string $raw = null): string
    {
        $raw = trim($raw ?? (string) Config::get('FINSENT_VAULT_KEY', ''));
        if (strlen($raw) < self::MIN_KEY) {
            throw new HttpError(503, 'Bu kurulumda gizli anahtar saklama kapalı: uygulamanın sahibi FINSENT_VAULT_KEY ayarını eklemeli.');
        }
        return hash_hkdf('sha256', $raw, 32, 'finsent-vault-v1');
    }

    public static function encrypt(string $plain, string $context, ?string $rawKey = null): string
    {
        $nonce = random_bytes(12);
        $tag = '';
        $ct = openssl_encrypt($plain, 'aes-256-gcm', self::key($rawKey), OPENSSL_RAW_DATA, $nonce, $tag, $context, 16);
        if ($ct === false) {
            throw new \RuntimeException('vault: encryption failed');
        }
        return 'v1:' . base64_encode($nonce . $tag . $ct);
    }

    /** The plain text, or null when the value is not ours, was changed, or belongs to another context. */
    public static function decrypt(string $stored, string $context, ?string $rawKey = null): ?string
    {
        if (!str_starts_with($stored, 'v1:')) {
            return null;
        }
        $bin = base64_decode(substr($stored, 3), true);
        if ($bin === false || strlen($bin) < 29) {
            return null;
        }
        $plain = openssl_decrypt(substr($bin, 28), 'aes-256-gcm', self::key($rawKey), OPENSSL_RAW_DATA, substr($bin, 0, 12), substr($bin, 12, 16), $context);
        return $plain === false ? null : $plain;
    }
}
