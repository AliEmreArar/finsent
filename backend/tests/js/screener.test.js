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
const S = new Function(`${src.slice(from, to)}; return { SCR_NUMS, SCR_FLAGS, SCR_SORTS, SCR_PRESETS, scrParse, scrQuery, scrIsPreset, scrSort, scrRows, scrCount };`)();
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
