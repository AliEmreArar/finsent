// The top bar's search: what is typed against symbols, names and pages. node --test backend/tests/js
// app.js is a browser script, so the matcher (pure functions and two lists) is cut out of it by its
// first and last line and run here; the box itself (initSearch) is not.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/app.js'), 'utf8');
const from = src.indexOf('const foldTr = '), to = src.indexOf('function initSearch()');
assert.ok(from > 0 && to > from, 'the matcher is where the test looks for it');
const { foldTr, SEARCH_EXTRA, SEARCH_PAGES, searchScore, searchOrder, SEARCH_PINNED, searchBox, searchHint } = new Function(
  `${src.slice(from, to)}; return { foldTr, SEARCH_EXTRA, SEARCH_PAGES, searchScore, searchOrder, SEARCH_PINNED, searchBox, searchHint };`)();

// the ranking initSearch does, without the box: the pinned instruments, the pages, then a market's own list
const STOCKS = [{ symbol: 'ALTNY', title: 'ALTINAY SAVUNMA TEKNOLOJİLERİ A.Ş.' }, { symbol: 'ISCTR', title: 'TÜRKİYE İŞ BANKASI A.Ş.' },
  { symbol: 'USAK', title: 'UŞAK SERAMİK SANAYİ A.Ş.' }, { symbol: 'GUBRF', title: 'GÜBRE FABRİKALARI T.A.Ş.' }, { symbol: 'TKFEN', title: 'TEKFEN HOLDİNG A.Ş.' }];
function find(raw) {
  const q = foldTr(raw.trim()), found = [];
  for (const s of SEARCH_EXTRA) { const n = searchScore(q, foldTr(s.symbol), foldTr(s.title), s.keys); if (n >= 0) found.push([n, s.symbol]); }
  for (const p of SEARCH_PAGES) { const n = searchScore(q, '\u0000', foldTr(p.title), p.keys); if (n >= 0) found.push([n + 0.5, p.href]); }
  for (const s of STOCKS) { const n = searchScore(q, foldTr(s.symbol), foldTr(s.title), ''); if (n >= 0) found.push([n, s.symbol]); }
  return found.sort((a, b) => a[0] - b[0]).map(([, k]) => k);
}

test('Turkish letters and case do not matter', () => {
  assert.equal(foldTr('ALTIN'), 'altin');
  assert.equal(foldTr('altın'), 'altin');
  assert.equal(foldTr('GÜMÜŞ'), 'gumus');
  assert.equal(foldTr('İŞ BANKASI'), 'is bankasi');
  assert.equal(foldTr('Çeyrek Öğün'), 'ceyrek ogun');
});

test('gold is found by every way of writing it, gram first, then the ounce', () => {
  for (const q of ['altın', 'ALTIN', 'altin', 'Altın', 'gold']) assert.deepEqual(find(q).slice(0, 2), ['ALTIN', 'XAUUSD'], q);
  assert.ok(find('altın').includes('#/madenler'));          // the page is offered too
  assert.ok(find('altın').includes('ALTNY'));               // and the stock whose name begins with it, after them
  assert.ok(find('altın').indexOf('ALTNY') > find('altın').indexOf('XAUUSD'));
  assert.deepEqual(find('xau').slice(0, 2), ['ALTIN', 'XAUUSD']);
  assert.equal(find('ons')[0], 'XAUUSD');
});

test('silver, platinum and palladium', () => {
  for (const q of ['gümüş', 'gumus', 'GÜMÜŞ', 'silver']) assert.deepEqual(find(q).slice(0, 2), ['GUMUS', 'XAGUSD'], q);
  assert.deepEqual(find('platin').slice(0, 2), ['PLATIN', 'XPTUSD']);
  assert.deepEqual(find('paladyum').slice(0, 2), ['PALADYUM', 'XPDUSD']);
});

test('the dollar, the euro and the index', () => {
  for (const q of ['usd', 'USD', 'dolar', 'kur', 'döviz']) assert.equal(find(q)[0], 'USDTRY', q);
  for (const q of ['euro', 'avro', 'eur']) assert.equal(find(q)[0], 'EURTRY', q);
  for (const q of ['endeks', 'bist100', 'xu100']) assert.equal(find(q)[0], 'XU100', q);
  for (const q of ['btc', 'bitcoin']) assert.equal(find(q)[0], 'BTCUSDT', q);
});

test('a page is offered by its name', () => {
  assert.equal(find('maden')[0], '#/madenler');
  assert.equal(find('takas')[0], '#/takas');
  assert.equal(find('fon')[0], '#/fonlar');
  assert.equal(find('portföy')[0], '#/portfoy');
});

test('VİOP is found by its name, by vadeli and by opsiyon', () => {
  for (const q of ['viop', 'VİOP', 'vadeli']) assert.equal(find(q)[0], '#/viop', q);
  assert.equal(find('opsiyon')[0], '#/viop/opsiyon');
  assert.equal(find('bist30')[0], '#/viop/XU030');
  assert.equal(find('dolar vadeli')[0], '#/viop/USDTRY');
  // the new rows take nothing from the pins that were there before them
  for (const q of ['dolar', 'usd']) assert.equal(find(q)[0], 'USDTRY', q);
  assert.equal(find('endeks')[0], 'XU100');
  assert.equal(find('takas')[0], '#/takas');
  assert.equal(find('fon')[0], '#/fonlar');
  assert.equal(find('maden')[0], '#/madenler');
  assert.equal(find('portföy')[0], '#/portfoy');
});

