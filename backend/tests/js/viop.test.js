// The VİOP page (backend/public/assets/viop.js): contracts in words and never as codes, the decimals of a price,
// what the price and the open interest did together, the leverage example, the groups of the market page, the curve,
// the roll-free index, the history ranges, the strike nearest the underlying, the stale check and the table sort; the
// option chain's summary, the nearest contract's label, the table heads, the session's wording and the narrow page.
// The browser file is an IIFE: the pure part is cut out between its two marker lines, and the texts after it (they
// need four app.js helpers, given here). node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/viop.js'), 'utf8');
const from = src.indexOf('// ---- pure:'), to = src.indexOf('// ---- end pure ----');
assert.ok(from > 0 && to > from, 'the pure part is marked in viop.js');
const NAMES = ['viopMonth', 'viopMonthShort', 'viopDay', 'viopContract', 'viopDec', 'viopNum', 'viopPrice', 'viopSizeText', 'viopOiRead', 'viopPc',
  'viopLeverage', 'viopMarginRate', 'VIOP_MARGIN', 'viopStale', 'viopGroups', 'viopCurve', 'viopRows', 'viopIndex', 'viopRange', 'viopChainRows', 'viopSort', 'VIOP_MAIN', 'VIOP_HCOLS',
  'viopWhen', 'viopNearLabel', 'viopPair', 'viopPcOi', 'viopChainSum'];
// a name the file lacks fails only the tests that use it
const pick = (names) => `return { ${names.map((n) => `${n}: typeof ${n} === 'undefined' ? undefined : ${n}`).join(', ')} };`;
const V = new Function(`${src.slice(from, to)}; ${pick(NAMES)}`)();
// the texts: from the pure part to the small pieces, with app.js's fdate, num, money and esc
const textsEnd = src.indexOf('// ------------------------------------------------------------------ small pieces');
assert.ok(textsEnd > to, 'the texts follow the pure part in viop.js');
const TEXTS = ['T_HONEST', 'T_STALE', 'T_NOTREADY', 'T_NOSPOT', 'T_UNTRADED', 'T_UNTRADED_TIP', 'T_EXPIRY_DAY', 'T_MAIN', 'T_CURVE', 'T_CURVE_USD', 'T_STOCKS',
  'T_OTHERS', 'T_OPTIONS', 'T_H_PRICE', 'T_H_INDEX', 'T_H_CARRY', 'T_H_OI', 'T_CHAIN', 'T_CHAIN_USD', 'T_CHAIN_FLEX', 'T_ADVICE', 'T_LEVERAGE', 'T_LEVERAGE_OLD', 'T_SOURCE',
  'T_CARD', 'GLOSSARY', 'LIMITS', 'HELP', 'help', 'FUT_COLS', 'OPT_COLS'];
const nf = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
const T = new Function('fdate', 'num', 'money', 'esc', `${src.slice(from, textsEnd)}; ${pick(TEXTS)}`)(
  (s) => String(s), (v, d = 2) => nf(d).format(Number(v)), (v) => `${nf(0).format(v)} ₺`, (s) => String(s ?? ''));
const css = fs.readFileSync(path.join(__dirname, '../../public/assets/app.css'), 'utf8');

const CODE = /\b(F|O|TM)_/;
// rows as GET /api/viop sends them (E2), cut short
const asset = (o) => ({ asset: 'X', trade_date: '2026-12-10', grp: 'diger', name: 'X', quote: 'TL', size: null, near_month: '2026-12', near_expiry: '2026-12-31',
  near_days: 21, near_settle: 1, near_chg: 0, fut_value_tl: 0, fut_oi: 0, fut_oi_change: 0, opt_series: 0, call_oi: 0, put_oi: 0, pc_oi: null, ...o });

test('months and days are written in Turkish', () => {
  assert.equal(V.viopMonth('2026-12'), 'Aralık 2026');
  assert.equal(V.viopMonth('2027-02'), 'Şubat 2027');
  assert.equal(V.viopMonth(null), '');
  assert.equal(V.viopMonthShort('2026-12'), 'Ara 26');
  assert.equal(V.viopDay('2026-12-11'), '11 Ara 2026');
  assert.equal(V.viopDay('2027-01-04'), '4 Oca 2027');
});

