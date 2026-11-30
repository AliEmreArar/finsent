<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * Broker distribution ("aracı kurum dağılımı"): which exchange member bought and sold how much of
 * each stock. The tables are filled by pipeline/finsent/akd.py: per stock, member and window (the
 * last 1, 5, 21 and 63 sessions) the lots and value bought and sold, and one summary row per
 * stock and session. Custody (TakasController) shows where the shares sit; this is the trading.
 */
final class AkdController
{
    /** Windows in sessions: a day, a week, a month, three months. */
    public const WINDOWS = [1, 5, 21, 63];
    /** A stock counts in the market-wide lists when it trades at least this much a session (TL): one small trade is not a signal. */
    public const MIN_DAILY_VALUE = 25e6;

    public const NOTE = 'Aracı kurum dağılımı, borsa üyesi her kurumun hissede kaç lot alıp sattığını gösterir. '
        . 'Bir kurumun işlemi çok sayıda müşterisinin toplamıdır; alanın kim olduğunu ya da neden aldığını söylemez. '
        . 'Net alım, alınan lot eksi satılan lottur. Bilgi amaçlıdır, yatırım tavsiyesi değildir.';

    private static function ready(): bool
    {
        try {
            return (bool) Db::one('SELECT 1 FROM akd_windows LIMIT 1');
        } catch (\PDOException) {
            return false;   // tables are created by the first pipeline load
        }
    }

    /** GET /api/akd-study: does a month's broker distribution predict returns? (scripts/akd_study.py --save) @return array<string,mixed> */
    public static function study(): array
    {
        $row = Db::one('SELECT payload, updated_at FROM research_results WHERE rkey = ?', ['akd_study']);
        if (!$row) {
            throw new HttpError(404, 'aracı kurum dağılımı çalışması henüz yapılmadı');
        }
        $overlay = self::overlay();
        return json_decode((string) $row['payload'], true)
            + ['updated_at' => $row['updated_at'], 'overlay' => $overlay, 'lowest_band_now' => self::lowestBandNow($overlay['by_level'] ?? [])];
    }

    /** The follow-up on the measure that held up (scripts/akd_overlay_lab.py --save), or null. @return array<string,mixed>|null */
    public static function overlay(): ?array
    {
        try {
            $row = Db::one('SELECT payload FROM research_results WHERE rkey = ?', ['akd_overlay']);
        } catch (\PDOException) {
            return null;
        }
        $data = $row ? json_decode((string) $row['payload'], true) : null;
        return is_array($data) ? $data : null;
    }

    /** The month window: the study's bands are levels of a month's trading, so they are read against 21 sessions only. */
    public const MONTH = 21;
    /** ... and only once the window really holds about a month (a new store starts with a few days). */
    public const MONTH_MIN_SESSIONS = 18;

    /**
     * The band of the study a stock falls in by the share of its volume that changed members.
     *
     * @param list<array<string,mixed>> $bands the follow-up's "by_level" rows, lowest band first; "upper" is the
     *                                         band's upper bound as a fraction of the volume, null for the last band
     * @return array<string,mixed>|null the band's row plus its index and the number of bands
     */
    public static function band(?float $betweenPct, array $bands): ?array
    {
        if ($betweenPct === null) {
            return null;
        }
        foreach ($bands as $i => $b) {
            if (!array_key_exists('upper', $b)) {
                return null;
            }
            if ($b['upper'] === null || $betweenPct / 100 <= (float) $b['upper']) {
                return ['index' => $i, 'of' => count($bands)] + $b;
            }
        }
        return null;
    }

