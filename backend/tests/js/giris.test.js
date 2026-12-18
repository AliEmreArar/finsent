// The sign-in page (backend/public/giris.html + assets/giris.js): the address as the server keeps it, the password rules
// the page tells at once, which tab opens, where the app opens afterwards (never anything but a plain route), the text of
// a failed request; and the page itself: no inline script (its Content-Security-Policy allows scripts from this site
// only), requests to the sign-in doors only, and the autocomplete values password managers go by.
// giris.js is a browser IIFE: its pure part is cut out between its two marker lines. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const js = fs.readFileSync(path.join(__dirname, '../../public/assets/giris.js'), 'utf8');
const html = fs.readFileSync(path.join(__dirname, '../../public/giris.html'), 'utf8');
const from = js.indexOf('// ---- pure: sign-in page helpers'), to = js.indexOf('// ---- end pure ----');
assert.ok(from > 0 && to > from, 'the pure part is marked in giris.js');
const G = new Function(`${js.slice(from, to)}; return { normEmail, emailProblem, pwHint, defaultTab, nextUrl, errorFor };`)();

test('an address is kept as the server keeps it', () => {
  assert.equal(G.normEmail(' İsmail@Gmail.COM '), 'ismail@gmail.com');
  assert.equal(G.normEmail('ay​se@x.com'), 'ayse@x.com');                 // a zero-width space pasted from a message
  assert.equal(G.normEmail('ay se@x.com﻿'), 'ayse@x.com');
  assert.equal(G.normEmail('ılgaz@X.com'), 'ilgaz@x.com');                     // a Turkish keyboard's dotless i
  assert.equal(G.normEmail(null), '');
});

test('an address that is clearly incomplete is caught before anything is sent', () => {
  assert.equal(G.emailProblem(''), 'E-posta adresini yaz.');
  assert.equal(G.emailProblem('ayse'), 'E-posta adresi eksik görünüyor (ör. ad@ornek.com).');
  assert.equal(G.emailProblem('ayse@gmail'), 'E-posta adresi eksik görünüyor (ör. ad@ornek.com).');
  assert.equal(G.emailProblem('ayse@gmail.com'), '');
  assert.equal(G.emailProblem('a.b@mail.sub.com.tr'), '');
});

test('the page tells at once a password that is too short or is the address', () => {
  assert.equal(G.pwHint('1234567', 'a@x.com'), 'Şifre en az 8 karakter olmalı.');
  assert.equal(G.pwHint('çğıöşüÇĞ', 'a@x.com'), '');                         // 8 letters, 16 bytes: long enough
  assert.equal(G.pwHint('ayse.yilmaz', 'ayse.yilmaz@x.com'), 'Şifre e-posta adresinle aynı olamaz.');
  assert.equal(G.pwHint('AYŞE.YILMAZ@X.COM', 'ayse.yilmaz@x.com'), 'Şifre e-posta adresinle aynı olamaz.');
  assert.equal(G.pwHint('mavi kedi bahçede', 'ayse@x.com'), '');
  assert.equal(G.pwHint('', 'a@x.com'), 'Şifre en az 8 karakter olmalı.');
});

test('the invite link opens on sign-up, any other visit on sign-in', () => {
  assert.equal(G.defaultTab('?davet=AB12'), 'kayit');
  assert.equal(G.defaultTab('?x=1&davet=AB12'), 'kayit');
  assert.equal(G.defaultTab(''), 'giris');
  assert.equal(G.defaultTab('?redavet=AB12'), 'giris');
});

test('after signing in the app opens on the page asked for, and nothing else', () => {
  assert.equal(G.nextUrl('#/hisse/THYAO'), '/#/hisse/THYAO');
  assert.equal(G.nextUrl('#/profil/sifre'), '/#/profil/sifre');
  assert.equal(G.nextUrl('#/hisse/%C4%B0SCTR'), '/#/hisse/%C4%B0SCTR');
  assert.equal(G.nextUrl('#/tarayici?max_pe=10&rsi_below=30.5'), '/#/tarayici?max_pe=10&rsi_below=30.5');   // the screener's filters
  assert.equal(G.nextUrl('#/tarayici?a=<b>'), '/');
  assert.equal(G.nextUrl('#x'), '/');
  assert.equal(G.nextUrl('#/a"><script>'), '/');
  assert.equal(G.nextUrl('#//evil.example'), '/#//evil.example');            // still on this site: "/#//…" is a hash
  assert.equal(G.nextUrl(''), '/');
  assert.equal(G.nextUrl(undefined), '/');
});

