<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Auth;
use FinSent\Controllers\AlertController;
use FinSent\Controllers\PaperController;
use FinSent\Controllers\ViopController;
use FinSent\Db;
use FinSent\HttpError;
use FinSent\Markets;

/**
 * What the assistant can do beyond answering: read the visitor's virtual portfolios, rank a
 * market's assets by the app's own measures, open a page, and PROPOSE changes to the visitor's data.
 *
 * Nothing here writes. A propose_* tool checks and prices a plan from the database and hands it
 * back twice: a short account for the model, and a card for the panel (the `_event` key, which
 * AgentController sends to the browser and takes out before the model reads the result). The
 * browser carries the plan out under the visitor's own session, through the ordinary endpoints
 * (POST /api/paper, /api/paper/{id}/order, /api/alerts ...), when the visitor presses the button
 * on the card; those endpoints check everything again. POST /api/agent/plan prices a plan anew
 * with no model involved: the card asks for that right before it applies one.
 *
 * Prices are the newest stored closes, so a plan costs no outside call. The paper engine fills an
 * order at its own price (a delayed quote while the market is open), which is why a buy that comes
 * from a weight is sent as an amount: the engine turns it into shares the same way sizeOrder does.
 */
final class AgentPlans
{
    public const MAX_POSITIONS = 30;
    public const MAX_ALERTS = 20;
    public const TOOLS = ['propose_paper_portfolio', 'propose_paper_orders', 'propose_paper_change', 'propose_alerts'];
    public const RANK_BY = ['composite', 'model', 'momentum', 'low_volatility', 'liquidity', 'news'];
    public const PAGES = ['piyasa', 'hisse', 'cift', 'bildirimler', 'sinyaller', 'model', 'takas', 'akd', 'fonlar', 'viop', 'madenler', 'tarama',
                          'tarayici', 'strateji', 'stratejiler', 'portfoy', 'analiz'];
    private const BIST_PAGES = ['bildirimler', 'sinyaller', 'model', 'takas', 'akd', 'fonlar', 'viop', 'tarayici'];
    /** A symbol whose newest bar is this many days behind its market's newest day is not traded any more. */
    private const STALE_DAYS = 10;
    /** A rebalance leaves alone a position that is off its target by less than this share of the portfolio. */
    private const MIN_TRADE_PCT = 0.25;
    /** Coins that follow the dollar: not something to rank by return or by calm. */
    private const STABLE = '/^(USDC|FDUSD|TUSD|USDP|DAI|BUSD|USD1|USDE|PYUSD|EUR|EURI|AEUR|XUSD|RLUSD|BFUSD|USDS|USDD)USDT$/';
    private const WAIT = 'Plan panelde bir onay kartı olarak gösterildi; kullanıcı karttaki "Onayla ve uygula" düğmesine basmadan hiçbir şey yapılmaz. '
        . 'Yanıtında işin yapıldığını söyleme. Karttaki tabloyu yineleme: iki üç cümleyle neyi neye göre seçtiğini, kullandığın varsayımları '
        . 've (varsa) plana giremeyenleri nedenleriyle söyle; onay beklediğini belirt.';

    // ------------------------------------------------------------------ pure parts (no database)
    /** A ticker as people and models write it (thyao, THYAO.IS, İŞCTR), or null when it cannot be one. */
    public static function ticker(mixed $s): ?string
    {
        if (!is_string($s)) {
            return null;
        }
        $s = strtoupper(strtr(trim($s), ['İ' => 'I', 'ı' => 'I', 'Ş' => 'S', 'ş' => 'S', 'Ğ' => 'G', 'ğ' => 'G', 'Ü' => 'U', 'ü' => 'U',
                                         'Ö' => 'O', 'ö' => 'O', 'Ç' => 'C', 'ç' => 'C']));
        $s = (string) preg_replace('/\.IS$/', '', $s);
        return preg_match('/^[A-Z0-9]{1,12}$/', $s) ? $s : null;
    }

    /**
     * Target weights in percent of the whole, from what was asked: equal shares of `$available`
     * when no weight is given; a given weight is kept and the symbols without one share what is
     * left; weights that add up to more than `$available` are scaled down to it. Only null means
     * "no weight given": a weight of 0 is a weight ("none of this one") and stays 0, so a rebalance
     * closes that position instead of handing it the remainder.
     * @param array<string,?float> $asked symbol => percent, or null for "no weight given"
     * @return array{weights: array<string,float>, scaled: bool, given: float}
     */
    public static function weights(array $asked, float $available = 100.0): array
    {
        $available = max(0.0, min(100.0, $available));
        $given = [];
        foreach ($asked as $sym => $w) {
            if ($w !== null) {
                $given[$sym] = max(0.0, (float) $w);         // the callers refuse a negative weight; here it can only mean none
            }
        }
        $free = count($asked) - count($given);
        $sum = (float) array_sum($given);
        $scaled = $sum > $available + 1e-9;
        $k = $scaled ? $available / $sum : 1.0;
        $rest = max(0.0, $available - $sum * $k);
        $out = [];
        foreach ($asked as $sym => $w) {
            $out[$sym] = array_key_exists($sym, $given) ? $given[$sym] * $k : ($free > 0 ? $rest / $free : 0.0);
        }
        return ['weights' => $out, 'scaled' => $scaled, 'given' => $sum];
    }

    /** Whole shares, or a millionth of a coin: the paper engine's own rounding (PaperController::sizeOrder). */
    private static function lots(float $x, bool $fractional): float
    {
        return $fractional ? floor($x * 1e6 + 1e-9) / 1e6 : floor($x);
    }

    /** One line of a plan. `gross` is shares x price; the fee is the engine's (rounded to four digits). */
    private static function line(string $symbol, string $side, string $mode, float $shares, float $price, float $feeBps, bool $fractional): array
    {
        $gross = $shares * $price;
        return ['symbol' => $symbol, 'side' => $side, 'mode' => $mode, 'shares' => $fractional ? $shares : (int) $shares, 'price' => $price,
                'gross' => $gross, 'fee' => round($gross * $feeBps / 1e4, 4)];
    }

    /**
     * The orders that take a portfolio to target weights: what is over its target is sold first,
     * then the buys are sized from the cash there is after the sales, each as an amount the paper
     * engine turns into shares the way it is done here. A target is a percent of the portfolio's
     * value; a position that is not a target is closed, or with `$keepOthers` left as it is.
     * @param array{cash: float, positions: array<string,float>} $state shares held per symbol
     * @param array<string,float> $prices
     * @param array<string,float> $targets
     * @return array{orders: list<array<string,mixed>>, dropped: list<array{symbol:string,reason:string}>, unchanged: list<string>,
     *               cash: float, positions: array<string,float>, value: float, scale: float}
     */
    public static function toTargets(array $state, array $prices, array $targets, float $feeBps, bool $fractional, bool $keepOthers = false,
                                     float $minTradePct = 0.0): array
    {
        $k = $feeBps / 1e4;
        $cash = (float) $state['cash'];
        $held = $state['positions'];
        $value = $cash;
        foreach ($held as $sym => $n) {
            $value += $n * ($prices[$sym] ?? 0.0);
        }
        $sells = $buys = $dropped = $unchanged = [];
        foreach (array_unique(array_merge(array_keys($held), array_keys($targets))) as $sym) {
            $sym = (string) $sym;
            $px = (float) ($prices[$sym] ?? 0.0);
            $n = (float) ($held[$sym] ?? 0.0);
            if ($px <= 0) {
                continue;                                    // nothing to size without a price; a holding stays as it is
            }
            $cur = $n * $px;
            $tgt = array_key_exists($sym, $targets) ? $value * $targets[$sym] / 100 : ($keepOthers ? $cur : 0.0);
            $delta = $tgt - $cur;
            if ($tgt <= 0) {
                if ($n > 0) {
                    $sells[] = self::line($sym, 'sell', 'all', $n, $px, $feeBps, $fractional);
                }
            } elseif (abs($delta) < $value * $minTradePct / 100) {
                if ($n > 0) {
                    $unchanged[] = $sym;
                } else {
                    $dropped[] = ['symbol' => $sym, 'reason' => 'hedef tutar işlem yapmaya değmeyecek kadar küçük'];
                }
            } elseif ($delta < 0) {
                $q = min($n, self::lots(-$delta / $px, $fractional));
                if ($q > 0) {
                    $sells[] = self::line($sym, 'sell', $q >= $n ? 'all' : 'shares', $q, $px, $feeBps, $fractional);
                } else {
                    $unchanged[] = $sym;
                }
            } else {
                $buys[$sym] = $delta;
            }
        }
        foreach ($sells as $o) {
            $cash += $o['gross'] - $o['fee'];
            $left = $held[$o['symbol']] - $o['shares'];
            if ($left <= 1e-9) {
                unset($held[$o['symbol']]);
            } else {
                $held[$o['symbol']] = $left;
            }
        }
        $want = (float) array_sum($buys);
        $scale = $want > $cash + 1e-9 && $want > 0 ? max(0.0, $cash) / $want : 1.0;
        $orders = $sells;
        foreach ($buys as $sym => $budget) {
            $sym = (string) $sym;
            $budget = floor($budget * $scale * 100) / 100;           // the amount the order carries
            $q = self::lots(min($budget, $cash) / ($prices[$sym] * (1 + $k)), $fractional);
            if ($q <= 0) {
                if (($held[$sym] ?? 0.0) > 0) {
                    $unchanged[] = $sym;
                } else {
                    $dropped[] = ['symbol' => $sym, 'reason' => $fractional ? 'ayrılan tutar alım için çok küçük' : 'ayrılan tutar 1 lot almaya yetmiyor'];
                }
                continue;
            }
            $o = self::line($sym, 'buy', 'amount', $q, (float) $prices[$sym], $feeBps, $fractional) + ['amount' => $budget];
            $cash -= $o['gross'] + $o['fee'];
            $held[$sym] = ($held[$sym] ?? 0.0) + $q;
            $orders[] = $o;
        }
        return ['orders' => $orders, 'dropped' => $dropped, 'unchanged' => $unchanged, 'cash' => $cash, 'positions' => $held,
                'value' => $value, 'scale' => $scale];
    }

