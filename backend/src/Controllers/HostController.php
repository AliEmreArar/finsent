<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;

/**
 * Is the data current? The always-on host looks once an hour (pipeline/finsent/host_watch.py) and
 * leaves what it found in app_settings.host_status: every data set with its newest day and a state
 * (ok, waiting, late), every job with its last run. This only serves that row, and says how old it
 * is by the database's own clock: a host that stopped writing it is the first thing to tell.
 *
 * Never kept: the row changes every hour without the data version changing, and the owner gets
 * more of it than a guest (the jobs and the machine's name are the owner's).
 */
final class HostController
{
    public const KEY = 'host_status';
    public const STALE_MINUTES = 180;
    private const STATES = ['ok', 'waiting', 'late'];

    /** GET /api/host-status @return array<string,mixed> */
    public static function status(): array
    {
        try {
            $row = Db::one('SELECT v, updated_at, TIMESTAMPDIFF(MINUTE, updated_at, NOW()) AS age FROM app_settings WHERE k = ?', [self::KEY]);
        } catch (\PDOException $e) {
            if (!LiveController::missingTable($e)) {
                throw $e;
            }
            $row = null;                        // a database from before the app kept settings: nothing was ever reported
        }
        $st = $row ? json_decode((string) $row['v'], true) : null;
        return self::shape(is_array($st) ? $st : null, $row ? (string) $row['updated_at'] : null, $row ? (int) $row['age'] : null, Auth::isOwner());
    }

    /**
     * What the page gets of the host's report (pure). Only fields this code knows, as short text:
     * whatever else the row holds stays in the database. A guest gets the data sets alone.
     * @param array<string,mixed>|null $st
     * @return array<string,mixed>
     */
    public static function shape(?array $st, ?string $checkedAt, ?int $ageMin, bool $owner): array
    {
        $text = fn(mixed $v, int $max = 120): ?string => is_scalar($v) && (string) $v !== '' ? mb_substr((string) $v, 0, $max) : null;
        $out = ['available' => $st !== null, 'checked_at' => $checkedAt, 'age_min' => $ageMin,
                'stale' => $st === null || $ageMin === null || $ageMin >= self::STALE_MINUTES, 'stale_after_min' => self::STALE_MINUTES,
                'counts' => ['ok' => 0, 'waiting' => 0, 'late' => 0], 'sets' => []];
        foreach (is_array($st['sets'] ?? null) ? $st['sets'] : [] as $s) {
            $state = is_array($s) ? ($s['state'] ?? null) : null;
            if (!in_array($state, self::STATES, true) || $text($s['name'] ?? null) === null) {
                continue;
            }
            $out['counts'][$state]++;
            $set = ['key' => $text($s['key'] ?? null, 32), 'group' => $text($s['group'] ?? null, 40), 'name' => $text($s['name']),
                    'newest' => $text($s['newest'] ?? null, 16), 'state' => $state, 'when' => $text($s['when'] ?? null), 'note' => $text($s['note'] ?? null)];
            if ($owner) {
                $set['job'] = $text($s['job'] ?? null, 32);
            }
            $out['sets'][] = $set;
        }
        if (!$owner || $st === null) {
            return $out;
        }
        $out['host'] = $text($st['host'] ?? null, 64);
        $out['target'] = $text($st['target'] ?? null, 16);
        $w = is_array($st['writer'] ?? null) ? $st['writer'] : [];
        $out['writer'] = $w ? ['host' => $text($w['host'] ?? null, 64), 'since' => $text($w['since'] ?? null, 16), 'seen' => $text($w['seen'] ?? null, 16)] : null;
        $out['jobs'] = [];
        foreach (is_array($st['jobs'] ?? null) ? $st['jobs'] : [] as $j) {
            if (!is_array($j) || $text($j['job'] ?? null) === null) {
                continue;
            }
            $out['jobs'][] = ['job' => $text($j['job'], 32), 'start' => $text($j['start'] ?? null, 16), 'result' => $text($j['result'] ?? null, 16),
                              'seconds' => isset($j['seconds']) && is_numeric($j['seconds']) ? (int) $j['seconds'] : null, 'note' => $text($j['note'] ?? null, 160)];
        }
        return $out;
    }
}
