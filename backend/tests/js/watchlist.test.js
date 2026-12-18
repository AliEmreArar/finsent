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

test('a dot that groups digits by three is the Turkish thousands mark, unless the price now says it is a decimal', () => {
  assert.equal(W.parseLevel('95.000'), 95000);
  assert.equal(W.parseLevel('1.330'), 1330);
  assert.equal(W.parseLevel('100.000'), 100000);
  assert.equal(W.parseLevel('1.250.000'), 1250000);
  assert.equal(W.parseLevel('310.5'), 310.5);                   // not groups of three: a decimal
  assert.equal(W.parseLevel('0.123'), 0.123);                   // a leading zero is never grouped
  assert.equal(W.parseLevel('12.3456'), 12.3456);
  assert.equal(W.parseLevel('1.330', 1330.5), 1330);
  assert.equal(W.parseLevel('45.000', 44955.39), 45000);
  assert.equal(W.parseLevel('1.500', 1.45), 1.5);               // a coin at 1,45 dollars: the decimal reading is the near one
  assert.equal(W.parseLevel('1.500', 900), 1500);
  assert.equal(W.parseLevel('1.500.000', 1.45), 1500000);       // two dots can only be grouping
});

test('the form offers exactly the kinds the server accepts (AlertController::KINDS)', () => {
  const php = fs.readFileSync(path.join(__dirname, '../../src/Controllers/AlertController.php'), 'utf8');
  const kinds = [...php.match(/KINDS = \[([^\]]+)\]/)[1].matchAll(/'([a-z_]+)'/g)].map((m) => m[1]);
  assert.deepEqual(W.KINDS.map((k) => k.kind).sort(), [...kinds].sort());
});

test('the form starts 5% away from the price now (never at it), a 5% move, or RSI 70 / 30', () => {
  assert.equal(W.defaultLevel('price_above', 331), 347.55);
  assert.equal(W.defaultLevel('price_below', 331), 314.45);
  assert.equal(W.defaultLevel('price_below', 0.000123456), 0.0001173);
  assert.equal(W.defaultLevel('price_above', 0), '');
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

test('the form refuses a price alert the price now already meets, and reads the level near that price', () => {
  assert.match(W.alertBody('THYAO', 'price_above', '331', '', 331).error, /zaten bunun üstünde/);
  assert.match(W.alertBody('THYAO', 'price_above', '300', '', 331).error, /zaten bunun üstünde/);
  assert.match(W.alertBody('THYAO', 'price_below', '331', '', 331).error, /zaten bunun altında/);
  assert.equal(W.alertBody('THYAO', 'price_above', '347,55', '', 331).body.value, 347.55);
  assert.equal(W.alertBody('BTCUSDT', 'price_above', '100.000', '', 94000).body.value, 100000);
  assert.equal(W.alertBody('XRPUSDT', 'price_above', '1.500', '', 1.45).body.value, 1.5);
  // the default the form fills in, as it writes it, is always accepted
  for (const [k, p] of [['price_above', 331], ['price_below', 331], ['price_above', 0.000123456], ['price_below', 44955.39]]) {
    assert.ok(W.alertBody('X', k, String(W.defaultLevel(k, p)).replace('.', ','), '', p).body, `${k} ${p}`);
  }
  // a percentage or an RSI is not read against the price
  assert.equal(W.alertBody('THYAO', 'change_above', '5', '', 331).body.value, 5);
  assert.equal(W.alertBody('THYAO', 'rsi_below', '30', '', 331).body.value, 30);
});

test('the form words the day\'s move plainly and does not say alerts need the app open', () => {
  const labels = W.KINDS.map((k) => k.label).join(' | ');
  assert.doesNotMatch(labels, /% şu kadar/);
  assert.doesNotMatch(src, /uygulama açıkken/);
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

test('the card rides on the page\'s request of the beat and reads the list again on each visit', () => {
  const card = src.slice(src.indexOf('function card(box)'), src.indexOf('// ---------------------------------------------------------------- the alert form'));
  assert.match(card, /Live\.latest\(m\)/);
  assert.doesNotMatch(card, /Live\.held\(/);
  assert.match(card, /load\(true\)/);
  const star = src.slice(src.indexOf('function star(btn, sym)'), src.indexOf('function mountActions('));
  assert.match(star, /btn\.disabled = true;\s*\n\s*load\(true\)\.then\(\(\) => \{ btn\.disabled = false;/);
});
