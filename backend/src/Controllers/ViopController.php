<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * VİOP, Borsa İstanbul's futures and options market, end of day. The tables are filled by
 * pipeline/finsent/viop.py (the host's viop job, weekdays 20:25 and 21:55) from the exchange's
 * public daily bulletin: viop_assets holds one row per underlying per session (nearest and next
 * standard futures, the spot behind the basis, totals over all futures and options), viop_futures
 * every futures series of every session, viop_options the option series with open interest or
 * volume of the two newest sessions. Every ratio is a fraction and is computed there; this class
 * reads by index, casts and groups.
 *
 * Both answers are the same for every visitor and are kept until the next data version, so they
 * read no clock: days to expiry are the bulletin's own, and `current` compares the underlying's
 * last session with the newest session in the table.
 */
final class ViopController
{
    public const NOTE = 'VİOP verileri Borsa İstanbul\'un her işlem günü akşam yayımladığı günlük bültenden gelir; gün sonu verisidir, seans içinde değişmez. Uzlaşma fiyatı seansın son 10 dakikasındaki işlemlerin ağırlıklı ortalamasıdır; işlem olmayan sözleşmede önceki günün fiyatı ya da Borsa\'nın teorik fiyatıdır. Akşam seansında (19:00–23:00) yapılan işlemler ertesi işlem gününe yazılır. Bilgi amaçlıdır, yatırım tavsiyesi değildir.';
    public const RISK = 'Vadeli işlemler ve opsiyonlar kaldıraçlıdır: sözleşme tutarının yalnızca bir bölümü teminat olarak yatırılır, bu yüzden dayanaktaki küçük bir hareket teminata göre büyük kâr ya da zarar demektir. Vadelide zarar yatırılan teminatı aşabilir; opsiyon alan ödediği primi tamamen kaybedebilir, opsiyon satanın zararı aldığı primi çok aşabilir. Bilgi amaçlıdır, yatırım tavsiyesi değildir.';
    public const SOURCE = ['name' => 'Borsa İstanbul VİOP günlük bülteni', 'url' => 'https://www.borsaistanbul.com/veriler/vadeli-islem-ve-opsiyon-piyasasi-verileri'];
    /** The underlyings whose standard futures curve the overview carries. */
    public const CURVES = ['USDTRY', 'XU030', 'XAUTRY', 'XAUUSD', 'XAGUSD'];
    /** The main contracts, in the order the page and the assistant show them. */
    public const MAIN = ['XU030', 'XLBNK', 'USDTRY', 'EURTRY', 'XAUTRY', 'XAUUSD', 'XAGUSD'];
    /** Sessions of an underlying's history sent, a hard cap (about two years). */
    public const HISTORY = 520;
    /** Names people and the app use for an underlying, to its key in the tables (stock renames as akd.PRICE_RENAMES). */
    public const ALIASES = ['BIST30' => 'XU030', 'XU30' => 'XU030', 'DOLAR' => 'USDTRY', 'USD' => 'USDTRY', 'USDTL' => 'USDTRY',
        'EURO' => 'EURTRY', 'EUR' => 'EURTRY', 'AVRO' => 'EURTRY', 'ALTIN' => 'XAUTRY', 'GRAMALTIN' => 'XAUTRY', 'ONS' => 'XAUUSD',
        'ONSALTIN' => 'XAUUSD', 'GUMUS' => 'XAGUSD', 'KOZAL' => 'TRALT', 'KOZAA' => 'TRMET'];

    /** Every viop_assets column but the loader's digest, in the order of schema.sql (ASSET_TYPES has the same keys). */
    private const ASSET_COLS = 'asset, trade_date, grp, name, quote, size, near_code, near_month, near_expiry, near_days, near_settle, near_chg, '
        . 'near_volume, near_value_tl, near_oi, near_oi_change, notional_tl, next_code, next_month, next_expiry, next_settle, spot, spot_src, basis, '
        . 'carry, cal_carry, fut_series, fut_traded, fut_volume, fut_value_tl, fut_oi, fut_oi_change, opt_series, opt_traded, opt_with_oi, call_volume, '
        . 'put_volume, call_oi, put_oi, opt_premium_tl, pc_oi, pc_volume, opt_expiry, call_top_strike, put_top_strike, updated_at';
    /** The viop_futures columns of one series (the key's asset and trade_date are known to the caller). */
    private const FUTURES_COLS = 'code, contract_month, expiry, days, tenor, flex, adj, settle, prev_settle, chg, low, high, volume, trades, value_tl, '
        . 'oi, oi_change, basis, carry, cal_carry';
    private const HISTORY_COLS = ['date', 'near_code', 'near_settle', 'near_chg', 'spot', 'basis', 'carry', 'cal_carry', 'fut_oi', 'fut_oi_change', 'fut_value_tl', 'pc_oi'];

    /** What each column is in JSON: s text (dates included), f number, i whole number, b true/false. */
    private const ASSET_TYPES = [
        'asset' => 's', 'trade_date' => 's', 'grp' => 's', 'name' => 's', 'quote' => 's', 'size' => 'f',
        'near_code' => 's', 'near_month' => 's', 'near_expiry' => 's', 'near_days' => 'i', 'near_settle' => 'f', 'near_chg' => 'f',
        'near_volume' => 'i', 'near_value_tl' => 'f', 'near_oi' => 'i', 'near_oi_change' => 'i', 'notional_tl' => 'f',
        'next_code' => 's', 'next_month' => 's', 'next_expiry' => 's', 'next_settle' => 'f',
        'spot' => 'f', 'spot_src' => 's', 'basis' => 'f', 'carry' => 'f', 'cal_carry' => 'f',
        'fut_series' => 'i', 'fut_traded' => 'i', 'fut_volume' => 'i', 'fut_value_tl' => 'f', 'fut_oi' => 'i', 'fut_oi_change' => 'i',
        'opt_series' => 'i', 'opt_traded' => 'i', 'opt_with_oi' => 'i', 'call_volume' => 'i', 'put_volume' => 'i', 'call_oi' => 'i', 'put_oi' => 'i',
        'opt_premium_tl' => 'f', 'pc_oi' => 'f', 'pc_volume' => 'f', 'opt_expiry' => 's', 'call_top_strike' => 'f', 'put_top_strike' => 'f',
        'updated_at' => 's',
    ];
    private const FUTURES_TYPES = [
        'code' => 's', 'contract_month' => 's', 'expiry' => 's', 'days' => 'i', 'tenor' => 'i', 'flex' => 'b', 'adj' => 'i',
        'settle' => 'f', 'prev_settle' => 'f', 'chg' => 'f', 'low' => 'f', 'high' => 'f', 'volume' => 'i', 'trades' => 'i', 'value_tl' => 'f',
        'oi' => 'i', 'oi_change' => 'i', 'basis' => 'f', 'carry' => 'f', 'cal_carry' => 'f',
    ];
    private const SIDE_TYPES = ['code' => 's', 'flex' => 'b', 'settle' => 'f', 'prev_settle' => 'f', 'volume' => 'i', 'oi' => 'i', 'oi_change' => 'i', 'premium_tl' => 'f'];
    /** The asset columns the market's totals add up (the two in TL are amounts, the rest counts). */
    private const TOTALS = ['fut_series' => 'i', 'fut_traded' => 'i', 'fut_volume' => 'i', 'fut_value_tl' => 'f', 'fut_oi' => 'i', 'fut_oi_change' => 'i',
                            'opt_series' => 'i', 'opt_traded' => 'i', 'opt_with_oi' => 'i', 'opt_premium_tl' => 'f', 'call_oi' => 'i', 'put_oi' => 'i'];

    /** GET /api/viop: the newest session, every underlying, the totals and five futures curves. @return array<string,mixed> */
    public static function overview(): array
    {
        $asOf = self::asOf();
        if ($asOf === null) {
            return ['ready' => false];
        }
        $assets = array_map([self::class, 'assetRow'],
            Db::all('SELECT ' . self::ASSET_COLS . ' FROM viop_assets WHERE trade_date = ? ORDER BY fut_value_tl DESC, asset', [$asOf]));
        $curves = array_fill_keys(self::CURVES, []);
        $marks = implode(',', array_fill(0, count(self::CURVES), '?'));
        $rows = Db::all("SELECT asset, code, contract_month, expiry, days, tenor, settle, chg, volume, oi, oi_change, basis, carry, cal_carry
                           FROM viop_futures WHERE asset IN ($marks) AND trade_date = ? AND tenor IS NOT NULL ORDER BY asset, expiry",
                        [...self::CURVES, $asOf]);
        foreach ($rows as $r) {
            $key = (string) $r['asset'];
            if (isset($curves[$key])) {
                $curves[$key][] = self::futuresRow($r);       // the asset is the key: futuresRow leaves it out
            }
        }
        $updated = null;
        foreach ($assets as $a) {
            if (($a['updated_at'] ?? null) !== null && ($updated === null || strcmp($a['updated_at'], $updated) > 0)) {
                $updated = $a['updated_at'];
            }
        }
        return ['ready' => true, 'as_of' => $asOf, 'updated_at' => $updated, 'totals' => self::totals($assets), 'assets' => $assets,
                'curves' => $curves, 'source' => self::SOURCE, 'note' => self::NOTE, 'risk' => self::RISK];
    }

    /**
     * GET /api/viop/{symbol}: one underlying (an alias such as BIST30 or DOLAR works) on its last session: its
     * row, every futures series, the option chain when the options of that session are kept, and its history.
     * @return array<string,mixed>
     */
    public static function show(string $symbol): array
    {
        $a = self::canonical(Http::symbol($symbol));
        $asOf = self::asOf();
        if ($asOf === null) {
            throw new HttpError(404, 'VİOP verisi henüz yüklenmedi');
        }
        $row = Db::one('SELECT ' . self::ASSET_COLS . ' FROM viop_assets WHERE asset = ? ORDER BY trade_date DESC LIMIT 1', [$a]);
        if (!$row) {
            throw new HttpError(404, "$a için VİOP sözleşmesi yok");
        }
        $asset = self::assetRow($row);
        $last = (string) $asset['trade_date'];
        $past = Db::all('SELECT trade_date, near_code, near_settle, near_chg, spot, basis, carry, cal_carry, fut_oi, fut_oi_change, fut_value_tl, pc_oi
                           FROM viop_assets WHERE asset = ? ORDER BY trade_date DESC LIMIT ' . self::HISTORY, [$a]);
        $futures = array_map([self::class, 'futuresRow'],
            Db::all('SELECT ' . self::FUTURES_COLS . ' FROM viop_futures WHERE asset = ? AND trade_date = ? ORDER BY flex, expiry, code', [$a, $last]));
        $options = null;
        $kept = Db::one('SELECT MAX(trade_date) AS d FROM viop_options WHERE asset = ?', [$a]);
        if (($kept['d'] ?? null) !== null && substr((string) $kept['d'], 0, 10) === $last) {
            $rows = Db::all('SELECT code, expiry, days, cp, strike, flex, adj, settle, prev_settle, volume, premium_tl, oi, oi_change
                               FROM viop_options WHERE asset = ? AND trade_date = ? ORDER BY expiry, strike, cp, code', [$a, $last]);
            if ($rows) {
                $options = ['day' => $last, 'expiries' => self::chain($rows)];
            }
        }
        $history = self::history($past);
        return ['ready' => true, 'as_of' => $asOf, 'last_day' => $last, 'current' => $last === $asOf, 'asset' => $asset, 'futures' => $futures,
                'options' => $options, 'history' => $history, 'rolls' => self::rolls($history['rows']),
                'source' => self::SOURCE, 'note' => self::NOTE, 'risk' => self::RISK];
    }

    /** An underlying's key from what was asked (already through Http::symbol): an alias becomes its key. */
    public static function canonical(string $s): string
    {
        $s = strtoupper(trim($s));
        return self::ALIASES[$s] ?? $s;
    }

    /** A number, or null for null, '', text that is not a number, and NAN or INF (json_encode refuses those). */
    public static function num(mixed $v): ?float
    {
        if (is_int($v) || is_float($v) || (is_string($v) && is_numeric($v))) {
            $f = (float) $v;
            return is_finite($f) ? $f : null;
        }
        return null;
    }

    /** A whole number, or null as num() gives it. */
    public static function int(mixed $v): ?int
    {
        if (is_int($v)) {
            return $v;
        }
        $f = self::num($v);
        return $f === null || abs($f) >= 9.0e18 ? null : (int) round($f);
    }

    /** @param array<string,mixed> $r a viop_assets row @return array<string,mixed> its columns with their JSON types, in table order */
    public static function assetRow(array $r): array
    {
        return self::cast($r, self::ASSET_TYPES);
    }

    /** @param array<string,mixed> $r a viop_futures row (or part of one) @return array<string,mixed> typed, `flex` a bool */
    public static function futuresRow(array $r): array
    {
        return self::cast($r, self::FUTURES_TYPES);
    }

    /**
     * One side (call or put) of a strike in the chain: {code, flex, settle, prev_settle, volume, oi, oi_change, premium_tl}.
     * @param array<string,mixed> $r a viop_options row @return array<string,mixed>
     */
    public static function optionSide(array $r): array
    {
        $side = self::cast($r, self::SIDE_TYPES, true);
        if ($side['flex'] === null) {
            $side['flex'] = str_starts_with((string) $side['code'], 'TM_');
        }
        return $side;
    }

    /**
     * The option rows of one session as a chain: by expiry (ascending), then by strike (ascending), with the call
     * and the put of a strike side by side. Flexible (TM_) series of the same expiry and strike sit with the
     * standard ones; when two series fall on one place the one with more open interest stays. The totals of an
     * expiry count every row.
     *
     * @param list<array<string,mixed>> $rows viop_options rows
     * @return list<array<string,mixed>>
     */
    public static function chain(array $rows): array
    {
        $by = [];
        foreach ($rows as $r) {
            $expiry = (string) ($r['expiry'] ?? '');
            $strike = self::num($r['strike'] ?? null);
            $cp = strtoupper((string) ($r['cp'] ?? ''));
            if ($expiry === '' || $strike === null || ($cp !== 'C' && $cp !== 'P')) {
                continue;
            }
            $side = self::optionSide($r);
            $e = $by[$expiry] ?? ['expiry' => $expiry, 'days' => null, 'flex_only' => true, 'series' => 0, 'traded' => 0,
                                  'call_oi' => 0, 'put_oi' => 0, 'call_volume' => 0, 'put_volume' => 0, 'strikes' => []];
            $e['days'] ??= self::int($r['days'] ?? null);
            $e['flex_only'] = $e['flex_only'] && $side['flex'];
            $e['series']++;
            $e['traded'] += ($side['volume'] ?? 0) > 0 ? 1 : 0;
            $which = $cp === 'C' ? 'call' : 'put';
            $e[$which . '_oi'] += $side['oi'] ?? 0;
            $e[$which . '_volume'] += $side['volume'] ?? 0;
            $k = sprintf('%.8F', $strike);
            $place = $e['strikes'][$k] ?? ['strike' => $strike, 'call' => null, 'put' => null];
            $old = $place[$which];
            if ($old === null || ($side['oi'] ?? 0) > ($old['oi'] ?? 0) || (($side['oi'] ?? 0) === ($old['oi'] ?? 0) && $old['flex'] && !$side['flex'])) {
                $place[$which] = $side;
            }
            $e['strikes'][$k] = $place;
            $by[$expiry] = $e;
        }
        ksort($by, SORT_STRING);
        $out = [];
        foreach ($by as $e) {
            $strikes = array_values($e['strikes']);
            usort($strikes, fn(array $x, array $y) => $x['strike'] <=> $y['strike']);
            $e['strikes'] = $strikes;
            $out[] = $e;
        }
        return $out;
    }

    /**
     * The sessions on which the nearest contract changed (the roll), from history rows oldest first: either the
     * rows of history() or table rows with trade_date and near_code. A session without a nearest contract is
     * skipped: the next one is compared with the last one that had one. Codes are compared without the Nn of an
     * adjusted series (contract()): after a corporate action the exchange swaps F_BIMAS0625 for F_BIMAS0625N1,
     * the same expiry, and the jump that day is the adjustment, not the gap between two expiries.
     *
     * @param list<array<mixed>> $rows
     * @return list<string>
     */
    public static function rolls(array $rows): array
    {
        $out = [];
        $prev = null;
        foreach ($rows as $r) {
            [$day, $code] = array_is_list($r) ? [$r[0] ?? null, $r[1] ?? null] : [$r['date'] ?? $r['trade_date'] ?? null, $r['near_code'] ?? null];
            if ($code === null || $code === '') {
                continue;
            }
            $contract = self::contract((string) $code);
            if ($prev !== null && $contract !== $prev) {
                $out[] = (string) $day;
            }
            $prev = $contract;
        }
        return $out;
    }

    /**
     * A series code without the Nn the exchange appends to a series it adjusted after a corporate action
     * (F_BIMAS0625N1 → F_BIMAS0625). Only an N after the four digits of a contract month counts, so a root that
     * ends in N keeps it (F_AKSEN0124 stays as it is).
     */
    public static function contract(string $code): string
    {
        return (string) preg_replace('/(?<=\d{4})N\d+$/', '', $code);
    }

    /**
     * An underlying's sessions as columns and rows, oldest first.
     * @param list<array<string,mixed>> $rows viop_assets rows, newest first
     * @return array{columns: list<string>, rows: list<list<mixed>>}
     */
    public static function history(array $rows): array
    {
        $out = [];
        foreach (array_reverse($rows) as $r) {
            $row = [];
            foreach (self::HISTORY_COLS as $c) {
                $row[] = $c === 'date' ? self::one($r['trade_date'] ?? $r['date'] ?? null, 's') : self::one($r[$c] ?? null, self::ASSET_TYPES[$c]);
            }
            $out[] = $row;
        }
        return ['columns' => self::HISTORY_COLS, 'rows' => $out];
    }

    /**
     * The market's totals on a session: sums over the underlyings' rows, and how many underlyings there are.
     * @param list<array<string,mixed>> $assets @return array<string,int|float>
     */
    public static function totals(array $assets): array
    {
        $t = ['assets' => count($assets)];
        foreach (self::TOTALS as $k => $type) {
            $sum = 0.0;
            foreach ($assets as $a) {
                $sum += self::num($a[$k] ?? null) ?? 0.0;
            }
            $t[$k] = $type === 'i' ? (int) round($sum) : round($sum, 2);
        }
        return $t;
    }

    /**
     * The newest session in the tables, or null when nothing is loaded yet. Only a missing table means that (the
     * host's first load creates the tables): any other database error is an error, so that a lost connection
     * never becomes a kept "not loaded".
     *
     * @param (callable(): ?array<string,mixed>)|null $one reads {d}; the database by default
     */
    public static function asOf(?callable $one = null): ?string
    {
        $one ??= fn(): ?array => Db::one('SELECT MAX(trade_date) AS d FROM viop_assets');
        try {
            $row = $one();
        } catch (\PDOException $e) {
            if (!LiveController::missingTable($e)) {
                throw $e;
            }
            return null;
        }
        $d = is_array($row) ? ($row['d'] ?? null) : null;
        return $d === null || $d === '' ? null : substr((string) $d, 0, 10);
    }

    /**
     * The columns of `$types` that `$r` has (all of them with `$all`, null when missing), each as its JSON type.
     * @param array<string,mixed> $r @param array<string,string> $types @return array<string,mixed>
     */
    private static function cast(array $r, array $types, bool $all = false): array
    {
        $out = [];
        foreach ($types as $k => $type) {
            if ($all || array_key_exists($k, $r)) {
                $out[$k] = self::one($r[$k] ?? null, $type);
            }
        }
        return $out;
    }

    private static function one(mixed $v, string $type): mixed
    {
        if ($v === null) {
            return null;
        }
        return match ($type) {
            'f' => self::num($v),
            'i' => self::int($v),
            'b' => is_bool($v) ? $v : (bool) self::int($v),
            default => (string) $v,
        };
    }
}
