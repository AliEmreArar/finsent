<?php

declare(strict_types=1);

namespace FinSent;

use GuzzleHttp\Client;

/**
 * Mail to the owner: "someone asks to be let in", "your sign-in link".
 *
 * Sent through Resend's HTTPS API (RESEND_API_KEY). HTTPS, not SMTP, because free hosts close the
 * SMTP ports; Resend, because without a domain of your own it still delivers to the address the
 * account was opened with, which is exactly the one recipient this app has. A leaked key can do
 * no more than send mail to that address.
 *
 * Nothing here is essential: when no key is set, or a message cannot be sent, the request waits in
 * the app, where the owner approves it from the Sistem page.
 */
final class Mailer
{
    public static function configured(): bool
    {
        return Config::get('RESEND_API_KEY') !== null || self::sink() !== null;
    }

    /** Self-test only: write messages to this folder instead of sending them. */
    private static function sink(): ?string
    {
        return Config::get('FINSENT_SELFTEST') === '1' ? Config::get('FINSENT_MAIL_SINK') : null;
    }

    /**
     * @return string|null null when the message was handed over, otherwise why not (for the owner's eyes)
     */
    public static function send(string $to, string $subject, string $html, string $text): ?string
    {
        if (filter_var($to, FILTER_VALIDATE_EMAIL) === false) {
            return 'alıcı adresi geçersiz';
        }
        $subject = trim(preg_replace('/[\r\n]+/', ' ', $subject) ?? '');
        $sink = self::sink();
        if ($sink !== null) {
            @mkdir($sink, 0700, true);
            $ok = @file_put_contents($sink . '/' . sprintf('%.6F', microtime(true)) . '-' . bin2hex(random_bytes(3)) . '.json',
                json_encode(['to' => $to, 'subject' => $subject, 'html' => $html, 'text' => $text], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
            return $ok === false ? 'posta klasörüne yazılamadı' : null;
        }
        $key = Config::get('RESEND_API_KEY');
        if ($key === null) {
            return 'e-posta ayarlı değil (RESEND_API_KEY)';
        }
        try {
            $res = (new Client(['timeout' => 12, 'connect_timeout' => 5, 'http_errors' => false]))->post(
                rtrim((string) Config::get('RESEND_API_URL', 'https://api.resend.com'), '/') . '/emails',
                ['headers' => ['Authorization' => 'Bearer ' . $key, 'User-Agent' => 'finsent/1.0'],     // Resend refuses requests without a User-Agent
                 'json' => ['from' => (string) Config::get('FINSENT_MAIL_FROM', 'FinSent <onboarding@resend.dev>'),
                            'to' => [$to], 'subject' => $subject, 'html' => $html, 'text' => $text]]
            );
            if ($res->getStatusCode() >= 200 && $res->getStatusCode() < 300) {
                return null;
            }
            $body = json_decode((string) $res->getBody(), true);
            $why = is_array($body) && is_string($body['message'] ?? null) ? $body['message'] : 'HTTP ' . $res->getStatusCode();
            error_log('[finsent] mail not sent: ' . $why);
            return mb_substr($why, 0, 300);
        } catch (\Throwable $e) {
            error_log('[finsent] mail not sent: ' . $e->getMessage());
            return 'e-posta servisine ulaşılamadı';
        }
    }

    /** A plain message in the app's colours: a line or two, the facts, one button. */
    public static function layout(string $title, string $lead, array $facts, string $button, string $url, string $foot): string
    {
        $e = fn(string $s): string => htmlspecialchars($s, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
        $rows = '';
        foreach ($facts as $label => $value) {
            $rows .= '<tr><td style="padding:4px 14px 4px 0;color:#8a8a84;white-space:nowrap;vertical-align:top">' . $e((string) $label)
                . '</td><td style="padding:4px 0;color:#f4f4f2">' . $e((string) $value) . '</td></tr>';
        }
        return '<div style="background:#0a0a0b;padding:28px 16px;font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#f4f4f2">'
            . '<div style="max-width:480px;margin:0 auto;background:#121214;border:1px solid #232326;border-radius:14px;padding:24px">'
            . '<div style="font-weight:700;font-size:16px;margin-bottom:14px">FinSent</div>'
            . '<div style="font-size:18px;font-weight:650;margin-bottom:8px">' . $e($title) . '</div>'
            . '<div style="color:#a3a29d;margin-bottom:14px">' . $e($lead) . '</div>'
            . ($rows !== '' ? '<table style="border-collapse:collapse;font-size:14px;margin-bottom:18px">' . $rows . '</table>' : '')
            . '<a href="' . $e($url) . '" style="display:inline-block;background:#bf8a2e;color:#140e03;font-weight:600;text-decoration:none;padding:10px 18px;border-radius:10px">'
            . $e($button) . '</a>'
            . '<div style="color:#6e6d68;font-size:12px;margin-top:18px">' . $e($foot) . '</div></div></div>';
    }
}
