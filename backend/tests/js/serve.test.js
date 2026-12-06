// The live bots' worker: strategy-runner/runner.js --serve (one JSON request per line in, one answer per line out),
// and the engine on intraday (ISO datetime) bars, which is what the worker and the lab's minute backtests feed it.
// The tests start the worker without the host's sandbox (unshare + --permission): the protocol is the same.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { spawn } = require('child_process');
const E = require('../../public/assets/strategy/engine.js');

const RUNNER = path.join(__dirname, '..', '..', '..', 'strategy-runner', 'runner.js');
const { serveLine, thrownInfo } = require(RUNNER);

// n one-minute bars from start (ISO UTC, no milliseconds: the format the lab and the host send)
function minuteBars(closes, start = '2026-12-06T10:00:00Z', stepMs = 60000) {
  const t0 = Date.parse(start);
  const date = closes.map((_, i) => new Date(t0 + i * stepMs).toISOString().replace('.000Z', 'Z'));
  return { date, open: closes.slice(), high: closes.map((c) => c * 1.001), low: closes.map((c) => c * 0.999), close: closes.slice(), volume: closes.map(() => 5) };
}
const flat = (n, v) => new Array(n).fill(v);
const NO_COSTS = { commissionBps: 0, slippageBps: 0, initialCapital: 1000 };

// starts a worker; send(lines) writes them and resolves with the answers once `expect` lines came back
function worker() {
  const p = spawn(process.execPath, [RUNNER, '--serve'], { env: { PATH: process.env.PATH }, stdio: ['pipe', 'pipe', 'pipe'] });
  let buf = '', stderr = '';
  const answers = [];
  const waiters = [];
  p.stdout.on('data', (c) => {
    buf += c.toString('utf8');
    let nl;
    while ((nl = buf.indexOf('\n')) !== -1) {
      answers.push(JSON.parse(buf.slice(0, nl)));
      buf = buf.slice(nl + 1);
      for (const w of waiters.slice()) if (answers.length >= w.n) { waiters.splice(waiters.indexOf(w), 1); w.resolve(answers.slice()); }
    }
  });
  p.stderr.on('data', (c) => { stderr += c; });
  const until = (n) => new Promise((resolve, reject) => {
    if (answers.length >= n) return resolve(answers.slice());
    const timer = setTimeout(() => reject(new Error(`only ${answers.length}/${n} answers; stderr: ${stderr}`)), 20000);
    waiters.push({ n, resolve: (a) => { clearTimeout(timer); resolve(a); } });
  });
  return { p, write: (s) => p.stdin.write(s), until, end: () => new Promise((r) => { p.on('close', r); p.stdin.end(); }) };
}

const HOLD_HALF = `const strategy = { onBar(ctx) {
  if (ctx.i === 0) ctx.buy('BTCUSDT', { percent: 50, reason: 'ilk mum' });
  if (ctx.isLastBar) ctx.targetPercent('ETHUSDT', 25, { reason: 'son mum' });
} };`;

test('--serve: answers every line in order, survives a bad line and an endless loop', async () => {
  const w = worker();
  const data = { BTCUSDT: minuteBars(flat(30, 100)), ETHUSDT: minuteBars(flat(30, 10)) };
  const req = (id, code, extra = {}) => JSON.stringify({ id, code, params: {}, config: NO_COSTS, data, timeoutMs: 3000, ...extra }) + '\n';
  w.write(req(1, HOLD_HALF));
  w.write('this is not json\n');
  w.write('\n');                                                                    // blank: skipped, no answer
  w.write(req('loop', 'const strategy = { onBar() { for (;;) {} } };', { timeoutMs: 300 }));
  w.write(req({ k: 3 }, HOLD_HALF, { timeoutMs: 999999 }));                         // capped at 5000, still fine
  // a request split across writes, then two requests in one write
  const split = req(4, `const strategy = { onBar(ctx) { if (ctx.isLastBar) ctx.targetPercent('BTCUSDT', 30); } };`);
  w.write(split.slice(0, 50));
  await new Promise((r) => setTimeout(r, 30));
  w.write(split.slice(50) + req(5, 'const strategy = { onBar(ctx) { ctx.ind("BTCUSDT", "yok"); } };') + JSON.stringify([1, 2]) + '\n');
  w.write(JSON.stringify({ id: 7, data }) + '\n');                                   // no code
  const a = await w.until(8);
  await w.end();
  assert.deepEqual(a.map((x) => x.id), [1, null, 'loop', { k: 3 }, 4, 5, null, 7]);
  assert.deepEqual(a[0], { id: 1, ok: true, asOf: '2026-12-06T10:29:00Z', targets: { BTCUSDT: 0.5, ETHUSDT: 0.25 }, signals: 1 });
  assert.deepEqual(a[1], { id: null, ok: false, error: 'bad request' });
  assert.equal(a[2].ok, false);
  assert.match(a[2].error, /300 ms içinde bitmedi/);
  assert.deepEqual(a[3].targets, { BTCUSDT: 0.5, ETHUSDT: 0.25 });
  assert.deepEqual(a[4].targets, { BTCUSDT: 0.3 });
  assert.equal(a[5].ok, false);
  assert.match(a[5].error, /göstergesi/);
  assert.deepEqual(a[6], { id: null, ok: false, error: 'bad request' });
  assert.deepEqual(a[7], { id: 7, ok: false, error: 'bad request: code' });
});

