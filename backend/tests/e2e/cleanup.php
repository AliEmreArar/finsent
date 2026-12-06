<?php

// Fixture of share_selftest.py, run INSIDE the throwaway self-test container: removes every row the
// self-test's visitors (…@selftest.example) left in the database. Nothing else is touched.

declare(strict_types=1);

require '/var/www/html/vendor/autoload.php';

use FinSent\Db;

if (getenv('FINSENT_SELFTEST') !== '1') {
    fwrite(STDERR, "refusing: this is not the self-test container\n");
    exit(2);
}
$like = '%@selftest.example';
$n = 0;
foreach (['alerts', 'drawings', 'strategies', 'paper_accounts', 'feedback', 'llm_usage'] as $table) {
    $n += Db::exec("DELETE FROM `$table` WHERE owner LIKE ?", [$like]);       // paper_trades go with their account (foreign key)
}
foreach (['app_users', 'access_people', 'access_requests', 'access_sessions'] as $table) {
    try {
        $n += Db::exec("DELETE FROM `$table` WHERE email LIKE ?", [$like]);
    } catch (\PDOException) {
        // the table does not exist yet on this database
    }
}
// the run with kept answers: its data version (never a real copy's), the address its copy recorded,
// its warm-up key, the answers it kept
try {
    $n += Db::exec("DELETE FROM app_settings WHERE (k = 'data_version' AND v LIKE 'selftest-%')
                       OR (k = 'copy_url' AND v = 'https://finsent-selftest.onrender.com')");
    if (Db::one("SELECT v FROM app_settings WHERE k = 'data_version'") === null) {      // no real copy keeps answers in this database
        $n += Db::exec("DELETE FROM app_settings WHERE k = 'warm_key'");
    }
    $n += Db::exec("DELETE FROM api_cache WHERE stamp LIKE 'selftest-%'");
} catch (\PDOException) {
    // the tables do not exist yet on this database
}
// the job door's checks: the tokens the test planted (made for "selftest…", or over before they were written)
try {
    $n += Db::exec("DELETE FROM app_settings WHERE k = 'job_token' AND (v LIKE '%\"purpose\":\"selftest%'
                       OR CAST(JSON_UNQUOTE(JSON_EXTRACT(v, '$.until')) AS SIGNED) < UNIX_TIMESTAMP())");
} catch (\PDOException) {
    // no settings table yet, or a row that is not a token
}
echo $n, "\n";
