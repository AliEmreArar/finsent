<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Mailer;
use FinSent\SignIn;

/**
 * What the people the app is shared with say about it: a fault, a wish or a question, written
 * from the page it is about. The owner reads them all, marks them and may answer; the writer
 * sees their own messages with that answer.
 */
final class FeedbackController
{
    public const KINDS = ['hata', 'oneri', 'soru'];
    public const STATES = ['yeni', 'okundu', 'tamam'];
    private const PER_DAY = 40;
    private const MAILS_PER_DAY = 30;              // to the owner, from everybody together
    public const KIND_NAMES = ['hata' => 'Hata', 'oneri' => 'Öneri', 'soru' => 'Soru'];
    private static bool $ensured = false;

    public static function ensureTable(): void
    {
        if (self::$ensured) {
            return;
        }
        Db::exec("CREATE TABLE IF NOT EXISTS feedback (
            id         BIGINT AUTO_INCREMENT PRIMARY KEY,
            owner      VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
            kind       VARCHAR(12)  NOT NULL DEFAULT 'oneri',
            page       VARCHAR(200) NULL,
            message    TEXT         NOT NULL,
            meta       JSON         NULL,
            status     VARCHAR(12)  NOT NULL DEFAULT 'yeni',
            reply      TEXT         NULL,
            replied_at TIMESTAMP    NULL,
            reply_seen TINYINT(1)   NOT NULL DEFAULT 0,
            created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_feedback_owner (owner, created_at),
            KEY idx_feedback_status (status, created_at)
        ) ENGINE=InnoDB");
        self::$ensured = true;
    }

    /**
     * What may be stored of the page's own description of where the message was written (tested).
     * @param mixed $meta
     * @return array<string,string>
     */
    public static function cleanMeta(mixed $meta): array
    {
        $out = [];
        foreach (['market' => 12, 'symbol' => 12, 'viewport' => 16, 'version' => 20, 'theme' => 12] as $key => $max) {
            $v = is_array($meta) ? ($meta[$key] ?? null) : null;
            if ((is_string($v) || is_int($v)) && (string) $v !== '') {
                $out[$key] = mb_substr(preg_replace('/[^\p{L}\p{N} ._:x\/-]/u', '', (string) $v) ?? '', 0, $max);
            }
        }
        return $out;
    }

