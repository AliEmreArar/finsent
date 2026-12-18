// FinSent - the phone's menu (<= 900 px): five fixed tabs at the bottom and a sheet with every section.
// The sidebar stays the one list of sections: its links (hidden ones for another market, the address of
// the pair page, the "Hisse"/"Coin" label, the .nav-n marks share.js puts on them) are read from it each time,
// so this file only places them. app.js calls Tabbar.sync() after it changed the sidebar (route, market).
(function () {
  'use strict';

  // ---- pure: tab bar helpers (backend/tests/js/tabbar.test.js) ----
  // The four page tabs. KAP is Borsa İstanbul's; under another market its place goes to the scan, which works in all three.
  const tabsFor = (market) => ['piyasa', 'hisse', market === 'bist' ? 'bildirimler' : 'tarama', 'binance'];
  // The sheet's groups, in the order a phone shows them. A section missing here still shows, under the last group.
  const GROUPS = [
    { name: 'Piyasalar', routes: ['piyasa', 'hisse', 'cift', 'madenler', 'fonlar', 'viop'] },
    { name: 'Analiz araçları', routes: ['bildirimler', 'sinyaller', 'model', 'takas', 'akd', 'tarama', 'tarayici', 'analiz'] },
    { name: 'İşlem ve hesap', routes: ['strateji', 'portfoy', 'binance', 'profil', 'sistem'] },      // one row: Sistem alone would take a heading and a row
  ];
  // routes: the sections in the sidebar's order -> [{ name, routes }] without empty groups
  const groupRoutes = (routes) => {
    const known = new Set(GROUPS.flatMap((g) => g.routes));
    const out = GROUPS.map((g) => ({ name: g.name, routes: g.routes.filter((r) => routes.includes(r)) }));
    out[out.length - 1].routes.push(...routes.filter((r) => !known.has(r)));
    return out.filter((g) => g.routes.length);
  };
  // which tab is lit: the page's own, or "Menü" (null) for a page the four tabs do not have
  const activeTab = (route, tabs) => (tabs.includes(route) ? route : null);
  // ---- end pure ----

  const bar = document.getElementById('tabbar');
  const sheet = document.getElementById('menu-sheet');
  if (!bar || !sheet) return;
  const menuBtn = document.getElementById('tab-menu');
  const body = document.getElementById('menu-sheet-body');
  const panel = sheet.querySelector('.sheet-panel');
  const side = (route) => document.querySelector(`.sidebar nav a[data-route="${route}"]`);
  const market = () => (typeof MARKET === 'string' ? MARKET : 'bist');
  const current = () => document.querySelector('.sidebar nav a.active')?.dataset.route
    || (/^#\/profil(\/|$)/.test(location.hash) ? 'profil' : null);
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const PROFILE_ICON = '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21c.8-4 4-6 8-6s7.2 2 8 6"/></svg>';
  // the profile exists on a shared copy for a signed-in person: share.js shows its button in the header then
  const hasProfile = () => { const w = document.getElementById('who-wrap'); return !!w && !w.hidden; };

  function sync() {
    const tabs = tabsFor(market());
    const links = bar.querySelectorAll('a.tab');
    tabs.forEach((r, i) => {
      const a = links[i], src = side(r);
      if (!a || !src) return;
      if (a.dataset.tab !== r) { a.dataset.tab = r; a.querySelector('svg').outerHTML = src.querySelector('svg').outerHTML; }
      a.href = src.getAttribute('href');
      a.querySelector('span').textContent = src.querySelector('span').textContent;
    });
    const on = isOpen() ? null : activeTab(current(), tabs);      // an open sheet: "Menü" alone is lit
    links.forEach((a) => { a.classList.toggle('active', a.dataset.tab === on); a.toggleAttribute('aria-current', a.dataset.tab === on); });
    menuBtn.classList.toggle('active', on === null);
    // a mark on a section the tabs do not show (people waiting on the Sistem page) is shown on "Menü"
    const marked = [...document.querySelectorAll('.sidebar nav a:not([hidden]) .nav-n.on')].some((n) => !tabs.includes(n.closest('a').dataset.route));
    menuBtn.classList.toggle('marked', marked);
    if (isOpen()) build();
  }

  function build() {
    const here = current(), m = market();
    const routes = [...document.querySelectorAll('.sidebar nav a')].filter((a) => !a.hidden).map((a) => a.dataset.route);
    if (hasProfile()) routes.push('profil');
    const item = (r) => {
      const a = side(r);
      const href = a ? a.getAttribute('href') : '#/profil', label = a ? a.querySelector('span').textContent : 'Profil';
      const n = a?.querySelector('.nav-n.on')?.textContent;
      return `<a class="sheet-item${r === here ? ' active' : ''}" href="${esc(href)}"${r === here ? ' aria-current="page"' : ''}${a?.title ? ` title="${esc(a.title)}"` : ''}>`
        + `<span class="sheet-ico">${a ? a.querySelector('svg').outerHTML : PROFILE_ICON}${n ? `<b class="sheet-n">${esc(n)}</b>` : ''}</span><span class="sheet-l">${esc(label)}</span></a>`;
    };
    const seg = [...document.querySelectorAll('#market-seg button')].map((b) =>
      `<button type="button" data-m="${esc(b.dataset.m)}" class="${b.dataset.m === m ? 'on' : ''}" aria-pressed="${b.dataset.m === m}">${esc(b.textContent)}</button>`).join('');
    const foot = ['llm-status', 'llm-quota'].map((id) => document.getElementById(id)?.innerHTML || '').filter(Boolean).join('<br>');
    body.innerHTML = `<div class="sheet-sec"><div class="sheet-h">Piyasa</div><div class="seg sheet-seg" role="group" aria-label="Piyasa">${seg}</div></div>`
      + groupRoutes(routes).map((g) => `<div class="sheet-sec"><div class="sheet-h">${esc(g.name)}</div><div class="sheet-grid">${g.routes.map(item).join('')}</div></div>`).join('')
      + (foot ? `<div class="sheet-foot">${foot}</div>` : '');
  }

  // Opening pushes a history entry, so the phone's back button closes the sheet instead of leaving the page.
  // Whatever closes it goes back over that entry first; a section picked in it is opened after (`then`), so
  // the entry never stays behind between two pages.
  let then = null;
  const isOpen = () => sheet.classList.contains('open');
  function open() {
    if (isOpen()) return;
    sheet.classList.add('open'); sheet.setAttribute('aria-hidden', 'false');
    menuBtn.setAttribute('aria-expanded', 'true');
    sync();                                              // draws the sheet's list
    document.documentElement.classList.add('sheet-open');
    history.pushState({ finsentSheet: 1 }, '');
    panel.focus({ preventScroll: true });
  }
  function hide() {
    if (!isOpen()) return;
    sheet.classList.remove('open'); sheet.setAttribute('aria-hidden', 'true');
    menuBtn.setAttribute('aria-expanded', 'false');
    document.documentElement.classList.remove('sheet-open');
    panel.style.transform = '';
    sync();
  }
  function close(next = null) {
    then = next;
    if (history.state && history.state.finsentSheet) history.back(); else { hide(); run(); }
  }
  const run = () => { const f = then; then = null; if (f) f(); };
  window.addEventListener('popstate', () => { if (isOpen()) { hide(); run(); } });
  window.addEventListener('hashchange', hide);           // something else changed the page (the assistant, a link): the sheet goes
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && isOpen()) { e.preventDefault(); close(); menuBtn.focus(); } });

  menuBtn.onclick = () => (isOpen() ? close() : open());
  sheet.addEventListener('click', (e) => {
    if (e.target.closest('[data-close]')) { close(); return; }
    const mk = e.target.closest('.sheet-seg button');
    if (mk) { const to = mk.dataset.m; close(() => setMarket(to)); return; }     // as in the sidebar: the market's main page
    const a = e.target.closest('a.sheet-item');
    if (a) { e.preventDefault(); const to = a.getAttribute('href'); close(() => { if (location.hash !== to) location.hash = to; }); }
  });
  bar.addEventListener('click', (e) => {
    const a = e.target.closest('a.tab');
    if (!a) return;
    const to = a.getAttribute('href');
    if (isOpen()) { e.preventDefault(); close(() => { if (location.hash !== to) location.hash = to; }); return; }     // past the sheet's history entry first
    // the tab of the page on screen takes it back to its top (what phone apps do)
    if (a.classList.contains('active') && location.hash === to) { e.preventDefault(); window.scrollTo({ top: 0, behavior: 'smooth' }); }
  });

  // pulled down by its top (or anywhere while its list is at the top), the sheet follows the finger and closes past 80 px
  let y0 = null, dy = 0;
  panel.addEventListener('touchstart', (e) => {
    y0 = (body.scrollTop <= 0 || e.target.closest('.sheet-grip')) ? e.touches[0].clientY : null; dy = 0;
  }, { passive: true });
  panel.addEventListener('touchmove', (e) => {
    if (y0 === null) return;
    dy = Math.max(0, e.touches[0].clientY - y0);
    panel.style.transition = 'none'; panel.style.transform = dy ? `translateY(${dy}px)` : '';
  }, { passive: true });
  panel.addEventListener('touchend', () => {
    if (y0 === null) return;
    panel.style.transition = '';
    if (dy > 80) close(); else panel.style.transform = '';
    y0 = null;
  });

  window.Tabbar = { sync, open, close };
})();
