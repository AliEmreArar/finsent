// FinSent strategy runner: runs saved strategies server-side for the daily "follow a strategy"
// task, so a linked paper portfolio is updated even when no browser is open.
//
// Isolation (two layers):
//  1. The container has no network (network_mode: none), no database credentials, a read-only
//     root filesystem and no Linux capabilities. Its only writable place is the jobs volume.
//  2. Each job runs in a fresh `vm` context that receives nothing from this process except a JSON
//     string: no `process`, `require`, timers or file system. Engine, strategy and order logic all
//     live inside that context, and the result leaves it as a JSON string. A synchronous timeout
//     stops endless loops.
//
// Protocol (shared volume, default /jobs):
//   in/<id>.json   written by Airflow (atomically: tmp file + rename)
//   out/<id>.json  written here: {ok, asOf, signals, orders, metrics} or {ok: false, error}
//
// Usage: node runner.js            poll forever
//        node runner.js --once     process what is in in/ and exit (tests)
//        node runner.js --stdin    one job from standard input, its answer on standard output (the daily bots)
//        node runner.js --serve    a persistent worker for one live bot: one JSON request per line in, one JSON
//                                  answer per line out, in order (see runServe below for the exact protocol)
'use strict';

const fs = require('fs');
const path = require('path');
const util = require('util');
const vm = require('vm');

const JOBS = process.env.JOBS_DIR || '/jobs';
const ENGINE_DIR = process.env.ENGINE_DIR || path.join(__dirname, '..', 'backend', 'public', 'assets', 'strategy');
const TIMEOUT_MS = Number(process.env.STRATEGY_TIMEOUT_MS || 60000);
const POLL_MS = 1000;

const ENGINE_SRC = fs.readFileSync(path.join(ENGINE_DIR, 'engine.js'), 'utf8');
const APPLY_SRC = fs.readFileSync(path.join(ENGINE_DIR, 'apply.js'), 'utf8');
// Compiled once, run in every new context: a vm.Script is not tied to a context, each run builds the engine's
// objects afresh inside the context it runs in. A live worker answers a request every bar for days, and parsing
// the engine's thousand lines each time would be most of its work.
const ENGINE_SCRIPT = new vm.Script(ENGINE_SRC + '\n;\n' + APPLY_SRC, { filename: 'engine.js' });
const ENGINE_LOAD_MS = 5000;

// Runs inside the context. Reads the job from the global __job string, returns a JSON string.
const RUN_IN_CONTEXT = `(function () {
  var job = JSON.parse(__job);
  try {
    var r = FinSentEngine.backtest({ code: job.code, data: job.data, params: job.params || {}, config: job.config || {} });
    var orders = FinSentApply.signalsToOrders(r.signals, job.account || { value: 0, positions: [] }, r.symbols.length);
    var last = {};
    Object.keys(job.data || {}).forEach(function (k) { var c = job.data[k] && job.data[k].close; if (c && c.length) last[k] = c[c.length - 1]; });
    var targets = FinSentApply.targetWeights(r, last);
    var m = r.metrics;
    return JSON.stringify({ ok: true, asOf: r.dates[r.dates.length - 1], signals: r.signals, orders: orders, targets: targets,
      warnings: r.warnings, metrics: { totalReturn: m.totalReturn, cagr: m.cagr, maxDrawdown: m.maxDrawdown, trades: m.trades } });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String(e && e.message || e), phase: e && e.phase || null, date: e && e.date || null });
  }
})()`;

// A fresh context with the engine loaded and the job's JSON text as its only input.
// An empty, null-prototype sandbox: the context gets only the standard JS built-ins. microtaskMode belongs to the
// context (vm ignores it as an option of runInContext): with it, promise callbacks a strategy queues run inside the
// timed evaluation, so `(function f() { Promise.resolve().then(f); })()` is stopped by the timeout instead of
// spinning in this process's own queue after the evaluation has returned.
function freshContext(jobText) {
  const sandbox = Object.create(null);
  const ctx = vm.createContext(sandbox, { name: 'strategy', codeGeneration: { strings: true, wasm: false }, microtaskMode: 'afterEvaluate' });
  ENGINE_SCRIPT.runInContext(ctx, { timeout: ENGINE_LOAD_MS });
  sandbox.__job = String(jobText);
  return ctx;
}