test('stocks are found by symbol and by name, with or without Turkish letters', () => {
  assert.equal(find('is bankasi')[0], 'ISCTR');
  assert.equal(find('İŞ BANK')[0], 'ISCTR');
  assert.equal(find('usak')[0], 'USAK');
  assert.equal(find('uşak')[0], 'USAK');
  assert.equal(find('gub')[0], 'GUBRF');
  assert.deepEqual(find('zzzz'), []);
});

test('every row of the pinned list is folded text a typed word can equal', () => {
  for (const s of [...SEARCH_EXTRA, ...SEARCH_PAGES]) assert.equal(s.keys, foldTr(s.keys), s.symbol || s.href);
});

test('rows that answer equally well: the pinned instrument first, then the share that trades most', () => {
  // "is bankasi" is in the name of four listed papers; the founders' shares cost millions and hardly trade
  const q = foldTr('is bankasi');
  const list = [{ symbol: 'ISATR', volume_try: 9.9e6 }, { symbol: 'ISBTR', volume_try: 1.1e6 }, { symbol: 'ISCTR', volume_try: 7.4e9 }, { symbol: 'ISKUR', volume_try: null }]
    .map((s) => [searchScore(q, foldTr(s.symbol), foldTr('TÜRKİYE İŞ BANKASI A.Ş.'), ''), { key: s.symbol, weight: Number(s.volume_try) || 0 }]);
  assert.deepEqual(list.sort(searchOrder).map(([, r]) => r.key), ['ISCTR', 'ISATR', 'ISBTR', 'ISKUR']);
  // a better answer still leads whatever it trades; gold and FX lead a stock that answers equally well
  assert.deepEqual([[2, { key: 'big', weight: 9e9 }], [0, { key: 'exact', weight: 0 }]].sort(searchOrder).map(([, r]) => r.key), ['exact', 'big']);
  assert.deepEqual([[2, { key: 'USAK', weight: 5e8 }], [2, { key: 'USDTRY', weight: SEARCH_PINNED }]].sort(searchOrder).map(([, r]) => r.key), ['USDTRY', 'USAK']);
  // the pinned ones keep the order they are written in (gram before ounce)
  assert.deepEqual([[1, { key: 'ALTIN', weight: SEARCH_PINNED }], [1, { key: 'XAUUSD', weight: SEARCH_PINNED }]].sort(searchOrder).map(([, r]) => r.key), ['ALTIN', 'XAUUSD']);
});

test('the results box is as wide as its rows need and stays inside the top bar', () => {
  // a wide window: under the input, as wide as the input
  assert.deepEqual(searchBox(248, 420, 216, 1900), { left: 248, width: 420 });
  // the assistant open on a laptop: the input is 203px, the box is not
  assert.deepEqual(searchBox(248, 203, 216, 946), { left: 248, width: 420 });
  // a phone: the box takes the screen's width, a margin in from each edge, although the input starts at 40px
  assert.deepEqual(searchBox(40, 200, 0, 390), { left: 12, width: 366 });
  assert.deepEqual(searchBox(40, 170, 0, 360), { left: 12, width: 336 });
  // an input near the right edge: the box is moved left, not cut
  assert.deepEqual(searchBox(700, 150, 216, 946), { left: 514, width: 420 });
  // an input wider than the box wants: the box follows the input
  assert.deepEqual(searchBox(248, 600, 216, 1900), { left: 248, width: 600 });
});

test('the hint in the search box is shortened to the room it has', () => {
  const full = 'Hisse, altın, döviz ara… (THYAO, altın, dolar)', measure = (t) => t.length * 7;      // 46 letters, 24 without the examples
  assert.equal(searchHint(full, 372, measure), full);
  assert.equal(searchHint(full, 321, measure), 'Hisse, altın, döviz ara…');
  assert.equal(searchHint(full, 168, measure), 'Hisse, altın, döviz ara…');
  assert.equal(searchHint(full, 155, measure), 'Ara…');
});

const { searchWarm } = new Function(`${src.slice(from, to)}; return { searchWarm };`)();
test('the box asks for the prices of the moment only of the markets it shows rows of, once each, when not held', () => {
  const held = (...ks) => (k) => ks.includes(k);
  const rows = [{ mk: 'bist' }, { mk: 'bist' }, {}, { mk: 'instrument' }, { mk: null }];
  assert.deepEqual(searchWarm(rows, held()), ['bist', 'instrument']);       // never crypto or us when no row is theirs
  assert.deepEqual(searchWarm(rows, held('bist')), ['instrument']);
  assert.deepEqual(searchWarm([], held()), []);                              // the empty box asks for nothing
  assert.deepEqual(searchWarm([{}], held()), []);                            // a page row has no prices
});