    /**
     * Orders the user spelled out, one by one against the state the earlier ones leave (sales first,
     * so they pay for the buys), each checked by the paper engine's own rule. An order that the
     * engine would refuse is left out with the engine's reason.
     * @param array{cash: float, positions: array<string,float>} $state
     * @param array<string,float> $prices
     * @param list<array{symbol:string, side:string, shares?:?float, amount?:?float, weight?:?float}> $asked
     * @return array{orders: list<array<string,mixed>>, dropped: list<array{symbol:string,reason:string}>, capped: list<string>,
     *               cash: float, positions: array<string,float>, value: float}
     */
    public static function explicit(array $state, array $prices, array $asked, float $feeBps, bool $fractional): array
    {
        $cash = (float) $state['cash'];
        $held = $state['positions'];
        $value = $cash;
        foreach ($held as $sym => $n) {
            $value += $n * ($prices[$sym] ?? 0.0);
        }
        usort($asked, fn($x, $y) => ($x['side'] === 'sell' ? 0 : 1) <=> ($y['side'] === 'sell' ? 0 : 1));       // stable: the given order within a side
        $orders = $dropped = $capped = [];
        foreach ($asked as $o) {
            $sym = $o['symbol'];
            $side = $o['side'];
            $px = (float) ($prices[$sym] ?? 0.0);
            $shares = $o['shares'] ?? null;
            $amount = $o['amount'] ?? null;
            if ($shares === null && $amount === null && ($o['weight'] ?? null) !== null) {
                $amount = $value * (float) $o['weight'] / 100;
            }
            if ($side === 'buy' && $shares === null && $amount === null) {
                $dropped[] = ['symbol' => $sym, 'reason' => 'adet, tutar ya da ağırlık verilmemiş'];
                continue;
            }
            if ($amount !== null) {
                $amount = floor($amount * 100) / 100;
            }
            try {
                $fill = PaperController::sizeOrder(['cash' => $cash, 'positions' => array_map(fn($n) => ['shares' => $n], $held)],
                    $sym, $side, $px, $shares, $amount, $feeBps, $fractional);
            } catch (HttpError $e) {
                // for a buy that does not fit, what would: the model can offer it without asking for the price again
                $dropped[] = ['symbol' => $sym, 'reason' => $e->getMessage()] + ($side === 'buy' && $px > 0
                    ? ['price' => $px, 'cash_now' => round($cash, 2), 'cash_buys_at_most' => self::lots(max(0.0, $cash) / ($px * (1 + $feeBps / 1e4)), $fractional)] : []);
                continue;
            }
            $q = (float) $fill['shares'];
            if ($side === 'buy') {
                if ($shares === null && $amount > $cash + 0.005) {
                    $capped[] = $sym;
                }
                $line = self::line($sym, 'buy', $shares !== null ? 'shares' : 'amount', $q, $px, $feeBps, $fractional)
                    + ($shares === null ? ['amount' => round(min((float) $amount, $cash), 2)] : []);
                $cash -= $line['gross'] + $line['fee'];
                $held[$sym] = ($held[$sym] ?? 0.0) + $q;
            } else {
                $line = self::line($sym, 'sell', $q >= ($held[$sym] ?? 0.0) - 1e-9 ? 'all' : 'shares', $q, $px, $feeBps, $fractional);
                $cash += $line['gross'] - $line['fee'];
                $left = ($held[$sym] ?? 0.0) - $q;
                if ($left <= 1e-9) {
                    unset($held[$sym]);
                } else {
                    $held[$sym] = $left;
                }
            }
            $orders[] = $line;
        }
        return ['orders' => $orders, 'dropped' => $dropped, 'capped' => $capped, 'cash' => $cash, 'positions' => $held, 'value' => $value];
    }

    /**
     * The sums of a plan and each line's place in the portfolio it leaves: weight of the position
     * after the plan, money in and out, fees, cash left.
     * @param list<array<string,mixed>> $orders
     * @param array<string,float> $positions shares per symbol after the plan
     * @param array<string,float> $prices
     * @return array{0: list<array<string,mixed>>, 1: array<string,mixed>}
     */
    public static function totals(array $orders, float $cashBefore, float $cashAfter, array $positions, array $prices): array
    {
        $value = $cashAfter;
        foreach ($positions as $sym => $n) {
            $value += $n * ($prices[$sym] ?? 0.0);
        }
        $buy = $sell = $fees = 0.0;
        foreach ($orders as &$o) {
            $fees += $o['fee'];
            if ($o['side'] === 'buy') {
                $buy += $o['gross'];
            } else {
                $sell += $o['gross'];
            }
            $o['weight'] = $value > 0 ? round(($positions[$o['symbol']] ?? 0.0) * ($prices[$o['symbol']] ?? 0.0) / $value * 100, 2) : 0.0;
            $o['gross'] = round($o['gross'], 2);
        }
        unset($o);
        return [$orders, ['buy' => round($buy, 2), 'sell' => round($sell, 2), 'fees' => round($fees, 2), 'cash_before' => round($cashBefore, 2),
                          'cash_after' => round($cashAfter, 2), 'value_after' => round($value, 2), 'positions_after' => count($positions),
                          'cash_pct_after' => $value > 0 ? round($cashAfter / $value * 100, 2) : 100.0]];
    }

    /** What makes two pricings of a plan the same plan: the account it starts from and every line's size and price. */
    public static function stamp(array $plan): string
    {
        $acc = $plan['account'] ?? null;
        return substr(sha1((string) json_encode([
            $plan['kind'] ?? '', $plan['action'] ?? null, $plan['create'] ?? null,
            $acc ? [$acc['id'], round((float) $acc['cash'], 2), $acc['trade_count']] : null,
            array_map(fn($o) => [$o['symbol'], $o['side'], $o['mode'], $o['shares'], round((float) $o['price'], 8), $o['amount'] ?? null], $plan['orders'] ?? []),
            array_map(fn($x) => [$x['symbol'], $x['kind'], $x['value']], $plan['alerts'] ?? []),
            ...(empty($plan['removals']) ? [] : [array_map(fn($x) => (int) $x['id'], $plan['removals'])]),       // only when a plan deletes: older stamps stay as they were
        ])), 0, 16);
    }

