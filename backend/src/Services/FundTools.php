<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Controllers\FundController;
use FinSent\HttpError;

/**
 * The assistant's view of the fund data: the same figures the Funds pages show, cut down to what a
 * model needs (short rows, rounded numbers, the unit in the key name). Percentages are percent.
 */
final class FundTools
{
    private const RULES = 'Holdings come from each fund\'s newest portfolio report (month end; week end for hedge funds) and are days to weeks old: '
        . 'say the report period, the portfolio today may differ. days_of_traded_value = position / the stock\'s typical daily traded value (above 1 is heavy). '
        . 'custody_pct = the fund\'s share of the stock\'s lots in custody. fund_crowded = over 30 % of the stock\'s custody is with investment funds; '
        . 'that group trailed the average by 26 points in the September-October 2026 sell-off (one event). Past returns say nothing certain about the future. '
        . 'A money-flow figure that is null means the company leaves those lines of its reports blank: say it is not reported, never that it was zero. '
        . 'lots_change_pct compares two reports with the earlier lots restated for bonus issues and splits in between, so it is a real change in the position. '
        . 'Short positions and borrowed shares are not in the holdings. Funds sold only to qualified investors (most hedge funds) need not publish a portfolio report. '
        . 'Describe and compare; do not tell the user to buy, sell or hold. '
        . 'Returns come from the fund\'s unit price: after its management fee, before withholding tax (stopaj); fees, settlement days (valör) and tax rates are not in this data.';

    private static function r(mixed $v, int $d = 1): ?float
    {
        return $v === null || $v === '' ? null : round((float) $v, $d);
    }

    /** @param array<string,mixed> $f a row of the funds table */
    private static function brief(array $f): array
    {
        $has = ($f['period'] ?? null) !== null;
        return array_filter([
            'code' => $f['code'], 'name' => $f['name'], 'type' => $f['umbrella'] ?? null, 'company' => $f['founder'] ?? null,
            'size_try' => self::r($f['nav'] ?? null, 0), 'return_1m_pct' => self::r($f['r1m'] ?? null), 'return_3m_pct' => self::r($f['r3m'] ?? null),
            'return_1y_pct' => self::r($f['r1y'] ?? null), 'tefas_risk_1_to_7' => isset($f['risk']) ? (int) $f['risk'] : null,
            'report_period' => $f['period'] ?? null, 'bist_equity_pct' => $has ? self::r($f['equity_pct'] ?? null) : null,
            'stocks' => $has ? (int) ($f['n_stocks'] ?? 0) : null, 'top5_pct' => $has ? self::r($f['top5_pct'] ?? null) : null,
            'days_of_traded_value_avg' => self::r($f['liq_days'] ?? null, 2), 'pct_in_positions_over_one_day' => self::r($f['illiquid_pct'] ?? null),
            'pct_in_fund_crowded_stocks' => self::r($f['dense_pct'] ?? null), 'largest_custody_pct' => self::r($f['max_custody_pct'] ?? null, 2),
            'portfolio_known' => $has,
            'portfolio_is_old' => $has && $f['period'] < FundController::currentFrom() ? 'this is the fund\'s last report; it has not filed since, so it is not the fund today' : null,
            'newest_month_report' => ($f['report_status'] ?? null) === 'read' ? null : (self::WHY_NO_REPORT[$f['report_status'] ?? ''] ?? null),
        ], fn($v) => $v !== null);
    }

    /** funds.report_status in words: why the newest month's portfolio of a fund is not here. */
    private const WHY_NO_REPORT = [
        'unread' => 'filed on KAP, but the file could not be read (unknown layout or a scanned PDF)',
        'exempt' => 'the fund filed a note instead of a report: funds sold only to qualified investors are exempt from publishing a portfolio report, so its holdings are not public',
        'no_file' => 'filed on KAP without an attached file',
        'pending' => 'filed on KAP, not downloaded yet',
        'skipped' => 'filed on KAP; not downloaded on purpose: a fund type that holds no shares (money market, bonds, FX, gold, fund of funds)',
        'not_filed' => 'no portfolio report was filed on KAP for the newest month',
    ];