test('a failed request says what to do', () => {
  const m = 'E-posta ya da şifre hatalı.';
  assert.deepEqual(G.errorFor('giris', 401, m), { text: m, hint: "Henüz şifre belirlemediysen ya da şifreni unuttuysan 'Davetle kayıt ol' sekmesini kullan." });
  assert.equal(G.errorFor('kayit', 0).text, 'Sunucuya ulaşılamadı. İnternet bağlantını kontrol edip yeniden dene.');
  assert.equal(G.errorFor('giris', 502, '<html>').text, 'Bir sorun oldu. Biraz sonra yeniden dene.');
  assert.deepEqual(G.errorFor('kayit', 403, 'Davet kodu geçersiz.'), { text: 'Davet kodu geçersiz.', hint: '' });
  assert.equal(G.errorFor('giris', 429, 'Bekle.').hint, '');
});

test('the page has no inline script and loads its own from this site', () => {
  const scripts = html.match(/<script\b[^>]*>/gi) || [];
  assert.ok(scripts.length >= 2);
  for (const s of scripts) assert.match(s, /\ssrc="\/assets\/[a-z-]+\.js"/, s);
  assert.ok(html.includes('<script src="/assets/giris.js" defer></script>'));
  assert.doesNotMatch(html, /\son[a-z]+=/i, 'no inline event handlers');
  assert.doesNotMatch(html, /javascript:/i);
});

test('the script asks the sign-in doors only', () => {
  const calls = js.match(/fetch\(\s*[`'"][^`'"]*/g) || [];
  assert.ok(calls.length >= 1);
  for (const c of calls) assert.match(c, /fetch\(\s*[`'"]\/api\/giris\//, c);
});

test('password managers can tell the fields apart', () => {
  const inputs = html.match(/<input\b[^>]*>/g) || [];
  const byId = (id) => inputs.find((i) => i.includes(`id="${id}"`)) || '';
  for (const id of ['g-email', 'k-email']) {
    assert.match(byId(id), /type="email"/);
    assert.match(byId(id), /autocomplete="username"/);
    assert.match(byId(id), /inputmode="email"/);
    assert.match(byId(id), /autocapitalize="none"/);
  }
  assert.match(byId('g-pw'), /autocomplete="current-password"/);
  assert.match(byId('k-pw'), /autocomplete="new-password"/);
  assert.match(byId('k-invite'), /autocapitalize="none"/);
  assert.equal((html.match(/type="password"/g) || []).length, 2, 'one password field per form, no "repeat password"');
  assert.match(byId('g-remember'), /type="checkbox"/);
  assert.doesNotMatch(byId('g-remember'), /checked/, '"Beni hatırla" starts unticked');
  assert.doesNotMatch(byId('k-remember'), /checked/);
});

test('the copy the self-test and the friends look for is on the page', () => {
  for (const t of ['Giriş yap', 'Davetle kayıt ol', 'Beni hatırla', 'Şifremi unuttum', 'Sahip girişi', 'İsteğin uygulamanın sahibine iletildi', 'role="tablist"']) {
    assert.ok(html.includes(t), t);
  }
});

test('the forms are posted, and cannot be sent before the script has taken them over', () => {
  // without method="post" a form the script has not taken over (slow or failed load, an old browser that cannot parse
  // giris.js) is sent as a GET: the password lands in the address bar, the history and the server's access log
  const forms = html.match(/<form\b[^>]*>/g) || [];
  assert.equal(forms.length, 3);
  for (const f of forms) assert.match(f, /\smethod="post"/, f);
  const submits = html.match(/<button\b[^>]*type="submit"[^>]*>/g) || [];
  assert.equal(submits.length, 3);
  for (const b of submits) assert.match(b, /\sdisabled(\s|>)/, b);
  const start = js.indexOf('// ---------------------------------------------------------------- start');
  assert.ok(start > js.lastIndexOf("addEventListener('submit'"), 'the buttons are enabled after every submit handler is in place');
  for (const id of ['g-send', 'k-send', 's-send']) assert.ok(js.slice(start).includes(`'${id}'`), id);
  assert.match(js.slice(start), /\.disabled = false/);
});

test('a refused request still leads to the sign-in tab', () => {
  const denied = /<section id="denied"[\s\S]*?<\/section>/.exec(html);
  assert.ok(denied);
  assert.match(denied[0], /data-tab="giris"/);
});
