<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Sentiment;
use FinSent\Services\NewsAlert;

/**
 * KAP disclosures as the app lists them. A row is what the serving database keeps of a notice:
 * the link, KAP's subject and summary line, its class, and the model's reading (label, score,
 * topic, key points, and a short comment in `rationale`: what happened and why it may matter to
 * the share). The notice text is not read here: the pipeline keeps it in its own lake, and the
 * `body` column is empty for every row written since December 2026.
 */
final class DisclosureController
{
    private const LABELS = ['positive', 'negative', 'neutral'];
    /** What a list row carries, the same in the kept list and in the rows that arrive after it (fresh()). */
    private const ROW = 'd.disclosure_id, d.symbol, d.company_title, d.published_at, d.disclosure_class, d.subject,
                    d.summary, d.url, d.source, s.label, s.score, s.confidence, s.event_type,
                    s.key_points, s.rationale, s.provider, s.model, e.event_date, e.car_1d, e.car_3d, e.car_5d';
    /** GET /api/kap-live: how far back of the newest disclosure a page may ask, and how many rows it gets at most. */
    public const FRESH_DAYS = 3;
    public const FRESH_ROWS = 100;
    private const FRESH_DEFAULT_HOURS = 24;
    /** A text search: at least this many letters, at most this many kept, and through this many years before the newest disclosure unless `from` says otherwise. */
    public const SEARCH_MIN = 3;
    public const SEARCH_MAX = 60;
    public const SEARCH_YEARS = 2;
    /** How deep the pages of a search may go: no page starts past it (see searchMore). */
    public const SEARCH_MAX_OFFSET = 2000;

    /** @return array<string,mixed> */
    public static function list(): array
    {
        $where = [];
        $params = [];
        if ($s = Http::query('symbol')) {
            $where[] = 'd.symbol = ?';
            $params[] = Http::symbol($s);
        }
        if ($label = Http::query('label')) {
            if (!in_array($label, self::LABELS, true)) {
                throw new HttpError(400, 'label must be positive|negative|neutral');
            }
            $where[] = 's.label = ?';
            $params[] = $label;
        }
        if ($type = Http::query('event_type')) {
            $where[] = 's.event_type = ?';
            $params[] = $type;
        }
        $from = Http::dateQuery('from');
        if ($from) {
            $where[] = 'd.published_at >= ?';
            $params[] = $from;
        }
        if ($to = Http::dateQuery('to')) {
            $where[] = 'd.published_at < DATE_ADD(?, INTERVAL 1 DAY)';
            $params[] = $to;
        }
        $like = self::like(Http::query('q'));
        $searchedFrom = null;
        if ($like !== null) {
            // The words of a notice the database holds: KAP's subject and summary line, and the model's comment. No
            // index serves '%word%', so every row in reach is read: measured on the cloud copy (2026-12-18, 259k
            // rows), a word nobody used took 8.5 s over all of them and 4.2 s over the last two years. So a search
            // reaches SEARCH_YEARS back from the newest disclosure unless the page gives `from` (no clock is read).
            $where[] = '(d.subject LIKE ? OR d.summary LIKE ? OR s.rationale LIKE ?)';     // a backslash is LIKE's escape by default
            array_push($params, $like, $like, $like);
            if (!$from) {
                $newest = Db::one('SELECT published_at FROM disclosures ORDER BY published_at DESC LIMIT 1');
                if ($newest !== null) {
                    $searchedFrom = (new \DateTimeImmutable((string) $newest['published_at']))->modify('-' . self::SEARCH_YEARS . ' years')->format('Y-m-d');
                    $where[] = 'd.published_at >= ?';
                    $params[] = $searchedFrom;
                }
            }
        }
        $sql = 'FROM disclosures d ' . Sentiment::join('d') . '
                LEFT JOIN event_returns e ON e.disclosure_id = d.disclosure_id'
            . ($where ? ' WHERE ' . implode(' AND ', $where) : '');
        $limit = Http::intQuery('limit', 50, 1, 500);
        $offset = Http::intQuery('offset', 0, 0, $like !== null ? self::SEARCH_MAX_OFFSET : 1_000_000);
        if ($like !== null) {
            // No count for a search: it would read every row in reach a second time (6 s on the cloud copy for a
            // common word). One row more than the page says whether there is another page.
            $rows = Db::all('SELECT ' . self::ROW . " $sql ORDER BY d.published_at DESC LIMIT " . ($limit + 1) . " OFFSET $offset", $params);
            [$more, $capped] = self::searchMore(count($rows), $limit, $offset);
            $rows = array_slice($rows, 0, $limit);
            return ['total' => null, 'more' => $more, 'capped' => $capped, 'limit' => $limit, 'offset' => $offset,
                    'searched_from' => $searchedFrom, 'items' => array_map([self::class, 'row'], $rows)];
        }
        $total = (int) Db::one("SELECT COUNT(*) AS n $sql", $params)['n'];
        $rows = Db::all('SELECT ' . self::ROW . " $sql ORDER BY d.published_at DESC LIMIT $limit OFFSET $offset", $params);
        return ['total' => $total, 'more' => $offset + count($rows) < $total, 'limit' => $limit, 'offset' => $offset,
                'items' => array_map([self::class, 'row'], $rows)];
    }

