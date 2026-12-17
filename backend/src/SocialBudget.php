<?php

declare(strict_types=1);

namespace FinSent;

/**
 * What a day's X searches may cost.
 *
 * The API bills every post a search fetches, and a search can be started from two places: the
 * always-on host's scheduled looks (pipeline/finsent/host_social.py) and the stock page's "Şimdi
 * ara". Both add what the API reported to `social_spend` (day, who, kind), and both check the day's
 * sum against FINSENT_SOCIAL_DAILY_USD (default 3) before a paid search: it is made only when
 * what was spent plus the search's reserve stays under the ceiling. The page's searches may use
 * half of the day's ceiling at most, so a busy day of visitors cannot leave the evening's list
 * and reads without money; the owner's own searches are bound by the whole ceiling only.
 *
 * The table is in backend/sql/schema.sql; a database older than it gets it here on the first
 * search that is paid for (never on a read).
 */
final class SocialBudget
{
    /** Set aside for one read before it is made: its prompt names 5 searches of 10 posts at $0.005 a post. */
    public const READ_RESERVE = 0.25;
    /** The share of the day's ceiling the page's own searches may use. */
    public const WEB_SHARE = 0.5;

    public static function cap(): float
    {
        $v = Config::get('FINSENT_SOCIAL_DAILY_USD');
        return $v !== null && is_numeric($v) ? max(0.0, (float) $v) : 3.0;
    }

    /**
     * Why one more search from the page may not be made, or null (pure; tested).
     * $total: the day's spending by everyone; $web: the page's part of it; $guest: bound by the page's share too.
     */
    public static function refusal(float $total, float $web, float $cap, bool $guest = true, float $reserve = self::READ_RESERVE): ?string
    {
        if ($cap <= 0.0) {
            return 'X araması bugün kapalı.';
        }
        if ($total + $reserve > $cap + 1e-9) {
            return 'Bugünkü X araması bütçesi doldu. Yarın yeniden dene; kayıtlı özet varsa aşağıda duruyor.';
        }
        if ($guest && $web + $reserve > $cap * self::WEB_SHARE + 1e-9) {
            return 'Sayfadan yapılan X aramalarının bugünkü payı doldu. Akşamki tarama listeyi ve öne çıkan hisseleri yeniler; yarın yeniden dene.';
        }
        return null;
    }

    /** The day's spending so far: everyone's, and the page's own. @return array{total: float, web: float} */
    public static function spent(string $day): array
    {
        try {
            $rows = Db::all('SELECT who, SUM(usd) AS usd FROM social_spend WHERE day = ? GROUP BY who', [$day]);
        } catch (\PDOException $e) {
            if (!self::missingTable($e)) {
                throw $e;
            }
            $rows = [];                                // a database older than the table: nothing was spent through it yet
        }
        $by = array_column($rows, 'usd', 'who');
        return ['total' => round((float) array_sum($by), 4), 'web' => round((float) ($by['web'] ?? 0), 4)];
    }

    /**
     * Sets READ_RESERVE aside in the day's ledger for one search of the page before it is made, or refuses it (429).
     *
     * The search takes several seconds and its cost was written only after it, so searches started meanwhile did
     * not see each other and could all pass the ceiling. Now the reserve is written first and the day's sum is
     * judged with it in (refusal() of the sum before it); over a limit, it is taken back. settle() replaces the
     * reserve with what the API reports. Returns the day the reserve was written on, for settle().
     */
    public static function reserve(): string
    {
        $day = Usage::today();
        self::add($day, self::READ_RESERVE);
        $s = self::spent($day);
        $why = self::refusal($s['total'] - self::READ_RESERVE, $s['web'] - self::READ_RESERVE, self::cap(), !Auth::isOwner());
        if ($why !== null) {
            self::settle($day, 0.0, false);
            throw new HttpError(429, $why);
        }
        return $day;
    }

    /**
     * Puts what one reserved search really cost in place of its reserve; `$made` false: no search was made, so it
     * is not counted as one either. An unknown cost (null) keeps the reserve: the API may have billed it.
     */
    public static function settle(string $day, ?float $usd, bool $made = true): void
    {
        $cost = $usd === null ? self::READ_RESERVE : max(0.0, $usd);
        Db::exec("UPDATE social_spend SET usd = GREATEST(usd - ? + ?, 0), calls = GREATEST(calls - ?, 0)
                   WHERE day = ? AND who = 'web' AND kind = 'read'", [self::READ_RESERVE, $cost, $made ? 0 : 1, $day]);
    }

    /** One search of the page and its cost into the day's ledger (the table is made on a database older than it). */
    private static function add(string $day, float $usd): void
    {
        $sql = "INSERT INTO social_spend (day, who, kind, calls, usd) VALUES (?, 'web', 'read', 1, ?)
                ON DUPLICATE KEY UPDATE calls = calls + 1, usd = usd + VALUES(usd)";
        $args = [$day, $usd];
        try {
            Db::exec($sql, $args);
        } catch (\PDOException $e) {
            if (!self::missingTable($e)) {
                throw $e;
            }
            Db::exec('CREATE TABLE IF NOT EXISTS social_spend (
                day    DATE        NOT NULL,
                who    VARCHAR(8)  NOT NULL,
                kind   VARCHAR(16) NOT NULL,
                calls  INT         NOT NULL DEFAULT 0,
                usd    DOUBLE      NOT NULL DEFAULT 0,
                PRIMARY KEY (day, who, kind)
            ) ENGINE=InnoDB');                         // the same statement as backend/sql/schema.sql and host_social.py
            Db::exec($sql, $args);
        }
    }

    /** MySQL's "table doesn't exist" (1146, SQLSTATE 42S02). */
    public static function missingTable(\PDOException $e): bool
    {
        return $e->getCode() === '42S02' || (int) ($e->errorInfo[1] ?? 0) === 1146;
    }
}