    /**
     * The stocks that sit in the study's lowest band today: over the last month almost all of their
     * volume was bought and sold inside the same members. Only stocks that trade enough to matter.
     * @param list<array<string,mixed>> $bands
     * @return array{upper:float,window:array<string,mixed>,stocks:list<array<string,mixed>>}|null
     */
    private static function lowestBandNow(array $bands): ?array
    {
        $upper = $bands[0]['upper'] ?? null;
        if ($upper === null || !self::ready()) {
            return null;
        }
        $w = Db::one('SELECT window_days, sessions, first_date, last_date FROM akd_windows WHERE window_days = ?', [self::MONTH]);
        if (!$w || (int) $w['sessions'] < self::MONTH_MIN_SESSIONS) {
            return null;
        }
        $stocks = Db::all(
            'SELECT v.symbol, c.title, v.between_lots / v.lots * 100 AS between_pct, v.value
               FROM (SELECT symbol, SUM(buy_lots) AS lots, SUM(buy_value) AS value, SUM(GREATEST(net_lots, 0)) AS between_lots
                       FROM akd_flows WHERE window_days = ? GROUP BY symbol) v
               LEFT JOIN companies c ON c.symbol = v.symbol
              WHERE v.lots > 0 AND v.value >= ? AND v.between_lots / v.lots <= ?
              ORDER BY between_pct ASC LIMIT 40',
            [self::MONTH, self::MIN_DAILY_VALUE * (int) $w['sessions'], (float) $upper]);
        return ['upper' => (float) $upper, 'window' => $w, 'min_daily_value' => self::MIN_DAILY_VALUE, 'stocks' => $stocks];
    }

    /**
     * The window asked for (?w=1|5|21|63, a week when none is given) with the sessions it covers.
     * The assistant's tools pass the window themselves.
     * @return array{window_days:int,sessions:int,first_date:string,last_date:string}
     */
    private static function window(?int $days = null): array
    {
        $w = $days ?? Http::intQuery('w', 5, 1, 63);
        $row = in_array($w, self::WINDOWS, true) ? Db::one('SELECT window_days, sessions, first_date, last_date FROM akd_windows WHERE window_days = ?', [$w]) : null;
        if (!$row) {
            throw new HttpError(404, 'bu dönem için aracı kurum dağılımı yok');
        }
        return ['window_days' => (int) $row['window_days'], 'sessions' => (int) $row['sessions'],
                'first_date' => (string) $row['first_date'], 'last_date' => (string) $row['last_date']];
    }

    /** @return list<array<string,mixed>> every window that is loaded */
    private static function windows(): array
    {
        return Db::all('SELECT window_days, sessions, first_date, last_date FROM akd_windows ORDER BY window_days');
    }

    /**
     * One stock's distribution from its member rows: what traded, how much of it changed hands
     * between members, and the largest net buyers and sellers.
     *
     * @param list<array<string,mixed>> $rows member rows: broker, name, buy_lots, sell_lots, buy_value, sell_value
     * @return array{totals:array<string,mixed>,buyers:list<array<string,mixed>>,sellers:list<array<string,mixed>>}
     */
    public static function summarise(array $rows, int $top = 10): array
    {
        $lots = 0.0;
        $value = 0.0;
        $out = [];
        foreach ($rows as $r) {
            $buy = (float) $r['buy_lots'];
            $sell = (float) $r['sell_lots'];
            $buyValue = (float) $r['buy_value'];
            $sellValue = (float) $r['sell_value'];
            $lots += $buy;
            $value += $buyValue;
            $net = $buy - $sell;
            $out[] = ['broker' => $r['broker'], 'name' => $r['name'] ?? $r['broker'], 'buy_lots' => $buy, 'sell_lots' => $sell,
                      'net_lots' => $net, 'net_value' => $buyValue - $sellValue,
                      'avg_buy' => $buy > 0 ? $buyValue / $buy : null, 'avg_sell' => $sell > 0 ? $sellValue / $sell : null];
        }
        $netLots = array_sum(array_map(fn($r) => max(0.0, $r['net_lots']), $out));       // what the net buyers took from the net sellers
        foreach ($out as &$r) {
            // the member's share of the trading (both sides), and of the lots that changed hands between members
            $r['share_pct'] = $lots > 0 ? ($r['buy_lots'] + $r['sell_lots']) / (2 * $lots) * 100 : null;
            $r['net_share_pct'] = $netLots > 0 ? abs($r['net_lots']) / $netLots * 100 : null;
        }
        unset($r);
        $side = function (int $dir) use ($out, $top): array {
            $picked = array_values(array_filter($out, fn($r) => $dir * $r['net_lots'] > 0));
            usort($picked, fn($a, $b) => $dir * ($b['net_lots'] <=> $a['net_lots']));
            return array_slice($picked, 0, $top);
        };
        $buyers = $side(1);
        $sellers = $side(-1);
        $lead = fn(array $list) => $netLots > 0 ? array_sum(array_map(fn($r) => abs($r['net_lots']), array_slice($list, 0, 5))) / $netLots * 100 : null;
        return ['totals' => ['lots' => $lots, 'value' => $value, 'members' => count($out), 'net_lots' => $netLots,
                             'net_pct' => $lots > 0 ? $netLots / $lots * 100 : null,
                             'top5_buy_pct' => $lead($buyers), 'top5_sell_pct' => $lead($sellers),
                             'net_buyers' => count(array_filter($out, fn($r) => $r['net_lots'] > 0)),
                             'net_sellers' => count(array_filter($out, fn($r) => $r['net_lots'] < 0))],
                'buyers' => $buyers, 'sellers' => $sellers];
    }

