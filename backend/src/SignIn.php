<?php

declare(strict_types=1);

namespace FinSent;

/**
 * Sign-in by the owner's approval: the way into a shared copy that needs no outside service and
 * no list kept anywhere but here.
 *
 *   1. The owner gives someone the link (it carries the invite code).
 *   2. They type their name and e-mail address and ask to be let in. Their browser gets a device
 *      token to wait with and shows a six-digit code.
 *   3. The owner gets an e-mail (and sees the request in the app): who, from what device, the code.
 *      Approving lets that one browser in; it gets a session that lasts two months and renews
 *      itself while in use. A new phone or computer asks again.
 *
 * The typed address is a name tag, not proof: nobody is e-mailed but the owner, so the app cannot
 * check that the visitor owns the address. What the owner approves is the device that is waiting,
 * and the code on its screen is how the owner can be sure it is their friend's ("what does your
 * screen say?"). The owner's own addresses are different: nobody can approve their way into being
 * the owner. They get a sign-in link by e-mail, and the session opens in the browser that opens
 * the link, not in the one that asked.
 *
 * Only hashes of tokens are stored; a copy of the database opens no session.
 */
final class SignIn
{
    public const SESSION_COOKIE = 'fs_session';
    public const DEVICE_COOKIE = 'fs_device';
    public const SESSION_DAYS = 60;
    public const REQUEST_DAYS = 7;
    public const OWNER_LINK_MINUTES = 30;
    private const MAX_PENDING_PER_EMAIL = 3;
    private const MAX_REQUESTS_PER_HOUR = 20;      // everybody together: the door has a pace
    private const MAX_WRONG_CODES_PER_HOUR = 10;    // from one address; then that address waits
    private const MAX_WRONG_CODES_ALL = 300;        // from everywhere; then the door closes for the hour (the code has ~50 bits)
    private const MAX_MAILS_PER_DAY = 40;

    private static bool $ensured = false;