    /**
     * Whether a search has another page, from the rows one page read with one row more (pure; tested). A next page
     * is offered only while it starts at or before SEARCH_MAX_OFFSET: the offset is clamped there, so a page past
     * it would answer the same rows again and again. `capped`: there are more rows, but no page goes to them.
     * @return array{0:bool,1:bool} [more, capped]
     */
    public static function searchMore(int $found, int $limit, int $offset): array
    {
        $beyond = $found > $limit;
        $more = $beyond && $offset + $limit <= self::SEARCH_MAX_OFFSET;
        return [$more, $beyond && !$more];
    }

    /**
     * The LIKE pattern of a text search, or null when there is none (pure; tested). The words are trimmed and cut to
     * SEARCH_MAX letters; % _ and \ are searched for as themselves (a '%' alone would otherwise match every row).
     * Fewer than SEARCH_MIN letters is a 400: such a search matches most notices and reads the whole table for it.
     */
    public static function like(?string $q): ?string
    {
        $q = trim((string) $q);
        if ($q === '') {
            return null;
        }
        if (mb_strlen($q) < self::SEARCH_MIN) {
            throw new HttpError(400, 'Aramak için en az ' . self::SEARCH_MIN . ' harf yaz.');
        }
        return '%' . addcslashes(mb_substr($q, 0, self::SEARCH_MAX), '%_\\') . '%';
    }

    /**
     * GET /api/kap-live?since=YYYY-MM-DD HH:MM:SS[&symbol=XXXX][&limit=N]: the disclosures published
     * after `since`, newest first, in the list's own row shape. The pipeline adds disclosures every
     * few minutes without leaving a data version, so the kept lists stand still between two
     * versions; a page that shows one asks here for what is newer than its kept answer and puts it
     * on top (assets/app.js, KapLive). Never kept, and read by the time index alone.
     *
     * `as_of` is the newest publication time the database holds (the page's next `since`), `count`
     * how many disclosures are newer than `since` in all, `more` whether the limit cut the rows.
     * No clock is read: every time in the question and in the answer is one KAP stamped.
     *
     * @return array<string,mixed>
     */
    public static function fresh(): array
    {
        $symbol = ($s = Http::query('symbol')) !== null ? Http::symbol($s) : null;
        $limit = Http::intQuery('limit', 50, 1, self::FRESH_ROWS);
        $newest = Db::one('SELECT published_at FROM disclosures ORDER BY published_at DESC LIMIT 1');
        $asOf = $newest !== null ? (string) $newest['published_at'] : null;
        $since = self::since(Http::query('since'), $asOf);
        if ($asOf === null || $since >= $asOf) {
            return ['as_of' => $asOf, 'since' => $since, 'count' => 0, 'more' => false, 'items' => []];      // nothing newer: one index read, no join
        }
        $where = 'd.published_at > ?' . ($symbol !== null ? ' AND d.symbol = ?' : '');
        $params = $symbol !== null ? [$since, $symbol] : [$since];
        $rows = Db::all(
            'SELECT ' . self::ROW . ' FROM disclosures d ' . Sentiment::join('d') . '
               LEFT JOIN event_returns e ON e.disclosure_id = d.disclosure_id
              WHERE ' . $where . ' ORDER BY d.published_at DESC LIMIT ' . ($limit + 1),
            $params
        );
        $more = count($rows) > $limit;
        $count = $more
            ? (int) Db::one('SELECT COUNT(*) AS n FROM disclosures d WHERE ' . $where, $params)['n']         // a range of the time index, three days at most
            : count($rows);
        return ['as_of' => $asOf, 'since' => $since, 'count' => $count, 'more' => $more,
                'items' => array_map([self::class, 'row'], array_slice($rows, 0, $limit))];
    }

