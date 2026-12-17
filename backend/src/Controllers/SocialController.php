<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Config;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Services\GrokClient;
use FinSent\SocialBudget;
use FinSent\Usage;

/**
 * What X says, as Grok's searches found it: the ranked list of the stocks talked about most
 * (`social_trending`, written by the always-on host), each stock's detailed read
 * (`social_sentiment`, written by the host for the first few of the list and by this copy when
 * somebody presses "Şimdi ara"), and the daily market brief. None of these answers is kept: the
 * list changes at noon without a data version, and the reads whenever somebody asks for one.
 */
final class SocialController
{
    private const JSON_COLS = ['themes', 'notable_posts', 'citations'];
    /** A stored read or list older than this many days is not shown as what X says. */
    public const KEEP_DAYS = 7;

    private static function decode(array $row): array
    {
        foreach (self::JSON_COLS as $c) {
            if (array_key_exists($c, $row)) {
                $row[$c] = $row[$c] !== null ? json_decode((string) $row[$c], true) : [];
            }
        }
        // rows stored before the citation tags were taken out at the source still carry them
        foreach (['summary', 'themes', 'notable_posts'] as $c) {
            if (array_key_exists($c, $row)) {
                $row[$c] = GrokClient::stripMarkup($row[$c]);
            }
        }
        return $row;
    }

    /** The first day that still counts as recent (Istanbul's calendar). */
    private static function since(int $days = self::KEEP_DAYS): string
    {
        return (new \DateTimeImmutable(Usage::today()))->modify("-$days days")->format('Y-m-d');
    }

    /** The newest detailed read of every stock read in the last week. @return list<array<string,mixed>> */
    public static function latest(): array
    {
        $since = self::since();
        $rows = Db::all(
            'SELECT s.symbol, s.as_of, s.label, s.score, s.bullish_share, s.bearish_share, s.post_volume,
                    s.summary, s.themes, s.posts_fetched, s.model
               FROM social_sentiment s
               JOIN (SELECT symbol, MAX(as_of) AS d FROM social_sentiment WHERE as_of >= ? GROUP BY symbol) l
                 ON l.symbol = s.symbol AND l.d = s.as_of
              ORDER BY s.as_of DESC, ABS(s.score) DESC LIMIT 100',
            [$since]
        );
        return array_map([self::class, 'decode'], $rows);
    }

    /**
     * Which list the page shows, from the lists of the last days (rows ordered newest look first, then by
     * rank): the newest look's, unless that one is our own order and the same day has a list from X, which
     * then stands (a failed evening search does not hide what X said at noon). Pure; tested.
     * @param list<array<string,mixed>> $rows @return list<array<string,mixed>>
     */
    public static function pickList(array $rows): array
    {
        $groups = [];
        foreach ($rows as $r) {
            $groups[$r['as_of'] . '|' . $r['slot']][] = $r;
        }
        $first = reset($groups);
        if ($first === false) {
            return [];
        }
        if (($first[0]['source'] ?? '') !== 'x') {
            foreach ($groups as $g) {
                if ($g[0]['as_of'] === $first[0]['as_of'] && ($g[0]['source'] ?? '') === 'x') {
                    return $g;
                }
            }
        }
        return $first;
    }

