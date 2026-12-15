// Who is signed in, as the header and the profile show it (backend/public/assets/share.js and profil.js): the avatar's
// letters in Turkish capitals, the short name, when the strip asking a guest for a password shows (and when it cannot be
// put off), how a session's end and its way in are worded, and how long ago something happened.
// Both browser files are IIFEs: each pure part is cut out between its two marker lines. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const cut = (file, marker, names) => {
  const src = fs.readFileSync(path.join(__dirname, '../../public/assets', file), 'utf8');
  const from = src.indexOf(`// ---- pure: ${marker}`), to = src.indexOf('// ---- end pure ----', from);
  assert.ok(from > 0 && to > from, `the pure part is marked in ${file}`);
  return new Function(`${src.slice(from, to)}; return { ${names} };`)();
};
const S = cut('share.js', 'header and banner helpers', 'initials, shortName, nagState, dayMonth');
const P = cut('profil.js', 'profile helpers', 'sessionLine, when, viaLabel, sinceText, onDay, numAt');

test('the avatar shows the first and last initials in Turkish capitals', () => {
  assert.equal(S.initials('ali emre arar'), 'AA');
  assert.equal(S.initials('Ayşe Yılmaz', 'a@x.com'), 'AY');
  assert.equal(S.initials('ılgaz', ''), 'I');
  assert.equal(S.initials('işıl', ''), 'İ');
  assert.equal(S.initials('  çağrı   öz ', ''), 'ÇÖ');
  assert.equal(S.initials('', 'zeynep@x.com'), 'Z');
  assert.equal(S.initials(null, 'ismail@x.com'), 'İ');
  assert.equal(S.initials('', ''), '');
});

test('the header shows the first name, cut at 14 characters', () => {
  assert.equal(S.shortName('Ayşe Yılmaz'), 'Ayşe');
  assert.equal(S.shortName('Muhammedmustafaemre Kaya'), 'Muhammedmusta…');
  assert.equal([...S.shortName('Muhammedmustafaemre')].length, 14);
  assert.equal(S.shortName('Şükrüşükrüşükrü'), 'Şükrüşükrüşük…');
  assert.equal(S.shortName('', 'zeynep.kaya@x.com'), 'zeynep.kaya');
  assert.equal(S.shortName(null, 'z@x.com'), 'z');
});

test('the strip asks a guest without a password, can be put off for the day, and not in its last days', () => {
  const me = (o = {}) => ({ shared: true, owner: false, signin: 'approval', password: false, email: 'a@x.com',
    session: { id: 1, remember: true, via: 'onay', created_at: '2026-12-15 10:00:00', ends_at: '2027-01-14 10:00:00' }, ...o });
  assert.equal(S.nagState(me(), '2026-12-15', null), 'show');
  assert.equal(S.nagState(me(), '2026-12-15', '2026-12-14'), 'show');           // put off yesterday
  assert.equal(S.nagState(me(), '2026-12-15', '2026-12-15'), 'hide');           // put off today
  assert.equal(S.nagState(me(), '2027-01-11', null), 'sticky');                  // three days left
  assert.equal(S.nagState(me(), '2027-01-11', '2027-01-11'), 'sticky');          // and it cannot be put off
  assert.equal(S.nagState(me(), '2027-01-10', null), 'show');                    // four days left
  assert.equal(S.nagState(me({ session: { via: 'onaysiz', ends_at: '2027-01-14 10:00:00' } }), '2026-12-15', '2026-12-15'), 'vouch');
  assert.equal(S.nagState(me({ owner: true, password: null }), '2026-12-15', null), 'hide');
  assert.equal(S.nagState(me({ password: true }), '2026-12-15', null), 'hide');
  assert.equal(S.nagState(me({ password: null }), '2026-12-15', null), 'hide');   // a server that does not say
  assert.equal(S.nagState(me({ signin: 'access' }), '2026-12-15', null), 'hide');
  assert.equal(S.nagState(me({ shared: false }), '2026-12-15', null), 'hide');
  assert.equal(S.nagState(me({ session: null }), '2026-12-15', null), 'show');
  assert.equal(S.dayMonth('2027-01-14 10:00:00'), '14 Ocak');
  assert.equal(S.dayMonth('2026-09-01'), '1 Eylül');
  assert.equal(S.dayMonth(null), '');
});

test('a session says when it ends, in words', () => {
  assert.equal(P.sessionLine({ remember: true, ends_at: '2027-01-14 10:02:11' }), "30 gün hatırlanıyor · 14 Ocak'a dek");
  assert.equal(P.sessionLine({ remember: 1, ends_at: '2026-10-03 10:02:11' }), "30 gün hatırlanıyor · 3 Ekim'e dek");
  assert.equal(P.sessionLine({ remember: false, ends_at: '2026-12-15 22:00:00' }), 'Tarayıcı kapanınca ya da 12 saatte biter');
  assert.equal(P.sessionLine({ remember: null, ends_at: '2027-01-17 09:00:00' }), "En geç 17 Ocak'ta biter");
  assert.equal(P.sessionLine({ remember: null, ends_at: '2026-04-17 09:00:00' }), "En geç 17 Nisan'da biter");
  assert.equal(P.sessionLine({ remember: null, ends_at: '2026-09-17 09:00:00' }), "En geç 17 Eylül'de biter");
  assert.equal(P.sessionLine({ remember: null }), 'Eski oturum');
});

test('how long ago: now, minutes, today, yesterday, a date', () => {
  const now = new Date(2026, 11, 15, 12, 0);                                      // 15 Ara 2026 12:00 on the browser's clock
  assert.equal(P.when('2026-12-15 11:59:10', now), 'şimdi');
  assert.equal(P.when('2026-12-15 12:03:00', now), 'şimdi');                      // the server's clock a little ahead
  assert.equal(P.when('2026-12-15 11:55:00', now), '5 dk önce');
  assert.equal(P.when('2026-12-15 09:12:00', now), 'bugün 09:12');
  assert.equal(P.when('2026-12-14 22:14:00', now), 'dün 22:14');
  assert.equal(P.when('2026-12-03 14:20:00', now), '3 Ara 14:20');
  assert.equal(P.when(null, now), '');
});

test('the way a session was opened is named', () => {
  assert.equal(P.viaLabel('sifre'), 'şifreyle');
  assert.equal(P.viaLabel('onay'), 'sahibin onayıyla');            // not "onayla": read first as the order "approve it"
  assert.equal(P.viaLabel('baglanti'), 'giriş bağlantısıyla');
  assert.equal(P.viaLabel('onaysiz'), 'onaysız (eski yol)');
  assert.equal(P.viaLabel(null), 'eski oturum');
  assert.equal(P.viaLabel(undefined), 'eski oturum');
});

test('a year takes the ending it is read with', () => {
  assert.deepEqual([2026, 2027, 2025, 2030, 2040, 2000, 2031, 2029].map(P.numAt), ['da', 'de', 'te', 'da', 'ta', 'de', 'de', 'da']);
  assert.equal(P.sinceText('2026-12-02 14:20:00'), "Aralık 2026'dan beri");
  assert.equal(P.sinceText('2027-03-01 09:00:00'), "Mart 2027'den beri");
  assert.equal(P.onDay('2026-12-15 10:05:00'), "15 Aralık 2026'da");
  assert.equal(P.sinceText(null), '');
});
