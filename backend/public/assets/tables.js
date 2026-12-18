// FinSent - wide and long tables on a narrow screen. Every page writes its tables into a .tbl-wrap that scrolls
// sideways; on a phone most of them are wider than the card, and nothing said so: the columns past the edge
// (a position's K/Z, a fund's returns) looked missing, and a number cut by the edge was misread. This file watches
// for those wrappers wherever a page puts them and marks each with the edges it has more table beyond (app.css
// fades that edge and keeps the first column in sight). On a phone it also cuts a long list (.tbl-wrap.scroll,
// which no longer scrolls inside the page there) to its first rows, with a button for the rest.
(function () {
  'use strict';

  // ---- pure: table helpers (backend/tests/js/tables.test.js) ----
  // A wrapper's scroll metrics -> is it wider than its box, is there more table to the left / to the right.
  // Two pixels of slack: a fractional width scrolls by a pixel without hiding anything.
  const edges = (scrollLeft, clientWidth, scrollWidth) => {
    const ovf = scrollWidth > clientWidth + 2;
    return { ovf, left: ovf && scrollLeft > 2, right: ovf && scrollLeft + clientWidth < scrollWidth - 2 };
  };
  // How many of a list's rows a phone shows first: a short list whole; a long one its first 25. A list only a few
  // rows longer than that is shown whole too: a button that would bring three more rows is worse than the rows.
  const CAP = 25, CAP_SLACK = 10;
  const capAt = (rows) => (rows > CAP + CAP_SLACK ? CAP : rows);
  // ---- end pure ----

  const phone = window.matchMedia('(max-width: 900px)');
  const wired = new WeakSet();
  const opened = new WeakSet();      // boxes whose list the user opened in full: a list redrawn there (sorted, searched) stays whole

  const mark = (wrap) => {
    const e = edges(wrap.scrollLeft, wrap.clientWidth, wrap.scrollWidth);
    wrap.classList.toggle('ovf', e.ovf);
    wrap.classList.toggle('ovf-l', e.left);
    wrap.classList.toggle('ovf-r', e.right);
  };
  // marks are read in the next frame, once for all the changes of this one (a live price ticks in many cells at once)
  const due = new Set();
  let frame = 0;
  const later = (wrap) => {
    due.add(wrap);
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; due.forEach((w) => w.isConnected && mark(w)); due.clear(); });
  };
  // the box changes width without a change in the table: the window turns, the assistant opens beside the page
  const ro = 'ResizeObserver' in window ? new ResizeObserver((list) => list.forEach((x) => later(x.target))) : null;

  // a long list on a phone: its first rows and "Tümünü göster (N)". Only the lists that had their own scroll box
  // (.tbl-wrap.scroll); one that keeps a set height (style="max-height", a short history) still scrolls inside it.
  const cap = (wrap) => {
    if (!phone.matches || !wrap.matches('.tbl-wrap.scroll') || /max-height/.test(wrap.getAttribute('style') || '')) return;
    const box = wrap.parentElement;
    if (!box || opened.has(box)) return;
    const rows = [...wrap.querySelectorAll('tr')].filter((r) => r.querySelector('td'));
    const n = capAt(rows.length);
    if (n >= rows.length) return;
    rows.slice(n).forEach((r) => r.classList.add('cap-x'));
    const more = document.createElement('button');
    more.type = 'button';
    more.className = 'btn sm tbl-more';
    more.textContent = `Tümünü göster (${rows.length.toLocaleString('tr-TR')})`;
    more.onclick = () => {
      opened.add(box);
      wrap.querySelectorAll('tr.cap-x').forEach((r) => r.classList.remove('cap-x'));
      more.remove();
    };
    wrap.after(more);
  };

  const wire = (wrap) => {
    if (wired.has(wrap)) return;
    wired.add(wrap);
    cap(wrap);
    wrap.addEventListener('scroll', () => later(wrap), { passive: true });
    if (ro) ro.observe(wrap);
    later(wrap);
  };
  const each = (node, fn) => {
    if (node.nodeType !== 1) return;
    if (node.matches('.tbl-wrap')) fn(node);
    node.querySelectorAll('.tbl-wrap').forEach(fn);
  };
  // the pages write their tables with innerHTML whenever data arrives: look at what was added and removed, not at the whole page
  new MutationObserver((list) => {
    for (const m of list) {
      m.addedNodes.forEach((n) => each(n, wire));
      if (ro) m.removedNodes.forEach((n) => each(n, (w) => ro.unobserve(w)));
      // rows or cells redrawn inside a wrapper that stays: the table may have grown or shrunk
      const host = m.target.nodeType === 1 ? m.target : m.target.parentElement;
      const w = host && host.closest('.tbl-wrap');
      if (w && wired.has(w)) later(w);
    }
  }).observe(document.body, { childList: true, subtree: true, characterData: true });
  each(document.body, wire);
  // the web font arrives after the first tables are drawn and makes every column a little wider
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => document.querySelectorAll('.tbl-wrap').forEach(later));
})();
