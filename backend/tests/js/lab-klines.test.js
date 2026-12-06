// The lab's crypto minute bars (assets/lab.js): which Binance klines it asks for, how they become the engine's
// series, where trading starts, and that such a series backtests. lab.js is a browser script, so its pure pieces
// are cut out of it between their first line and the marker after them, as in page-helpers.test.js.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const E = require('../../public/assets/strategy/engine.js');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/lab.js'), 'utf8');
const from = src.indexOf('  const INTRADAY = {'), to = src.indexOf('  // end of the tested pieces');
assert.ok(from > 0 && to > from, 'the pure pieces are where the test looks for them');
const L = new Function(`${src.slice(from, to)}; return { INTRADAY, KLINE_MAX_BARS, KLINE_WARM, isIntraday, usdtPairs, barsTf, ivLabel, durText, klineWindow, klineUrl, klinesToSeries, intradayStart };`)();

const NOW = Date.parse('2026-12-06T12:00:30Z');
// a Binance kline row: [openTime, open, high, low, close, volume, closeTime, quoteVolume, trades, ...]
const row = (t, c, ms = 60e3) => [t, String(c), String(c * 1.01), String(c * 0.99), String(c), '12.5', t + ms - 1, '0', 10, '0', '0', '0'];

test('minute intervals only for USDT pairs; other configs keep their daily, weekly or monthly bars', () => {
  // every interval a live bot may run on (TradeBots::LIVE_INTERVALS), so a strategy is tried on the bars it will trade
  assert.deepEqual(Object.keys(L.INTRADAY), ['1s', '1m', '3m', '5m', '15m', '30m', '1h', '4h']);
  assert.deepEqual(Object.values(L.INTRADAY).map((x) => x.label), ['1 sn', '1 dk', '3 dk', '5 dk', '15 dk', '30 dk', '1 saat', '4 saat']);
  const php = fs.readFileSync(path.join(__dirname, '../../src/Services/TradeBots.php'), 'utf8');
  const live = php.match(/LIVE_INTERVALS = \[([^\]]+)\]/)[1].split(',').map((x) => x.trim().replace(/'/g, ''));
  assert.deepEqual(Object.keys(L.INTRADAY), live);
  assert.equal(L.durText(5000 * 1e3), '1,4 saat');                // 5000 one-second bars: about 83 minutes
  assert.ok(L.usdtPairs(['BTCUSDT', 'ETHUSDT']));
  assert.ok(!L.usdtPairs(['BTCUSDT', 'THYAO']));
  assert.ok(!L.usdtPairs([]));
  assert.ok(!L.usdtPairs(['USDT']));
  assert.equal(L.barsTf({ timeframe: '5m', symbols: ['BTCUSDT'] }), '5m');
  assert.equal(L.barsTf({ timeframe: '5m', symbols: ['BTCUSDT', 'AAPL'] }), '1d');   // a stock in the list: daily meanwhile
  assert.equal(L.barsTf({ timeframe: '1w', symbols: ['BTCUSDT'] }), '1w');
  assert.equal(L.barsTf({ symbols: ['THYAO'] }), '1d');
  assert.ok(!L.isIntraday('1d') && !L.isIntraday('toString') && L.isIntraday('4h'));
  assert.equal(L.durText(5000 * 60e3), '3,5 gün');
  assert.equal(L.durText(5000 * 144e5), '833 gün');
  assert.equal(L.durText(6 * 36e5), '6 saat');
  assert.equal(L.durText(45 * 6e4), '45 dk');
});

test('klineWindow: up to the end of the "to" day, the period plus warm-up, at most 5000 bars', () => {
  // two hours of 1-minute bars asked for today: 120 bars after the from day's midnight ... plus the warm-up
  const today = { from: '2026-12-06', to: '2026-12-06' };
  const w = L.klineWindow(today, '1m', NOW);
  assert.equal(w.end, NOW);                                       // never past now
  assert.equal(w.bars, Math.ceil((NOW - Date.parse('2026-12-06T00:00:00Z')) / 60e3) + L.KLINE_WARM);
  assert.equal(w.capped, false);
  const long = L.klineWindow({ from: '2021-01-01', to: '2026-12-06' }, '5m', NOW);
  assert.deepEqual([long.bars, long.capped], [L.KLINE_MAX_BARS, true]);
  const past = L.klineWindow({ from: '2026-11-01', to: '2026-11-02' }, '4h', NOW);
  assert.equal(past.end, Date.parse('2026-11-02T23:59:59.999Z'));
  assert.equal(past.bars, 12 + L.KLINE_WARM);
  assert.equal(L.klineUrl('BTCUSDT', '1m', past.end, 1000),
    `https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=1000&endTime=${Date.parse('2026-11-02T23:59:59.999Z')}`);
});

test('klinesToSeries: sorted, one bar per open time, closed bars only, ISO UTC dates without milliseconds', () => {
  const t0 = Date.parse('2026-12-06T11:57:00Z');
  const rows = [row(t0 + 60e3, 101), row(t0, 100), row(t0 + 60e3, 101), row(t0 + 120e3, 102), row(t0 + 180e3, 103), ['bad'], row(t0 - 60e3, 0)];
  const s = L.klinesToSeries(rows, NOW);
  // 12:00 is still forming at 12:00:30 (closes 12:00:59.999): left out
  assert.deepEqual(s.date, ['2026-12-06T11:57:00Z', '2026-12-06T11:58:00Z', '2026-12-06T11:59:00Z']);
  assert.deepEqual(s.close, [100, 101, 102]);
  assert.deepEqual(s.open, [100, 101, 102]);
  assert.equal(s.high[0], 101);
  assert.deepEqual(s.volume, [12.5, 12.5, 12.5]);
  assert.equal(s.noAdjust, true);
  assert.deepEqual(L.klinesToSeries(null, NOW).date, []);
});

test('1 s, 3 m and 30 m bars: the window and the series as for the other intervals', () => {
  // a 1 s test of today asks for the most it may: 5000 bars, about 83 minutes, ending now
  const sec = L.klineWindow({ from: '2026-12-06', to: '2026-12-06' }, '1s', NOW);
  assert.deepEqual([sec.end, sec.bars, sec.capped], [NOW, L.KLINE_MAX_BARS, true]);
  // one day of 3 m bars is 480, of 30 m bars 48, each plus the warm-up
  const day = { from: '2026-11-01', to: '2026-11-01' };
  assert.equal(L.klineWindow(day, '3m', NOW).bars, 480 + L.KLINE_WARM);
  assert.equal(L.klineWindow(day, '30m', NOW).bars, 48 + L.KLINE_WARM);
  assert.ok(L.klineUrl('BTCUSDT', '1s', NOW, 1000).includes('&interval=1s&'));
  // the 1 s bar still forming at 12:00:30.000 (closes 12:00:30.999) is left out, the closed ones stay
  const t1 = Date.parse('2026-12-06T12:00:28Z');
  const s1 = L.klinesToSeries([row(t1, 1, 1e3), row(t1 + 1e3, 2, 1e3), row(t1 + 2e3, 3, 1e3)], NOW);
  assert.deepEqual(s1.date, ['2026-12-06T12:00:28Z', '2026-12-06T12:00:29Z']);
  const t3 = Date.parse('2026-12-06T11:54:00Z');                  // 12:00 is forming at 12:00:30
  assert.deepEqual(L.klinesToSeries([row(t3, 1, 180e3), row(t3 + 180e3, 2, 180e3), row(t3 + 360e3, 3, 180e3)], NOW).close, [1, 2]);
  const t30 = Date.parse('2026-12-06T10:30:00Z');
  assert.deepEqual(L.klinesToSeries([row(t30, 1, 18e5), row(t30 + 18e5, 2, 18e5)], NOW).date, ['2026-12-06T10:30:00Z', '2026-12-06T11:00:00Z']);
});

test('intradayStart: the from day within the window, the first bar after the warm-up when capped', () => {
  const dates = Array.from({ length: 400 }, (_, i) => new Date(Date.parse('2026-12-05T20:00:00Z') + i * 60e3).toISOString().replace('.000Z', 'Z'));
  assert.equal(L.intradayStart(dates, '2026-12-06', false), '2026-12-06');
  assert.equal(L.intradayStart(dates, '2026-12-06', true), dates[L.KLINE_WARM]);
  assert.equal(L.intradayStart(dates.slice(0, 10), '2026-12-07', false), dates[7]);    // nothing on or after "from"
  assert.equal(L.intradayStart([], '2026-12-06', false), '2026-12-06');
});

test('a Binance kline series backtests as the lab runs it (timeframe 1d = no aggregation, fractions of a coin)', () => {
  const t0 = Date.parse('2026-12-04T00:00:00Z');
  const rows = Array.from({ length: 600 }, (_, i) => row(t0 + i * 300e3, 90000 * (1 + 0.01 * Math.sin(i / 20)), 300e3));
  const s = L.klinesToSeries(rows, NOW);
  const code = `const strategy = { params: { len: 20 }, indicators(s, p, ta) { return { m: ta.sma(s.close, p.len) }; },
    onBar(ctx, p) { const m = ctx.ind('BTCUSDT', 'm'); if (!ta.isNum(m)) return;
      if (!ctx.position('BTCUSDT') && ctx.close('BTCUSDT') > m) ctx.buy('BTCUSDT', { percent: 100 });
      else if (ctx.position('BTCUSDT') && ctx.close('BTCUSDT') < m) ctx.sell('BTCUSDT'); } };`;
  const start = L.intradayStart(s.date, '2026-12-04', false);
  const r = E.backtest({ code, data: { BTCUSDT: s }, config: { initialCapital: 1000, lotSize: 1e-6, adjustCorporateActions: false, startDate: start, timeframe: '1d', cashRatePct: 0 } });
  assert.equal(r.dates.length, 600);
  assert.ok(r.trades.length > 3, String(r.trades.length));
  assert.ok(r.trades[0].shares > 0 && r.trades[0].shares < 1);   // a fraction of a bitcoin
  assert.equal(r.metrics.cagr, null);                            // two days of bars: no yearly rate
  assert.ok(Number.isFinite(r.metrics.sharpe));
});
