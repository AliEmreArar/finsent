<?php

// Fixture of share_selftest.py, run INSIDE the throwaway self-test container: stands in for the
// owner's machine, which after a push leaves a data version in the copy's database and, for a
// warm-up, the hash of a key (pipeline: finsent.cloud).
//
//   php cache.php version <name>   the data version becomes selftest-<name>
//   php cache.php key <minutes>    a warm-up key good for that long (negative: already over); prints the key
//   php cache.php nokey            the warm-up is over: its key is removed
//   php cache.php rows             the addresses of the answers that are kept, as JSON
//   php cache.php get <setting>    a value of app_settings, as JSON
//   php cache.php job <purpose> <seconds>   a job token of the always-on host (FinSent\JobToken), good for that long
//                                  (negative: already over); prints the token. Never a good one for a real job:
//                                  with it the copy would trade every portfolio of this database that follows the basket
//   php cache.php nojob            the job token is removed

declare(strict_types=1);

require '/var/www/html/vendor/autoload.php';

use FinSent\Cache;
use FinSent\Db;
use FinSent\JobToken;
use FinSent\Settings;

if (getenv('FINSENT_SELFTEST') !== '1') {
    fwrite(STDERR, "refusing: this is not the self-test container\n");
    exit(2);
}
$cmd = $argv[1] ?? '';
$arg = $argv[2] ?? '';
if ($cmd === 'version') {
    $now = Settings::get(Cache::VERSION_KEY);
    if ($now !== null && !str_starts_with($now, 'selftest-')) {
        fwrite(STDERR, "refusing: this database has a data version of its own (a real copy keeps answers by it)\n");
        exit(2);
    }
    Settings::set(Cache::VERSION_KEY, 'selftest-' . preg_replace('/[^a-z0-9]/', '', $arg));
} elseif ($cmd === 'key') {
    $key = bin2hex(random_bytes(32));
    Settings::set(Cache::WARM_KEY, hash('sha256', $key) . ':' . (time() + 60 * (int) $arg));
    echo $key, "\n";
} elseif ($cmd === 'nokey') {
    Db::exec('DELETE FROM app_settings WHERE k = ?', [Cache::WARM_KEY]);
} elseif ($cmd === 'rows') {
    Cache::ensureTables();
    echo json_encode(array_column(Db::all('SELECT k FROM ' . Cache::TABLE . ' ORDER BY k'), 'k')), "\n";
} elseif ($cmd === 'get') {
    echo json_encode(Settings::get($arg)), "\n";
} elseif ($cmd === 'job') {
    $seconds = (int) ($argv[3] ?? 300);
    if (!str_starts_with($arg, 'selftest') && $seconds > 0) {
        fwrite(STDERR, "refusing: the self-test never makes a token that opens a real job (it would trade this database's portfolios)\n");
        exit(2);
    }
    $token = bin2hex(random_bytes(32));
    $now = (int) Db::one('SELECT UNIX_TIMESTAMP() AS t')['t'];
    Settings::set(JobToken::KEY, (string) json_encode(['hash' => hash('sha256', $token), 'purpose' => $arg, 'until' => $now + $seconds]));
    echo $token, "\n";
} elseif ($cmd === 'nojob') {
    Db::exec('DELETE FROM app_settings WHERE k = ?', [JobToken::KEY]);
} else {
    fwrite(STDERR, "usage: cache.php version <name> | key <minutes> | nokey | rows | get <setting> | job <purpose> <seconds> | nojob\n");
    exit(2);
}
