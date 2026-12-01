<?php

declare(strict_types=1);

namespace FinSent;

use PDO;

final class Db
{
    private static ?PDO $pdo = null;

    public static function pdo(): PDO
    {
        if (self::$pdo === null) {
            $dsn = sprintf(
                'mysql:host=%s;port=%s;dbname=%s;charset=utf8mb4',
                Config::get('MYSQL_HOST', 'localhost'),
                Config::get('MYSQL_PORT', '3306'),
                Config::get('MYSQL_DATABASE', 'finsent')
            );
            $options = [
                PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
                PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
                PDO::ATTR_EMULATE_PREPARES => false,
                PDO::ATTR_STRINGIFY_FETCHES => false,
            ];
            // A database across the internet (the always-on copy's): TLS, with the server's certificate checked.
            $ca = Config::get('MYSQL_SSL_CA');
            if ($ca !== null) {
                $options[PDO::MYSQL_ATTR_SSL_CA] = $ca;
                $options[PDO::MYSQL_ATTR_SSL_VERIFY_SERVER_CERT] = true;
            }
            // ... and one that keeps its own clock: NOW() and stored times are read in the app's zone (+03:00)
            $zone = Config::get('MYSQL_TIME_ZONE');
            if ($zone !== null && preg_match('/^[+-]\d\d:\d\d$/', $zone)) {
                $options[PDO::MYSQL_ATTR_INIT_COMMAND] = "SET time_zone = '$zone'";
            }
            self::$pdo = new PDO($dsn, Config::get('MYSQL_USER', 'finsent'), Config::get('MYSQL_PASSWORD', 'finsent'), $options);
        }
        return self::$pdo;
    }

    /** @return list<array<string,mixed>> */
    public static function all(string $sql, array $params = []): array
    {
        $stmt = self::pdo()->prepare($sql);
        $stmt->execute($params);
        return $stmt->fetchAll();
    }

    /** @return array<string,mixed>|null */
    public static function one(string $sql, array $params = []): ?array
    {
        $stmt = self::pdo()->prepare($sql);
        $stmt->execute($params);
        $row = $stmt->fetch();
        return $row === false ? null : $row;
    }

    public static function exec(string $sql, array $params = []): int
    {
        $stmt = self::pdo()->prepare($sql);
        $stmt->execute($params);
        return $stmt->rowCount();
    }
}