    /** GET /api/akd/{symbol}?w=5 @return array<string,mixed> */
    public static function show(string $symbol, ?int $days = null): array
    {
        $symbol = Http::symbol($symbol);
        if (!self::ready()) {
            throw new HttpError(404, 'Aracı kurum dağılımı henüz yüklenmedi');
        }
        $w = self::window($days);
        $rows = Db::all(
            'SELECT f.broker, COALESCE(b.name, f.broker) AS name, f.buy_lots, f.sell_lots, f.buy_value, f.sell_value
               FROM akd_flows f LEFT JOIN brokers b ON b.code = f.broker
              WHERE f.symbol = ? AND f.window_days = ?', [$symbol, $w['window_days']]);
        if (!$rows) {
            throw new HttpError(404, "$symbol için aracı kurum dağılımı yok");
        }
        $history = Db::all(
            'SELECT d.trade_date, d.lots, d.value, d.members, d.net_lots, d.top5_buy_value, d.top5_sell_value,
                    d.top_buyer, COALESCE(bb.name, d.top_buyer) AS top_buyer_name, d.top_buyer_value,
                    d.top_seller, COALESCE(sb.name, d.top_seller) AS top_seller_name, d.top_seller_value
               FROM akd_daily d LEFT JOIN brokers bb ON bb.code = d.top_buyer LEFT JOIN brokers sb ON sb.code = d.top_seller
              WHERE d.symbol = ? ORDER BY d.trade_date DESC LIMIT 63', [$symbol]);
        $sum = self::summarise($rows);
        // where the stock sits in the study's bands: a month's trading only, the study measured months
        $band = $w['window_days'] === self::MONTH && $w['sessions'] >= self::MONTH_MIN_SESSIONS
            ? self::band($sum['totals']['net_pct'], self::overlay()['by_level'] ?? []) : null;
        return ['symbol' => $symbol, 'window' => $w, 'windows' => self::windows()] + $sum
            + ['band' => $band, 'history' => array_reverse($history), 'leaders' => self::leaders($symbol), 'note' => self::NOTE];
    }

    /**
     * The members that bought most and sold most over the widest window, with their net lots day by
     * day (what the card's chart adds up). Null when the table is not there yet.
     * @return array{dates:list<string>,members:list<array<string,mixed>>}|null
     */
    private static function leaders(string $symbol): ?array
    {
        try {
            $row = Db::one('SELECT payload FROM akd_leaders WHERE symbol = ?', [$symbol]);
        } catch (\PDOException) {
            return null;    // a store loaded before this table existed
        }
        $data = $row ? json_decode((string) $row['payload'], true) : null;
        if (!is_array($data) || empty($data['dates']) || empty($data['members'])) {
            return null;
        }
        $codes = array_column($data['members'], 'broker');
        $names = [];
        foreach (Db::all('SELECT code, name FROM brokers WHERE code IN (' . implode(',', array_fill(0, count($codes), '?')) . ')', $codes) as $b) {
            $names[$b['code']] = $b['name'];
        }
        foreach ($data['members'] as &$m) {
            $m['name'] = $names[$m['broker']] ?? $m['broker'];
        }
        unset($m);
        return $data;
    }

    /** GET /api/akd?w=5: the market-wide view of a window. @return array<string,mixed> */
    public static function overview(): array
    {
        if (!self::ready()) {
            return ['ready' => false];
        }
        $w = self::window();
        $days = $w['window_days'];
        $floor = (int) (self::MIN_DAILY_VALUE * $w['sessions']);
        // each stock's trading in the window: the base every share below is measured against
        $volume = "(SELECT symbol, SUM(buy_lots) AS lots, SUM(buy_value) AS value FROM akd_flows WHERE window_days = $days GROUP BY symbol)";
        $total = Db::one("SELECT SUM(value) AS value, COUNT(*) AS stocks FROM $volume v");
        $brokers = Db::all(
            "SELECT f.broker, COALESCE(b.name, f.broker) AS name, SUM(f.buy_value) AS buy_value, SUM(f.sell_value) AS sell_value,
                    SUM(f.net_value) AS net_value, COUNT(*) AS stocks
               FROM akd_flows f LEFT JOIN brokers b ON b.code = f.broker
              WHERE f.window_days = ? GROUP BY f.broker, b.name ORDER BY SUM(f.buy_value + f.sell_value) DESC LIMIT 60", [$days]);
        foreach ($brokers as &$b) {     // the member's share of everything traded in the window (both sides)
            $b['share_pct'] = (float) $total['value'] > 0 ? ((float) $b['buy_value'] + (float) $b['sell_value']) / (2 * (float) $total['value']) * 100 : null;
        }
        unset($b);
        $pairs = fn(string $order, string $extra = '') => Db::all(
            "SELECT f.symbol, c.title, f.broker, COALESCE(b.name, f.broker) AS name, f.net_lots, f.net_value,
                    v.value AS traded_value, f.net_lots / v.lots * 100 AS volume_pct
               FROM akd_flows f JOIN $volume v ON v.symbol = f.symbol
               LEFT JOIN brokers b ON b.code = f.broker LEFT JOIN companies c ON c.symbol = f.symbol
              WHERE f.window_days = ? AND v.lots > 0 $extra ORDER BY $order LIMIT 15", [$days]);
        return ['ready' => true, 'window' => $w, 'windows' => self::windows(), 'value' => (float) $total['value'],
                'stocks' => (int) $total['stocks'], 'brokers' => $brokers,
                'bought' => $pairs('f.net_value DESC'), 'sold' => $pairs('f.net_value ASC'),
                // one member taking (or giving) a large part of everything that traded in a stock that trades enough to matter
                'one_buyer' => $pairs('volume_pct DESC', "AND v.value >= $floor"),
                'one_seller' => $pairs('volume_pct ASC', "AND v.value >= $floor"),
                'min_daily_value' => self::MIN_DAILY_VALUE, 'note' => self::NOTE];
    }

    /** GET /api/akd/broker/{code}?w=5: what one member bought and sold. @return array<string,mixed> */
    public static function broker(string $code, ?int $days = null): array
    {
        $code = mb_strtoupper(trim($code));
        if (!preg_match('/^[\p{L}0-9]{2,8}$/u', $code) || !self::ready()) {
            throw new HttpError(404, 'kurum bulunamadı');
        }
        $w = self::window($days);
        $days = $w['window_days'];
        $info = Db::one('SELECT code, name, kind FROM brokers WHERE code = ?', [$code]) ?? ['code' => $code, 'name' => $code, 'kind' => 'broker'];
        $rows = Db::all(
            "SELECT f.symbol, c.title, f.buy_lots, f.sell_lots, f.buy_value, f.sell_value, f.net_lots, f.net_value,
                    f.net_lots / v.lots * 100 AS volume_pct, (f.buy_lots + f.sell_lots) / (2 * v.lots) * 100 AS share_pct
               FROM akd_flows f
               JOIN (SELECT symbol, SUM(buy_lots) AS lots FROM akd_flows WHERE window_days = $days GROUP BY symbol) v ON v.symbol = f.symbol
               LEFT JOIN companies c ON c.symbol = f.symbol
              WHERE f.broker = ? AND f.window_days = ? AND v.lots > 0 ORDER BY f.net_value DESC", [$code, $days]);
        if (!$rows) {
            throw new HttpError(404, 'bu kurumun bu dönemde pay işlemi yok');
        }
        $sum = fn(string $k) => array_sum(array_map(fn($r) => (float) $r[$k], $rows));
        $bought = array_values(array_filter($rows, fn($r) => (float) $r['net_value'] > 0));
        $sold = array_reverse(array_values(array_filter($rows, fn($r) => (float) $r['net_value'] < 0)));
        return ['broker' => $info, 'window' => $w, 'windows' => self::windows(), 'stocks' => count($rows),
                'buy_value' => $sum('buy_value'), 'sell_value' => $sum('sell_value'), 'net_value' => $sum('net_value'),
                'bought' => array_slice($bought, 0, 25), 'sold' => array_slice($sold, 0, 25), 'note' => self::NOTE];
    }
}
