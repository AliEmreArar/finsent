<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * Companies' financial statements: balance sheet, income statement, cash flow. The tables are
 * filled by pipeline/finsent/financials.py (the host's financials job): Borsa İstanbul from
 * İş Yatırım's tables of the reports filed with KAP, US stocks from SEC EDGAR's XBRL company facts.
 *
 * A period's document holds income-statement and cash-flow lines cumulative from the start of the
 * fiscal year (`months` = 3, 6, 9, 12), as filed; the page computes single quarters from them.
 * Ratios that need a price are computed here from the newest close, so they move with the data
 * version like every kept answer.
 */
final class FinancialsController
{
    /** Periods sent: five years of quarters and the one before them (the first year's single quarters need it). */
    public const MAX_PERIODS = 21;

    public const GROUPS = ['XI_29' => 'Şirket', 'UFRS_K' => 'Banka', 'UFRS' => 'Sigorta şirketi', 'US_GAAP' => 'ABD şirketi (US GAAP)'];
    /**
     * What the summary's equity and net profit are, by layout (financials.py EQUITY_BASIS): companies
     * and US filers give the parent's share; a bank's equity (XVI. ÖZKAYNAKLAR) and an insurer's equity
     * and profit are totals with the minorities' share in them.
     */
    public const BASIS = [
        'XI_29' => ['equity' => 'ana ortaklık payı', 'net' => 'ana ortaklık payı'],
        'US_GAAP' => ['equity' => 'ana ortaklık payı', 'net' => 'ana ortaklık payı'],
        'UFRS_K' => ['equity' => 'toplam özkaynak (azınlık payları dahil)', 'net' => 'ana ortaklık payı'],
        'UFRS' => ['equity' => 'toplam özkaynak (azınlık payları dahil)', 'net' => 'toplam (azınlık payları dahil)'],
    ];
    public const STATEMENTS = ['bs' => 'Bilanço', 'is' => 'Gelir tablosu', 'cf' => 'Nakit akışı', 'ex' => 'Dipnotlar'];

    public const NOTE_BIST = 'Tutarlar şirketlerin KAP\'a bildirdiği finansal raporlardandır (derleyen: İş Yatırım). Gelir tablosu ve nakit akışı '
        . 'yılbaşından itibaren kümülatif raporlanır; çeyreklik değerler ardışık dönemlerin farkıdır. Enflasyon muhasebesi (TMS 29) uygulayan '
        . 'şirketlerde her rapor kendi dönem sonunun satın alma gücüyle yazıldığından çeyrek farkları ve son 12 ay toplamları yaklaşıktır. '
        . 'F/K ve PD/DD son kapanış fiyatı × ödenmiş sermaye (pay başına 1 TL nominal) ile hesaplanır; dönem sonundan sonraki bedelsiz '
        . 'sermaye artırımları bu oranları olduğundan düşük gösterebilir. Yatırım tavsiyesi değildir.';
    public const NOTE_US = 'Tutarlar şirketlerin SEC\'e verdiği 10-Q ve 10-K raporlarının XBRL verisinden, dolar cinsindendir. Mali yıl takvim yılından '
        . 'farklı olabilir; çeyreklik değerler kümülatif rakamların farkıdır (4. çeyrek = yıllık − 9 ay). F/K ve PD/DD son kapanış × dolaşımdaki '
        . 'pay sayısı ile hesaplanır. Yatırım tavsiyesi değildir.';

    /** The summary columns that are numbers (PDO may hand them over as strings). */
    private const NUMBERS = ['revenue_ttm', 'gross_profit_ttm', 'operating_profit_ttm', 'net_profit_ttm', 'ebitda_ttm', 'total_assets', 'equity',
                             'net_debt', 'cash', 'financial_debt', 'paid_capital', 'shares', 'gross_margin', 'net_margin', 'roe'];

    private static function ready(): bool
    {
        try {
            return (bool) Db::one('SELECT 1 FROM financial_summary LIMIT 1');
        } catch (\PDOException) {
            return false;   // the tables are created by the host's first load
        }
    }

    /** GET /api/financials/{symbol} @return array<string,mixed> */
    public static function show(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        if (!self::ready()) {
            throw new HttpError(404, 'Mali tablolar henüz yüklenmedi');
        }
        $summary = Db::one('SELECT * FROM financial_summary WHERE symbol = ?', [$symbol]);
        if (!$summary) {
            throw new HttpError(404, "$symbol için mali tablo yok");
        }
        $group = (string) $summary['fin_group'];
        $rows = Db::all('SELECT period, months, fiscal_year, period_end, items, fetched_at FROM financial_periods
                          WHERE symbol = ? AND fin_group = ? ORDER BY period DESC LIMIT ' . self::MAX_PERIODS, [$symbol, $group]);
        $periods = array_map(fn(array $r) => [
            'period' => (string) $r['period'], 'months' => (int) $r['months'], 'fiscal_year' => (int) $r['fiscal_year'],
            'period_end' => (string) $r['period_end'], 'items' => self::items($r['items']),
        ], $rows);
        $lines = Db::all('SELECT code, statement, depth, label_tr AS label FROM financial_lines WHERE fin_group = ? ORDER BY position', [$group]);
        $price = Db::one('SELECT trade_date, close FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        $numbers = self::numbers($summary);
        $market = (string) $summary['market'];
        return [
            'symbol' => $symbol, 'market' => $market, 'group' => $group, 'group_name' => self::GROUPS[$group] ?? $group,
            'currency' => (string) $summary['currency'], 'as_of' => (string) $summary['period'],
            'basis' => self::BASIS[$group] ?? self::BASIS['XI_29'],
            'fetched_at' => $rows[0]['fetched_at'] ?? null, 'source' => self::source($symbol, $market),
            'summary' => $numbers, 'ratios' => self::ratios($price ? (float) $price['close'] : null, $numbers) + ['price_date' => $price['trade_date'] ?? null],
            'statements' => self::STATEMENTS, 'periods' => $periods, 'lines' => self::usedLines($lines, $periods),
            'note' => $market === 'us' ? self::NOTE_US : self::NOTE_BIST,
        ];
    }

    /**
     * GET /api/financials/{symbol}/ratios: the stock page's key figures (F/K, PD/DD, market value) and whether the
     * statements card has anything to show, without the statements themselves. Every stock page asks for this; the
     * full answer (show) only when its card comes near the screen.
     * @return array<string,mixed>
     */
    public static function ratiosOnly(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        if (!self::ready()) {
            throw new HttpError(404, 'Mali tablolar henüz yüklenmedi');
        }
        $summary = Db::one('SELECT * FROM financial_summary WHERE symbol = ?', [$symbol]);
        if (!$summary) {
            throw new HttpError(404, "$symbol için mali tablo yok");
        }
        $has = (bool) Db::one('SELECT 1 FROM financial_periods WHERE symbol = ? AND fin_group = ? LIMIT 1', [$symbol, (string) $summary['fin_group']]);
        $price = Db::one('SELECT trade_date, close FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$symbol]);
        return [
            'symbol' => $symbol, 'currency' => (string) $summary['currency'], 'as_of' => (string) $summary['period'], 'has_periods' => $has,
            'ratios' => self::ratios($price ? (float) $price['close'] : null, self::numbers($summary)) + ['price_date' => $price['trade_date'] ?? null],
        ];
    }

    /** A stored document: {code: amount}; anything else is an empty one. @return array<string,float> */
    public static function items(mixed $json): array
    {
        $data = is_array($json) ? $json : json_decode((string) $json, true);
        $out = [];
        foreach (is_array($data) ? $data : [] as $code => $v) {
            if (is_numeric($v)) {
                $out[(string) $code] = (float) $v;
            }
        }
        return $out;
    }

    /** @param array<string,mixed> $row @return array<string,mixed> the summary with its figures as numbers */
    public static function numbers(array $row): array
    {
        foreach (self::NUMBERS as $k) {
            $row[$k] = isset($row[$k]) && is_numeric($row[$k]) ? (float) $row[$k] : null;
        }
        return $row;
    }

    /**
     * Price ratios at a price: market value = price × shares (Borsa İstanbul: paid-in capital, one
     * lira nominal a share); P/E over the trailing twelve months' net profit (the parent's share),
     * P/B over the parent's equity (a bank's and an insurer's: the total, `BASIS`). A loss or a negative equity has no ratio (null), not a negative one.
     *
     * @param array<string,mixed> $s the summary row (numbers)
     * @return array{price: ?float, market_cap: ?float, pe: ?float, pb: ?float}
     */
    public static function ratios(?float $price, array $s): array
    {
        $shares = isset($s['shares']) && is_numeric($s['shares']) ? (float) $s['shares'] : null;
        $cap = $price !== null && $price > 0 && $shares !== null && $shares > 0 ? $price * $shares : null;
        $net = isset($s['net_profit_ttm']) && is_numeric($s['net_profit_ttm']) ? (float) $s['net_profit_ttm'] : null;
        $equity = isset($s['equity']) && is_numeric($s['equity']) ? (float) $s['equity'] : null;
        return [
            'price' => $price, 'market_cap' => $cap,
            'pe' => $cap !== null && $net !== null && $net > 0 ? $cap / $net : null,
            'pb' => $cap !== null && $equity !== null && $equity > 0 ? $cap / $equity : null,
        ];
    }

    /**
     * The lines that have a figure in at least one of the periods sent: half of a layout's lines are
     * empty for any one company, and the page would only hide them.
     *
     * @param list<array<string,mixed>> $lines @param list<array<string,mixed>> $periods
     * @return list<array<string,mixed>>
     */
    public static function usedLines(array $lines, array $periods): array
    {
        $have = [];
        foreach ($periods as $p) {
            foreach ($p['items'] ?? [] as $code => $v) {
                if ($v !== null && (float) $v != 0.0) {
                    $have[(string) $code] = true;
                }
            }
        }
        $out = [];
        foreach ($lines as $l) {
            if (isset($have[(string) $l['code']])) {
                $out[] = ['code' => (string) $l['code'], 'statement' => (string) $l['statement'], 'depth' => (int) $l['depth'], 'label' => (string) $l['label']];
            }
        }
        return $out;
    }

    /**
     * A line of a document by its code, or the first of "code|code" that the document has. The
     * serving copy leaves zeros out, so a company that does not split its net profit into the
     * parent's and the minorities' share (3Z is 0 at İş Yatırım, the figure is in 3L) has no 3Z:
     * '3Z|3L' then reads the total, as financials.py's `_first` does for the summary.
     *
     * @param array<string,mixed> $items
     */
    public static function pick(array $items, string $codes): ?float
    {
        foreach (explode('|', $codes) as $code) {
            if (isset($items[$code]) && is_numeric($items[$code])) {
                return (float) $items[$code];
            }
        }
        return null;
    }

    /**
     * One quarter of a cumulative line: the period's figure less the one three months earlier in the
     * same fiscal year (the first quarter is its own). Null when either is missing. `$code` may name
     * alternatives ("3Z|3L", `pick`).
     *
     * @param array<string,array<string,mixed>> $byKey periods keyed "fiscal_year-months"
     */
    public static function quarter(array $byKey, int $fiscalYear, int $months, string $code): ?float
    {
        $now = self::pick($byKey["$fiscalYear-$months"]['items'] ?? [], $code);
        if ($now === null) {
            return null;
        }
        if ($months <= 3) {
            return $now;
        }
        $before = self::pick($byKey["$fiscalYear-" . ($months - 3)]['items'] ?? [], $code);
        return $before === null ? null : $now - $before;
    }

    /** Where the figures come from, with a link a reader can follow. @return array{name: string, url: string} */
    public static function source(string $symbol, string $market): array
    {
        if ($market === 'us') {
            return ['name' => 'SEC EDGAR (10-Q / 10-K XBRL)',
                    'url' => 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&type=10-&CIK=' . rawurlencode($symbol)];
        }
        return ['name' => 'KAP finansal raporları · İş Yatırım',
                'url' => 'https://www.isyatirim.com.tr/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx?hisse=' . rawurlencode($symbol)];
    }
}
