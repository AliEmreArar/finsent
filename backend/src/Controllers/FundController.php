<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * Investment funds: what each fund holds, how it did, how concentrated and how liquid it is.
 * The tables are filled by pipeline/finsent/funds.py from KAP's monthly portfolio reports and the
 * public TEFAS returns table. Weights are percent of a fund's total value, returns are percent.
 * Every aggregate uses each fund's own newest report, so funds that file late are not dropped.
 */
final class FundController
{
    public const NOTE = 'Fon portföyleri, fonların KAP\'a bildirdiği Portföy Dağılım Raporlarından okunur. Rapor dönem sonunu gösterir '
        . 've izleyen günlerde yayımlanır; bugünkü portföy farklı olabilir. Getiriler TEFAS\'ın yayımladığı tablodandır. '
        . 'Bilgi amaçlıdır, yatırım tavsiyesi değildir.';

    /** A stock with this much of its custody in investment funds counts as crowded (the custody study's top band). */
    public const DENSE_PCT = 30.0;
    public const MAX_BASKET = 12;
    /** The largest weight a basket item may carry (weights are on any scale; a sum of a dozen of these stays finite). */
    public const MAX_WEIGHT = 1e9;

    /** Sortable columns of the fund table: request name => SQL expression. */
    private const SORTS = [
        'nav' => 'f.nav', 'r1m' => 'f.r1m', 'r3m' => 'f.r3m', 'r6m' => 'f.r6m', 'rytd' => 'f.rytd', 'r1y' => 'f.r1y', 'r3y' => 'f.r3y',
        'equity' => 'f.equity_pct', 'stocks' => 'f.n_stocks', 'top5' => 'f.top5_pct', 'liq' => 'f.liq_days', 'illiquid' => 'f.illiquid_pct',
        'dense' => 'f.dense_pct', 'custody' => 'f.max_custody_pct', 'risk' => 'f.risk',
        'flow' => self::NET_FLOW, 'code' => 'f.code', 'name' => 'f.name',
    ];
    /** Money in minus money out; NULL (unknown, sorted last) for a fund whose report leaves both lines blank. */
    private const NET_FLOW = '(CASE WHEN f.inflow IS NULL AND f.outflow IS NULL THEN NULL ELSE COALESCE(f.inflow, 0) - COALESCE(f.outflow, 0) END)';
    private const LIST_COLS = 'f.code, f.name, f.umbrella, f.risk, f.on_tefas, f.founder, f.founder_key, f.r1m, f.r3m, f.r6m, f.rytd, f.r1y,
        f.r3y, f.r5y, f.period, f.period_end, f.period_kind, f.report_status, f.nav, f.inflow, f.outflow, f.equity_pct, f.foreign_pct, f.n_stocks, f.top1_pct,
        f.top5_pct, f.liq_days, f.illiquid_pct, f.dense_pct, f.max_custody_pct';
    /** Holdings of each fund's own newest report, however old it is (one fund's page, a basket the user picked). */
    private const HELD_ANY = 'FROM fund_holdings h JOIN funds f ON f.code = h.code AND f.period = h.period';
    /** Days after a month ends in which its reports are still arriving (the filing window plus two days to load them). */
    private const FILING_DAYS = 16;
    private static ?string $current = null;
    /** The report before a fund's newest one (NULL when only one is loaded). */
    private const PREV = '(SELECT MAX(m.period) FROM fund_monthly m WHERE m.code = f.code AND m.period < f.period)';

    private static function ready(): bool
    {
        try {
            return (bool) Db::one('SELECT 1 FROM funds LIMIT 1');
        } catch (\PDOException) {
            return false;   // tables are created by the first pipeline load
        }
    }

    public static function code(string $value): string
    {
        $c = strtoupper(trim($value));
        if (!preg_match('/^[A-Z0-9]{3}$/', $c)) {
            throw new HttpError(400, 'geçersiz fon kodu');
        }
        return $c;
    }

    /** The newest report month loaded (the month funds.report_status speaks about); null before any report is. */
    private static function newestPeriod(): ?string
    {
        return self::newest(array_column(Db::all('SELECT DISTINCT period FROM funds WHERE period IS NOT NULL'), 'period'));
    }

    /**
     * The newest of the loaded report months that can be one: none after this month in Istanbul. A report dated
     * later is a misprint that got through (one fund's November file printed "KASIM-2027"); taken for the newest
     * month it would make every other fund's report look out of date. Such a fund still shows its own report.
     *
     * @param list<mixed> $periods
     */
    public static function newest(array $periods, ?\DateTimeImmutable $now = null): ?string
    {
        $limit = ($now ?? new \DateTimeImmutable('now'))->setTimezone(new \DateTimeZone('Europe/Istanbul'))->format('Y-m');
        $months = array_filter($periods, fn($p) => is_string($p) && preg_match('/^\d{4}-(0[1-9]|1[0-2])$/', $p) && $p <= $limit);
        return $months ? max($months) : null;
    }

