<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * Price / indicator alerts. Created from the stock page ("Alarm kur") or by the agent; evaluated by
 * POST /api/alerts/check, which the dashboard calls every minute while it is open
 * (prices: Yahoo delayed quote, cached 60 s; RSI: latest daily value).
 * With no page open, the always-on host compares them with the live prices after each live job
 * (pipeline/finsent/alerts.py, FINSENT_HOST_ALERTS=1) and only adds a row to `alert_events` for each
 * one that fired; the next check settles those into their alerts and tells them like the ones it fires itself.
 * An alert belongs to whoever set it: each person sees and is told about their own.
 */
final class AlertController
{
    public const KINDS = ['price_above', 'price_below', 'rsi_above', 'rsi_below', 'change_above', 'change_below'];
    private const MAX_ACTIVE = 100;
    /** The most each family of alert can carry: a price, an RSI level (it never passes 100), a day's move in percent. */
    private const MAX_LEVEL = ['price' => 1e9, 'rsi' => 100.0, 'change' => 1000.0];

    /** @return array<string,mixed> */
    public static function create(string $symbol, string $kind, float $value, ?string $note = null): array
    {
        Auth::ownerColumn('alerts');
        $symbol = Http::symbol($symbol);
        if (!in_array($kind, self::KINDS, true)) {
            throw new HttpError(400, 'kind: ' . implode('|', self::KINDS));
        }
        $value = self::level($kind, $value);
        if ($value === null) {
            throw new HttpError(400, 'Alarm değeri sıfırdan büyük bir sayı olmalı (RSI için en çok 100).');
        }
        if (!Db::one('SELECT 1 FROM market_daily WHERE symbol = ? LIMIT 1', [$symbol])) {
            throw new HttpError(404, "$symbol bulunamadı");
        }
        if ((int) Db::one('SELECT COUNT(*) AS n FROM alerts WHERE owner = ? AND active = 1', [Auth::owner()])['n'] >= self::MAX_ACTIVE) {
            throw new HttpError(400, 'En çok ' . self::MAX_ACTIVE . ' bekleyen alarm kurulabilir; önce birkaçını silin.');
        }
        Db::exec('INSERT INTO alerts (owner, symbol, kind, value, note) VALUES (?, ?, ?, ?, ?)',
            [Auth::owner(), $symbol, $kind, $value, $note ? mb_substr($note, 0, 250) : null]);
        $id = (int) Db::pdo()->lastInsertId();
        return ['id' => $id, 'symbol' => $symbol, 'kind' => $kind, 'value' => $value, 'note' => $note, 'text' => self::describe($symbol, $kind, $value)];
    }

    /**
     * The level an alert is stored with, or null when it cannot be one (pure). A price, an RSI level and the size of a
     * daily move are all above zero; "a fall of 5%" arrives as 5 and as -5 and means the size, so the sign is dropped
     * there. Each family has a ceiling too (MAX_LEVEL), so a slip of the model's cannot store a 300-digit level.
     * The form, the assistant's single alert and its plan card all pass through here.
     */
    public static function level(string $kind, float $value): ?float
    {
        if (!is_finite($value)) {
            return null;
        }
        $value = str_starts_with($kind, 'change') ? abs($value) : $value;
        return $value > 0 && $value <= (self::MAX_LEVEL[explode('_', $kind)[0]] ?? 1e9) ? $value : null;
    }

    public static function describe(string $symbol, string $kind, float $value): string
    {
        $value = str_starts_with($kind, 'change') ? abs($value) : $value;      // rows stored with a sign before level() existed
        $v = rtrim(rtrim(number_format($value, 2, ',', '.'), '0'), ',');
        return match ($kind) {
            'price_above' => "$symbol fiyatı $v üzerine çıkarsa",
            'price_below' => "$symbol fiyatı $v altına inerse",
            'rsi_above' => "$symbol RSI $v üzerine çıkarsa",
            'rsi_below' => "$symbol RSI $v altına inerse",
            'change_above' => "$symbol gün içinde %$v üzeri yükselirse",
            'change_below' => "$symbol gün içinde %$v üzeri düşerse",
        };
    }

