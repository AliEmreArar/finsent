// The financial statements card (backend/public/assets/financials.js): which columns a statement
// gets, how a quarter is made from cumulative filings, which rows are shown, and how amounts are
// written. The browser file is an IIFE: the pure part is cut out between its two marker lines.
// node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../../public/assets/financials.js'), 'utf8');
const from = src.indexOf('// ---- pure:'), to = src.indexOf('// ---- end pure ----');
assert.ok(from > 0 && to > from, 'the pure part is marked in financials.js');
const { finColumns, finRows, finUnit, finCell, finLabel } = new Function(`${src.slice(from, to)}; return { finColumns, finRows, finUnit, finCell, finLabel };`)();

// a company's filings as the API sends them, newest first: sales (3C) cumulative, assets (1BL) at the period end
const P = (period, months, fy, items) => ({ period, months, fiscal_year: fy, period_end: `${period}-28`, items });
const periods = [
  P('2026-09', 9, 2026, { '3C': 981, '1BL': 2583 }),
  P('2026-06', 6, 2026, { '3C': 585, '1BL': 2360, '3X': 5 }),
  P('2026-03', 3, 2026, { '3C': 258, '1BL': 2158 }),
  P('2025-12', 12, 2025, { '3C': 1188, '1BL': 2482 }),
  P('2025-09', 9, 2025, { '3C': 900, '1BL': 1794 }),
];

test('a cumulative statement is shown quarter by quarter: each filing less the one before it in the same year', () => {
  const cols = finColumns(periods, 'is', 'q');
  assert.deepEqual(cols.map((c) => c.label), ['Eyl 2026', 'Haz 2026', 'Mar 2026', 'Ara 2025', 'Eyl 2025']);
  assert.equal(cols[0].items['3C'], 396);                        // nine months less six
  assert.equal(cols[1].items['3C'], 327);
  assert.equal(cols[2].items['3C'], 258);                        // the first quarter is its own
  assert.equal(cols[3].items['3C'], 288);                        // the fourth: the year less nine months
  assert.equal(cols[0].items['3X'], -5);                         // a line the newer filing left out is zero there
  assert.equal(cols[4].items, null);                             // six months of 2025 are not there: no quarter
  assert.equal(cols[2].derived, false);
  assert.equal(cols[0].derived, true);
});

test('the balance sheet is a position, the yearly view takes the fiscal years only', () => {
  assert.equal(finColumns(periods, 'bs', 'q')[0].items['1BL'], 2583);
  const years = finColumns(periods, 'is', 'y');
  assert.deepEqual(years.map((c) => [c.label, c.items['3C']]), [['2025', 1188]]);
  assert.equal(finColumns(periods, 'is', 'q', 2).length, 2);
  assert.equal(finLabel({ period_end: '2026-09-26', fiscal_year: 2026 }, 'q'), 'Eyl 2026');
  assert.equal(finLabel({ period_end: '2025-12-27', fiscal_year: 2026 }, 'y'), '2026');      // a fiscal year named after the year it ends in
});

test('only the rows of the statement with a figure somewhere are shown', () => {
  const lines = [{ code: '1BL', statement: 'bs', depth: 0, label: 'TOPLAM VARLIKLAR' }, { code: '3C', statement: 'is', depth: 0, label: 'Satış Gelirleri' },
    { code: '3Y', statement: 'is', depth: 1, label: 'Boş kalem' }];
  const rows = finRows(lines, finColumns(periods, 'is', 'q'), 'is');
  assert.deepEqual(rows.map((r) => r.code), ['3C']);
  assert.deepEqual(rows[0].values, [396, 327, 258, 288, null]);
});

test('amounts are written in one unit for the table, a share figure as it is', () => {
  assert.deepEqual(finUnit([2_583_379_000_000, -5, null]), { div: 1e6, name: 'milyon', dec: 0 });
  assert.deepEqual(finUnit([2_140_740_593]), { div: 1e6, name: 'milyon', dec: 1 });
  assert.deepEqual(finUnit([3_500_000]), { div: 1e3, name: 'bin', dec: 0 });
  assert.deepEqual(finUnit([]), { div: 1, name: '', dec: 0 });
  const m = finUnit([2_583_379_000_000]);
  assert.equal(finCell(2_583_379_000_000, m, '1BL'), '2.583.379');
  assert.equal(finCell(-628_610_592, finUnit([2_140_740_593]), '3L'), '-628,6');
  assert.equal(finCell(400_000, m, '3C'), '0');                  // not "-0"
  assert.equal(finCell(-400_000, m, '3C'), '0');
  assert.equal(finCell(58, m, '3ZD'), '58,00');                  // earnings per share: liras, not millions
  assert.equal(finCell(null, m, '3C'), '–');
});
