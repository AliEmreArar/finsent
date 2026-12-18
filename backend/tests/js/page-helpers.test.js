// Small rules of the pages that are easy to get wrong and cheap to pin: how a series of close-only bars is drawn,
// how old a forecast is, what the header says after a quote, how many decimals an instrument's price has.
// node --test backend/tests/js
// app.js is a browser script, so each rule is cut out of it by its first line and the line after it, as in search.test.js.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/app.js'), 'utf8');
function cut(first, next, names) {
  const from = src.indexOf(first), to = src.indexOf(next, from + 1);
  assert.ok(from > 0 && to > from, `"${first}" is where the test looks for it`);
  return new Function(`${src.slice(from, to)}; return { ${names} };`)();
}
const { candleBars } = cut('const CLOSE_ONLY_SHARE = ', 'const OVERLAY_COLOR = ', 'candleBars');
const { weekdaysBetween, fcAge, hzName, FC_KEEP } = cut('const HZ_NAME = ', 'const fcDay = ', 'weekdaysBetween, fcAge, hzName, FC_KEEP');
const { quoteLag } = cut('const QUOTE_STALE_MIN = ', 'async function loadQuote(', 'quoteLag');
const { instDec } = cut('const instDec = ', '\n', 'instDec');
const { xTicks } = cut('const xTicks = ', '\n', 'xTicks');

const bar = (o, h, l, c) => ({ open: o, high: h, low: l, close: c });
const flat = (c) => bar(c, c, c, c);

test('a series of close-only bars is drawn from close to close; real bars in it are left alone', () => {
  // platinum futures: most days carry the settlement alone
  const rows = candleBars([flat(100), flat(104), bar(104, 108, 103, 107), flat(101), flat(101)]);
  assert.deepEqual(rows[0], { open: 100, high: 100, low: 100, close: 100, only: false });      // nothing before the first bar
  assert.deepEqual(rows[1], { open: 100, high: 104, low: 100, close: 104, only: true });       // up from the previous close
  assert.deepEqual(rows[2], { open: 104, high: 108, low: 103, close: 107, only: false });      // a bar the source filled
  assert.deepEqual(rows[3], { open: 107, high: 107, low: 101, close: 101, only: true });       // down from the previous close
  assert.deepEqual(rows[4], { open: 101, high: 101, low: 101, close: 101, only: true });       // unchanged: still one price
});

test('a few flat days in a series of real bars stay as the source gave them', () => {
  // a stock locked at its limit for a day opened there: it is not redrawn from the previous close
  const real = Array.from({ length: 9 }, (_, i) => bar(10 + i, 11 + i, 9 + i, 10.5 + i));
  const rows = candleBars([...real, flat(22)]);
  assert.ok(rows.every((r) => !r.only));
  assert.deepEqual(rows.at(-1), { open: 22, high: 22, low: 22, close: 22, only: false });
  assert.deepEqual(candleBars([flat(5)]), [{ open: 5, high: 5, low: 5, close: 5, only: false }]);
  assert.deepEqual(candleBars([]), []);
});

test('bars come as strings and with holes: a missing open is the close, high and low hold the body', () => {
  const rows = candleBars([{ open: '10.0', high: '12.0', low: '9.0', close: '11.0' }, { open: null, high: null, low: null, close: '12.5' },
    { open: '12', high: '11', low: '13', close: '12.5' }, { open: '12', high: '14', low: '11', close: '13' }]);
  assert.deepEqual(rows[1], { open: 12.5, high: 12.5, low: 12.5, close: 12.5, only: false });   // one flat bar of four: left alone
  assert.deepEqual(rows[2], { open: 12, high: 12.5, low: 12, close: 12.5, only: false });       // a high below the body is lifted to it
});

test('the age of a forecast is counted in weekdays from its close to the last price day', () => {
  assert.equal(weekdaysBetween('2026-12-04', '2026-12-04'), 0);
  assert.equal(weekdaysBetween('2026-12-03', '2026-12-04'), 1);
  assert.equal(weekdaysBetween('2026-12-04', '2026-12-07'), 1);          // Friday to Monday: the weekend is no session
  assert.equal(weekdaysBetween('2026-12-04', '2026-12-05'), 0);          // Friday to Saturday (a weekend FX row)
  assert.equal(weekdaysBetween('2026-11-06', '2026-12-04'), 20);         // the case the review found: four weeks
  assert.equal(weekdaysBetween('2026-12-04', '2026-11-06'), 0);          // a forecast newer than the prices is not old
  assert.equal(weekdaysBetween('2026-12-04 18:10:00', '2026-12-07T10:00:00'), 1);
  assert.equal(weekdaysBetween(null, '2026-12-04'), 0);
  assert.equal(weekdaysBetween('2026-12-04', undefined), 0);
});

