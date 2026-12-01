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
echo $n, "\n";