    /** @return array<string,mixed> */
    public static function overview(): array
    {
        $d = FundController::overview();
        if (!($d['ready'] ?? false)) {
            return ['error' => 'fund data is not loaded yet'];
        }
        $pos = fn(array $x) => ['fund' => $x['code'], 'company' => $x['founder'], 'symbol' => $x['symbol'], 'weight_in_fund_pct' => self::r($x['pct_total']),
                                'value_try' => self::r($x['value'], 0), 'custody_pct' => self::r($x['custody_pct'], 2), 'days_of_traded_value' => self::r($x['days_adv'], 2)];
        $flow = fn(array $x) => ['fund' => $x['code'], 'name' => $x['name'], 'size_try' => self::r($x['nav'], 0), 'net_flow_try' => self::r($x['net'], 0), 'return_1m_pct' => self::r($x['r1m'])];
        $chg = fn(array $x) => ['symbol' => $x['symbol'], 'change_value_try' => self::r($x['change_value'], 0), 'lots_change_pct' => self::r($x['change_pct'], 0),
                                'funds_adding' => $x['adding'], 'funds_cutting' => $x['cutting']];
        return [
            'rules' => self::RULES,
            'funds_in_returns_table' => (int) $d['totals']['funds'], 'funds_with_portfolio_read' => (int) $d['totals']['reported'],
            'newest_report_period' => $d['periods'][0]['period'] ?? null, 'returns_as_of' => $d['totals']['returns_as_of'],
            'size_of_read_funds_try' => self::r($d['totals']['nav'], 0), 'in_bist_shares_try' => self::r($d['totals']['equity'], 0),
            'most_held_stocks' => array_map(fn($x) => ['symbol' => $x['symbol'], 'funds' => (int) $x['funds'], 'value_try' => self::r($x['value'], 0),
                'read_funds_share_of_custody_pct' => self::r($x['custody_pct'], 2), 'all_investment_funds_share_of_custody_pct' => self::r($x['funds_line_pct'])], array_slice($d['stocks'], 0, 15)),
            'largest_single_fund_shares_of_custody' => array_map($pos, array_slice($d['crowded'], 0, 10)),
            'largest_positions_against_traded_value' => array_map($pos, array_slice($d['illiquid'], 0, 10)),
            'largest_inflows' => array_map($flow, array_values(array_filter($d['inflows'], fn($x) => (float) $x['net'] > 0))),
            'largest_outflows' => array_map($flow, array_values(array_filter($d['outflows'], fn($x) => (float) $x['net'] < 0))),
            'added_between_last_two_reports' => $d['changes'] ? array_map($chg, array_slice($d['changes']['added'], 0, 10)) : 'only one report per fund is loaded',
            'cut_between_last_two_reports' => $d['changes'] ? array_map($chg, array_slice($d['changes']['cut'], 0, 10)) : 'only one report per fund is loaded',
            'median_returns_by_type' => array_map(fn($x) => ['type' => $x['umbrella'], 'funds' => (int) $x['n'], 'portfolio_read' => (int) $x['reported'],
                'return_1m_pct' => self::r($x['r1m']), 'return_3m_pct' => self::r($x['r3m']), 'return_1y_pct' => self::r($x['r1y'])], $d['types']),
            'companies_by_bist_equity' => array_map(fn($x) => ['company' => $x['founder'], 'funds' => (int) $x['funds'], 'size_try' => self::r($x['nav'], 0),
                'in_bist_shares_try' => self::r($x['equity'], 0), 'net_flow_try' => self::r($x['net_flow'], 0)], array_slice($d['managers'], 0, 15)),
        ];
    }

    /** @param array<string,mixed> $a @return array<string,mixed> */
    public static function search(array $a): array
    {
        $limit = max(1, min(40, (int) ($a['limit'] ?? 15)));
        $d = FundController::search([
            'q' => isset($a['query']) ? (string) $a['query'] : null, 'type_like' => isset($a['type']) ? (string) $a['type'] : null,
            'held' => (bool) ($a['with_holdings'] ?? true), 'sort' => (string) ($a['sort'] ?? 'nav'), 'dir' => (string) ($a['direction'] ?? 'desc'), 'limit' => $limit,
        ]);
        if (!($d['ready'] ?? false)) {
            return ['error' => 'fund data is not loaded yet'];
        }
        return ['rules' => self::RULES, 'matching' => $d['total'], 'shown' => count($d['rows']), 'funds' => array_map([self::class, 'brief'], $d['rows'])];
    }

