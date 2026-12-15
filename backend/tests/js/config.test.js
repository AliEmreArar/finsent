// Settings that live in files the PHP checks cannot read (backend/tests/php/run.php runs inside a copy that holds only
// backend/src, backend/sql and part of backend/public): the Render image keeps function arguments out of logged stack
// traces (a password passed to a function that throws would otherwise reach the log), and the sign-in page gets one
// Content-Security-Policy whether index.php serves it or Apache serves the static file. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.join(__dirname, '../../..');
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8');

test('the Render image keeps arguments out of logged traces', () => {
  assert.match(read('deploy/render/php.ini'), /^zend\.exception_ignore_args\s*=\s*On\s*$/m);
});

test('the static sign-in page has a strict Content-Security-Policy', () => {
  const ht = read('backend/public/.htaccess');
  const block = /<Files "giris\.html">([\s\S]*?)<\/Files>/.exec(ht);
  assert.ok(block, '.htaccess has a <Files "giris.html"> block');
  const csp = /Header always set Content-Security-Policy "([^"]+)"/.exec(block[1]);
  assert.ok(csp, 'the block sets Content-Security-Policy');
  assert.match(csp[1], /(^|; )script-src 'self'(;|$)/);
  assert.doesNotMatch(csp[1], /script-src[^;]*'unsafe-inline'/);
  assert.match(csp[1], /frame-ancestors 'none'/);
});

test('index.php sends the same policy with the sign-in page it serves for any path', () => {
  const ht = read('backend/public/.htaccess');
  const fromHt = /<Files "giris\.html">[\s\S]*?Content-Security-Policy "([^"]+)"/.exec(ht)[1];
  const php = read('backend/public/index.php');
  // the last policy sent before the sign-in page is read out (the strategy sandbox has its own, earlier in the file)
  const page = php.indexOf("readfile(__DIR__ . '/giris.html')");
  assert.ok(page > 0, 'index.php reads out the sign-in page');
  const sent = [...php.slice(0, page).matchAll(/header\(\s*"Content-Security-Policy: ([^"]+)"\s*\)/g)].pop();
  assert.ok(sent, 'index.php sends a Content-Security-Policy header with the sign-in page');
  assert.equal(sent[1], fromHt);
  assert.ok(page - sent.index < 1500, 'the header comes just before the page');
});

test('publishing refuses a version from before the password sign-in', () => {
  // e896c56 and earlier let anybody in who typed an approved friend's address: neither script may put one back
  assert.match(read('backend/src/SignIn.php'), /public const PASSWORD_SIGNIN = \d+;/);
  const sh = read('paylasim.sh'), bat = read('paylasim.bat');
  assert.match(sh, /git grep -q "const PASSWORD_SIGNIN" "\$ref" -- backend\/src\/SignIn\.php[^\n]*\|\| fail /);
  assert.match(bat, /git grep -q "const PASSWORD_SIGNIN" "%REF%" -- backend\/src\/SignIn\.php[^\r\n]*\r?\nif errorlevel 1 \(\r?\n[^\r\n]*\r?\n[^\r\n]*\r?\n\s*goto :fail/);
  // the check comes before the release copy is touched
  assert.ok(sh.indexOf('const PASSWORD_SIGNIN') < sh.indexOf('checkout --quiet --detach "$ref"'));
  assert.ok(bat.indexOf('const PASSWORD_SIGNIN') < bat.indexOf('checkout --quiet --detach "%REF%"'));
  assert.match(read('docs/paylasim.md'), /Rollback/);
});
