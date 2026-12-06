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
 * The door of a shared copy that signs people in by the owner's approval (FinSent\SignIn):
 * what a visitor's browser calls before it is let in, the two pages the owner reaches from their
 * mail, and the owner's list of who waits and who is in.
 */
final class AccessController
{
    // ------------------------------------------------------------------ the visitor's side (no sign-in yet)
    /** POST /api/giris/iste {email, name, invite} @return array<string,mixed> */
    public static function request(): array
    {
        $b = Http::body();
        $r = SignIn::request((string) ($b['email'] ?? ''), (string) ($b['name'] ?? ''), (string) ($b['invite'] ?? ''), self::client());
        if ($r['trusted']) {
            // an address already let in: this device gets its session now, with no waiting
            $s = SignIn::status($r['device']);
            if (isset($s['session'])) {
                self::cookie(SignIn::SESSION_COOKIE, $s['session'], SignIn::SESSION_DAYS * 86400);
                return ['status' => 'approved'];
            }
        }
        self::cookie(SignIn::DEVICE_COOKIE, $r['device'], SignIn::REQUEST_DAYS * 86400);
        return ['status' => 'pending', 'code' => SignIn::showCode($r['code']), 'kind' => $r['kind']];
    }

    /** GET /api/giris/durum: the waiting page asks; once the owner said yes, the answer carries the session. @return array<string,mixed> */
    public static function status(): array
    {
        $r = SignIn::status($_COOKIE[SignIn::DEVICE_COOKIE] ?? null);
        if (isset($r['session'])) {
            self::cookie(SignIn::SESSION_COOKIE, $r['session'], SignIn::SESSION_DAYS * 86400);
            self::cookie(SignIn::DEVICE_COOKIE, '', -3600);
            return ['status' => 'approved'];
        }
        if (in_array($r['status'], ['none', 'expired'], true) && isset($_COOKIE[SignIn::DEVICE_COOKIE])) {
            self::cookie(SignIn::DEVICE_COOKIE, '', -3600);
        }
        if (isset($r['code'])) {
            $r['code'] = SignIn::showCode($r['code']);
        }
        return $r;
    }

    /** POST /api/giris/cik: ends this browser's session. @return array<string,mixed> */
    public static function signOut(): array
    {
        SignIn::close($_COOKIE[SignIn::SESSION_COOKIE] ?? null);
        self::cookie(SignIn::SESSION_COOKIE, '', -3600);
        return ['ok' => true];
    }