test('a contract is named in words, never by its code', () => {
  const labels = [
    V.viopContract({ code: 'F_XU0301226', contract_month: '2026-12', expiry: '2026-12-31', flex: false, adj: 0 }, 'BIST 30'),
    V.viopContract({ code: 'TM_F_USDTRY111226', contract_month: null, expiry: '2026-12-11', flex: true, adj: 0 }, 'Dolar/TL'),
    V.viopContract({ code: 'F_BIMAS0625N1', contract_month: '2025-06', expiry: '2025-06-30', flex: false, adj: 1 }, 'BIMAS'),
    V.viopContract({ code: 'F_ELCBASQ127', contract_month: null, expiry: '2026-12-30', flex: false, adj: 0 }, 'Elektrik (baz yük)'),
  ];
  assert.deepEqual(labels, ['BIST 30 · Aralık 2026', 'Dolar/TL · 11 Ara 2026 · esnek', 'BIMAS · Haziran 2025 · uyarlanmış', 'Elektrik (baz yük) · vade 30 Ara 2026']);
  for (const s of labels) assert.doesNotMatch(s, CODE, s);
});

test('a price has the decimals its market uses', () => {
  assert.equal(V.viopDec('USDTRY', 'TL', 51.974), 3);
  assert.equal(V.viopDec('XU030', 'puan', 13893), 0);
  assert.equal(V.viopDec('THYAO', 'TL', 320.55), 2);
  assert.equal(V.viopDec('XAUTRY', 'TL', 6295.2), 1);
  assert.equal(V.viopDec('EURUSD', 'USD', 1.1642), 4);
  assert.equal(V.viopDec('THYAO', 'TL', 0.4099), 4);              // a premium below one
  assert.equal(V.viopPrice('THYAO', 'TL', 320.55), '320,55 ₺');
  assert.equal(V.viopPrice('XAUUSD', 'USD', 3768.5), '$3.768,5');
  assert.equal(V.viopPrice('XU030', 'puan', 13893), '13.893');
  assert.equal(V.viopPrice('TLREF1M', 'oran', 36.49), '%36,49');
  assert.equal(V.viopPrice('USDTRY', 'TL', 51.974, false), '51,974');
  assert.equal(V.viopPrice('XU030', 'puan', null), '–');
  assert.equal(V.viopNum(null, 2), '–');
});

test('what one contract holds', () => {
  assert.equal(V.viopSizeText({ asset: 'XU030', grp: 'endeks', quote: 'puan', size: 10, near_settle: 13893 }), '13.893 × 10 TL');
  assert.equal(V.viopSizeText({ asset: 'THYAO', grp: 'pay', quote: 'TL', size: 100, near_settle: 320.55 }), '320,55 × 100 pay');
  assert.equal(V.viopSizeText({ asset: 'USDTRY', grp: 'doviz', quote: 'TL', size: 1000, near_settle: 51.974 }), '51,974 × 1.000 dolar');
  assert.equal(V.viopSizeText({ asset: 'EURTRY', grp: 'doviz', quote: 'TL', size: 1000, near_settle: 60.5 }), '60,500 × 1.000 euro');
  assert.equal(V.viopSizeText({ asset: 'XAUTRY', grp: 'maden', quote: 'TL', size: 1, near_settle: 6295.2 }), '6.295,2 × 1 gram');
  assert.equal(V.viopSizeText({ asset: 'ELCBAS', grp: 'diger', quote: 'TL', size: null, near_settle: 2500 }), '');
});

test('price and open interest together say what happened, never who bought or sold', () => {
  const said = [V.viopOiRead(0.01, 500), V.viopOiRead(0.01, -500), V.viopOiRead(-0.01, 500), V.viopOiRead(-0.01, -500)];
  assert.deepEqual(said, ['Fiyat yükselirken yeni pozisyon açıldı', 'Fiyat yükselirken pozisyon kapatıldı',
    'Fiyat düşerken yeni pozisyon açıldı', 'Fiyat düşerken pozisyon kapatıldı']);
  assert.equal(V.viopOiRead(0, 500), '');
  assert.equal(V.viopOiRead(0.01, 0), '');
  assert.equal(V.viopOiRead(null, 500), '');
  for (const s of said) assert.doesNotMatch(s, /\b(al|sat|alın|satın)\b/i, s);
});

test('the put/call ratio, or why there is none', () => {
  assert.equal(V.viopPc({ opt_series: 0, pc_oi: null }), 'opsiyonu yok');
  assert.equal(V.viopPc({ opt_series: 12, pc_oi: null }), 'oran için açık pozisyon az');
  assert.equal(V.viopPc({ opt_series: 90, pc_oi: 0.329202 }), '0,33');
});

