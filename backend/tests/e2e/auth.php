<?php

// Sign-in v2 (e-mail and password, sessions, profile) end to end, in two ways:
//
//  * a fixture of share_selftest.py, run INSIDE the throwaway self-test container
//    (php /tmp/auth.php <command> ...; refuses unless FINSENT_SELFTEST=1, and touches only …@selftest.example):
//      age <email> <created_seconds_ago> <idle_seconds>   every session of the address that is not revoked
//      plant-unapproved <email> [hours_ago] [seconds_after] a request of the old e-mail-only path and its session (prints its token and
//                                                         id): 2 hours ago and 1 s after it by default; 0 hours: now, as the old copy
//                                                         does it during the deploy, after this one's schema mark
//      mark                                               SignIn::markUnapproved()
//      plant-fails <email> <n>                            n failed sign-ins of the address, 30 minutes old
//      age-fails <email> <minutes>                        its failed sign-ins made that much older
//      age-mails <email> <minutes>                        the mails about it made that much older (the 10-minute gap)
//
//  * the suite (?cmd=suite, through ~/finsent-dev/work/fx-php-backend/runphp-e2e.sh on the development machine): the
//    flows driven in this process through the copied front controller (public/index.php), as browsers with cookie
//    jars, against the dev MySQL the dev server talks to. Only rows of …@example.test are written, and they are
//    deleted at the end whatever happens; ?cmd=census only reads (it shows that none are left).
//
// Nothing here reaches an outside service: no mail is sent (the owner's mail is written to a temporary folder), and
// the quote check makes the copy believe Yahoo failed a moment ago, so it is never asked.

declare(strict_types=1);

require '/var/www/html/vendor/autoload.php';

use FinSent\Db;
use FinSent\SignIn;

// ------------------------------------------------------------------ the self-test container's fixture (CLI)
if (PHP_SAPI === 'cli') {
    if (getenv('FINSENT_SELFTEST') !== '1') {
        fwrite(STDERR, "refusing: this is not the self-test container\n");
        exit(2);
    }
    $args = array_slice($argv, 1);
    $email = strtolower((string) ($args[1] ?? ''));
    if (($args[0] ?? '') !== 'mark' && !str_ends_with($email, '@selftest.example')) {
        fwrite(STDERR, "refusing: only …@selftest.example addresses\n");
        exit(2);
    }
    SignIn::ensureTables();
    echo json_encode(fixture((string) ($args[0] ?? ''), $email, array_slice($args, 2))), "\n";
    exit(0);
}

