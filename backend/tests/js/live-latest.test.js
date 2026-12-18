// app.js's Live: what a card that rides on the page's own requests (the watchlist card, watchlist.js) is given on the
// beat. The beat runs right after refresh starts the page's requests, so it must get the request in flight, not the
// answer of the beat before. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/app.js'), 'utf8');
const from = src.indexOf('const Live = (() => {'), to = src.indexOf('\n})();', from) + 6;
assert.ok(from > 0 && to > from, 'Live is in app.js');

// Live with a fake clock, a fake api (each call answers when the test says so) and the page's timer in hand.
function make() {
  const calls = [];
  let now = 1e6, tick = null;
  const api = (url) => new Promise((resolve) => calls.push({ url, resolve }));
  const document = { hidden: false, addEventListener() {} };
  const Date = { now: () => now };
  const setInterval = (fn) => { tick = fn; };
  const Live = new Function('api', 'document', 'Date', 'setInterval', 'console', `${src.slice(from, to)}; return Live;`)(api, document, Date, setInterval, console);
  return { Live, calls, advance: (ms) => { now += ms; }, tick: () => tick() };
}

test('latest: nothing held and nothing asked gives null (the card asks for its own symbols)', () => {
  const { Live } = make();
  assert.equal(Live.latest('crypto'), null);
});

test('latest on the beat is the page\'s request in flight, not the answer of the beat before', async () => {
  const { Live, calls, advance, tick } = make();
  Live.watch('bist', () => {});
  calls[0].resolve({ rows: [{ symbol: 'THYAO', price: 300 }] });
  await new Promise((r) => setImmediate(r));
  let seen = null;
  Live.every(() => { seen = Live.latest('bist'); });
  advance(180e3);
  tick();                                                   // refresh: the page's request starts, then the beat runs
  assert.equal(calls.length, 2);
  assert.ok(seen && typeof seen.then === 'function');
  calls[1].resolve({ rows: [{ symbol: 'THYAO', price: 305 }] });
  assert.equal((await seen).rows[0].price, 305);
  // between beats it is the answer just kept, with no new request
  const again = await Live.latest('bist');
  assert.equal(again.rows[0].price, 305);
  assert.equal(calls.length, 2);
  // an answer older than a beat is not given as the latest
  advance(181e3);
  assert.equal(Live.latest('bist'), null);
});