    /**
     * The time `fresh` reads from: what the page asked, held within FRESH_DAYS of the newest
     * disclosure; a day before the newest when the page asked nothing a time can be read from.
     * Pure: both times are 'YYYY-MM-DD HH:MM:SS' as the database writes them.
     */
    public static function since(?string $asked, ?string $asOf): string
    {
        $at = function (?string $t): ?\DateTimeImmutable {
            if ($t === null || !preg_match('/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$/', $t)) {
                return null;
            }
            $t = str_replace('T', ' ', $t) . (strlen($t) === 16 ? ':00' : '');
            $d = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s', $t);
            return $d !== false && $d->format('Y-m-d H:i:s') === $t ? $d : null;       // 2026-02-31 is not a time
        };
        $newest = $at($asOf);
        $want = $at($asked);
        if ($newest === null) {
            return ($want ?? new \DateTimeImmutable('2000-01-01 00:00:00'))->format('Y-m-d H:i:s');
        }
        $floor = $newest->modify('-' . self::FRESH_DAYS . ' days');
        $want ??= $newest->modify('-' . self::FRESH_DEFAULT_HOURS . ' hours');
        return max($want, $floor)->format('Y-m-d H:i:s');
    }

    /** A list row as it is sent: the key points as a list. @param array<string,mixed> $r @return array<string,mixed> */
    public static function row(array $r): array
    {
        $points = isset($r['key_points']) ? json_decode((string) $r['key_points'], true) : [];
        $r['key_points'] = is_array($points) ? array_values($points) : [];
        return $r;
    }

    /** @return array<string,mixed> */
    public static function newsAlert(string $symbol): array
    {
        return NewsAlert::forSymbol(Http::symbol($symbol));
    }

    /** @return array<string,mixed> */
    public static function show(string $id): array
    {
        $row = Db::one('SELECT disclosure_id, disclosure_index, symbol, company_title, published_at, disclosure_class, subject, summary,
                               url, source FROM disclosures WHERE disclosure_id = ?', [$id]);
        if ($row === null) {
            throw new HttpError(404, 'disclosure not found');
        }
        $row['sentiment'] = Db::all('SELECT provider, model, label, score, confidence, event_type, key_points, rationale
                                       FROM disclosure_sentiment WHERE disclosure_id = ?', [$id]);
        foreach ($row['sentiment'] as &$s) {
            $s['key_points'] = json_decode((string) $s['key_points'], true);
        }
        $row['event_returns'] = Db::one('SELECT * FROM event_returns WHERE disclosure_id = ?', [$id]);
        return $row;
    }

    /** Daily average sentiment for one symbol. @return list<array<string,mixed>> */
    public static function dailySentiment(string $symbol): array
    {
        return Db::all(
            'SELECT DATE(d.published_at) AS day, COUNT(*) AS n, AVG(s.score) AS avg_score,
                    SUM(s.label = "positive") AS pos, SUM(s.label = "negative") AS neg
               FROM disclosures d ' . Sentiment::join('d', true) . '
              WHERE d.symbol = ? GROUP BY DATE(d.published_at) ORDER BY day',
            [Http::symbol($symbol)]
        );
    }
}