/** @param list<string> $rest @return mixed */
function fixture(string $cmd, string $email, array $rest): mixed
{
    switch ($cmd) {
        case 'age':
            return Db::exec('UPDATE access_sessions SET created_at = DATE_SUB(NOW(), INTERVAL ? SECOND), last_seen = DATE_SUB(NOW(), INTERVAL ? SECOND)
                              WHERE email = ? AND revoked_at IS NULL', [(int) ($rest[0] ?? 0), (int) ($rest[1] ?? 0), $email]);
        case 'plant-unapproved':
            // as commit 88d4a3a did it: a request inserted as approved for an address already in, flipped to used and
            // its session opened in the same PHP request after the owner's mail, nobody's decision on it (two hours ago:
            // outside the door's pace)
            $device = 'Chrome · Android';
            $hours = max(0, (int) ($rest[0] ?? 2));
            $after = max(0, (int) ($rest[1] ?? 1));
            Db::exec("INSERT INTO access_requests (email, name, kind, status, code, device, ip, created_at, expires_at)
                      VALUES (?, NULL, 'guest', 'used', '000000', ?, '203.0.113.9', DATE_SUB(NOW(), INTERVAL ? HOUR), DATE_ADD(NOW(), INTERVAL 5 DAY))", [$email, $device, $hours]);
            $token = bin2hex(random_bytes(32));
            Db::exec('INSERT INTO access_sessions (token_hash, email, device, created_at, last_seen, expires_at)
                      VALUES (?, ?, ?, LEAST(NOW(), DATE_ADD(DATE_SUB(NOW(), INTERVAL ? HOUR), INTERVAL ? SECOND)), NOW(), DATE_ADD(NOW(), INTERVAL 58 DAY))',
                [hash('sha256', $token), $email, $device, $hours, $after]);
            return ['token' => $token, 'session' => (int) Db::pdo()->lastInsertId()];
        case 'mark':
            return SignIn::markUnapproved();
        case 'plant-fails':
            $n = max(0, min(100, (int) ($rest[0] ?? 0)));
            for ($i = 0; $i < $n; $i++) {
                Db::exec("INSERT INTO access_requests (email, kind, status, code, device, ip, created_at, expires_at)
                          VALUES (?, 'login', 'failed', '000000', 'fixture', '203.0.113.7', DATE_SUB(NOW(), INTERVAL 30 MINUTE), NOW())", [$email]);
            }
            return $n;
        case 'age-fails':
            return Db::exec("UPDATE access_requests SET created_at = DATE_SUB(created_at, INTERVAL ? MINUTE) WHERE email = ? AND kind = 'login' AND status = 'failed'",
                [(int) ($rest[0] ?? 0), $email]);
        case 'age-mails':
            return Db::exec('UPDATE access_requests SET mailed_at = DATE_SUB(mailed_at, INTERVAL ? MINUTE) WHERE email = ? AND mailed_at IS NOT NULL',
                [(int) ($rest[0] ?? 0), $email]);
    }
    throw new \InvalidArgumentException("unknown command: $cmd");
}

// ------------------------------------------------------------------ the suite (web, through runphp-e2e.sh)
ini_set('display_errors', '0');
set_time_limit(280);
const TEST_LIKE = '%@example.test';
const HOST = 'finsent.example.test';
const PUBLISHED = 'https://finsent.example.test';
const INVITE = 'E2ETEST23';
const OWNER = 'owner@example.test';

$out = [];
$say = function (string $line) use (&$out): void {
    $out[] = $line;
};
$finish = function () use (&$out): void {
    header_remove();
    http_response_code(200);
    header('Content-Type: text/plain; charset=utf-8');
    echo implode("\n", $out), "\n";
};

// only where the runner put it, on the home copy, with its own database
$why = null;
if (!str_contains(__DIR__, '/_fxwt_')) {
    $why = 'not run from the runner\'s temporary folder';
} elseif (getenv('FINSENT_REQUIRE_LOGIN') === '1') {
    $why = 'this server is a shared copy';
} elseif (getenv('MYSQL_SSL_CA') || getenv('MYSQL_PORT') === '4000' || preg_match('/tidb|cloud|aws|gcp|azure/i', (string) getenv('MYSQL_HOST'))) {
    $why = 'the database is not a local one';
}
if ($why !== null) {
    $say("refusing: $why");
    $finish();
    return;
}

/** Rows of the test's addresses, per table. @return array<string,int> */
function testRows(): array
{
    $n = [];
    foreach (['access_people' => 'email', 'access_requests' => 'email', 'access_sessions' => 'email', 'app_users' => 'email', 'llm_usage' => 'owner',
              'feedback' => 'owner', 'watchlist' => 'owner', 'alerts' => 'owner', 'alert_events' => 'owner'] as $t => $col) {
        try {
            $n[$t] = (int) Db::one("SELECT COUNT(*) AS n FROM `$t` WHERE `$col` LIKE ?", [TEST_LIKE])['n'];
        } catch (\PDOException) {
            $n[$t] = 0;                                    // no such table
        }
    }
    return $n;
}

/** Rows of the access tables that are not the test's: the suite runs only where there are none (its global statements would touch them). */
function otherAccessRows(): int
{
    $n = 0;
    foreach (['access_people', 'access_requests', 'access_sessions'] as $t) {
        try {
            $n += (int) Db::one("SELECT COUNT(*) AS n FROM `$t` WHERE email NOT LIKE ?", [TEST_LIKE])['n'];
        } catch (\PDOException) {
        }
    }
    return $n;
}

/** Live bots of guests (TradeBots::ensureTables would pause them): the Binance checks run only where there are none. */
function liveGuestBots(): int
{
    try {
        return (int) Db::one("SELECT COUNT(*) AS n FROM trade_bots b JOIN exchange_keys k ON k.id = b.key_id WHERE k.network = 'live' AND b.status = 'active' AND b.owner <> ''")['n'];
    } catch (\PDOException) {
        return 0;
    }
}

function cleanupTestRows(string $sink): int
{
    $n = 0;
    foreach (['access_sessions', 'access_requests', 'access_people', 'app_users'] as $t) {
        try {
            $n += Db::exec("DELETE FROM `$t` WHERE email LIKE ?", [TEST_LIKE]);
        } catch (\PDOException) {
        }
    }
    foreach (['llm_usage', 'feedback', 'watchlist', 'alerts', 'alert_events'] as $t) {
        try {
            $n += Db::exec("DELETE FROM `$t` WHERE owner LIKE ?", [TEST_LIKE]);
        } catch (\PDOException) {
        }
    }
    foreach (glob("$sink/*.json") ?: [] as $f) {
        @unlink($f);
    }
    if (is_dir($sink)) {
        @rmdir($sink);
    }
    return $n;
}

$cmd = (string) ($_GET['cmd'] ?? '');
if ($cmd === 'census') {
    $say('test rows (…@example.test): ' . json_encode(testRows()));
    $say('other rows in the access tables: ' . otherAccessRows());
    $say('live bots of guests: ' . liveGuestBots());
    $finish();
    return;
}
if ($cmd !== 'suite') {
    $say('usage: ?cmd=suite|census');
    $finish();
    return;
}

/** php://input, as the front controller reads a request's body (Http::body), for the requests made in this process. */
final class FakeInput
{
    public static string $body = '';
    /** @var resource|null */
    public $context;
    private string $data = '';
    private int $pos = 0;

    public function stream_open(string $path, string $mode, int $options, ?string &$opened): bool
    {
        if ($path !== 'php://input') {
            return false;
        }
        $this->data = self::$body;
        $this->pos = 0;
        return true;
    }

    public function stream_read(int $count): string
    {
        $chunk = substr($this->data, $this->pos, $count);
        $this->pos += strlen($chunk);
        return $chunk;
    }

    public function stream_eof(): bool
    {
        return $this->pos >= strlen($this->data);
    }

    /** @return array<int|string,int> */
    public function stream_stat(): array
    {
        return [];
    }
}

/** A visitor's browser: its own address (X-Forwarded-For), user agent and cookie jar. */
final class Browser
{
    /** @var array<string,string> */
    public array $jar = [];
    /** @var array<string,string> the raw Set-Cookie line of each cookie the last answer set or deleted */
    public array $set = [];
    /** @var list<string> every body any browser was answered with */
    public static array $bodies = [];
    public static string $front = '';

    public function __construct(public string $ip, public string $agent = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36')
    {
    }

    /**
     * One request through the front controller.
     * @param array<string,mixed>|null $body JSON body
     * @param array<string,string>|null $form a posted form
     * @param array<string,string> $headers extra request headers (Origin, Sec-Fetch-Site ...)
     * @return array{0: int, 1: mixed, 2: list<string>}
     */
    public function call(string $method, string $path, ?array $body = null, ?array $form = null, array $headers = []): array
    {
        $uri = parse_url($path);
        $server = ['REQUEST_METHOD' => $method, 'REQUEST_URI' => $path, 'HTTP_HOST' => HOST, 'HTTP_USER_AGENT' => $this->agent,
                   'HTTP_X_FORWARDED_FOR' => $this->ip, 'REMOTE_ADDR' => '127.0.0.1', 'HTTP_X_FORWARDED_PROTO' => 'https',
                   'CONTENT_TYPE' => $form !== null ? 'application/x-www-form-urlencoded' : 'application/json'];
        if ($method === 'POST') {
            $server['HTTP_ORIGIN'] = PUBLISHED;
            $server['HTTP_SEC_FETCH_SITE'] = 'same-origin';
        }
        foreach ($headers as $k => $v) {
            $server['HTTP_' . strtoupper(str_replace('-', '_', $k))] = $v;
        }
        $keep = $_SERVER;
        $_SERVER = $server + array_intersect_key($keep, array_flip(['DOCUMENT_ROOT', 'SCRIPT_FILENAME', 'SERVER_NAME', 'SERVER_PORT', 'PATH']));
        $_GET = [];
        parse_str((string) ($uri['query'] ?? ''), $_GET);
        $_POST = $form ?? [];
        $_COOKIE = $this->jar;
        FakeInput::$body = $body !== null ? (string) json_encode($body) : ($method === 'POST' && $form === null ? '{}' : '');
        header_remove();
        http_response_code(200);
        stream_wrapper_unregister('php');
        stream_wrapper_register('php', FakeInput::class);
        ob_start();
        try {
            (static function (string $front): void {
                require $front;
            })(self::$front);
        } finally {
            $text = (string) ob_get_clean();
            stream_wrapper_restore('php');
            $_SERVER = $keep;
        }
        $status = (int) http_response_code();
        $sent = headers_list();
        header_remove();
        $this->set = [];
        foreach ($sent as $h) {
            if (stripos($h, 'Set-Cookie:') !== 0) {
                continue;
            }
            $line = trim(substr($h, 11));
            [$pair] = explode(';', $line, 2);
            [$name, $value] = array_map('trim', explode('=', $pair, 2)) + [1 => ''];
            $this->set[$name] = $line;
            if ($value === '' || $value === 'deleted' || preg_match('/max-age=0\b/i', $line)) {
                unset($this->jar[$name]);
            } else {
                $this->jar[$name] = urldecode($value);
            }
        }
        self::$bodies[] = $text;
        $json = json_decode($text, true);
        return [$status, $json !== null || $text === 'null' ? $json : $text, $sent];
    }

    public function cookie(string $name): ?string
    {
        return $this->jar[$name] ?? null;
    }
}

$passed = 0;
$failed = [];
$check = function (string $name, bool $ok, mixed $detail = '') use (&$passed, &$failed, $say): void {
    if ($ok) {
        $passed++;
        $say("ok   $name");
    } else {
        $failed[] = $name;
        $say("FAIL $name  " . mb_substr(is_string($detail) ? $detail : (string) json_encode($detail, JSON_UNESCAPED_UNICODE), 0, 500));
    }
};
$warnings = [];
set_error_handler(function (int $no, string $msg, string $file, int $line) use (&$warnings): bool {
    if (!(error_reporting() & $no)) {
        return false;                                      // silenced with @ where it happened
    }
    $warnings[] = basename($file) . ":$line $msg";
    return true;
});

$sink = sys_get_temp_dir() . '/finsent-e2e-mail-' . bin2hex(random_bytes(4));
$env = ['FINSENT_REQUIRE_LOGIN' => '1', 'FINSENT_SIGNIN' => 'approval', 'FINSENT_OWNER_EMAILS' => OWNER, 'FINSENT_INVITE_CODE' => INVITE,
        'FINSENT_PUBLIC_URL' => PUBLISHED, 'FINSENT_TRUST_PROXY' => '1', 'FINSENT_SELFTEST' => '1', 'FINSENT_MAIL_SINK' => $sink,
        'RESEND_API_KEY' => '', 'RENDER_EXTERNAL_URL' => '', 'FINSENT_CACHE' => '', 'FINSENT_ACT_AS' => '', 'FINSENT_VAULT_KEY' => '',
        'FINSENT_BINANCE_LIVE' => '', 'FINSENT_BINANCE_LIVE_MAX_USDT' => ''];
foreach ($env as $k => $v) {
    putenv($v === '' ? $k : "$k=$v");                   // PHP undoes these when this request ends
}
Browser::$front = dirname(__DIR__, 2) . '/public/index.php';

/** What the copy "sent" so far, oldest first. @return list<array<string,string>> */
$mails = function () use ($sink): array {
    $files = glob("$sink/*.json") ?: [];
    sort($files);
    return array_values(array_filter(array_map(fn($f) => json_decode((string) file_get_contents($f), true), $files), 'is_array'));
};
$lastMail = function () use ($mails): array {
    $box = $mails();
    return $box ? $box[count($box) - 1] : [];
};
$linkIn = function (array $mail, string $kind): string {
    return preg_match('#' . preg_quote(PUBLISHED, '#') . '(/' . $kind . '/\d+\.[a-f0-9]{64})#', (string) ($mail['text'] ?? ''), $m) ? $m[1] : '';
};
$sessionCookie = fn(Browser $b): string => $b->set[SignIn::SESSION_COOKIE] ?? '';
$daysAhead = function (string $line): ?float {
    return preg_match('/expires=([^;]+)/i', $line, $m) && ($t = strtotime($m[1])) !== false ? ($t - time()) / 86400 : null;
};
$sid = fn(Browser $b): int => (int) ($b->call('GET', '/api/me')[1]['session']['id'] ?? 0);

$quoteMark = sys_get_temp_dir() . '/finsent_down_yahoo';
$quoteMarkBefore = is_file($quoteMark) ? [(string) file_get_contents($quoteMark), (int) filemtime($quoteMark)] : null;
try {
    $other = otherAccessRows();
    if ($other > 0) {
        throw new \RuntimeException("the access tables hold $other rows of other addresses: the suite's global statements (markUnapproved, the owner's housekeeping) would touch them");
    }
    $leftover = cleanupTestRows($sink);                   // what a run that was cut off left behind
    if ($leftover > 0) {
        $say("(removed $leftover rows an interrupted run left)");
    }
    $stranger = new Browser('198.51.100.10');
    $ayse = new Browser('198.51.100.11');
    $boss = new Browser('198.51.100.12', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36');
    $thief = new Browser('198.51.100.13');
    $laptop = new Browser('198.51.100.14', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:133.0) Gecko/20100101 Firefox/133.0');
    $mehmet = new Browser('198.51.100.15');
    $pw = 'mavi kedi bahçede';

    // --- a stranger gets the door and nothing else
    [$s] = $stranger->call('GET', '/api/me');
    $check('stranger: /api/me is refused', $s === 401, $s);
    [$s, $page, $h] = $stranger->call('GET', '/hisse/THYAO');
    $csp = (string) current(array_filter($h, fn($x) => stripos($x, 'Content-Security-Policy:') === 0));
    $check('stranger: any page is the sign-in page, sent with its script policy', $s === 200 && is_string($page) && !str_contains($page, '/assets/app.js')
        && str_contains($csp, "script-src 'self'") && str_contains($csp, "frame-ancestors 'none'"), [$s, $csp]);
    [$s, $r] = $stranger->call('GET', '/api/giris/durum');
    $check('stranger: nothing is waiting for them', $s === 200 && $r === ['status' => 'none'], $r);
    $form = ['email' => 'x@example.test', 'name' => 'X', 'password' => $pw, 'invite' => INVITE];
    [$s] = $stranger->call('POST', '/api/giris/iste', ['invite' => ''] + $form);
    [$s2, $r2] = $stranger->call('POST', '/api/giris/iste', ['invite' => 'YANLISKOD1'] + $form);
    $check('sign-up: no invite code or a wrong one is refused', $s === 403 && $s2 === 403 && str_contains((string) ($r2['error'] ?? ''), 'Davet kodu geçersiz'), [$s, $s2, $r2]);
    [$s, $r] = $stranger->call('POST', '/api/giris/iste', ['email' => 'adres degil'] + $form);
    $check('sign-up: not an e-mail address', $s === 400 && ($r['error'] ?? '') === 'Geçerli bir e-posta adresi yaz.', $r);
    [$s, $r] = $stranger->call('POST', '/api/giris/iste', ['name' => '  '] + $form);
    $check('sign-up: no name', $s === 400 && ($r['error'] ?? '') === 'Adını yaz: uygulamada bu adla görünürsün.', $r);
    $codes = [];
    foreach (['', '12345678', 'x@example.test', ['a']] as $bad) {
        [$s, $r] = $stranger->call('POST', '/api/giris/iste', ['password' => $bad] + $form);
        $codes[] = [$s, $r['error'] ?? ''];
    }
    $check('sign-up needs a password: missing, common, the address itself, not text',
        array_column($codes, 0) === [400, 400, 400, 400] && str_contains($codes[1][1], 'yaygın') && str_contains($codes[2][1], 'e-posta adresinle'), $codes);
    [$s] = $stranger->call('POST', '/api/giris/iste', $form, null, ['Origin' => 'https://evil.example', 'Sec-Fetch-Site' => 'cross-site']);
    $check('sign-up from another site\'s page: refused', $s === 403, $s);
    $check('none of this reached the owner\'s inbox', $mails() === [], $mails());

    // --- a friend signs up; signing up lets nobody in
    [$s, $r] = $ayse->call('POST', '/api/giris/iste', ['email' => ' Ayse@Example.TEST ', 'name' => 'Ayşe Yılmaz', 'password' => $pw, 'invite' => ' e2etest-23 ', 'remember' => true]);
    $code = (string) ($r['code'] ?? '');
    $check('sign-up: the request waits, the screen shows a code, and the answer says nothing more',
        $s === 200 && is_array($r) && array_keys($r) === ['status', 'code'] && $r['status'] === 'pending' && preg_match('/^\d{3} \d{3}$/', $code) === 1, [$s, $r]);
    $check('the waiting browser holds a device token no script can read', $ayse->cookie(SignIn::DEVICE_COOKIE) !== null
        && stripos($ayse->set[SignIn::DEVICE_COOKIE] ?? '', 'HttpOnly') !== false, $ayse->set);
    [$s, $r] = $ayse->call('GET', '/api/giris/durum');
    $check('waiting: still pending, the same code, no kind', $r === ['status' => 'pending', 'code' => $code], $r);
    [$s] = $ayse->call('GET', '/api/me');
    $check('waiting is not being in', $s === 401 && $ayse->cookie(SignIn::SESSION_COOKIE) === null, $s);
    $box = $mails();
    $check('the owner gets one mail: kayıt olmak istiyor, with the code, the address and the device',
        count($box) === 1 && ($box[0]['to'] ?? '') === OWNER && str_contains($box[0]['subject'], 'Ayşe Yılmaz kayıt olmak istiyor') && str_contains($box[0]['subject'], $code)
        && str_contains($box[0]['text'], 'ayse@example.test') && str_contains($box[0]['text'], 'Chrome · Android'), $box);
    $onay = $box ? $linkIn($box[0], 'onay') : '';
    $check('the link in the mail points at the published address', $onay !== '', $box[0]['text'] ?? '');
    $hashOnRequest = Db::one("SELECT pass_hash FROM access_requests WHERE email = 'ayse@example.test' AND status = 'pending'")['pass_hash'] ?? null;
    $check('the password waits on the request, hashed', is_string($hashOnRequest) && password_verify($pw, $hashOnRequest), (bool) $hashOnRequest);

    // --- the owner's page: looking decides nothing, the button does, once
    [$s, $page] = $stranger->call('GET', $onay);
    $check('the owner\'s page shows a new person with its three buttons', $s === 200 && str_contains((string) $page, 'kayıt olmak istiyor')
        && str_contains((string) $page, $code) && str_contains((string) $page, 'Reddet ve bu adresi engelle'), $s);
    [$s] = $stranger->call('POST', $onay, null, ['action' => 'approve'], ['Origin' => 'https://evil.example', 'Sec-Fetch-Site' => 'cross-site']);
    $check('the button pressed from another site\'s page: refused', $s === 403, $s);
    [$s, $page] = $stranger->call('POST', $onay, null, ['action' => 'approve']);
    $check('the owner approves', $s === 200 && str_contains((string) $page, 'içeri alındı'), $s);
    [$s] = $stranger->call('POST', $onay, null, ['action' => 'approve']);
    $check('the link works once', $s === 404, $s);
    [$s, $r] = $thief->call('GET', '/api/giris/durum');
    $check('another browser gains nothing from the approval', $r === ['status' => 'none'], $r);
    [$s, $r] = $ayse->call('GET', '/api/giris/durum');
    $line = $sessionCookie($ayse);
    $days = $daysAhead($line);
    $check('the waiting browser is let in, remembered for 30 days', $s === 200 && $r === ['status' => 'approved', 'name' => 'Ayşe Yılmaz']
        && stripos($line, 'HttpOnly') !== false && stripos($line, 'SameSite=Lax') !== false && $days !== null && abs($days - 30) < 0.1, [$r, $line]);
    $known = $ayse->set[SignIn::KNOWN_COOKIE] ?? '';
    $check('... with the known-browser cookie (400 days) and without the device token', $ayse->cookie(SignIn::KNOWN_COOKIE) !== null
        && abs(($daysAhead($known) ?? 0) - 400) < 0.1 && $ayse->cookie(SignIn::DEVICE_COOKIE) === null, $ayse->set);
    [$s, $r] = $ayse->call('GET', '/api/giris/durum');
    $check('the device token is spent', $r === ['status' => 'none'], $r);
    [$s, $me] = $ayse->call('GET', '/api/me');
    $check('she is in: name, password, session', $s === 200 && $me['email'] === 'ayse@example.test' && $me['owner'] === false && $me['name'] === 'Ayşe Yılmaz'
        && $me['password'] === true && $me['session']['via'] === 'onay' && $me['session']['remember'] === true && is_int($me['session']['id'])
        && is_string($me['session']['ends_at']), $me);
    $ayseSession = (int) ($me['session']['id'] ?? 0);

    // --- the owner: a sign-in link by mail, with the invite code
    [$s, $r] = $boss->call('POST', '/api/giris/sahip', ['email' => 'Owner@Example.test', 'invite' => INVITE]);
    $box = $mails();
    $gir = count($box) === 2 ? $linkIn($box[1], 'gir') : '';
    $check('owner link: {status: sent}, and a mail with /gir/ to the owner', $s === 200 && $r === ['status' => 'sent'] && $gir !== '' && ($box[1]['to'] ?? '') === OWNER, [$r, count($box)]);
    [$s, $r] = $stranger->call('POST', '/api/giris/sahip', ['email' => 'ayse@example.test', 'invite' => INVITE]);
    $check('owner link for a guest\'s address: the same answer, no mail', $s === 200 && $r === ['status' => 'sent'] && count($mails()) === 2, [$r, count($mails())]);
    [$s] = (new Browser('198.51.100.16'))->call('POST', '/api/giris/sahip', ['email' => OWNER, 'invite' => 'YANLIS']);
    $check('owner link with a wrong code: 403', $s === 403, $s);
    [$s, $page] = $boss->call('GET', $gir);
    $check('opening the link signs nobody in yet; the form offers "beni hatırla", unticked', $s === 200 && str_contains((string) $page, 'Bu cihazda beni hatırla (30 gün)')
        && !str_contains((string) $page, 'checked') && $boss->cookie(SignIn::SESSION_COOKIE) === null, $s);
    [$s, , $h] = $boss->call('POST', $gir, null, ['remember' => '1']);
    $line = $sessionCookie($boss);
    $check('pressing the button: 303 to /, a session remembered for 30 days', $s === 303 && in_array('Location: /', $h, true) && abs(($daysAhead($line) ?? 0) - 30) < 0.1, [$s, $line]);
    [$s, $me] = $boss->call('GET', '/api/me');
    $check('the owner is in: no password, session by link', $s === 200 && $me['owner'] === true && $me['password'] === null && $me['session']['via'] === 'baglanti', $me);
    $bossSession = (int) ($me['session']['id'] ?? 0);
    [$s] = $thief->call('POST', $gir, null, []);
    $check('the sign-in link works once', $s === 404, $s);
    fixture('age-mails', OWNER, ['2']);                                         // past the minute between two owner's links
    $before = count($mails());
    [$s, $r] = $boss->call('POST', '/api/access/owner-link');
    $box = $mails();
    $path = count($box) === $before + 1 ? $linkIn($box[$before], 'gir') : '';
    $check('a link asked for in the app on the shared copy goes to the owner\'s mailbox, never into the answer',
        $s === 200 && $r === ['mailed' => true, 'minutes' => SignIn::OWNER_LINK_MINUTES] && $path !== '' && ($box[$before]['to'] ?? '') === OWNER, [$s, $r]);
    [$s2, $r2] = $boss->call('POST', '/api/access/owner-link');
    $check('... and asked for again within the minute: 429, nothing in the answer either', $s2 === 429 && !isset($r2['url']), [$s2, $r2]);
    $phone = new Browser('198.51.100.18');
    [$s] = $path !== '' ? $phone->call('POST', $path, null, []) : [0];
    $line = $sessionCookie($phone);
    $check('a link made in the app, without "beni hatırla": a session cookie with no Expires', $s === 303 && $line !== '' && stripos($line, 'expires=') === false, [$s, $line]);

    // --- the owner's address typed into the sign-up form
    $before = count($mails());
    [$s, $r] = $thief->call('POST', '/api/giris/iste', ['email' => OWNER, 'name' => 'Ben', 'password' => 'hirsiz olmak kolay', 'invite' => INVITE]);
    [, $acc] = $boss->call('GET', '/api/access');
    $check('the owner\'s address in the sign-up form: a code, no mail, nothing to approve',
        $s === 200 && array_keys((array) $r) === ['status', 'code'] && count($mails()) === $before
        && !array_filter($acc['pending'] ?? [], fn($p) => $p['email'] === OWNER), [$r, count($mails()) - $before]);
    $ign = Db::one("SELECT pass_hash FROM access_requests WHERE email = ? AND status = 'ignored'", [OWNER]);
    $check('... and no password kept for it', $ign !== null && $ign['pass_hash'] === null, $ign);

    // --- signing in with the password
    [$s, $r] = $laptop->call('POST', '/api/giris/gir', ['email' => 'AYSE@example.test', 'password' => $pw]);
    $line = $sessionCookie($laptop);
    $check('a fresh browser signs in: 200, a session cookie with no Expires, the known-browser cookie, both HttpOnly',
        $s === 200 && $r === ['status' => 'ok', 'name' => 'Ayşe Yılmaz'] && $line !== '' && stripos($line, 'expires=') === false && stripos($line, 'HttpOnly') !== false
        && stripos($laptop->set[SignIn::KNOWN_COOKIE] ?? '', 'HttpOnly') !== false, [$r, $laptop->set]);
    $box = $mails();
    $check('the owner is told: yeni bir cihazdan girdi', count($box) === $before + 1 && str_contains($lastMail()['subject'] ?? '', 'Ayşe Yılmaz yeni bir cihazdan girdi'), count($box) - $before);
    [$s, $me] = $laptop->call('GET', '/api/me');
    $check('... signed in by password, not remembered', $s === 200 && $me['session']['via'] === 'sifre' && $me['session']['remember'] === false, $me['session'] ?? $me);
    [$s] = $laptop->call('POST', '/api/giris/cik');
    [$s2] = $laptop->call('GET', '/api/me');
    $check('signing out ends the session; the known-browser cookie stays', $s === 200 && $s2 === 401 && $laptop->cookie(SignIn::KNOWN_COOKIE) !== null, [$s, $s2]);
    $before = count($mails());
    [$s] = $laptop->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $pw, 'remember' => true]);
    $check('signing in again from the same browser: no mail', $s === 200 && count($mails()) === $before, count($mails()) - $before);
    [$s] = $stranger->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $pw], null, ['Origin' => 'https://evil.example', 'Sec-Fetch-Site' => 'cross-site']);
    $check('signing in from another site\'s page: refused', $s === 403, $s);
    [$s, $r] = $stranger->call('POST', '/api/giris/gir', ['email' => '', 'password' => '']);
    [$s2, $r2] = $stranger->call('POST', '/api/giris/gir', ['email' => 'adres', 'password' => 'x']);
    $check('signing in: the address and the password are needed', [$s, $s2] === [400, 400] && ($r['error'] ?? '') === 'E-posta adresini ve şifreni yaz.'
        && ($r2['error'] ?? '') === 'Geçerli bir e-posta adresi yaz.', [$r, $r2]);

    // --- one answer for every failure
    $mehmet->call('POST', '/api/giris/iste', ['email' => 'mehmet@example.test', 'name' => 'Mehmet', 'password' => 'sari limon agaci', 'invite' => INVITE]);
    Db::exec("INSERT INTO access_people (email, name, status, decided_at) VALUES ('eski@example.test', 'Eski Dost', 'approved', NOW())");     // in before passwords
    $kemal = new Browser('198.51.100.19');
    $kemal->call('POST', '/api/giris/iste', ['email' => 'kemal@example.test', 'name' => 'Kemal', 'password' => 'mor dag yolu uzun', 'invite' => INVITE]);
    [, $acc] = $boss->call('GET', '/api/access');
    $kemalReq = current(array_filter($acc['pending'] ?? [], fn($p) => $p['email'] === 'kemal@example.test')) ?: ['id' => 0];
    $boss->call('POST', "/api/access/requests/{$kemalReq['id']}", ['action' => 'approve']);
    $boss->call('POST', '/api/access/people', ['email' => 'kemal@example.test', 'action' => 'block']);
    $bodies = [];
    $guess = new Browser('198.51.100.20');
    foreach ([['nobody@example.test', $pw], [OWNER, $pw], ['ayse@example.test', 'yanlis sifre burada'], ['mehmet@example.test', 'sari limon agaci'],
              ['kemal@example.test', 'mor dag yolu uzun'], ['eski@example.test', 'herhangi bir sey']] as [$e, $p]) {
        [$s] = $guess->call('POST', '/api/giris/gir', ['email' => $e, 'password' => $p]);
        $bodies[] = [$s, Browser::$bodies[count(Browser::$bodies) - 1]];
    }
    $check('one answer for every failure: unknown, owner, wrong password, waiting, blocked, no password yet',
        array_values(array_unique(array_column($bodies, 0))) === [401] && count(array_unique(array_column($bodies, 1))) === 1
        && $bodies[0][1] === '{"error":"E-posta ya da şifre hatalı."}', $bodies);
    $check('... and no session for any of them', $guess->cookie(SignIn::SESSION_COOKIE) === null, $guess->jar);

    // --- limits
    $tries = [];
    for ($i = 0; $i < 5; $i++) {
        $tries[] = $guess->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => "yanlis sifre $i"])[0];
    }
    [$s, $r] = $guess->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $pw]);
    $check('5 wrong passwords (one above), then 429; the right one waits too', $tries === [401, 401, 401, 401, 429] && $s === 429
        && str_contains((string) ($r['error'] ?? ''), '15 dakika'), [$tries, $s, $r]);
    $ghost = [];
    for ($i = 0; $i < 6; $i++) {
        $ghost[] = $guess->call('POST', '/api/giris/gir', ['email' => 'ghost@example.test', 'password' => "tahmin $i olsun"])[0];
    }
    $check('an unknown address gets the same sequence', $ghost === [401, 401, 401, 401, 401, 429], $ghost);
    fixture('age-fails', 'ayse@example.test', ['20']);
    fixture('plant-fails', 'ayse@example.test', ['14']);                                    // 19 in the day, none in the last 15 minutes
    $before = count($mails());
    [$s] = $ayse->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => 'yanlis bir daha']);   // her own phone: known
    [$s2] = $ayse->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => 'yanlis bir daha 2']);
    $flood = array_values(array_filter(array_slice($mails(), $before), fn($m) => str_contains($m['subject'], 'çok sayıda hatalı şifre denemesi')));
    $check('the 20th failure of the day mails the owner, once', [$s, $s2] === [401, 401] && count($flood) === 1
        && str_contains($flood[0]['subject'], 'ayse@example.test'), [$s, $s2, count($flood)]);
    [$s, $r] = (new Browser('198.51.100.21'))->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $pw]);
    $check('a fresh browser is refused for the rest of the day', $s === 429 && str_contains((string) ($r['error'] ?? ''), 'bugün'), [$s, $r]);
    [$s] = $ayse->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $pw, 'remember' => true]);
    $check('a browser she used before still gets in', $s === 200, $s);
    [, $acc] = $boss->call('GET', '/api/access');
    $people = array_column($acc['people'] ?? [], null, 'email');
    $check('owner: people show the password, today\'s failures and live devices', ($people['ayse@example.test']['has_password'] ?? null) === true
        && ($people['ayse@example.test']['fails_today'] ?? 0) >= 20 && ($people['ayse@example.test']['devices'] ?? 0) === 2
        && ($people['eski@example.test']['has_password'] ?? null) === false && $acc['fails_today'] >= 20, $people['ayse@example.test'] ?? $acc);
    $results = array_column($acc['logins'] ?? [], 'result');
    $check('owner: the last sign-ins, with failures and the flood mark', in_array('ok', $results, true) && in_array('failed', $results, true)
        && in_array('flood', $results, true) && count($acc['logins']) === 30 && is_bool($acc['logins'][0]['mailed']), array_count_values($results));

    // --- a forgotten password: a new one with the invite code, the owner's approval, every session ends
    fixture('age-mails', 'ayse@example.test', ['11']);
    $phone3 = new Browser('198.51.100.22', 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1');
    $newPw = 'turuncu bulut gecesi';
    [$s, $r] = $phone3->call('POST', '/api/giris/iste', ['email' => 'ayse@example.test', 'name' => 'Ayşe Y.', 'password' => $newPw, 'invite' => INVITE]);
    $check('an address that is in asks again: the very same answer as a new one, no session', $s === 200 && array_keys((array) $r) === ['status', 'code']
        && $phone3->cookie(SignIn::SESSION_COOKIE) === null && $phone3->call('GET', '/api/me')[0] === 401, [$s, $r]);
    $mail = $lastMail();
    $check('the owner\'s mail: şifresini yenilemek istiyor, with the stored and the typed name', str_contains($mail['subject'] ?? '', 'Ayşe Yılmaz şifresini yenilemek istiyor')
        && str_contains($mail['text'] ?? '', 'Kayıtlı ad: Ayşe Yılmaz') && str_contains($mail['text'] ?? '', 'Yazılan ad: Ayşe Y.'), $mail['subject'] ?? '');
    [, $acc] = $boss->call('GET', '/api/access');
    $reset = current(array_filter($acc['pending'] ?? [], fn($p) => $p['email'] === 'ayse@example.test')) ?: [];
    $check('owner: the request is a reset, with the stored name', ($reset['note'] ?? '') === 'reset' && ($reset['stored_name'] ?? '') === 'Ayşe Yılmaz'
        && ($reset['name'] ?? '') === 'Ayşe Y.', $reset);
    [$s, $page] = $stranger->call('GET', $linkIn($mail, 'onay'));
    $check('the owner\'s page for it: no block button, both names', $s === 200 && str_contains((string) $page, 'şifresini yenilemek istiyor')
        && !str_contains((string) $page, 'engelle</button>') && str_contains((string) $page, 'Kayıtlı ad') && str_contains((string) $page, 'Yazılan ad'), $s);
    [$s, $r] = $boss->call('POST', '/api/access/requests/' . (int) ($reset['id'] ?? 0), ['action' => 'block']);
    $check('blocking from a reset request is refused (409)', $s === 409 && str_contains((string) ($r['error'] ?? ''), 'Erişimi kaldır'), [$s, $r]);
    [$s, $r] = $boss->call('POST', '/api/access/requests/' . (int) ($reset['id'] ?? 0), ['action' => 'approve']);
    [$s2] = $ayse->call('GET', '/api/me');
    [$s3] = $laptop->call('GET', '/api/me');
    $check('approving the new password ends every other session at once', $s === 200 && ($r['status'] ?? '') === 'approved' && [$s2, $s3] === [401, 401], [$s, $s2, $s3]);
    [$s, $r] = $phone3->call('GET', '/api/giris/durum');
    $check('the waiting browser is let in', $r === ['status' => 'approved', 'name' => 'Ayşe Yılmaz'], $r);
    $fresh = new Browser('198.51.100.23');
    [$s] = $fresh->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $pw]);
    [$s2] = $fresh->call('POST', '/api/giris/gir', ['email' => 'ayse@example.test', 'password' => $newPw]);
    $check('the old password no longer works, the new one does (failures before the approval no longer count)', [$s, $s2] === [401, 200], [$s, $s2]);

    // --- a new device of an address that is in without a password
    // as the code before v2 left it: a request the owner decided, then the waiting browser's session
    $legacyRow = "INSERT INTO access_requests (email, name, kind, status, code, device, ip, created_at, decided_at, expires_at)
                  VALUES (?, NULL, 'guest', 'used', '123456', ?, '203.0.113.20', DATE_SUB(NOW(), INTERVAL ? SECOND), DATE_SUB(NOW(), INTERVAL ? SECOND), NOW())";
    $legacySession = function (string $email, string $device, int $ago): string {
        $tok = bin2hex(random_bytes(32));
        Db::exec('INSERT INTO access_sessions (token_hash, email, device, created_at, last_seen, expires_at)
                  VALUES (?, ?, ?, DATE_SUB(NOW(), INTERVAL ? SECOND), NOW(), DATE_ADD(NOW(), INTERVAL 50 DAY))', [hash('sha256', $tok), $email, $device, $ago]);
        return $tok;
    };
    Db::exec($legacyRow, ['eski@example.test', 'Safari · iPhone', 10 * 86400 + 3600, 10 * 86400 + 5]);
    $eskiOld = $legacySession('eski@example.test', 'Safari · iPhone', 10 * 86400);
    $eskiPhone = new Browser('198.51.100.24');
    $eskiPhone->jar[SignIn::SESSION_COOKIE] = $eskiOld;
    [$s, $me] = $eskiPhone->call('GET', '/api/me');
    $check('a session made before v2 (10 days old): in, no password, no remember', $s === 200 && $me['password'] === false && $me['session']['remember'] === null
        && $me['session']['via'] === null, $me);
    $eskiNew = new Browser('198.51.100.25');
    $eskiNew->call('POST', '/api/giris/iste', ['email' => 'eski@example.test', 'name' => 'Eski', 'password' => 'yesil vadi sabahi', 'invite' => INVITE]);
    $mail = $lastMail();
    [, $acc] = $boss->call('GET', '/api/access');
    $dev = current(array_filter($acc['pending'] ?? [], fn($p) => $p['email'] === 'eski@example.test')) ?: [];
    $check('the owner\'s mail and list: yeni bir cihazdan girmek istiyor', str_contains($mail['subject'] ?? '', 'Eski Dost yeni bir cihazdan girmek istiyor')
        && ($dev['note'] ?? '') === 'device', [$mail['subject'] ?? '', $dev]);
    [$s] = $boss->call('POST', '/api/access/requests/' . (int) ($dev['id'] ?? 0), ['action' => 'block']);
    [$s2] = $boss->call('POST', '/api/access/requests/' . (int) ($dev['id'] ?? 0), ['action' => 'approve']);
    [$s3, $me] = $eskiPhone->call('GET', '/api/me');
    $check('blocking it is refused; approving it sets the password and keeps the old session', [$s, $s2, $s3] === [409, 200, 200] && $me['password'] === true, [$s, $s2, $s3]);
    $eskiNew->call('GET', '/api/giris/durum');
    [$s2] = (new Browser('198.51.100.26'))->call('POST', '/api/giris/gir', ['email' => 'eski@example.test', 'password' => 'yesil vadi sabahi']);
    $check('... and the password works from anywhere', $s2 === 200, $s2);

    // --- lifetimes
    Db::exec("INSERT INTO access_people (email, name, status, decided_at, pass_hash, pass_set_at) VALUES ('zeynep@example.test', 'Zeynep', 'approved', NOW(), ?, NOW())",
        [password_hash('pembe deniz feneri', PASSWORD_DEFAULT)]);
    $z = new Browser('198.51.100.27');
    $zr = new Browser('198.51.100.28');
    $zr->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'pembe deniz feneri', 'remember' => true]);
    $z->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'pembe deniz feneri']);
    $zid = $sid($z);
    $zrid = $sid($zr);
    $age = fn(int $id, int $created, int $idle) => Db::exec("UPDATE access_sessions SET created_at = DATE_SUB(NOW(), INTERVAL ? SECOND), last_seen = DATE_SUB(NOW(), INTERVAL ? SECOND)
                                                             WHERE id = ? AND email LIKE '%@example.test'", [$created, $idle, $id]);
    $age($zid, 3 * 3600, 3 * 3600);
    $age($zrid, 3 * 86400, 600);
    [$s] = $z->call('GET', '/api/me');
    [$s2] = $zr->call('GET', '/api/me');
    $check('not remembered and unused for 3 hours: out; remembered, 3 days old: in', [$s, $s2] === [401, 200], [$s, $s2]);
    $age($zrid, 3 * 86400, 15 * 86400);
    [$s] = $zr->call('GET', '/api/me');
    $check('remembered but unused for 15 days: out', $s === 401, $s);
    $age($zrid, 31 * 86400, 600);
    [$s] = $zr->call('GET', '/api/me');
    $check('remembered, 31 days old though in use: out (the end is read, never moved)', $s === 401, $s);
    $legacy = function (int $daysOld): Browser {
        $tok = bin2hex(random_bytes(32));
        Db::exec("INSERT INTO access_sessions (token_hash, email, device, created_at, last_seen, expires_at)
                  VALUES (?, 'zeynep@example.test', 'eski cihaz', DATE_SUB(NOW(), INTERVAL ? DAY), NOW(), DATE_ADD(NOW(), INTERVAL 30 DAY))", [hash('sha256', $tok), $daysOld]);
        $b = new Browser('198.51.100.29');
        $b->jar[SignIn::SESSION_COOKIE] = $tok;
        return $b;
    };
    [$s] = $legacy(46)->call('GET', '/api/me');
    [$s2] = $legacy(10)->call('GET', '/api/me');
    $check('a session made before v2: 46 days old out, 10 days old in', [$s, $s2] === [401, 200], [$s, $s2]);
    $ends = Db::one('SELECT TIMESTAMPDIFF(SECOND, NOW(), expires_at) AS left_s FROM access_sessions WHERE id = ?', [$zrid]);
    $check('a session in use never has its end moved', $ends !== null && (int) $ends['left_s'] < 30 * 86400 + 60, $ends);

    // --- the profile
    $zp = new Browser('198.51.100.30');
    $zp->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'pembe deniz feneri', 'remember' => true]);
    $zq = new Browser('198.51.100.31');
    $zq->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'pembe deniz feneri']);
    [$s, $p] = $zp->call('GET', '/api/me/profile');
    $check('profile: a guest, the invite code, the password, this session first', $s === 200 && $p['kind'] === 'guest' && $p['invite'] === INVITE
        && $p['email'] === 'zeynep@example.test' && $p['password']['set'] === true && $p['password']['can_set'] === true && $p['password']['why_not'] === null
        && ($p['sessions'][0]['current'] ?? null) === true && $p['sessions'][0]['id'] === $p['session']['id'] && count($p['sessions']) >= 2
        && ($p['sessions'][1]['current'] ?? null) === false && is_string($p['since']) && array_key_exists('limit', $p['llm']), $p);
    [$s, $r] = $zp->call('POST', '/api/me/name', ['name' => '<b>Zeynep</b> K.']);
    [, $me] = $zp->call('GET', '/api/me');
    $check('profile: a new name, stored as text', $s === 200 && !str_contains((string) ($r['name'] ?? '<'), '<') && $me['name'] === $r['name'], [$r, $me['name'] ?? null]);
    [$s, $r] = $zp->call('POST', '/api/me/name', ['name' => '  ']);
    $check('profile: an empty name is refused', $s === 400 && ($r['error'] ?? '') === 'Adını yaz.', $r);
    [$s, $r] = $zp->call('POST', '/api/me/password', ['current' => 'yanlis sifre bu', 'password' => 'lacivert gece mavisi', 'end_others' => true]);
    [$s2] = $zp->call('GET', '/api/me');
    $check('profile: a wrong current password is 400, not 401, and the visitor stays in', $s === 400 && ($r['error'] ?? '') === 'Şu anki şifren doğru değil.' && $s2 === 200, [$s, $r, $s2]);
    [$s, $r] = $zp->call('POST', '/api/me/password', ['current' => 'pembe deniz feneri', 'password' => '12345678']);
    [$s2, $r2] = $zp->call('POST', '/api/me/password', ['current' => 'pembe deniz feneri', 'password' => 'pembe deniz feneri']);
    $check('profile: a weak password, or the same one, is refused', $s === 400 && str_contains((string) ($r['error'] ?? ''), 'yaygın') && $s2 === 400
        && ($r2['error'] ?? '') === 'Yeni şifre eskisiyle aynı.', [$r, $r2]);
    [$s, $r] = $zp->call('POST', '/api/me/password', ['current' => 'pembe deniz feneri', 'password' => 'lacivert gece mavisi', 'end_others' => true]);
    [$s2] = $zq->call('GET', '/api/me');
    [$s3] = $zp->call('GET', '/api/me');
    $check('profile: a new password, the other sessions ended', $s === 200 && ($r['ok'] ?? null) === true && ($r['ended'] ?? 0) >= 1 && [$s2, $s3] === [401, 200], [$r, $s2, $s3]);
    [$s, $r] = $boss->call('POST', '/api/me/password', ['password' => 'sahip sifresi olmaz']);
    $check('profile: the owner has no password (403)', $s === 403 && ($r['error'] ?? '') === SignIn::OWNER_NO_PASSWORD, [$s, $r]);
    [$s, $p] = $boss->call('GET', '/api/me/profile');
    $check('profile: the owner\'s, without the invite code, cannot set a password', $s === 200 && $p['kind'] === 'owner' && $p['invite'] === null
        && $p['password']['can_set'] === false && $p['password']['why_not'] === SignIn::OWNER_NO_PASSWORD && $p['since'] === null, $p);
    [$s, $r] = $zp->call('POST', "/api/me/sessions/$ayseSession/end");
    $check('profile: ending somebody else\'s session is 404', $s === 404 && ($r['error'] ?? '') === 'Oturum bulunamadı.', [$s, $r]);
    $zo = new Browser('198.51.100.32');
    $zo->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'lacivert gece mavisi']);
    $zoid = $sid($zo);
    [$s, $r] = $zp->call('POST', "/api/me/sessions/$zoid/end");
    [$s2] = $zo->call('GET', '/api/me');
    $check('profile: ending one of one\'s other sessions', $s === 200 && $r === ['ok' => true, 'signed_out' => false] && $s2 === 401, [$s, $r, $s2]);
    $zo->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'lacivert gece mavisi']);
    [$s, $r] = $zp->call('POST', '/api/me/sessions/end-others');
    [$s2] = $zo->call('GET', '/api/me');
    $check('profile: ending every other session', $s === 200 && $r === ['ended' => 1] && $s2 === 401, [$r, $s2]);
    $zpid = $sid($zp);
    [$s, $r] = $zp->call('POST', "/api/me/sessions/$zpid/end");
    [$s2] = $zp->call('GET', '/api/me');
    $check('profile: ending this session signs this browser out', $s === 200 && $r === ['ok' => true, 'signed_out' => true] && $s2 === 401
        && $zp->cookie(SignIn::SESSION_COOKIE) === null, [$r, $s2]);

    // --- a session the old e-mail-only path opened
    Db::exec("INSERT INTO access_people (email, name, status, decided_at) VALUES ('can@example.test', 'Can', 'approved', DATE_SUB(NOW(), INTERVAL 3 DAY))");
    $planted = fixture('plant-unapproved', 'can@example.test', []);
    $marked = fixture('mark', '', []);
    $can = new Browser('198.51.100.33');
    $can->jar[SignIn::SESSION_COOKIE] = $planted['token'];
    [$s, $me] = $can->call('GET', '/api/me');
    $check('old path: the session is marked onaysiz and keeps working', $marked >= 1 && $s === 200 && ($me['session']['via'] ?? '') === 'onaysiz' && $me['password'] === false, [$marked, $me]);
    [, $p] = $can->call('GET', '/api/me/profile');
    $check('old path: the profile says why no password can be set', ($p['password']['can_set'] ?? null) === false && ($p['password']['why_not'] ?? '') === SignIn::VOUCH_FIRST, $p['password'] ?? $p);
    [$s, $r] = $can->call('POST', '/api/me/password', ['password' => 'kirmizi elma bahcesi']);
    [$s2] = $can->call('POST', '/api/me/sessions/end-others');
    $check('old path: no first password, no ending other sessions (403)', [$s, $s2] === [403, 403] && ($r['error'] ?? '') === SignIn::VOUCH_FIRST, [$s, $s2]);
    [, $acc] = $boss->call('GET', '/api/access');
    $listed = array_column($acc['legacy'] ?? [], null, 'session_id');
    $check('owner: the session is listed under the ones opened without approval', isset($listed[$planted['session']])
        && $listed[$planted['session']]['email'] === 'can@example.test' && $listed[$planted['session']]['ip'] === '203.0.113.9', $acc['legacy'] ?? null);
    [$s, $r] = $boss->call('POST', "/api/access/sessions/{$planted['session']}/vouch");
    [$s2, $r2] = $can->call('POST', '/api/me/password', ['password' => 'kirmizi elma bahcesi']);
    [$s3] = $boss->call('POST', "/api/access/sessions/{$planted['session']}/vouch");
    $check('owner vouches ("Tanıdık"): the password can be set; vouching twice is 404', [$s, $s2, $s3] === [200, 200, 404] && $r === ['ok' => true], [$s, $s2, $s3, $r2]);
    [, $me] = $can->call('GET', '/api/me');
    $check('... and the session counts as approved', ($me['session']['via'] ?? '') === 'onay' && $me['password'] === true, $me['session'] ?? $me);
    [$s] = $can->call('GET', '/api/access');
    [$s2] = $can->call('POST', "/api/access/sessions/{$planted['session']}/end");
    $check('a guest reaches none of the owner\'s doors', [$s, $s2] === [403, 403], [$s, $s2]);

    // --- the old path, fail closed: the deploy overlap, a slow mail, a session nothing ties to the owner's decision
    $passHash = fn(string $email) => Db::one('SELECT pass_hash FROM access_people WHERE email = ?', [$email])['pass_hash'] ?? null;
    Db::exec("INSERT INTO access_people (email, name, status, decided_at) VALUES ('ece@example.test', 'Ece', 'approved', DATE_SUB(NOW(), INTERVAL 5 DAY))");
    Db::exec($legacyRow, ['ece@example.test', 'Chrome · Android', 5 * 86400 + 600, 5 * 86400 + 4]);
    $eceOwn = new Browser('198.51.100.41');
    $eceOwn->jar[SignIn::SESSION_COOKIE] = $legacySession('ece@example.test', 'Chrome · Android', 5 * 86400);
    // the old copy, still serving during the deploy, after this one made its schema mark: a request inserted approved,
    // flipped to used, and its session opened in the same PHP request, with no mark
    Db::exec("INSERT INTO access_requests (email, name, kind, status, code, device, ip, expires_at)
              VALUES ('ece@example.test', NULL, 'guest', 'used', '000000', 'Chrome · Android', '203.0.113.30', DATE_ADD(NOW(), INTERVAL 7 DAY))");
    $overlap = new Browser('203.0.113.30');
    $overlap->jar[SignIn::SESSION_COOKIE] = $legacySession('ece@example.test', 'Chrome · Android', 0);
    [$s, $r] = $overlap->call('POST', '/api/me/password', ['password' => 'saldirganin uzun sifresi']);
    [$s2] = $overlap->call('POST', '/api/me/sessions/end-others');
    [$s3] = $eceOwn->call('GET', '/api/me');
    $check('deploy overlap: a session the old path opened after the schema mark sets no first password and ends nothing (403)',
        [$s, $s2, $s3] === [403, 403, 200] && ($r['error'] ?? '') === SignIn::VOUCH_FIRST && $passHash('ece@example.test') === null, [$s, $r, $s2, $s3]);
    [$s, $r] = $eceOwn->call('POST', '/api/me/password', ['password' => 'kendi uzun sifresi']);
    [, $me] = $eceOwn->call('GET', '/api/me');
    $check('... while her own session from before v2, opened by the owner\'s approval, sets her first password', $s === 200 && $me['password'] === true
        && $me['session']['via'] === null, [$s, $r, $me['session'] ?? null]);
    Db::exec("INSERT INTO access_people (email, name, status, decided_at) VALUES ('dilek@example.test', 'Dilek', 'approved', DATE_SUB(NOW(), INTERVAL 9 DAY))");
    Db::exec($legacyRow, ['dilek@example.test', 'Safari · iPhone', 9 * 86400 + 600, 9 * 86400 + 4]);
    Db::exec("INSERT INTO access_requests (email, name, kind, status, code, device, ip, created_at, expires_at)
              VALUES ('dilek@example.test', NULL, 'guest', 'used', '000000', 'Safari · iPhone', '203.0.113.31', DATE_SUB(NOW(), INTERVAL 2 HOUR), DATE_ADD(NOW(), INTERVAL 5 DAY))");
    $slow = new Browser('203.0.113.31');
    $slow->jar[SignIn::SESSION_COOKIE] = $legacySession('dilek@example.test', 'Safari · iPhone', 7200 - 100);    // the owner's mail took 100 s
    fixture('mark', '', []);
    [, $me] = $slow->call('GET', '/api/me');
    [$s, $r] = $slow->call('POST', '/api/me/password', ['password' => 'ikinci saldirgan sifresi']);
    $check('old path, slow mail: a session 100 s after its request is marked onaysiz and sets no first password', ($me['session']['via'] ?? '') === 'onaysiz'
        && $s === 403 && $passHash('dilek@example.test') === null, [$me['session'] ?? null, $s, $r]);
    Db::exec("INSERT INTO access_people (email, name, status, decided_at) VALUES ('fikret@example.test', 'Fikret', 'approved', DATE_SUB(NOW(), INTERVAL 9 DAY))");
    $untied = new Browser('203.0.113.32');
    $untied->jar[SignIn::SESSION_COOKIE] = $legacySession('fikret@example.test', 'Firefox · Linux', 3600);
    [, $p] = $untied->call('GET', '/api/me/profile');
    [$s] = $untied->call('POST', '/api/me/password', ['password' => 'ucuncu saldirgan sifresi']);
    [, $acc] = $boss->call('GET', '/api/access');
    $check('a session from before v2 that no request the owner decided came before: onaysiz, no first password, listed for the owner',
        ($p['password']['can_set'] ?? null) === false && ($p['session']['via'] ?? '') === 'onaysiz' && $s === 403 && $passHash('fikret@example.test') === null
        && in_array('fikret@example.test', array_column($acc['legacy'] ?? [], 'email'), true)
        && !in_array($sid($eceOwn), array_column($acc['legacy'] ?? [], 'session_id'), true),
        [$p['password'] ?? $p, $s, array_column($acc['legacy'] ?? [], 'email')]);

    // --- a browser two invited people share keeps its known-browser token
    foreach (['deniz' => 'Deniz', 'selin' => 'Selin'] as $who => $name) {
        Db::exec("INSERT INTO access_people (email, name, status, decided_at, pass_hash, pass_set_at) VALUES (?, ?, 'approved', NOW(), ?, NOW())",
            ["$who@example.test", $name, password_hash("$who uzun sifresi", PASSWORD_DEFAULT)]);
    }
    $shared = new Browser('198.51.100.42');
    $shared->call('POST', '/api/giris/gir', ['email' => 'deniz@example.test', 'password' => 'deniz uzun sifresi']);
    $k1 = $shared->cookie(SignIn::KNOWN_COOKIE);
    $shared->call('POST', '/api/giris/gir', ['email' => 'selin@example.test', 'password' => 'selin uzun sifresi']);
    $k2 = $shared->cookie(SignIn::KNOWN_COOKIE);
    $shared->call('POST', '/api/giris/cik');
    fixture('age-mails', 'deniz@example.test', ['11']);
    $before = count($mails());
    [$s] = $shared->call('POST', '/api/giris/gir', ['email' => 'deniz@example.test', 'password' => 'deniz uzun sifresi']);
    $notices = array_filter(array_slice($mails(), $before), fn($m) => str_contains($m['subject'] ?? '', 'Deniz yeni bir cihazdan girdi'));
    $check('a browser two people share keeps one known-browser token: the first one back gets no "yeni bir cihazdan" mail',
        $k1 !== null && $k2 === $k1 && $s === 200 && $notices === [], [$k1 === $k2, $s, count($notices)]);

    // --- a request from before v2 still waiting, for someone who has a password now
    $waitTok = bin2hex(random_bytes(32));
    $waitLink = bin2hex(random_bytes(32));
    Db::exec("INSERT INTO access_requests (email, name, kind, status, code, device_hash, link_hash, device, ip, expires_at)
              VALUES ('deniz@example.test', 'Deniz', 'guest', 'pending', '654321', ?, ?, 'Firefox · Windows', '203.0.113.33', DATE_ADD(NOW(), INTERVAL 5 DAY))",
        [hash('sha256', $waitTok), hash('sha256', $waitLink)]);
    $oldId = (int) Db::pdo()->lastInsertId();
    [, $acc] = $boss->call('GET', '/api/access');
    $old = current(array_filter($acc['pending'] ?? [], fn($p) => $p['email'] === 'deniz@example.test')) ?: [];
    [, $page] = $stranger->call('GET', "/onay/$oldId.$waitLink");
    [$s] = $boss->call('POST', "/api/access/requests/$oldId", ['action' => 'approve']);
    [$s2] = $shared->call('GET', '/api/me');
    $waiter = new Browser('203.0.113.33');
    $waiter->jar[SignIn::DEVICE_COOKIE] = $waitTok;
    [, $r] = $waiter->call('GET', '/api/giris/durum');
    [$s3] = (new Browser('198.51.100.43'))->call('POST', '/api/giris/gir', ['email' => 'deniz@example.test', 'password' => 'deniz uzun sifresi']);
    $check('a request from before v2 for someone with a password: an old request, no new password promised; approving it lets that device in and ends nothing',
        ($old['note'] ?? '') === 'old' && str_contains((string) $page, 'şifresi değişmez') && !str_contains((string) $page, 'yeni şifre')
        && [$s, $s2, $s3] === [200, 200, 200] && ($r['status'] ?? '') === 'approved', [$old['note'] ?? null, $s, $s2, $r, $s3]);

    // --- what a hidden tab asks on its own is not use of the session
    $bgId = $sid($shared);
    $idleOf = fn(int $id): int => (int) (Db::one('SELECT TIMESTAMPDIFF(SECOND, last_seen, NOW()) AS i FROM access_sessions WHERE id = ?', [$id])['i'] ?? -1);
    Db::exec("UPDATE access_sessions SET last_seen = DATE_SUB(NOW(), INTERVAL 600 SECOND) WHERE id = ? AND email LIKE '%@example.test'", [$bgId]);
    [$s] = $shared->call('GET', '/api/me', null, null, ['X-FinSent-Background' => '1']);
    $idle1 = $idleOf($bgId);
    $shared->call('GET', '/api/me');
    $check('a request marked as a hidden tab\'s own leaves last_seen alone; any other moves it', $s === 200 && $idle1 >= 590 && $idleOf($bgId) < 60, [$s, $idle1]);

    // --- the owner's tools
    $e1 = new Browser('198.51.100.34');
    $e1->call('POST', '/api/giris/gir', ['email' => 'eski@example.test', 'password' => 'yesil vadi sabahi']);
    [$s] = $boss->call('POST', '/api/access/people', ['email' => 'eski@example.test', 'action' => 'clear-password']);
    [$s2, $me] = $e1->call('GET', '/api/me');
    [$s3] = (new Browser('198.51.100.35'))->call('POST', '/api/giris/gir', ['email' => 'eski@example.test', 'password' => 'yesil vadi sabahi']);
    $check('owner clears a password: the session goes on, asking for one; the old password no longer works', [$s, $s2, $s3] === [200, 200, 401] && $me['password'] === false, [$s, $s2, $s3]);
    [$s, $r] = $boss->call('GET', '/api/access/sessions?email=Eski@Example.test');
    $vias = array_column($r['sessions'] ?? [], 'via');
    $first = $r['sessions'][0] ?? [];
    $check('owner: a person\'s sessions, with how each was opened', $s === 200 && in_array('sifre', $vias, true) && in_array(null, $vias, true)
        && array_key_exists('live', $first) && array_key_exists('ip', $first) && $first['live'] === true, $r);
    $e1id = $sid($e1);
    [$s] = $boss->call('POST', "/api/access/sessions/$e1id/end");
    [$s2] = $e1->call('GET', '/api/me');
    [$s3] = $boss->call('POST', "/api/access/sessions/$e1id/end");
    $check('owner ends one session: that browser is out; again: 404', [$s, $s2, $s3] === [200, 401, 404], [$s, $s2, $s3]);
    [$s] = $boss->call('POST', '/api/access/people', ['email' => 'eski@example.test', 'action' => 'clear-password', 'end_sessions' => true]);
    [$s2] = $eskiPhone->call('GET', '/api/me');
    $check('owner clears a password and ends the sessions', [$s, $s2] === [200, 401], [$s, $s2]);
    [$s] = $boss->call('POST', '/api/access/people', ['email' => 'can@example.test', 'action' => 'end-sessions']);
    [$s2] = $can->call('GET', '/api/me');
    [$s3, $r3] = $boss->call('POST', '/api/access/people', ['email' => 'can@example.test', 'action' => 'sil']);
    [$s4] = $boss->call('POST', '/api/access/people', ['email' => 'yok@example.test', 'action' => 'block']);
    $check('owner ends all of a person\'s sessions; an unknown action is 400, an unknown person 404', [$s, $s2, $s3, $s4] === [200, 401, 400, 404], [$s, $s2, $s3, $r3, $s4]);

    // --- the real Binance network
    if (liveGuestBots() === 0) {
        $g = new Browser('198.51.100.36');
        $g->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'lacivert gece mavisi']);
        [$s, $r] = $g->call('POST', '/api/exchange/keys', ['network' => 'live', 'api_key' => str_repeat('a', 64), 'api_secret' => str_repeat('b', 64), 'ack' => 'canli-v1']);
        [$s2] = $g->call('POST', '/api/exchange/order', ['network' => 'live', 'symbol' => 'BTCUSDT', 'side' => 'buy', 'quote_usdt' => 10]);
        [$s3] = $g->call('POST', '/api/exchange/bots', ['network' => 'live', 'mode' => 'daily', 'strategy_id' => 1, 'budget_usdt' => 50]);
        $check('binance: a guest cannot connect a live key (403); a live order or bot without one is 404', $s === 403
            && str_contains((string) ($r['error'] ?? ''), 'yalnızca uygulamanın sahibine açık') && [$s2, $s3] === [404, 404], [$s, $r, $s2, $s3]);
        [$s, $r] = $g->call('GET', '/api/exchange');
        $check('binance: the page is told live is closed for a guest', $s === 200 && ($r['live']['allowed'] ?? null) === false && ($r['live']['setting'] ?? '') === 'owner'
            && ($r['live']['max_usdt'] ?? 0) == 100 && is_string($r['live']['why'] ?? null), $r['live'] ?? $r);
        [$s, $r] = $boss->call('POST', '/api/exchange/keys', ['network' => 'live', 'api_key' => str_repeat('a', 64), 'api_secret' => str_repeat('b', 64)]);
        $check('binance: the owner without the acknowledgement: 400', $s === 400 && str_contains((string) ($r['error'] ?? ''), 'üç kutuyu'), [$s, $r]);
        [$s, $r] = $boss->call('POST', '/api/exchange/keys', ['network' => 'live', 'api_key' => str_repeat('a', 64), 'api_secret' => str_repeat('b', 64), 'ack' => 'canli-v1']);
        $check('binance: the owner, acknowledged, from a fresh session: past the gates (503 here: no vault key)', $s === 503, [$s, $r]);
        Db::exec("UPDATE access_sessions SET created_at = DATE_SUB(NOW(), INTERVAL 31 MINUTE) WHERE id = ? AND email LIKE '%@example.test'", [$bossSession]);
        [$s, $r] = $boss->call('POST', '/api/exchange/keys', ['network' => 'live', 'api_key' => str_repeat('a', 64), 'api_secret' => str_repeat('b', 64), 'ack' => 'canli-v1']);
        [, $ov] = $boss->call('GET', '/api/exchange');
        $check('binance: the owner from a session older than 30 minutes: 403', $s === 403 && str_contains((string) ($r['error'] ?? ''), 'son 30 dakikada')
            && ($ov['live']['allowed'] ?? null) === true && ($ov['live']['fresh_session'] ?? null) === false, [$s, $r, $ov['live'] ?? null]);
        fixture('age-mails', OWNER, ['2']);
        [$s, $r] = $boss->call('POST', '/api/access/owner-link');
        $check('binance: that session cannot make itself a fresh one: the sign-in link goes to the mailbox, not into the answer',
            $s === 200 && ($r['mailed'] ?? null) === true && !isset($r['url']), [$s, $r]);
    } else {
        $say('skip binance: the database holds live bots of guests (TradeBots::ensureTables would pause them)');
    }

    // --- a person's watchlist and alerts are their own
    $wa = new Browser('198.51.100.50');
    [$sa] = $wa->call('POST', '/api/giris/gir', ['email' => 'zeynep@example.test', 'password' => 'lacivert gece mavisi']);
    $wb = new Browser('198.51.100.51');
    [$sb] = $wb->call('POST', '/api/giris/gir', ['email' => 'deniz@example.test', 'password' => 'deniz uzun sifresi']);
    $wsym = Db::one("SELECT symbol FROM market_daily WHERE symbol IN ('THYAO', 'ASELS', 'GARAN', 'AKBNK', 'BTCUSDT') ORDER BY symbol LIMIT 1")['symbol'] ?? null;
    if ($sa === 200 && $sb === 200 && $wsym !== null) {
        [$s, $r] = $wa->call('POST', '/api/watchlist', ['symbol' => strtolower($wsym)]);
        [$s2, $r2] = $wa->call('POST', '/api/watchlist', ['symbol' => $wsym]);
        $check('watchlist: a guest stars a symbol; starring it again adds nothing', $s === 200 && $s2 === 200
            && array_column($r2['items'] ?? [], 'symbol') === [$wsym] && in_array($r2['items'][0]['market'] ?? '', ['bist', 'crypto'], true), [$s, $r, $s2]);
        $newest = Db::one('SELECT trade_date, close FROM market_daily WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1', [$wsym]);
        $it = $r2['items'][0] ?? [];
        $check('watchlist: a row carries the symbol\'s newest daily close (one ordered read per symbol)',
            substr((string) ($it['as_of'] ?? ''), 0, 10) === substr((string) $newest['trade_date'], 0, 10)
            && abs((float) ($it['close'] ?? 0) - (float) $newest['close']) < 1e-9, [$it, $newest]);
        [$s, $r] = $wb->call('GET', '/api/watchlist');
        $check('watchlist: another guest does not see it', $s === 200 && ($r['items'] ?? null) === [], [$s, $r]);
        [$s, $r] = $wb->call('POST', "/api/watchlist/$wsym/delete");
        [, $r2] = $wa->call('GET', '/api/watchlist');
        $check('watchlist: nor can they take it off', $s === 200 && array_column($r2['items'] ?? [], 'symbol') === [$wsym], [$s, $r2]);
        [$s, $r] = $wa->call('POST', '/api/watchlist', ['symbol' => 'YOKBOYLE9']);
        [$s2] = $wa->call('POST', '/api/watchlist', ['symbol' => '../x']);
        [$s3] = $wa->call('POST', '/api/watchlist', ['symbol' => $wsym], null, ['Origin' => 'https://evil.example', 'Sec-Fetch-Site' => 'cross-site']);
        $check('watchlist: an unknown symbol is 404, a malformed one 400, another site\'s page 403', [$s, $s2, $s3] === [404, 400, 403], [$s, $r, $s2, $s3]);
        [$s, $r] = $wa->call('POST', "/api/watchlist/$wsym/delete");
        $check('watchlist: the guest takes it off', $s === 200 && ($r['items'] ?? null) === [], [$s, $r]);

        // an alert set from the form; the host's record of it firing reaches its owner only, once
        [$s, $a] = $wa->call('POST', '/api/alerts', ['symbol' => $wsym, 'kind' => 'price_above', 'value' => 1e8, 'note' => 'e2e']);
        $aid = (int) ($a['id'] ?? 0);
        $check('alarm form: POST /api/alerts sets an alert', $s === 200 && $aid > 0 && ($a['kind'] ?? '') === 'price_above', [$s, $a]);
        [, $lb] = $wb->call('GET', '/api/alerts');
        $check('alarm: another guest does not see it', !in_array($aid, array_map('intval', array_column($lb['alerts'] ?? [], 'id')), true), $lb);
        try {
            Db::exec("CREATE TABLE IF NOT EXISTS alert_events (alert_id BIGINT NOT NULL PRIMARY KEY,
                      owner VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '', value DOUBLE NOT NULL,
                      fired_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, KEY idx_alert_events_owner (owner)) ENGINE=InnoDB");
            Db::exec("INSERT IGNORE INTO alert_events (alert_id, owner, value) VALUES (?, 'zeynep@example.test', 123456789)", [$aid]);
            [, $cb] = $wb->call('POST', '/api/alerts/check');
            [$s, $ca] = $wa->call('POST', '/api/alerts/check');
            [, $ca2] = $wa->call('POST', '/api/alerts/check');
            $mine = array_values(array_filter($ca['fired'] ?? [], fn($f) => (int) $f['id'] === $aid));
            $check('alarm: what the host saw fire is told to its owner on the next check, once, and to nobody else',
                $s === 200 && count($mine) === 1 && abs((float) $mine[0]['current'] - 123456789) < 1 && ($mine[0]['note'] ?? '') === 'e2e'
                && !in_array($aid, array_map('intval', array_column($ca2['fired'] ?? [], 'id')), true)
                && !in_array($aid, array_map('intval', array_column($cb['fired'] ?? [], 'id')), true), [$ca, $ca2, $cb]);
            $row = Db::one('SELECT active, triggered_value FROM alerts WHERE id = ?', [$aid]);
            $check('alarm: ... and is closed with the value the host saw', (int) ($row['active'] ?? 1) === 0 && abs((float) ($row['triggered_value'] ?? 0) - 123456789) < 1, $row);
        } finally {
            Db::exec("DELETE FROM alert_events WHERE owner LIKE ?", [TEST_LIKE]);
        }
    } else {
        $say("skip watchlist: sign-ins $sa / $sb, symbol " . var_export($wsym, true));
    }

    // --- the quote: the last price known when the source fails
    $sym = null;
    $freshFile = fn(string $f): bool => is_file($f) && time() - (int) filemtime($f) < 60;
    foreach (['THYAO', 'ASELS', 'GARAN', 'AKBNK', 'EREGL', 'BIMAS', 'KCHOL', 'SISE', 'TUPRS', 'FROTO'] as $candidate) {
        if (Db::one('SELECT 1 FROM market_daily WHERE symbol = ? LIMIT 1', [$candidate]) && !$freshFile(sys_get_temp_dir() . "/finsent_quote_$candidate.json")
            && !$freshFile(sys_get_temp_dir() . "/finsent_bars_{$candidate}_IS_5m_1d.json")) {
            $sym = $candidate;
            break;
        }
    }
    if ($sym !== null) {
        file_put_contents($quoteMark, '');                    // Yahoo "failed" a moment ago: the copy does not ask it again for a minute
        [$s, $r, $h] = $boss->call('GET', "/api/quote/$sym");
        $check("quote: Yahoo down, /api/quote/$sym answers the last price known, marked stale (from " . ($r['stale_from'] ?? '?') . ')', $s === 200 && ($r['stale'] ?? null) === true
            && in_array($r['stale_from'] ?? '', ['live', 'cache', 'close'], true) && in_array('X-FinSent-Stale: 1', $h, true) && isset($r['price'], $r['as_of'])
            && count($r) === 15, [$s, array_intersect_key((array) $r, array_flip(['stale', 'stale_from', 'as_of', 'source']))]);
    } else {
        $say('skip quote: no stock with daily bars and without a fresh quote file');
    }

    // --- nothing of a hash ever goes out
    $all = implode("\n", Browser::$bodies);
    $check('no answer carries a password hash', !str_contains($all, '$2y$') && !str_contains($all, '$argon2'), '');

    // --- the limiter of the invite code, last (as in the self-test)
    $guesser = new Browser('198.51.100.40');
    $codes = [];
    for ($i = 0; $i < 11; $i++) {
        $codes[] = $guesser->call('POST', '/api/giris/iste', ['email' => 'x@example.test', 'name' => 'X', 'password' => $pw, 'invite' => sprintf('TAHMIN%04d', $i)])[0];
    }
    [$s] = $guesser->call('POST', '/api/giris/iste', ['email' => 'x@example.test', 'name' => 'X', 'password' => $pw, 'invite' => INVITE]);
    $check('wrong invite codes: refused one by one, then the address waits, even with the right code', $codes === array_merge(array_fill(0, 10, 403), [429]) && $s === 429, [$codes, $s]);
} catch (\Throwable $e) {
    $failed[] = 'the suite stopped';
    $say('FAIL the suite stopped: ' . get_class($e) . ': ' . $e->getMessage() . ' at ' . basename($e->getFile()) . ':' . $e->getLine());
} finally {
    restore_error_handler();
    if ($quoteMarkBefore === null) {
        @unlink($quoteMark);
    } else {
        @file_put_contents($quoteMark, $quoteMarkBefore[0]);
        @touch($quoteMark, $quoteMarkBefore[1]);
    }
    try {
        $removed = cleanupTestRows($sink);
        $left = testRows();
        $say("cleanup: removed $removed rows; left of …@example.test: " . json_encode($left));
        if (array_sum($left) !== 0) {
            $failed[] = 'cleanup';
        }
    } catch (\Throwable $e) {
        $failed[] = 'cleanup';
        $say('FAIL cleanup: ' . $e->getMessage());
    }
}
foreach (array_slice(array_values(array_unique($warnings)), 0, 20) as $w) {
    $say("warning: $w");
}
$say(sprintf('%d passed, %d failed', $passed, count($failed)));
$finish();
