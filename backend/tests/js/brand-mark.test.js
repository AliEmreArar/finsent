// The brand mark (public/assets/brand-mark.js): node --test backend/tests/js
// What the runtime reads from the app's answers, that no shape can pick up the page's SVG outline,
// and that the still drawings written into the pages are the ones the runtime draws.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const B = require('../../public/assets/brand-mark.js');

const root = path.join(__dirname, '..', '..');
const read = (file) => fs.readFileSync(path.join(root, file), 'utf8');
// the shapes of GET /api/market-summary and GET /api/live, with values the local copy answered on 2026-12-05
const summary = (asOf = '2026-12-04') => ({ as_of: asOf, index: Array.from({ length: 90 }, (_, i) => ({ d: '2026-0' + (1 + (i % 9)) + '-01', v: String(10000 + i * 10) + '.500000000000' })) });
const index = (bar) => ({ market: 'instrument', as_of: '2026-12-05 01:25:00', day: '2026-12-05', session: 'closed', delay_min: 15,
  rows: [{ symbol: 'XAUUSD', price: 3783.3, bar_time: '2026-12-05 01:25:00' }, { symbol: 'XU100', price: 10922.46, prev_close: 10888.2, change_pct: 0.3147, bar_time: bar }] });
const bist = (session) => ({ market: 'bist', as_of: '2026-12-07 14:45:00', day: '2026-12-07', session, delay_min: 15, rows: [{ symbol: 'THYAO', price: 317.25, bar_time: '2026-12-07 14:45:00' }] });

test('the closes are the last 20 of the summary; the live index is today only when its bar is of a later day', () => {
  const stale = B.fromApi(summary(), index('2026-12-04 18:00:00'), bist('open'));
  assert.equal(stale.closes.length, 20);
  assert.equal(stale.closes.at(-1), 10890.5);
  assert.equal(stale.open, false);                       // the day's close is in: nothing is "open", whatever the flag says
  const fresh = B.fromApi(summary(), index('2026-12-07 14:45:00'), bist('open'));
  assert.equal(fresh.closes.length, 20);
  assert.equal(fresh.closes.at(-1), 10922.46);
  assert.equal(fresh.open, true);
  assert.equal(B.fromApi(summary(), index('2026-12-07 18:00:00'), bist('closed')).open, false);
  assert.equal(B.fromApi(summary(), index('2026-12-07 14:45:00'), null).open, false);
});

test('missing or broken answers give the resting line and never throw', () => {
  for (const args of [[null, null, null], [{}, {}, {}], [{ as_of: null, index: [] }, { rows: [] }, { session: null }], [{ index: [{ v: 'x' }, { v: null }] }, { rows: [{}] }, undefined]]) {
    const data = B.fromApi(...args);
    assert.equal(data.open, false);
    const r = B.reading(data.closes);
    assert.equal(r.data, false);
    assert.equal(r.dir, null);
    assert.match(B.render({ size: 22, closes: data.closes, open: data.open }), /^<svg class="brand-mark" /);      // no state class
  }
  assert.equal(B.reading([1, 2, 3, 4]).data, false);      // fewer than five closes
});

test('today\'s direction is the last close against the one before it', () => {
  assert.equal(B.reading([10, 11, 12, 11, 12, 13]).dir, 'up');
  assert.equal(B.reading([10, 11, 12, 13, 14, 13]).dir, 'down');
  assert.equal(B.reading(['10', '11', '12', '13', '13']).dir, 'flat');
  assert.match(B.render({ size: 22, closes: [10, 11, 12, 13, 14, 13], open: true }), /class="brand-mark is-down is-open"/);
  assert.match(B.render({ size: 22, closes: [10, 11, 12, 11, 12, 13] }), /class="brand-today" fill="#35ad6e"/);
});

test('every shape names its own fill and stroke, at every size and in every state', () => {
  // app.css: svg { fill: none; stroke: currentColor; stroke-width: 1.7 }. A shape that left one out would be outlined in the text colour.
  const up = [10, 11, 12, 11, 12, 13, 12, 14], states = [{}, { closes: up }, { closes: up.slice().reverse(), open: true }, { mono: true }, { mono: 'flat' }];
  for (const size of [14, 16, 22, 32, 40, 64, 120, 256]) {
    for (const state of states) {
      const svg = B.render({ size, ...state });
      const loose = svg.replace(/<g fill="none" stroke="[^"]+"[^>]*>.*?<\/g>/g, '');       // the lit edges sit in a group that names both
      const shapes = loose.match(/<(polygon|polyline|path|rect|circle|line)\b[^>]*>/g) || [];
      assert.ok(shapes.length >= 5, `size ${size}`);
      for (const shape of shapes) assert.ok(/ fill="[^"]+"/.test(shape) && / stroke="[^"]+"/.test(shape), `size ${size}: ${shape}`);
    }
  }
});

test('the still drawings in the pages are what the runtime draws', () => {
  const m22 = B.render({ size: 22, title: '' }), m14 = B.render({ size: 14, title: '' });
  const app = read('public/app.html');
  assert.equal(app.split(`data-brand="22">${m22}</span>`).length - 1, 2, 'app.html: the sidebar and the phone top bar');
  assert.equal(app.split(`data-brand="14">${m14}</span>`).length - 1, 1, 'app.html: the assistant header');
  assert.ok(app.indexOf('/assets/brand-mark.js') < app.indexOf('/assets/app.js'), 'app.html: the runtime loads before app.js');
  assert.ok(read('src/Brand.php').includes(`public const MARK = '${m22}';`), 'Brand.php');
  // the large drawings number their gradients (bm1, bm2, ...): compare with the numbers taken out
  const plain = (s) => s.replace(/bm\d+/g, 'bm');
  assert.ok(plain(read('public/giris.html')).includes(`data-brand="120">${plain(B.render({ size: 120, title: '' }))}</span>`), 'giris.html');
  const points = (s) => (s.match(/points="[^"]+"/g) || []).join(' ');
  assert.equal(points(read('public/favicon.svg')), points(B.render({ size: 16 })), 'favicon.svg');
});