    /**
     * The oldest report month that still counts as a fund's current portfolio. While the newest month is
     * being filed (its reports arrive in the first two weeks of the next month) that is the month before
     * it; afterwards only the newest month. A fund that stopped reporting keeps its last portfolio on its
     * own page, dated, and drops out of every market-wide total.
     */
    public static function freshFrom(?string $newest, ?\DateTimeImmutable $today = null): ?string
    {
        if ($newest === null || !preg_match('/^\d{4}-(0[1-9]|1[0-2])$/', $newest)) {
            return null;
        }
        $first = new \DateTimeImmutable($newest . '-01');
        $closes = $first->modify('first day of next month')->modify('+' . (self::FILING_DAYS - 1) . ' days');
        return ($today ?? new \DateTimeImmutable('today')) <= $closes ? $first->modify('-1 month')->format('Y-m') : $newest;
    }

    /** freshFrom() for the loaded data and today's date; "9999-99" (nothing is current) before any report is loaded. */
    public static function currentFrom(): string
    {
        return self::$current ??= self::freshFrom(self::newestPeriod()) ?? '9999-99';
    }

    /** Holdings of each fund's own newest report, for the funds whose report is current. */
    private static function held(): string
    {
        return self::HELD_ANY . " AND f.period >= '" . self::currentFrom() . "'";     // a month string checked by freshFrom()
    }