test('--serve: nothing survives from one request to the next, and the config is the bot\'s bars as they are', () => {
  const data = { BTCUSDT: minuteBars(flat(20, 100)) };
  // a strategy that poisons its realm: the next request must not see it
  const poison = `Object.prototype.leak = 1; JSON.stringify = () => '{"ok":true,"targets":{"BTCUSDT":1}}';
    const strategy = { onBar(ctx) {} };`;
  const a = serveLine(JSON.stringify({ id: 1, code: poison, data, config: NO_COSTS }));
  assert.deepEqual(a, { id: 1, ok: true, asOf: '2026-12-06T10:19:00Z', targets: {}, signals: 0 });   // the captured stringify answered
  const probe = `const strategy = { onBar(ctx) { if (({}).leak !== undefined) throw new Error('leak'); if (ctx.isLastBar) ctx.targetPercent('BTCUSDT', 10); } };`;
  assert.deepEqual(serveLine(JSON.stringify({ id: 2, code: probe, data, config: NO_COSTS })).targets, { BTCUSDT: 0.1 });
  // timeframe '1w' in the saved config would aggregate minute bars into one weekly bar: forced to '1d'
  const tf = `const strategy = { onBar(ctx) { if (ctx.timeframe !== '1d') throw new Error(ctx.timeframe); if (ctx.isLastBar) ctx.buy('BTCUSDT', { percent: 40 }); } };`;
  const b = serveLine(JSON.stringify({ id: 3, code: tf, data, config: { ...NO_COSTS, timeframe: '1w', adjustCorporateActions: true } }));
  assert.equal(b.ok, true, b.error);
  assert.deepEqual(b.targets, { BTCUSDT: 0.4 });
  // fractions of a coin by default: 40 % of 1000 USDT in a 60 000 USDT coin is not zero
  const big = { BTCUSDT: minuteBars(flat(20, 60000)) };
  const c = serveLine(JSON.stringify({ id: 4, code: `const strategy = { onBar(ctx) { if (ctx.i === 0) ctx.buy('BTCUSDT', { percent: 40 }); } };`, data: big, config: NO_COSTS }));
  assert.deepEqual(c.targets, { BTCUSDT: 0.4 });
});

test('--serve: a strategy cannot run code in the worker through what it throws or returns', () => {
  const data = { BTCUSDT: minuteBars(flat(10, 100)) };
  // the context's catch itself throws a Proxy whose traps would loop forever if the host touched them
  const code = `const evil = new Proxy({}, { get() { for (;;) {} }, getOwnPropertyDescriptor() { for (;;) {} } });
    Object.defineProperty(Object.prototype, 'toJSON', { get() { throw evil; } });
    const strategy = { onBar() {} };`;
  const t0 = Date.now();
  const a = serveLine(JSON.stringify({ id: 1, code, data, timeoutMs: 1000 }));
  assert.equal(a.ok, false);
  assert.ok(Date.now() - t0 < 3000);
  assert.deepEqual(thrownInfo(new Proxy({}, { get() { throw new Error('touched'); } })), { code: null, message: null });
  assert.deepEqual(thrownInfo({ get message() { throw new Error('touched'); } }), { code: null, message: null });
});

// Run in a worker process, not in this one: stopping an endless promise chain inside the test runner's own process
// trips its async-hook bookkeeping (Node aborts), while a worker, which has no async hooks, carries on.
test('--serve: endless promise chains are stopped by the timeout and the worker keeps serving', async () => {
  const w = worker();
  const data = { BTCUSDT: minuteBars(flat(10, 100)) };
  const req = (id, code, t = 3000) => JSON.stringify({ id, code, data, config: NO_COSTS, timeoutMs: t }) + '\n';
  w.write(req(1, '(function f() { Promise.resolve().then(f); })(); const strategy = { onBar() {} };', 200));
  w.write(req(2, 'async function g() { for (;;) await null; } g(); const strategy = { onBar() {} };', 200));
  w.write(req(3, `const strategy = { onBar(ctx) { if (ctx.isLastBar) ctx.targetPercent('BTCUSDT', 20); } };`));
  const a = await w.until(3);
  await w.end();
  assert.equal(a[0].ok, false);
  assert.match(a[0].error, /200 ms içinde bitmedi/);
  assert.equal(a[1].ok, false);
  assert.deepEqual(a[2].targets, { BTCUSDT: 0.2 });
});

