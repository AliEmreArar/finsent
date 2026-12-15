<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Brand;
use FinSent\Config;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\Mailer;
use FinSent\Settings;
use FinSent\SignIn;

/**
 * The door of a shared copy that signs people in with an e-mail address and a password, behind the
 * owner's approval (FinSent\SignIn): what a visitor's browser calls before it is let in, the two
 * pages the owner reaches from their mail, and the owner's list of who waits, who is in and their
 * sessions.
 */
final class AccessController
{
    // ------------------------------------------------------------------ the visitor's side (no sign-in yet)
    /**
     * POST /api/giris/iste {name, email, password, invite, remember}: sign up, or a new password. The same answer
     * for every address, and it never lets anybody in: the browser waits for the owner. @return array<string,mixed>
     */
    public static function request(): array
    {
        $b = Http::body();
        $r = SignIn::request(self::text($b['email'] ?? ''), self::text($b['name'] ?? ''), self::text($b['password'] ?? ''),
            self::text($b['invite'] ?? ''), self::flag($b['remember'] ?? false), self::client());
        self::cookie(SignIn::DEVICE_COOKIE, $r['device'], time() + SignIn::REQUEST_DAYS * 86400);
        return ['status' => 'pending', 'code' => SignIn::showCode($r['code'])];
    }

    /** POST /api/giris/gir {email, password, remember}: signing in. @return array<string,mixed> */
    public static function login(): array
    {
        $b = Http::body();
        $remember = self::flag($b['remember'] ?? false);
        $r = SignIn::login(self::text($b['email'] ?? ''), self::text($b['password'] ?? ''), $remember, self::client(), $_COOKIE[SignIn::KNOWN_COOKIE] ?? null);
        SignIn::close($_COOKIE[SignIn::SESSION_COOKIE] ?? null);       // a session the browser held before is not carried over
        self::sessionCookies($r['token'], $remember, $r['known']);
        return ['status' => 'ok', 'name' => $r['name']];
    }

    /** POST /api/giris/sahip {email, invite}: the owner asks for a sign-in link; the same answer for every address. @return array<string,mixed> */
    public static function ownerRequest(): array
    {
        $b = Http::body();
        SignIn::ownerLinkRequest(self::text($b['email'] ?? ''), self::text($b['invite'] ?? ''), self::client());
        return ['status' => 'sent'];
    }

    /** GET /api/giris/durum: the waiting page asks; once the owner said yes, the answer carries the session. @return array<string,mixed> */
    public static function status(): array
    {
        $r = SignIn::status($_COOKIE[SignIn::DEVICE_COOKIE] ?? null, $_COOKIE[SignIn::KNOWN_COOKIE] ?? null);
        if (isset($r['session'])) {
            self::sessionCookies($r['session'], $r['remember'], $r['known']);
            return ['status' => 'approved', 'name' => $r['name']];
        }
        if (in_array($r['status'], ['none', 'expired'], true) && isset($_COOKIE[SignIn::DEVICE_COOKIE])) {
            self::cookie(SignIn::DEVICE_COOKIE, '', time() - 3600);
        }
        if (isset($r['code'])) {
            $r['code'] = SignIn::showCode($r['code']);
        }
        return $r;
    }

    /** POST /api/giris/cik: ends this browser's session. The known-browser cookie stays. @return array<string,mixed> */
    public static function signOut(): array
    {
        SignIn::close($_COOKIE[SignIn::SESSION_COOKIE] ?? null);
        self::cookie(SignIn::SESSION_COOKIE, '', time() - 3600);
        return ['ok' => true];
    }

