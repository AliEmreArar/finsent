<?php

declare(strict_types=1);

namespace FinSent\Controllers;

use FinSent\Auth;
use FinSent\Db;
use FinSent\Http;
use FinSent\HttpError;
use FinSent\SignIn;
use FinSent\Usage;

/**
 * The visitor's own profile (#/profil): their name, their password and their open sessions. Everything here is the
 * signed-in visitor's own; nothing is ever kept for another visitor (the routes are get/post, never shared).
 */
final class ProfileController
{
    /** GET /api/me/profile @return array<string,mixed> */
    public static function show(): array
    {
        $mode = Auth::mode();
        if ($mode === 'none') {
            return ['signin' => 'none', 'email' => null, 'name' => SignIn::ownerName(), 'kind' => 'owner'];
        }
        $email = Auth::email();
        $owner = Auth::isOwner();
        $session = Auth::session();
        $p = null;
        if (!$owner && $mode === 'approval') {
            SignIn::ensureTables();
            $p = Db::one('SELECT name, created_at, decided_at, pass_set_at, (pass_hash IS NOT NULL) AS has_password FROM access_people WHERE email = ?', [$email]);
        }
        $has = !$owner && !empty($p['has_password']);
        if (!$owner && !$has && $session !== null) {
            $session['via'] = SignIn::currentVia((int) $session['id'], $session['via']);    // a session without a mark is looked at again
        }
        $whyNot = match (true) {
            $owner => SignIn::OWNER_NO_PASSWORD,
            $mode !== 'approval' => 'Bu kopyada şifre yok.',
            !$has && ($session['via'] ?? null) === 'onaysiz' => SignIn::VOUCH_FIRST,
            default => null,
        };
        return [
            'signin' => $mode,
            'email' => $email,
            'name' => $owner ? SignIn::ownerName() : ($p['name'] ?? null),
            'kind' => $owner ? 'owner' : 'guest',
            'since' => $owner ? null : ($p['decided_at'] ?? $p['created_at'] ?? null),
            'invite' => !$owner && $mode === 'approval' ? SignIn::inviteCode() : null,
            'password' => ['set' => $has, 'set_at' => $has ? $p['pass_set_at'] : null, 'can_set' => $whyNot === null, 'why_not' => $whyNot],
            'session' => $session,
            'sessions' => $session !== null ? SignIn::sessions($email, (int) $session['id']) : [],
            'llm' => Usage::status(),
        ];
    }

    /** POST /api/me/name {name} @return array<string,mixed> */
    public static function name(): array
    {
        if (!Auth::isOwner() && Auth::mode() !== 'approval') {
            // a guest's name lives on their person row, which only the approval sign-in keeps (not Cloudflare Access)
            throw new HttpError(403, 'Bu kopyada adını değiştiremezsin.');
        }
        $b = Http::body();
        return ['name' => SignIn::setName(Auth::email(), Auth::isOwner(), AccessController::text($b['name'] ?? ''))];
    }

    /** POST /api/me/password {current, password, end_others} @return array<string,mixed> */
    public static function password(): array
    {
        $b = Http::body();
        $s = Auth::session();
        $me = ['email' => Auth::email(), 'owner' => Auth::isOwner(), 'session' => (int) ($s['id'] ?? 0), 'via' => $s['via'] ?? null];
        $r = SignIn::setPassword($me, array_key_exists('current', $b) ? AccessController::text($b['current']) : null,
            AccessController::text($b['password'] ?? ''), AccessController::flag($b['end_others'] ?? false),
            $_COOKIE[SignIn::KNOWN_COOKIE] ?? null, AccessController::client());
        if ($r['known'] !== null) {
            AccessController::cookie(SignIn::KNOWN_COOKIE, $r['known'], time() + SignIn::KNOWN_DAYS * 86400);
        }
        return ['ok' => true, 'ended' => $r['ended']];
    }

    /** POST /api/me/sessions/{id}/end: one of the visitor's own sessions; this one signs the browser out. @return array<string,mixed> */
    public static function endSession(string $id): array
    {
        $s = Auth::session();
        $n = ctype_digit($id) ? (int) $id : 0;
        if ($s === null || $n <= 0 || !SignIn::endSession(Auth::email(), $n, ['session' => (int) $s['id'], 'via' => $s['via']])) {
            throw new HttpError(404, 'Oturum bulunamadı.');
        }
        $self = $n === (int) $s['id'];
        if ($self) {
            AccessController::cookie(SignIn::SESSION_COOKIE, '', time() - 3600);
        }
        return ['ok' => true, 'signed_out' => $self];
    }

    /** POST /api/me/sessions/end-others: every other live session of the visitor. @return array<string,mixed> */
    public static function endOthers(): array
    {
        $s = Auth::session();
        if ($s === null) {
            return ['ended' => 0];
        }
        return ['ended' => SignIn::endOthers(Auth::email(), ['session' => (int) $s['id'], 'via' => $s['via']])];
    }
}