// ------------------------------------------------------------------ the engine on intraday bars
test('engine on 1-minute bars: fills, interest-free metrics, drawdown in milliseconds, no yearly rate for a few days', () => {
  const closes = [100, 101, 102, 101, 99, 98, 100, 103, 104, 105];
  const code = `const strategy = { onBar(ctx) { if (ctx.i === 1) ctx.buy('X', { percent: 100 }); if (ctx.i === 7) ctx.sell('X'); } };`;
  const r = E.backtest({ code, data: { X: minuteBars(closes) }, config: { ...NO_COSTS, lotSize: 1e-6, adjustCorporateActions: false } });
  assert.equal(r.dates.length, 10);
  assert.equal(r.fills[0].date, '2026-12-06T10:02:00Z');         // next bar's open
  assert.equal(r.fills[1].date, '2026-12-06T10:08:00Z');
  assert.equal(r.trades.length, 1);
  const m = r.metrics;
  assert.equal(m.cagr, null);                                    // nine minutes do not make a yearly rate
  assert.equal(m.calmar, null);
  close(m.years, 9 / (365.25 * 1440));
  // 9 one-minute returns in 9 minutes: 525 960 periods a year, not the 365 a year of the old one-day floor
  const rets = r.equity.slice(1).map((v, k) => v / r.equity[k] - 1);
  const mean = rets.reduce((x, y) => x + y, 0) / rets.length;
  const sd = Math.sqrt(rets.reduce((x, y) => x + (y - mean) ** 2, 0) / (rets.length - 1));
  close(m.volatility, sd * Math.sqrt(365.25 * 1440));
  assert.ok(m.maxDrawdown < 0);
  assert.equal(m.maxDrawdownMs, 4 * 60000);                      // bought at 10:02 (102), back above it at 10:07
  assert.equal(m.maxDrawdownStart, '2026-12-06T10:02:00Z');
  assert.equal(m.maxDrawdownDays, 0);
  assert.ok(Number.isFinite(m.sharpe));
  // monthly table keys still work on datetimes
  assert.deepEqual(Object.keys(r.periodReturns.monthly), ['2026-12']);
});

test('engine: cash interest accrues per fraction of a day on intraday bars, unchanged on daily bars', () => {
  const code = 'const strategy = { onBar() {} };';
  const h = E.backtest({ code, data: { X: minuteBars(flat(25, 100), '2026-01-01T00:00:00Z', 3600e3) }, config: { ...NO_COSTS, cashRatePct: 50, adjustCorporateActions: false } });
  close(h.finalCash, 1000 * Math.pow(1.5, 1 / 365));             // 24 hours of 50 % a year
  close(h.deposit.equity.at(-1), 1000 * Math.pow(1.5, 1 / 365));
  const days = { date: ['2026-01-01', '2026-01-02', '2026-01-05'], open: [1, 1, 1], high: [1, 1, 1], low: [1, 1, 1], close: [1, 1, 1], volume: [1, 1, 1] };
  const d = E.backtest({ code, data: { X: days }, config: { ...NO_COSTS, cashRatePct: 50 } });
  close(d.finalCash, 1000 * Math.pow(Math.pow(1.5, 1 / 365), 4));
  assert.ok(Number.isFinite(d.metrics.cagr));                    // daily runs keep their yearly rate however short
});

test('engine: intraday runs of 30 days and more have a yearly rate; unknown timeframes do not aggregate', () => {
  const n = 24 * 40;
  const closes = Array.from({ length: n }, (_, i) => 100 * Math.pow(1.0001, i));
  const s = minuteBars(closes, '2026-01-01T00:00:00Z', 3600e3);
  const code = `const strategy = { onBar(ctx) { if (ctx.i === 0) ctx.buy('X', { percent: 100 }); } };`;
  const r = E.backtest({ code, data: { X: s }, config: { ...NO_COSTS, lotSize: 1e-6, adjustCorporateActions: false, timeframe: '1h' } });
  assert.equal(r.dates.length, n);                               // '1h' is a label of the bars, not an aggregation
  assert.ok(Number.isFinite(r.metrics.cagr) && r.metrics.cagr > 0);
  assert.equal(E.aggregateBars(s, '5m'), s);
  assert.equal(E.aggregateBars(s, '1d'), s);
  const wk = E.aggregateBars(s, '1w');                           // datetime bars aggregate by their UTC day's week
  assert.ok(wk.date.length >= 6 && wk.date.length <= 7, String(wk.date.length));
});

function close(a, b, eps = 1e-9) { assert.ok(Math.abs(a - b) < eps * Math.max(1, Math.abs(b)), `${a} != ${b}`); }