function runJob(jobText, timeoutMs = TIMEOUT_MS) {
  const out = vm.runInContext(RUN_IN_CONTEXT, freshContext(jobText), { timeout: timeoutMs, filename: 'job.js' });
  if (typeof out !== 'string') throw new Error('runner: unexpected result type');
  return out;
}

// What a thrown value says, read without running any of the strategy's code in this process. Whatever escapes the
// context comes from the context's own realm (even vm's timeout error is not an instance of this realm's Error), and
// a strategy can throw a Proxy or an object whose `message` is a getter with an endless loop: reading it here would
// run that loop outside the vm timeout. So: no Proxy, own data properties only, strings only.
function thrownInfo(e) {
  if (typeof e === 'string') return { code: null, message: e.slice(0, 500) };
  if (e === null || (typeof e !== 'object' && typeof e !== 'function') || util.types.isProxy(e)) return { code: null, message: null };
  const own = (k) => { try { const d = Object.getOwnPropertyDescriptor(e, k); return d && typeof d.value === 'string' ? d.value : null; } catch { return null; } };
  const m = own('message');
  return { code: own('code'), message: m && m.slice(0, 500) };
}
const isTimeout = (info) => info.code === 'ERR_SCRIPT_EXECUTION_TIMEOUT' || /timed out/i.test(info.message || '');
function failureJson(e, timeoutMs) {
  const info = thrownInfo(e);
  const timeout = isTimeout(info);
  return JSON.stringify({ ok: false, error: timeout ? `Strateji ${Math.round(timeoutMs / 1000)} saniyede bitmedi (sonsuz döngü olabilir).` : (info.message || 'Strateji çalıştırılamadı.'), phase: timeout ? 'timeout' : 'runner' });
}

function ensureDirs() {
  for (const d of ['in', 'out', 'work']) {
    const p = path.join(JOBS, d);
    fs.mkdirSync(p, { recursive: true });
    try { fs.chmodSync(p, 0o777); } catch { /* not the owner: fine if writable */ }
  }
}

function writeOut(id, text) {
  const tmp = path.join(JOBS, 'out', `.${id}.tmp`);
  fs.writeFileSync(tmp, text);
  try { fs.chmodSync(tmp, 0o666); } catch { /* ignore */ }
  fs.renameSync(tmp, path.join(JOBS, 'out', `${id}.json`));
}

function processPending() {
  let n = 0;
  for (const f of fs.readdirSync(path.join(JOBS, 'in'))) {
    if (!/^[A-Za-z0-9_-]{1,80}\.json$/.test(f)) continue;
    const id = f.slice(0, -5);
    const work = path.join(JOBS, 'work', f);
    try { fs.renameSync(path.join(JOBS, 'in', f), work); } catch { continue; }   // claimed by someone else
    const t0 = Date.now();
    let result;
    try {
      result = runJob(fs.readFileSync(work, 'utf8'));
    } catch (e) {
      result = failureJson(e, TIMEOUT_MS);
    }
    writeOut(id, result);
    try { fs.unlinkSync(work); } catch { /* ignore */ }
    console.log(`[runner] ${id} ${JSON.parse(result).ok ? 'ok' : 'error'} ${Date.now() - t0} ms`);
    n++;
  }
  return n;
}

// --stdin: one job read from standard input, its result written to standard output, nothing else touched. The
// always-on host runs it this way for the Binance follower (pipeline/finsent/host_bots.py), with no network
// (a network namespace of its own), an empty environment and Node's permission model allowing reads of the
// engine's files only.
function runStdin() {
  const chunks = [];
  process.stdin.on('data', (c) => chunks.push(c));
  process.stdin.on('end', () => {
    let out;
    try {
      out = runJob(Buffer.concat(chunks).toString('utf8'));
    } catch (e) {
      out = failureJson(e, TIMEOUT_MS);
    }
    process.stdout.write(out);
  });
}

