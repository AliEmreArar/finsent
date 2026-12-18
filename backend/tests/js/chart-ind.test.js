// The stock chart's indicators (backend/public/assets/chart-ind.js): the stored choices, the pane points, and a
// compared symbol laid over the price. node --test backend/tests/js
// The browser file is an IIFE: the pure part is cut out between its two marker lines, as in financials.test.js.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/chart-ind.js'), 'utf8');
const from = src.indexOf('// ---- pure:'), to = src.indexOf('// ---- end pure ----');
assert.ok(from > 0 && to > from, 'the pure part is marked in chart-ind.js');
const { indPrefs, withGaps, compareSeries, cmpMaxGap, IND_DEFAULT } = new Function(`${src.slice(from, to)}; return { indPrefs, withGaps, compareSeries, cmpMaxGap, IND_DEFAULT };`)();

test('nothing stored is the chart as it always was: the 50 and 200 averages, nothing else', () => {
  assert.deepEqual(indPrefs(null), { ...IND_DEFAULT });
  assert.deepEqual(indPrefs('broken'), { ...IND_DEFAULT });
  assert.equal(IND_DEFAULT.sma, true);
});

test('stored choices are read back; anything not a choice is dropped', () => {
  const p = indPrefs({ sma: false, rsi: true, macd: 'yes', cmp: 'bench', extra: 1 });
  assert.deepEqual(p, { sma: false, ema: false, bb: false, rsi: true, macd: false, cmp: 'bench' });
  assert.equal(indPrefs({ cmp: 'garan' }).cmp, 'GARAN');             // a typed symbol, in capitals
  assert.equal(indPrefs({ cmp: '<script>' }).cmp, null);             // never anything that is not a symbol
  assert.equal(indPrefs({ cmp: 'A'.repeat(30) }).cmp, null);
});

test('a pane keeps a point on every bar, so it scrolls bar for bar with the price', () => {
  assert.deepEqual(withGaps(['2026-01-02', '2026-01-05', '2026-01-06'], [NaN, 40, 55.5]),
    [{ time: '2026-01-02' }, { time: '2026-01-05', value: 40 }, { time: '2026-01-06', value: 55.5 }]);
});

test('a compared symbol starts at this stock\'s price and moves by its own returns', () => {
  const T = ['2026-01-02', '2026-01-05', '2026-01-06', '2026-01-07'];
  const own = [100, 110, 120, 130];
  // the index trades on the same days but is a different size: 1000 -> 1100 is +10 %
  const r = compareSeries(T, own, T, [1000, 1050, 1080, 1100]);
  assert.deepEqual(r.values, [100, 105, 108, 110]);
  assert.equal(r.from, 0);
  assert.ok(Math.abs(r.own - 0.3) < 1e-12 && Math.abs(r.other - 0.1) < 1e-12);
});

test('another market\'s missing days take its last close; before its first bar there is no line', () => {
  const T = ['2026-01-02', '2026-01-05', '2026-01-06', '2026-01-07'];
  const r = compareSeries(T, [50, 60, 70, 80], ['2026-01-05', '2026-01-07'], [200, 220]);
  assert.deepEqual(r.values, [null, 60, 60, 66]);                    // starts at the stock's 60 on the first shared day
  assert.equal(r.from, 1);
  assert.ok(Math.abs(r.other - 0.1) < 1e-12 && Math.abs(r.own - (80 / 60 - 1)) < 1e-12);
  // intraday bars are epoch seconds: the same rule
  const i = compareSeries([100, 200, 300], [10, 11, 12], [150, 250], [5, 6]);
  assert.equal(i.values[0], null);
  assert.equal(i.values[1], 11);
  assert.ok(Math.abs(i.values[2] - 13.2) < 1e-9);
});

test('two series that never overlap give no line', () => {
  assert.equal(compareSeries(['2026-01-02'], [10], ['2026-02-02'], [5]), null);
  assert.equal(compareSeries(['2026-01-02', '2026-01-03'], [10, 11], [], []), null);
});

test('a compared symbol whose data stops early is a gap, not a flat line, and its return ends where it ends', () => {
  const T = ['2026-01-02', '2026-01-05', '2026-01-06', '2026-01-20', '2026-01-21', '2026-02-10'];
  const own = [100, 102, 104, 110, 112, 130];
  // the other (a suspended stock) last traded on 01-06
  const r = compareSeries(T, own, ['2026-01-02', '2026-01-05', '2026-01-06'], [50, 55, 60], 10 * 86400);
  assert.deepEqual(r.values.slice(0, 3), [100, 110, 120]);
  assert.deepEqual(r.values.slice(3), [null, null, null]);          // 14 days and more past its last close
  assert.equal(r.to, 2);
  assert.ok(Math.abs(r.other - 0.2) < 1e-12 && Math.abs(r.own - 0.04) < 1e-12);  // both up to 01-06
  // a holiday shorter than the limit is still carried; with no limit it is carried to the end, as before
  assert.equal(compareSeries(T, own, ['2026-01-02', '2026-01-14'], [50, 60], 10 * 86400).values[4], 120);
  assert.equal(compareSeries(T, own, ['2026-01-02'], [50]).to, 5);
  // intraday (epoch seconds): the same rule
  const i = compareSeries([0, 3600, 7200, 5 * 86400], [10, 11, 12, 13], [0, 3600], [5, 6], 4 * 86400);
  assert.deepEqual(i.values, [10, 12, 12, null]);
  assert.equal(i.to, 2);
});

test('the carry limit covers a long holiday on daily bars and a weekend on intraday ones', () => {
  const days = ['2026-01-02', '2026-01-05', '2026-01-06', '2026-01-07'];
  assert.equal(cmpMaxGap(days, false), 10 * 86400);
  assert.equal(cmpMaxGap(['2026-01-05', '2026-01-12', '2026-01-19'], false), 21 * 86400);       // weekly bars: three of them
  assert.equal(cmpMaxGap([0, 3600], true), 4 * 86400);
});

test('the indicator engine is named in the page with its version but not downloaded until it is needed', () => {
  const html = fs.readFileSync(path.join(__dirname, '../../public/app.html'), 'utf8');
  const php = fs.readFileSync(path.join(__dirname, '../../public/index.php'), 'utf8');
  assert.ok(html.includes('<meta name="engine-src" content="/assets/strategy/engine.js">'));
  assert.ok(!/rel="(prefetch|preload)"[^>]*strategy\/engine/.test(html));
  assert.ok(php.includes("'#(src|href|content)=\"(/assets/"), 'index.php versions a meta content address too');
  assert.ok(src.includes('meta[name="engine-src"]'));
});
