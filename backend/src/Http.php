<?php

declare(strict_types=1);

namespace FinSent;

final class Http
{
    /**
     * The names of the query parameters a handler asked for in this request (query, intQuery, dateQuery). A kept answer
     * (FinSent\Cache) is stored only when every parameter of the request is among them: one the handler never read
     * cannot have changed the answer, and a stream of made-up ones (?x=1, ?x=2, ...) must not fill the table.
     * @var array<string,true>
     */
    public static array $read = [];

    public static function json(mixed $data, int $status = 200): void
    {
        self::text(self::encode($data), $status);
    }

    /**
     * An answer as JSON. Text cut in the middle of a character is mended (U+FFFD); a value JSON cannot hold (INF, NaN)
     * throws, so the request ends as a logged 500 instead of an empty 200, and Cache never keeps an empty answer.
     */
    public static function encode(mixed $data): string
    {
        return json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION
            | JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR);
    }

    /** Sends JSON text that is already encoded. */
    public static function text(string $json, int $status = 200): void
    {
        http_response_code($status);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        echo $json;
    }

    /**
     * Sends a kept answer (FinSent\Cache keeps them as gzip-compressed JSON): as it is to a browser
     * that reads gzip, which every browser does, and unpacked to anything else. Nothing is encoded
     * or compressed again on the way, which matters on a tenth of a processor core.
     */
    public static function kept(string $gz): void
    {
        http_response_code(200);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        header('Vary: Accept-Encoding');
        if (preg_match('/\bgzip\b/i', (string) ($_SERVER['HTTP_ACCEPT_ENCODING'] ?? ''))) {
            header('Content-Encoding: gzip');
            header('Content-Length: ' . strlen($gz));
            echo $gz;
            return;
        }
        echo (string) gzdecode($gz);
    }

    /** @return array<string,mixed> */
    public static function body(): array
    {
        $raw = file_get_contents('php://input') ?: '';
        $data = json_decode($raw, true);
        if (!is_array($data)) {
            throw new HttpError(400, 'request body must be a JSON object');
        }
        // JSON reads 1e400 as INF, a number no answer or JSON column can hold again
        $finite = true;
        array_walk_recursive($data, function ($v) use (&$finite): void {
            $finite = $finite && (!is_float($v) || is_finite($v));
        });
        if (!$finite) {
            throw new HttpError(400, 'numbers in the request must be finite');
        }
        return $data;
    }

    public static function query(string $name, ?string $default = null): ?string
    {
        self::$read[$name] = true;
        $v = $_GET[$name] ?? null;
        return (is_string($v) && $v !== '') ? $v : $default;
    }

    public static function intQuery(string $name, int $default, int $min, int $max): int
    {
        self::$read[$name] = true;
        $v = filter_var($_GET[$name] ?? null, FILTER_VALIDATE_INT);
        return $v === false || $v === null ? $default : max($min, min($max, $v));
    }

    public static function dateQuery(string $name): ?string
    {
        $v = self::query($name);
        if ($v === null) {
            return null;
        }
        $d = \DateTimeImmutable::createFromFormat('!Y-m-d', $v);
        if ($d === false || $d->format('Y-m-d') !== $v) {
            throw new HttpError(400, "$name must be YYYY-MM-DD");
        }
        return $v;
    }

    /**
     * A text field of a JSON body: a string as it is, a number as its digits, $default when the field is missing or
     * null; anything else (a list, an object, true) is a 400. A plain (string) cast would turn a list into the word
     * "Array", which passes a length check and, upper-cased, the symbol pattern.
     * @param array<string,mixed> $body
     */
    public static function str(array $body, string $key, string $default = '', ?int $max = null): string
    {
        $v = $body[$key] ?? null;
        if ($v === null) {
            return $default;
        }
        if (is_int($v) || is_float($v)) {
            $v = (string) $v;
        }
        if (!is_string($v)) {
            throw new HttpError(400, "$key must be a string");
        }
        if ($max !== null && mb_strlen($v) > $max) {
            throw new HttpError(400, "$key too long (max $max)");
        }
        return $v;
    }

    /** A number given as a number or numeric text, when it is finite; null otherwise ('1e400' is INF: no number to keep). */
    public static function finite(mixed $v): ?float
    {
        if (!is_numeric($v)) {
            return null;
        }
        $f = (float) $v;
        return is_finite($f) ? $f : null;
    }

    public static function symbol(string $value): string
    {
        $s = strtoupper(trim($value));
        if (!preg_match('/^[A-Z0-9]{1,12}$/', $s)) {
            throw new HttpError(400, 'invalid symbol');
        }
        return $s;
    }
}