    public static function ensureTables(): void
    {
        if (self::$ensured) {
            return;
        }
        $email = 'VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL';
        Db::exec("CREATE TABLE IF NOT EXISTS access_people (
            email      $email PRIMARY KEY,
            name       VARCHAR(80) NULL,
            status     VARCHAR(10) NOT NULL DEFAULT 'pending',
            created_at TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
            decided_at TIMESTAMP   NULL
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
            UNIQUE KEY uq_access_session (token_hash),
            KEY idx_access_session_email (email)
        ) ENGINE=InnoDB");
        self::$ensured = true;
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

    // ------------------------------------------------------------------ asking to be let in
    /**
     * @param array{ip: string, agent: string} $client
     * @return array{device: string, code: string, kind: string}
     */
    public static function request(string $email, string $name, string $invite, array $client): array
    {
        self::ensureTables();
        $email = mb_strtolower(trim($email));
        if (filter_var($email, FILTER_VALIDATE_EMAIL) === false || strlen($email) > 190) {
            throw new HttpError(400, 'Geçerli bir e-posta adresi yaz.');
        }
        $name = self::cleanName($name);
        $ip = mb_substr($client['ip'], 0, 45);
        // guessing the invite code is cut short before the code is looked at: per address, then for everyone
        $wrong = Db::one("SELECT COUNT(*) AS n, COALESCE(SUM(ip = ?), 0) AS mine FROM access_requests
                           WHERE status = 'refused' AND created_at > DATE_SUB(NOW(), INTERVAL 1 HOUR)", [$ip]);
        if ((int) $wrong['mine'] >= self::MAX_WRONG_CODES_PER_HOUR || (int) $wrong['n'] >= self::MAX_WRONG_CODES_ALL) {
            throw new HttpError(429, 'Çok fazla hatalı deneme oldu. Bir saat sonra yeniden dene.');
        }
        $owner = in_array($email, Auth::ownerEmails(), true);
        // an address the owner has already let in needs neither the invite code nor a new approval
        // on another phone or computer: the owner is told by e-mail and can block it from Sistem
        $trusted = !$owner && (Db::one('SELECT status FROM access_people WHERE email = ?', [$email])['status'] ?? '') === 'approved';
        if (!$trusted && !hash_equals(self::inviteCode(), self::normCode($invite))) {
            Db::exec("INSERT INTO access_requests (email, name, kind, status, code, ip, expires_at) VALUES (?, ?, 'guest', 'refused', '000000', ?, NOW())",
                [$email, $name !== '' ? $name : null, $ip]);
            throw new HttpError(403, 'Davet kodu geçersiz. Sana gönderilen bağlantıyı kullan.');
        }
        if (!$owner && !$trusted && $name === '') {
            throw new HttpError(400, 'Adını yaz: uygulamanın sahibi kimin istediğini görsün.');
        }
        if ((int) Db::one("SELECT COUNT(*) AS n FROM access_requests WHERE status <> 'refused' AND created_at > DATE_SUB(NOW(), INTERVAL 1 HOUR)")['n'] >= self::MAX_REQUESTS_PER_HOUR) {
            throw new HttpError(429, 'Şu an çok fazla istek var. Biraz sonra yeniden dene.');
        }

        $blocked = false;
        $known = false;                          // the address is already in: a new device of theirs, or somebody using their name
        if (!$owner) {
            $person = Db::one('SELECT status FROM access_people WHERE email = ?', [$email]);
            $known = ($person['status'] ?? '') === 'approved';
            if (!$person) {
                Db::exec("INSERT IGNORE INTO access_people (email, name, status) VALUES (?, ?, 'pending')", [$email, $name]);
            } elseif ($person['status'] === 'blocked') {
                $blocked = true;                 // answered like anyone else, never shown to the owner again
            } elseif ($name !== '') {
                Db::exec('UPDATE access_people SET name = ? WHERE email = ?', [$name, $email]);
            }
            // a person waits with a few devices at most: the oldest request gives way
            $open = Db::all("SELECT id FROM access_requests WHERE email = ? AND kind = 'guest' AND status = 'pending' ORDER BY created_at DESC, id DESC", [$email]);
            foreach (array_slice($open, self::MAX_PENDING_PER_EMAIL - 1) as $old) {
                Db::exec("UPDATE access_requests SET status = 'expired', device_hash = NULL, link_hash = NULL WHERE id = ?", [$old['id']]);
            }
        }

        $device = bin2hex(random_bytes(32));
        $link = bin2hex(random_bytes(32));
        $code = sprintf('%06d', random_int(0, 999999));
        $kind = $owner ? 'owner' : 'guest';
        Db::exec('INSERT INTO access_requests (email, name, kind, status, code, device_hash, link_hash, device, ip, expires_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, DATE_ADD(NOW(), INTERVAL ? MINUTE))',
            [$email, $name !== '' ? $name : null, $kind, $blocked ? 'ignored' : ($known ? 'approved' : 'pending'), $code, hash('sha256', $device),
             $blocked ? null : hash('sha256', $link), self::deviceLabel($client['agent']), $ip,
             $owner ? self::OWNER_LINK_MINUTES : self::REQUEST_DAYS * 1440]);
        $id = (int) Db::pdo()->lastInsertId();
        if (!$blocked) {
            self::notify($id, $email, $name, $kind, $code, self::deviceLabel($client['agent']), $ip, $link, $known);
        }
        // a blocked address is answered like anyone else and waits for an approval that never comes
        return ['device' => $device, 'code' => $code, 'kind' => $kind, 'trusted' => $known && !$blocked];
    }

    /** Tells the owner by e-mail, unless mail is not set up or the day's or the person's share is used up. */
    private static function notify(int $id, string $email, string $name, string $kind, string $code, string $device, string $ip, string $link, bool $known): void
    {
        $owners = Auth::ownerEmails();
        if (!$owners || !Mailer::configured()) {
            return;
        }
        if ((int) Db::one('SELECT COUNT(*) AS n FROM access_requests WHERE mailed_at > DATE_SUB(NOW(), INTERVAL 1 DAY)')['n'] >= self::MAX_MAILS_PER_DAY) {
            return;
        }
        $gap = $kind === 'owner' ? 1 : 10;      // minutes between two mails about the same person
        if (Db::one('SELECT 1 FROM access_requests WHERE email = ? AND id <> ? AND mailed_at > DATE_SUB(NOW(), INTERVAL ? MINUTE) LIMIT 1', [$email, $id, $gap])) {
            return;
        }
        $base = self::baseUrl();
        if ($kind === 'owner') {
            $url = "$base/gir/$id.$link";
            $subject = 'FinSent giriş bağlantın';
            $lead = 'Bu bağlantı seni uygulamanın sahibi olarak içeri alır. ' . self::OWNER_LINK_MINUTES . ' dakika geçerlidir ve bir kez kullanılır.';
            $facts = ['Cihaz' => $device, 'Adres' => $ip];
            $html = Mailer::layout('Giriş bağlantın', $lead, $facts, 'Giriş yap', $url, 'Bu isteği sen yapmadıysan hiçbir şey yapma: bağlantıyı açmayan kimse giremez.');
            $text = "$lead\n\n$url\n\nİsteğin geldiği cihaz: $device ($ip)\nBu isteği sen yapmadıysan hiçbir şey yapma.";
            $to = [$email];
        } else {
            $url = $known ? "$base/#/sistem" : "$base/onay/$id.$link";
            $shown = self::showCode($code);
            if ($known) {
                $subject = "FinSent: $name yeni bir cihazdan girdi";
                $lead = 'Daha önce onayladığın bu adres yeni bir cihazdan giriş yaptı; onay beklemeden içeri alındı. Bu kişi o değilse Sistem sayfasından adresi engelle: o adresle açılmış bütün oturumlar hemen kapanır.';
                $facts = ['Ad' => $name, 'E-posta' => $email, 'Cihaz' => $device, 'Adres' => $ip];
                $html = Mailer::layout("$name yeni bir cihazdan girdi", $lead, $facts, 'Sistem sayfasını aç', $url,
                    'Bir şey yapman gerekmiyor; yalnızca bilgin olsun diye gönderildi.');
                $text = "$lead\n\nAd: $name\nE-posta: $email\nCihaz: $device\nAdres: $ip\n\nEngellemek için: $url";
            } else {
                $subject = "FinSent: $name erişim istiyor (kod $shown)";
                $lead = 'Bağlantını kullanan biri uygulamaya girmek istiyor. Onaylarsan yalnızca bu cihaz içeri alınır.';
                $facts = ['Ad' => $name, 'E-posta' => $email, 'Cihaz' => $device, 'Adres' => $ip, 'Doğrulama kodu' => $shown];
                $html = Mailer::layout("$name erişim istiyor", $lead, $facts, 'İsteği aç', $url,
                    'Emin değilsen arkadaşına ekranındaki kodu sor: aynı kodu söylüyorsa bekleyen cihaz onundur. İstek ' . self::REQUEST_DAYS . ' gün bekler.');
                $text = "$lead\n\nAd: $name\nE-posta: $email\nCihaz: $device\nAdres: $ip\nDoğrulama kodu: $shown\n\nOnaylamak ya da reddetmek için:\n$url";
            }
            $to = $owners;
        }
        $sent = false;
        foreach ($to as $address) {
            $sent = Mailer::send($address, $subject, $html, $text) === null || $sent;
        }
        if ($sent) {
            Db::exec('UPDATE access_requests SET mailed_at = NOW() WHERE id = ?', [$id]);
        }
    }

    /**
     * What a waiting browser asks every few seconds.
     * @return array{status: string, code?: string, kind?: string, session?: string}
     */
    public static function status(?string $device): array
    {
        if (!is_string($device) || !preg_match('/^[a-f0-9]{64}$/', $device)) {
            return ['status' => 'none'];
        }
        self::ensureTables();
        $r = Db::one('SELECT id, email, kind, status, code, device, (expires_at < NOW()) AS expired FROM access_requests WHERE device_hash = ?',
            [hash('sha256', $device)]);
        if (!$r) {
            return ['status' => 'none'];
        }
        if (in_array($r['status'], ['pending', 'ignored'], true) && $r['expired']) {
            Db::exec("UPDATE access_requests SET status = 'expired', link_hash = NULL WHERE id = ? AND status IN ('pending', 'ignored')", [$r['id']]);
            return ['status' => 'expired'];
        }
        if ($r['status'] === 'approved' && $r['kind'] === 'guest') {
            // the owner said yes: this browser gets its session, exactly once
            if (Db::exec("UPDATE access_requests SET status = 'used', device_hash = NULL WHERE id = ? AND status = 'approved'", [$r['id']]) === 1) {
                return ['status' => 'approved', 'session' => self::open((string) $r['email'], $r['device'])];
            }
            return ['status' => 'none'];
        }
        return match ($r['status']) {
            'pending', 'ignored' => ['status' => 'pending', 'code' => (string) $r['code'], 'kind' => (string) $r['kind']],
            'denied' => ['status' => 'denied'],          // the owner said no: better told than left waiting
            'expired' => ['status' => 'expired'],
            default => ['status' => 'none'],
        };
    }

    // ------------------------------------------------------------------ sessions
    /** Opens a session for this address and returns its token (the only time it exists outside the visitor's browser). */
    public static function open(string $email, ?string $device): string
    {
        self::ensureTables();
        $token = bin2hex(random_bytes(32));
        Db::exec('INSERT INTO access_sessions (token_hash, email, device, expires_at) VALUES (?, ?, ?, DATE_ADD(NOW(), INTERVAL ? DAY))',
            [hash('sha256', $token), $email, $device !== null ? mb_substr($device, 0, 120) : null, self::SESSION_DAYS]);
        return $token;
    }

    /**
     * Whose session this cookie is, if it is one that still counts.
     * @return array{email: string, session: int}|null
     */
    public static function sessionUser(mixed $token): ?array
    {
        if (!is_string($token) || !preg_match('/^[a-f0-9]{64}$/', $token)) {
            return null;
        }
        self::ensureTables();
        $s = Db::one('SELECT id, email, TIMESTAMPDIFF(SECOND, last_seen, NOW()) AS idle, TIMESTAMPDIFF(DAY, NOW(), expires_at) AS days_left
                        FROM access_sessions WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > NOW()', [hash('sha256', $token)]);
        if (!$s) {
            return null;
        }
        if (!in_array($s['email'], Auth::ownerEmails(), true)) {
            $p = Db::one('SELECT status FROM access_people WHERE email = ?', [$s['email']]);
            if (!$p || $p['status'] !== 'approved') {
                return null;                 // the owner took the access back
            }
        }
        if ((int) $s['idle'] > 300) {
            // seen again; a session in use renews itself, an abandoned one runs out
            $renew = (int) $s['days_left'] < intdiv(self::SESSION_DAYS, 2);
            Db::exec('UPDATE access_sessions SET last_seen = NOW()' . ($renew ? ', expires_at = DATE_ADD(NOW(), INTERVAL ' . self::SESSION_DAYS . ' DAY)' : '') . ' WHERE id = ?', [$s['id']]);
        }
        return ['email' => (string) $s['email'], 'session' => (int) $s['id']];
    }

    public static function close(mixed $token): void
    {
        if (is_string($token) && preg_match('/^[a-f0-9]{64}$/', $token)) {
            self::ensureTables();
            Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE token_hash = ? AND revoked_at IS NULL', [hash('sha256', $token)]);
        }
    }

    // ------------------------------------------------------------------ the owner's side
    /**
     * The request behind a link from the owner's mail, if the link is the right one and still counts.
     * @return array<string,mixed>|null
     */
    public static function byLink(int $id, string $link, string $kind): ?array
    {
        self::ensureTables();
        $r = Db::one('SELECT id, email, name, kind, status, code, device, ip, created_at, link_hash, (expires_at < NOW()) AS expired
                        FROM access_requests WHERE id = ? AND kind = ?', [$id, $kind]);
        if (!$r || $r['link_hash'] === null || !hash_equals((string) $r['link_hash'], hash('sha256', $link))) {
            return null;
        }
        unset($r['link_hash']);
        return $r;
    }

    /**
     * The owner's answer to a waiting device: approve, deny, or block the address for good.
     * @return string the request's state afterwards
     */
    public static function decide(int $id, string $action): string
    {
        self::ensureTables();
        if (!in_array($action, ['approve', 'deny', 'block'], true)) {
            throw new HttpError(400, 'action: approve|deny|block');
        }
        $r = Db::one("SELECT id, email, status, (expires_at < NOW()) AS expired FROM access_requests WHERE id = ? AND kind = 'guest'", [$id]);
        if (!$r) {
            throw new HttpError(404, 'istek bulunamadı');
        }
        if ($r['status'] !== 'pending' || $r['expired']) {
            throw new HttpError(409, 'Bu istek artık beklemiyor (yanıtlanmış ya da süresi dolmuş).');
        }
        $email = (string) $r['email'];
        if ($action === 'approve') {
            if ((Db::one('SELECT status FROM access_people WHERE email = ?', [$email])['status'] ?? '') === 'blocked') {
                throw new HttpError(409, 'Bu adres engelli. Önce engeli kaldır.');
            }
            Db::exec("UPDATE access_requests SET status = 'approved', decided_at = NOW(), link_hash = NULL WHERE id = ? AND status = 'pending'", [$id]);
            Db::exec("UPDATE access_people SET status = 'approved', decided_at = NOW() WHERE email = ?", [$email]);
            return 'approved';
        }
        Db::exec("UPDATE access_requests SET status = 'denied', decided_at = NOW(), link_hash = NULL WHERE id = ? AND status = 'pending'", [$id]);
        if ($action === 'block') {
            self::person($email, 'block');
        }
        return 'denied';
    }

    /** Takes a person's access back (their sessions end at once) or lets them ask again. */
    public static function person(string $email, string $action): void
    {
        self::ensureTables();
        $email = mb_strtolower(trim($email));
        if (!Db::one('SELECT 1 FROM access_people WHERE email = ?', [$email])) {
            throw new HttpError(404, 'kişi bulunamadı');
        }
        if ($action === 'block') {
            Db::exec("UPDATE access_people SET status = 'blocked', decided_at = NOW() WHERE email = ?", [$email]);
            Db::exec('UPDATE access_sessions SET revoked_at = NOW() WHERE email = ? AND revoked_at IS NULL', [$email]);
            Db::exec("UPDATE access_requests SET status = 'denied', decided_at = NOW(), link_hash = NULL WHERE email = ? AND status IN ('pending', 'approved')", [$email]);
        } elseif ($action === 'unblock') {
            // not let in by this alone: their next request waits for approval like the first one
            Db::exec("UPDATE access_people SET status = 'pending', decided_at = NOW() WHERE email = ? AND status = 'blocked'", [$email]);
        } else {
            throw new HttpError(400, 'action: block|unblock');
        }
    }

    /**
     * A one-time sign-in link for the owner, made by the owner (from the copy at home, say, to open
     * the shared copy on a phone). @return string the path of the link
     */
    public static function ownerLink(string $email): string
    {
        self::ensureTables();
        $email = mb_strtolower(trim($email));
        if (!in_array($email, Auth::ownerEmails(), true)) {
            throw new HttpError(400, 'Bu adres sahibin adresleri arasında değil (FINSENT_OWNER_EMAILS).');
        }
        $link = bin2hex(random_bytes(32));
        Db::exec("INSERT INTO access_requests (email, kind, status, code, link_hash, device, expires_at)
                  VALUES (?, 'owner', 'pending', '000000', ?, 'uygulamadan üretildi', DATE_ADD(NOW(), INTERVAL ? MINUTE))",
            [$email, hash('sha256', $link), self::OWNER_LINK_MINUTES]);
        return '/gir/' . (int) Db::pdo()->lastInsertId() . '.' . $link;
    }

    /** The owner opened their sign-in link: one session, in the browser that opened it. @return string|null the session token */
    public static function redeemOwner(int $id, string $link, string $agent): ?string
    {
        $r = self::byLink($id, $link, 'owner');
        if (!$r || $r['status'] !== 'pending' || $r['expired'] || !in_array($r['email'], Auth::ownerEmails(), true)) {
            return null;
        }
        if (Db::exec("UPDATE access_requests SET status = 'used', decided_at = NOW(), link_hash = NULL, device_hash = NULL WHERE id = ? AND status = 'pending'", [$id]) !== 1) {
            return null;
        }
        return self::open((string) $r['email'], self::deviceLabel($agent));
    }

    /**
     * What the owner sees: who waits, who is in.
     * @return array{pending: list<array<string,mixed>>, people: list<array<string,mixed>>}
     */
    public static function overview(): array
    {
        self::ensureTables();
        Db::exec("UPDATE access_requests SET status = 'expired', link_hash = NULL WHERE status = 'pending' AND expires_at < NOW()");
        $pending = Db::all("SELECT id, email, name, code, device, ip, created_at FROM access_requests
                             WHERE kind = 'guest' AND status = 'pending' ORDER BY created_at DESC LIMIT 50");
        foreach ($pending as &$p) {
            $p['code'] = self::showCode((string) $p['code']);
        }
        unset($p);
        $people = Db::all("SELECT p.email, p.name, p.status, p.created_at, p.decided_at,
                                  (SELECT COUNT(*) FROM access_sessions s WHERE s.email = p.email AND s.revoked_at IS NULL AND s.expires_at > NOW()) AS devices,
                                  (SELECT MAX(s.last_seen) FROM access_sessions s WHERE s.email = p.email) AS last_seen
                             FROM access_people p ORDER BY (p.status = 'approved') DESC, p.created_at DESC LIMIT 300");
        return ['pending' => $pending, 'people' => $people];
    }

    public static function pendingCount(): int
    {
        self::ensureTables();
        return (int) (Db::one("SELECT COUNT(*) AS n FROM access_requests WHERE kind = 'guest' AND status = 'pending' AND expires_at > NOW()")['n'] ?? 0);
    }
}