    /** @return array<string,mixed> */
    public static function fund(string $code): array
    {
        try {
            $d = FundController::show($code);
        } catch (HttpError $e) {
            return ['error' => $e->getMessage()];
        }
        $f = $d['fund'];
        $tr = array_values(array_filter($d['holdings'], fn($h) => $h['kind'] === 'tr' && (float) $h['pct_total'] >= 0.005));
        $out = self::brief($f) + [
            'rules' => self::RULES, 'report_end' => $f['period_end'], 'report_kind' => $f['period_kind'], 'previous_report' => $d['prev_period'],
            'returns_pct' => ['1m' => self::r($f['r1m']), '3m' => self::r($f['r3m']), '6m' => self::r($f['r6m']), 'ytd' => self::r($f['rytd']),
                              '1y' => self::r($f['r1y']), '3y' => self::r($f['r3y']), '5y' => self::r($f['r5y'])],
            'type_median_returns_pct' => $d['peers'] ? ['funds' => (int) $d['peers']['n'], '1m' => self::r($d['peers']['r1m']), '3m' => self::r($d['peers']['r3m']),
                                                         '1y' => self::r($d['peers']['r1y'])] : null,
            'rank_by_1y_return_in_type' => $d['rank_1y'] ? ((int) $d['rank_1y']['better'] + 1) . ' of ' . (int) $d['rank_1y']['n'] : null,
            'money_in_try' => self::r($f['inflow'], 0), 'money_out_try' => self::r($f['outflow'], 0),
            'foreign_equity_pct' => self::r($f['foreign_pct']), 'top1_pct' => self::r($f['top1_pct']),
            'holdings' => array_map(fn($h) => array_filter(['symbol' => $h['symbol'], 'weight_pct' => self::r($h['pct_total'], 2), 'value_try' => self::r($h['value'], 0),
                'lots_change_pct' => array_key_exists('change_pct', $h) ? ($h['change_pct'] === null ? ((float) ($h['prev_nominal'] ?? 0) > 0 ? null : 'new') : self::r($h['change_pct'], 0)) : null,
                'days_of_traded_value' => self::r($h['days_adv'], 2), 'custody_pct' => self::r($h['custody_pct'], 2),
                'fund_crowded' => $h['funds_line_pct'] !== null && (float) $h['funds_line_pct'] > FundController::DENSE_PCT ? true : null], fn($v) => $v !== null), array_slice($tr, 0, 30)),
            'holdings_not_listed' => max(0, count($tr) - 30),
            'positions_closed_since_previous_report' => array_map(fn($x) => ['symbol' => $x['symbol'], 'weight_was_pct' => self::r($x['pct_total'], 2)],
                array_slice(array_values(array_filter($d['exited'], fn($x) => $x['kind'] === 'tr')), 0, 15)),
            'asset_mix_pct' => array_map(fn($x) => [$x['class'] => self::r($x['pct'])], array_slice($d['assets'], 0, 8)),
        ];
        if (!($out['portfolio_known'] ?? false)) {
            $out['note'] = 'No portfolio is loaded for this fund; newest_month_report says why. Only its returns are known.';
        }
        return $out;
    }

    /** @return array<string,mixed> */
    public static function holders(string $symbol): array
    {
        try {
            $d = FundController::stock($symbol);
        } catch (HttpError $e) {
            return ['error' => $e->getMessage()];
        }
        return [
            'rules' => self::RULES, 'symbol' => $symbol, 'funds_holding' => $d['totals']['funds'], 'value_try' => self::r($d['totals']['value'], 0),
            'read_funds_share_of_custody_pct' => self::r($d['totals']['custody_pct'], 2),
            'all_investment_funds_share_of_custody_pct' => self::r($d['totals']['funds_line_pct']),
            'fund_crowded' => $d['totals']['funds_line_pct'] !== null && (float) $d['totals']['funds_line_pct'] > FundController::DENSE_PCT,
            'funds' => array_map(fn($x) => array_filter(['fund' => $x['code'], 'name' => $x['name'], 'company' => $x['founder'], 'report_period' => $x['period'],
                'weight_in_fund_pct' => self::r($x['pct_total'], 2), 'value_try' => self::r($x['value'], 0), 'custody_pct' => self::r($x['custody_pct'], 2),
                'days_of_traded_value' => self::r($x['days_adv'], 2), 'lots_change_pct' => $x['is_new'] ? 'new' : self::r($x['change_pct'], 0)], fn($v) => $v !== null),
                array_slice($d['funds'], 0, 25)),
            'funds_not_listed' => max(0, count($d['funds']) - 25),
            'left_since_previous_report' => array_map(fn($x) => ['fund' => $x['code'], 'name' => $x['name'], 'value_was_try' => self::r($x['value'], 0)], array_slice($d['exited'], 0, 15)),
            // not in the totals above: these funds have not filed since, so what they hold today is unknown
            'in_last_reports_of_funds_that_stopped_reporting' => array_map(fn($x) => array_filter(['fund' => $x['code'], 'name' => $x['name'], 'company' => $x['founder'],
                'last_report_end' => $x['period_end'], 'weight_in_fund_pct' => self::r($x['pct_total'], 2), 'value_then_try' => self::r($x['value'], 0),
                'custody_pct_then' => self::r($x['custody_pct'], 2), 'days_of_traded_value_then' => self::r($x['days_adv'], 1)], fn($v) => $v !== null),
                array_slice($d['old_reports'], 0, 12)),
        ];
    }

