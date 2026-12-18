<?php

declare(strict_types=1);

namespace FinSent;

/**
 * What sharing costs and who came by.
 *
 * Every assistant message, strategy generation, text analysis and live X search is a paid call on
 * the owner's API key. Each one is counted per person and day; a guest has a daily allowance
 * (FINSENT_GUEST_LLM_PER_DAY, default 30) and all guests together a ceiling
 * (FINSENT_GUEST_LLM_TOTAL_PER_DAY, default 200). The owner is counted too, without a limit.
 */
final class Usage
{
    /** The two tables, made where missing: once per server and version of this file (Schema::once), not per request. */
    public static function ensureTables(): void
    {
        Schema::once('usage', __FILE__, function (): void {
            self::createTables();
        });
    }

    private static function createTables(): void
    {
        Db::exec("CREATE TABLE IF NOT EXISTS llm_usage (
            owner VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
            day   DATE        NOT NULL,
            kind  VARCHAR(24) NOT NULL,
            calls INT         NOT NULL DEFAULT 0,
            PRIMARY KEY (owner, day, kind)
        ) ENGINE=InnoDB");
        Db::exec("CREATE TABLE IF NOT EXISTS app_users (
            email      VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
            first_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB");
    }

    /** The day a count belongs to: Istanbul's calendar, whatever the server's clock is set to. */
    public static function today(): string
    {
        return (new \DateTimeImmutable('now', new \DateTimeZone('Europe/Istanbul')))->format('Y-m-d');
    }

    /** @return array{per_guest: int, all_guests: int} */
    public static function limits(): array
    {
        $n = fn(string $name, int $default): int => max(0, (int) (Config::get($name) ?? $default));
        return ['per_guest' => $n('FINSENT_GUEST_LLM_PER_DAY', 30), 'all_guests' => $n('FINSENT_GUEST_LLM_TOTAL_PER_DAY', 200)];
    }

    /**
     * Whether a guest with these counts may make one more call, and if not, why (pure; tested).
     * @return string|null null = go ahead
     */
    public static function refusal(int $usedByGuest, int $usedByAllGuests, int $perGuest, int $allGuests): ?string
    {
        if ($perGuest <= 0) {
            return 'Yapay zekâ özellikleri misafirlere kapalı.';
        }
        if ($usedByGuest >= $perGuest) {
            return "Bugünkü yapay zekâ hakkın doldu ($usedByGuest/$perGuest). Gece yarısı sıfırlanır.";
        }
        if ($usedByAllGuests >= $allGuests) {
            return 'Bugün misafirlerin ortak yapay zekâ kotası doldu. Yarın yeniden dene.';
        }
        return null;
    }

    private static function used(string $owner, string $day): int
    {
        return (int) (Db::one('SELECT COALESCE(SUM(calls), 0) AS n FROM llm_usage WHERE owner = ? AND day = ?', [$owner, $day])['n'] ?? 0);
    }

    private static function usedByGuests(string $day): int
    {
        return (int) (Db::one("SELECT COALESCE(SUM(calls), 0) AS n FROM llm_usage WHERE owner <> '' AND day = ?", [$day])['n'] ?? 0);
    }

    /** Why this visitor may not make a paid call now, or null. Counts nothing. */
    public static function blocked(): ?string
    {
        if (Auth::isOwner()) {
            return null;
        }
        self::ensureTables();
        $l = self::limits();
        $day = self::today();
        return self::refusal(self::used(Auth::owner(), $day), self::usedByGuests($day), $l['per_guest'], $l['all_guests']);
    }

    /**
     * Counts one paid call for this visitor, or refuses it (429) when their allowance is used up.
     *
     * A guest's call is counted first and judged after: reading the count and then adding to it let several requests
     * sent at once all read the same count and all pass. Now each request sees the others' calls; when the count
     * with this call in it is over a limit (refusal() of the count before it), the call is taken back and refused.
     * Two requests racing for the last call may then both be refused, never both let through.
     */
    public static function charge(string $kind): void
    {
        $why = self::blocked();                 // the plain case, without writing anything
        if ($why !== null) {
            throw new HttpError(429, $why);
        }
        self::ensureTables();
        self::count([Auth::owner(), self::today(), mb_substr($kind, 0, 24)], Auth::isOwner());
    }

    /**
     * Adds the call to the count, then takes it back and refuses (429) when a guest's count with it is over a limit.
     * @param array{0:string,1:string,2:string} $key owner, day, kind
     */
    private static function count(array $key, bool $owner): void
    {
        Db::exec('INSERT INTO llm_usage (owner, day, kind, calls) VALUES (?, ?, ?, 1) ON DUPLICATE KEY UPDATE calls = calls + 1', $key);
        if ($owner) {
            return;
        }
        $l = self::limits();
        $why = self::refusal(self::used($key[0], $key[1]) - 1, self::usedByGuests($key[1]) - 1, $l['per_guest'], $l['all_guests']);
        if ($why !== null) {
            Db::exec('UPDATE llm_usage SET calls = GREATEST(calls - 1, 0) WHERE owner = ? AND day = ? AND kind = ?', $key);
            throw new HttpError(429, $why);
        }
    }

    /** Like charge(), for features that have a free fallback: false means "use the fallback". */
    public static function allow(string $kind): bool
    {
        try {
            self::charge($kind);
            return true;
        } catch (HttpError $e) {
            if ($e->status === 429) {
                return false;
            }
            throw $e;
        }
    }

    /** Today's count for the visitor: {used, limit} (limit null for the owner). @return array<string,mixed> */
    public static function status(): array
    {
        self::ensureTables();
        $used = self::used(Auth::owner(), self::today());
        return ['used' => $used, 'limit' => Auth::isOwner() ? null : self::limits()['per_guest']];
    }

    /** Notes that this address came by (the shared copy only; at home nobody signs in). */
    public static function seen(string $email): void
    {
        if ($email === '') {
            return;
        }
        self::ensureTables();
        Db::exec('INSERT INTO app_users (email) VALUES (?) ON DUPLICATE KEY UPDATE last_seen = CURRENT_TIMESTAMP', [$email]);
    }
}
