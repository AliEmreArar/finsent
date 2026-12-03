<?php

// Command-line helper of the sharing scripts (paylasim.bat / paylasim.sh), run inside the web
// container:  php /var/www/html/src/cli.php <command>
//
//   public-url <url>   record the address the shared copy is published at ("-" forgets it)
//   tunnel-url         read a Quick Tunnel's log on standard input, record and print its address
//   invite-link        print the link to hand out (the address with the invite code)
//   owner-link         print a one-time sign-in link for the owner
//   pending            print how many people wait to be let in
//
// Not reachable from the web: the document root is public/, and this file refuses any other caller.

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}

require dirname(__DIR__) . '/vendor/autoload.php';

use FinSent\Auth;
use FinSent\Config;
use FinSent\Settings;
use FinSent\SignIn;

$fail = function (string $why): never {
    fwrite(STDERR, $why . "\n");
    exit(1);
};
$published = function (): ?string {
    foreach ([Config::get('FINSENT_PUBLIC_URL'), Settings::get('public_url')] as $u) {
        if ($u !== null && preg_match('#^https?://[A-Za-z0-9.-]+(:\d+)?$#', rtrim($u, '/'))) {
            return rtrim($u, '/');
        }
    }
    return null;
};

try {
    switch ($argv[1] ?? '') {
        case 'public-url':
            $url = rtrim((string) ($argv[2] ?? ''), '/');
            if ($url === '-' || $url === '') {
                Settings::set('public_url', '');
                echo "forgotten\n";
                break;
            }
            if (!preg_match('#^https://[A-Za-z0-9.-]+(:\d+)?$#', $url)) {
                $fail('not an https address: ' . $url);
            }
            Settings::set('public_url', $url);
            echo $url, "\n";
            break;
        case 'tunnel-url':
            // the log of a Cloudflare Quick Tunnel on standard input: find its address and record it
            $log = (string) stream_get_contents(STDIN);
            if (!preg_match_all('#https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com#', $log, $m)) {
                exit(1);                    // not there yet
            }
            $url = end($m[0]);
            Settings::set('public_url', $url);
            echo $url, "\n";
            break;
        case 'invite-link':
            $base = $published();
            echo $base !== null ? $base . '/?davet=' . SignIn::inviteCode() : 'Davet kodu: ' . SignIn::inviteCode(), "\n";
            break;
        case 'owner-link':
            $base = $published() ?? $fail('Paylaşılan adres bilinmiyor.');
            $owner = Auth::ownerEmails()[0] ?? $fail('Sahibin adresi tanımlı değil: .env içine FINSENT_OWNER_EMAILS yaz.');
            echo $base . SignIn::ownerLink($owner), "\n";
            break;
        case 'pending':
            echo SignIn::pendingCount(), "\n";
            break;
        default:
            $fail('commands: public-url <url|->, invite-link, owner-link, pending');
    }
} catch (\Throwable $e) {
    $fail($e->getMessage());
}