// ------------------------------------------------------------------ --serve: a live bot's worker
// The always-on host (the bots-live daemon) keeps one such process per live bot, inside the same sandbox as --stdin
// (own user and network namespace, Node's permission model, an empty environment), and asks it for the bot's
// weights every time a bar of the bot's interval closes. One process per bot, never shared: vm contexts are not a
// security boundary between people, a process (and its namespace) is.
//
// Protocol, exactly:
//   in   one JSON object per line (UTF-8, '\n'-terminated):
//          {"id": <any JSON>, "code": str, "params": obj, "config": obj,
//           "data": {SYM: {date: ["2026-12-06T10:15:00Z", ...], open: [], high: [], low: [], close: [], volume: []}},
//           "timeoutMs": int}
//   out  one JSON line per request line, in the same order:
//          {"id": same, "ok": true, "asOf": <last bar's date>, "targets": {SYM: weight 0..1}, "signals": <int>}
//          {"id": same, "ok": false, "error": str}
//        "targets" sum to at most 1 (the rest is cash); {} means all cash. "signals" (an addition to the agreed
//        contract, safe to ignore) is the number of orders the strategy placed on the last bar: 0 means the weights
//        only drifted with prices.
//   - Blank lines are skipped without an answer. A line that is not a JSON object answers
//     {"id": null, "ok": false, "error": "bad request"}; an object without a code string or a data object answers
//     with its id and "bad request: ..."; either way the process keeps serving.
//   - Every request runs in a fresh null-prototype context (nothing survives from one request to the next) with
//     a vm timeout of min(timeoutMs, 5000) ms (5000 when absent). A timeout answers ok:false and the next request
//     is served normally.
//   - config.timeframe is forced to '1d' (the bars are already the bot's interval: no aggregation) and
//     adjustCorporateActions to false (coins have no splits; a 30 % candle is a real move); lotSize defaults to a
//     millionth of a coin when the config has none.
//   - The process ends when standard input ends, after answering every complete line.
const SERVE_TIMEOUT_MS = 5000;
const SERVE_MAX_LINE = 32 * 1024 * 1024;

// Runs inside the context: the weights the bot is brought to, nothing else (signals, logs and metrics stay here).
// The built-ins it needs are taken before any strategy code runs, so a strategy that replaces JSON.stringify
// cannot change this function's answer; whatever it does to them can at worst make the answer unreadable or throw,
// both of which end as ok:false outside.
const SERVE_IN_CONTEXT = `(function () {
  var parse = JSON.parse, stringify = JSON.stringify, str = String, keys = Object.keys;
  var job = parse(__job);
  try {
    var r = FinSentEngine.backtest({ code: job.code, data: job.data, params: job.params || {}, config: job.config || {} });
    var last = {};
    keys(job.data).forEach(function (k) { var c = job.data[k] && job.data[k].close; if (c && c.length) last[k] = c[c.length - 1]; });
    var t = FinSentApply.targetWeights(r, last);
    return stringify({ ok: true, asOf: r.dates[r.dates.length - 1], targets: t, signals: r.signals.length });
  } catch (e) {
    return stringify({ ok: false, error: str(e && e.message || e) });
  }
})()`;

const isPlainObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

/** The request's job as the context receives it (JSON text), or an error message. */
function serveJob(req) {
  if (typeof req.code !== 'string' || !req.code.trim()) return { error: 'bad request: code' };
  if (!isPlainObject(req.data) || !Object.keys(req.data).length) return { error: 'bad request: data' };
  const config = { ...(isPlainObject(req.config) ? req.config : {}) };
  config.timeframe = '1d';
  config.adjustCorporateActions = false;
  if (!(Number(config.lotSize) > 0)) config.lotSize = 1e-6;
  return { text: JSON.stringify({ code: req.code, data: req.data, params: isPlainObject(req.params) ? req.params : {}, config }) };
}