    // ------------------------------------------------------------------ symbols and prices
    /**
     * The newest stored bar of each symbol: price, day and market (as FinSent\Markets::of reads it:
     * gold, FX and the indices count as Borsa İstanbul). A symbol without a bar is absent.
     * @param list<string> $symbols @return array<string, array{price: float, day: string, market: string, title: ?string}>
     */
    private static function quotes(array $symbols): array
    {
        $out = [];
        foreach (array_unique($symbols) as $s) {
            $r = Db::one('SELECT trade_date, close, source FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$s]);
            if ($r) {
                $src = (string) $r['source'];
                $out[$s] = ['price' => (float) $r['close'], 'day' => (string) $r['trade_date'],
                            'market' => isset(Markets::ALL[$src]) && $src !== 'bist' ? $src : 'bist', 'title' => null];
            }
        }
        if ($out) {
            $in = implode(',', array_fill(0, count($out), '?'));
            foreach (Db::all("SELECT symbol, title FROM companies WHERE symbol IN ($in)", array_map('strval', array_keys($out))) as $r) {
                $out[$r['symbol']]['title'] = $r['title'] !== null ? mb_substr((string) $r['title'], 0, 60) : null;
            }
        }
        return $out;
    }

    /**
     * The symbols of a request that a portfolio of `$market` can trade, in the order given, and
     * the ones it cannot with the reason.
     * @param list<mixed> $raw
     * @return array{0: array<string, array{price: float, day: string, market: string, title: ?string}>, 1: list<array{symbol:string,reason:string}>}
     */
    private static function vet(array $raw, string $market): array
    {
        $dropped = [];
        $want = [];
        foreach ($raw as $s) {
            $t = self::ticker($s);
            if ($t === null) {
                $dropped[] = ['symbol' => mb_substr(is_scalar($s) ? (string) $s : '?', 0, 20), 'reason' => 'geçersiz sembol'];
            } elseif (!in_array($t, $want, true)) {
                $want[] = $t;
            }
        }
        $q = self::quotes($want);
        $last = Markets::lastDay($market);
        $floor = $last !== null ? date('Y-m-d', (int) strtotime($last . ' -' . self::STALE_DAYS . ' day')) : null;
        $ok = [];
        foreach ($want as $t) {
            if (!isset($q[$t])) {
                $dropped[] = ['symbol' => $t, 'reason' => 'uygulamanın verisinde böyle bir sembol yok'];
            } elseif ($q[$t]['market'] !== $market) {
                $dropped[] = ['symbol' => $t, 'reason' => sprintf('%s piyasasında işlem görüyor; bu portföy %s için',
                    Markets::info($q[$t]['market'])['long'], Markets::info($market)['long'])];
            } elseif (($why = PaperController::wrongCurrency($t, $market)) !== null) {
                $dropped[] = ['symbol' => $t, 'reason' => $why];               // an ounce of gold costs dollars; the paper engine refuses it too
            } elseif ($floor !== null && $q[$t]['day'] < $floor) {
                $dropped[] = ['symbol' => $t, 'reason' => 'fiyat verisi ' . $q[$t]['day'] . ' gününde bitiyor; artık işlem görmüyor olabilir'];
            } elseif ($q[$t]['price'] <= 0) {
                $dropped[] = ['symbol' => $t, 'reason' => 'fiyatı yok'];
            } else {
                $ok[$t] = $q[$t];
            }
        }
        return [$ok, $dropped];
    }

    /** A number an argument carries, or null (models send "5000", 5000 and 5000.0 alike). */
    private static function numArg(mixed $v): ?float
    {
        return is_numeric($v) ? (float) $v : null;
    }

    /**
     * A refusal. `error` has two readers: the model, and the person in front of a card whose plan is
     * priced again and is no longer possible (reprice() hands it to the card as it is). So it says in
     * plain words what is wrong, with no argument or tool names; what only the model can act on
     * (which argument to change, which tool to call next) goes in `hint`, which never leaves the model.
     * @param array<string,mixed> $more @return array<string,mixed>
     */
    private static function no(string $error, ?string $hint = null, array $more = []): array
    {
        return ['error' => $error] + ($hint !== null ? ['hint' => $hint] : []) + $more;
    }

    /**
     * The refusal for a weight nobody can mean: below zero (a virtual portfolio has no short selling)
     * or not a finite number. Zero is fine: it means "none of this one".
     * @param list<array{0: mixed, 1: ?float}> $asked @return ?array<string,mixed>
     */
    private static function badWeight(array $asked): ?array
    {
        foreach ($asked as $x) {
            if ($x[1] !== null && ($x[1] < 0 || !is_finite($x[1]))) {
                return self::no($x[1] < 0 ? 'Ağırlık sıfırdan küçük olamaz: sanal portföyde açığa satış yok.' : 'Verilen ağırlıklardan biri geçerli bir sayı değil.',
                    'weight 0 ile 100 arasında olmalı; bir varlığı portföyden çıkarmak için 0 ver.');
            }
        }
        return null;
    }

    /** The plan as the panel gets it and as the model hears of it. @return array<string,mixed> */
    private static function finish(array $plan, string $tool, array $args): array
    {
        $plan = ['id' => bin2hex(random_bytes(6)), 'made_at' => time()] + $plan + ['dropped' => [], 'warnings' => [], 'notes' => [],
                 'request' => ['tool' => $tool, 'args' => $args]];
        $plan['stamp'] = self::stamp($plan);
        $brief = array_filter([
            'title' => $plan['title'],
            'account' => isset($plan['account']) ? ['id' => $plan['account']['id'], 'name' => $plan['account']['name']] : null,
            'new_portfolio' => $plan['create'] ?? null,
            'orders' => array_map(fn($o) => array_filter(['symbol' => $o['symbol'], 'side' => $o['side'], 'shares' => $o['shares'], 'price' => round($o['price'], 6),
                'amount' => $o['gross'], 'weight_after_pct' => $o['weight']], fn($x) => $x !== null), $plan['orders'] ?? []),
            'alerts' => array_map(fn($x) => $x['text'], $plan['alerts'] ?? []),
            'alerts_to_delete' => array_map(fn($x) => $x['text'], $plan['removals'] ?? []),
            'totals' => $plan['totals'] ?? null,
            'price_day' => $plan['price_day'] ?? null,
            'left_out' => $plan['dropped'], 'warnings' => $plan['warnings'], 'assumptions' => $plan['notes'],
        ], fn($x) => $x !== null && $x !== []);
        return ['status' => 'onay_bekliyor', 'shown_to_user' => true, 'plan' => $brief, 'instruction' => self::WAIT,
                '_event' => ['type' => 'plan', 'plan' => $plan]];
    }

    private static function day(string $ymd): string
    {
        $m = ['', 'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
        $t = strtotime($ymd);
        return $t ? ((int) date('j', $t)) . ' ' . $m[(int) date('n', $t)] : $ymd;
    }

    private static function priceNote(array $quotes, string $market): array
    {
        $days = array_column($quotes, 'day');
        $day = $days ? max($days) : null;
        return [$day, $day === null ? null : 'Fiyatlar ' . self::day($day) . ' kapanışıdır. Emirler onay anındaki fiyatla gerçekleşir'
            . ($market === 'crypto' ? ' (kriptoda o anki fiyat)' : ' (piyasa açıksa gecikmeli fiyat)') . '; adet ve tutarlar az da olsa değişebilir.'];
    }

    // ------------------------------------------------------------------ propose: a new portfolio
    /** @param array<string,mixed> $a @return array<string,mixed> */
    public static function portfolio(array $a): array
    {
        $market = strtolower(trim((string) ($a['market'] ?? 'bist'))) ?: 'bist';
        if (!isset(Markets::ALL[$market])) {
            return self::no('Bu piyasa uygulamada yok.', 'market: bist|crypto|us');
        }
        $info = Markets::info($market);
        $cash = self::numArg($a['initial_cash'] ?? null) ?? ($market === 'bist' ? 100000.0 : 10000.0);
        if ($cash < 1000 || $cash > 1e10) {
            return ['error' => 'Başlangıç bakiyesi 1.000 ile 10 milyar arasında olmalı.'];
        }
        $fee = self::numArg($a['fee_bps'] ?? null) ?? PaperController::DEFAULT_FEE_BPS;
        if ($fee < 0 || $fee > 200) {
            return ['error' => 'Komisyon 0 ile 200 baz puan arasında olmalı (10 baz puan = %0,1).'];
        }
        $reserve = max(0.0, min(95.0, self::numArg($a['cash_reserve_pct'] ?? null) ?? 0.0));
        $name = mb_substr(trim((string) ($a['name'] ?? '')), 0, 120) ?: 'Asistan portföyü';
        $asked = [];
        foreach (is_array($a['positions'] ?? null) ? $a['positions'] : [] as $p) {
            $asked[] = is_array($p) ? [$p['symbol'] ?? null, self::numArg($p['weight'] ?? null)] : [$p, null];
        }
        // a list longer than a plan can hold is cut to its head, and the card says so: refusing it cost the model a second, long call
        $cut = max(0, count($asked) - self::MAX_POSITIONS);
        $asked = array_slice($asked, 0, self::MAX_POSITIONS);
        if (($bad = self::badWeight($asked)) !== null) {
            return $bad;
        }
        PaperController::ensureTables();
        if ((int) Db::one('SELECT COUNT(*) AS n FROM paper_accounts WHERE owner = ?', [Auth::owner()])['n'] >= PaperController::MAX_ACCOUNTS) {
            return self::no('En çok ' . PaperController::MAX_ACCOUNTS . ' sanal portföy açılabilir ve bu sınır dolu; yenisi için önce birinin silinmesi gerekir.');
        }
        [$ok, $dropped] = self::vet(array_column($asked, 0), $market);
        if ($asked && !$ok) {
            return ['error' => 'Listedeki hiçbir sembol bu portföye alınamıyor.', 'left_out' => $dropped];
        }
        $want = [];
        foreach ($asked as [$raw, $w]) {
            $t = self::ticker($raw);
            if ($t !== null && isset($ok[$t]) && !array_key_exists($t, $want)) {
                $want[$t] = $w;
            }
        }
        $w = self::weights($want, 100.0 - $reserve);
        $unknown = count($dropped);                            // left out for what they are; the ones below are left out for want of room or money
        foreach ($w['weights'] as $sym => $pct) {
            if ($pct <= 0) {                                   // asked for with a weight of 0, or the given weights took the whole and nothing is left for it
                $dropped[] = ['symbol' => (string) $sym, 'reason' => $want[$sym] !== null && $want[$sym] <= 0 ? 'ağırlığı 0 verildi'
                    : 'verilen ağırlıklar payın tamamını doldurduğu için buna yer kalmadı'];
                unset($w['weights'][$sym]);
            }
        }
        $prices = array_map(fn($q) => $q['price'], $ok);
        $r = self::toTargets(['cash' => $cash, 'positions' => []], $prices, $w['weights'], $fee, (bool) $info['fractional']);
        [$orders, $totals] = self::totals($r['orders'], $cash, $r['cash'], $r['positions'], $prices);
        foreach ($orders as &$o) {
            $o['title'] = $ok[$o['symbol']]['title'];
            $o['target'] = round($w['weights'][$o['symbol']], 2);
        }
        unset($o);
        $dropped = array_merge($dropped, $r['dropped']);
        if ($asked && !$orders) {
            return ['error' => 'Bu bakiyeyle listedeki hiçbir varlıktan alım yapılamıyor.', 'left_out' => $dropped];
        }
        [$day, $note] = self::priceNote($ok, $market);
        $warnings = [];
        if ($cut > 0) {
            $warnings[] = 'Bir planda en çok ' . self::MAX_POSITIONS . ' pozisyon olabilir: listenin ilk ' . self::MAX_POSITIONS . " sembolü alındı, sondaki $cut sembol plana girmedi.";
        }
        if ($w['scaled']) {
            $warnings[] = sprintf('Verilen ağırlıkların toplamı %%%s; yatırılabilir %%%s paya ölçeklendi.', self::tr($w['given']), self::tr(100 - $reserve));
        }
        foreach ($orders as $o) {
            if (!$info['fractional'] && $o['target'] > 0 && abs($o['weight'] - $o['target']) > 0.3 * $o['target']) {
                $warnings[] = 'Bakiye küçük olduğu için tam lotlarla hedef ağırlıklar tutturulamıyor; kalan nakitte durur.';
                break;
            }
        }
        $weighted = (bool) array_filter(array_column($asked, 1), fn($x) => $x !== null);
        if ($orders && ($r['dropped'] || ($weighted && $unknown))) {
            $warnings[] = 'Plana giremeyenlerin payı nakitte kalır.';
        } elseif ($orders && $unknown) {                       // (a symbol left out for a weight of 0 had no share to hand on)
            $warnings[] = 'Plana giremeyenlerin payı kalanlara eşit dağıtıldı.';
        }
        return self::finish([
            'kind' => 'paper_create', 'title' => $name, 'market' => $market, 'currency' => $info['currency'], 'fractional' => (bool) $info['fractional'],
            'price_day' => $day, 'account' => null,
            'create' => ['name' => $name, 'market' => $market, 'initial_cash' => $cash, 'fee_bps' => $fee],
            'orders' => $orders, 'totals' => $totals, 'dropped' => $dropped, 'warnings' => $warnings,
            'notes' => array_values(array_filter([
                'Sanal portföy: gerçek para yok, hiçbir yere emir gitmez.',
                $orders ? $note : null,
                $orders ? 'Komisyon her emirde %' . self::tr($fee / 100) . '.' . ($reserve > 0 ? ' Nakitte bırakılan pay: %' . self::tr($reserve) . '.' : '') : null,
            ])),
        ], 'propose_paper_portfolio', $a);
    }

    private static function tr(float $v, int $d = 2): string
    {
        return rtrim(rtrim(number_format($v, $d, ',', '.'), '0'), ',');
    }

    // ------------------------------------------------------------------ propose: orders in a portfolio the user has
    /** @param array<string,mixed> $a @return array<string,mixed> */
    public static function orders(array $a): array
    {
        $acc = self::own($a['account_id'] ?? null);
        if (isset($acc['error'])) {
            return $acc;
        }
        $market = (string) $acc['market'];
        $fractional = (bool) $acc['fractional'];
        $fee = (float) $acc['fee_bps'];
        $state = ['cash' => (float) $acc['cash'], 'positions' => []];
        $prices = [];
        foreach ($acc['positions'] as $p) {
            $state['positions'][(string) $p['symbol']] = (float) $p['shares'];
            $prices[(string) $p['symbol']] = (float) $p['price'];                 // the engine's own valuation of a holding
        }
        $targets = is_array($a['targets'] ?? null) ? $a['targets'] : [];
        $list = is_array($a['orders'] ?? null) ? $a['orders'] : [];
        $equalize = !empty($a['equalize']);
        if (($targets || $equalize) && $list) {
            return self::no('Tek tek emirler ile hedef ağırlıklar aynı planda olamaz.',
                'orders ile targets / equalize birlikte verilemez: ya tek tek emirleri ya da hedef ağırlıkları ver.');
        }
        if (!$targets && !$equalize && !$list) {
            return self::no('Planda yapılacak bir işlem belirtilmemiş.', 'orders, targets ya da equalize gerekli.');
        }
        if (count($targets) > self::MAX_POSITIONS || count($list) > self::MAX_POSITIONS) {
            return self::no('Bir planda en çok ' . self::MAX_POSITIONS . ' satır olabilir; liste bundan uzun.', 'Listeyi kısalt.');
        }
        $warnings = [];
        $unchanged = [];
        if ($targets || $equalize) {
            $asked = [];
            foreach ($targets as $t) {
                $asked[] = is_array($t) ? [$t['symbol'] ?? null, self::numArg($t['weight'] ?? null)] : [$t, null];
            }
            if (($bad = self::badWeight($asked)) !== null) {
                return $bad;
            }
            if (!$asked) {
                $asked = array_map(fn($s) => [$s, null], array_keys($state['positions']));       // equalize what is held
                if (!$asked) {
                    return ['error' => 'Bu portföyde pozisyon yok; eşitlenecek bir şey bulunmuyor.'];
                }
            }
            [$ok, $dropped] = self::vet(array_column($asked, 0), $market);
            if (!$ok) {
                return ['error' => 'Hedef listesindeki hiçbir sembol bu portföyde işlem göremiyor.', 'left_out' => $dropped];
            }
            foreach ($ok as $sym => $q) {
                $prices[$sym] = $q['price'];
            }
            $want = [];
            foreach ($asked as [$raw, $w]) {
                $t = self::ticker($raw);
                if ($t !== null && isset($ok[$t]) && !array_key_exists($t, $want)) {
                    $want[$t] = $w;
                }
            }
            $keep = !empty($a['keep_others']);
            $value = $state['cash'];
            $others = 0.0;
            foreach ($state['positions'] as $sym => $n) {
                $value += $n * $prices[$sym];
                $others += array_key_exists($sym, $want) ? 0.0 : $n * $prices[$sym];
            }
            $reserve = max(0.0, min(95.0, self::numArg($a['cash_reserve_pct'] ?? null) ?? 0.0));
            $w = self::weights($want, 100.0 - $reserve - ($keep && $value > 0 ? $others / $value * 100 : 0.0));
            if ($w['scaled']) {
                $warnings[] = sprintf('Verilen ağırlıkların toplamı %%%s; kullanılabilir paya ölçeklendi.', self::tr($w['given']));
            }
            foreach ($w['weights'] as $sym => $pct) {
                if ($pct > 0) {
                    continue;
                }
                $held = isset($state['positions'][$sym]);
                if ($want[$sym] !== null && $want[$sym] <= 0) {       // a weight of 0 was asked for: the position is closed, which the plan's own line says
                    if (!$held) {
                        $dropped[] = ['symbol' => (string) $sym, 'reason' => 'ağırlığı 0 verildi ve portföyde yok; yapılacak işlem yok'];
                    }
                } else {
                    $warnings[] = "$sym için pay kalmadı: verilen ağırlıklar payın tamamını dolduruyor" . ($held ? '; eldeki pozisyon satılır.' : '.');
                }
            }
            $r = self::toTargets($state, $prices, $w['weights'], $fee, $fractional, $keep, self::MIN_TRADE_PCT);
            if ($r['scale'] < 0.98) {
                $warnings[] = 'Nakit hedeflere yetmediği için alımlar %' . self::tr((1 - $r['scale']) * 100, 1) . ' küçültüldü.';
            }
            $unchanged = $r['unchanged'];
            $title = $acc['name'] . ': yeniden dengeleme';
            $targetOf = $w['weights'];
        } else {
            $asked = [];
            $syms = [];
            foreach ($list as $o) {
                $o = is_array($o) ? $o : [];
                $side = strtolower((string) ($o['side'] ?? ''));
                $side = ['al' => 'buy', 'sat' => 'sell'][$side] ?? $side;
                $t = self::ticker($o['symbol'] ?? null);
                if ($t === null || !in_array($side, ['buy', 'sell'], true)) {
                    return self::no('Emirlerden birinde sembol ya da yön (al / sat) eksik ya da geçersiz.', 'Her emirde symbol ve side (buy | sell) olmalı.');
                }
                $syms[] = $t;
                $asked[] = ['symbol' => $t, 'side' => $side, 'shares' => !empty($o['all']) ? null : self::numArg($o['shares'] ?? null),
                            'amount' => !empty($o['all']) ? null : self::numArg($o['amount'] ?? null),
                            'weight' => !empty($o['all']) ? null : self::numArg($o['weight'] ?? null)];
            }
            [$ok, $dropped] = self::vet($syms, $market);
            foreach ($ok as $sym => $q) {
                $prices[$sym] = $q['price'];
            }
            // a holding can always be sold, at the engine's valuation, even when its price row is old
            $asked = array_values(array_filter($asked, fn($o) => isset($ok[$o['symbol']]) || ($o['side'] === 'sell' && isset($state['positions'][$o['symbol']]))));
            $dropped = array_values(array_filter($dropped, fn($d) => !in_array($d['symbol'], array_column($asked, 'symbol'), true)));
            $r = self::explicit($state, $prices, $asked, $fee, $fractional);
            foreach ($r['capped'] as $sym) {
                $warnings[] = "$sym için istenen tutar eldeki nakdi aşıyor; nakit yettiği kadar alınır.";
            }
            $title = $acc['name'] . ': ' . count($r['orders']) . ' emir';
            $targetOf = [];
        }
        $dropped = array_merge($dropped, $r['dropped']);
        if (!$r['orders']) {
            return ['error' => $unchanged && !$dropped ? 'Portföy zaten hedef ağırlıklarda; yapılacak işlem çıkmadı.' : 'Uygulanabilecek bir emir çıkmadı.',
                    'left_out' => $dropped, 'cash' => round($state['cash'], 2)];
        }
        [$orders, $totals] = self::totals($r['orders'], $state['cash'], $r['cash'], $r['positions'], $prices);
        $q = self::quotes(array_column($orders, 'symbol'));
        foreach ($orders as &$o) {
            $o['title'] = $q[$o['symbol']]['title'] ?? null;
            if (isset($targetOf[$o['symbol']])) {
                $o['target'] = round($targetOf[$o['symbol']], 2);
            }
        }
        unset($o);
        if ($acc['model_basket'] || $acc['strategy_id'] !== null) {
            // the basket is followed by the server every evening; a strategy's signals are applied by hand from the portfolio page
            $warnings[] = $acc['model_basket']
                ? 'Bu portföy model sepetini izliyor; elle verilen emirler otomatik takiple karışır.'
                : 'Bu portföy kayıtlı bir stratejiye bağlı; elle verilen emirler o stratejinin sinyalleriyle karışır.';
        }
        [$day, $note] = self::priceNote($q, $market);
        return self::finish([
            'kind' => 'paper_orders', 'title' => $title, 'market' => $market, 'currency' => (string) $acc['currency'], 'fractional' => $fractional,
            'price_day' => $day, 'account' => self::fingerprint($acc), 'orders' => $orders, 'totals' => $totals, 'dropped' => $dropped, 'warnings' => $warnings,
            'unchanged' => $unchanged,
            'notes' => array_values(array_filter(['Sanal portföy: gerçek para yok, hiçbir yere emir gitmez.', $note, 'Komisyon her emirde %' . self::tr($fee / 100) . '.'])),
        ], 'propose_paper_orders', $a);
    }

    /**
     * The visitor's own portfolio of that number (the row's owner is the visitor: this holds for the app's owner
     * too, whom PaperController lets open any row), or a refusal: the same one whether there is no such portfolio
     * or it is somebody else's.
     */
    private static function own(mixed $id): array
    {
        if (!is_numeric($id) || (int) $id <= 0) {
            return self::no('Hangi sanal portföy olduğu belirtilmemiş.', 'account_id gerekli: önce list_paper_accounts ile kullanıcının portföylerini gör.');
        }
        $gone = self::no('Bu numarada bir sanal portföy yok; silinmiş olabilir.', 'list_paper_accounts ile kullanıcının portföy numaralarını gör.');
        try {
            // PaperController lets the app's owner open any row (the daily followers act on every portfolio). The assistant
            // does not: a number the model picked or mistyped must never lead to trading in, or deleting, a guest's portfolio.
            PaperController::ensureTables();
            $row = Db::one('SELECT owner FROM paper_accounts WHERE id = ?', [(int) $id]);
            if (!$row || (string) ($row['owner'] ?? '') !== Auth::owner()) {
                return $gone;
            }
            return PaperController::show((string) (int) $id);
        } catch (HttpError) {
            return $gone;
        }
    }

    /** What a plan remembers of the account it was priced on. */
    private static function fingerprint(array $acc): array
    {
        return ['id' => (int) $acc['id'], 'name' => (string) $acc['name'], 'cash' => round((float) $acc['cash'], 2), 'value' => round((float) $acc['value'], 2),
                'trade_count' => (int) $acc['trade_count'], 'positions' => count($acc['positions'])];
    }

    // ------------------------------------------------------------------ propose: reset or delete a portfolio
    /** @param array<string,mixed> $a @return array<string,mixed> */
    public static function change(array $a): array
    {
        $action = strtolower((string) ($a['action'] ?? ''));
        if (!in_array($action, ['reset', 'delete'], true)) {
            return self::no('Portföy için ne yapılacağı belirtilmemiş (sıfırlama ya da silme).', 'action: reset|delete');
        }
        $acc = self::own($a['account_id'] ?? null);
        if (isset($acc['error'])) {
            return $acc;
        }
        return self::finish([
            'kind' => 'paper_manage', 'action' => $action, 'title' => $acc['name'] . ($action === 'reset' ? ': sıfırlama' : ': silme'),
            'market' => (string) $acc['market'], 'currency' => (string) $acc['currency'], 'account' => self::fingerprint($acc),
            'warnings' => [$action === 'reset'
                ? 'Bütün işlemler silinir, portföy başlangıç bakiyesine döner. Geri alınamaz.'
                : 'Portföy ve bütün işlem geçmişi silinir. Geri alınamaz.'],
            'notes' => $acc['model_basket'] || $acc['strategy_id'] !== null
                ? ['Bu portföy ' . ($acc['model_basket'] ? 'model sepetini otomatik izliyor' : 'kayıtlı bir stratejiye bağlı') . '; '
                   . ($action === 'reset' ? 'sıfırlansa da bağ sürer' . ($acc['model_basket'] ? ' ve izleyen ilk akşam yeniden sepete getirilir.' : '.') : 'silinince bağ da biter.')] : [],
        ], 'propose_paper_change', $a);
    }

    // ------------------------------------------------------------------ propose: several alerts
    /** @param array<string,mixed> $a @return array<string,mixed> */
    public static function alerts(array $a): array
    {
        $list = is_array($a['alerts'] ?? null) ? $a['alerts'] : [];
        [$gone, $notFound, $deleting] = self::removals($a);
        if (!$list && !$gone) {
            return $deleting ? self::no($notFound ? 'Silinmesi istenen alarm bulunamadı; silinmiş olabilir.' : 'Silinecek bir alarm yok.', 'list_alerts kullanıcının alarmlarını numaralarıyla verir.')
                : self::no('Kurulacak ya da silinecek bir alarm belirtilmemiş.', 'alerts (her biri symbol, kind ve value taşır) ya da delete_ids / delete_all gerekli.');
        }
        if (count($list) > self::MAX_ALERTS) {
            return self::no('Bir planda en çok ' . self::MAX_ALERTS . ' alarm olabilir; liste bundan uzun.', 'Listeyi kısalt.');
        }
        Auth::ownerColumn('alerts');
        $have = [];
        $waiting = Db::all('SELECT symbol, kind, value FROM alerts WHERE owner = ? AND active = 1', [Auth::owner()]);
        foreach ($waiting as $r) {
            // compared as AlertController stores a level today: a row from before may hold "a fall of 5%" as -5
            $v = AlertController::level((string) $r['kind'], (float) $r['value']) ?? (float) $r['value'];
            $have[$r['symbol'] . '|' . $r['kind'] . '|' . round($v, 4)] = true;
        }
        $room = 100 - count($waiting);                                // AlertController's cap on waiting alerts
        $q = self::quotes(array_values(array_filter(array_map(fn($x) => self::ticker(is_array($x) ? ($x['symbol'] ?? null) : null), $list))));
        $rsi = [];
        $out = $dropped = $warnings = [];
        foreach ($list as $x) {
            $x = is_array($x) ? $x : [];
            $sym = self::ticker($x['symbol'] ?? null);
            $kind = (string) ($x['kind'] ?? '');
            $value = self::numArg($x['value'] ?? null);
            // AlertController's own rule, so the card shows what POST /api/alerts will store: the size of a move
            // ("a fall of 5%" arrives as 5 and as -5), above zero, inside what the kind can reach
            $value = $value !== null && in_array($kind, AlertController::KINDS, true) ? AlertController::level($kind, $value) : null;
            $label = $sym ?? mb_substr(is_scalar($x['symbol'] ?? null) ? (string) $x['symbol'] : '?', 0, 20);
            if ($sym === null || !isset($q[$sym])) {
                $dropped[] = ['symbol' => $label, 'reason' => $sym === null ? 'geçersiz sembol' : 'uygulamanın verisinde böyle bir sembol yok'];
                continue;
            }
            if ($value === null) {
                $dropped[] = ['symbol' => $sym, 'reason' => 'alarm türü ya da değeri geçersiz'];
                continue;
            }
            $key = $sym . '|' . $kind . '|' . round($value, 4);
            if (isset($have[$key])) {
                $dropped[] = ['symbol' => $sym, 'reason' => 'bu alarm zaten kurulu'];
                continue;
            }
            if (count($out) >= $room) {
                $dropped[] = ['symbol' => $sym, 'reason' => 'bekleyen alarm sayısı sınırda (en çok 100)'];
                continue;
            }
            $have[$key] = true;
            $now = null;
            if (str_starts_with($kind, 'price')) {
                $now = $q[$sym]['price'];
            } elseif (str_starts_with($kind, 'rsi')) {
                $rsi[$sym] ??= Db::one('SELECT rsi_14 FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$sym])['rsi_14'] ?? null;
                $now = $rsi[$sym] !== null ? round((float) $rsi[$sym], 1) : null;
            }
            $met = $now !== null && (str_ends_with($kind, 'above') ? $now > $value : $now < $value);
            if ($met) {
                $warnings[] = AlertController::describe($sym, $kind, $value) . ': koşul son kapanışta zaten sağlanıyor, alarm kurulur kurulmaz çalabilir.';
            }
            $out[] = ['symbol' => $sym, 'title' => $q[$sym]['title'], 'kind' => $kind, 'value' => $value, 'now' => $now, 'met' => $met,
                      'note' => isset($x['note']) && is_string($x['note']) ? mb_substr($x['note'], 0, 250) : null,
                      'text' => AlertController::describe($sym, $kind, $value)];
        }
        if (!$out && !$gone) {
            return ['error' => 'Kurulabilecek bir alarm çıkmadı.', 'left_out' => $dropped];
        }
        if ($gone) {
            $warnings[] = 'Silinen alarm geri getirilemez; gerekirse yeniden kurulur.';
        }
        $title = $out && $gone ? count($out) . ' alarm kurma, ' . count($gone) . ' alarm silme' : ($gone ? count($gone) . ' alarmı silme' : count($out) . ' alarm');
        return self::finish([
            'kind' => 'alerts', 'title' => $title, 'alerts' => $out, 'dropped' => array_merge($dropped, $notFound), 'warnings' => $warnings,
            'notes' => $out ? ['Alarmlar uygulama açıkken dakikada bir denetlenir (fiyat: gecikmeli, RSI: günlük).'] : [],
        ] + ($gone ? ['removals' => $gone] : []), 'propose_alerts', $a);
    }

    /**
     * The alerts a plan deletes: the visitor's own rows among the numbers asked for (delete_ids), or every one the
     * alert list shows (delete_all). Nothing is deleted here: the card lists them and the browser asks
     * POST /api/alerts/{id}/delete for each when the visitor confirms. A number that is not one of the visitor's
     * alerts is left out with the reason.
     * @param array<string,mixed> $a
     * @return array{0: list<array<string,mixed>>, 1: list<array{symbol:string,reason:string}>, 2: bool} to delete, left out, whether deleting was asked for at all
     */
    private static function removals(array $a): array
    {
        $all = !empty($a['delete_all']);
        $ids = [];
        foreach (is_array($a['delete_ids'] ?? null) ? array_slice($a['delete_ids'], 0, 200) : [] as $id) {
            if (is_numeric($id) && (int) $id > 0) {
                $ids[(int) $id] = true;
            }
        }
        if (!$all && !$ids) {
            return [[], [], !empty($a['delete_ids'])];
        }
        Auth::ownerColumn('alerts');
        // the rows the alert list shows (AlertController::list): the waiting ones and those that fired in the last week
        $rows = Db::all('SELECT id, symbol, kind, value, note, triggered_at FROM alerts
                          WHERE owner = ? AND (active = 1 OR triggered_at > DATE_SUB(NOW(), INTERVAL 7 DAY))
                          ORDER BY active DESC, created_at DESC LIMIT 100', [Auth::owner()]);
        $out = [];
        foreach ($rows as $r) {
            $id = (int) $r['id'];
            if (($all || isset($ids[$id])) && in_array((string) $r['kind'], AlertController::KINDS, true)) {
                $out[] = ['id' => $id, 'symbol' => (string) $r['symbol'], 'kind' => (string) $r['kind'], 'value' => (float) $r['value'],
                          'fired' => $r['triggered_at'] !== null, 'note' => $r['note'] !== null ? mb_substr((string) $r['note'], 0, 250) : null,
                          'text' => AlertController::describe((string) $r['symbol'], (string) $r['kind'], (float) $r['value'])];
                unset($ids[$id]);
            }
        }
        $dropped = array_map(fn($id) => ['symbol' => '#' . $id, 'reason' => 'bu numarada bir alarm yok (silinmiş olabilir)'], array_keys($ids));
        return [$out, $dropped, true];
    }

    /** POST /api/agent/plan: the same plan priced now, for the card that is about to apply it. @return array<string,mixed> */
    public static function reprice(string $tool, array $args): array
    {
        $out = match ($tool) {
            'propose_paper_portfolio' => self::portfolio($args),
            'propose_paper_orders' => self::orders($args),
            'propose_paper_change' => self::change($args),
            'propose_alerts' => self::alerts($args),
            default => throw new HttpError(400, 'Bu türde bir plan yok.'),
        };
        if (isset($out['error'])) {
            // a person reads this on the card: `error` is written for that (see no()), and the model's `hint` stays behind
            $why = array_map(fn($d) => $d['symbol'] . ': ' . $d['reason'], array_slice($out['left_out'] ?? [], 0, 6));
            throw new HttpError(409, (string) $out['error'] . ($why ? ' (' . implode('; ', $why) . ')' : ''));
        }
        return ['plan' => $out['_event']['plan']];
    }

    // ------------------------------------------------------------------ read: the visitor's portfolios
    /** @return array<string,mixed> */
    public static function accounts(): array
    {
        $out = [];
        foreach (PaperController::list()['accounts'] as $a) {
            $out[] = ['id' => $a['id'], 'name' => $a['name'], 'market' => $a['market'], 'currency' => $a['currency'],
                      'value' => round($a['value'], 2), 'return_pct' => round($a['return'] * 100, 2), 'cash' => round($a['cash'], 2),
                      'positions' => count($a['positions']),
                      'largest' => array_map(fn($p) => $p['symbol'] . ' %' . round($p['weight'] * 100, 1), array_slice($a['positions'], 0, 6)),
                      'follows' => $a['model_basket'] ? 'model sepeti (otomatik)' : ($a['strategy_id'] !== null ? 'kayıtlı strateji' : null),
                      'trades' => $a['trade_count'], 'opened' => substr((string) $a['created_at'], 0, 10)];
        }
        return ['count' => count($out), 'most_allowed' => PaperController::MAX_ACCOUNTS, 'accounts' => $out,
                'note' => $out ? 'Sanal portföylerdir: gerçek para yok. Ayrıntı için get_paper_account(account_id).'
                    : 'Kullanıcının henüz sanal portföyü yok; propose_paper_portfolio ile bir tane önerilebilir.'];
    }

    /** @return array<string,mixed> */
    public static function account(mixed $id): array
    {
        $a = self::own($id);
        if (isset($a['error'])) {
            return $a;
        }
        $h = $a['history'] ?? [];
        $bm = array_values(array_filter($h['benchmark'] ?? [], fn($x) => $x !== null));
        $pc = fn($v) => $v === null ? null : round((float) $v * 100, 2);
        return [
            'id' => $a['id'], 'name' => $a['name'], 'market' => $a['market'], 'currency' => $a['currency'], 'opened' => substr((string) $a['created_at'], 0, 10),
            'initial_cash' => $a['initial_cash'], 'value' => round($a['value'], 2), 'return_pct' => $pc($a['return']),
            'benchmark' => $a['benchmark'], 'benchmark_return_pct_same_period' => count($bm) > 1 && $bm[0] > 0 ? $pc($bm[count($bm) - 1] / $bm[0] - 1) : null,
            'cash' => round($a['cash'], 2), 'cash_pct' => $a['value'] > 0 ? round($a['cash'] / $a['value'] * 100, 1) : null,
            'realised_pnl' => round($a['realised'], 2), 'fees_paid' => round($a['fees'], 2), 'fee_bps' => $a['fee_bps'],
            'follows' => $a['model_basket'] ? 'model sepeti (otomatik)' : ($a['strategy_id'] !== null ? 'kayıtlı strateji' : null),
            'positions' => array_map(fn($p) => ['symbol' => $p['symbol'], 'shares' => $p['shares'], 'avg_price' => round($p['avg_price'], 4), 'price' => $p['price'],
                'value' => round($p['value'], 2), 'weight_pct' => round($p['weight'] * 100, 2), 'pnl_pct' => $pc($p['pnl_pct']),
                'day_change_pct' => $pc($p['day_change'])], $a['positions']),
            'trade_count' => $a['trade_count'],
            'last_trades' => array_map(fn($t) => ['at' => substr((string) $t['traded_at'], 0, 16), 'symbol' => $t['symbol'], 'side' => $t['side'],
                'shares' => (float) $t['shares'], 'price' => (float) $t['price'], 'note' => $t['note']], array_slice($a['trades'] ?? [], 0, 10)),
            'note' => 'Sanal portföy; pozisyonlar son kapanışla değerlenir. Değişiklik için propose_paper_orders kullan.',
        ];
    }

    // ------------------------------------------------------------------ read: rank a market's assets
    /**
     * The assets of a market on its newest day, ranked by one of the app's own measures, among
     * those that trade enough. One call, a compact table: what a model needs to pick a basket.
     * @param array<string,mixed> $a @return array<string,mixed>
     */
    public static function rank(array $a): array
    {
        $market = strtolower(trim((string) ($a['market'] ?? 'bist'))) ?: 'bist';
        if (!isset(Markets::ALL[$market])) {
            return ['error' => 'market: bist|crypto|us'];
        }
        $by = (string) ($a['by'] ?? 'composite');
        if (!in_array($by, self::RANK_BY, true)) {
            return ['error' => 'by: ' . implode('|', self::RANK_BY)];
        }
        $limit = max(1, min(40, (int) ($a['limit'] ?? 20)));
        $info = Markets::info($market);
        $last = Markets::lastDay($market);
        if ($last === null) {
            return ['market' => $market, 'available' => false, 'note' => 'Bu piyasa için fiyat verisi yok.'];
        }
        // per source, so every read is a range of the (source, trade_date) index
        $sources = $market === 'bist' ? array_values(array_diff(Markets::sources(), ['instrument', 'crypto', 'us'])) : [$market];
        $rows = [];
        foreach ($sources as $src) {
            foreach (Db::all('SELECT symbol, close, rsi_14, sma_50, sma_200 FROM market_daily WHERE source = ? AND trade_date = ?', [$src, $last]) as $r) {
                $rows[$r['symbol']] = ['symbol' => (string) $r['symbol'], 'close' => (float) $r['close'], 'rsi' => $r['rsi_14'] !== null ? (float) $r['rsi_14'] : null,
                                       'sma50' => $r['sma_50'] !== null ? (float) $r['sma_50'] : null, 'sma200' => $r['sma_200'] !== null ? (float) $r['sma_200'] : null,
                                       'value' => null, 'sd' => null, 'r1m' => null, 'r3m' => null, 'r6m' => null, 'model' => null, 'pos' => 0, 'neg' => 0];
            }
            foreach (Db::all('SELECT symbol, AVG(volume_try) AS v, STDDEV_SAMP(pct_change) AS sd FROM market_daily
                               WHERE source = ? AND trade_date > DATE_SUB(?, INTERVAL 60 DAY) AND trade_date <= ? GROUP BY symbol', [$src, $last, $last]) as $r) {
                if (isset($rows[$r['symbol']])) {
                    $rows[$r['symbol']]['value'] = $r['v'] !== null ? (float) $r['v'] : null;
                    $rows[$r['symbol']]['sd'] = $r['sd'] !== null ? (float) $r['sd'] : null;
                }
            }
        }
        foreach (['r1m' => 30, 'r3m' => 91, 'r6m' => 182] as $key => $days) {
            $ref = null;
            foreach ($sources as $src) {
                $d = Db::one('SELECT MAX(trade_date) AS d FROM market_daily WHERE source = ? AND trade_date <= DATE_SUB(?, INTERVAL ? DAY)', [$src, $last, $days])['d'] ?? null;
                $ref = $d !== null && ($ref === null || (string) $d > $ref) ? (string) $d : $ref;
            }
            foreach ($ref === null ? [] : $sources as $src) {
                foreach (Db::all('SELECT symbol, close FROM market_daily WHERE source = ? AND trade_date = ?', [$src, $ref]) as $r) {
                    if (isset($rows[$r['symbol']]) && (float) $r['close'] > 0) {
                        $rows[$r['symbol']][$key] = $rows[$r['symbol']]['close'] / (float) $r['close'] - 1;
                    }
                }
            }
        }
        // who is ranked: enough traded value, not an index (Bitcoin is a benchmark one can buy), not a coin tied to the dollar, not what the user ruled out
        $minValue = self::numArg($a['min_value'] ?? null) ?? (float) $info['min_value'];
        $exclude = array_values(array_filter(array_map(fn($s) => self::ticker($s), is_array($a['exclude'] ?? null) ? $a['exclude'] : [])));
        $rows = array_filter($rows, fn($r) => $r['close'] > 0 && ($r['value'] ?? 0) >= $minValue && ($market === 'crypto' || $r['symbol'] !== $info['benchmark'])
            && !in_array($r['symbol'], $exclude, true) && !($market === 'crypto' && preg_match(self::STABLE, $r['symbol'])));
        uasort($rows, fn($x, $y) => $y['value'] <=> $x['value']);
        $top = (int) ($a['universe_top'] ?? 0);
        if ($top > 0) {
            $rows = array_slice($rows, 0, max(10, min(600, $top)), true);
        }
        if (!empty($a['above_sma200'])) {
            $rows = array_filter($rows, fn($r) => $r['sma200'] !== null && $r['close'] > $r['sma200']);
        }
        if (!$rows) {
            return ['market' => $market, 'as_of' => $last, 'count' => 0, 'stocks' => [], 'note' => 'Bu süzgeçlerden geçen varlık yok; min_value değerini düşürmeyi dene.'];
        }
        // Borsa İstanbul only: the ranking model's score today (or, where that model was never run, the direction forecast's rank), and KAP news
        $modelName = null;
        $modelDay = null;
        if ($market === 'bist') {
            $p = Db::one('SELECT payload FROM research_results WHERE rkey = ?', ['model_basket']);
            $p = $p ? json_decode((string) $p['payload'], true) : null;
            if (is_array($p['ranks_today'] ?? null) && $p['ranks_today']) {
                $modelName = 'sıralama modeli';
                $modelDay = $p['as_of'] ?? null;
                foreach ($p['ranks_today'] as $sym => $v) {
                    if (isset($rows[$sym]) && is_numeric($v)) {
                        $rows[$sym]['model'] = (float) $v;
                    }
                }
            } else {
                $day = Db::one('SELECT MAX(as_of) AS d FROM forecasts WHERE symbol = ?', [(string) array_key_first($rows)])['d'] ?? null;
                if ($day !== null) {
                    $modelName = 'tahmin modeli (5 seanslık görünümde hisseler arasındaki sıra)';
                    $modelDay = (string) $day;
                    // by the primary key (symbol, as_of), a few hundred symbols at a time: the table has no index on as_of
                    // alone, every forecast run adds a full set of rows, and each row carries a large JSON document
                    foreach (array_chunk(array_map('strval', array_keys($rows)), 200) as $chunk) {
                        $in = implode(',', array_fill(0, count($chunk), '?'));
                        // the 5-session rank by the payload's version (v3 holds [5, 20], v2 [1, 5, 20]); none where v3 has no reliable signal
                        foreach (Db::all('SELECT symbol, ' . AgentTools::forecastRankSql('payload', 5) . ' AS r FROM forecasts WHERE as_of = ? AND symbol IN (' . $in . ')',
                                         [$day, ...$chunk]) as $r) {
                            if (isset($rows[$r['symbol']]) && is_numeric($r['r'])) {
                                $rows[$r['symbol']]['model'] = (float) $r['r'];
                            }
                        }
                    }
                }
            }
            if (in_array($by, ['composite', 'news'], true)) {
                foreach (Db::all('SELECT d.symbol, SUM(s.label = \'positive\') AS pos, SUM(s.label = \'negative\') AS neg FROM disclosures d '
                                 . \FinSent\Sentiment::join('d', true) . ' WHERE d.published_at > DATE_SUB(?, INTERVAL 30 DAY) GROUP BY d.symbol', [$last . ' 23:59:59']) as $r) {
                    if (isset($rows[$r['symbol']])) {
                        $rows[$r['symbol']]['pos'] = (int) $r['pos'];
                        $rows[$r['symbol']]['neg'] = (int) $r['neg'];
                    }
                }
            }
        }
        $hasModel = (bool) array_filter($rows, fn($r) => $r['model'] !== null);
        // a model score that is weeks behind the prices says nothing about today: shown with its date, kept out of the blend
        $modelAge = $modelDay !== null ? (int) floor((strtotime($last) - strtotime((string) $modelDay)) / 86400) : 0;
        $modelStale = $hasModel && $modelAge > ($modelName === 'sıralama modeli' ? 35 : 7);
        if ($by === 'model' && !$hasModel) {
            return ['market' => $market, 'as_of' => $last, 'error' => $market === 'bist' ? 'Bu veritabanında model sıralaması yok; by: composite ya da momentum kullan.'
                : 'Model yalnızca Borsa İstanbul için var; bu piyasada by: composite, momentum, low_volatility ya da liquidity kullan.'];
        }
        if ($by === 'news' && $market !== 'bist') {
            return ['market' => $market, 'error' => 'KAP haberleri yalnızca Borsa İstanbul için var.'];
        }
        // each measure as a place among the ranked (0 = worst, 1 = best); a missing one counts as the middle
        $place = function (callable $of) use ($rows): array {
            $v = array_filter(array_map($of, $rows), fn($x) => $x !== null);
            asort($v);
            $n = count($v);
            $out = [];
            $i = 0;
            foreach ($v as $sym => $_) {
                $out[$sym] = $n > 1 ? $i / ($n - 1) : 0.5;
                $i++;
            }
            return $out;
        };
        $trend = fn($r) => ($r['sma50'] !== null && $r['close'] > $r['sma50'] ? 0.5 : 0.0) + ($r['sma200'] !== null && $r['close'] > $r['sma200'] ? 0.5 : 0.0);
        $parts = ['mom3' => [$place(fn($r) => $r['r3m']), 1.0], 'mom6' => [$place(fn($r) => $r['r6m']), 1.0], 'trend' => [array_map($trend, $rows), 1.0]];
        if ($hasModel && !$modelStale) {
            $parts['model'] = [$place(fn($r) => $r['model']), 2.0];
        }
        if ($market === 'bist') {
            $parts['news'] = [$place(fn($r) => (float) ($r['pos'] - $r['neg'])), 0.5];
        }
        $weightSum = array_sum(array_column($parts, 1));
        foreach ($rows as $sym => &$r) {
            $s = 0.0;
            foreach ($parts as [$p, $w]) {
                $s += $w * ($p[$sym] ?? 0.5);
            }
            $r['score'] = $s / $weightSum;
        }
        unset($r);
        $key = ['composite' => fn($r) => $r['score'], 'model' => fn($r) => $r['model'], 'momentum' => fn($r) => $r['r3m'],
                'low_volatility' => fn($r) => $r['sd'] !== null && $r['sd'] > 0 ? -$r['sd'] : null, 'liquidity' => fn($r) => $r['value'],
                'news' => fn($r) => $r['pos'] - $r['neg'] + $r['pos'] / 1000][$by];
        $ranked = array_filter($rows, fn($r) => $key($r) !== null);
        uasort($ranked, fn($x, $y) => $key($y) <=> $key($x));
        $universe = count($ranked);
        $ranked = array_slice($ranked, 0, $limit, true);
        $titles = [];
        if ($ranked) {
            $in = implode(',', array_fill(0, count($ranked), '?'));
            foreach (Db::all("SELECT symbol, title FROM companies WHERE symbol IN ($in)", array_map('strval', array_keys($ranked))) as $t) {
                $titles[$t['symbol']] = $t['title'] !== null ? mb_substr((string) $t['title'], 0, 32) : null;
            }
        }
        $pc = fn($v, int $d = 1) => $v === null ? null : round($v * 100, $d);
        $price = fn(float $p) => round($p, $p >= 1 ? 2 : max(2, 3 - (int) floor(log10($p))));
        $stocks = [];
        $i = 0;
        foreach ($ranked as $sym => $r) {
            $stocks[] = array_filter([
                'rank' => ++$i, 'symbol' => (string) $sym, 'title' => $titles[$sym] ?? null, 'close' => $price($r['close']), 'score' => (int) round($r['score'] * 100),
                'r1m_pct' => $pc($r['r1m']), 'r3m_pct' => $pc($r['r3m']), 'r6m_pct' => $pc($r['r6m']), 'rsi' => $r['rsi'] !== null ? (int) round($r['rsi']) : null,
                'above_sma200' => $r['sma200'] !== null ? $r['close'] > $r['sma200'] : null, 'daily_vol_pct' => $pc($r['sd'], 2),
                'value_mn' => $r['value'] !== null ? round($r['value'] / 1e6, 1) : null,
                'model_place' => $r['model'] !== null ? (int) round($r['model'] * 100) : null,
                'news_30d' => $market === 'bist' && in_array($by, ['composite', 'news'], true) ? '+' . $r['pos'] . ' / -' . $r['neg'] : null,
            ], fn($x) => $x !== null);
        }
        $how = [
            'composite' => 'Bileşik puan (0-100): ' . ($hasModel && !$modelStale ? "$modelName (iki kat ağırlık), " : '') . '3 ve 6 aylık getiri, fiyatın 50 ve 200 günlük ortalamaya göre yeri'
                . ($market === 'bist' ? ', son 30 günün olumlu ve olumsuz KAP bildirimleri' : '') . '. Her ölçü, sıralanan varlıklar içindeki yerine çevrilip ortalanır.'
                . ($modelStale ? " Model puanı $modelAge gün eski olduğu için puana katılmadı." : ''),
            'model' => "Sıra: $modelName" . ($modelDay ? " ($modelDay)" : '') . '. model_place 100 = en iyi.'
                . ($modelStale ? " Dikkat: model puanı $modelAge gün eski; bugünü anlatmaz, bunu kullanıcıya söyle." : ''),
            'momentum' => 'Sıra: son 3 ayın getirisi (r3m_pct).',
            'low_volatility' => 'Sıra: son 60 günün günlük getiri oynaklığı, en sakin olan önde (daily_vol_pct).',
            'liquidity' => 'Sıra: son 60 günün ortalama günlük işlem hacmi (value_mn, milyon ' . ($info['currency'] === 'TRY' ? 'TL' : 'dolar') . ').',
            'news' => 'Sıra: son 30 günde olumlu bulunan KAP bildirimleri eksi olumsuz bulunanlar.',
        ][$by];
        return [
            'market' => $market, 'as_of' => $last, 'by' => $by, 'ranked_among' => $universe, 'count' => count($stocks),
            'filter' => 'ortalama günlük işlem hacmi en az ' . self::tr($minValue / 1e6, 1) . ' milyon ' . ($info['currency'] === 'TRY' ? 'TL' : 'dolar')
                . ($top > 0 ? "; en çok işlem gören $top varlık" : '') . (!empty($a['above_sma200']) ? '; 200 günlük ortalamanın üstünde' : ''),
            'method' => $how,
            'columns' => 'score: bileşik puan; r1m / r3m / r6m_pct: 1, 3, 6 aylık getiri (%); daily_vol_pct: günlük oynaklık (%); value_mn: ortalama günlük hacim (milyon)'
                . ($hasModel ? '; model_place: modeldeki yeri (100 = en iyi)' . ($modelDay !== null && $modelDay < $last ? ", model tarihi $modelDay (fiyat verisinden eski)" : '') : ''),
            'stocks' => $stocks,
            'limits' => 'Bu bir sıralamadır, getiri sözü değildir: geçmiş getiri ve puan gelecekteki getiriyi garanti etmez. '
                . ($market === 'bist' ? 'İleriye dönük sınanmış tek seçim model sepetidir (get_model_basket); bileşik puan sınanmamış basit bir özettir. ' : 'Bileşik puan sınanmamış basit bir özettir. ')
                . 'Sunarken neye göre sıralandığını söyle; al ya da sat önerisi diye sunma.',
        ];
    }

    // ------------------------------------------------------------------ open a page
    /** @param array<string,mixed> $a @return array<string,mixed> */
    public static function page(array $a): array
    {
        $page = strtolower(trim((string) ($a['page'] ?? '')));
        if (!in_array($page, self::PAGES, true)) {
            return ['error' => 'page: ' . implode('|', self::PAGES)];
        }
        $market = strtolower(trim((string) ($a['market'] ?? '')));
        $market = isset(Markets::ALL[$market]) ? $market : null;
        $hash = "#/$page";
        if ($page === 'hisse' || $page === 'cift') {
            $syms = array_values(array_filter([self::ticker($a['symbol'] ?? null), $page === 'cift' ? self::ticker($a['symbol_b'] ?? null) : null]));
            if (count($syms) < ($page === 'cift' ? 2 : 1)) {
                return ['error' => $page === 'cift' ? 'symbol ve symbol_b gerekli' : 'symbol gerekli'];
            }
            $q = self::quotes($syms);
            foreach ($syms as $s) {
                if (!isset($q[$s])) {
                    return ['error' => "$s uygulamanın verisinde yok"];
                }
            }
            $hash .= '/' . implode('/', $syms);
            $market = $page === 'cift' ? $q[$syms[0]]['market'] : null;        // the chart page finds its market itself
        } elseif ($page === 'fonlar' && is_string($a['fund'] ?? null) && preg_match('/^[A-Za-z0-9]{3}$/', $a['fund'])) {
            $hash .= '/' . strtoupper($a['fund']);
        } elseif ($page === 'portfoy' && is_numeric($a['account_id'] ?? null)) {
            $acc = self::own($a['account_id']);
            if (isset($acc['error'])) {
                return $acc;
            }
            $hash .= '/' . (int) $acc['id'];
            $market = (string) $acc['market'];
        } elseif ($page === 'viop' && is_string($a['symbol'] ?? null) && trim($a['symbol']) !== '') {
            $s = trim($a['symbol']);                                           // the options view, or an underlying (an alias such as BIST30 works)
            if (strtolower($s) === 'opsiyon') {
                $hash .= '/opsiyon';
            } elseif (preg_match('/^[A-Za-z0-9]{1,12}$/', $s)) {
                $hash .= '/' . ViopController::canonical(strtoupper($s));
            }
        } elseif ($page === 'tarayici' && is_array($a['screen'] ?? null) && $a['screen']) {
            try {                                                              // the screener with a screen: checked as the page's own request is
                $q = Screener::query(Screener::fromArgs(array_diff_key($a['screen'], ['from_page' => 1])));   // screen_stocks' own flag is no filter
            } catch (HttpError $e) {
                return ['error' => 'screen: ' . $e->getMessage()];
            }
            $hash .= $q !== '' ? "?$q" : '';
        }
        if (in_array($page, self::BIST_PAGES, true)) {
            $market = null;                                                    // these pages switch to Borsa İstanbul themselves
        }
        return ['ok' => true, 'opened' => $hash, 'note' => 'Sayfa kullanıcının tarayıcısında açılıyor; yanıtında hangi sayfayı açtığını bir cümleyle söyle.',
                '_event' => ['type' => 'nav', 'hash' => $hash, 'market' => $market]];
    }
}
