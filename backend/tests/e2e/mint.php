<?php

// Fixture of share_selftest.py, run INSIDE the throwaway self-test container.
//
// Makes a signing key of its own, plants its certificate where FinSent\Auth keeps Cloudflare's
// certificates (dated in the future, so the container never asks Cloudflare for anything), and
// prints sign-in tokens for the test's visitors plus the ones that must be refused.
// The key never leaves this container; a real shared copy holds Cloudflare's certificates and
// refuses every token made here.

declare(strict_types=1);

$team = getenv('FINSENT_ACCESS_TEAM') ?: '';
$aud = getenv('FINSENT_ACCESS_AUD') ?: '';
if (getenv('FINSENT_SELFTEST') !== '1' || !str_contains($team, 'selftest')) {
    fwrite(STDERR, "refusing: this is not the self-test container\n");
    exit(2);
}
$issuer = "https://$team.cloudflareaccess.com";

function keyAndCert(string $cn): array
{
    $key = openssl_pkey_new(['private_key_bits' => 2048, 'private_key_type' => OPENSSL_KEYTYPE_RSA]);
    $csr = openssl_csr_new(['commonName' => $cn], $key, ['digest_alg' => 'sha256']);
    $x509 = openssl_csr_sign($csr, null, $key, 2, ['digest_alg' => 'sha256']);
    openssl_x509_export($x509, $pem);
    return [$key, $pem];
}
function b64(string $raw): string
{
    return rtrim(strtr(base64_encode($raw), '+/', '-_'), '=');
}
function token(array $claims, $key, string $kid, string $alg = 'RS256'): string
{
    $head = b64(json_encode(['alg' => $alg, 'kid' => $kid, 'typ' => 'JWT']));
    $body = b64(json_encode($claims));
    $sig = '';
    if ($alg === 'RS256') {
        openssl_sign("$head.$body", $sig, $key, OPENSSL_ALGO_SHA256);
    }
    return "$head.$body." . b64($sig);
}

[$key, $cert] = keyAndCert('finsent-selftest');
[$otherKey] = keyAndCert('someone-else');
$kid = 'selftest-key';
file_put_contents(sys_get_temp_dir() . '/finsent-access-' . md5($issuer) . '.json',
    json_encode(['fetched_at' => time() + 86400 * 3650, 'certs' => [$kid => $cert]]));

$now = time();
$claims = fn(string $email, array $over = []) => $over + ['aud' => [$aud], 'email' => $email, 'exp' => $now + 3600, 'iat' => $now, 'nbf' => $now,
    'iss' => $issuer, 'type' => 'app', 'sub' => md5($email)];
$good = fn(string $email) => token($claims($email), $key, $kid);
$tampered = explode('.', $good('ayse@selftest.example'));
$tampered[1] = b64(json_encode($claims('owner@selftest.example')));      // another person's name on a signature made for ayse

echo json_encode([
    'ayse' => $good('ayse@selftest.example'),
    'mehmet' => $good('Mehmet@SelfTest.example'),                         // addresses compare without regard to case
    'owner' => $good('owner@selftest.example'),
    'bad' => [
        'expired' => token($claims('ayse@selftest.example', ['exp' => $now - 3600]), $key, $kid),
        'not yet valid' => token($claims('ayse@selftest.example', ['nbf' => $now + 3600]), $key, $kid),
        'another application' => token($claims('ayse@selftest.example', ['aud' => ['0000000000000000000000000000000000000000000000000000000000000000']]), $key, $kid),
        'another team' => token($claims('ayse@selftest.example', ['iss' => 'https://somebody-else.cloudflareaccess.com']), $key, $kid),
        'signed by another key' => token($claims('ayse@selftest.example'), $otherKey, $kid),
        'no signature (alg none)' => token($claims('ayse@selftest.example'), null, $kid, 'none'),
        'payload changed after signing' => implode('.', $tampered),
        'no e-mail (a service token)' => token(array_diff_key($claims('x@selftest.example'), ['email' => 1]), $key, $kid),
        'garbage' => 'not.a.token',
    ],
]);
