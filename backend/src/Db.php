<?php

declare(strict_types=1);

namespace FinSent;

use PDO;

final class Db
{
    private static ?PDO $pdo = null;

    /**
     * Whether a database error means the database cannot be reached or served the request for now, rather than a
     * statement that is wrong (pure; tested). Only these are answered "database unavailable" (503): calling a bad
     * value written into a JSON column a database outage sent everybody looking in the wrong place.
     * SQLSTATE class 08 (connection), and MySQL/TiDB codes: 1040 too many connections, 1045 access denied,
     * 1053 shutdown, 1205 lock wait timeout, 2002/2003/2005 cannot connect, 2006 gone away, 2013 lost connection,
     * 2026 TLS, 8027 and 9001-9007 TiDB's own "try again" (schema out of date, PD/TiKV/region unavailable).
     * Also those that pass when the same statement is sent again, since the host jobs retry only a 502/503/504:
     * 1213 deadlock, 1317 query interrupted, 3024 max execution time, TiDB 8022 transaction to retry and 8028 the
     * schema changed while it ran (a push altering a table).
     */
    public static function unreachable(\PDOException $e): bool
    {
        $state = is_string($e->getCode()) ? $e->getCode() : (string) ($e->errorInfo[0] ?? '');
        $code = (int) ($e->errorInfo[1] ?? (is_int($e->getCode()) ? $e->getCode() : 0));
        if ($code === 0 && preg_match('/SQLSTATE\[\w+\] \[(\d+)\]/', $e->getMessage(), $m)) {
            $code = (int) $m[1];                        // a failed connect: "SQLSTATE[HY000] [2002] Connection refused"
        }
        return str_starts_with($state, '08')
            || in_array($code, [1040, 1045, 1053, 1205, 1213, 1317, 2002, 2003, 2005, 2006, 2013, 2026, 3024, 8022, 8027, 8028], true)
            || ($code >= 9001 && $code <= 9007);
    }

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
