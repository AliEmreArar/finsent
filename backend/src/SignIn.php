<?php

declare(strict_types=1);

namespace FinSent;

/**
 * Sign-in on a shared copy: an e-mail address and a password, behind the owner's approval. It needs
 * no outside service and no list kept anywhere but here.
 *
 *   1. The owner gives someone the link (it carries the invite code).
 *   2. They sign up once: their name, e-mail address, a password and the invite code. Their browser
 *      gets a device token to wait with and shows a six-digit code; the password is kept hashed on
 *      the request.
 *   3. The owner gets an e-mail (and sees the request in the app): who, from what device, the code.
 *      Approving lets that one browser in and makes the password the person's own. From then on they
 *      sign in from any phone or computer with the address and the password.
 *
 * A forgotten password is asked for the same way (the invite code, a new password, the owner's
 * approval); approving it ends every session of that address. The typed address is a name tag, not
 * proof: nobody is e-mailed but the owner, so the app cannot check that the visitor owns the address.
 * What the owner approves is the device that is waiting, and the code on its screen is how the owner
 * can be sure it is their friend's ("what does your screen say?"). The owner's own addresses are
 * different: nobody can approve their way into being the owner, and the owner has no password. They
 * get a sign-in link by e-mail, and the session opens in the browser that opens the link.
 *
 * Only hashes are stored: of tokens (sha256) and of passwords (password_hash); a copy of the
 * database opens no session.
 */
final class SignIn
{
    /** paylasim.sh and paylasim.bat publish only a version that has this line: before it, an e-mail address alone let anybody in. */
    public const PASSWORD_SIGNIN = 2;
    public const SESSION_COOKIE = 'fs_session';
    public const DEVICE_COOKIE = 'fs_device';
    public const KNOWN_COOKIE = 'fs_known';                  // "this browser signed in as this address before": not a credential
    public const KNOWN_DAYS = 400;
    public const REQUEST_DAYS = 7;
    public const OWNER_LINK_MINUTES = 30;
    public const REMEMBER_DAYS = 30, REMEMBER_IDLE_DAYS = 14;
    public const BRIEF_HOURS = 12, BRIEF_IDLE_MINUTES = 120;
    public const LEGACY_DAYS = 45, LEGACY_IDLE_DAYS = 14;    // sessions made before v2 (remember IS NULL)
    public const PASSWORD_MIN = 8, PASSWORD_MAX = 256, PASSWORD_MAX_BYTES = 1024;
    public const MAX_SESSIONS_PER_EMAIL = 20;
    /** The old path opened its session after mailing the owner (up to 12 s per owner address): how far after its request it may come. */
    private const UNAPPROVED_WINDOW_S = 120;
    private const MAX_PENDING_PER_EMAIL = 3;
    private const MAX_REQUESTS_PER_HOUR = 20;      // everybody together: the door has a pace
    private const MAX_WRONG_CODES_PER_HOUR = 10;    // from one address; then that address waits
    private const MAX_WRONG_CODES_ALL = 300;        // from everywhere; then the door closes for the hour (the code has ~50 bits)
    private const MAX_MAILS_PER_DAY = 40;
    private const FAILS_EMAIL_15M = 5, FAILS_EMAIL_DAY = 20, FAILS_IP_15M = 20, FAILS_ALL_HOUR = 300;
    /** Minutes between two mails about the same address, counted per kind of row: a login notice never silences a request. */
    private const MAIL_GAP_MIN = ['guest' => 10, 'owner' => 1, 'login' => 10];

    /** One answer for every failed sign-in: unknown, owner, waiting, blocked, no password yet, wrong password. */
    public const WRONG = 'E-posta ya da şifre hatalı.';
    public const OWNER_NO_PASSWORD = 'Sahip hesabı şifreyle girmez: yeni bir cihazda giriş sayfasındaki "Giriş bağlantısı iste"yi ya da Sistem\'deki "Kendi giriş bağlantım"ı kullan.';
    public const VOUCH_FIRST = 'Bu cihaz eski yolla, onaysız açıldı. Şifre belirleyebilmen için uygulamanın sahibinin bu oturumu Sistem sayfasında "Tanıdık" diye işaretlemesi gerekiyor; ona yaz. Ya da başka bir tarayıcıda giriş sayfasının "Davetle kayıt ol" sekmesinden şifreni belirleyip onay iste.';
    private const BAD_INVITE = 'Davet kodu geçersiz. Sana gönderilen bağlantıdaki kodu kullan ya da uygulamanın sahibine sor.';
    private const COMMON_TEXT = 'Bu şifre çok yaygın, kolayca tahmin edilir. Başka bir şifre seç: birkaç kelimeyi yan yana yazmak hem kolay hatırlanır hem zor tahmin edilir.';

    /** Columns added after the first version: added where missing (ensureTables). */
    private const ADDED_COLUMNS = [
        'access_people'   => ['pass_hash' => 'VARCHAR(255) NULL', 'pass_set_at' => 'TIMESTAMP NULL'],
        'access_requests' => ['pass_hash' => 'VARCHAR(255) NULL', 'remember' => 'TINYINT(1) NOT NULL DEFAULT 0'],
        'access_sessions' => ['remember' => 'TINYINT(1) NULL', 'via' => 'VARCHAR(10) NULL', 'known_hash' => 'CHAR(64) NULL', 'ip' => 'VARCHAR(45) NULL'],
    ];

    /** Passwords nobody should pick, folded (fold()); at least 8 characters each. */
    private const COMMON = [
        'password', 'password1', 'password12', 'password123', 'passw0rd', 'p@ssw0rd', '12345678', '123456789', '1234567890', '12345678910',
        '11111111', '111111111', '00000000', '000000000', '12341234', '11223344', '12121212', '123123123', '1234512345', '987654321',
        '9876543210', '88888888', '99999999', '77777777', '66666666', '55555555', '44444444', '33333333', '22222222', '147258369',
        '159753456', '741852963', 'qwerty123', 'qwerty12', 'qwerty1234', 'qwertyui', 'qwertyuiop', '1q2w3e4r', '1q2w3e4r5t', '1qaz2wsx',
        'zaq12wsx', 'q1w2e3r4', 'asdfghjk', 'asdfghjkl', 'asdf1234', 'zxcvbnm1', 'abcd1234', 'abc12345', 'abc123456', 'abcdefgh',
        '123qweasd', 'qweasdzxc', '1234qwer', 'qwer1234', '12345678a', 'a12345678', 'aa123456', 'iloveyou', 'iloveyou1', 'sunshine',
        'princess', 'football', 'baseball', 'superman', 'starwars', 'whatever', 'trustno1', 'welcome1', 'welcome123', 'letmein1',
        'monkey123', 'dragon12', 'dragon123', 'master123', 'shadow123', 'batman12', 'michael1', 'jennifer', 'computer', 'internet',
        'admin123', 'administrator', 'changeme', 'default1', 'sifre123', 'sifre1234', 'sifresifre', 'sifrem123', 'parola123', 'parola1234',
        'galatasaray', 'galatasaray1905', 'aslan1905', 'fenerbahce', 'fenerbahce1907', 'kanarya1907', 'besiktas', 'besiktas1903',
        'kartal1903', 'trabzonspor', 'trabzonspor1967', 'bursaspor', 'istanbul', 'istanbul34', 'ankara06', 'turkiye1', 'turkiye123',
        'ataturk1881', 'mustafakemal', 'seviyorum', 'seniseviyorum', 'askim123', 'canim123', 'canimsin', 'sevgilim', 'bebegim1',
        'kardesim', 'annecigim', 'babacigim', 'bismillah', 'elhamdulillah', 'mehmet123', 'ahmet123', 'mustafa123', 'ayse1234', 'fatma123',
        'emine123', 'finsent1', 'finsent123', 'finsent2026', 'finsent2027', 'borsa123', 'borsaistanbul', 'hisse123', 'yatirim1',
        'yatirim123', 'para1234', 'zengin123', 'kripto123', 'bitcoin1', 'bitcoin123', 'binance1', 'binance123', 'ethereum',
        'qwerty12345', 'password1234', 'sifre12345', 'turkiye1923', 'cumhuriyet1923', 'besiktas123', 'fener1907', 'galata1905',
    ];
    /** Keys in a row and counting: a password that is part of one of these (or of one read backwards) is no password. */
    private const RUNS = ['01234567890123456789', 'abcdefghijklmnopqrstuvwxyz', 'qwertyuiopasdfghjklzxcvbnm'];

    private static bool $ensured = false;