test('the option chain sums up the chosen expiry with that expiry\'s own ratio, and says which ratio covers every expiry', () => {
  // the floors are the pipeline's (viop.PC_OI_SIDE 100, PC_OI_TOTAL 1.000)
  assert.equal(V.viopPcOi(100, 900), 9);
  assert.equal(V.viopPcOi(500, 500), 1);
  assert.equal(V.viopPcOi(1000, 100), 0.1);
  assert.equal(V.viopPcOi(500, 499), null);                           // 999 together
  assert.equal(V.viopPcOi(99, 1000), null);
  assert.equal(V.viopPcOi(900, 99), null);
  assert.equal(V.viopPcOi(400, 500), null);                           // both sides 100 or more, 900 together
  assert.equal(V.viopPcOi(50000, 0), null);
  // the 2026-12-10 bulletin: AKBNK's December expiry against AKBNK over both expiries
  const akbnk = { opt_series: 52, pc_oi: 0.527795 }, usd = { opt_series: 300, pc_oi: 0.083387 };
  assert.equal(V.viopChainSum({ call_oi: 16968, put_oi: 48382 }, akbnk, true), 'Alım AP 16.968 · satım AP 48.382 · satım/alım 2,85 (tüm vadelerde 0,53)');
  assert.equal(V.viopChainSum({ call_oi: 37296, put_oi: 4631 }, usd, true), 'Alım AP 37.296 · satım AP 4.631 · satım/alım 0,12 (tüm vadelerde 0,08)');
  // a flexible expiry with calls only has no ratio of its own
  assert.equal(V.viopChainSum({ call_oi: 50000, put_oi: 0 }, usd, true), 'Alım AP 50.000 · satım AP 0 · satım/alım oranı için açık pozisyon az (tüm vadelerde 0,08)');
  // one expiry: its ratio is the underlying's, said once; no ratio over every expiry: nothing to add
  assert.equal(V.viopChainSum({ call_oi: 5928, put_oi: 2113 }, { opt_series: 9, pc_oi: 0.356444 }, false), 'Alım AP 5.928 · satım AP 2.113 · satım/alım 0,36');
  assert.equal(V.viopChainSum({ call_oi: 156, put_oi: 12 }, { opt_series: 9, pc_oi: null }, true), 'Alım AP 156 · satım AP 12 · satım/alım oranı için açık pozisyon az');
});

test('the nearest contract is labelled by its month, or by its expiry day when it has none (electricity)', () => {
  const xu = { near_month: '2026-12', near_expiry: '2026-12-31', next_month: '2027-02', next_expiry: '2027-02-26' };
  const elc = { near_month: null, near_expiry: '2026-12-28', next_month: null, next_expiry: '2026-12-30' };
  assert.equal(V.viopNearLabel(xu), 'Yakın vade · Aralık 2026');
  assert.equal(V.viopNearLabel(elc), 'Yakın vade · 28 Ara 2026');
  assert.equal(V.viopNearLabel({}), 'Yakın vade');
  assert.equal(V.viopPair(xu), 'Aralık 2026 → Şubat 2027');
  assert.equal(V.viopPair(elc), '28 Ara 2026 → 30 Ara 2026');
  assert.equal(V.viopPair({ ...xu, next_month: null, next_expiry: null }), 'Aralık 2026');
  assert.equal(V.viopWhen(null, '2026-12-28'), '28 Ara 2026');
  for (const s of [V.viopNearLabel(elc), V.viopNearLabel({}), V.viopPair(elc), V.viopPair({})]) assert.doesNotMatch(s, /(·|→)\s*$/, s);
});

test('every table head explains itself, and the futures table\'s spread column says it is against the nearest expiry', () => {
  // pipeline viop.derive: a futures row's cal_carry is that contract against the nearest one, so from the third expiry on
  // it is not "near → next" (the head 'Vadeler arası (yıllık)', which the main table uses for the asset row's near → next)
  const last = T.FUT_COLS.at(-1);
  assert.equal(last[0], 'Yakın vadeye göre yıllık');
  assert.equal(last[1], 'vp-wide');
  assert.match(T.help(last[0]), /yakın vadeye göre/i);
  assert.ok(!T.FUT_COLS.some(([label]) => label === 'Vadeler arası (yıllık)'));
  for (const [label] of T.FUT_COLS.slice(2)) assert.ok(T.help(label), label);
  for (const [, label] of T.OPT_COLS.slice(1)) assert.ok(T.help(label) || ['İşlem gören seri', 'Alım (adet)', 'Satım (adet)', 'Alım AP', 'Satım AP'].includes(label), label);
});

