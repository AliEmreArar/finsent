<?php

declare(strict_types=1);

namespace FinSent;

/**
 * The key of a job the always-on host asks this copy to do for it (today one: trading the
 * portfolios that follow the model basket, POST /api/jobs/basket-follow).
 *
 * The host cannot sign in, and this copy holds no secret of the host's. What the host can do is
 * write to the database, which only the owner's machines can: a moment before it asks, it writes
 * app_settings.job_token = {"hash": SHA-256 of a random token, "purpose": what the token is for,
 * "until": when it ends, at most ten minutes ahead, by the database's clock} and sends the token in
 * the X-FinSent-Job header. The token works once: its row is removed before the work starts, so a
 * copy of the request that arrives later, or at the same moment, finds nothing.
 *
 * A request without the right token gets 403 and no word of why. Such requests are counted like
 * wrong invite codes at the sign-in door (per address and for everyone together, by the hour), in
 * a file of this machine's temp folder: a stream of them costs the database one small read each
 * until the count is reached, and nothing after.
 */
final class JobToken
{
    public const KEY = 'job_token';
    public const MAX_SECONDS = 600;

    /**
     * Where a purpose's token is kept: each job its own row, so two jobs of the host that run at the same moment do
     * not replace each other's token ("basket-follow" keeps the row it always had).
     */
    public static function keyFor(string $purpose): string
    {
        return $purpose === 'basket-follow' ? self::KEY : self::KEY . ':' . $purpose;
    }
    private const CLOCK_SLACK = 60;                 // the host stamps the end by the database's clock; this is for the rounding on the way
    private const MAX_WRONG_PER_HOUR = 10;          // from one address; then that address waits
    private const MAX_WRONG_ALL = 300;              // from everywhere; then the door is closed for the hour

    /**
     * Whether `$token` is the one the database holds for `$purpose` at `$now` (the database's clock,
     * epoch seconds). Pure; the comparison of the hashes takes the same time whatever they hold.
     */
    public static function matches(?string $stored, string $token, string $purpose, int $now): bool
    {
        $s = $stored === null ? null : json_decode($stored, true);
        $hash = is_array($s) && is_string($s['hash'] ?? null) ? $s['hash'] : '';
        $same = hash_equals(str_pad($hash, 64, '0'), hash('sha256', $token));
        if (!$same || !preg_match('/^[a-f0-9]{64}$/', $token) || !preg_match('/^[a-f0-9]{64}$/', $hash)) {
            return false;
        }
        $until = $s['until'] ?? null;
        return ($s['purpose'] ?? null) === $purpose && is_int($until) && $until >= $now && $until <= $now + self::MAX_SECONDS + self::CLOCK_SLACK;
    }

    /**
     * The refused requests of the running hour with one more from `$ip` (pure).
     * @param array<string,mixed> $seen {hour, all, ips: {address: count}}
     * @return array{hour: int, all: int, ips: array<string,int>}
     */
    public static function tally(array $seen, int $hour, string $ip): array
    {
        $same = (int) ($seen['hour'] ?? -1) === $hour;
        $ips = $same && is_array($seen['ips'] ?? null) ? $seen['ips'] : [];
        $ips[$ip] = (int) ($ips[$ip] ?? 0) + 1;
        if (count($ips) > 2000) {                   // the file stays small: past this only the count for everyone matters
            $ips = [$ip => $ips[$ip]];
        }
        return ['hour' => $hour, 'all' => ($same ? (int) ($seen['all'] ?? 0) : 0) + 1, 'ips' => $ips];
    }

    /** Whether `$ip`, or everyone together, has been refused too often in this hour (pure). @param array<string,mixed> $seen */
    public static function tooMany(array $seen, int $hour, string $ip): bool
    {
        if ((int) ($seen['hour'] ?? -1) !== $hour) {
            return false;
        }
        return (int) ($seen['ips'][$ip] ?? 0) >= self::MAX_WRONG_PER_HOUR || (int) ($seen['all'] ?? 0) >= self::MAX_WRONG_ALL;
    }

    /**
     * Lets the request through when it carries the token the database holds for `$purpose`, and
     * removes that token; refuses it otherwise (403, or 429 once there were too many).
     */
    public static function redeem(string $purpose, string $token, string $ip): void
    {
        $hour = intdiv(time(), 3600);
        if (self::tooMany(self::seen(), $hour, $ip)) {
            throw new HttpError(429, 'too many refused requests');
        }
        $key = self::keyFor($purpose);
        try {
            $row = Db::one('SELECT v, UNIX_TIMESTAMP() AS now FROM app_settings WHERE k = ?', [$key]);
        } catch (\PDOException $e) {
            error_log('[finsent] job token: ' . $e->getMessage());
            $row = null;
        }
        // burnt before the work starts: of two requests with the same token only one removes the row
        if (!$row || !self::matches((string) $row['v'], $token, $purpose, (int) $row['now'])
            || Db::exec('DELETE FROM app_settings WHERE k = ? AND v = ?', [$key, (string) $row['v']]) !== 1) {
            self::count($hour, $ip);
            throw new HttpError(403, 'forbidden');
        }
    }

    private static function file(): string
    {
        return sys_get_temp_dir() . '/finsent_job_refused.json';
    }

    /** @return array<string,mixed> */
    private static function seen(): array
    {
        $seen = json_decode((string) @file_get_contents(self::file()), true);
        return is_array($seen) ? $seen : [];
    }

    /** One more refused request, counted under a lock: several requests may be refused at once. */
    private static function count(int $hour, string $ip): void
    {
        $f = @fopen(self::file(), 'c+');
        if ($f === false) {
            return;
        }
        try {
            if (flock($f, LOCK_EX)) {
                $seen = json_decode((string) stream_get_contents($f), true);
                ftruncate($f, 0);
                rewind($f);
                fwrite($f, (string) json_encode(self::tally(is_array($seen) ? $seen : [], $hour, $ip)));
                fflush($f);
                flock($f, LOCK_UN);
            }
        } finally {
            fclose($f);
        }
    }
}
