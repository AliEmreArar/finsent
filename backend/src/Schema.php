<?php

declare(strict_types=1);

namespace FinSent;

/**
 * Making tables and columns where they are missing, once per server rather than once per request.
 *
 * Under Apache (Render runs php:8.3-apache) PHP forgets its static variables after every request, so a static
 * "done" flag saves nothing between requests: GET /api/me paid three CREATE TABLE IF NOT EXISTS round trips to
 * the cloud database each time, every alert poll a SHOW COLUMNS, every portfolio page five. A marker file in this
 * server's temporary folder says the work was done, named after the database and the version of the file that
 * holds the statements (TradeBots and SignIn did this first): a new container or a change to that file runs them
 * again, once. The marker is written only after the work succeeded, so a failure is tried again next request.
 */
final class Schema
{
    /** @var array<string,true> */
    private static array $done = [];

    /** Runs `$fn` unless this server already ran it for this database and this version of `$file`. */
    public static function once(string $name, string $file, callable $fn): void
    {
        if (isset(self::$done[$name])) {
            return;
        }
        $mark = self::mark($name, $file);
        if (!is_file($mark)) {
            $fn();
            @touch($mark);
        }
        self::$done[$name] = true;
    }

    /** The marker file of one piece of schema work (its name is safe for any `$name`). */
    public static function mark(string $name, string $file): string
    {
        $db = Config::get('MYSQL_HOST', '') . '|' . Config::get('MYSQL_PORT', '') . '|' . Config::get('MYSQL_DATABASE', '');
        return sys_get_temp_dir() . '/finsent_schema_' . preg_replace('/[^a-z0-9_]/', '_', strtolower($name)) . '_'
            . substr(md5($db . '|' . @filemtime($file) . '|' . @filesize($file)), 0, 16);
    }

    /** Forgets what this request ran (tests). */
    public static function reset(): void
    {
        self::$done = [];
    }
}
