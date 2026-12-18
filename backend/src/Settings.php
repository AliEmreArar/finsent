<?php

declare(strict_types=1);

namespace FinSent;

/** A few values the app keeps for itself between requests (the invite code, the address it is published at). */
final class Settings
{
    private static function ensureTable(): void
    {
        Schema::once('settings', __FILE__, fn() => Db::exec("CREATE TABLE IF NOT EXISTS app_settings (
            k          VARCHAR(64) NOT NULL PRIMARY KEY,
            v          TEXT        NOT NULL,
            updated_at TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB"));
    }

    public static function get(string $key): ?string
    {
        self::ensureTable();
        $row = Db::one('SELECT v FROM app_settings WHERE k = ?', [$key]);
        return $row ? (string) $row['v'] : null;
    }

    public static function set(string $key, string $value): void
    {
        self::ensureTable();
        Db::exec('INSERT INTO app_settings (k, v) VALUES (?, ?) ON DUPLICATE KEY UPDATE v = VALUES(v)', [$key, $value]);
    }
}