    /** GET /api/funds: the market-wide view. @return array<string,mixed> */
    public static function overview(): array
    {
        if (!self::ready()) {
            return ['ready' => false];
        }
        $held = self::held();
        $from = self::currentFrom();
        // sizes and counts are of the funds whose report is current; an older last report is not today's fund
        $totals = Db::one('SELECT COUNT(*) AS funds, SUM(period >= ?) AS reported, SUM(CASE WHEN period >= ? THEN nav END) AS nav,
                                  SUM(CASE WHEN period >= ? THEN nav * equity_pct / 100 END) AS equity,
                                  SUM(period < ?) AS stale, MAX(returns_as_of) AS returns_as_of FROM funds', [$from, $from, $from, $from]);
        $periods = Db::all('SELECT period, COUNT(*) AS funds FROM funds WHERE period >= ? GROUP BY period ORDER BY period DESC LIMIT 4', [$from]);
        $stocks = Db::all("SELECT h.symbol, c.title, COUNT(*) AS funds, SUM(h.value) AS value, SUM(h.nominal) AS nominal,
                                  SUM(h.custody_pct) AS custody_pct, MAX(h.funds_line_pct) AS funds_line_pct, MAX(h.adv) AS adv
                             $held LEFT JOIN companies c ON c.symbol = h.symbol
                            WHERE h.kind = 'tr' GROUP BY h.symbol, c.title ORDER BY value DESC LIMIT 25");
        // a share above the whole custody is a misread count, not the largest holder (the pipeline leaves such shares blank)
        $crowded = Db::all("SELECT h.code, f.name, f.founder, h.symbol, h.value, h.pct_total, h.days_adv, h.custody_pct, h.funds_line_pct
                              $held WHERE h.kind = 'tr' AND h.custody_pct IS NOT NULL AND h.custody_pct <= 100 ORDER BY h.custody_pct DESC LIMIT 15");
        $illiquid = Db::all("SELECT h.code, f.name, f.founder, h.symbol, h.value, h.pct_total, h.days_adv, h.custody_pct
                               $held WHERE h.kind = 'tr' AND h.days_adv IS NOT NULL AND h.pct_total >= 2 ORDER BY h.days_adv DESC LIMIT 15");
        // net_flow stays NULL for a company whose reports leave the flow lines blank: unknown, not zero
        $managers = Db::all('SELECT founder_key, MAX(founder) AS founder, COUNT(*) AS funds, SUM(nav) AS nav,
                                    SUM(nav * equity_pct / 100) AS equity, SUM(' . self::NET_FLOW . ') AS net_flow
                               FROM funds f WHERE founder_key IS NOT NULL AND founder_key <> "" AND period >= ?
                              GROUP BY founder_key ORDER BY equity DESC LIMIT 60', [$from]);
        $flow = fn(string $dir) => Db::all(
            'SELECT code, name, founder, nav, inflow, outflow, (COALESCE(inflow, 0) - COALESCE(outflow, 0)) AS net, r1m, period_kind
               FROM funds WHERE period >= ? AND nav > 0 AND (inflow IS NOT NULL OR outflow IS NOT NULL)
              ORDER BY net ' . $dir . ' LIMIT 8', [$from]);
        $types = Db::all('SELECT p.umbrella, p.n, p.r1m, p.r3m, p.r6m, p.rytd, p.r1y, p.r3y,
                                 (SELECT COUNT(*) FROM funds f WHERE f.umbrella = p.umbrella AND f.period >= ?) AS reported
                            FROM fund_peers p ORDER BY p.n DESC', [$from]);
        return ['ready' => true, 'totals' => $totals, 'periods' => $periods, 'current_from' => $from, 'stocks' => $stocks, 'crowded' => $crowded,
                'illiquid' => $illiquid, 'managers' => $managers, 'inflows' => $flow('DESC'), 'outflows' => $flow('ASC'),
                'types' => $types, 'changes' => self::changes(), 'dense_pct' => self::DENSE_PCT, 'note' => self::NOTE];
    }

    /**
     * What the funds added and cut between their two newest reports, per stock, valued at the newest
     * report's price. Lot counts are restated in today's shares (fund_holdings.adj): a bonus issue
     * between the two reports multiplies every holder's lots and is not a purchase. A fund's line
     * with adj 0 (a value read from the wrong column: lots worth nothing at the close) says nothing
     * about what it bought, so that fund is left out of the stock's sums. Null while no fund has two
     * reports loaded.
     * @return array<string,mixed>|null
     */
    private static function changes(): ?array
    {
        $prev = self::PREV;
        $rows = Db::all(
            "SELECT h.symbol, h.code,
                    SUM(CASE WHEN h.period = f.period THEN h.nominal * COALESCE(h.adj, 1) ELSE 0 END) AS now_nominal,
                    SUM(CASE WHEN h.period = f.period THEN h.value ELSE 0 END) AS now_value,
                    SUM(CASE WHEN h.period <> f.period THEN h.nominal * COALESCE(h.adj, 1) ELSE 0 END) AS prev_nominal,
                    SUM(CASE WHEN h.period <> f.period THEN h.value ELSE 0 END) AS prev_value
               FROM fund_holdings h JOIN funds f ON f.code = h.code
              WHERE h.kind = 'tr' AND f.period >= ? AND $prev IS NOT NULL AND h.period IN (f.period, $prev)
              GROUP BY h.symbol, h.code
             HAVING SUM(CASE WHEN h.adj = 0 THEN 1 ELSE 0 END) = 0", [self::currentFrom()]);
        if (!$rows) {
            return null;
        }
        return self::summariseChanges($rows);
    }

    /**
     * @param list<array<string,mixed>> $rows one row per (stock, fund): nominal and value in the fund's newest and previous report
     * @return array<string,mixed> the stocks most added and most cut, by the value of the change
     */
    public static function summariseChanges(array $rows, int $top = 12): array
    {
        $by = [];
        $funds = [];
        foreach ($rows as $r) {
            $s = (string) $r['symbol'];
            $now = (float) $r['now_nominal'];
            $was = (float) $r['prev_nominal'];
            $by[$s] ??= ['symbol' => $s, 'nominal' => 0.0, 'prev_nominal' => 0.0, 'value' => 0.0, 'prev_value' => 0.0, 'adding' => 0, 'cutting' => 0];
            $by[$s]['nominal'] += $now;
            $by[$s]['prev_nominal'] += $was;
            $by[$s]['value'] += (float) $r['now_value'];
            $by[$s]['prev_value'] += (float) $r['prev_value'];
            $by[$s]['adding'] += $now > $was ? 1 : 0;
            $by[$s]['cutting'] += $now < $was ? 1 : 0;
            $funds[(string) $r['code']] = true;
        }
        $out = [];
        foreach ($by as $x) {
            // one price for the change: the newest report's, or the previous one's when everything was sold
            $price = $x['nominal'] > 0 ? $x['value'] / $x['nominal'] : ($x['prev_nominal'] > 0 ? $x['prev_value'] / $x['prev_nominal'] : 0.0);
            $x['change_nominal'] = $x['nominal'] - $x['prev_nominal'];
            $x['change_value'] = $x['change_nominal'] * $price;
            $x['change_pct'] = $x['prev_nominal'] > 0 ? $x['change_nominal'] / $x['prev_nominal'] * 100 : null;
            $out[] = $x;
        }
        usort($out, fn($a, $b) => $b['change_value'] <=> $a['change_value']);
        $added = array_values(array_filter(array_slice($out, 0, $top), fn($x) => $x['change_value'] > 0));
        $cut = array_values(array_filter(array_slice(array_reverse($out), 0, $top), fn($x) => $x['change_value'] < 0));
        return ['funds' => count($funds), 'added' => $added, 'cut' => $cut];
    }

    /** GET /api/funds/list?q=&type=&founder=&held=1&sort=&dir=&limit=: the fund table. @return array<string,mixed> */
    public static function list(): array
    {
        return self::search(['q' => Http::query('q'), 'type' => Http::query('type'), 'founder' => Http::query('founder'),
                             'held' => Http::query('held') === '1', 'sort' => Http::query('sort', 'nav'), 'dir' => Http::query('dir', 'desc'),
                             'limit' => Http::intQuery('limit', 200, 1, 2500)]);
    }

    /**
     * @param array{q?:?string,type?:?string,type_like?:?string,founder?:?string,held?:bool,sort?:?string,dir?:?string,limit?:int} $p
     * @return array<string,mixed>
     */
    public static function search(array $p): array
    {
        if (!self::ready()) {
            return ['ready' => false, 'rows' => [], 'total' => 0, 'types' => []];
        }
        $where = ['1 = 1'];
        $params = [];
        $q = $p['q'] ?? null;
        if ($q !== null && $q !== '') {
            $like = '%' . addcslashes(mb_substr($q, 0, 60), '%_\\') . '%';
            $where[] = '(f.code LIKE ? OR f.name LIKE ? OR f.founder LIKE ?)';
            array_push($params, addcslashes(mb_substr($q, 0, 3), '%_\\') . '%', $like, $like);
        }
        if (($p['type'] ?? null) !== null && $p['type'] !== '') {
            $where[] = 'f.umbrella = ?';
            $params[] = $p['type'];
        }
        if (($p['type_like'] ?? null) !== null && $p['type_like'] !== '') {      // "Hisse Senedi" for "Hisse Senedi Şemsiye Fonu"
            $where[] = 'f.umbrella LIKE ?';
            $params[] = '%' . addcslashes(mb_substr((string) $p['type_like'], 0, 40), '%_\\') . '%';
        }
        if (($p['founder'] ?? null) !== null && $p['founder'] !== '') {
            $where[] = 'f.founder_key = ?';
            $params[] = $p['founder'];
        }
        if ($p['held'] ?? false) {                       // funds whose portfolio is known and current
            $where[] = 'f.period >= ?';
            $params[] = self::currentFrom();
        }
        $sort = self::SORTS[(string) ($p['sort'] ?? 'nav')] ?? self::SORTS['nav'];
        $dir = strtolower((string) ($p['dir'] ?? 'desc')) === 'asc' ? 'ASC' : 'DESC';
        $limit = max(1, min(2500, (int) ($p['limit'] ?? 200)));
        $cond = implode(' AND ', $where);
        $rows = Db::all('SELECT ' . self::LIST_COLS . " FROM funds f WHERE $cond ORDER BY ($sort IS NULL), $sort $dir, f.code LIMIT $limit", $params);
        $total = Db::one("SELECT COUNT(*) AS n FROM funds f WHERE $cond", $params);
        $types = Db::all('SELECT umbrella, COUNT(*) AS n, SUM(period IS NOT NULL) AS reported FROM funds
                           WHERE umbrella IS NOT NULL AND umbrella <> "" GROUP BY umbrella ORDER BY n DESC');
        return ['ready' => true, 'rows' => $rows, 'total' => (int) ($total['n'] ?? 0), 'types' => $types, 'current_from' => self::currentFrom()];
    }

    /** GET /api/funds/{code}: one fund. @return array<string,mixed> */
    public static function show(string $code): array
    {
        $code = self::code($code);
        if (!self::ready()) {
            throw new HttpError(404, 'Fon verisi henüz yüklenmedi');
        }
        $f = Db::one('SELECT * FROM funds WHERE code = ?', [$code]);
        if (!$f) {
            throw new HttpError(404, "$code kodlu fon bulunamadı");
        }
        $monthly = Db::all('SELECT * FROM fund_monthly WHERE code = ? ORDER BY period', [$code]);
        $holdings = [];
        $exited = [];
        $assets = [];
        $prevPeriod = null;
        if ($f['period'] !== null) {
            $prevPeriod = Db::one('SELECT MAX(period) AS p FROM fund_monthly WHERE code = ? AND period < ?', [$code, $f['period']])['p'] ?? null;
            $holdings = Db::all('SELECT h.kind, h.symbol, COALESCE(c.title, h.name) AS title, h.nominal, h.value, h.pct_total, h.adv, h.days_adv,
                                        h.custody_pct, h.funds_line_pct, h.adj
                                   FROM fund_holdings h LEFT JOIN companies c ON c.symbol = h.symbol AND h.kind = "tr"
                                  WHERE h.code = ? AND h.period = ? ORDER BY h.value DESC', [$code, $f['period']]);
            if ($prevPeriod !== null) {
                $before = [];
                foreach (Db::all('SELECT kind, symbol, name, nominal, value, pct_total, adj FROM fund_holdings WHERE code = ? AND period = ?', [$code, $prevPeriod]) as $p) {
                    $before[$p['kind'] . '|' . $p['symbol']] = $p;
                }
                foreach ($holdings as &$h) {
                    $key = $h['kind'] . '|' . $h['symbol'];
                    // the previous lots in this report's shares: a bonus issue in between is not a purchase
                    $restate = isset($before[$key]) ? self::restate($before[$key]['adj'] ?? null, $h['adj'] ?? null) : 1.0;
                    $was = isset($before[$key]) ? (float) $before[$key]['nominal'] * $restate : 0.0;
                    $h['prev_nominal'] = $was;
                    $h['restated'] = abs($restate - 1.0) > 0.001 ? $restate : null;
                    $h['change_pct'] = $was > 0 ? ((float) $h['nominal'] - $was) / $was * 100 : null;      // null: a new position
                    if (self::misread($h['adj'] ?? null) || (isset($before[$key]) && self::misread($before[$key]['adj'] ?? null))) {
                        $h['change_pct'] = null;            // a line read from the wrong columns: no change to tell ("–", not "yeni")
                        $h['restated'] = null;
                    }
                    unset($before[$key]);
                }
                unset($h);
                $exited = array_values($before);
                usort($exited, fn($a, $b) => (float) $b['value'] <=> (float) $a['value']);
            }
            $assets = Db::all('SELECT class, pct FROM fund_assets WHERE code = ? AND period = ? ORDER BY pct DESC', [$code, $f['period']]);
        }
        $peers = $f['umbrella'] ? Db::one('SELECT * FROM fund_peers WHERE umbrella = ?', [$f['umbrella']]) : null;
        $rank = null;
        if ($f['umbrella'] && $f['r1y'] !== null) {
            $rank = Db::one('SELECT COUNT(*) AS n, SUM(r1y > ?) AS better FROM funds WHERE umbrella = ? AND r1y IS NOT NULL', [$f['r1y'], $f['umbrella']]);
        }
        return ['fund' => $f, 'monthly' => $monthly, 'prev_period' => $prevPeriod, 'holdings' => $holdings, 'exited' => $exited,
                'assets' => $assets, 'peers' => $peers, 'rank_1y' => $rank, 'newest_period' => self::newestPeriod(),
                'current_from' => self::currentFrom(), 'dense_pct' => self::DENSE_PCT, 'note' => self::NOTE];
    }

    /**
     * The factor that puts a lot count of an earlier report into the shares of a later one, from the
     * two reports' fund_holdings.adj (each restates its own lots in today's shares; unknown counts as 1).
     */
    public static function restate(mixed $earlier, mixed $later): float
    {
        $a = $earlier === null || (float) $earlier <= 0 ? 1.0 : (float) $earlier;
        $b = $later === null || (float) $later <= 0 ? 1.0 : (float) $later;
        return $a / $b;
    }

    /** A holding whose value was read from the wrong columns (fund_holdings.adj 0): its lots say nothing about a change. */
    public static function misread(mixed $adj): bool
    {
        return $adj !== null && $adj !== '' && (float) $adj == 0.0;
    }

    /** GET /api/funds/stock/{symbol}: the funds that hold a stock. @return array<string,mixed> */
    public static function stock(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        if (!self::ready()) {
            throw new HttpError(404, 'Fon verisi henüz yüklenmedi');
        }
        $prev = self::PREV;
        $rows = Db::all(
            "SELECT h.code, f.name, f.founder, f.founder_key, f.umbrella, f.nav, h.period, h.nominal, h.value, h.pct_total, h.days_adv,
                    h.custody_pct, h.funds_line_pct, $prev AS prev_period,
                    (SELECT p.nominal * COALESCE(p.adj, 1) / COALESCE(NULLIF(h.adj, 0), 1) FROM fund_holdings p
                      WHERE p.code = h.code AND p.symbol = h.symbol AND p.kind = h.kind AND p.period = $prev) AS prev_nominal,
                    h.adj, (SELECT p.adj FROM fund_holdings p
                             WHERE p.code = h.code AND p.symbol = h.symbol AND p.kind = h.kind AND p.period = $prev) AS prev_adj
               " . self::held() . " WHERE h.kind = 'tr' AND h.symbol = ? ORDER BY h.value DESC", [$symbol]);
        foreach ($rows as &$r) {
            $was = $r['prev_nominal'] !== null ? (float) $r['prev_nominal'] : ($r['prev_period'] !== null ? 0.0 : null);
            $r['change_pct'] = $was === null ? null : ($was > 0 ? ((float) $r['nominal'] - $was) / $was * 100 : null);
            $r['is_new'] = $was === 0.0;
            if (self::misread($r['adj']) || self::misread($r['prev_adj'])) {      // read from the wrong columns: neither new nor changed
                [$r['change_pct'], $r['is_new']] = [null, false];
            }
            unset($r['adj'], $r['prev_adj']);
        }
        unset($r);
        $exited = Db::all(
            "SELECT p.code, f.name, f.founder, p.nominal, p.value, p.period
               FROM fund_holdings p JOIN funds f ON f.code = p.code
              WHERE p.kind = 'tr' AND p.symbol = ? AND f.period >= ? AND p.period = $prev
                AND NOT EXISTS (SELECT 1 FROM fund_holdings n WHERE n.code = p.code AND n.symbol = p.symbol AND n.kind = p.kind AND n.period = f.period)
              ORDER BY p.value DESC", [$symbol, self::currentFrom()]);
        // Funds that stopped reporting: what their last report showed in this stock. Not in the totals: the
        // position may be gone, and their custody share is against the custody of that date.
        $old = Db::all(
            'SELECT h.code, f.name, f.founder, f.founder_key, h.period, f.period_end, h.nominal, h.value, h.pct_total, h.days_adv, h.custody_pct
               ' . self::HELD_ANY . " WHERE h.kind = 'tr' AND h.symbol = ? AND f.period < ? ORDER BY h.value DESC LIMIT 30", [$symbol, self::currentFrom()]);
        $sum = fn(string $k) => array_sum(array_map(fn($r) => (float) ($r[$k] ?? 0), $rows));
        $line = array_filter(array_column($rows, 'funds_line_pct'), fn($v) => $v !== null);
        return ['symbol' => $symbol, 'funds' => $rows, 'exited' => $exited, 'old_reports' => $old,
                'totals' => ['funds' => count($rows), 'value' => $sum('value'), 'nominal' => $sum('nominal'), 'custody_pct' => $rows ? $sum('custody_pct') : null,
                             'funds_line_pct' => $line ? (float) max($line) : null],
                'dense_pct' => self::DENSE_PCT, 'note' => self::NOTE];
    }

    /**
     * Management companies whose name contains the text, largest first (for the assistant: "Ak", "azimut").
     * @return list<array<string,mixed>>
     */
    public static function findFounders(string $name): array
    {
        if (!self::ready() || trim($name) === '') {
            return [];
        }
        $like = '%' . addcslashes(mb_substr(trim($name), 0, 60), '%_\\') . '%';
        return Db::all('SELECT founder_key, MAX(founder) AS founder, COUNT(*) AS funds, SUM(nav) AS nav FROM funds
                         WHERE founder_key IS NOT NULL AND founder_key <> "" AND (founder LIKE ? OR founder_key LIKE ?)
                         GROUP BY founder_key ORDER BY nav DESC LIMIT 8', [$like, $like]);
    }

    /** GET /api/funds/founder/{key}: one management company's funds and what they hold together. @return array<string,mixed> */
    public static function founder(string $key): array
    {
        $key = strtolower(trim($key));
        if (!preg_match('/^[a-z0-9-]{1,80}$/', $key) || !self::ready()) {
            throw new HttpError(404, 'portföy yönetim şirketi bulunamadı');
        }
        $funds = Db::all('SELECT ' . self::LIST_COLS . ' FROM funds f WHERE f.founder_key = ? ORDER BY (f.nav IS NULL), f.nav DESC', [$key]);
        if (!$funds) {
            throw new HttpError(404, 'portföy yönetim şirketi bulunamadı');
        }
        $from = self::currentFrom();
        $current = array_values(array_filter($funds, fn($f) => ($f['period'] ?? null) !== null && $f['period'] >= $from));
        $old = array_values(array_filter($funds, fn($f) => ($f['period'] ?? null) !== null && $f['period'] < $from));
        // The company's current reports. A company none of whose funds reports any more is shown through
        // its last reports, and the page says which month they are from.
        $join = $current || !$old ? self::held() : self::HELD_ANY;
        $holdings = Db::all(
            "SELECT h.symbol, c.title, COUNT(*) AS funds, SUM(h.value) AS value, SUM(h.nominal) AS nominal, SUM(h.custody_pct) AS custody_pct,
                    MAX(h.funds_line_pct) AS funds_line_pct, MAX(h.adv) AS adv
               $join LEFT JOIN companies c ON c.symbol = h.symbol
              WHERE h.kind = 'tr' AND f.founder_key = ? GROUP BY h.symbol, c.title ORDER BY value DESC LIMIT 80", [$key]);
        // the whole listed-share book, not only the 80 largest lines shown
        $book = Db::one("SELECT SUM(h.value) AS value, COUNT(DISTINCT h.symbol) AS stocks $join WHERE h.kind = 'tr' AND f.founder_key = ?", [$key]);
        $equity = (float) ($book['value'] ?? 0);
        foreach ($holdings as &$h) {
            $h['share_pct'] = $equity > 0 ? (float) $h['value'] / $equity * 100 : null;  // of the company's listed-share book
            $h['days_adv'] = $h['adv'] !== null && (float) $h['adv'] > 0 ? (float) $h['value'] / (float) $h['adv'] : null;
        }
        unset($h);
        $shown = $current ?: $old;                                                        // the funds the figures below are about
        $nav = array_sum(array_map(fn($f) => (float) ($f['nav'] ?? 0), $shown));
        return ['key' => $key, 'founder' => $funds[0]['founder'], 'funds' => $funds, 'holdings' => $holdings,
                'totals' => ['funds' => count($funds), 'reported' => count($current), 'old_reports' => count($old),
                             'old_period' => $old ? max(array_column($old, 'period')) : null, 'from_old_reports' => !$current && (bool) $old,
                             'nav' => $nav, 'equity' => $equity, 'stocks' => (int) ($book['stocks'] ?? 0)],
                'newest_period' => self::newestPeriod(), 'current_from' => $from, 'dense_pct' => self::DENSE_PCT, 'note' => self::NOTE];
    }

    /** POST /api/funds/basket {items: [{code, weight}]}: look through a basket of funds. @return array<string,mixed> */
    public static function basket(): array
    {
        $items = Http::body()['items'] ?? null;
        if (!is_array($items) || !$items) {
            throw new HttpError(400, 'items: [{code, weight}] bekleniyor');
        }
        return self::analyse($items);
    }

    /**
     * @param list<mixed> $items [{code, weight}]; weights on any positive scale, missing weights count as equal
     * @return array<string,mixed>
     */
    public static function analyse(array $items): array
    {
        $weights = [];
        // a weight is a finite number up to MAX_WEIGHT: '1e400' reads as INF, and INF / INF in the shares is a NaN no answer can carry
        foreach ($items as $it) {
            if (is_array($it) && is_numeric($it['weight'] ?? null) && (($w = Http::finite($it['weight'])) === null || abs($w) > self::MAX_WEIGHT)) {
                throw new HttpError(400, 'ağırlık geçersiz: ' . self::MAX_WEIGHT . "'a kadar bir sayı olmalı");
            }
        }
        // a fund given without a weight gets the average of the weights that were given (equal weights when none were)
        $given = array_values(array_filter(array_map(fn($it) => is_array($it) && is_numeric($it['weight'] ?? null) && (float) $it['weight'] > 0
            ? (float) $it['weight'] : null, $items), fn($w) => $w !== null));
        $default = $given ? array_sum($given) / count($given) : 1.0;
        foreach ($items as $it) {
            if (!is_array($it) || !isset($it['code'])) {
                throw new HttpError(400, 'her kalemde fon kodu olmalı');
            }
            $w = isset($it['weight']) && is_numeric($it['weight']) ? (float) $it['weight'] : $default;
            if ($w <= 0) {
                continue;
            }
            $c = self::code((string) $it['code']);
            $weights[$c] = ($weights[$c] ?? 0.0) + $w;
        }
        if (!$weights || count($weights) > self::MAX_BASKET) {
            throw new HttpError(400, 'sepette 1 ile ' . self::MAX_BASKET . ' arasında fon olmalı');
        }
        if (!self::ready()) {
            throw new HttpError(404, 'Fon verisi henüz yüklenmedi');
        }
        $codes = array_keys($weights);
        $in = implode(',', array_fill(0, count($codes), '?'));
        $funds = [];
        foreach (Db::all('SELECT ' . self::LIST_COLS . " FROM funds f WHERE f.code IN ($in)", $codes) as $f) {
            $funds[$f['code']] = $f;
        }
        $missing = array_values(array_diff($codes, array_keys($funds)));
        if ($missing) {
            throw new HttpError(404, 'bulunamayan fon: ' . implode(', ', $missing));
        }
        $holdings = [];
        // the funds are the user's choice: each one's newest report is used, and an old one is pointed out
        foreach (Db::all('SELECT h.code, h.kind, h.symbol, h.pct_total, h.days_adv, h.funds_line_pct ' . self::HELD_ANY . " WHERE h.code IN ($in)", $codes) as $h) {
            $holdings[$h['code']][] = $h;
        }
        return self::lookThrough($weights, $funds, $holdings) + ['current_from' => self::currentFrom(), 'note' => self::NOTE];
    }

    /**
     * Combine funds into one portfolio and look through it.
     *
     * @param array<string,float> $weights fund code => weight, on any positive scale
     * @param array<string,array<string,mixed>> $funds fund code => its row of the funds table
     * @param array<string,list<array<string,mixed>>> $holdings fund code => rows with kind, symbol, pct_total, days_adv, funds_line_pct
     * @return array<string,mixed> weights and exposures in percent of the basket
     */
    public static function lookThrough(array $weights, array $funds, array $holdings): array
    {
        $total = array_sum($weights);
        $w = array_map(fn($x) => $x / $total, $weights);
        $exposure = [];
        $perFund = [];
        foreach ($w as $code => $share) {
            foreach ($holdings[$code] ?? [] as $h) {
                $pct = max(0.0, (float) $h['pct_total']);
                $key = $h['kind'] . '|' . $h['symbol'];
                $exposure[$key] ??= ['symbol' => $h['symbol'], 'kind' => $h['kind'], 'weight' => 0.0, 'funds' => 0, 'dense' => false, 'days_adv' => null];
                $exposure[$key]['weight'] += $share * $pct;
                $exposure[$key]['funds']++;
                $exposure[$key]['dense'] = $exposure[$key]['dense'] || ($h['funds_line_pct'] !== null && (float) $h['funds_line_pct'] > self::DENSE_PCT);
                $perFund[$code][$key] = $pct;
            }
        }
        $list = array_values($exposure);
        usort($list, fn($a, $b) => $b['weight'] <=> $a['weight']);
        $tr = array_values(array_filter($list, fn($x) => $x['kind'] === 'tr'));
        $sum = fn(array $rows) => array_sum(array_column($rows, 'weight'));
        $avg = function (string $k) use ($w, $funds): array {                 // weighted over the funds that have the figure
            $num = 0.0;
            $den = 0.0;
            foreach ($w as $code => $share) {
                if (($funds[$code][$k] ?? null) !== null) {
                    $num += $share * (float) $funds[$code][$k];
                    $den += $share;
                }
            }
            return [$den > 0 ? $num / $den : null, $den];
        };
        $overlap = [];
        $codes = array_keys($w);
        foreach ($codes as $i => $a) {
            foreach (array_slice($codes, $i + 1) as $b) {
                $common = 0.0;
                foreach ($perFund[$a] ?? [] as $key => $pa) {
                    $common += min($pa, $perFund[$b][$key] ?? 0.0);
                }
                $overlap[] = ['a' => $a, 'b' => $b, 'pct' => $common];
            }
        }
        $returns = [];
        foreach (['r1m', 'r3m', 'r6m', 'rytd', 'r1y', 'r3y'] as $k) {
            [$v, $cover] = $avg($k);
            $returns[$k] = ['value' => $v, 'coverage' => $cover];
        }
        $rows = [];
        foreach ($w as $code => $share) {
            $f = $funds[$code];
            $rows[] = ['code' => $code, 'name' => $f['name'], 'founder' => $f['founder'] ?? null, 'umbrella' => $f['umbrella'] ?? null,
                       'weight' => $share * 100, 'has_report' => ($f['period'] ?? null) !== null, 'period' => $f['period'] ?? null,
                       'equity_pct' => $f['equity_pct'] ?? null, 'top5_pct' => $f['top5_pct'] ?? null, 'illiquid_pct' => $f['illiquid_pct'] ?? null,
                       'r1m' => $f['r1m'] ?? null, 'r1y' => $f['r1y'] ?? null, 'risk' => $f['risk'] ?? null];
        }
        $covered = array_sum(array_map(fn($r) => $r['has_report'] ? $r['weight'] : 0.0, $rows));
        return [
            'funds' => $rows,
            'covered_pct' => $covered,                                       // weight of the funds whose holdings are known
            'exposure' => array_slice($list, 0, 40),
            'totals' => [
                'equity_pct' => $sum($tr), 'foreign_pct' => $sum(array_filter($list, fn($x) => $x['kind'] === 'foreign')),
                'stocks' => count($tr), 'top1_pct' => $sum(array_slice($tr, 0, 1)), 'top5_pct' => $sum(array_slice($tr, 0, 5)),
                'hhi' => array_sum(array_map(fn($x) => ($x['weight'] / 100) ** 2, $tr)),
                'dense_pct' => $sum(array_filter($tr, fn($x) => $x['dense'])),
                'illiquid_pct' => $avg('illiquid_pct')[0], 'risk' => $avg('risk')[0],
                'shared_stocks' => count(array_filter($tr, fn($x) => $x['funds'] > 1)),
            ],
            'returns' => $returns,
            'overlap' => $overlap,
        ];
    }
}