    // ------------------------------------------------------------------ the owner's pages, reached from their mail
    /**
     * /onay/{id}.{link}: a request to look at, and three answers. Opening the link decides nothing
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
        $who = $e($r['name'] ?: $r['email']);
        if ($method === 'POST') {
            Auth::checkOrigin('POST');
            try {
                $state = SignIn::decide($id, (string) ($_POST['action'] ?? ''));
            } catch (HttpError $err) {
                self::page('Olmadı', '<p>' . $e($err->getMessage()) . '</p>', $err->status);
                return;
            }
            if ($state === 'approved') {
                self::page("$who içeri alındı", '<p>Bekleyen cihazı birkaç saniye içinde uygulamayı açar. Erişimi istediğin zaman uygulamadaki Sistem sayfasından geri alabilirsin.</p>');
            } else {
                $blocked = ($_POST['action'] ?? '') === 'block';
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
        foreach (['Ad' => $r['name'], 'E-posta' => $r['email'], 'Cihaz' => $r['device'], 'Adres' => $r['ip'], 'İstek zamanı' => $r['created_at'],
                  'Doğrulama kodu' => SignIn::showCode((string) $r['code'])] as $label => $value) {
            $rows .= '<tr><td>' . $e($label) . '</td><td>' . $e($value ?? '–') . '</td></tr>';
        }
        self::page("$who erişim istiyor", "<p>Onaylarsan yalnızca bu cihaz içeri alınır. Emin değilsen arkadaşına ekranındaki kodu sor: aynı kodu söylüyorsa bekleyen cihaz onundur.</p>
            <table>$rows</table>
            <form method=\"post\"><button class=\"go\" name=\"action\" value=\"approve\">Onayla</button>
            <button name=\"action\" value=\"deny\">Reddet</button><button name=\"action\" value=\"block\">Reddet ve bu adresi engelle</button></form>");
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
            $token = SignIn::redeemOwner($id, $link, (string) ($_SERVER['HTTP_USER_AGENT'] ?? ''));
            if ($token === null) {
                self::page('Bağlantı geçersiz', '<p>Bu giriş bağlantısı kullanılmış ya da süresi dolmuş. Yenisini iste.</p>', 404);
                return;
            }
            self::cookie(SignIn::SESSION_COOKIE, $token, SignIn::SESSION_DAYS * 86400);
            self::cookie(SignIn::DEVICE_COOKIE, '', -3600);
            header('Location: /', true, 303);
            return;
        }
        self::page('Sahip olarak giriş', '<p>Bu tarayıcıda uygulamanın sahibi olarak oturum açılacak (' . htmlspecialchars((string) $r['email'], ENT_QUOTES) . ').</p>
            <form method="post"><button class="go">Giriş yap</button></form>');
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

    /** POST /api/access/people {email, action: block|unblock} @return array<string,mixed> */
    public static function person(): array
    {
        Auth::requireOwner();
        $b = Http::body();
        SignIn::person((string) ($b['email'] ?? ''), (string) ($b['action'] ?? ''));
        return ['ok' => true];
    }

    /** POST /api/access/invite: a new invite code. @return array<string,mixed> */
    public static function rotate(): array
    {
        Auth::requireOwner();
        return ['code' => SignIn::rotateInvite()];
    }

    /** POST /api/access/owner-link: a one-time sign-in link for the owner on the shared copy. @return array<string,mixed> */
    public static function ownerLink(): array
    {
        Auth::requireOwner();
        $base = self::publishedAt();
        if ($base === null) {
            throw new HttpError(400, 'Paylaşılan adres bilinmiyor. Önce paylaşımı başlat (paylasim.bat).');
        }
        $email = Auth::email() !== '' ? Auth::email() : (Auth::ownerEmails()[0] ?? '');
        if ($email === '') {
            throw new HttpError(400, 'Sahibin adresi tanımlı değil: .env içine FINSENT_OWNER_EMAILS yaz.');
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
            // dodge the per-address limit on wrong invite codes but not the limit for everyone together.
            $ip = trim(explode(',', (string) ($_SERVER['HTTP_X_FORWARDED_FOR'] ?? ''))[0]);
        }
        if (filter_var($ip, FILTER_VALIDATE_IP) === false) {
            $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? '');
        }
        return ['ip' => $ip, 'agent' => mb_substr((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 400)];
    }

    private static function cookie(string $name, string $value, int $seconds): void
    {
        setcookie($name, $value, ['expires' => time() + $seconds, 'path' => '/', 'secure' => SignIn::secure(), 'httponly' => true, 'samesite' => 'Lax']);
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
            'form{display:flex;flex-wrap:wrap;gap:8px}button{font:inherit;padding:9px 16px;border-radius:10px;border:1px solid #2e2e32;background:#18181b;color:#f4f4f2;cursor:pointer}',
            'button.go{background:#bf8a2e;border-color:#bf8a2e;color:#140e03;font-weight:600}',
            '.b{display:flex;align-items:center;gap:8px;font-weight:700;font-size:17px;line-height:26px;letter-spacing:-.01em;margin-bottom:16px}.b svg{flex:none;margin-left:-4px}</style>',
            '<body><div class="c"><div class="b">', Brand::MARK, 'FinSent</div><h1>', $title, '</h1>', $body, '</div></body></html>';
    }
}