    /** @return array<string,mixed> */
    public static function list(): array
    {
        Auth::ownerColumn('alerts');
        $rows = Db::all('SELECT id, symbol, kind, value, note, active, created_at, triggered_at, triggered_value, seen
                           FROM alerts WHERE owner = ? AND (active = 1 OR triggered_at > DATE_SUB(NOW(), INTERVAL 7 DAY))
                          ORDER BY active DESC, created_at DESC LIMIT 100', [Auth::owner()]);
        foreach ($rows as &$r) {
            $r['text'] = self::describe($r['symbol'], $r['kind'], (float) $r['value']);
        }
        return ['alerts' => $rows, 'unseen' => count(array_filter($rows, fn($r) => $r['triggered_at'] && !$r['seen']))];
    }

    /** @return array<string,mixed> */
    public static function createFromBody(): array
    {
        $b = Http::body();
        // whatever arrives in the body: a value that is not a number is 0 (refused below), a note that is not text is no note
        return self::create(is_string($b['symbol'] ?? null) ? $b['symbol'] : '', is_string($b['kind'] ?? null) ? $b['kind'] : '',
            is_numeric($b['value'] ?? null) ? (float) $b['value'] : 0.0, is_string($b['note'] ?? null) ? $b['note'] : null);
    }

    /** @return array<string,mixed> */
    public static function delete(string $id): array
    {
        Auth::ownerColumn('alerts');
        Db::exec('DELETE FROM alerts WHERE id = ? AND owner = ?', [(int) $id, Auth::owner()]);
        return ['deleted' => (int) $id];
    }

    /** @return array<string,mixed> */
    public static function markSeen(): array
    {
        Auth::ownerColumn('alerts');
        Db::exec('UPDATE alerts SET seen = 1 WHERE owner = ? AND triggered_at IS NOT NULL', [Auth::owner()]);
        return ['ok' => true];
    }

    /**
     * The alerts the host found fired while no page of the visitor was open (alert_events): each is closed now with the
     * time and the value the host saw, and returned to be told like one that fires now. The `active = 1` guard settles
     * each once, also against a check running at the same moment in another tab. @return list<array<string,mixed>>
     */
    private static function settleHostEvents(): array
    {
        $owner = Auth::owner();
        try {
            $rows = Db::all('SELECT a.id, a.symbol, a.kind, a.value, a.note, e.value AS fired_value, e.fired_at
                               FROM alert_events e JOIN alerts a ON a.id = e.alert_id
                              WHERE e.owner = ? AND a.owner = ? AND a.active = 1', [$owner, $owner]);
        } catch (\PDOException $e) {
            if (LiveController::missingTable($e)) {
                return [];                              // the host has not checked alerts on this database yet
            }
            throw $e;
        }
        $fired = [];
        foreach ($rows as $r) {
            $n = Db::exec('UPDATE alerts SET active = 0, triggered_at = ?, triggered_value = ? WHERE id = ? AND owner = ? AND active = 1',
                [$r['fired_at'], (float) $r['fired_value'], $r['id'], $owner]);
            if ($n) {
                $v = (float) $r['value'];
                $fired[] = ['id' => (int) $r['id'], 'symbol' => $r['symbol'], 'kind' => $r['kind'], 'value' => $v, 'current' => round((float) $r['fired_value'], 2),
                            'note' => $r['note'], 'text' => self::describe($r['symbol'], $r['kind'], $v), 'at' => (string) $r['fired_at']];
            }
        }
        return $fired;
    }

    /** Evaluate the visitor's active alerts; returns the ones that fired now (and the ones the host saw fire meanwhile). @return array<string,mixed> */
    public static function check(): array
    {
        Auth::ownerColumn('alerts');
        $fired = self::settleHostEvents();
        $active = Db::all('SELECT * FROM alerts WHERE active = 1 AND owner = ?', [Auth::owner()]);
        $quotes = [];
        foreach ($active as $a) {
            $sym = $a['symbol'];
            $v = (float) $a['value'];
            $current = null;
            if (str_starts_with($a['kind'], 'rsi')) {
                $current = (float) (Db::one('SELECT rsi_14 FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$sym])['rsi_14'] ?? 0);
            } else {
                if (!array_key_exists($sym, $quotes)) {
                    try {
                        $quotes[$sym] = MarketController::quote($sym);
                    } catch (\Throwable) {
                        $quotes[$sym] = null;
                    }
                }
                $q = $quotes[$sym];
                if (!$q) {
                    continue;
                }
                $current = str_starts_with($a['kind'], 'price') ? (float) $q['price'] : (float) $q['change_pct'];
            }
            $hit = match ($a['kind']) {
                'price_above', 'rsi_above' => $current > $v,
                'price_below', 'rsi_below' => $current < $v,
                'change_above' => $current >= abs($v),          // abs: a row stored with a sign before level() existed
                'change_below' => $current <= -abs($v),
            };
            // active = 1: another tab's check of the same moment told it already
            if ($hit && Db::exec('UPDATE alerts SET active = 0, triggered_at = NOW(), triggered_value = ? WHERE id = ? AND active = 1', [$current, $a['id']])) {
                $fired[] = ['id' => (int) $a['id'], 'symbol' => $sym, 'kind' => $a['kind'], 'value' => $v, 'current' => round($current, 2),
                            'note' => $a['note'], 'text' => self::describe($sym, $a['kind'], $v)];
            }
        }
        return ['checked' => count($active), 'fired' => $fired];
    }
}
