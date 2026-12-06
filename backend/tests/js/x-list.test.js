// The X cards' wording: where the list's order comes from, how old it is, why a stock was looked at.
// node --test backend/tests/js
// app.js is a browser script, so the helpers are cut out of it by their first line and the line after them,
// together with the two date helpers they use.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/app.js'), 'utf8');
function piece(first, next) {
  const from = src.indexOf(first), to = src.indexOf(next, from + 1);
  assert.ok(from > 0 && to > from, `"${first}" is where the test looks for it`);
  return src.slice(from, to);
}
const code = [piece('const MONTHS = ', '\n'), piece('const ftime = ', 'const Live = '), piece('const X_MOOD = ', 'function drawXList(')].join('\n');
const { X_MOOD, X_VOLUME, xDays, xDay, xListHint, xListNote, xSeen, xPicked, xReadWhen } = new Function(
  `${code}; return { X_MOOD, X_VOLUME, xDays, xDay, xListHint, xListNote, xSeen, xPicked, xReadWhen };`)();

const row = { rank: 1, symbol: 'KTLEV', posts: 7, volume: 'high', mood: 'mixed', reason: 'Tavan kapanışı konuşuluyor.' };
const list = (o = {}) => ({ today: '2026-12-07', as_of: '2026-12-07', slot: 'noon', source: 'x', fetched_at: '2026-12-07 12:46:10', rows: [row], ...o });

test('days are counted between calendar days, whatever the clock of the browser', () => {
  assert.equal(xDays('2026-12-04', '2026-12-06'), 2);
  assert.equal(xDays('2026-12-06 13:52:00', '2026-12-06'), 0);
  assert.equal(xDays('2026-11-30', '2026-12-01'), 1);
  assert.equal(xDay('2026-12-06'), '6 Ara');
  assert.equal(xDay('2026-01-15 09:00:00'), '15 Oca');
});

test('the corner says where the order comes from and when the look was made', () => {
  assert.equal(xListHint(list()), 'Grok X taraması · 7 Ara 12:46');
  assert.equal(xListHint(list({ source: 'pool' })), 'Kendi verimiz · 7 Ara 12:46');
  assert.equal(xListHint(list({ fetched_at: null })), 'Grok X taraması · 7 Ara');
  assert.equal(xListHint(null), 'Grok X taraması');
  assert.equal(xListHint(list({ rows: [] })), 'Grok X taraması');
});

test('a list that is not today\'s look at X says so in plain words', () => {
  assert.equal(xListNote(list()), '');
  assert.equal(xListNote(list({ source: 'pool' })), 'Bugün X taraması yapılmadı; liste işlem hacmi ve KAP haberlerine göre.');
  assert.equal(xListNote(list({ source: 'pool', as_of: '2026-12-04' })), 'X taraması yapılmadı; liste 4 Ara günü hazırlandı, işlem hacmi ve KAP haberlerine göre.');
  assert.equal(xListNote(list({ as_of: '2026-12-06' })), 'Bu liste dünkü taramadan (6 Ara); bugün henüz tarama yapılmadı.');
  assert.equal(xListNote(list({ as_of: '2026-12-04' })), 'Bu liste 3 gün önceki taramadan (4 Ara); o günden beri yeni tarama yapılmadı.');
  assert.equal(xListNote(null), '');
  assert.equal(xListNote(list({ rows: [] })), '');
});

test('what Grok saw of a stock is an impression, written as one', () => {
  assert.equal(xSeen(row), '≈7 gönderi · çok konuşuluyor');
  assert.equal(xSeen({ posts: 1, volume: 'low' }), '≈1 gönderi · az konuşuluyor');
  assert.equal(xSeen({ posts: null, volume: null }), '');                 // a row of our own order: nobody looked at X
  assert.equal(xSeen({ posts: 0, volume: 'medium' }), 'konuşuluyor');
  assert.deepEqual(Object.keys(X_MOOD), ['bullish', 'bearish', 'mixed', 'neutral']);
  assert.deepEqual(Object.keys(X_VOLUME), ['high', 'medium', 'low']);
  // house colours only: green, red, gold, or none
  assert.deepEqual(Object.values(X_MOOD).map((m) => m[1]), ['pos', 'neg', 'acc', '']);
});

test('the stock page says why the stock was looked at', () => {
  const tr = { as_of: '2026-12-07', rank: 3, source: 'x' };
  assert.equal(xPicked(tr, '2026-12-07'), "Bugün X'te en çok konuşulan 3. hisse");
  assert.equal(xPicked(tr, '2026-12-08'), "Dün X'te en çok konuşulan 3. hisse");
  assert.equal(xPicked({ ...tr, as_of: '2026-12-04' }, '2026-12-07'), "4 Ara günü X'te en çok konuşulan 3. hisse");
  assert.equal(xPicked({ ...tr, source: 'pool' }, '2026-12-07'), 'Bugün öne çıkanlar listesinde 3. sırada (işlem hacmi ve KAP haberlerine göre; X taranmadı)');
  assert.equal(xPicked(null, '2026-12-07'), '');
  assert.equal(xPicked({ as_of: '2026-12-07', rank: 0, source: 'x' }, '2026-12-07'), '');
});

test('a read says when it was made, and how old it is from the second day on', () => {
  assert.equal(xReadWhen({ as_of: '2026-12-07', created_at: '2026-12-07 19:21:40' }, '2026-12-07'), 'Son okuma: 7 Ara 19:21');
  assert.equal(xReadWhen({ as_of: '2026-12-07', created_at: null }, '2026-12-07'), 'Son okuma: 7 Ara');
  assert.equal(xReadWhen({ as_of: '2026-12-04', created_at: '2026-12-06 02:54:51' }, '2026-12-07'), 'Son okuma: 4 Ara · 3 gün önce');      // dated by its day, not by when the row was written
  assert.equal(xReadWhen({ as_of: '2026-12-06', created_at: '2026-12-06 20:00:00' }, '2026-12-07'), 'Son okuma: 6 Ara 20:00');
});