test('the figures are the last session\'s, so nothing calls them today\'s', () => {
  // the page shows the as_of session: on weekends, on holidays and every weekday before 20:25 that is not today
  assert.doesNotMatch(src, /bugün(?!den)/i);                       // the glossary's "bugünden belirlenen fiyattan" is a definition
  assert.equal(T.T_UNTRADED, "Bu seansta işlem yok: uzlaşma fiyatı önceki günün ya da Borsa'nın teorik fiyatı");
  assert.equal(T.T_UNTRADED_TIP, 'bu seansta işlem yok');
  const L = V.viopLeverage(13893, 10, 0.114);
  assert.match(T.T_LEVERAGE(L, 13893, 10), /^Vadeli işlemler kaldıraçlıdır\. Son uzlaşma fiyatıyla bir BIST 30 sözleşmesi 138\.930 TL'lik/);
  const card = T.T_CARD({ asset: 'THYAO', grp: 'pay', quote: 'TL', size: 100, near_settle: 320.55, notional_tl: 32055 }, '2026-12-10');
  assert.equal(card, 'Gün sonu verisi (2026-12-10 seansı). Bir sözleşme 100 pay; son uzlaşma fiyatıyla yaklaşık 32.055 ₺. Vadeli işlemler kaldıraçlıdır; zarar yatırılan teminatı aşabilir. Yatırım tavsiyesi değildir.');
  const said = [T.T_STALE('2026-12-10'), T.T_OPTIONS({ opt_series: 2641, opt_traded: 174 }), T.T_H_PRICE(2, true), T.T_SOURCE({ url: 'u', name: 'n' }, '2026-12-10', 'x'),
    ...TEXTS.map((k) => T[k]).filter((x) => typeof x === 'string'), ...T.GLOSSARY.flat(), ...T.LIMITS, ...Object.values(T.HELP)];
  for (const s of said) assert.doesNotMatch(s, /bugün(?!den)/i, s);
});

test('a narrow page keeps the open interest in sight: the options table\'s columns and the chain\'s pill and bars', () => {
  // #/viop/opsiyon at 390 px: the name, both open interests and their ratio; the rest is .vp-wide
  assert.deepEqual(T.OPT_COLS.filter((c) => !c[2]).map((c) => c[1]), ['Dayanak', 'Alım AP', 'Satım AP', 'Satım/alım AP']);
  // the chain: the "esnek" pill is styled by app.css only (an inline style would beat the narrow rule) and becomes a ring
  // there; a bar is a share (--w) that app.css turns into a part of the cell, smaller on a narrow page, never spilling over
  assert.match(src, /<span class="pill vp-flex" title="Esnek seri">esnek<\/span>/);
  assert.doesNotMatch(src, /class="pill"[^>]*style="font-size:10\.5px/);
  assert.match(src, /<i style="--w:\$\{/);
  // the bodies of app.css's narrow-page blocks, each to its matching brace
  const narrow = [];
  for (let at = css.indexOf('@container view (max-width: 620px) {'); at >= 0; at = css.indexOf('@container view (max-width: 620px) {', at + 1)) {
    let i = css.indexOf('{', at) + 1, depth = 1;
    const start = i;
    for (; depth && i < css.length; i++) depth += css[i] === '{' ? 1 : css[i] === '}' ? -1 : 0;
    narrow.push(css.slice(start, i - 1));
  }
  const inNarrow = (re) => assert.ok(narrow.some((b) => re.test(b)), String(re));
  inNarrow(/\.vp-chain \.pill\.vp-flex \{[^}]*font-size: 0;/);
  inNarrow(/\.vp-chain \.sharebar i \{ width: calc\(var\(--w, 0\) \* 22%\); \}/);
  inNarrow(/\.vp-narrow-t \{ display: inline; \}/);
  inNarrow(/th\.vp-sh \{ white-space: normal; \}/);
  assert.match(css, /\.vp-chain \.sharebar i \{ width: calc\(var\(--w, 0\) \* 60%\); flex: 0 1 auto; \}/);
  assert.match(T.T_CHAIN_FLEX, /halka/i);
});

test('the leverage example from the BIST 30 settlement and the dated margin rate', () => {
  assert.deepEqual(V.viopLeverage(13893, 10, 0.114), { notional: 138930, margin: 15800, ratePct: 11, per1: 9 });
});

test('the box at the top of every view says the contracts are leveraged', () => {
  assert.match(T.T_HONEST, /kaldıraçlıdır/);
  assert.match(T.T_HONEST, /zarar yatırılan teminatı aşabilir/);
  // the detail page opens with the same box (and the stale line when the bulletin is late), also for an underlying without contracts
  assert.match(src, /\$\{d\.current === false \? `[^`]*<div class="gfc-honest reveal">\$\{T_HONEST\}<\/div>` : honest\(d\.as_of\)\}/);
});

test('the market page: main contracts in a fixed order, stocks by value, options by open interest', () => {
  const list = [
    asset({ asset: 'THYAO', grp: 'pay', fut_value_tl: 3.0e9, opt_series: 90, call_oi: 7020, put_oi: 2311 }),
    asset({ asset: 'XU030', grp: 'endeks', fut_value_tl: 4.7e10, opt_series: 180, call_oi: 78547, put_oi: 62160 }),
    asset({ asset: 'USDTRY', grp: 'doviz', fut_value_tl: 3.7e10, opt_series: 300, call_oi: 1e6, put_oi: 5e5 }),
    asset({ asset: 'AKBNK', grp: 'pay', fut_value_tl: 4.1e9 }),
    asset({ asset: 'XAUUSD', grp: 'maden', fut_value_tl: 1e8 }),
    asset({ asset: 'ELCBAS', grp: 'diger', fut_value_tl: 0, fut_oi: 50 }),
    asset({ asset: 'TLREF1M', grp: 'diger', fut_value_tl: 0, fut_oi: 900 }),
    asset({ asset: 'X10XB', grp: 'endeks', fut_value_tl: 2e6 }),
  ];
  const g = V.viopGroups(list);
  assert.deepEqual(g.main.map((a) => a.asset), ['XU030', 'USDTRY', 'XAUUSD']);
  assert.deepEqual(g.tiles.map((a) => a.asset), ['XU030', 'USDTRY', 'XAUUSD']);
  assert.deepEqual(g.stocks.map((a) => a.asset), ['AKBNK', 'THYAO']);
  assert.deepEqual(g.others.map((a) => a.asset), ['X10XB', 'TLREF1M', 'ELCBAS']);       // by value, then by open interest
  assert.ok(!g.others.some((a) => a.asset === 'THYAO'));
  assert.deepEqual(g.options.map((a) => a.asset), ['USDTRY', 'XU030', 'THYAO']);
  assert.deepEqual(V.viopGroups(null), { main: [], tiles: [], stocks: [], others: [], options: [] });
});

test('a curve runs from the nearest expiry, and a point without trades is marked', () => {
  const pts = V.viopCurve([
    { code: 'F_USDTRY0127', contract_month: '2027-01', expiry: '2027-01-29', days: 50, tenor: 2, settle: 53.274, volume: 14617, carry: 0.311629, cal_carry: 0.314813 },
    { code: 'F_USDTRY1227', contract_month: '2027-12', expiry: '2027-12-31', days: 386, tenor: 13, settle: 68.8, volume: 0, carry: null, cal_carry: null },
    { code: 'F_USDTRY1226', contract_month: '2026-12', expiry: '2026-12-31', days: 21, tenor: 1, settle: 51.974, volume: 71960, carry: 0.299736, cal_carry: null },
  ]);
  assert.deepEqual(pts.map((p) => p.label), ['Ara 26', 'Oca 27', 'Ara 27']);
  assert.deepEqual(pts.map((p) => p.traded), [true, true, false]);
  assert.equal(pts[0].carry, 0.299736);
  assert.equal(pts[1].cal_carry, 0.314813);
  assert.deepEqual(V.viopCurve(undefined), []);
});

test('the chained index does not jump at a roll, and a missing change counts as none', () => {
  const C = V.VIOP_HCOLS;
  assert.deepEqual(C.slice(0, 4), ['date', 'near_code', 'near_settle', 'near_chg']);
  // the API's rows: on 2026-12-01 the nearest contract became the February one, 600 points dearer
  const rows = [
    ['2026-11-27', 'F_XU0301226', 13500, 0.001, null, null, null, null, 590000, 1000, 4e10, 0.8],
    ['2026-11-28', 'F_XU0301226', 13635, 0.01, null, null, null, null, 591000, 1000, 4e10, 0.8],
    ['2026-12-01', 'F_XU0300227', 14235, 0.002, null, null, null, null, 592000, 1000, 4e10, 0.8],
    ['2026-12-02', 'F_XU0300227', 14100, null, null, null, null, null, 593000, 1000, 4e10, 0.8],
  ];
  const idx = V.viopIndex(rows, C);
  assert.equal(idx.length, 4);
  assert.equal(idx[0].value, 100);
  assert.ok(Math.abs(idx[1].value - 101) < 1e-9);
  assert.ok(Math.abs(idx[2].value - 101 * 1.002) < 1e-9);            // the roll day takes the new contract's own change, not +4,4 %
  assert.equal(idx[3].value, idx[2].value);                           // no change known: flat
  assert.equal(idx[2].date, '2026-12-01');
  // the same rows as objects
  assert.deepEqual(V.viopIndex(V.viopRows({ columns: C, rows })).map((x) => x.value), idx.map((x) => x.value));
});

test('the history ranges: 3A, 6A, 1Y and Tümü', () => {
  const rows = Array.from({ length: 300 }, (_, i) => ({ date: String(i) }));
  assert.equal(V.viopRange(rows, '3a').length, 63);
  assert.equal(V.viopRange(rows, '6a').length, 126);
  assert.equal(V.viopRange(rows, '1y').length, 252);
  assert.equal(V.viopRange(rows, 'tum').length, 300);
  assert.equal(V.viopRange(rows, '1y').at(-1).date, '299');           // the newest rows
  assert.equal(V.viopRange(rows.slice(0, 40), '1y').length, 40);
});

test('the strike nearest the underlying is marked, a tie goes to the lower strike', () => {
  const e = { expiry: '2026-12-31', strikes: [300, 310, 320, 330].map((strike) => ({ strike, call: null, put: null })) };
  assert.deepEqual(V.viopChainRows(e, 314).map((r) => r.hl), [false, true, false, false]);
  assert.deepEqual(V.viopChainRows(e, 315).map((r) => r.hl), [false, true, false, false]);
  assert.deepEqual(V.viopChainRows(e, 327).map((r) => r.hl), [false, false, false, true]);
  assert.ok(V.viopChainRows(e, null).every((r) => !r.hl));
  assert.equal(V.viopChainRows(e, 314)[1].strike, 310);
});

test('the bulletin is late only when two weekdays went by without one', () => {
  assert.equal(V.viopStale('2026-12-10', '2026-12-14'), false);     // Thursday's bulletin on Monday: Friday's is the one missing
  assert.equal(V.viopStale('2026-12-09', '2026-12-14'), true);      // Wednesday's on Monday
  assert.equal(V.viopStale('2026-12-11', '2026-12-14'), false);     // Friday's on Monday
  assert.equal(V.viopStale('2026-12-10', '2026-12-11'), false);
  assert.equal(V.viopStale(null, '2026-12-14'), false);
});

test('the hand-kept margin rate prints a TL figure for 45 days, then the leverage note says it without one', () => {
  const m = { rate: 0.114, asof: '2026-12-01' };
  assert.equal(V.viopMarginRate(m, '2026-12-01'), 0.114);
  assert.equal(V.viopMarginRate(m, '2027-01-15'), 0.114);          // 45 days on
  assert.equal(V.viopMarginRate(m, '2027-01-16'), null);           // 46: Takasbank may well have changed it
  assert.equal(V.viopMarginRate(m, '2026-11-30'), null);           // a clock before the parameter's date
  assert.equal(V.viopMarginRate({ rate: 0, asof: '2026-12-01' }, '2026-12-02'), null);
  assert.equal(V.viopMarginRate({ rate: 0.1 }, '2026-12-02'), null);
  assert.match(V.VIOP_MARGIN.asof, /^\d{4}-\d{2}-\d{2}$/);         // a date the check can read, written for the page by fdate
  assert.doesNotMatch(T.T_LEVERAGE_OLD, /\d/);                       // no figure that may be out of date
});

test('a table sorts with empty values last, whichever way', () => {
  const rows = [{ k: 'b', v: 2 }, { k: 'a', v: null }, { k: 'ç', v: 5 }, { k: 'c', v: 1 }];
  assert.deepEqual(V.viopSort(rows, 'v', -1).map((r) => r.v), [5, 2, 1, null]);
  assert.deepEqual(V.viopSort(rows, 'v', 1).map((r) => r.v), [1, 2, 5, null]);
  assert.deepEqual(V.viopSort(rows, 'k', 1).map((r) => r.k), ['a', 'b', 'c', 'ç']);      // Turkish order: c before ç
  assert.deepEqual(V.viopSort(rows, (r) => (r.v === null ? null : -r.v), 1).map((r) => r.k), ['ç', 'b', 'c', 'a']);
});