    /** POST /api/feedback {kind, message, page?, meta?} @return array<string,mixed> */
    public static function create(): array
    {
        self::ensureTable();
        $b = Http::body();
        $message = trim((string) ($b['message'] ?? ''));
        if (mb_strlen($message) < 3 || mb_strlen($message) > 4000) {
            throw new HttpError(400, 'Mesaj 3 ile 4000 karakter arasında olmalı.');
        }
        $kind = in_array($b['kind'] ?? '', self::KINDS, true) ? (string) $b['kind'] : 'oneri';
        $page = is_string($b['page'] ?? null) && preg_match('~^#/[\p{L}\p{N}/_.-]{0,190}$~u', $b['page']) ? $b['page'] : null;
        $owner = Auth::owner();
        $today = (int) (Db::one('SELECT COUNT(*) AS n FROM feedback WHERE owner = ? AND created_at > DATE_SUB(NOW(), INTERVAL 1 DAY)', [$owner])['n'] ?? 0);
        if ($today >= self::PER_DAY) {
            throw new HttpError(429, 'Bugün çok mesaj yazdın; yarın devam edebilirsin.');
        }
        $meta = self::cleanMeta($b['meta'] ?? null);
        $ua = mb_substr((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 250);
        if ($ua !== '') {
            $meta['browser'] = $ua;
        }
        Db::exec('INSERT INTO feedback (owner, kind, page, message, meta) VALUES (?, ?, ?, ?, ?)',
            [$owner, $kind, $page, $message, $meta ? json_encode($meta, JSON_UNESCAPED_UNICODE) : null]);
        $id = (int) Db::pdo()->lastInsertId();
        if ($owner !== '') {                       // the owner's own notes are not news to the owner
            self::notify($owner, $kind, $page, $message);
        }
        return ['id' => $id, 'saved' => true];
    }

    /**
     * The subject and the facts of the mail that tells the owner about a message (pure; tested).
     * @return array{subject: string, facts: array<string,string>}
     */
    public static function mail(string $from, string $kind, ?string $page, string $message): array
    {
        $name = self::KIND_NAMES[$kind] ?? 'Mesaj';
        $first = trim(preg_replace('/\s+/u', ' ', $message) ?? '');
        $subject = "FinSent geri bildirim ($name): " . (mb_strlen($first) > 60 ? mb_substr($first, 0, 60) . '…' : $first);
        $facts = ['Kimden' => $from, 'Tür' => $name];
        if ($page !== null && $page !== '') {
            $facts['Sayfa'] = $page;
        }
        $facts['Mesaj'] = $message;
        return ['subject' => $subject, 'facts' => $facts];
    }

    /** Tells the owner by e-mail. Never fails the request: the message is saved either way. */
    private static function notify(string $from, string $kind, ?string $page, string $message): void
    {
        try {
            $owners = Auth::ownerEmails();
            if (!$owners || !Mailer::configured()) {
                return;
            }
            $today = (int) (Db::one('SELECT COUNT(*) AS n FROM feedback WHERE owner <> "" AND created_at > DATE_SUB(NOW(), INTERVAL 1 DAY)')['n'] ?? 0);
            if ($today > self::MAILS_PER_DAY) {
                return;                            // the messages are in the app; the inbox has had its share
            }
            $m = self::mail($from, $kind, $page, $message);
            $url = SignIn::baseUrl() . '/';
            $lead = 'Uygulamayı kullanan biri geri bildirim yazdı. Yanıtlamak ya da işaretlemek için uygulamada üst çubuktaki konuşma balonunu aç.';
            $html = Mailer::layout('Yeni geri bildirim', $lead, $m['facts'], 'Uygulamayı aç', $url, 'Yanıtın yalnızca yazan kişiye görünür.');
            $text = $lead . "\n\n" . implode("\n", array_map(fn($k, $v) => "$k: $v", array_keys($m['facts']), $m['facts'])) . "\n\n$url";
            foreach ($owners as $address) {
                Mailer::send($address, $m['subject'], $html, $text);
            }
        } catch (\Throwable $e) {
            error_log('[finsent] feedback mail: ' . $e->getMessage());
        }
    }

    /** GET /api/feedback: the owner sees everyone's, a guest their own. @return array<string,mixed> */
    public static function list(): array
    {
        self::ensureTable();
        $all = Auth::isOwner();
        $rows = $all
            ? Db::all('SELECT id, owner, kind, page, message, meta, status, reply, replied_at, created_at FROM feedback
                        ORDER BY (status = "yeni") DESC, created_at DESC LIMIT 300')
            : Db::all('SELECT id, kind, page, message, status, reply, replied_at, created_at FROM feedback
                        WHERE owner = ? ORDER BY created_at DESC LIMIT 100', [Auth::owner()]);
        foreach ($rows as &$r) {
            if ($all) {
                $r['from'] = $r['owner'] !== '' ? $r['owner'] : null;       // null: the owner's own note
                $r['meta'] = $r['meta'] !== null ? json_decode((string) $r['meta'], true) : null;
                unset($r['owner']);
            }
        }
        unset($r);
        return ['mine' => !$all, 'items' => $rows,
                'new' => $all ? count(array_filter($rows, fn($r) => $r['status'] === 'yeni' && $r['from'] !== null)) : 0];
    }

    /** POST /api/feedback/{id} {status?, reply?}: the owner marks or answers a message. @return array<string,mixed> */
    public static function update(string $id): array
    {
        Auth::requireOwner();
        self::ensureTable();
        $b = Http::body();
        $row = Db::one('SELECT id FROM feedback WHERE id = ?', [(int) $id]);
        if (!$row) {
            throw new HttpError(404, 'mesaj bulunamadı');
        }
        if (isset($b['status'])) {
            if (!in_array($b['status'], self::STATES, true)) {
                throw new HttpError(400, 'status: ' . implode('|', self::STATES));
            }
            Db::exec('UPDATE feedback SET status = ? WHERE id = ?', [$b['status'], (int) $id]);
        }
        if (array_key_exists('reply', $b)) {
            $reply = trim((string) ($b['reply'] ?? ''));
            if (mb_strlen($reply) > 4000) {
                throw new HttpError(400, 'Yanıt en çok 4000 karakter olabilir.');
            }
            Db::exec('UPDATE feedback SET reply = ?, replied_at = ?, reply_seen = 0, status = IF(status = "yeni", "okundu", status) WHERE id = ?',
                [$reply !== '' ? $reply : null, $reply !== '' ? date('Y-m-d H:i:s') : null, (int) $id]);
        }
        return ['id' => (int) $id, 'saved' => true];
    }

    /** POST /api/feedback/seen: the writer has read the answers to their messages. @return array<string,mixed> */
    public static function seen(): array
    {
        self::ensureTable();
        Db::exec('UPDATE feedback SET reply_seen = 1 WHERE owner = ? AND reply IS NOT NULL', [Auth::owner()]);
        return ['ok' => true];
    }

    /** For the page header: new messages (owner) or unread answers (guest). @return array<string,int> */
    public static function counts(): array
    {
        self::ensureTable();
        if (Auth::isOwner()) {
            return ['new' => (int) (Db::one('SELECT COUNT(*) AS n FROM feedback WHERE status = "yeni" AND owner <> ""')['n'] ?? 0), 'answers' => 0];
        }
        return ['new' => 0, 'answers' => (int) (Db::one('SELECT COUNT(*) AS n FROM feedback WHERE owner = ? AND reply IS NOT NULL AND reply_seen = 0',
            [Auth::owner()])['n'] ?? 0)];
    }
}