/** Only what the protocol allows out: a date string and weights that are finite numbers between 0 and 1. */
function cleanAnswer(id, raw) {
  let a;
  try { a = JSON.parse(raw); } catch { return { id, ok: false, error: 'Stratejinin cevabı okunamadı.' }; }
  if (!isPlainObject(a)) return { id, ok: false, error: 'Stratejinin cevabı okunamadı.' };
  if (a.ok !== true) return { id, ok: false, error: typeof a.error === 'string' && a.error ? a.error.slice(0, 500) : 'Strateji çalıştırılamadı.' };
  const targets = {};
  let sum = 0;
  for (const [k, v] of Object.entries(isPlainObject(a.targets) ? a.targets : {})) {
    if (typeof v !== 'number' || !Number.isFinite(v) || v <= 0) continue;
    targets[k] = Math.min(1, v);
    sum += targets[k];
  }
  if (sum > 1) for (const k of Object.keys(targets)) targets[k] = Math.floor((targets[k] / sum) * 1e4) / 1e4;
  return { id, ok: true, asOf: typeof a.asOf === 'string' ? a.asOf : null, targets,
    signals: Number.isInteger(a.signals) && a.signals >= 0 ? a.signals : 0 };
}

/** One request line -> one answer object (never throws). */
function serveLine(line) {
  let req;
  try { req = JSON.parse(line); } catch { return { id: null, ok: false, error: 'bad request' }; }
  if (!isPlainObject(req)) return { id: null, ok: false, error: 'bad request' };
  const id = req.id === undefined ? null : req.id;
  const job = serveJob(req);
  if (job.error) return { id, ok: false, error: job.error };
  const t = Number(req.timeoutMs);
  const timeoutMs = Number.isFinite(t) && t >= 1 ? Math.min(Math.floor(t), SERVE_TIMEOUT_MS) : SERVE_TIMEOUT_MS;
  let raw;
  try {
    raw = vm.runInContext(SERVE_IN_CONTEXT, freshContext(job.text), { timeout: timeoutMs, filename: 'job.js' });
  } catch (e) {
    const info = thrownInfo(e);
    return { id, ok: false, error: isTimeout(info) ? `Strateji ${timeoutMs} ms içinde bitmedi (sonsuz döngü olabilir).` : (info.message || 'Strateji çalıştırılamadı.') };
  }
  // typeof does not run a Proxy's traps; anything but a string is the strategy having tampered with the answer
  if (typeof raw !== 'string') return { id, ok: false, error: 'Stratejinin cevabı okunamadı.' };
  return cleanAnswer(id, raw);
}

// Lines are cut by hand rather than with readline so that a line too long to be a request (a stuck writer, garbage)
// is dropped as it streams in, instead of growing one string without bound. The work is synchronous, so answers
// leave in the order the requests came; stdout to a pipe is synchronous on Linux, so nothing piles up in memory.
function runServe(input = process.stdin, output = process.stdout) {
  let parts = [], size = 0, skipping = false;
  const answer = (obj) => output.write(JSON.stringify(obj) + '\n');
  const handle = (line) => {
    if (!line.trim()) return;
    answer(serveLine(line));
  };
  input.on('data', (chunk) => {
    let from = 0;
    for (let nl = chunk.indexOf(10, from); nl !== -1; nl = chunk.indexOf(10, from)) {
      const piece = chunk.subarray(from, nl);
      from = nl + 1;
      if (skipping || size + piece.length > SERVE_MAX_LINE) { skipping = false; parts = []; size = 0; answer({ id: null, ok: false, error: 'bad request' }); continue; }
      parts.push(piece);
      const line = Buffer.concat(parts).toString('utf8');
      parts = []; size = 0;
      handle(line);
    }
    if (from < chunk.length && !skipping) {
      const rest = chunk.subarray(from);
      size += rest.length;
      if (size > SERVE_MAX_LINE) { skipping = true; parts = []; size = 0; } else parts.push(Buffer.from(rest));
    }
  });
  input.on('end', () => {
    if (skipping) answer({ id: null, ok: false, error: 'bad request' });
    else if (parts.length) handle(Buffer.concat(parts).toString('utf8'));
    parts = [];
  });
}

if (require.main === module && process.argv.includes('--serve')) {
  runServe();
} else if (require.main === module && process.argv.includes('--stdin')) {
  runStdin();
} else if (require.main === module) {
  ensureDirs();
  if (process.argv.includes('--once')) {
    processPending();
  } else {
    console.log(`[runner] watching ${JOBS}/in`);
    setInterval(() => { try { processPending(); } catch (e) { console.error('[runner]', e); } }, POLL_MS);
  }
}

module.exports = { runJob, processPending, ensureDirs, serveLine, runServe, thrownInfo };