test('a forecast of an earlier close loses "Yarın"; past a few sessions it is out of date', () => {
  assert.deepEqual(fcAge('2026-12-04', '2026-12-04'), { age: 0, old: false, asOf: '2026-12-04' });
  assert.equal(fcAge('2026-12-03', '2026-12-04').old, false);
  assert.equal(fcAge('2026-11-27', '2026-12-04').age, FC_KEEP);
  assert.equal(fcAge('2026-11-27', '2026-12-04').old, false);            // a week of sessions: still shown, with its date
  assert.equal(fcAge('2026-11-26', '2026-12-04').old, true);
  assert.equal(fcAge('2026-11-06', '2026-12-04').old, true);
  assert.equal(fcAge('2026-12-04', null).age, 0);                        // the page does not know its last price day: as before
  assert.equal(hzName(1), 'Yarın');
  assert.equal(hzName(1, 1), '1 gün');
  assert.equal(hzName(5, 3), '1 hafta');
  assert.equal(hzName(20, 0), '1 ay');
  assert.equal(hzName(10, 2), '10 gün');
});

test('a quote from a session that is over is not called 15 minutes late', () => {
  assert.equal(quoteLag('Yahoo Finance (gecikmeli)', 'bist', 16), '15 dk gecikmeli');
  assert.equal(quoteLag('Yahoo Finance (gecikmeli)', 'bist', 60 * 30), 'seans kapalı');     // Sunday, Friday night's price
  assert.equal(quoteLag('Yahoo Finance (gecikmeli)', 'us', 5), 'gecikmeli olabilir');
  assert.equal(quoteLag('Yahoo Finance', 'us', 600), 'seans kapalı');
  assert.equal(quoteLag('Binance', 'crypto', 0.2), 'canlı');
  assert.equal(quoteLag('Binance', 'crypto', 900), '');                                     // a coin has no session to be over
  assert.equal(quoteLag('Yahoo Finance', 'bist', NaN), 'seans kapalı');                     // a time that cannot be read is not called fresh
});

test('a price the server kept because the source did not answer is only the last known one', () => {
  assert.equal(quoteLag('Yahoo Finance (gecikmeli)', 'bist', 5, true), 'son bilinen');
  assert.equal(quoteLag('Binance', 'crypto', 0.2, true), 'son bilinen');
  assert.equal(quoteLag('FinSent sunucusu (15 dk\'da bir)', 'bist', 600, true), 'son bilinen');
  assert.equal(quoteLag('Yahoo Finance (gecikmeli)', 'bist', 5, false), '15 dk gecikmeli');           // stale false: as before
});

test('an instrument has one number of decimals wherever it is printed', () => {
  assert.equal(instDec('USDTRY', 50.9624), 4);
  assert.equal(instDec('EURTRY', 55.1637), 4);
  assert.equal(instDec('GUMUS', 75.572), 2);
  assert.equal(instDec('ALTIN', 6198.86), 2);
  assert.equal(instDec('XAGUSD', 9.512), 3);
  assert.equal(instDec('XAUUSD', '3783.30'), 2);
});

test('a narrow chart gets three dates along the bottom, never more than it was given', () => {
  assert.equal(xTicks(900), 6);
  assert.equal(xTicks(320), 3);
  assert.equal(xTicks(320, 4), 3);
  assert.equal(xTicks(900, 4), 4);
  assert.equal(xTicks(0), 6);          // not laid out yet: the wide answer, corrected on the first resize
});

test("BIST 100's live change is measured from the last daily close only when that close is the session before", () => {
  const { heroChange } = cut('const heroChange = ', 'async function pageMarket(', 'heroChange');
  globalThis.Live = { change: (q) => (q.change_pct == null ? null : q.change_pct / 100) };
  const idx = [{ d: '2026-12-15', v: 10000 }, { d: '2026-12-16', v: 10100 }];
  assert.ok(Math.abs(heroChange(idx, null, '2026-12-16') - 0.01) < 1e-12);                                // no live row: the last two closes
  const q = { price: 10302, change_pct: 3.02 };
  assert.ok(Math.abs(heroChange(idx, q, '2026-12-16') - 0.02) < 1e-12);                                   // from the 16th's close
  assert.ok(Math.abs(heroChange(idx, q, '2026-12-16 00:00:00') - 0.02) < 1e-12);
  assert.equal(heroChange(idx, q, '2026-12-17'), 0.0302);                // the index's row of the 17th is missing: the row's own change
  assert.equal(heroChange(idx, { price: 10302, change_pct: null }, '2026-12-17'), null);
  delete globalThis.Live;
});

