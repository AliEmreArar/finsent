// The Binance page's pure pieces (backend/public/assets/binance.js): what the bots hold of each coin (left out of a
// sale by hand), when a refresh may draw in place, how often it asks, and the words for bars Grok was not asked about.
// node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/binance.js'), 'utf8');
const from = src.indexOf('// ---- pure: binance helpers'), to = src.indexOf('// ---- end pure ----', from);
assert.ok(from > 0 && to > from, 'the pure part is marked in binance.js');
const B = new Function(`${src.slice(from, to)}; return { botQty, refreshKind, refreshEvery, gateText };`)();

test("the bots' coins are added up per asset; a deleted bot and an empty position count nothing", () => {
  const bots = [
    { status: 'active', positions: [{ symbol: 'BTCUSDT', qty: 0.01 }, { symbol: 'ETHUSDT', qty: 0 }] },
    { status: 'paused', positions: [{ symbol: 'BTCUSDT', qty: 0.005 }, { symbol: '1000PEPEUSDT', qty: 50 }] },
    { status: 'deleted', positions: [{ symbol: 'BTCUSDT', qty: 9 }] },
  ];
  const q = B.botQty(bots);
  assert.deepEqual(Object.keys(q).sort(), ['1000PEPE', 'BTC']);
  assert.ok(Math.abs(q.BTC - 0.015) < 1e-12);
  assert.deepEqual(B.botQty(null), {});
});

test('a refresh draws in place unless the key, the set of bots or what the visitor may do changed', () => {
  const o = (over = {}) => ({ vault: true, keys: [{ id: 1, network: 'testnet', hint: 'ab…cd' }], live: { allowed: true },
    bots: [{ id: 2, network: 'testnet' }, { id: 9, network: 'live' }], ...over });
  assert.equal(B.refreshKind(o(), o(), 'testnet'), 'part');
  assert.equal(B.refreshKind(null, o(), 'testnet'), 'full');
  assert.equal(B.refreshKind(o(), o({ bots: [{ id: 2, network: 'testnet' }, { id: 3, network: 'testnet' }] }), 'testnet'), 'full');
  assert.equal(B.refreshKind(o(), o({ bots: [{ id: 2, network: 'testnet' }] }), 'testnet'), 'part');      // a bot of the other network
  assert.equal(B.refreshKind(o(), o({ keys: [] }), 'testnet'), 'full');
  assert.equal(B.refreshKind(o(), o({ live: { allowed: false } }), 'live'), 'full');
  assert.equal(B.refreshKind(o(), o({ live: undefined }), 'testnet'), 'part');                            // an older server
});

test('it asks every 30 s while a live or Grok bot runs, else every minute', () => {
  assert.equal(B.refreshEvery([{ status: 'active', mode: 'ai' }]), 30e3);
  assert.equal(B.refreshEvery([{ status: 'paused', mode: 'live' }, { status: 'active', mode: 'daily' }]), 60e3);
  assert.equal(B.refreshEvery([]), 60e3);
});

test('a run of gated bars says Grok was not asked, with the count when there are several', () => {
  assert.match(B.gateText(1), /^Grok'a sorulmadı: /);
  assert.match(B.gateText(4), /^Grok'a sorulmadı \(4 mum\): .*nakitte kalındı\.$/);
});