    /** @return array<string,mixed> */
    public static function company(string $name): array
    {
        $found = FundController::findFounders($name);
        if (!$found) {
            return ['error' => "no portfolio management company matches \"$name\" among the funds whose reports were read"];
        }
        if (count($found) > 1 && mb_strtolower((string) $found[0]['founder']) !== mb_strtolower(trim($name))) {
            $exact = array_values(array_filter($found, fn($x) => $x['founder_key'] === strtolower(trim($name))));
            if (!$exact) {
                return ['several_match' => array_map(fn($x) => ['company' => $x['founder'], 'funds' => (int) $x['funds'], 'size_try' => self::r($x['nav'], 0)], $found),
                        'note' => 'Ask again with the full name of the one meant.'];
            }
            $found = $exact;
        }
        $d = FundController::founder((string) $found[0]['founder_key']);
        return [
            'rules' => self::RULES, 'company' => $d['founder'], 'funds' => $d['totals']['funds'], 'funds_with_current_portfolio' => $d['totals']['reported'],
            'funds_with_only_an_old_report' => $d['totals']['old_reports'],
            'figures_below_are_from' => $d['totals']['from_old_reports']
                ? 'the funds\' LAST reports (newest: ' . $d['totals']['old_period'] . '); none of them has filed since. Say so; this is not what they hold today.'
                : 'the current reports',
            'size_try' => self::r($d['totals']['nav'], 0), 'in_bist_shares_try' => self::r($d['totals']['equity'], 0),
            'stocks_held' => $d['totals']['stocks'],
            'its_funds' => array_map([self::class, 'brief'], array_slice($d['funds'], 0, 25)),
            'held_together' => array_map(fn($h) => array_filter(['symbol' => $h['symbol'], 'funds' => (int) $h['funds'], 'value_try' => self::r($h['value'], 0),
                'share_of_its_equity_book_pct' => self::r($h['share_pct']), 'custody_pct' => self::r($h['custody_pct'], 2),
                'days_of_traded_value' => self::r($h['days_adv'], 2),
                'fund_crowded' => $h['funds_line_pct'] !== null && (float) $h['funds_line_pct'] > FundController::DENSE_PCT ? true : null], fn($v) => $v !== null),
                array_slice($d['holdings'], 0, 30)),
        ];
    }

    /** @param list<mixed> $items @return array<string,mixed> */
    public static function basket(array $items): array
    {
        try {
            $d = FundController::analyse($items);
        } catch (HttpError $e) {
            return ['error' => $e->getMessage()];
        }
        $t = $d['totals'];
        return [
            'rules' => self::RULES,
            'funds' => array_map(fn($x) => ['fund' => $x['code'], 'name' => $x['name'], 'weight_pct' => self::r($x['weight']), 'portfolio_known' => $x['has_report'],
                'bist_equity_pct' => self::r($x['equity_pct']), 'return_1m_pct' => self::r($x['r1m']), 'return_1y_pct' => self::r($x['r1y'])], $d['funds']),
            'weight_of_funds_with_known_portfolio_pct' => self::r($d['covered_pct']),
            'basket' => ['bist_equity_pct' => self::r($t['equity_pct']), 'foreign_equity_pct' => self::r($t['foreign_pct']), 'stocks' => $t['stocks'],
                         'largest_stock_pct' => self::r($t['top1_pct']), 'top5_pct' => self::r($t['top5_pct']), 'stocks_in_more_than_one_fund' => $t['shared_stocks'],
                         'pct_in_positions_over_one_day_of_traded_value' => self::r($t['illiquid_pct']), 'pct_in_fund_crowded_stocks' => self::r($t['dense_pct']),
                         'average_tefas_risk_1_to_7' => self::r($t['risk'])],
            'blended_past_returns_pct' => array_map(fn($x) => self::r($x['value']), $d['returns']),
            'largest_exposures' => array_map(fn($x) => array_filter(['symbol' => $x['symbol'], 'foreign' => $x['kind'] !== 'tr' ? true : null, 'basket_weight_pct' => self::r($x['weight'], 2),
                'funds' => $x['funds'], 'fund_crowded' => $x['dense'] ? true : null], fn($v) => $v !== null), array_slice($d['exposure'], 0, 20)),
            'overlap_between_funds_pct' => array_map(fn($o) => [$o['a'] . ' & ' . $o['b'] => self::r($o['pct'])], $d['overlap']),
        ];
    }
}
