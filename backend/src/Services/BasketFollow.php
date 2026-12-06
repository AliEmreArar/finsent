<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Controllers\PaperController;
use FinSent\Db;
use FinSent\HttpError;
use FinSent\Markets;

/**
 * Paper portfolios that follow the model basket (paper_accounts.model_basket), traded by this copy
 * itself when the always-on host asks for it (POST /api/jobs/basket-follow, see FinSent\JobToken).
 *
 * The basket is chosen on a signal day (every 20th session) from that evening's model scores and
 * is traded at the close of a later session, never on the signal day itself: the rule its evidence
 * was measured under (pipeline/finsent/alpha.py). A run therefore
 *
 *   - does nothing while the signal is pending, or while the day's closes are not in the database;
 *   - brings each following portfolio to the basket once: sells what left it and takes every member
 *     to an equal weight, at the stored close. A stock locked at its upper limit is not bought and
 *     one locked at its lower limit is not sold (the next rebalance picks them up);
 *   - never applies one signal twice to a portfolio: the signal day is written on the portfolio's
 *     row (basket_signal) in the same transaction as its trades. A portfolio that starts following
 *     later, is linked again or is reset, is brought to the basket in force by the next run.
 *
 * Orders are checked and filled by the paper engine (PaperController::orderOf and ::fill), the
 * code an order from the portfolio page runs through: whole shares, fees, cash and holdings limits
 * and the trade log are its own. This is a paper portfolio; nothing here places real orders.
 * The planning is the PHP twin of pipeline/finsent/basket_follow.py (the home copy's follower).
 */
final class BasketFollow
{
    public const NAME = 'Model sepeti';
    public const CASH_BUFFER = 0.005;           // half a percent stays in cash so fees never block the last buys
    public const MIN_TRADE_SHARE = 0.10;        // a holding within 10 % of its target weight is left alone

    public static function tag(string $signalDate): string
    {
        return "[sinyal $signalDate]";
    }

    /**
     * Orders that take a portfolio to an equal-weight basket (pure).
     * @param array{value: float|int, positions?: list<array{symbol: string, shares: float|int, price: float|int, value: float|int}>} $account as PaperController::summary gives it
     * @param list<string> $basket
     * @param array<string,float|int|null> $prices the basket's closes; a member without one is traded only when it is held
     * @param array{up?: list<string>, down?: list<string>} $locks stocks locked at their daily limit
     * @return array{sells: list<array<string,mixed>>, buys: list<array<string,mixed>>, skipped: list<array{symbol: string, why: string}>} sells are placed first: they fund the buys
     */
    public static function plan(array $account, array $basket, array $prices, array $locks = []): array
    {
        $up = array_fill_keys(array_map('strval', $locks['up'] ?? []), true);
        $down = array_fill_keys(array_map('strval', $locks['down'] ?? []), true);
        $held = [];
        foreach ($account['positions'] ?? [] as $p) {
            $held[(string) $p['symbol']] = $p;
        }
        $members = array_values(array_filter($basket, fn($s) => !empty($prices[$s]) || isset($held[$s])));
        $sells = $buys = $skipped = [];
        foreach ($held as $sym => $p) {
            $sym = (string) $sym;
            if (in_array($sym, $members, true)) {
                continue;
            }
            if (isset($down[$sym])) {
                $skipped[] = ['symbol' => $sym, 'why' => 'taban kilidi: satılamadı'];
            } else {
                $sells[] = ['symbol' => $sym, 'side' => 'sell', 'shares' => (float) $p['shares'], 'reason' => 'sepetten çıktı'];
            }
        }
        if (!$members) {
            return ['sells' => $sells, 'buys' => $buys, 'skipped' => $skipped];
        }
        $target = (float) $account['value'] * (1 - self::CASH_BUFFER) / count($members);
        foreach ($members as $sym) {
            $price = (float) (!empty($prices[$sym]) ? $prices[$sym] : $held[$sym]['price']);
            $have = isset($held[$sym]) ? (float) $held[$sym]['value'] : 0.0;
            $diff = $target - $have;
            if (abs($diff) < max($price, self::MIN_TRADE_SHARE * $target)) {
                continue;
            }
            if ($diff > 0) {
                if (isset($up[$sym]) && !isset($held[$sym])) {
                    $skipped[] = ['symbol' => $sym, 'why' => 'tavan kilidi: alınamadı'];
                } else {
                    $buys[] = ['symbol' => $sym, 'side' => 'buy', 'amount' => round($diff, 2),
                               'reason' => isset($held[$sym]) ? 'eşit ağırlığa tamamlama' : 'sepete girdi'];
                }
            } elseif (!isset($down[$sym])) {
                $n = (int) floor(-$diff / $price);
                if ($n >= 1) {
                    $sells[] = ['symbol' => $sym, 'side' => 'sell', 'shares' => (float) $n, 'reason' => 'eşit ağırlığa indirme'];
                }
            }
        }
        return ['sells' => $sells, 'buys' => $buys, 'skipped' => $skipped];
    }

    /**
     * What a run may do with the basket the pipeline left, before any portfolio is looked at (pure):
     * "none" (no basket, or one this code cannot read), "pending" (the signal day itself, or the
     * closes of the first day it may be traded on are not in the database yet), "ready".
     * @param array<string,mixed>|null $payload research_results['model_basket']
     */
    public static function readiness(?array $payload, ?string $lastDay): string
    {
        $sig = is_array($payload['signal'] ?? null) ? $payload['signal'] : [];
        $date = (string) ($sig['date'] ?? '');
        if (!preg_match('/^\d{4}-\d\d-\d\d$/', $date) || !is_array($payload['basket'] ?? null) || !$payload['basket']) {
            return 'none';
        }
        $from = (string) ($sig['tradable_from'] ?? '');
        if (!empty($sig['pending']) || !preg_match('/^\d{4}-\d\d-\d\d$/', $from) || $lastDay === null || $lastDay < $from) {
            return 'pending';
        }
        return 'ready';
    }

