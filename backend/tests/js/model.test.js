// The model basket page (backend/public/assets/model.js): the record of the basket after it was published, which
// stands beside the backtest. The browser file is an IIFE: liveRecord() is cut out of it by its first and last lines,
// with app.js's pct, num, fdate and dirCls given here. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/model.js'), 'utf8');
const from = src.indexOf('  function liveRecord('), to = src.indexOf('\n  }\n', from) + 4;
assert.ok(from > 0 && to > from, 'liveRecord is where the test looks for it');
const nf = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (v, d = 2, sign = true) => (v === null || v === undefined ? '–' : `${sign && v > 0 ? '+' : ''}${nf(d).format(v * 100)}%`);
const liveRecord = new Function('pct', 'num', 'fdate', 'dirCls', `${src.slice(from, to)}; return liveRecord;`)(
  pct, (v, d = 2) => nf(d).format(v), (s) => String(s), (v) => (v > 0 ? 'up' : v < 0 ? 'down' : 'flat'));
const text = (h) => h.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();

test('the basket in force is shown against the universe and BIST 100 over the same sessions', () => {
  const span = { from: '2026-11-27', sessions: 14, basket: -0.0698, universe: -0.0515, index: -0.0078 };
  const h = text(liveRecord({ since: '2026-11-27', current: span, chained: { ...span, periods: 1 } }));
  assert.match(h, /Bu sepet -7,0% 2026-11-27 kapanışından beri · 14 işlem günü/);
  assert.match(h, /Evren \(eşit ağırlık\) -5,1% sepet 1,8 puan geride/);
  assert.match(h, /BIST 100 -0,8%/);
  assert.doesNotMatch(h, /Yayından beri/);                    // one basket so far: the chained line would repeat it
  assert.match(h, /geçmiş sınamasından ayrıdır/);
});

test('after a rebalance the chained record since publication is added', () => {
  const h = text(liveRecord({ since: '2026-11-27', current: { from: '2026-12-26', sessions: 3, basket: 0.01, universe: 0.005, index: 0 },
    chained: { from: '2026-11-27', sessions: 23, basket: -0.05, universe: -0.04, index: 0.01, periods: 2 } }));
  assert.match(h, /sepet 0,5 puan önde/);
  assert.match(h, /Yayından beri \(2026-11-27, 2 sepet, zincirleme\): sepet -5,0% · evren -4,0% · BIST 100 \+1,0%/);
  assert.equal(liveRecord(null), '');
  assert.equal(liveRecord({}), '');
});

test('on the day a new basket is chosen (none in force yet) the chained record is what is shown, and called so', () => {
  const h = text(liveRecord({ since: '2026-11-27', current: null, chained: { from: '2026-11-27', sessions: 20, basket: -0.05, universe: -0.04, index: 0.01, periods: 1 } }));
  assert.match(h, /^Yayından beri \(1 sepet\) -5,0%/);
});