    /**
     * The three tables, and the columns added since the first version, made where missing. Under Apache PHP forgets
     * its static variables after every request, and every request asks for its session: a marker file in this
     * server's temporary folder, named after the database and this file's version, says it was done (the
     * TradeBots pattern), so the DDL runs once per container start and code change, not once per request.
     */
    public static function ensureTables(): void
    {
        if (self::$ensured) {
            return;
        }
        $mark = self::schemaMark();
        if (is_file($mark)) {
            self::$ensured = true;
            return;
        }
        $email = 'VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL';
        Db::exec("CREATE TABLE IF NOT EXISTS access_people (
            email       $email PRIMARY KEY,
            name        VARCHAR(80)  NULL,
            status      VARCHAR(10)  NOT NULL DEFAULT 'pending',
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            decided_at  TIMESTAMP    NULL,
            pass_hash   VARCHAR(255) NULL,
            pass_set_at TIMESTAMP    NULL
        ) ENGINE=InnoDB");
        Db::exec("CREATE TABLE IF NOT EXISTS access_requests (
            id          BIGINT AUTO_INCREMENT PRIMARY KEY,
            email       $email,
            name        VARCHAR(80)  NULL,
            kind        VARCHAR(8)   NOT NULL DEFAULT 'guest',
            status      VARCHAR(10)  NOT NULL DEFAULT 'pending',
            code        CHAR(6)      NOT NULL,
            device_hash CHAR(64)     NULL,
            link_hash   CHAR(64)     NULL,
            device      VARCHAR(120) NULL,
            ip          VARCHAR(45)  NULL,
            mailed_at   TIMESTAMP    NULL,
            created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            decided_at  TIMESTAMP    NULL,
            expires_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            pass_hash   VARCHAR(255) NULL,
            remember    TINYINT(1)   NOT NULL DEFAULT 0,
            UNIQUE KEY uq_access_device (device_hash),
            KEY idx_access_req_status (status, created_at),
            KEY idx_access_req_email (email, created_at)
        ) ENGINE=InnoDB");
        Db::exec("CREATE TABLE IF NOT EXISTS access_sessions (
            id         BIGINT AUTO_INCREMENT PRIMARY KEY,
            token_hash CHAR(64)     NOT NULL,
            email      $email,
            device     VARCHAR(120) NULL,
            created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
            revoked_at TIMESTAMP    NULL,
            remember   TINYINT(1)   NULL,
            via        VARCHAR(10)  NULL,
            known_hash CHAR(64)     NULL,
            ip         VARCHAR(45)  NULL,
            UNIQUE KEY uq_access_session (token_hash),
            KEY idx_access_session_email (email)
        ) ENGINE=InnoDB");
        // tables made before v2: CREATE TABLE IF NOT EXISTS does not touch them, so each missing column is added by
        // itself; two processes may add the same one at the same moment, and the loser's "duplicate column" is fine
        $have = [];
        foreach (Db::all("SELECT TABLE_NAME AS t, COLUMN_NAME AS c FROM information_schema.COLUMNS
                           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ('access_people', 'access_requests', 'access_sessions')") as $r) {
            $have[strtolower((string) $r['t'])][] = strtolower((string) $r['c']);
        }
        foreach (array_keys(self::ADDED_COLUMNS) as $table) {
            foreach (self::missingColumns($table, $have[$table] ?? []) as $col => $def) {
                try {
                    Db::exec("ALTER TABLE $table ADD COLUMN `$col` $def");
                } catch (\PDOException $e) {
                    if (!str_contains($e->getMessage(), 'Duplicate column') && !str_contains($e->getMessage(), '1060')) {
                        throw $e;
                    }
                }
            }
        }
        self::markUnapproved();
        self::$ensured = true;
        @touch($mark);
    }

    private static function schemaMark(): string
    {
        $db = Config::get('MYSQL_HOST', '') . '|' . Config::get('MYSQL_PORT', '') . '|' . Config::get('MYSQL_DATABASE', '');
        return sys_get_temp_dir() . '/finsent_schema_signin_' . substr(md5($db . '|' . filemtime(__FILE__) . '|' . filesize(__FILE__)), 0, 16);
    }

    /**
     * The columns a table with these columns lacks (pure; tested).
     * @param list<string> $have lower-case names
     * @return array<string,string> name => definition
     */
    public static function missingColumns(string $table, array $have): array
    {
        return array_filter(self::ADDED_COLUMNS[$table] ?? [], fn($col) => !in_array($col, $have, true), ARRAY_FILTER_USE_KEY);
    }

    /**
     * Sessions the old e-mail-only path opened (an approved address typed on a new device got in at once, commit
     * 88d4a3a) are marked 'onaysiz': they keep working, but cannot set a first password or end other sessions until
     * the owner vouches for them in Sistem. Such a request row was inserted as approved, flipped to used in the same
     * PHP request that opened the session, and never decided by the owner (decided_at is set only by decide()); the
     * session came after the owner's mail went out, so up to UNAPPROVED_WINDOW_S after the row.
     * It fails closed: a guest's session from before v2 counts as approved only when a request the owner decided, of
     * the same address and device, came before it (every guest session the old code opened came from such a row or
     * from the old path); every other one is marked too. The owner's own sessions are left alone.
     * Idempotent: run when the schema mark is made, on every owner's Sistem load (overview), and before a session
     * without a mark sets a first password or ends other sessions (currentVia), which also catches a session the
     * old code opened during the deploy overlap. Nothing is revoked. @return int sessions marked now
     */
    public static function markUnapproved(): int
    {
        $n = Db::exec("UPDATE access_sessions s
                         JOIN access_requests r
                           ON r.email = s.email AND r.kind = 'guest' AND r.status = 'used' AND r.decided_at IS NULL
                          AND s.device <=> r.device
                          AND s.created_at BETWEEN r.created_at AND DATE_ADD(r.created_at, INTERVAL " . self::UNAPPROVED_WINDOW_S . " SECOND)
                          SET s.via = 'onaysiz', s.ip = COALESCE(s.ip, r.ip)
                        WHERE s.via IS NULL");
        $owners = Auth::ownerEmails();
        $notOwner = $owners ? ' AND s.email NOT IN (' . implode(', ', array_fill(0, count($owners), '?')) . ')' : '';
        $n += Db::exec("UPDATE access_sessions s SET s.via = 'onaysiz'
                         WHERE s.via IS NULL$notOwner
                           AND NOT EXISTS (SELECT 1 FROM access_requests r
                                            WHERE r.email = s.email AND r.kind = 'guest' AND r.status = 'used' AND r.decided_at IS NOT NULL
                                              AND r.device <=> s.device AND r.decided_at <= DATE_ADD(s.created_at, INTERVAL 60 SECOND))", $owners);
        // trusted rows nobody collected
        Db::exec("UPDATE access_requests SET status = 'expired', device_hash = NULL, link_hash = NULL
                   WHERE kind = 'guest' AND status = 'approved' AND decided_at IS NULL");
        if ($n > 0) {
            error_log("[finsent] sign-in v2: $n sessions opened without approval are marked 'onaysiz'");
        }
        return $n;
    }

    /**
     * How a session was opened, as the database says it now. A session without a mark (one from before v2, or one the
     * old code opened after the last markUnapproved) is looked at again first: a first password and ending other
     * sessions never go by what the request read at its start.
     */
    public static function currentVia(int $session, ?string $via): ?string
    {
        if ($via !== null) {
            return $via;
        }
        self::ensureTables();
        self::markUnapproved();
        $row = Db::one('SELECT via FROM access_sessions WHERE id = ?', [$session]);
        return $row && $row['via'] !== null ? (string) $row['via'] : null;
    }

    // ------------------------------------------------------------------ small pure pieces (tested)
    /** A code as people type it: letters and digits, upper case. */
    public static function normCode(string $code): string
    {
        return strtoupper(preg_replace('/[^A-Za-z0-9]/', '', $code) ?? '');
    }

    /** Ten characters without the look-alikes (0/O, 1/I/L): about 50 bits. */
    public static function newCode(): string
    {
        $abc = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789';
        $out = '';
        for ($i = 0; $i < 10; $i++) {
            $out .= $abc[random_int(0, strlen($abc) - 1)];
        }
        return $out;
    }

    /** What a visitor typed as their name: one line, no control characters, at most 60 characters. */
    public static function cleanName(string $name): string
    {
        $name = preg_replace('/[\p{C}<>"]+/u', ' ', $name) ?? '';
        return mb_substr(trim(preg_replace('/\s+/u', ' ', $name) ?? ''), 0, 60);
    }

    /** "Chrome · Android" from a User-Agent header: enough for the owner to recognise a friend's device. */
    public static function deviceLabel(string $agent): string
    {
        $browser = match (true) {
            str_contains($agent, 'Edg/') || str_contains($agent, 'EdgA/') || str_contains($agent, 'EdgiOS/') => 'Edge',
            str_contains($agent, 'OPR/') => 'Opera',
            str_contains($agent, 'SamsungBrowser/') => 'Samsung Internet',
            str_contains($agent, 'Firefox/') || str_contains($agent, 'FxiOS/') => 'Firefox',
            str_contains($agent, 'Chrome/') || str_contains($agent, 'CriOS/') => 'Chrome',
            str_contains($agent, 'Safari/') => 'Safari',
            default => 'Bilinmeyen tarayıcı',
        };
        $system = match (true) {
            str_contains($agent, 'Android') => 'Android',
            str_contains($agent, 'iPhone') => 'iPhone',
            str_contains($agent, 'iPad') => 'iPad',
            str_contains($agent, 'Windows') => 'Windows',
            str_contains($agent, 'Mac OS X') || str_contains($agent, 'Macintosh') => 'Mac',
            str_contains($agent, 'Linux') => 'Linux',
            default => 'bilinmeyen cihaz',
        };
        return "$browser · $system";
    }

    /** "472 913": how the six digits are shown and read out. */
    public static function showCode(string $code): string
    {
        return substr($code, 0, 3) . ' ' . substr($code, 3);
    }

    /** An address as people type it on a phone: spaces, zero-width characters, a Turkish keyboard's İ/ı, capitals. */
    public static function normEmail(string $raw): string
    {
        $e = preg_replace('/[\s\x{200B}-\x{200D}\x{FEFF}]+/u', '', $raw) ?? '';
        return mb_strtolower(strtr($e, ['İ' => 'i', 'ı' => 'i']));
    }

    public static function validEmail(string $e): bool
    {
        return filter_var($e, FILTER_VALIDATE_EMAIL) !== false && strlen($e) <= 190;
    }

    /**
     * Why a sign-in attempt is not even looked at, or null. Every browser obeys the per-address and per-IP limits; a
     * browser known for this address (fs_known) skips the day's and everybody's limits, so a stranger cannot lock a
     * friend out of their own phone. The per-IP limit is advisory: the address comes from a header the client sets.
     */
    public static function loginRefusal(int $email15, int $emailDay, int $ip15, int $allHour, bool $known): ?string
    {
        if ($email15 >= self::FAILS_EMAIL_15M) {
            return 'Bu adresle çok fazla hatalı deneme yapıldı. 15 dakika sonra yeniden dene.';
        }
        if ($ip15 >= self::FAILS_IP_15M) {
            return 'Çok fazla hatalı deneme yapıldı. 15 dakika sonra yeniden dene.';
        }
        if (!$known && $emailDay >= self::FAILS_EMAIL_DAY) {
            return 'Bu adresle bugün çok fazla hatalı deneme yapıldı. Yarın yeniden dene ya da uygulamanın sahibine yaz.';
        }
        if (!$known && $allHour >= self::FAILS_ALL_HOUR) {
            return 'Şu an çok fazla hatalı deneme var. Bir saat sonra yeniden dene.';
        }
        return null;
    }

    /** [hard seconds, idle seconds] of a session: true = remembered, false = not, null = made before v2. @return array{int,int} */
    public static function lifetime(?bool $remember): array
    {
        return match ($remember) {
            true => [self::REMEMBER_DAYS * 86400, self::REMEMBER_IDLE_DAYS * 86400],
            false => [self::BRIEF_HOURS * 3600, self::BRIEF_IDLE_MINUTES * 60],
            null => [self::LEGACY_DAYS * 86400, self::LEGACY_IDLE_DAYS * 86400],
        };
    }

    /** Whether a session row (already not revoked and with expires_at > NOW()) still lets its holder in. */
    public static function sessionVerdict(?int $remember, int $age, int $idle, bool $isOwner, ?string $personStatus): bool
    {
        [$hard, $idleMax] = self::lifetime($remember === null ? null : $remember === 1);
        if ($age > $hard || $idle > $idleMax) {
            return false;
        }
        return $isOwner || $personStatus === 'approved';       // removed or blocked: out at once
    }

    private static function alias(string $s): string
    {
        if (!preg_match('/^[a-z]{1,3}$/', $s)) {
            throw new \InvalidArgumentException('a table alias is one to three small letters');
        }
        return $s;
    }

    /** A session's hard lifetime in seconds, as SQL on alias $s (lifetime(), read at query time: no row is rewritten). */
    public static function hardSql(string $s): string
    {
        $s = self::alias($s);
        [$r] = self::lifetime(true);
        [$b] = self::lifetime(false);
        [$l] = self::lifetime(null);
        return "CASE WHEN $s.remember = 1 THEN $r WHEN $s.remember = 0 THEN $b ELSE $l END";
    }

    /** A session's idle limit in seconds, as SQL on alias $s. */
    public static function idleSql(string $s): string
    {
        $s = self::alias($s);
        [, $r] = self::lifetime(true);
        [, $b] = self::lifetime(false);
        [, $l] = self::lifetime(null);
        return $r === $l ? "CASE WHEN $s.remember = 0 THEN $b ELSE $r END"
            : "CASE WHEN $s.remember = 1 THEN $r WHEN $s.remember = 0 THEN $b ELSE $l END";
    }

    /** A session that still counts, as SQL on alias $s. */
    public static function liveSql(string $s): string
    {
        $s = self::alias($s);
        return "$s.revoked_at IS NULL AND $s.expires_at > NOW() AND TIMESTAMPDIFF(SECOND, $s.created_at, NOW()) <= " . self::hardSql($s)
            . " AND TIMESTAMPDIFF(SECOND, $s.last_seen, NOW()) <= " . self::idleSql($s);
    }

    /** When a session ends at the latest (shown to people), as SQL on alias $s. */
    public static function endsSql(string $s): string
    {
        $s = self::alias($s);
        return "LEAST($s.expires_at, DATE_ADD($s.created_at, INTERVAL (" . self::hardSql($s) . ") SECOND))";
    }

    /**
     * What a request for this address is, for the owner: ignored (the owner's address or a blocked one: it waits in
     * silence) | new | device (in, without a password) | reset (in, with one) | old (in, and the request was made
     * before v2: it carries no password, so approving it lets that device in and changes no password).
     * @param array<string,mixed>|null $person status and has_password of access_people, or null when there is no row
     */
    public static function requestKind(?array $person, bool $owner, bool $withPassword = true): string
    {
        if ($owner || ($person['status'] ?? '') === 'blocked') {
            return 'ignored';
        }
        if (($person['status'] ?? '') !== 'approved') {
            return 'new';
        }
        if (!$withPassword) {
            return 'old';
        }
        return empty($person['has_password']) ? 'device' : 'reset';
    }

    /**
     * Subject, title, lead, button, foot and facts of each mail to the owner (and of the /onay/ page).
     * $facts: name (typed with the request), stored_name (access_people.name), email, device, ip, code (six digits).
     * @return array{subject: string, title: string, lead: string, button: string, foot: string, facts: array<string,string>}
     */
    public static function mailText(string $kind, array $facts): array
    {
        $typed = trim((string) ($facts['name'] ?? ''));
        $stored = trim((string) ($facts['stored_name'] ?? ''));
        $email = (string) ($facts['email'] ?? '');
        $device = (string) ($facts['device'] ?? '');
        $ip = (string) ($facts['ip'] ?? '');
        $code = isset($facts['code']) ? self::showCode((string) $facts['code']) : '';
        $wait = 'İstek ' . self::REQUEST_DAYS . ' gün bekler.';
        $twoNames = ['Kayıtlı ad' => $stored !== '' ? $stored : '–', 'Yazılan ad' => $typed !== '' ? $typed : '–'];
        $seen = ['E-posta' => $email, 'Cihaz' => $device, 'Adres' => $ip];
        switch ($kind) {
            case 'new':
                $who = $typed !== '' ? $typed : $email;
                return ['subject' => "FinSent: $who kayıt olmak istiyor (kod $code)", 'title' => "$who kayıt olmak istiyor",
                        'lead' => 'Davet bağlantını kullanan biri hesap açmak istiyor. Onaylarsan bu cihaz içeri alınır; sonra her cihazdan e-posta ve şifresiyle girer.',
                        'button' => 'İsteği aç',
                        'foot' => "Emin değilsen arkadaşına ekranındaki kodu sor: aynı kodu söylüyorsa bekleyen cihaz onundur. $wait",
                        'facts' => ['Ad' => $who] + $seen + ['Doğrulama kodu' => $code]];
            case 'device':
            case 'reset':
            case 'old':
                $who = $stored !== '' ? $stored : ($typed !== '' ? $typed : $email);
                return ['subject' => $kind !== 'reset' ? "FinSent: $who yeni bir cihazdan girmek istiyor (kod $code)" : "FinSent: $who şifresini yenilemek istiyor (kod $code)",
                        'title' => $kind !== 'reset' ? "$who yeni bir cihazdan girmek istiyor" : "$who şifresini yenilemek istiyor",
                        'lead' => match ($kind) {
                            'device' => 'Bu adres zaten içeride ama henüz şifresi yok. Onaylarsan bu cihaz içeri alınır ve yazdığı şifre belirlenir. Adresi bilen başka biri de olabilir: kodu arkadaşına sormadan onaylama.',
                            'reset' => 'Bu adres zaten içeride ve şifresi var. Onaylarsan yazdığı yeni şifre geçerli olur; eski şifresi ve bütün cihazlarındaki oturumları kapanır. Adresi bilen başka biri de olabilir: kodu arkadaşına sormadan onaylama.',
                            default => 'Bu adres zaten içeride. İstek şifreli girişten önce yapıldı, içinde şifre yok: onaylarsan yalnızca bu cihaz içeri alınır, şifresi değişmez. Adresi bilen başka biri de olabilir: kodu arkadaşına sormadan onaylama.',
                        },
                        'button' => 'İsteği aç',
                        'foot' => "Tanımıyorsan yalnızca reddet; adresi engellemen gerekmez. $wait",
                        'facts' => $twoNames + $seen + ['Doğrulama kodu' => $code]];
            case 'login':
                $who = $stored !== '' ? $stored : $email;
                return ['subject' => "FinSent: $who yeni bir cihazdan girdi", 'title' => "$who yeni bir cihazdan girdi",
                        'lead' => "$who ($email) şifresiyle, bu adrese daha önce girilmemiş bir cihazdan giriş yaptı. Bu o değilse Sistem sayfasından oturumu kapat, şifresini sil ya da adresi engelle.",
                        'button' => 'Sistem sayfasını aç',
                        'foot' => 'Bir şey yapman gerekmiyor; yalnızca bilgin olsun diye gönderildi.',
                        'facts' => ['Ad' => $who] + $seen];
            case 'flood':
                return ['subject' => "FinSent: $email için çok sayıda hatalı şifre denemesi", 'title' => "$email için çok sayıda hatalı şifre denemesi",
                        'lead' => 'Son 24 saatte bu adresle ' . self::FAILS_EMAIL_DAY . ' hatalı şifre denendi. Yeni cihazlardan giriş bir süre kapalı; arkadaşının daha önce girdiği cihazlar etkilenmez. Tanımadığın bir şeyse arkadaşına haber ver.',
                        'button' => 'Sistem sayfasını aç', 'foot' => '',
                        'facts' => ['Ad' => $stored !== '' ? $stored : '–'] + $seen];
            case 'owner':
                return ['subject' => 'FinSent giriş bağlantın', 'title' => 'Giriş bağlantın',
                        'lead' => 'Bu bağlantı seni uygulamanın sahibi olarak içeri alır. ' . self::OWNER_LINK_MINUTES . ' dakika geçerlidir ve bir kez kullanılır.',
                        'button' => 'Giriş yap',
                        'foot' => 'Bu isteği sen yapmadıysan hiçbir şey yapma: bağlantıyı açmayan kimse giremez.',
                        'facts' => ['Cihaz' => $device, 'Adres' => $ip]];
        }
        throw new \InvalidArgumentException("no mail of kind $kind");
    }

    // ------------------------------------------------------------------ passwords
    /** Lower case without Turkish letters and the spaces around: what two passwords are compared as. */
    private static function fold(string $s): string
    {
        return mb_strtolower(strtr(trim($s), ['İ' => 'i', 'I' => 'i', 'ı' => 'i', 'Ş' => 's', 'ş' => 's', 'Ğ' => 'g', 'ğ' => 'g',
                                              'Ü' => 'u', 'ü' => 'u', 'Ö' => 'o', 'ö' => 'o', 'Ç' => 'c', 'ç' => 'c']));
    }

    private static function isRun(#[\SensitiveParameter] string $f): bool
    {
        foreach (self::RUNS as $run) {
            if (str_contains($run, $f) || str_contains(strrev($run), $f)) {
                return true;
            }
        }
        return false;
    }

    /**
     * Why a password will not do, or null (pure; tested). Length, no invisible characters, not the address or the
     * name, not a common one; no composition rules. The password is stored as typed (no trimming, no normalisation).
     */
    public static function passwordProblem(#[\SensitiveParameter] string $pw, string $email, string $name = ''): ?string
    {
        $long = 'Şifre en çok ' . self::PASSWORD_MAX . ' karakter olabilir.';
        if (strlen($pw) > self::PASSWORD_MAX_BYTES) {
            return $long;
        }
        if (!mb_check_encoding($pw, 'UTF-8')) {
            return 'Şifrede geçersiz bir karakter var.';
        }
        if (preg_match('/\p{Cc}/u', $pw)) {
            return 'Şifrede görünmeyen karakter olamaz.';             // NUL, tabs, new lines: a NUL never reaches bcrypt
        }
        $n = mb_strlen($pw, 'UTF-8');
        if ($n < self::PASSWORD_MIN) {
            return 'Şifre en az ' . self::PASSWORD_MIN . ' karakter olmalı.';
        }
        if ($n > self::PASSWORD_MAX) {
            return $long;
        }
        $f = self::fold($pw);
        $local = self::fold(explode('@', $email)[0]);
        if ($f === self::fold($email) || ($local !== '' && $f === $local)) {
            return 'Şifre e-posta adresinle aynı olamaz.';
        }
        $nm = self::fold($name);
        if ($nm !== '' && ($f === $nm || $f === str_replace(' ', '', $nm))) {
            return 'Şifre adınla aynı olamaz.';
        }
        if (in_array($f, self::COMMON, true) || self::isRun($f) || preg_match('/^(.)\1*$/us', $f)) {
            return self::COMMON_TEXT;
        }
        return null;
    }

    /**
     * The hash an address without one is checked against, so that every failed sign-in costs one password_verify.
     * Made at run time once per container (no constant pasted into the code): it always has the running
     * PASSWORD_DEFAULT's algorithm and cost.
     */
    public static function dummyHash(): string
    {
        $file = sys_get_temp_dir() . '/finsent_dummy_hash';
        $h = is_file($file) ? trim((string) @file_get_contents($file)) : '';
        if ($h === '' || password_get_info($h)['algo'] === null || password_needs_rehash($h, PASSWORD_DEFAULT)) {
            $h = password_hash(bin2hex(random_bytes(32)), PASSWORD_DEFAULT);
            $tmp = $file . '.' . getmypid() . '.' . bin2hex(random_bytes(4)) . '.tmp';
            if (@file_put_contents($tmp, $h) !== false) {
                @rename($tmp, $file);
            }
        }
        return $h;
    }

    /** password_verify, with a password holding a NUL checked as the empty string: it never matches, bcrypt never sees it. */
    private static function verify(#[\SensitiveParameter] string $pw, string $hash): bool
    {
        return password_verify(str_contains($pw, "\0") ? '' : $pw, $hash);
    }

    // ------------------------------------------------------------------ the invite code and the address
    /** The code in the link the owner hands out. Without it nobody can even ask (and so nobody can fill the owner's inbox). */
    public static function inviteCode(): string
    {
        $fixed = Config::get('FINSENT_INVITE_CODE');
        if ($fixed !== null && self::normCode($fixed) !== '') {
            return self::normCode($fixed);
        }
        $code = Settings::get('invite_code');
        if ($code === null || $code === '') {
            $code = self::newCode();
            Settings::set('invite_code', $code);
        }
        return $code;
    }

    /** A new code: links handed out before stop working for people who have not asked yet. */
    public static function rotateInvite(): string
    {
        if (Config::get('FINSENT_INVITE_CODE') !== null) {
            throw new HttpError(400, 'Davet kodu .env içinde sabitlenmiş (FINSENT_INVITE_CODE); oradan değiştir.');
        }
        $code = self::newCode();
        Settings::set('invite_code', $code);
        return $code;
    }

    /** The owner's display name (app_settings.owner_name), read directly: no CREATE TABLE on every /api/me. */
    public static function ownerName(): ?string
    {
        try {
            $row = Db::one('SELECT v FROM app_settings WHERE k = ?', ['owner_name']);
        } catch (\PDOException) {
            return null;                                       // a database without the settings table yet
        }
        return $row && (string) $row['v'] !== '' ? (string) $row['v'] : null;
    }

    /**
     * The address the shared copy is reached at, for the links in the owner's mail. From the
     * settings when known (addresses()); the request's own host only as a last resort, because a
     * link in a mail must not follow a forged Host header.
     */
    public static function baseUrl(): string
    {
        foreach (self::addresses() as $u) {
            if ($u !== null && preg_match('#^https?://[A-Za-z0-9.-]+(:\d+)?$#', rtrim($u, '/'))) {
                return rtrim($u, '/');
            }
        }
        $host = (string) ($_SERVER['HTTP_HOST'] ?? '');
        if (!preg_match('/^[A-Za-z0-9.-]+(:\d+)?$/', $host)) {
            $host = 'localhost';
        }
        $https = ($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https' || (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
            || str_contains((string) ($_SERVER['HTTP_CF_VISITOR'] ?? ''), '"scheme":"https"');
        return ($https ? 'https://' : 'http://') . $host;
    }

    /**
     * Where the copy says it is, most trusted first: what the owner set (FINSENT_PUBLIC_URL), what
     * the host gives the service (RENDER_EXTERNAL_URL: on Render the address is known without anybody
     * typing it), what a command on this machine recorded (a tunnel's address). The last one is a
     * read of the database: it is made only when the settings did not say.
     * @return iterable<?string>
     */
    private static function addresses(): iterable
    {
        yield Config::get('FINSENT_PUBLIC_URL');
        yield Config::get('RENDER_EXTERNAL_URL');
        yield self::recordedUrl();
    }

    /**
     * Leaves the address the host gave this copy in the database: when the host starts the service,
     * and looked at again once an hour (a file check in between). The owner's machine reads it
     * there (pipeline: finsent.cloud.copy_url): to warm the copy after a push and to write the
     * owner's sign-in link without being told the address. Only the host's own word counts, never
     * an address a request named.
     */
    public static function rememberUrl(): void
    {
        $u = rtrim((string) Config::get('RENDER_EXTERNAL_URL', ''), '/');
        if (!preg_match('#^https://[A-Za-z0-9.-]+$#', $u)) {
            return;
        }
        $mark = sys_get_temp_dir() . '/finsent_url_' . md5($u);
        if (is_file($mark) && time() - (int) @filemtime($mark) < 3600) {
            return;
        }
        try {
            if (Settings::get('copy_url') !== $u) {
                Settings::set('copy_url', $u);
            }
            @touch($mark);
        } catch (\Throwable $e) {
            error_log('[finsent] could not record the address of this copy: ' . $e->getMessage());
        }
    }

    private static function recordedUrl(): ?string
    {
        try {
            $u = Settings::get('public_url');
            return $u === '' ? null : $u;
        } catch (\Throwable) {
            return null;
        }
    }

    /**
     * Whether the visitor reached us over HTTPS: directly, as the tunnel or the host's proxy says,
     * or because the request names the host the copy is published at over https. Cookies are then
     * marked so that the browser never sends them over plain http.
     */
    public static function secure(): bool
    {
        if (($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https' || (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
            || str_contains((string) ($_SERVER['HTTP_CF_VISITOR'] ?? ''), '"scheme":"https"')) {
            return true;
        }
        $host = strtolower((string) ($_SERVER['HTTP_HOST'] ?? ''));
        foreach (self::addresses() as $u) {
            if ($u !== null && $host !== '' && strtolower(rtrim($u, '/')) === 'https://' . $host) {
                return true;
            }
        }
        return false;
    }

    // ------------------------------------------------------------------ signing up (and a new password)
    /**
     * Guessing the invite code is cut short before the code is looked at (per IP, then for everyone); a wrong code
     * leaves a 'refused' row and answers 403. The same door for the sign-up and the owner's link form.
     */
    private static function checkInvite(string $email, string $name, string $invite, string $ip): void
    {
        $wrong = Db::one("SELECT COUNT(*) AS n, COALESCE(SUM(ip = ?), 0) AS mine FROM access_requests
                           WHERE kind = 'guest' AND status = 'refused' AND created_at > DATE_SUB(NOW(), INTERVAL 1 HOUR)", [$ip]);
        if ((int) $wrong['mine'] >= self::MAX_WRONG_CODES_PER_HOUR || (int) $wrong['n'] >= self::MAX_WRONG_CODES_ALL) {
            throw new HttpError(429, 'Çok fazla hatalı deneme oldu. Bir saat sonra yeniden dene.');
        }
        if (!hash_equals(self::inviteCode(), self::normCode($invite))) {
            Db::exec("INSERT INTO access_requests (email, name, kind, status, code, ip, expires_at) VALUES (?, ?, 'guest', 'refused', '000000', ?, NOW())",
                [$email, $name !== '' ? $name : null, $ip]);
            throw new HttpError(403, self::BAD_INVITE);
        }
    }

    /** The door's pace: requests that were looked at in the last hour, everybody together. */
    private static function checkPace(): void
    {
        if ((int) Db::one("SELECT COUNT(*) AS n FROM access_requests WHERE kind IN ('guest', 'owner') AND status <> 'refused'
                             AND created_at > DATE_SUB(NOW(), INTERVAL 1 HOUR)")['n'] >= self::MAX_REQUESTS_PER_HOUR) {
            throw new HttpError(429, 'Şu an çok fazla istek var. Biraz sonra yeniden dene.');
        }
    }

    /**
     * A sign-up, a new device of an address without a password, or a new password: the same form, and the same
     * answer for every address ({device, code}). It never lets anybody in by itself: the request waits for the
     * owner (or, for the owner's address and a blocked one, waits in silence for good). The password is checked
     * here and kept hashed on the request until the owner decides.
     * @param array{ip: string, agent: string} $client
     * @return array{device: string, code: string}
     */
    public static function request(string $email, string $name, #[\SensitiveParameter] string $password, string $invite, bool $remember, array $client): array
    {
        self::ensureTables();
        $email = self::normEmail($email);
        if (!self::validEmail($email)) {
            throw new HttpError(400, 'Geçerli bir e-posta adresi yaz.');
        }
        $name = self::cleanName($name);
        $ip = mb_substr($client['ip'], 0, 45);
        self::checkInvite($email, $name, $invite, $ip);                 // every address: there is no trusted way round it
        if ($name === '') {
            throw new HttpError(400, 'Adını yaz: uygulamada bu adla görünürsün.');
        }
        $why = self::passwordProblem($password, $email, $name);
        if ($why !== null) {
            throw new HttpError(400, $why);
        }
        self::checkPace();

        $owner = in_array($email, Auth::ownerEmails(), true);
        $p = Db::one('SELECT status, name, (pass_hash IS NOT NULL) AS has_password FROM access_people WHERE email = ?', [$email]);
        $kind = self::requestKind($p, $owner);
        if ($p === null && !$owner) {
            // an existing person is never changed here: the typed name stays on the request
            Db::exec("INSERT IGNORE INTO access_people (email, name, status) VALUES (?, ?, 'pending')", [$email, $name]);
        }
        if ($kind !== 'ignored') {
            // a person waits with a few devices at most: the oldest request gives way
            $open = Db::all("SELECT id FROM access_requests WHERE email = ? AND kind = 'guest' AND status = 'pending' ORDER BY created_at DESC, id DESC", [$email]);
            foreach (array_slice($open, self::MAX_PENDING_PER_EMAIL - 1) as $old) {
                Db::exec("UPDATE access_requests SET status = 'expired', device_hash = NULL, link_hash = NULL, pass_hash = NULL WHERE id = ?", [$old['id']]);
            }
        }
        $hash = password_hash($password, PASSWORD_DEFAULT);             // for every kind: every answer takes the same time
        $device = bin2hex(random_bytes(32));
        $link = bin2hex(random_bytes(32));
        $code = sprintf('%06d', random_int(0, 999999));
        $silent = $kind === 'ignored';
        $label = self::deviceLabel($client['agent']);
        Db::exec("INSERT INTO access_requests (email, name, kind, status, code, device_hash, link_hash, device, ip, expires_at, pass_hash, remember)
                  VALUES (?, ?, 'guest', ?, ?, ?, ?, ?, ?, DATE_ADD(NOW(), INTERVAL ? DAY), ?, ?)",
            [$email, $name, $silent ? 'ignored' : 'pending', $code, hash('sha256', $device), $silent ? null : hash('sha256', $link),
             $label, $ip, self::REQUEST_DAYS, $silent ? null : $hash, $remember ? 1 : 0]);
        $id = (int) Db::pdo()->lastInsertId();
        if (!$silent) {
            self::notify($id, 'guest', $kind, $email, ['name' => $name, 'stored_name' => $p['name'] ?? null, 'email' => $email,
                'device' => $label, 'ip' => $ip, 'code' => $code], "/onay/$id.$link");
        }
        return ['device' => $device, 'code' => $code];
    }

    /**
     * Tells the owner by e-mail, unless mail is not set up or the day's share (one for every kind of mail) or this
     * address's share of this kind of row is used up. @return bool whether it went (mailed_at is then set on row $id)
     */
    private static function notify(int $id, string $rowKind, string $mail, string $email, array $facts, string $path, bool $gap = true): bool
    {
        $owners = Auth::ownerEmails();
        if (!$owners || !Mailer::configured()) {
            return false;
        }
        if ((int) Db::one('SELECT COUNT(*) AS n FROM access_requests WHERE mailed_at > DATE_SUB(NOW(), INTERVAL 1 DAY)')['n'] >= self::MAX_MAILS_PER_DAY) {
            return false;
        }
        if ($gap && Db::one('SELECT 1 FROM access_requests WHERE email = ? AND kind = ? AND id <> ? AND mailed_at > DATE_SUB(NOW(), INTERVAL ? MINUTE) LIMIT 1',
                [$email, $rowKind, $id, self::MAIL_GAP_MIN[$rowKind] ?? 10])) {
            return false;
        }
        $t = self::mailText($mail, $facts);
        $url = self::baseUrl() . $path;
        $html = Mailer::layout($t['title'], $t['lead'], $t['facts'], $t['button'], $url, $t['foot']);
        $lines = '';
        foreach ($t['facts'] as $label => $value) {
            $lines .= "$label: $value\n";
        }
        $text = $t['lead'] . "\n\n" . $lines . "\n" . $t['button'] . ":\n$url" . ($t['foot'] !== '' ? "\n\n" . $t['foot'] : '');
        $sent = false;
        foreach ($mail === 'owner' ? [$email] : $owners as $address) {
            $sent = Mailer::send($address, $t['subject'], $html, $text) === null || $sent;
        }
        if ($sent) {
            Db::exec('UPDATE access_requests SET mailed_at = NOW() WHERE id = ?', [$id]);
        }
        return $sent;
    }

    /**
     * What a waiting browser asks every few seconds. Once the owner said yes, the answer carries the session (and
     * the known-browser token), exactly once.
     * @return array{status: string, code?: string, session?: string, known?: string, remember?: bool, name?: ?string}
     */
    public static function status(?string $device, mixed $knownCookie = null): array
    {
        if (!is_string($device) || !preg_match('/^[a-f0-9]{64}$/', $device)) {
            return ['status' => 'none'];
        }
        self::ensureTables();
        $r = Db::one('SELECT id, email, kind, status, code, device, ip, remember, (expires_at < NOW()) AS expired FROM access_requests WHERE device_hash = ?',
            [hash('sha256', $device)]);
        if (!$r) {
            return ['status' => 'none'];
        }
        if (in_array($r['status'], ['pending', 'ignored'], true) && $r['expired']) {
            Db::exec("UPDATE access_requests SET status = 'expired', link_hash = NULL, pass_hash = NULL WHERE id = ? AND status IN ('pending', 'ignored')", [$r['id']]);
            return ['status' => 'expired'];
        }
        if ($r['status'] === 'approved' && $r['kind'] === 'guest') {
            // the owner said yes: this browser gets its session, exactly once
            if (Db::exec("UPDATE access_requests SET status = 'used', device_hash = NULL WHERE id = ? AND status = 'approved'", [$r['id']]) === 1) {
                $s = self::open((string) $r['email'], $r['device'], (bool) $r['remember'], 'onay', self::knownToken($knownCookie), $r['ip']);
                $name = Db::one('SELECT name FROM access_people WHERE email = ?', [$r['email']])['name'] ?? null;
                return ['status' => 'approved', 'session' => $s['token'], 'known' => $s['known'], 'remember' => (bool) $r['remember'], 'name' => $name];
            }
            return ['status' => 'none'];
        }
        return match ($r['status']) {
            'pending', 'ignored' => ['status' => 'pending', 'code' => (string) $r['code']],
            'denied' => ['status' => 'denied'],          // the owner said no: better told than left waiting
            'expired' => ['status' => 'expired'],
            default => ['status' => 'none'],
        };
    }

    private static function knownToken(mixed $cookie): ?string
    {
        return is_string($cookie) && preg_match('/^[a-f0-9]{64}$/', $cookie) ? $cookie : null;
    }

    // ------------------------------------------------------------------ signing in with a password
    /** [failures of this address in 15 minutes, in a day; of this IP in 15 minutes; of everybody in an hour]. @return array{int,int,int,int} */
    private static function failCounts(string $email, string $ip): array
    {
        $all = Db::one("SELECT COUNT(*) AS n, COALESCE(SUM(ip = ? AND created_at > DATE_SUB(NOW(), INTERVAL 15 MINUTE)), 0) AS ip15
                          FROM access_requests WHERE status = 'failed' AND kind = 'login' AND created_at > DATE_SUB(NOW(), INTERVAL 1 HOUR)", [$ip]);
        $mine = Db::one("SELECT COUNT(*) AS n_day, COALESCE(SUM(created_at > DATE_SUB(NOW(), INTERVAL 15 MINUTE)), 0) AS m15
                           FROM access_requests WHERE email = ? AND kind = 'login' AND status = 'failed' AND created_at > DATE_SUB(NOW(), INTERVAL 1 DAY)", [$email]);
        return [(int) $mine['m15'], (int) $mine['n_day'], (int) $all['ip15'], (int) $all['n']];
    }

    /** A sign-in attempt as a row (failed | ok | flood): counted by the limits, listed for the owner. @return int its id */
    private static function loginRow(string $email, string $status, string $device, string $ip): int
    {
        Db::exec("INSERT INTO access_requests (email, kind, status, code, device, ip, expires_at) VALUES (?, 'login', ?, '000000', ?, ?, NOW())",
            [$email, $status, mb_substr($device, 0, 120), $ip]);
        return (int) Db::pdo()->lastInsertId();
    }

    /**
     * POST /api/giris/gir: the address and the password. Every failure is one answer (401 WRONG) after exactly one
     * password_verify; the limits are checked before any hash and count every typed address, whether it exists or not.
     * @param array{ip: string, agent: string} $client
     * @return array{token: string, known: string, name: ?string}
     */
    public static function login(string $email, #[\SensitiveParameter] string $password, bool $remember, array $client, mixed $knownCookie): array
    {
        self::ensureTables();
        $email = self::normEmail($email);
        if ($email === '' || $password === '') {
            throw new HttpError(400, 'E-posta adresini ve şifreni yaz.');
        }
        if (!self::validEmail($email)) {
            throw new HttpError(400, 'Geçerli bir e-posta adresi yaz.');
        }
        $ip = mb_substr($client['ip'], 0, 45);
        $device = self::deviceLabel($client['agent']);
        $knownTok = self::knownToken($knownCookie);
        $known = $knownTok !== null && (bool) Db::one('SELECT 1 FROM access_sessions WHERE email = ? AND known_hash = ? LIMIT 1', [$email, hash('sha256', $knownTok)]);
        [$m15, $day, $ip15, $all] = self::failCounts($email, $ip);
        $why = self::loginRefusal($m15, $day, $ip15, $all, $known);
        if ($why !== null) {
            throw new HttpError(429, $why);                             // nothing recorded, nothing hashed
        }
        $owner = in_array($email, Auth::ownerEmails(), true);
        $p = Db::one('SELECT status, name, pass_hash FROM access_people WHERE email = ?', [$email]);
        $hash = !$owner && ($p['status'] ?? '') === 'approved' ? ($p['pass_hash'] ?? null) : null;
        $ok = self::verify($password, $hash ?? self::dummyHash()) && $hash !== null;
        if (!$ok) {
            self::loginRow($email, 'failed', $device, $ip);
            if (($p['status'] ?? '') === 'approved' && $day + 1 >= self::FAILS_EMAIL_DAY
                && !Db::one("SELECT 1 FROM access_requests WHERE email = ? AND kind = 'login' AND status = 'flood' AND created_at > DATE_SUB(NOW(), INTERVAL 1 DAY) LIMIT 1", [$email])) {
                $flood = self::loginRow($email, 'flood', $device, $ip);
                self::notify($flood, 'login', 'flood', $email, ['stored_name' => $p['name'] ?? null, 'email' => $email, 'device' => $device, 'ip' => $ip],
                    '/#/sistem', false);                                // once a day per address: its own budget, not the gap
            }
            throw new HttpError(401, self::WRONG);
        }
        if (password_needs_rehash($hash, PASSWORD_DEFAULT)) {
            Db::exec('UPDATE access_people SET pass_hash = ? WHERE email = ? AND pass_hash = ?', [password_hash($password, PASSWORD_DEFAULT), $email, $hash]);
        }
        // the browser keeps its token: on a browser two invited people share, each stays known for their own address
        $s = self::open($email, $device, $remember, 'sifre', $knownTok, $ip);
        $okId = self::loginRow($email, 'ok', $device, $ip);
        if (!$known) {
            self::notify($okId, 'login', 'login', $email, ['stored_name' => $p['name'] ?? null, 'email' => $email, 'device' => $device, 'ip' => $ip], '/#/sistem');
        }
        return ['token' => $s['token'], 'known' => $s['known'], 'name' => $p['name'] ?? null];
    }

    /**
     * POST /api/giris/sahip: the owner asks for a sign-in link by mail. The same checks as a sign-up (address, the
     * wrong-code limiter, the invite code, the pace); then a link is made and mailed only when the address is one
     * of the owner's. Any other address: nothing happens, and the controller answers the same. Sending the mail
     * makes the answer slower for the owner's address: that tells it only to someone who holds the invite code, and
     * every invitee knows who invited them.
     * @param array{ip: string, agent: string} $client
     */
    public static function ownerLinkRequest(string $email, string $invite, array $client): void
    {
        self::ensureTables();
        $email = self::normEmail($email);
        if (!self::validEmail($email)) {
            throw new HttpError(400, 'Geçerli bir e-posta adresi yaz.');
        }
        $ip = mb_substr($client['ip'], 0, 45);
        self::checkInvite($email, '', $invite, $ip);
        self::checkPace();
        if (!in_array($email, Auth::ownerEmails(), true)) {
            return;
        }
        self::mailOwnerLink($email, $client);
    }

    /**
     * A one-time sign-in link to the owner's mailbox (and nowhere else). Also what the app's "Kendi giriş bağlantım"
     * does on the shared copy: a session there must not be able to make itself a new, fresh one (the 30-minute rule
     * for a live Binance key, the 30-day end) without the owner's mailbox. @return bool whether the mail went
     * @param array{ip: string, agent: string} $client
     */
    public static function mailOwnerLink(string $email, array $client): bool
    {
        self::ensureTables();
        $email = self::normEmail($email);
        if (!in_array($email, Auth::ownerEmails(), true)) {
            throw new HttpError(400, 'Bu adres sahibin adresleri arasında değil (FINSENT_OWNER_EMAILS).');
        }
        $ip = mb_substr($client['ip'], 0, 45);
        $link = bin2hex(random_bytes(32));
        $label = self::deviceLabel($client['agent']);
        Db::exec("INSERT INTO access_requests (email, kind, status, code, link_hash, device, ip, expires_at)
                  VALUES (?, 'owner', 'pending', ?, ?, ?, ?, DATE_ADD(NOW(), INTERVAL ? MINUTE))",
            [$email, sprintf('%06d', random_int(0, 999999)), hash('sha256', $link), $label, $ip, self::OWNER_LINK_MINUTES]);
        $id = (int) Db::pdo()->lastInsertId();
        return self::notify($id, 'owner', 'owner', $email, ['device' => $label, 'ip' => $ip], "/gir/$id.$link");
    }

    // ------------------------------------------------------------------ sessions
    /**
     * Opens a session for this address and returns its token (the only time it exists outside the visitor's
     * browser) and the browser's known-device token. An address keeps at most MAX_SESSIONS_PER_EMAIL live sessions:
     * the ones used least recently give way.
     * @return array{token: string, known: string}
     */
    public static function open(string $email, ?string $device, bool $remember, string $via, ?string $known, ?string $ip): array
    {
        self::ensureTables();
        $token = bin2hex(random_bytes(32));
        $known ??= bin2hex(random_bytes(32));
        Db::exec('INSERT INTO access_sessions (token_hash, email, device, remember, via, known_hash, ip, expires_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, DATE_ADD(NOW(), INTERVAL ? SECOND))',
            [hash('sha256', $token), $email, $device !== null ? mb_substr($device, 0, 120) : null, $remember ? 1 : 0, $via,
             hash('sha256', $known), $ip !== null && $ip !== '' ? mb_substr($ip, 0, 45) : null, self::lifetime($remember)[0]]);
        $live = Db::all('SELECT s.id FROM access_sessions s WHERE s.email = ? AND ' . self::liveSql('s') . ' ORDER BY s.last_seen DESC, s.id DESC', [$email]);
        foreach (array_slice($live, self::MAX_SESSIONS_PER_EMAIL) as $old) {
            Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE id = ? AND revoked_at IS NULL', [$old['id']]);
        }
        return ['token' => $token, 'known' => $known];
    }

    /**
     * Whose session this cookie is, if it is one that still counts: not revoked, within its hard end and idle limit
     * (read from `remember` at query time; sessions made before v2 by the legacy rule), and its person still in.
     * The end is never moved: a session in use only gets its last_seen, and a request a page makes on its own in a
     * hidden tab ($touch false) not even that, so an unattended browser still reaches the idle end.
     * @return array{email: string, session: int, remember: ?bool, via: ?string, created_at: string, ends_at: string, age: int, name: ?string, has_password: bool}|null
     */
    public static function sessionUser(mixed $token, bool $touch = true): ?array
    {
        if (!is_string($token) || !preg_match('/^[a-f0-9]{64}$/', $token)) {
            return null;
        }
        self::ensureTables();
        $s = Db::one('SELECT s.id, s.email, s.remember, s.via, s.created_at, ' . self::endsSql('s') . ' AS ends_at,
                             TIMESTAMPDIFF(SECOND, s.created_at, NOW()) AS age, TIMESTAMPDIFF(SECOND, s.last_seen, NOW()) AS idle,
                             p.status AS person_status, p.name, (p.pass_hash IS NOT NULL) AS has_password
                        FROM access_sessions s LEFT JOIN access_people p ON p.email = s.email
                       WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > NOW()', [hash('sha256', $token)]);
        if (!$s) {
            return null;
        }
        $remember = $s['remember'] === null ? null : (int) $s['remember'];
        $owner = in_array($s['email'], Auth::ownerEmails(), true);
        if (!self::sessionVerdict($remember, (int) $s['age'], (int) $s['idle'], $owner, $s['person_status'] === null ? null : (string) $s['person_status'])) {
            return null;
        }
        if ($touch && (int) $s['idle'] > 300) {
            Db::exec('UPDATE access_sessions SET last_seen = NOW() WHERE id = ?', [$s['id']]);
        }
        return ['email' => (string) $s['email'], 'session' => (int) $s['id'], 'remember' => $remember === null ? null : $remember === 1,
                'via' => $s['via'] === null ? null : (string) $s['via'], 'created_at' => (string) $s['created_at'], 'ends_at' => (string) $s['ends_at'],
                'age' => (int) $s['age'], 'name' => $s['name'] === null ? null : (string) $s['name'], 'has_password' => (bool) $s['has_password']];
    }

    public static function close(mixed $token): void
    {
        if (is_string($token) && preg_match('/^[a-f0-9]{64}$/', $token)) {
            self::ensureTables();
            Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE token_hash = ? AND revoked_at IS NULL', [hash('sha256', $token)]);
        }
    }

    // ------------------------------------------------------------------ the profile: one's own sessions, name and password
    /** @param array<string,mixed> $r @return array<string,mixed> a session row with its types (id, remember, live, current) */
    private static function sessionRow(array $r): array
    {
        $r['id'] = (int) $r['id'];
        $r['remember'] = $r['remember'] === null ? null : (int) $r['remember'] === 1;
        if (array_key_exists('is_current', $r)) {
            $r['current'] = $r['is_current'];
            unset($r['is_current']);
        }
        foreach (['live', 'current'] as $k) {
            if (array_key_exists($k, $r)) {
                $r[$k] = (bool) $r[$k];
            }
        }
        return $r;
    }

    /** The live sessions of an address, this one ($thisSession) first. @return list<array<string,mixed>> */
    public static function sessions(string $email, int $thisSession): array
    {
        self::ensureTables();
        $rows = Db::all('SELECT s.id, s.device, s.via, s.remember, s.created_at, s.last_seen, ' . self::endsSql('s') . ' AS ends_at, (s.id = ?) AS is_current
                           FROM access_sessions s
                          WHERE s.email = ? AND ' . self::liveSql('s') . '
                          ORDER BY (s.id = ?) DESC, s.last_seen DESC
                          LIMIT ' . self::MAX_SESSIONS_PER_EMAIL, [$thisSession, $email, $thisSession]);
        return array_map([self::class, 'sessionRow'], $rows);
    }

    /**
     * Ends one of the visitor's own sessions (this one included). A session the old path opened without approval
     * ends only itself. @param array{session: int, via: ?string} $me @return bool false when it is not theirs or over
     */
    public static function endSession(string $email, int $id, array $me): bool
    {
        if ($id !== (int) $me['session'] && self::currentVia((int) $me['session'], $me['via'] ?? null) === 'onaysiz') {
            throw new HttpError(403, self::VOUCH_FIRST);
        }
        self::ensureTables();
        return Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE id = ? AND email = ? AND revoked_at IS NULL', [$id, $email]) > 0;
    }

    /** Ends every other live session of the visitor. @param array{session: int, via: ?string} $me @return int how many */
    public static function endOthers(string $email, array $me): int
    {
        if (self::currentVia((int) $me['session'], $me['via'] ?? null) === 'onaysiz') {
            throw new HttpError(403, self::VOUCH_FIRST);
        }
        self::ensureTables();
        return Db::exec('UPDATE access_sessions s SET s.revoked_at = NOW() WHERE s.email = ? AND s.id <> ? AND ' . self::liveSql('s'),
            [$email, (int) $me['session']]);
    }

    /** The name the visitor is shown with: the owner's in the settings, a guest's on their person row. */
    public static function setName(string $email, bool $owner, string $raw): string
    {
        $name = self::cleanName($raw);
        if ($name === '') {
            throw new HttpError(400, 'Adını yaz.');
        }
        if ($owner) {
            Settings::set('owner_name', $name);
        } else {
            self::ensureTables();
            Db::exec('UPDATE access_people SET name = ? WHERE email = ?', [$name, $email]);
        }
        return $name;
    }

    /**
     * Sets or changes the signed-in guest's password. With a password, the current one is needed (a wrong one is
     * counted like a failed sign-in and answered 400, not 401: the visitor stays signed in). Without one, a session
     * the old path opened without approval cannot set the first (currentVia: a session without a mark is looked at
     * again first). Written compare-and-set: a change made elsewhere meanwhile wins (409).
     * @param array{email: string, owner: bool, session: int, via: ?string} $me
     * @param array{ip: string, agent: string} $client
     * @return array{ended: int, known: ?string} the other sessions ended, and the known-browser token to set (if new)
     */
    public static function setPassword(array $me, #[\SensitiveParameter] ?string $current, #[\SensitiveParameter] string $new, bool $endOthers,
                                       mixed $knownCookie, array $client = ['ip' => '', 'agent' => '']): array
    {
        if (!empty($me['owner'])) {
            throw new HttpError(403, self::OWNER_NO_PASSWORD);
        }
        if (Auth::mode() !== 'approval') {
            throw new HttpError(403, 'Bu kopyada şifre yok.');
        }
        self::ensureTables();
        $email = (string) $me['email'];
        $ip = mb_substr((string) $client['ip'], 0, 45);
        [$m15, $day, $ip15, $all] = self::failCounts($email, $ip);
        $why = self::loginRefusal($m15, $day, $ip15, $all, true);
        if ($why !== null) {
            throw new HttpError(429, $why);
        }
        $p = Db::one('SELECT status, name, pass_hash FROM access_people WHERE email = ?', [$email]);
        $old = $p['pass_hash'] ?? null;
        if ($old !== null) {
            if ($current === null || $current === '' || !self::verify($current, (string) $old)) {
                self::loginRow($email, 'failed', self::deviceLabel((string) $client['agent']), $ip);
                throw new HttpError(400, 'Şu anki şifren doğru değil.');
            }
            if ($current === $new) {
                throw new HttpError(400, 'Yeni şifre eskisiyle aynı.');
            }
        } elseif (self::currentVia((int) $me['session'], $me['via'] ?? null) === 'onaysiz') {
            throw new HttpError(403, self::VOUCH_FIRST);          // read now, not when the request began
        }
        $why = self::passwordProblem($new, $email, (string) ($p['name'] ?? ''));
        if ($why !== null) {
            throw new HttpError(400, $why);
        }
        if (Db::exec("UPDATE access_people SET pass_hash = ?, pass_set_at = NOW() WHERE email = ? AND status = 'approved' AND pass_hash <=> ?",
                [password_hash($new, PASSWORD_DEFAULT), $email, $old]) === 0) {
            throw new HttpError(409, 'Şifren az önce başka bir yerde değişti. Sayfayı yenileyip yeniden dene.');
        }
        $ended = 0;
        $id = (int) $me['session'];
        if ($endOthers) {
            $ended = Db::exec('UPDATE access_sessions s SET s.revoked_at = NOW(), s.known_hash = NULL WHERE s.email = ? AND s.id <> ? AND ' . self::liveSql('s'), [$email, $id]);
            Db::exec('UPDATE access_sessions SET known_hash = NULL WHERE email = ? AND id <> ? AND known_hash IS NOT NULL', [$email, $id]);
        }
        // this browser is the friend's own: their first password sign-in from it must not mail the owner
        $known = null;
        $row = Db::one('SELECT known_hash FROM access_sessions WHERE id = ?', [$id]);
        if ($row && $row['known_hash'] === null) {
            $known = self::knownToken($knownCookie) ?? bin2hex(random_bytes(32));
            Db::exec('UPDATE access_sessions SET known_hash = ? WHERE id = ? AND known_hash IS NULL', [hash('sha256', $known), $id]);
        }
        return ['ended' => $ended, 'known' => $known];
    }

    // ------------------------------------------------------------------ the owner's side
    /**
     * The request behind a link from the owner's mail, if the link is the right one and still counts.
     * @return array<string,mixed>|null
     */
    public static function byLink(int $id, string $link, string $kind): ?array
    {
        self::ensureTables();
        $r = Db::one('SELECT id, email, name, kind, status, code, device, ip, created_at, link_hash, (pass_hash IS NOT NULL) AS has_hash, (expires_at < NOW()) AS expired
                        FROM access_requests WHERE id = ? AND kind = ?', [$id, $kind]);
        if (!$r || $r['link_hash'] === null || !hash_equals((string) $r['link_hash'], hash('sha256', $link))) {
            return null;
        }
        unset($r['link_hash']);
        return $r;
    }

    /**
     * What a request for this address is now (requestKind), with the name the person is stored under; $withPassword:
     * whether the request carries a password (one made before v2 does not). @return array{note: string, stored_name: ?string}
     */
    public static function noteFor(string $email, bool $withPassword = true): array
    {
        self::ensureTables();
        $p = Db::one('SELECT status, name, (pass_hash IS NOT NULL) AS has_password FROM access_people WHERE email = ?', [$email]);
        return ['note' => self::requestKind($p, in_array($email, Auth::ownerEmails(), true), $withPassword), 'stored_name' => $p['name'] ?? null];
    }

    /**
     * The owner's answer to a waiting device: approve, deny, or block the address for good. Approving makes the
     * password typed with the request the person's own; approving a new password for an address that had one ends
     * all its sessions and forgets its known browsers.
     * @return string the request's state afterwards
     */
    public static function decide(int $id, string $action): string
    {
        self::ensureTables();
        if (!in_array($action, ['approve', 'deny', 'block'], true)) {
            throw new HttpError(400, 'action: approve|deny|block');
        }
        $r = Db::one("SELECT id, email, name, status, pass_hash, remember, (expires_at < NOW()) AS expired FROM access_requests WHERE id = ? AND kind = 'guest'", [$id]);
        if (!$r) {
            throw new HttpError(404, 'istek bulunamadı');
        }
        $gone = 'Bu istek artık beklemiyor (yanıtlanmış ya da süresi dolmuş).';
        if ($r['status'] !== 'pending' || $r['expired']) {
            throw new HttpError(409, $gone);
        }
        $email = (string) $r['email'];
        $p = Db::one('SELECT status, name, (pass_hash IS NOT NULL) AS has_password FROM access_people WHERE email = ?', [$email]);
        if ($action === 'block' && ($p['status'] ?? '') === 'approved') {
            // a forged request for a friend's address must not get the owner to lock the friend out
            throw new HttpError(409, 'Bu adres içeride: isteği yalnızca reddet. Kişiyi engellemek için Kişiler listesindeki "Erişimi kaldır"ı kullan.');
        }
        if ($action === 'approve') {
            if (($p['status'] ?? '') === 'blocked') {
                throw new HttpError(409, 'Bu adres engelli. Önce engeli kaldır.');
            }
            if (Db::exec("UPDATE access_requests SET status = 'approved', decided_at = NOW(), link_hash = NULL, pass_hash = NULL WHERE id = ? AND status = 'pending'", [$id]) === 0) {
                throw new HttpError(409, $gone);
            }
            $first = ($p['status'] ?? '') !== 'approved';
            $reset = !$first && !empty($p['has_password']) && $r['pass_hash'] !== null;   // a request from before v2 changes no password
            if ($p === null) {
                Db::exec("INSERT IGNORE INTO access_people (email, name, status) VALUES (?, ?, 'pending')", [$email, $r['name']]);
            }
            $set = "status = 'approved', decided_at = NOW()";
            $params = [];
            if ($first && (string) ($r['name'] ?? '') !== '') {
                $set .= ', name = ?';
                $params[] = $r['name'];
            }
            if ($r['pass_hash'] !== null) {
                $set .= ', pass_hash = ?, pass_set_at = NOW()';             // requests from before v2 carry none: the banner asks for one
                $params[] = $r['pass_hash'];
            }
            Db::exec("UPDATE access_people SET $set WHERE email = ?", [...$params, $email]);
            if ($reset) {
                // the waiting browser's own session opens later, in status()
                Db::exec('UPDATE access_sessions SET revoked_at = COALESCE(revoked_at, NOW()), known_hash = NULL WHERE email = ?', [$email]);
            }
            // one password per person: the address's other waiting requests go, with their hashes
            Db::exec("UPDATE access_requests SET status = 'expired', device_hash = NULL, link_hash = NULL, pass_hash = NULL
                       WHERE email = ? AND kind = 'guest' AND status = 'pending' AND id <> ?", [$email, $id]);
            Db::exec("UPDATE access_requests SET status = 'cleared' WHERE email = ? AND kind = 'login' AND status = 'failed'", [$email]);
            return 'approved';
        }
        Db::exec("UPDATE access_requests SET status = 'denied', decided_at = NOW(), link_hash = NULL, pass_hash = NULL WHERE id = ? AND status = 'pending'", [$id]);
        if ($action === 'block') {
            self::person($email, 'block');
        }
        return 'denied';
    }

    /**
     * The owner's actions on a person: take the access back (their sessions end at once and their password goes),
     * let them ask again, clear the password (optionally ending their sessions too), or end their sessions.
     */
    public static function person(string $email, string $action, bool $endSessions = false): void
    {
        self::ensureTables();
        $email = self::normEmail($email);
        if (!Db::one('SELECT 1 FROM access_people WHERE email = ?', [$email])) {
            throw new HttpError(404, 'kişi bulunamadı');
        }
        $forget = 'UPDATE access_sessions SET revoked_at = COALESCE(revoked_at, NOW()), known_hash = NULL WHERE email = ?';
        switch ($action) {
            case 'block':
                Db::exec("UPDATE access_people SET status = 'blocked', decided_at = NOW(), pass_hash = NULL, pass_set_at = NULL WHERE email = ?", [$email]);
                Db::exec($forget, [$email]);
                Db::exec("UPDATE access_requests SET status = 'denied', decided_at = NOW(), link_hash = NULL, pass_hash = NULL
                           WHERE email = ? AND status IN ('pending', 'approved')", [$email]);
                return;
            case 'unblock':
                // not let in by this alone: their next request waits for approval like the first one
                Db::exec("UPDATE access_people SET status = 'pending', decided_at = NOW() WHERE email = ? AND status = 'blocked'", [$email]);
                return;
            case 'clear-password':
                Db::exec('UPDATE access_people SET pass_hash = NULL, pass_set_at = NULL WHERE email = ?', [$email]);
                if ($endSessions) {
                    Db::exec($forget, [$email]);
                }
                return;
            case 'end-sessions':
                Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE email = ? AND revoked_at IS NULL', [$email]);   // known browsers stay known
                return;
        }
        throw new HttpError(400, 'action: block|unblock|clear-password|end-sessions');
    }

    /** A person's live sessions and the last ten that ended, for the owner. @return list<array<string,mixed>> */
    public static function personSessions(string $email): array
    {
        self::ensureTables();
        $email = self::normEmail($email);
        $cols = 's.id, s.device, s.via, s.ip, s.remember, s.created_at, s.last_seen, ' . self::endsSql('s') . ' AS ends_at';
        $live = Db::all("SELECT $cols, 1 AS live FROM access_sessions s WHERE s.email = ? AND " . self::liveSql('s') . ' ORDER BY s.last_seen DESC LIMIT 100', [$email]);
        $ended = Db::all("SELECT $cols, 0 AS live FROM access_sessions s WHERE s.email = ? AND NOT (" . self::liveSql('s') . ') ORDER BY s.last_seen DESC, s.id DESC LIMIT 10', [$email]);
        return array_map([self::class, 'sessionRow'], [...$live, ...$ended]);
    }

    /** The owner ends one session. @return bool false when there is no such live session */
    public static function endSessionById(int $id): bool
    {
        self::ensureTables();
        return Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE id = ? AND revoked_at IS NULL', [$id]) > 0;
    }

    /** The owner knows the device a session of the old path was opened on: it counts as approved from now on. */
    public static function vouch(int $id): bool
    {
        self::ensureTables();
        return Db::exec("UPDATE access_sessions SET via = 'onay' WHERE id = ? AND via = 'onaysiz'", [$id]) > 0;
    }

    /**
     * A one-time sign-in link for the owner, made by the owner on their own machine (the copy at home, or the command
     * line), to open the shared copy on a phone. Never handed to a session on the shared copy: that one gets
     * mailOwnerLink. @return string the path of the link
     */
    public static function ownerLink(string $email): string
    {
        self::ensureTables();
        $email = self::normEmail($email);
        if (!in_array($email, Auth::ownerEmails(), true)) {
            throw new HttpError(400, 'Bu adres sahibin adresleri arasında değil (FINSENT_OWNER_EMAILS).');
        }
        $link = bin2hex(random_bytes(32));
        Db::exec("INSERT INTO access_requests (email, kind, status, code, link_hash, device, expires_at)
                  VALUES (?, 'owner', 'pending', '000000', ?, 'uygulamadan üretildi', DATE_ADD(NOW(), INTERVAL ? MINUTE))",
            [$email, hash('sha256', $link), self::OWNER_LINK_MINUTES]);
        return '/gir/' . (int) Db::pdo()->lastInsertId() . '.' . $link;
    }

    /**
     * The owner opened their sign-in link: one session, in the browser that opened it.
     * @return array{token: string, known: string}|null
     */
    public static function redeemOwner(int $id, string $link, string $agent, bool $remember = false, mixed $knownCookie = null, ?string $ip = null): ?array
    {
        $r = self::byLink($id, $link, 'owner');
        if (!$r || $r['status'] !== 'pending' || $r['expired'] || !in_array($r['email'], Auth::ownerEmails(), true)) {
            return null;
        }
        if (Db::exec("UPDATE access_requests SET status = 'used', decided_at = NOW(), link_hash = NULL, device_hash = NULL WHERE id = ? AND status = 'pending'", [$id]) !== 1) {
            return null;
        }
        return self::open((string) $r['email'], self::deviceLabel($agent), $remember, 'baglanti', self::knownToken($knownCookie), $ip);
    }

    /** Old rows nobody needs (there is no cron on Render: the owner's Sistem load sweeps a little each time). */
    private static function housekeeping(): void
    {
        Db::exec("DELETE FROM access_requests WHERE kind = 'login' AND created_at < DATE_SUB(NOW(), INTERVAL 90 DAY) LIMIT 1000");
        Db::exec("DELETE FROM access_requests WHERE status = 'refused' AND created_at < DATE_SUB(NOW(), INTERVAL 30 DAY) LIMIT 1000");
        Db::exec('DELETE FROM access_sessions WHERE (revoked_at IS NOT NULL AND revoked_at < DATE_SUB(NOW(), INTERVAL 90 DAY))
                     OR expires_at < DATE_SUB(NOW(), INTERVAL 90 DAY) LIMIT 1000');
    }

    /**
     * What the owner sees: who waits (and what each request is), who is in (with a password or not, their live
     * devices, today's failed sign-ins), the last sign-ins, and the sessions the old path opened without approval.
     * @return array<string,mixed>
     */
    public static function overview(): array
    {
        self::ensureTables();
        self::markUnapproved();
        self::housekeeping();
        Db::exec("UPDATE access_requests SET status = 'expired', link_hash = NULL, pass_hash = NULL WHERE status = 'pending' AND expires_at < NOW()");
        $pending = Db::all("SELECT r.id, r.email, r.name, r.code, r.device, r.ip, r.created_at, (r.pass_hash IS NOT NULL) AS has_hash,
                                   p.status AS person_status, p.name AS stored_name, (p.pass_hash IS NOT NULL) AS has_password
                              FROM access_requests r LEFT JOIN access_people p ON p.email = r.email
                             WHERE r.kind = 'guest' AND r.status = 'pending' ORDER BY r.created_at DESC, r.id DESC LIMIT 50");
        foreach ($pending as &$p) {
            $p['code'] = self::showCode((string) $p['code']);
            $p['note'] = self::requestKind($p['person_status'] === null ? null : ['status' => $p['person_status'], 'has_password' => $p['has_password']], false,
                (bool) $p['has_hash']);
            unset($p['person_status'], $p['has_password'], $p['has_hash']);
        }
        unset($p);
        $fails = [];
        foreach (Db::all("SELECT email, COUNT(*) AS n FROM access_requests
                           WHERE kind = 'login' AND status = 'failed' AND created_at > DATE_SUB(NOW(), INTERVAL 1 DAY) GROUP BY email") as $f) {
            $fails[(string) $f['email']] = (int) $f['n'];
        }
        $people = Db::all("SELECT p.email, p.name, p.status, p.created_at, p.decided_at, (p.pass_hash IS NOT NULL) AS has_password, p.pass_set_at,
                                  (SELECT COUNT(*) FROM access_sessions s WHERE s.email = p.email AND " . self::liveSql('s') . ") AS devices,
                                  (SELECT MAX(s.last_seen) FROM access_sessions s WHERE s.email = p.email) AS last_seen
                             FROM access_people p ORDER BY (p.status = 'approved') DESC, p.created_at DESC LIMIT 300");
        foreach ($people as &$p) {
            $p['has_password'] = (bool) $p['has_password'];
            $p['devices'] = (int) $p['devices'];
            $p['fails_today'] = $fails[(string) $p['email']] ?? 0;
        }
        unset($p);
        $logins = array_map(fn(array $r) => ['at' => $r['at_time'], 'email' => $r['email'], 'name' => $r['name'], 'result' => $r['result'],
                                             'mailed' => (bool) $r['mailed'], 'device' => $r['device'], 'ip' => $r['ip']],
            Db::all("SELECT r.created_at AS at_time, r.email, p.name, r.status AS result, (r.mailed_at IS NOT NULL) AS mailed, r.device, r.ip
                       FROM access_requests r LEFT JOIN access_people p ON p.email = r.email
                      WHERE r.kind = 'login' ORDER BY r.id DESC LIMIT 30"));
        $legacy = array_map(function (array $r): array {
            $r['session_id'] = (int) $r['session_id'];
            return $r;
        }, Db::all("SELECT s.id AS session_id, s.email, p.name, s.device, s.ip, s.created_at, s.last_seen
                      FROM access_sessions s LEFT JOIN access_people p ON p.email = s.email
                     WHERE s.via = 'onaysiz' AND " . self::liveSql('s') . ' ORDER BY s.created_at DESC LIMIT 100'));
        return ['pending' => $pending, 'people' => $people, 'logins' => $logins, 'fails_today' => array_sum($fails), 'legacy' => $legacy];
    }

    public static function pendingCount(): int
    {
        self::ensureTables();
        return (int) (Db::one("SELECT COUNT(*) AS n FROM access_requests WHERE kind = 'guest' AND status = 'pending' AND expires_at > NOW()")['n'] ?? 0);
    }
}
