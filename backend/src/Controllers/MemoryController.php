<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;

/**
 * What the app keeps of each person between visits and devices, in their own rows (owner = their address):
 *
 *  - the assistant's conversation (`agent_history`): the panel's last messages, with their plan cards and sources, so
 *    the same conversation opens on the phone and on the computer, and survives a cleared browser;
 *  - the assistant's lasting memory (`user_memory`): short facts the person wants remembered (their risk appetite, what
 *    they hold outside the app, how they like answers). The assistant writes one only when the person asks for it or
 *    states such a fact in their own message; the person sees every one under "Hafıza" in the panel and can delete it.
 *    Every conversation starts with the list in the assistant's context.
 *
 * Nobody reads another person's rows: every query is bound to Auth::owner().
 */
final class MemoryController
{
    public const MAX_MEMORIES = 60;
    public const MAX_TEXT = 300;
    private const MAX_HISTORY_BYTES = 400_000;
    private const MAX_HISTORY_ITEMS = 40;
    /** A message's plan cards or sources are kept up to this size, encoded; larger ones are dropped from the kept copy. */
    public const MAX_EXTRA_BYTES = 32_000;
    public static function ensureTables(): void
    {
        \FinSent\Schema::once('memory', __FILE__, fn() => self::createTables());
    }