    // ------------------------------------------------------------------ the owner's pages, reached from their mail
    /**
     * /onay/{id}.{link}: a request to look at, and its answers. Opening the link decides nothing
     * (mail programs open links on their own to scan them); only the buttons do.
     */
    public static function approvalPage(string $method, int $id, string $link): void
    {
        $r = SignIn::byLink($id, $link, 'guest');
        if (!$r) {
            self::page('Bağlantı geçersiz', '<p>Bu bağlantı kullanılmış, süresi dolmuş ya da hatalı. Bekleyen istekler uygulamada, Sistem sayfasının Paylaşım bölümünde durur.</p>', 404);
            return;
        }
        $e = fn(mixed $s): string => htmlspecialchars((string) $s, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
        $view = SignIn::noteFor((string) $r['email'], (bool) $r['has_hash']);   // read before deciding: afterwards every request looks like a reset
        $note = in_array($view['note'], ['device', 'reset', 'old'], true) ? $view['note'] : 'new';
        $t = SignIn::mailText($note, ['name' => $r['name'], 'stored_name' => $view['stored_name'], 'email' => $r['email'],
                                      'device' => $r['device'], 'ip' => $r['ip'], 'code' => (string) $r['code']]);
        $who = $e($note === 'new' ? ($r['name'] ?: $r['email']) : ($view['stored_name'] ?: $r['name'] ?: $r['email']));
        if ($method === 'POST') {
            Auth::checkOrigin('POST');
            $action = (string) ($_POST['action'] ?? '');
            try {
                $state = SignIn::decide($id, $action);
            } catch (HttpError $err) {
                self::page('Olmadı', '<p>' . $e($err->getMessage()) . '</p>', $err->status);
                return;
            }
            if ($state === 'approved') {
                self::page("$who içeri alındı", $note === 'reset'
                    ? '<p>Yeni şifresi geçerli; diğer oturumları kapandı. Bekleyen cihazı birkaç saniye içinde uygulamayı açar.</p>'
                    : '<p>Bekleyen cihazı birkaç saniye içinde uygulamayı açar. Erişimi istediğin zaman uygulamadaki Sistem sayfasından geri alabilirsin.</p>');
            } else {
                $blocked = $action === 'block';
                self::page($blocked ? "$who engellendi" : 'İstek reddedildi',
                    '<p>' . ($blocked ? 'Bu adresten gelen istekler artık sana iletilmez. Engeli Sistem sayfasından kaldırabilirsin.' : 'Bu cihaz içeri alınmadı. Aynı kişi yeniden isteyebilir.') . '</p>');
            }
            return;
        }
        if ($r['status'] !== 'pending' || $r['expired']) {
            self::page('Bu istek artık beklemiyor', '<p>Yanıtlanmış ya da süresi dolmuş.</p>');
            return;
        }
        $rows = '';
        foreach ($t['facts'] + ['İstek zamanı' => $r['created_at']] as $label => $value) {
            $rows .= '<tr><td>' . $e($label) . '</td><td>' . $e($value ?? '–') . '</td></tr>';
        }
        $title = match ($note) {
            'device', 'old' => "$who yeni bir cihazdan girmek istiyor",
            'reset' => "$who şifresini yenilemek istiyor",
            default => "$who kayıt olmak istiyor",
        };
        self::page($title, '<p>' . $e($t['lead']) . '</p><table>' . $rows . '</table>'
            . '<form method="post"><button class="go" name="action" value="approve">Onayla</button><button name="action" value="deny">Reddet</button>'
            . ($note === 'new' ? '<button name="action" value="block">Reddet ve bu adresi engelle</button>' : '') . '</form>');
    }

    /** /gir/{id}.{link}: the owner's sign-in link. The session opens in the browser that presses the button. */
    public static function ownerPage(string $method, int $id, string $link): void
    {
        $r = SignIn::byLink($id, $link, 'owner');
        if (!$r || $r['status'] !== 'pending' || $r['expired']) {
            self::page('Bağlantı geçersiz', '<p>Bu giriş bağlantısı kullanılmış ya da süresi dolmuş. Yenisini iste.</p>', 404);
            return;
        }
        if ($method === 'POST') {
            Auth::checkOrigin('POST');
            $remember = ($_POST['remember'] ?? '') === '1';
            $s = SignIn::redeemOwner($id, $link, (string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), $remember, $_COOKIE[SignIn::KNOWN_COOKIE] ?? null, self::client()['ip']);
            if ($s === null) {
                self::page('Bağlantı geçersiz', '<p>Bu giriş bağlantısı kullanılmış ya da süresi dolmuş. Yenisini iste.</p>', 404);
                return;
            }
            SignIn::close($_COOKIE[SignIn::SESSION_COOKIE] ?? null);
            self::sessionCookies($s['token'], $remember, $s['known']);
            header('Location: /', true, 303);
            return;
        }
        self::page('Sahip olarak giriş', '<p>Bu tarayıcıda uygulamanın sahibi olarak oturum açılacak (' . htmlspecialchars((string) $r['email'], ENT_QUOTES) . ').</p>
            <form method="post" class="col"><label><input type="checkbox" name="remember" value="1"> Bu cihazda beni hatırla (30 gün)</label>
            <button class="go">Giriş yap</button></form>');
    }

    // ------------------------------------------------------------------ the owner's list (JSON)
    /** GET /api/access @return array<string,mixed> */
    public static function overview(): array
    {
        Auth::requireOwner();
        $code = SignIn::inviteCode();
        $base = self::publishedAt();
        return SignIn::overview() + [
            'signin' => Auth::mode(),
            'invite' => ['code' => $code, 'link' => $base !== null ? "$base/?davet=$code" : null, 'fixed' => Config::get('FINSENT_INVITE_CODE') !== null],
            'address' => $base,
            'mail' => ['configured' => Mailer::configured(), 'to' => Auth::ownerEmails()],
        ];
    }

    /** POST /api/access/requests/{id} {action: approve|deny|block} @return array<string,mixed> */
    public static function decide(string $id): array
    {
        Auth::requireOwner();
        return ['id' => (int) $id, 'status' => SignIn::decide((int) $id, (string) (Http::body()['action'] ?? ''))];
    }

    /** POST /api/access/people {email, action: block|unblock|clear-password|end-sessions, end_sessions} @return array<string,mixed> */
    public static function person(): array
    {
        Auth::requireOwner();
        $b = Http::body();
        SignIn::person(self::text($b['email'] ?? ''), self::text($b['action'] ?? ''), self::flag($b['end_sessions'] ?? false));
        return ['ok' => true];
    }

    /** GET /api/access/sessions?email=: a person's live sessions and the last ten that ended. @return array<string,mixed> */
    public static function sessions(): array
    {
        Auth::requireOwner();
        return ['sessions' => SignIn::personSessions((string) Http::query('email', ''))];
    }

    /** POST /api/access/sessions/{id}/{action}: end | vouch (a session of the old path the owner recognises). @return array<string,mixed> */
    public static function sessionAction(string $id, string $action): array
    {
        Auth::requireOwner();
        if (!in_array($action, ['end', 'vouch'], true)) {
            throw new HttpError(400, 'action: end|vouch');
        }
        $n = ctype_digit($id) ? (int) $id : 0;
        if ($n <= 0 || !($action === 'end' ? SignIn::endSessionById($n) : SignIn::vouch($n))) {
            throw new HttpError(404, 'Oturum bulunamadı.');
        }
        return ['ok' => true];
    }

    /** POST /api/access/invite: a new invite code. @return array<string,mixed> */
    public static function rotate(): array
    {
        Auth::requireOwner();
        return ['code' => SignIn::rotateInvite()];
    }

    /**
     * POST /api/access/owner-link: a one-time sign-in link for the owner on the shared copy. At home (no session) the
     * answer carries it. Signed in on the shared copy it goes to the owner's mailbox only ({mailed: true}): otherwise a
     * stolen session could make itself a fresh one (the 30-minute rule for a live Binance key) and outlive its end.
     * @return array<string,mixed>
     */
    public static function ownerLink(): array
    {
        Auth::requireOwner();
        $email = Auth::email() !== '' ? Auth::email() : (Auth::ownerEmails()[0] ?? '');
        if ($email === '') {
            throw new HttpError(400, 'Sahibin adresi tanımlı değil: .env içine FINSENT_OWNER_EMAILS yaz.');
        }
        if (Auth::session() !== null) {
            if (!Mailer::configured()) {
                throw new HttpError(400, 'E-posta ayarlı değil: giriş bağlantısını bilgisayarındaki "finsent cloud-owner-link" komutuyla üret.');
            }
            if (!SignIn::mailOwnerLink($email, self::client())) {
                throw new HttpError(429, 'Giriş bağlantısı şu an gönderilemedi: az önce bir tane gönderilmiş olabilir, e-postana bak ya da bir dakika sonra yeniden dene.');
            }
            return ['mailed' => true, 'minutes' => SignIn::OWNER_LINK_MINUTES];
        }
        $base = self::publishedAt();
        if ($base === null) {
            throw new HttpError(400, 'Paylaşılan adres bilinmiyor. Önce paylaşımı başlat (paylasim.bat).');
        }
        return ['url' => $base . SignIn::ownerLink($email), 'minutes' => SignIn::OWNER_LINK_MINUTES];
    }

    /** The address the shared copy is published at, when it is known for sure (never guessed from this request). */
    private static function publishedAt(): ?string
    {
        foreach ([Config::get('FINSENT_PUBLIC_URL'), Settings::get('public_url')] as $u) {
            if ($u !== null && preg_match('#^https?://[A-Za-z0-9.-]+(:\d+)?$#', rtrim($u, '/'))) {
                return rtrim($u, '/');
            }
        }
        return Auth::mode() === 'approval' ? SignIn::baseUrl() : null;     // on the shared copy itself: where the owner is looking at it
    }

    // ------------------------------------------------------------------ helpers
    /** Where a request comes from (also asked by the job door, FinSent\JobToken). @return array{ip: string, agent: string} */
    public static function client(): array
    {
        // behind Cloudflare the visitor's address comes in this header; elsewhere it is the proxy's, and the limits count per door
        $ip = (string) ($_SERVER['HTTP_CF_CONNECTING_IP'] ?? '');
        if (filter_var($ip, FILTER_VALIDATE_IP) === false && Config::get('FINSENT_TRUST_PROXY') === '1') {
            // a host's proxy in front (Render): the first address of X-Forwarded-For. A visitor can forge it, which lets them
            // dodge the per-IP limits (wrong invite codes, failed sign-ins: advisory) but not the ones per e-mail address
            // or for everyone together.
            $ip = trim(explode(',', (string) ($_SERVER['HTTP_X_FORWARDED_FOR'] ?? ''))[0]);
        }
        if (filter_var($ip, FILTER_VALIDATE_IP) === false) {
            $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? '');
        }
        return ['ip' => $ip, 'agent' => mb_substr((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 400)];
    }

    /** One of the sign-in cookies, at an absolute time ($expires 0: until the browser closes; in the past: deleted). */
    public static function cookie(string $name, string $value, int $expires): void
    {
        setcookie($name, $value, ['expires' => $expires, 'path' => '/', 'secure' => SignIn::secure(), 'httponly' => true, 'samesite' => 'Lax']);
    }

    /** A session handed out: its cookie (remembered: 30 days; otherwise until the browser closes), the known-browser cookie, no device token. */
    private static function sessionCookies(string $token, bool $remember, string $known): void
    {
        self::cookie(SignIn::SESSION_COOKIE, $token, $remember ? time() + SignIn::lifetime(true)[0] : 0);
        self::cookie(SignIn::KNOWN_COOKIE, $known, time() + SignIn::KNOWN_DAYS * 86400);
        self::cookie(SignIn::DEVICE_COOKIE, '', time() - 3600);
    }

    /** A JSON value meant as text: anything else (a list, an object) counts as nothing. */
    public static function text(#[\SensitiveParameter] mixed $v): string
    {
        return is_string($v) ? $v : (is_int($v) || is_float($v) ? (string) $v : '');
    }

    /** A JSON value meant as a yes/no: true (or 1, "1", "true") is yes, anything else no. */
    public static function flag(mixed $v): bool
    {
        return $v === true || $v === 1 || $v === '1' || $v === 'true';
    }

    /** A small page in the app's colours, for the links in the owner's mail. */
    private static function page(string $title, string $body, int $status = 200): void
    {
        http_response_code($status);
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-store');
        header('Referrer-Policy: no-referrer');       // the address of this page is the key to it
        echo '<!doctype html><html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">',
            '<title>FinSent</title>', Brand::HEAD, '<style>body{margin:0;display:grid;place-items:center;min-height:100vh;background:#0a0a0b;color:#f4f4f2;font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}',
            '.c{max-width:460px;margin:16px;padding:26px;background:#121214;border:1px solid #232326;border-radius:14px}h1{font-size:20px;margin:0 0 10px}p{margin:0 0 14px;color:#a3a29d}',
            'table{border-collapse:collapse;margin:0 0 18px;font-size:14px}td{padding:4px 14px 4px 0;vertical-align:top}td:first-child{color:#8a8a84;white-space:nowrap}',
            'form{display:flex;flex-wrap:wrap;gap:8px}form.col{flex-direction:column;align-items:flex-start;gap:14px}',
            'button{font:inherit;padding:9px 16px;border-radius:10px;border:1px solid #2e2e32;background:#18181b;color:#f4f4f2;cursor:pointer}',
            'button.go{background:#bf8a2e;border-color:#bf8a2e;color:#140e03;font-weight:600}label{color:#a3a29d;font-size:14px;display:flex;gap:8px;align-items:center}',
            '.b{display:flex;align-items:center;gap:8px;font-weight:700;font-size:17px;line-height:26px;letter-spacing:-.01em;margin-bottom:16px}.b svg{flex:none;margin-left:-4px}</style>',
            '<body><div class="c"><div class="b">', Brand::MARK, 'FinSent</div><h1>', $title, '</h1>', $body, '</div></body></html>';
    }
}