    /**
     * GET /api/social-trending: the stocks X talks about most, as the newest look of the last week ranked
     * them, each with our own company title and, where the stock was read in detail lately, that read's tone.
     * `source` says where the order comes from: "x" (Grok's ranking from one X search) or "pool" (our own
     * order by turnover, moves and scored KAP news: X was not asked, or the search failed).
     * Two small reads by key; never kept (the noon look leaves no data version).
     * @return array<string,mixed>
     */
    public static function trending(): array
    {
        $today = Usage::today();
        try {
            $rows = Db::all(
                'SELECT t.as_of, t.slot, t.rank_no, t.symbol, t.posts, t.volume, t.mood, t.reason, t.links, t.source,
                        t.window_start, t.window_end, t.fetched_at, c.title
                   FROM social_trending t LEFT JOIN companies c ON c.symbol = t.symbol
                  WHERE t.as_of >= ? ORDER BY t.as_of DESC, t.fetched_at DESC, t.slot, t.rank_no LIMIT 120',
                [self::since()]
            );
        } catch (\PDOException $e) {
            if (!SocialBudget::missingTable($e)) {
                throw $e;
            }
            $rows = [];                                // a database older than the table: no list yet
        }
        $list = self::pickList($rows);
        if (!$list) {
            return ['today' => $today, 'as_of' => null, 'slot' => null, 'source' => null, 'fetched_at' => null,
                    'window_start' => null, 'window_end' => null, 'rows' => []];
        }
        usort($list, fn(array $a, array $b): int => (int) $a['rank_no'] <=> (int) $b['rank_no']);
        $symbols = array_column($list, 'symbol');
        // the listed stocks' detailed reads of the last three days: their tone goes beside the reason
        $reads = [];
        $marks = implode(',', array_fill(0, count($symbols), '?'));
        foreach (Db::all("SELECT symbol, as_of, label, score, post_volume FROM social_sentiment
                           WHERE symbol IN ($marks) AND as_of >= ? ORDER BY as_of", [...$symbols, self::since(3)]) as $r) {
            $reads[$r['symbol']] = ['as_of' => (string) $r['as_of'], 'label' => $r['label'], 'score' => (float) $r['score'],
                                    'post_volume' => $r['post_volume']];
        }
        $head = $list[0];
        return [
            'today' => $today,
            'as_of' => (string) $head['as_of'],
            'slot' => $head['slot'],
            'source' => $head['source'],
            'fetched_at' => (string) $head['fetched_at'],
            'window_start' => (string) $head['window_start'],
            'window_end' => (string) $head['window_end'],
            'rows' => array_map(fn(array $r): array => [
                'rank' => (int) $r['rank_no'],
                'symbol' => $r['symbol'],
                'title' => $r['title'],
                'posts' => $r['posts'] !== null ? (int) $r['posts'] : null,
                'volume' => $r['volume'],
                'mood' => $r['mood'],
                'reason' => GrokClient::stripMarkup((string) ($r['reason'] ?? '')),
                'links' => self::links($r['links']),
                'read' => $reads[$r['symbol']] ?? null,
            ], $list),
        ];
    }

    /** The X status links of a list row: only https links to x.com or twitter.com reach the page. @return list<string> */
    public static function links(mixed $json): array
    {
        $links = is_string($json) ? json_decode($json, true) : $json;
        return array_values(array_filter(is_array($links) ? $links : [],
            fn($u): bool => is_string($u) && preg_match('#^https://(x|twitter)\.com/[A-Za-z0-9_]+/status/\d+#', $u) === 1));
    }

    /** Where a stock stands in the newest list that names it (the last week), or null. @return array<string,mixed>|null */
    public static function listed(string $symbol): ?array
    {
        try {
            // the (symbol, as_of) index: a handful of rows; a list from X before our own order of the same day
            $r = Db::one("SELECT as_of, slot, rank_no, source, reason, posts, volume, mood, fetched_at FROM social_trending
                           WHERE symbol = ? AND as_of >= ? ORDER BY as_of DESC, (source = 'x') DESC, fetched_at DESC LIMIT 1",
                [$symbol, self::since()]);
        } catch (\PDOException $e) {
            if (!SocialBudget::missingTable($e)) {
                throw $e;
            }
            return null;
        }
        if (!$r) {
            return null;
        }
        return ['as_of' => (string) $r['as_of'], 'slot' => $r['slot'], 'rank' => (int) $r['rank_no'], 'source' => $r['source'],
                'reason' => GrokClient::stripMarkup((string) ($r['reason'] ?? '')), 'posts' => $r['posts'] !== null ? (int) $r['posts'] : null,
                'volume' => $r['volume'], 'mood' => $r['mood'], 'fetched_at' => (string) $r['fetched_at']];
    }

    /** @return array<string,mixed> */
    public static function show(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        $rows = Db::all('SELECT * FROM social_sentiment WHERE symbol = ? ORDER BY as_of DESC LIMIT 30', [$symbol]);
        return ['symbol' => $symbol, 'grok' => Config::grokEnabled(), 'today' => Usage::today(),
                'trending' => self::listed($symbol),
                'history' => array_map([self::class, 'decode'], $rows)];
    }

    /** Run a live Grok X search now (cached per symbol per day). @return array<string,mixed> */
    public static function refresh(string $symbol): array
    {
        $symbol = Http::symbol($symbol);
        if (!Config::grokEnabled()) {
            throw new HttpError(503, 'XAI_API_KEY tanımlı değil');
        }
        // a symbol the app does not know is not searched for: each made-up one would miss the day's row and pay anew
        $company = Db::one('SELECT title FROM companies WHERE symbol = ?', [$symbol]);
        if ($company === null) {
            throw new HttpError(404, "$symbol bulunamadı");
        }
        $today = (new \DateTimeImmutable('now', new \DateTimeZone('Europe/Istanbul')))->format('Y-m-d');
        $cached = Db::one('SELECT * FROM social_sentiment WHERE symbol = ? AND as_of = ?', [$symbol, $today]);
        // a live X search is the dearest call in the app: a guest gets today's stored one when it exists and cannot force a new one
        $guest = !\FinSent\Auth::isOwner();
        $force = !$guest && ($_GET['force'] ?? '') === '1';
        if ($cached && !$force) {
            return ['cached' => true] + self::decode($cached);
        }
        // The day's dollar ceiling for X searches, shared with the host's scheduled looks: the search's reserve is
        // written before it starts, so searches started at the same moment see each other. Judged before the
        // visitor's own allowance is counted: a search that is not made costs them nothing.
        $day = SocialBudget::reserve();
        try {
            \FinSent\Usage::charge('sosyal');
        } catch (\Throwable $e) {
            SocialBudget::settle($day, 0.0, false);
            throw $e;
        }
        $days = $guest ? 3 : max(1, min(14, (int) ($_GET['days'] ?? 3)));
        $from = (new \DateTimeImmutable($today))->modify("-$days days")->format('Y-m-d');
        try {
            $r = (new GrokClient(Config::xaiModel(), Config::xaiModel()))
                ->social($symbol, $company['title'] ?? null, $from, $today, !$guest && ($_GET['web'] ?? '') === '1');
        } catch (\Throwable $e) {
            SocialBudget::settle($day, null);                // failed on the way: the API may have billed it, so the reserve stays
            throw $e;
        }
        SocialBudget::settle($day, $r['cost_usd']);        // what the API says the search cost, whether or not the row below is written
        Db::exec(
            'REPLACE INTO social_sentiment (symbol, as_of, window_start, window_end, label, score, bullish_share,
                 bearish_share, post_volume, summary, themes, notable_posts, citations, provider, model, posts_fetched, cost_usd)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [$symbol, $today, $from, $today, $r['label'], $r['score'], $r['bullish_share'], $r['bearish_share'],
             $r['post_volume'], $r['summary'], json_encode($r['themes'], JSON_UNESCAPED_UNICODE),
             json_encode($r['notable_posts'], JSON_UNESCAPED_UNICODE), json_encode($r['citations'], JSON_UNESCAPED_UNICODE),
             $r['provider'], $r['model'], $r['posts_fetched'], $r['cost_usd']]
        );
        return ['cached' => false, 'symbol' => $symbol, 'as_of' => $today, 'window_start' => $from] + $r;
    }

    /** Latest daily market brief. @return array<string,mixed>|null */
    public static function brief(): ?array
    {
        $row = Db::one('SELECT as_of, mood, summary, payload, model, cost_usd, created_at FROM market_briefs
                         ORDER BY as_of DESC LIMIT 1');
        if (!$row) {
            return null;
        }
        $row['payload'] = json_decode((string) $row['payload'], true);
        return $row;
    }
}