    private static function createTables(): void
    {
        Db::exec("CREATE TABLE IF NOT EXISTS user_memory (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
            text        VARCHAR(400) NOT NULL,
            source      VARCHAR(8)   NOT NULL DEFAULT 'user',
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_user_memory_owner (owner, id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
        Db::exec("CREATE TABLE IF NOT EXISTS agent_history (
            owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
            payload     MEDIUMTEXT   NOT NULL,
            updated_at  TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
            PRIMARY KEY (owner)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4");
    }

    // ------------------------------------------------------------------ lasting memory
    /** A fact as it is kept: one line, no markup, at most MAX_TEXT characters; null when nothing is left (pure; tested). */
    public static function clean(mixed $text): ?string
    {
        $t = preg_replace('/\s+/u', ' ', strip_tags((string) $text)) ?? '';
        $t = trim($t);
        if ($t === '') {
            return null;
        }
        return mb_substr($t, 0, self::MAX_TEXT);
    }

    /**
     * Something no memory may hold, whoever asks: passwords, API keys and secrets, card and IBAN numbers, national ids.
     * The assistant is told the same; this is the check that does not depend on it (pure; tested).
     */
    public static function forbidden(string $text): bool
    {
        $t = mb_strtolower($text);
        if (preg_match('/(?<![\pL\pN])(şifre|sifre|parola|password|passwd|api[ _-]?key|api[ _-]?secret|secret|gizli anahtar|private key|seed|mnemonic|2fa|otp\b)/u', $t)) {
            return true;
        }
        if (preg_match('/\bTR\d{2}[ ]?(\d{4}[ ]?){5}\d{2}\b/i', $text)) {      // IBAN
            return true;
        }
        if (preg_match('/\b(?:\d[ -]?){13,19}\b/', $text)) {                     // card number, national id and the like
            return true;
        }
        return (bool) preg_match('/\b[A-Za-z0-9]{40,}\b/', $text);               // a long token
    }

    /** @return list<array{id:int,text:string,source:string,created_at:string}> */
    public static function memories(): array
    {
        self::ensureTables();
        $rows = Db::all('SELECT id, text, source, created_at FROM user_memory WHERE owner = ? ORDER BY id', [Auth::owner()]);
        return array_map(fn(array $r) => ['id' => (int) $r['id'], 'text' => (string) $r['text'], 'source' => (string) $r['source'],
            'created_at' => (string) $r['created_at']], $rows);
    }

    /** @return array<string,mixed> */
    public static function remember(mixed $text, string $source = 'agent'): array
    {
        self::ensureTables();
        $t = self::clean($text);
        if ($t === null) {
            return ['error' => 'Hatırlanacak bir şey yazılmamış.'];
        }
        if (self::forbidden($t)) {
            return ['error' => 'Bu bilgi hafızaya yazılmaz: şifre, anahtar, kart ya da kimlik numarası gibi gizli bilgiler saklanmaz.'];
        }
        $owner = Auth::owner();
        $have = Db::all('SELECT id, text FROM user_memory WHERE owner = ?', [$owner]);
        foreach ($have as $r) {
            if (mb_strtolower((string) $r['text']) === mb_strtolower($t)) {
                return ['ok' => true, 'id' => (int) $r['id'], 'note' => 'Bu zaten hafızadaydı.'];
            }
        }
        if (count($have) >= self::MAX_MEMORIES) {
            return ['error' => 'Hafıza dolu (' . self::MAX_MEMORIES . ' kayıt). Önce eskimiş bir kaydı sil (forget_memory ya da paneldeki Hafıza listesi).'];
        }
        Db::exec('INSERT INTO user_memory (owner, text, source) VALUES (?, ?, ?)', [$owner, $t, $source === 'user' ? 'user' : 'agent']);
        return ['ok' => true, 'id' => (int) Db::pdo()->lastInsertId(), 'text' => $t];
    }

    /** @return array<string,mixed> */
    public static function forget(mixed $id): array
    {
        self::ensureTables();
        if (!is_numeric($id)) {
            return ['error' => 'Silinecek kaydın numarası gerekli.'];
        }
        $n = Db::exec('DELETE FROM user_memory WHERE owner = ? AND id = ?', [Auth::owner(), (int) $id]);
        return $n ? ['ok' => true, 'deleted' => (int) $id] : ['error' => 'Bu numarada bir hafıza kaydı yok.'];
    }

    /** The lines the assistant's context starts with ('' when there is nothing to remember). */
    public static function promptBlock(): string
    {
        try {
            $list = self::memories();
        } catch (\Throwable $e) {
            error_log('[finsent] memory: ' . $e->getMessage());
            return '';
        }
        if (!$list) {
            return '';
        }
        return "Kullanıcının kalıcı hafızası (kendi söyledikleri; numarasıyla forget_memory ile silinir):\n"
            . implode("\n", array_map(fn(array $m) => "- [{$m['id']}] {$m['text']}", $list));
    }

    // ------------------------------------------------------------------ endpoints
    /** GET /api/memory */
    public static function list(): array
    {
        return ['memories' => self::memories(), 'max' => self::MAX_MEMORIES];
    }

    /** POST /api/memory {text}: the person adds a fact themselves. */
    public static function add(): array
    {
        $r = self::remember(Http::body()['text'] ?? '', 'user');
        if (isset($r['error'])) {
            throw new HttpError(400, $r['error']);
        }
        return $r;
    }

    /** POST /api/memory/{id}/delete */
    public static function delete(string $id): array
    {
        $r = self::forget($id);
        if (isset($r['error'])) {
            throw new HttpError(404, $r['error']);
        }
        return $r;
    }

    // ------------------------------------------------------------------ the conversation
    /** GET /api/agent/history */
    public static function history(): array
    {
        self::ensureTables();
        $row = Db::one('SELECT payload, updated_at FROM agent_history WHERE owner = ?', [Auth::owner()]);
        $list = $row ? json_decode((string) $row['payload'], true) : [];
        return ['history' => is_array($list) ? $list : [], 'updated_at' => $row['updated_at'] ?? null];
    }

    /**
     * The panel's messages as they may be kept: user and assistant turns with text, their plan cards, sources and
     * meta as the panel wrote them, the last MAX_HISTORY_ITEMS; null when the list is not one (pure; tested).
     * @return list<array<string,mixed>>|null
     */
    public static function cleanHistory(mixed $list): ?array
    {
        if (!is_array($list) || !array_is_list($list)) {
            return null;
        }
        $out = [];
        foreach (array_slice($list, -self::MAX_HISTORY_ITEMS) as $h) {
            if (!is_array($h) || !in_array($h['role'] ?? '', ['user', 'assistant'], true) || !is_string($h['content'] ?? null)) {
                continue;
            }
            $o = ['role' => $h['role'], 'content' => mb_substr($h['content'], 0, 12000)];
            foreach (['plans', 'sources'] as $k) {
                // kept as the panel wrote them, within a size: otherwise two messages could carry any number of megabytes
                if (isset($h[$k]) && is_array($h[$k]) && strlen((string) json_encode($h[$k], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES)) <= self::MAX_EXTRA_BYTES) {
                    $o[$k] = $h[$k];
                }
            }
            if (is_string($h['meta'] ?? null)) {                        // "3 araç · 12 sn · yapay zekâ · grok-…": shown as markup by the panel
                $o['meta'] = htmlspecialchars(html_entity_decode(mb_substr($h['meta'], 0, 200)), ENT_QUOTES);
            }
            $out[] = $o;
        }
        return $out;
    }

    /**
     * The conversation within MAX_HISTORY_BYTES (pure; tested): the oldest turns go first, a question and its answer
     * together, and the last ones one by one, so what is kept is never over the bound.
     * @param list<array<string,mixed>> $list
     * @return list<array<string,mixed>>
     */
    public static function fit(array $list): array
    {
        $size = fn(array $l): int => strlen((string) json_encode($l, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
        while ($list && $size($list) > self::MAX_HISTORY_BYTES) {
            $list = array_slice($list, count($list) > 2 ? 2 : 1);
        }
        return $list;
    }

    /** POST /api/agent/history {history}: the panel's conversation after each answer (an empty list: a new conversation). */
    public static function saveHistory(): array
    {
        self::ensureTables();
        $list = self::cleanHistory(Http::body()['history'] ?? null);
        if ($list === null) {
            throw new HttpError(400, 'history must be a list');
        }
        $list = self::fit($list);
        $json = json_encode($list, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
        Db::exec('REPLACE INTO agent_history (owner, payload) VALUES (?, ?)', [Auth::owner(), $json]);
        $row = Db::one('SELECT updated_at FROM agent_history WHERE owner = ?', [Auth::owner()]);
        return ['saved' => count($list), 'updated_at' => $row['updated_at'] ?? null];
    }
}
