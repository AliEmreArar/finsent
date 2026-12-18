// The stock screener (backend/public/assets/screener.js): the filters read from and written to the address, the
// presets, the sort with empty values last, and the answer's columns and rows. The browser file is an IIFE: the pure
// part is cut out between its two marker lines. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const assets = path.join(__dirname, '../../public/assets');
const src = fs.readFileSync(path.join(assets, 'screener.js'), 'utf8');
const from = src.indexOf('// ---- pure:'), to = src.indexOf('// ---- end pure ----');
assert.ok(from > 0 && to > from, 'the pure part is marked in screener.js');
const S = new Function(`${src.slice(from, to)}; return { SCR_NUMS, SCR_FLAGS, SCR_SORTS, SCR_PRESETS, SCR_VAL, scrNum, scrNumStr, scrForm, scrNoVal, scrParse, scrQuery, scrIsPreset, scrSort, scrRows, scrCount, scrNotes };`)();
const php = fs.readFileSync(path.join(__dirname, '../../src/Services/Screener.php'), 'utf8');
const block = (name) => php.slice(php.indexOf(`public const ${name} = [`), php.indexOf('];', php.indexOf(`public const ${name} = [`)));
const keys = (name) => [...block(name).matchAll(/'([a-z0-9_]+)' => \[/g)].map((m) => m[1]);

test('the page knows the same filters and sorts as the server (Services/Screener.php)', () => {
  assert.deepEqual([...S.SCR_NUMS].sort(), keys('RANGES').sort());
  assert.deepEqual([...S.SCR_FLAGS].sort(), [...block('FLAGS').matchAll(/'([a-z0-9_]+)' => 's\./g)].map((m) => m[1]).sort());
  assert.deepEqual(Object.keys(S.SCR_SORTS).sort(), keys('SORTS').sort());
  // each sort reads the same column in the same natural direction
  for (const [k, [col, dir]] of Object.entries(S.SCR_SORTS)) assert.ok(block('SORTS').includes(`'${k}' => ['${col}', '${dir}']`), k);
});

test('the address: known filters only, numbers as numbers (a comma too), the rest dropped', () => {
  assert.deepEqual(S.scrParse('#/tarayici?max_pe=10&rsi_below=30,5&above_sma200=1&kind=bank&sort=pe&dir=desc'),
    { max_pe: 10, rsi_below: 30.5, above_sma200: true, kind: 'bank', sort: 'pe', dir: 'desc' });
  assert.deepEqual(S.scrParse('#/tarayici?max_pe=abc&foo=1&kind=tech&sort=drop&dir=up&below_sma50=0&min_price='), {});
  assert.deepEqual(S.scrParse('#/tarayici'), {});
  assert.deepEqual(S.scrParse(''), {});
  assert.deepEqual(S.scrParse('?min_change_5d=-3'), { min_change_5d: -3 });
});

test('a number typed in the form is read the Turkish way: thousands dots, a decimal comma', () => {
  assert.equal(S.scrNum('10.000'), 10000);                 // ten thousand mn ₺, not ten
  assert.equal(S.scrNum('1.000,5'), 1000.5);
  assert.equal(S.scrNum('8.307,3'), 8307.3);               // pasted from the Hacim column
  assert.equal(S.scrNum('2,5'), 2.5);
  assert.equal(S.scrNum('1,5'), 1.5);
  assert.equal(S.scrNum('1.5'), 1.5);                      // a dot with other than three digits after it: a decimal point
  assert.equal(S.scrNum('-3'), -3);
  assert.equal(S.scrNum('−4,5'), -4.5);
  assert.equal(S.scrNum(' 1 000 '), 1000);
  for (const bad of ['abc', '1.2.3', '1,2,3', '1e3', '', '10.00.0', ',']) assert.ok(Number.isNaN(S.scrNum(bad)), bad);
});

test('the form: a field that holds no number is named, not dropped', () => {
  assert.deepEqual(S.scrForm({ min_mcap_mn: '10.000', max_mcap_mn: '1.000,5', max_pb: '2,5', min_price: '  ', kind: 'bank', above_sma200: true, pattern: 'golden_cross' }),
    { f: { max_pb: 2.5, min_mcap_mn: 10000, max_mcap_mn: 1000.5, above_sma200: true, kind: 'bank', pattern: 'golden_cross' }, bad: [] });
  assert.deepEqual(S.scrForm({ max_pe: 'on', rsi_below: '30', kind: 'tech', pattern: "x' OR 1" }), { f: { rsi_below: 30 }, bad: ['max_pe'] });
  assert.deepEqual(S.scrForm({ min_mcap_mn: '1e20' }).bad, ['min_mcap_mn']);
  // what the form shows (tr-TR, as fill() writes it) is read back as the same number
  for (const n of [10000, 1000.5, 2.5, -3, 0.125, 1234567.25]) {
    const shown = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 8 }).format(n);
    assert.equal(S.scrNum(shown), n, shown);
  }
});

test('numbers in the address are written one way, as the server takes them (Screener::num)', () => {
  assert.equal(S.scrNumStr(10), '10');
  assert.equal(S.scrNumStr(2.5), '2.5');
  assert.equal(S.scrNumStr(0.1 + 0.2), '0.3');
  assert.equal(S.scrNumStr(-0.125), '-0.125');
  assert.equal(S.scrNumStr(1e-12), '0');
  assert.equal(S.scrQuery({ min_mcap_mn: 10000, min_volume_ratio: 1.234 }), 'min_volume_ratio=1.234&min_mcap_mn=10000');
  // the address is the machine's: a dot is a decimal point there, so 1.234 written by the page comes back as 1.234
  assert.deepEqual(S.scrParse(`?${S.scrQuery({ min_volume_ratio: 1.234 })}`), { min_volume_ratio: 1.234 });
});

test('a pattern: read, written after the kind (as Screener::query writes it), counted, and only a plain name', () => {
  assert.deepEqual(S.scrParse('?pattern=golden_cross&kind=bank'), { kind: 'bank', pattern: 'golden_cross' });
  assert.deepEqual(S.scrParse('?pattern=Golden%20Cross'), {});
  assert.equal(S.scrQuery({ pattern: 'golden_cross', kind: 'bank', max_pe: 10, sort: 'pe', dir: 'desc' }), 'max_pe=10&kind=bank&pattern=golden_cross&sort=pe&dir=desc');
  assert.equal(S.scrCount({ pattern: 'golden_cross', max_pe: 10 }), 2);
  assert.ok(php.includes("['kind', 'pattern', 'sort', 'dir']"), 'the server writes kind, pattern, sort, dir in that order too');
});

test('without the financial statements the valuation filters and sorts are taken out, and named', () => {
  assert.deepEqual(S.scrNoVal({ max_pe: 10, kind: 'bank', rsi_below: 30, sort: 'pe', dir: 'desc' }), { f: { rsi_below: 30 }, dropped: ['max_pe', 'kind'] });
  assert.deepEqual(S.scrNoVal({ rsi_below: 30, sort: 'rsi' }), { f: { rsi_below: 30, sort: 'rsi' }, dropped: [] });
  for (const k of S.SCR_VAL) assert.ok(k === 'kind' || S.SCR_NUMS.includes(k), k);
});

test('the query string: a fixed order, the natural direction left out, and back again unchanged', () => {
  assert.equal(S.scrQuery({ rsi_below: 30, max_pe: 10, above_sma200: true, kind: 'bank', sort: 'pe', dir: 'asc' }),
    'rsi_below=30&max_pe=10&above_sma200=1&kind=bank&sort=pe');
  assert.equal(S.scrQuery({ sort: 'pe', dir: 'desc' }), 'sort=pe&dir=desc');
  assert.equal(S.scrQuery({ max_pe: 10, sort: 'pe' }, false), 'max_pe=10');
  assert.equal(S.scrQuery({ max_pe: NaN, kind: 'x', below_sma50: false }), '');
  const f = { min_change_20d: -5.5, min_volume_mn: 10, below_sma50: true, sort: 'rsi', dir: 'desc' };
  assert.deepEqual(S.scrParse(`?${S.scrQuery(f)}`), f);
});

test('the presets: every filter and sort is one the server knows; a preset is lit whatever the sort', () => {
  for (const p of S.SCR_PRESETS) {
    for (const k of Object.keys(p.f)) assert.ok(S.SCR_NUMS.includes(k) || S.SCR_FLAGS.includes(k) || k === 'sort', `${p.id}: ${k}`);
    assert.ok(S.SCR_SORTS[p.f.sort], p.id);
    assert.deepEqual(S.scrParse(`?${S.scrQuery(p.f)}`), p.f, p.id);          // survives the address
    assert.ok(S.scrIsPreset({ ...p.f, sort: 'symbol' }, p), p.id);
  }
  // the server keeps exactly these screens (and the bare address), asked without the sort as load() asks
  const presets = [...block('PRESETS').matchAll(/'([a-z0-9_=&.]+)'/g)].map((m) => m[1]);
  assert.deepEqual(presets.sort(), S.SCR_PRESETS.map((p) => S.scrQuery(p.f, false)).sort());
  const cheap = S.SCR_PRESETS.find((p) => p.id === 'cheap');
  assert.ok(!S.scrIsPreset({ ...cheap.f, rsi_below: 30 }, cheap));
  assert.ok(!S.scrIsPreset({}, cheap));
  assert.equal(S.scrCount({ max_pe: 10, above_sma200: true, kind: 'bank', sort: 'pe' }), 3);
});

test('the sort: empty values last whichever way, ties and empties by symbol, the natural direction by default', () => {
  const rows = [{ symbol: 'B', pe: 8 }, { symbol: 'A', pe: null }, { symbol: 'C', pe: 4 }, { symbol: 'D', pe: 8 }, { symbol: 'E' }];
  assert.deepEqual(S.scrSort(rows, 'pe').map((r) => r.symbol), ['C', 'B', 'D', 'A', 'E']);           // F/K: cheapest first
  assert.deepEqual(S.scrSort(rows, 'pe', 'desc').map((r) => r.symbol), ['B', 'D', 'C', 'A', 'E']);
  assert.deepEqual(S.scrSort(rows, 'symbol', 'desc').map((r) => r.symbol), ['E', 'D', 'C', 'B', 'A']);
  const v = [{ symbol: 'X', volume_mn_try: 1 }, { symbol: 'Y', volume_mn_try: 9 }];
  assert.deepEqual(S.scrSort(v, 'nope').map((r) => r.symbol), ['Y', 'X']);                           // an unknown sort: by volume
  assert.equal(rows[0].symbol, 'B', 'the rows given are not reordered');
});

test('the answer\'s columns and rows become objects', () => {
  assert.deepEqual(S.scrRows({ columns: ['symbol', 'pe'], rows: [['THYAO', 4.2], ['ASELS', null]] }),
    [{ symbol: 'THYAO', pe: 4.2 }, { symbol: 'ASELS', pe: null }]);
  assert.deepEqual(S.scrRows({ columns: [], rows: [] }), []);
  assert.deepEqual(S.scrRows(null), []);
});

test('the page is wired: a route, a sidebar link next to Tarama, a script tag, a BIST page, a search entry', () => {
  const html = fs.readFileSync(path.join(__dirname, '../../public/app.html'), 'utf8');
  const app = fs.readFileSync(path.join(assets, 'app.js'), 'utf8');
  assert.match(html, /data-route="tarama"[^\n]*\n\s*<a href="#\/tarayici" data-route="tarayici"[^\n]*<span>Hisse tarayıcı<\/span>/);
  assert.ok(html.includes('<script src="/assets/screener.js"></script>'));
  assert.match(app, /tarayici: \(v\) => window\.pageScreener\(v\)/);
  assert.match(app, /const BIST_ONLY = new Set\(\[[^\]]*'tarayici'/);
  assert.ok(app.includes("href: '#/tarayici'"));
  assert.ok(app.includes("location.hash.split('?')[0].split('/')"), 'the router reads the page name before "?"');
});

test('the notes under the list: cut short, valuation filters dropped, both or none', () => {
  assert.equal(S.scrNotes(false, 0), '');
  assert.match(S.scrNotes(true, 0), /^<p class="note">Liste uzun olduğu için kesildi/);
  assert.match(S.scrNotes(false, 2), /^<p class="note">Bu kopyada mali tablo verisi yok/);
  assert.equal((S.scrNotes(true, 1).match(/<p class="note">/g) || []).length, 2);
});

test('draw(): no name is read before its const/let line (an empty list once froze the page on its skeleton)', () => {
  // a const read above its declaration throws (the temporal dead zone) only on the path that reaches it: the zero-result
  // return read `cut` before `const cut`, so a screen with no match never replaced the loading skeleton
  const at = src.indexOf('function draw() {');
  assert.ok(at > 0, 'draw() is in screener.js');
  let depth = 0, end = at + 'function draw() '.length;
  for (; end < src.length; end++) {
    if (src[end] === '{') depth++;
    else if (src[end] === '}' && --depth === 0) break;
  }
  const body = src.slice(at, end).replace(/[ \t]\/\/[^\n]*/g, '');     // without the comments
  const names = [...body.matchAll(/^ {6}(?:const|let) ([^=;]+?)=/gm)].flatMap((m) => m[1].split(',').map((n) => n.trim()))
    .filter((n) => /^[A-Za-z_$][\w$]*$/.test(n));
  assert.ok(names.includes('cut') && names.includes('list'), names.join(','));
  for (const n of names) {
    const decl = body.search(new RegExp(`^ {6}(?:const|let) (?:[\\w$]+\\s*=[^,;\\n]*,\\s*)*${n}\\b`, 'm'));
    const use = body.search(new RegExp(`(?<![.\\w$'])${n}\\b(?!\\s*:)`));
    assert.ok(use >= decl, `${n} is read before its declaration in draw()`);
  }
});

test('the empty list: draw() shows "no stock" and its notes, past the empty-result return', () => {
  const at = src.indexOf('function draw() {');
  const empty = src.indexOf("if (!sorted.length)", at), decl = src.indexOf('const cut = scrNotes(', at);
  assert.ok(decl > at && empty > decl, 'the notes are made before the empty list returns');
  assert.ok(src.slice(empty, src.indexOf('\n', empty)).includes('Bu filtrelere uyan hisse yok'));
});
