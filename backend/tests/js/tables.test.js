// Wide and long tables on a phone (backend/public/assets/tables.js): which edge of a table has more beyond it,
// and how much of a long list shows before "Tümünü göster". Also the phone rules app.css holds for them.
// node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const assets = path.join(__dirname, '../../public/assets');
const src = fs.readFileSync(path.join(assets, 'tables.js'), 'utf8');
const from = src.indexOf('// ---- pure: table helpers'), to = src.indexOf('// ---- end pure ----', from);
assert.ok(from > 0 && to > from, 'the pure part is marked in tables.js');
const T = new Function(`${src.slice(from, to)}; return { edges, capAt, CAP, CAP_SLACK };`)();
const css = fs.readFileSync(path.join(assets, 'app.css'), 'utf8');

test('a table that fits has no edge to show', () => {
  assert.deepEqual(T.edges(0, 304, 304), { ovf: false, left: false, right: false });
  assert.deepEqual(T.edges(0, 304, 306), { ovf: false, left: false, right: false });      // a pixel or two of rounding is not a table that scrolls
});

test('a wide table: more to the right at the start, to the left at the end, both in between', () => {
  assert.deepEqual(T.edges(0, 304, 626), { ovf: true, left: false, right: true });
  assert.deepEqual(T.edges(150, 304, 626), { ovf: true, left: true, right: true });
  assert.deepEqual(T.edges(322, 304, 626), { ovf: true, left: true, right: false });
  assert.deepEqual(T.edges(321.5, 304, 626), { ovf: true, left: true, right: false });     // a fractional scroll position at the end
});

test('a long list shows its first rows on a phone; a short one, or one only a little longer, shows whole', () => {
  assert.equal(T.capAt(0), 0);
  assert.equal(T.capAt(20), 20);
  assert.equal(T.capAt(T.CAP + T.CAP_SLACK), T.CAP + T.CAP_SLACK);      // a button for ten rows is not worth it
  assert.equal(T.capAt(T.CAP + T.CAP_SLACK + 1), T.CAP);
  assert.equal(T.capAt(120), 25);
});

test('the page loads tables.js', () => {
  const html = fs.readFileSync(path.join(__dirname, '../../public/app.html'), 'utf8');
  assert.match(html, /<script src="\/assets\/tables\.js"><\/script>/);
});

// the phone rules: the block of app.css under a given media query
const blocks = (query) => {
  const out = [];
  for (let i = css.indexOf(query); i >= 0; i = css.indexOf(query, i + 1)) {
    let depth = 0, j = css.indexOf('{', i);
    const start = j;
    for (; j < css.length; j++) { if (css[j] === '{') depth++; else if (css[j] === '}' && --depth === 0) break; }
    out.push(css.slice(start, j + 1));
  }
  return out.join('\n');
};

test('on a phone every text box is 16 px, so iOS does not zoom the page when it takes the focus', () => {
  const phone = blocks('@media (max-width: 900px)');
  for (const sel of ['.search input', '.field.sm', '.agent-input textarea', '.sym-input input', 'select', 'textarea', '.lab-editor .CodeMirror']) {
    const rule = phone.split('}').find((r) => r.includes(sel) && /font-size:\s*16px/.test(r));
    assert.ok(rule, `${sel} is 16 px on a phone`);
  }
  // and pinch-zoom stays: no maximum-scale or user-scalable=no in the page's viewport
  const html = fs.readFileSync(path.join(__dirname, '../../public/app.html'), 'utf8');
  const vp = html.match(/<meta name="viewport" content="([^"]+)"/)[1];
  assert.doesNotMatch(vp, /maximum-scale|user-scalable/);
});

test('on a phone the alarm list hangs from the top bar inside the screen, not from the bell', () => {
  const phone = blocks('@media (max-width: 900px)');
  assert.match(phone, /#bell-menu\s*\{[^}]*left:\s*max\(10px[^}]*right:\s*max\(10px[^}]*width:\s*auto/);
  assert.match(phone, /#bell-wrap\s*\{\s*position:\s*static/);
});

test('a long list stops scrolling inside the page on a phone, except a pane that sets its own height', () => {
  const phone = blocks('@media (max-width: 900px)');
  assert.match(phone, /\.tbl-wrap\.scroll:not\(\[style\*="max-height"\]\)\s*\{\s*max-height:\s*none;\s*overflow-y:\s*visible/);
});

test('tap targets grow on a touch screen only for what is tapped, not for status pills', () => {
  const touch = blocks('@media (pointer: coarse)');
  assert.match(touch, /a\.pill, button\.pill/);
  const selectors = touch.split(/[{}]/).filter((x, i) => i % 2 === 1).flatMap((x) => x.split(',').map((y) => y.trim()));
  assert.ok(!selectors.includes('.pill') && !selectors.includes('span.pill'), 'no rule for every pill');
});

test('the 72vh scroll box is lost only under the width where tables.js cuts the list short', () => {
  // a rule on the page's width (@container view) also fired on a desktop with the assistant open, where nothing cut the list
  assert.doesNotMatch(css, /@container[^{]*\{\s*\.tbl-wrap\.scroll/);
  const lost = [...css.matchAll(/@media \(([^)]+)\)\s*\{\s*\.tbl-wrap\.scroll:not/g)].map((m) => m[1]);
  assert.deepEqual(lost, ['max-width: 900px']);
  assert.match(src, /const phone = window\.matchMedia\('\(max-width: 900px\)'\)/);
});

test('the ✕ in a pill stays above the pill\'s larger hit area on a touch screen', () => {
  const touch = blocks('@media (pointer: coarse)');
  assert.match(touch, /\.pill-x\s*\{[^}]*position:\s*relative;[^}]*z-index:\s*1/);
  // the drawings list is still built as a pill holding its ✕ (draw.js)
  const draw = fs.readFileSync(path.join(assets, 'draw.js'), 'utf8');
  assert.match(draw, /<span class="pill[^>]*>[\s\S]*?<button class="pill-x" data-del/);
});

test('where .stick names the rows, the header above them sticks too, above the headers that pass under it', () => {
  assert.match(css, /table\.tbl :is\(td, th\)\.stick \{ position: sticky; left: 0/);
  assert.match(css, /tr:first-child > th\.stick \{ z-index: 3; \}/);
  // and such a table leaves the generic first-column rule, so the two never disagree
  assert.match(css, /:not\(:has\(td\[rowspan\], \.stick\)\) tr > td:first-child/);
  const world = fs.readFileSync(path.join(assets, 'world.js'), 'utf8');
  assert.match(world, /<th class="stick">Ölçü<\/th><th>Sepet<\/th>/);
  assert.match(world, /<td class="stick[^"]*" rowspan=/);
  const lab = fs.readFileSync(path.join(assets, 'lab.js'), 'utf8');
  assert.match(lab, /hm-tbl opt"><tr><th class="stick">/);
  assert.match(lab, /<tr><th class="num stick">\$\{a\}<\/th>/);
  // the saved strategies list starts with its checkboxes: no column sticks there
  assert.match(lab, /<table class="tbl no-stick"><tr><th><\/th><th>Strateji<\/th>/);
  assert.match(css, /:not\(\.no-stick\)/);
});