    /**
     * Brings every portfolio that follows the basket, whoever owns it, to the basket in force.
     * The answer is counts only: no portfolio, owner or stock is named in it.
     * @return array<string,mixed>
     */
    public static function run(): array
    {
        $out = ['status' => 'none', 'signal' => null, 'following' => 0, 'applied' => 0, 'already' => 0, 'failed' => 0,
                'orders' => 0, 'left_out' => 0, 'locked' => 0];
        try {
            $row = Db::one('SELECT payload FROM research_results WHERE rkey = ?', ['model_basket']);
        } catch (\PDOException) {
            $row = null;                        // a database the pipeline has not written to yet
        }
        $p = $row ? json_decode((string) $row['payload'], true) : null;
        $p = is_array($p) ? $p : null;
        $out['status'] = self::readiness($p, Markets::lastDay('bist'));
        if ($out['status'] === 'none') {
            return $out;
        }
        $date = (string) $p['signal']['date'];
        $out['signal'] = $date;
        PaperController::ensureFollowColumn();
        $accounts = Db::all("SELECT id, basket_signal FROM paper_accounts WHERE model_basket = 1 AND market = 'bist' ORDER BY id");
        $out['following'] = count($accounts);
        if ($out['status'] === 'pending') {
            return $out;
        }
        $todo = array_values(array_filter($accounts, fn($a) => (string) ($a['basket_signal'] ?? '') !== $date));
        $out['already'] = count($accounts) - count($todo);
        if (!$todo) {
            return ['status' => 'unchanged'] + $out;
        }
        $basket = [];
        foreach ($p['basket'] as $r) {
            $sym = strtoupper((string) ($r['symbol'] ?? ''));
            if (preg_match('/^[A-Z0-9]{2,12}$/', $sym)) {
                $basket[] = $sym;
            }
        }
        // every fill is at the stored close; each symbol's is read once for all portfolios
        $closes = [];
        $close = function (string $sym) use (&$closes): ?array {
            if (!array_key_exists($sym, $closes)) {
                try {
                    $closes[$sym] = PaperController::price($sym, false);
                } catch (HttpError) {
                    $closes[$sym] = null;       // no price row: the engine could not fill it either
                }
            }
            return $closes[$sym];
        };
        $prices = [];
        foreach ($basket as $sym) {
            $prices[$sym] = $close($sym)['price'] ?? null;
        }
        $locks = is_array($p['locks'] ?? null) ? $p['locks'] : [];
        foreach ($todo as $a) {
            try {
                $r = self::follow((int) $a['id'], $date, $basket, $prices, $locks, $close);
            } catch (\Throwable $e) {           // one portfolio that cannot be traded must not stop the others; its transaction is undone
                error_log('[finsent] basket follow: portfolio ' . (int) $a['id'] . ': ' . $e->getMessage());
                $out['failed']++;
                continue;
            }
            $out[$r['applied'] ? 'applied' : 'already']++;
            $out['orders'] += $r['orders'];
            $out['left_out'] += $r['left_out'];
            $out['locked'] += $r['locked'];
        }
        $out['status'] = $out['failed'] ? 'partial' : 'applied';
        return $out;
    }

    /**
     * One portfolio, in one transaction: its row is locked, its orders are filled one after the
     * other (sales first), and the signal day is written on the row. Either all of that is kept or
     * none of it. An order the engine refuses by its own rules (a lot that does not fit the amount,
     * cash that ran out by a few lira) is left out and the others go on, as on the page.
     * @param list<string> $basket
     * @param array<string,float|null> $prices
     * @param array<string,mixed> $locks
     * @param callable(string):?array $close
     * @return array{applied: bool, orders: int, left_out: int, locked: int}
     */
    private static function follow(int $id, string $date, array $basket, array $prices, array $locks, callable $close): array
    {
        $pdo = Db::pdo();
        $pdo->beginTransaction();
        try {
            $a = Db::one('SELECT * FROM paper_accounts WHERE id = ? FOR UPDATE', [$id]);
            $res = ['applied' => false, 'orders' => 0, 'left_out' => 0, 'locked' => 0];
            // unlinked, or brought to this basket by another run since the list was read
            if (!$a || empty($a['model_basket']) || (string) ($a['basket_signal'] ?? '') === $date) {
                $pdo->rollBack();
                return $res;
            }
            // A portfolio that already holds the basket (linked again, or traded by the home copy's follower)
            // is planned like any other: what is within a tenth of its weight is left alone, so nothing is ordered twice.
            $plan = self::plan(PaperController::summary($a, false), $basket, $prices, $locks);
            $res['applied'] = true;
            $res['locked'] = count($plan['skipped']);
            foreach (array_merge($plan['sells'], $plan['buys']) as $o) {
                try {
                    $px = $close((string) $o['symbol']);
                    if ($px === null) {
                        throw new HttpError(404, 'no price');
                    }
                    $note = self::NAME . ': ' . self::tag($date) . ' ' . $o['reason'];
                    PaperController::fill($a, PaperController::orderOf($a, $o + ['note' => $note]), $px);
                    $res['orders']++;
                } catch (HttpError) {
                    $res['left_out']++;
                }
            }
            Db::exec('UPDATE paper_accounts SET basket_signal = ? WHERE id = ?', [$date, $id]);
            $pdo->commit();
            return $res;
        } catch (\Throwable $e) {
            if ($pdo->inTransaction()) {
                $pdo->rollBack();
            }
            throw $e;
        }
    }
}
