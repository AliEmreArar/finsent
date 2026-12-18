<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\SignIn;
use FinSent\Usage;

/** The visitor's own view of the session, and the owner's view of who the app is shared with. */
final class AccountController
{
    /**
     * GET /api/me: who the page is talking to, what they may do, and which version of the app is
     * being served (the page compares it with the one it loaded and offers a reload when a new
     * one was published). @return array<string,mixed>
     */
    public static function me(): array
    {
        $email = Auth::email();
        $shared = Auth::required() || $email !== '';      // a signed-in visitor (or, in development, FINSENT_ACT_AS)
        if (Auth::required()) {
            Usage::seen($email);
        }
        return [
            'email' => $email !== '' ? $email : null,
            'owner' => Auth::isOwner(),
            'shared' => $shared,
            'signin' => Auth::mode(),                                                     // none | approval | access
            'logout' => Auth::mode() === 'access' ? '/cdn-cgi/access/logout' : null,      // approval: POST /api/giris/cik
            'access' => Auth::isOwner() ? ['pending' => SignIn::pendingCount()] : null,   // people waiting to be let in
            'version' => \FinSent\Cache::build(),                                         // the deploy's commit, or the files' newest change (looked up once a minute)
            'llm' => Usage::status(),
            'feedback' => FeedbackController::counts(),
            // the owner's (or, at home, the copy's) display name from the settings; a guest's from their person row
            'name' => Auth::isOwner() ? SignIn::ownerName() : Auth::name(),
            'password' => Auth::mode() === 'approval' && !Auth::isOwner() ? Auth::hasPassword() : null,    // false: the banner asks for one
            'session' => Auth::session(),                                                 // {id, remember, via, created_at, ends_at}; null at home
        ];
    }

    /** The newest change among the files being served: a new value means a new version went live. */
    public static function version(): string
    {
        $root = dirname(__DIR__, 2);
        $latest = 0;
        foreach ([$root . '/public', $root . '/src'] as $dir) {
            if (!is_dir($dir)) {
                continue;
            }
            $files = new \RecursiveIteratorIterator(new \RecursiveDirectoryIterator($dir, \FilesystemIterator::SKIP_DOTS));
            foreach ($files as $f) {
                $latest = max($latest, (int) $f->getMTime());
            }
        }
        return (string) $latest;
    }

    /**
     * GET /api/users (owner): everyone who signed in to the shared copy, when, and what they use.
     * @return array<string,mixed>
     */
    public static function users(): array
    {
        Auth::requireOwner();
        Usage::ensureTables();
        FeedbackController::ensureTable();
        PaperController::ensureTables();
        StrategyController::ensureTable();
        $day = Usage::today();
        $by = function (string $sql, array $params = []): array {
            $out = [];
            foreach (Db::all($sql, $params) as $r) {
                $out[(string) $r['owner']] = (int) $r['n'];
            }
            return $out;
        };
        $today = $by('SELECT owner, SUM(calls) AS n FROM llm_usage WHERE day = ? GROUP BY owner', [$day]);
        $week = $by('SELECT owner, SUM(calls) AS n FROM llm_usage WHERE day > DATE_SUB(?, INTERVAL 7 DAY) GROUP BY owner', [$day]);
        $portfolios = $by('SELECT owner, COUNT(*) AS n FROM paper_accounts GROUP BY owner');
        $strategies = $by('SELECT owner, COUNT(*) AS n FROM strategies GROUP BY owner');
        $messages = $by('SELECT owner, COUNT(*) AS n FROM feedback GROUP BY owner');
        $owners = Auth::ownerEmails();
        $users = [];
        foreach (Db::all('SELECT email, first_seen, last_seen FROM app_users ORDER BY last_seen DESC LIMIT 300') as $u) {
            $mine = in_array($u['email'], $owners, true);
            $key = $mine ? '' : $u['email'];            // the owner's addresses share the owner's data
            $users[] = ['email' => $u['email'], 'is_owner' => $mine, 'first_seen' => $u['first_seen'], 'last_seen' => $u['last_seen'],
                        'llm_today' => $today[$key] ?? 0, 'llm_week' => $week[$key] ?? 0, 'portfolios' => $portfolios[$key] ?? 0,
                        'strategies' => $strategies[$key] ?? 0, 'messages' => $messages[$key] ?? 0];
        }
        $guestsToday = 0;
        foreach ($today as $owner => $n) {
            $guestsToday += $owner !== '' ? $n : 0;
        }
        return ['users' => $users, 'limits' => Usage::limits(), 'guests_today' => $guestsToday, 'owner_today' => $today[''] ?? 0, 'day' => $day];
    }
}
