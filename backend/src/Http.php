<?php

declare(strict_types=1);

namespace FinSent;

final class Http
{
    public static function json(mixed $data, int $status = 200): void
    {
        self::text(self::encode($data), $status);
    }

    public static function encode(mixed $data): string
    {
        return (string) json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION);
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
        return $data;
    }

    public static function query(string $name, ?string $default = null): ?string
    {
        $v = $_GET[$name] ?? null;
        return (is_string($v) && $v !== '') ? $v : $default;
    }

    public static function intQuery(string $name, int $default, int $min, int $max): int
    {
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

    public static function symbol(string $value): string
    {
        $s = strtoupper(trim($value));
        if (!preg_match('/^[A-Z0-9]{1,12}$/', $s)) {
            throw new HttpError(400, 'invalid symbol');
        }
        return $s;
    }
}
