// The watchlist and the alert form (backend/public/assets/watchlist.js): how a typed level is read, what the form
// starts from and sends to POST /api/alerts, and which price a watchlist row shows. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const assets = path.join(__dirname, '../../public/assets');
const src = fs.readFileSync(path.join(assets, 'watchlist.js'), 'utf8');
const from = src.indexOf('// ---- pure: watchlist and alert form helpers'), to = src.indexOf('// ---- end pure ----', from);
assert.ok(from > 0 && to > from, 'the pure part is marked in watchlist.js');
const W = new Function(`${src.slice(from, to)}; return { parseLevel, KINDS, defaultLevel, alertBody, rowPrice };`)();

test('a level is read the way people type it, Turkish or not', () => {
  assert.equal(W.parseLevel('310,5'), 310.5);
  assert.equal(W.parseLevel('310.5'), 310.5);
  assert.equal(W.parseLevel('1.330,50'), 1330.5);
  assert.equal(W.parseLevel(' 1330 '), 1330);
  assert.equal(W.parseLevel('-5'), -5);
  assert.equal(W.parseLevel('%5'), 5);
  assert.equal(W.parseLevel('$0,0001234'), 0.0001234);          // a coin's price, as the stock page prints it
  for (const bad of ['', 'abc', '3,1,2', '–', null, undefined, '1e400']) assert.equal(W.parseLevel(bad), null, String(bad));
});

test('the form offers exactly the kinds the server accepts (AlertController::KINDS)', () => {
  const php = fs.readFileSync(path.join(__dirname, '../../src/Controllers/AlertController.php'), 'utf8');
  const kinds = [...php.match(/KINDS = \[([^\]]+)\]/)[1].matchAll(/'([a-z_]+)'/g)].map((m) => m[1]);
  assert.deepEqual(W.KINDS.map((k) => k.kind).sort(), [...kinds].sort());
});

test('the form starts from the price now, a 5% move, or RSI 70 / 30', () => {
  assert.equal(W.defaultLevel('price_above', 312.456), 312.46);
  assert.equal(W.defaultLevel('price_below', 0.000123456), 0.0001235);
  assert.equal(W.defaultLevel('price_above', null), '');
  assert.equal(W.defaultLevel('change_below', 312), 5);
  assert.equal(W.defaultLevel('rsi_above', 312), 70);
  assert.equal(W.defaultLevel('rsi_below', 312), 30);
});

test('what the form sends: the symbol, the kind, a positive level and the note when there is one', () => {
  assert.deepEqual(W.alertBody('THYAO', 'price_above', '310,5', '  stop  '), { body: { symbol: 'THYAO', kind: 'price_above', value: 310.5, note: 'stop' } });
  assert.deepEqual(W.alertBody('THYAO', 'price_below', '290', ''), { body: { symbol: 'THYAO', kind: 'price_below', value: 290 } });
  assert.deepEqual(W.alertBody('GARAN', 'change_below', '-5', ''), { body: { symbol: 'GARAN', kind: 'change_below', value: 5 } });   // a fall of 5% is 5
  assert.match(W.alertBody('THYAO', 'price_above', 'çok', '').error, /sayı/);
  assert.match(W.alertBody('THYAO', 'price_above', '0', '').error, /sıfırdan büyük/);
  assert.match(W.alertBody('THYAO', 'price_below', '-3', '').error, /sıfırdan büyük/);
  assert.match(W.alertBody('THYAO', 'rsi_above', '120', '').error, /100/);
  assert.match(W.alertBody('THYAO', 'nope', '10', '').error, /tür/);
  assert.equal(W.alertBody('THYAO', 'price_above', '10', 'x'.repeat(400)).body.note.length, 250);
});

test('a watchlist row shows the live price once it is of a later day than its daily close (crypto: the same day too)', () => {
  const bist = { symbol: 'THYAO', market: 'bist', close: 300, change_1d: 0.01, as_of: '2026-12-17' };
  assert.deepEqual(W.rowPrice(bist, null), { price: 300, change: 0.01, live: false });
  assert.deepEqual(W.rowPrice(bist, { price: 305, change_pct: 1.5, bar_time: '2026-12-17 18:05:00' }), { price: 300, change: 0.01, live: false });
  assert.deepEqual(W.rowPrice(bist, { price: 305, change_pct: 1.5, bar_time: '2026-12-18 11:00:00' }), { price: 305, change: 0.015, live: true });
  const btc = { symbol: 'BTCUSDT', market: 'crypto', close: 90000, change_1d: -0.02, as_of: '2026-12-18' };
  assert.deepEqual(W.rowPrice(btc, { price: 91000, change_pct: null, bar_time: '2026-12-18 11:00:00' }), { price: 91000, change: null, live: true });
  const fresh = { symbol: 'NEW', market: 'bist', close: null, change_1d: null, as_of: null };
  assert.equal(W.rowPrice(fresh, { price: 12, change_pct: 0, bar_time: '2026-12-18 11:00:00' }).live, true);
});
