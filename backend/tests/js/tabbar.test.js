// The phone's menu (backend/public/assets/tabbar.js): which four pages the tabs hold in each market, how the
// sheet groups the sidebar's sections, and when "Menü" is the lit tab. node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const assets = path.join(__dirname, '../../public/assets');
const src = fs.readFileSync(path.join(assets, 'tabbar.js'), 'utf8');
const from = src.indexOf('// ---- pure: tab bar helpers'), to = src.indexOf('// ---- end pure ----', from);
assert.ok(from > 0 && to > from, 'the pure part is marked in tabbar.js');
const T = new Function(`${src.slice(from, to)}; return { tabsFor, GROUPS, groupRoutes, activeTab };`)();

// the sections in the sidebar, in its order
const html = fs.readFileSync(path.join(__dirname, '../../public/app.html'), 'utf8');
const sidebar = [...html.slice(html.indexOf('<aside class="sidebar">'), html.indexOf('</aside>')).matchAll(/data-route="([a-z]+)"/g)].map((m) => m[1]);
const ROUTES = [...fs.readFileSync(path.join(assets, 'app.js'), 'utf8').match(/const ROUTES = \{([\s\S]*?)\};/)[1].matchAll(/(?:^|[\s,{])([a-z]+):/g)].map((m) => m[1]);

test('the tabs: KAP under Borsa İstanbul, the scan (which works in every market) under the others', () => {
  assert.deepEqual(T.tabsFor('bist'), ['piyasa', 'hisse', 'bildirimler', 'binance']);
  assert.deepEqual(T.tabsFor('crypto'), ['piyasa', 'hisse', 'tarama', 'binance']);
  assert.deepEqual(T.tabsFor('us'), ['piyasa', 'hisse', 'tarama', 'binance']);
  for (const m of ['bist', 'crypto', 'us']) for (const r of T.tabsFor(m)) assert.ok(sidebar.includes(r), `${r} is a sidebar section`);
});

test('the sheet holds every sidebar section once, in a named group', () => {
  const groups = T.groupRoutes(sidebar);
  const all = groups.flatMap((g) => g.routes);
  assert.deepEqual([...all].sort(), [...sidebar].sort());
  assert.equal(new Set(all).size, all.length);
  assert.deepEqual(groups.map((g) => g.name), ['Piyasalar', 'Analiz araçları', 'İşlem ve hesap']);
  // every grouped name is a page the router knows (a typo would silently drop a section)
  for (const g of T.GROUPS) for (const r of g.routes) assert.ok(ROUTES.includes(r), `${r} is a route`);
});

test('a section the groups do not name still shows, under the last group; an empty group is left out', () => {
  const g = T.groupRoutes(['piyasa', 'yeni', 'sistem']);
  assert.deepEqual(g, [{ name: 'Piyasalar', routes: ['piyasa'] }, { name: 'İşlem ve hesap', routes: ['sistem', 'yeni'] }]);
  assert.deepEqual(T.groupRoutes(['piyasa', 'profil']).map((x) => x.name), ['Piyasalar', 'İşlem ve hesap']);
});

test('"Menü" is lit for a page the four tabs do not hold', () => {
  const tabs = T.tabsFor('bist');
  assert.equal(T.activeTab('bildirimler', tabs), 'bildirimler');
  assert.equal(T.activeTab('fonlar', tabs), null);
  assert.equal(T.activeTab('profil', tabs), null);
  assert.equal(T.activeTab(null, tabs), null);
  assert.equal(T.activeTab('tarama', T.tabsFor('crypto')), 'tarama');
});