test('the pair research verdict says how the same day moves together, and the opposite way when it is negative', () => {
  const { pairVerdict } = cut('const grangerP = ', 'function renderPairResearch(', 'pairVerdict');
  const TF = { '1d': 'Günlük', '60m': 'Saatlik', '15m': '15 dakika' };
  const frame = (corr) => ({ corr, coint_p: 0.4, granger_b_to_a_p: { 1: 0.3, 2: 0.2 } });
  assert.match(pairVerdict({ '1d': frame(0.82) }, TF), /^İki hissenin <b>aynı andaki<\/b> hareketleri çok güçlü biçimde birbirine bağlı\./);
  assert.match(pairVerdict({ '1d': frame(0.2) }, TF), /zayıf biçimde birbirine bağlı\./);
  assert.match(pairVerdict({ '1d': frame(0.4) }, TF), /orta düzeyde birbirine bağlı\./);
  assert.match(pairVerdict({ '1d': frame(-0.6) }, TF), /^İki hisse <b>aynı anda<\/b> güçlü biçimde ters yönde hareket ediyor\./);
  assert.match(pairVerdict({ '1d': frame(0.03) }, TF), /belirgin bir bağ yok\./);
  assert.doesNotMatch(pairVerdict({ '1d': frame(-0.6) }, TF), /birlikte hareket/);
  assert.match(pairVerdict({ '1d': frame(0.8) }, TF), /hiçbir ölçekte \(günlük\) görülmüyor/);
});

const { breadthWord, heroVolume } = (() => {
  const from = src.indexOf('const breadthWord = '), to = src.indexOf('const symLink = ', from);
  assert.ok(from > 0 && to > from, 'the index card helpers are where the test looks for them');
  const nf = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
  return new Function('num', 'money', `${src.slice(from, to)}; return { breadthWord, heroVolume };`)((v, d) => nf(d).format(v), (v) => `${nf(1).format(v / 1e9)} mr ₺`);
})();

test('the index card says its breadth and volume are the whole market, not the hundred in its heading', () => {
  assert.equal(breadthWord(628), 'Borsa geneli, 628 hisse');
  assert.equal(heroVolume(110.6e9), ' · borsa geneli işlem hacmi 110,6 mr ₺');
  assert.equal(heroVolume(0), '');
  assert.equal(heroVolume(null), '');
});

const { thinLogTicks } = cut('function thinLogTicks(', '\n// ----', 'thinLogTicks');
const { tickPct, tickPctTr } = (() => {
  const from = src.indexOf('const tickNum = '), to = src.indexOf('const tooltip = ', from);
  assert.ok(from > 0 && to > from, 'the percent ticks are where the test looks for them');
  const nf = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
  return new Function('num', `${src.slice(from, to)}; return { tickPct, tickPctTr };`)((v, d) => nf(d).format(v));
})();

test('a log axis keeps 1, 2 and 5 of each decade; over a narrow range every n-th tick', () => {
  const axis = (vals) => ({ ticks: vals.map((value) => ({ value })) });
  const wide = axis([0.6, 0.7, 0.8, 0.9, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  thinLogTicks(wide);
  assert.deepEqual(wide.ticks.map((t) => t.value), [1, 2, 5, 10]);
  const narrow = axis([1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9]);    // only 1 is a 1-2-5: thinned by step instead
  thinLogTicks(narrow);
  assert.deepEqual(narrow.ticks.map((t) => t.value), [1, 1.2, 1.4, 1.6, 1.8]);
  const few = axis([1, 2, 3]);
  thinLogTicks(few);
  assert.equal(few.ticks.length, 3);                                        // short enough already
});

test('percent ticks are written the Turkish way, with only the decimals they need', () => {
  assert.deepEqual([5, -10, 2.5, 0.1 + 0.2, 1.25, 0].map(tickPct), ['5%', '-10%', '2,5%', '0,3%', '1,25%', '0%']);
  // the Lab's axes put the sign in front, as its tooltips and figures do
  assert.deepEqual([5, -10, 2.5].map(tickPctTr), ['%5', '%-10', '%2,5']);
});

const { patternRecord, supportedButton } = (() => {
  const from = src.indexOf('const DIR = { bullish:'), to = src.indexOf('function patternDetail(', from);
  assert.ok(from > 0 && to > from, 'patternRecord is where the test looks for it');
  const nf = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
  const num = (v, d = 2) => nf(d).format(v);
  const pct = (v, d = 2) => `${v > 0 ? '+' : ''}${nf(d).format(v * 100)}%`;
  return new Function('num', 'pct', `${src.slice(from, to)}; return { patternRecord, supportedButton };`)(num, pct);
})();

test('a pattern keeps its green or red arrow only where its own past backs the label', () => {
  const track = { min_strength: 0.5, rows: {
    'volume_spike|bearish': { n: 756, ex5: -0.036, t5: -7.5, verdict: 'agrees' },
    'hammer|bullish': { n: 3073, ex5: 0.0033, t5: 1.2, verdict: 'none' },
    'rsi_overbought|bearish': { n: 1204, ex5: 0.008, t5: 2.6, verdict: 'reversed' } } };
  const backed = patternRecord(track, 'volume_spike', 'bearish');
  assert.deepEqual([backed.cls, backed.icon, backed.tag, backed.rank], ['neg', '▼', '', 0]);
  assert.equal(backed.line, 'Geçmişte 5 günde ortalama hisseye göre -3,6% (756 sinyal)');
  assert.equal(backed.short, 'ort. hisseye göre 5 günde -3,6%');                 // the short form names the baseline too
  assert.equal(backed.word, 'Düşüş');
  const idle = patternRecord(track, 'hammer', 'bullish');
  assert.deepEqual([idle.cls, idle.icon, idle.tag, idle.label, idle.rank], ['neu', '•', 'yön kanıtı yok', 'Yükseliş', 1]);
  assert.equal(idle.word, '');                    // no "Yükseliş" beside a neutral dot and a pill saying there is no evidence
  assert.match(idle.line, /\+0,3% \(3\.073 sinyal\)$/);
  const wrong = patternRecord(track, 'rsi_overbought', 'bearish');
  assert.deepEqual([wrong.cls, wrong.tag, wrong.rank], ['neu', 'geçmişte ters yönde', 2]);
  const unmeasured = patternRecord(track, 'golden_cross', 'bullish');             // not in the study: no arrow is claimed for it
  assert.deepEqual([unmeasured.cls, unmeasured.tag, unmeasured.line], ['neu', 'yön kanıtı yok', '']);
  assert.deepEqual([patternRecord(track, 'doji', 'neutral').cls, patternRecord(track, 'doji', 'neutral').tag], ['neu', '']);
  // before the study first runs nothing is claimed either way: the labels are shown as they were
  assert.deepEqual([patternRecord(null, 'hammer', 'bullish').cls, patternRecord(null, 'hammer', 'bullish').tag, patternRecord(null, 'hammer', 'bullish').word], ['pos', '', 'Yükseliş']);
});

test('a signal weaker than the record measured is not given its verdict', () => {
  const track = { min_strength: 0.5, rows: { 'volume_spike|bearish': { n: 756, ex5: -0.036, t5: -7.5, verdict: 'agrees' } } };
  const weak = patternRecord(track, 'volume_spike', 'bearish', 0.3);
  assert.deepEqual([weak.cls, weak.tag, weak.word, weak.short, weak.rank], ['neu', 'yön kanıtı yok', '', '', 1]);
  assert.match(weak.line, /yalnızca güçlü sinyaller/);
  assert.equal(patternRecord(track, 'volume_spike', 'bearish', 0.5).cls, 'neg');           // at the threshold: measured
  assert.equal(patternRecord(track, 'volume_spike', 'bearish', '0.80').cls, 'neg');        // as the API sends it
  assert.equal(patternRecord(track, 'volume_spike', 'bearish').cls, 'neg');                // the evidence table gives none
});

test('the default filter button does not claim a record before there is one', () => {
  const [on, onTitle] = supportedButton({ rows: {} });
  const [off, offTitle] = supportedButton(null);
  assert.equal(on, 'Yönü tutanlar');
  assert.match(onTitle, /etiketinin yönünde/);
  assert.equal(off, 'Yön bildirenler');
  assert.doesNotMatch(offTitle, /sonuç vermiş/);
  assert.match(offTitle, /henüz yok/);
});

// ---- the stock page's forecast card (v3) and section tabs
// the card's words use the page's number and escape helpers (esc, nf, num): cut out with them
const fcSrc = (first, next) => src.slice(src.indexOf(first), src.indexOf(next, src.indexOf(first) + 1));
const { fcNoEdge, yearFrom, fcModelLine } = new Function(
  `${fcSrc('const esc = ', 'const pct = ')}; ${fcSrc('const FC_EDGE = ', 'function renderForecastV3(')}; return { fcNoEdge, yearFrom, fcModelLine };`)();
const { stockSections, sectionFor } = cut('const ST_SECTIONS = ', '// A strip of section tabs', 'stockSections, sectionFor');

test('a middle decile, or a bucket that beat the index as often as all stocks, is said to have no edge', () => {
  const h = (decile, beat, base = 0.4531) => ({ decile, base_beat: base, bucket: { beat } });
  assert.equal(fcNoEdge(h(6, 0.4578)), true);          // the live THYAO case: 45.8 % against 45.3 %
  assert.equal(fcNoEdge(h(4, 0.60)), true);            // deciles 4-7 always
  assert.equal(fcNoEdge(h(10, 0.5058)), false);        // the top decile beat it clearly
  assert.equal(fcNoEdge(h(2, 0.44)), true);            // an outer decile that barely differs
  assert.equal(fcNoEdge(h(1, 0.3891)), false);
  assert.equal(fcNoEdge({ decile: 9, base_beat: 0.45 }), true);      // no bucket: nothing to claim
});

test('the reliability is the model\'s, said once and in words, never as a verdict on the stock', () => {
  const s = fcModelLine([{ days: 5, reliability: 'güçlü', ic: 0.0988, ic_years: 2024 }, { days: 20, reliability: 'orta', ic: 0.04, ic_years: 2024 }]);
  assert.match(s, /^Modelin tüm hisselerdeki başarısı \(2024'ten beri/);
  assert.match(s, /1 hafta tutarlı \(sıra korelasyonu 0,10\) · 1 ay kısmen tutarlı \(sıra korelasyonu 0,04\)/);
  assert.match(s, /Bu hisseye özel bir güven ölçüsü değil/);
  assert.doesNotMatch(s, /Güvenilirlik: iyi/);
  assert.equal(fcModelLine([]), '');
});

test('a year takes the ablative its last spoken word asks for', () => {
  assert.deepEqual([2020, 2021, 2023, 2024, 2026, 2030, 2040, 2000].map(yearFrom),
    ["2020'den", "2021'den", "2023'ten", "2024'ten", "2026'dan", "2030'dan", "2040'tan", "2000'den"]);
  // every round ten: on, yirmi, otuz, kırk, elli, altmış, yetmiş, seksen, doksan
  assert.deepEqual([2010, 2050, 2060, 2070, 2080, 2090, 1900].map(yearFrom),
    ["2010'dan", "2050'den", "2060'tan", "2070'ten", "2080'den", "2090'dan", "1900'den"]);
});

test('the section tabs are the page\'s own: a section that is not there gets no tab', () => {
  const on = (...ids) => (id) => ids.includes(id);
  // a BIST stock
  assert.deepEqual(stockSections(on('px-card', 'st-sum', 'fc-card', 'mb-card', 'tk-card', 'akd-card', 'fh-card', 'fin-card', 'st-talk', 'kap-card')).map((s) => s.label),
    ['Grafik', 'Özet', 'Tahmin', 'Takas/AKD', 'Fonlar', 'Finansallar', 'Yorum', 'KAP']);
  // takas gone (no data), AKD stays: the tab leads to AKD
  assert.equal(stockSections(on('akd-card')).find((s) => s.label === 'Takas/AKD').id, 'akd-card');
  // gold: its own forecast and analysis cards
  assert.deepEqual(stockSections(on('px-card', 'st-sum', 'gfc-card', 'gold-card', 'vp-card')).map((s) => [s.label, s.id]),
    [['Grafik', 'px-card'], ['Özet', 'st-sum'], ['Tahmin', 'gfc-card'], ['Analiz', 'gold-card'], ['VİOP', 'vp-card']]);
});

test('a tab whose card removed itself on the way leads to the next section still on the page', () => {
  const secs = ['px-card', 'fc-card', 'tk-card', 'fh-card', 'fin-card'].map((id) => ({ id }));
  const alive = (...gone) => (s) => !gone.includes(s.id);
  assert.equal(sectionFor(secs, 3, alive()).id, 'fh-card');
  assert.equal(sectionFor(secs, 3, alive('fh-card')).id, 'fin-card');              // no funds: on to the financials
  assert.equal(sectionFor(secs, 4, alive('fin-card')).id, 'fh-card');             // the last one gone: the nearest above
  assert.equal(sectionFor(secs, 2, alive('tk-card', 'fh-card')).id, 'fin-card');
  assert.equal(sectionFor([], 0, alive()), null);
});
