// FinSent - the symbols a person follows and the alerts they set by hand.
//
//  * Watch: the star on the stock / coin page adds a symbol to "Takip listem" or takes it out; the market pages show the
//    list as a card with the live price of each row (the daily close until a live price of a later day is there). The
//    list is kept on the server in the person's own rows (GET/POST /api/watchlist), so it is the same on every device.
//  * AlertForm: "Alarm kur" on the stock page (and the bell of each watchlist row) opens a small form: price above or
//    below, the day's move up or down, RSI above or below, starting 5% away from the current price. It posts to /api/alerts,
//    the same door the assistant uses, and the bell menu (agent.js) lists and deletes what was set.
//
// Uses app.js's globals (api, esc, px, chg, toast, Live, MONTHS); loaded after it.
(function () {
  'use strict';

  // ---- pure: watchlist and alert form helpers (backend/tests/js/watchlist.test.js) ----
  // A level as people type it: "310,5", "310.5", "1.330,50" and "1330.5" are all numbers; null when it is none.
  // With both marks the comma is the decimal one (Turkish); a comma alone is the decimal mark. A dot alone is the
  // decimal mark too ("310.5"), except in "1.330" or "100.000": dots that split the digits into groups of three are the
  // Turkish thousands mark, the way the app itself prints prices. `near` (the price now, when known) settles that one
  // case by magnitude: for a coin at 1,45 "1.500" is a dollar and a half, not fifteen hundred.
  const parseLevel = (text, near = null) => {
    let s = String(text ?? '').trim().replace(/\s/g, '').replace(/^[%$₺]+|[%$₺]+$/g, '');
    if (s.includes(',') && s.includes('.')) s = s.replace(/\./g, '').replace(',', '.');
    else if (s.includes(',')) s = s.replace(',', '.');
    else if (/^[+-]?[1-9]\d{0,2}(\.\d{3})+$/.test(s)) {
      const grouped = Number(s.replace(/\./g, '')), n = Number(near);
      // two or more dots can only be grouping; one is read as a decimal only when that is far nearer the price now
      const dec = (s.match(/\./g) || []).length === 1 ? Math.abs(Number(s)) : NaN;
      const off = (v) => Math.abs(Math.log(v / n));
      s = n > 0 && dec > 0 && off(dec) < off(Math.abs(grouped)) ? s : s.replace(/\./g, '');
    }
    if (!/^[+-]?(\d+\.?\d*|\.\d+)$/.test(s)) return null;
    const v = Number(s);
    return Number.isFinite(v) ? v : null;
  };
  // the alert kinds the form offers, in the words of the bell menu, and what each is measured in
  const KINDS = [
    { kind: 'price_above', label: 'Fiyat şunun üstüne çıkarsa', unit: 'price' },
    { kind: 'price_below', label: 'Fiyat şunun altına inerse', unit: 'price' },
    { kind: 'change_above', label: 'Günlük artış şu yüzdeyi geçerse', unit: 'pct' },
    { kind: 'change_below', label: 'Günlük düşüş şu yüzdeyi geçerse', unit: 'pct' },
    { kind: 'rsi_above', label: 'RSI şunun üstüne çıkarsa', unit: 'rsi' },
    { kind: 'rsi_below', label: 'RSI şunun altına inerse', unit: 'rsi' },
  ];
  // The value the form starts from: 5% above or below the price now for a price alert (the price itself would fire on
  // the next tick, an alert nobody meant to set), a move of 5% for a day's change, the usual 70 / 30 for RSI.
  const defaultLevel = (kind, price) => {
    if (kind.startsWith('change')) return 5;
    if (kind === 'rsi_above') return 70;
    if (kind === 'rsi_below') return 30;
    const p = Number(price) * (kind === 'price_above' ? 1.05 : 0.95);
    if (!(p > 0)) return '';
    const d = p >= 1 ? 2 : Math.min(12, 3 - Math.floor(Math.log10(p)));        // app.js pxDec: four significant digits below one
    return Number(p.toFixed(d));
  };
  // What the form sends to POST /api/alerts, or { error } in the words shown under the field. The server checks the
  // same (AlertController::level); this only spares a round trip for what is plainly not a level.
  // `now` is the price the form was opened with: a price alert already met by it would fire at once, so it is refused.
  const alertBody = (symbol, kind, text, note = '', now = null) => {
    if (!KINDS.some((k) => k.kind === kind)) return { error: 'Bir alarm türü seç.' };
    const price = kind.startsWith('price'), p = Number(now) > 0 ? Number(now) : null;
    let v = parseLevel(text, price ? p : null);
    if (v === null) return { error: 'Bir sayı yaz (ör. 310,5).' };
    if (kind.startsWith('change')) v = Math.abs(v);             // "a fall of 5%" is 5 whichever way it is typed
    if (!(v > 0)) return { error: 'Değer sıfırdan büyük olmalı.' };
    if (kind.startsWith('rsi') && v > 100) return { error: 'RSI en çok 100 olabilir.' };
    if (p && kind === 'price_above' && v <= p) return { error: 'Fiyat zaten bunun üstünde; daha yüksek bir değer yaz.' };
    if (p && kind === 'price_below' && v >= p) return { error: 'Fiyat zaten bunun altında; daha düşük bir değer yaz.' };
    const n = String(note || '').trim().slice(0, 250);
    return { body: { symbol, kind, value: v, ...(n ? { note: n } : {}) } };
  };
  // A watchlist row's price and day's change: the live row when it is of a later day than the row's last daily close
  // (crypto never closes: of the same day too), else the daily close. change is a fraction (0.012 = +1.2%).
  const rowPrice = (item, live) => {
    const day = String(item.as_of || '').slice(0, 10), on = live && live.bar_time ? String(live.bar_time).slice(0, 10) : '';
    const newer = live && live.price !== null && live.price !== undefined && on && (!day || (item.market === 'crypto' ? on >= day : on > day));
    if (newer) return { price: Number(live.price), change: live.change_pct === null || live.change_pct === undefined ? null : live.change_pct / 100, live: true };
    return { price: item.close, change: item.change_1d, live: false };
  };
  // ---- end pure ----

  const STAR = '<svg viewBox="0 0 24 24"><path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/></svg>';
  const BELL = '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 1112 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 004 0"/></svg>';

  // ------------------------------------------------------------------ the list
  let items = null;                 // the person's list as the server last gave it
  let loading = null;
  const load = (again = false) => {
    if (items && !again) return Promise.resolve(items);
    return (loading ||= api('/watchlist').then((r) => (items = r.items || [])).catch(() => items || []).finally(() => { loading = null; }));
  };
  const has = (sym) => !!(items || []).some((i) => i.symbol === sym);
  const changed = () => window.dispatchEvent(new Event('finsent:watchlist'));
  async function toggle(sym) {
    const on = has(sym);
    const r = await api(on ? `/watchlist/${encodeURIComponent(sym)}/delete` : '/watchlist', on ? { method: 'POST' } : { method: 'POST', body: JSON.stringify({ symbol: sym }) });
    items = r.items || [];
    changed();
    toast(on ? `${sym} takip listesinden çıkarıldı` : `${sym} takip listesine eklendi`);
    return !on;
  }

  // The star of the stock page's head: pressed while the symbol is on the list.
  function star(btn, sym) {
    const paint = () => {
      const on = has(sym);
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      btn.title = on ? 'Takip listesinden çıkar' : 'Takip listesine ekle';
      btn.setAttribute('aria-label', btn.title);
    };
    btn.innerHTML = STAR;
    paint();
    // not pressable before the list is read: has() would still say "not listed" and the toast would say the wrong thing.
    // Read again on each visit, so a star set on another device shows here.
    btn.disabled = true;
    load(true).then(() => { btn.disabled = false; paint(); });
    btn.onclick = async () => {
      btn.disabled = true;
      try { await toggle(sym); } catch (e) { toast(e.message); } finally { btn.disabled = false; paint(); }
    };
  }

  // The stock page's actions, next to its name: the star and "Alarm kur". The price the form starts from is the one on
  // screen when it is opened (the quote, else the last daily close).
  function mountActions(box, sym) {
    box.innerHTML = `<button class="icon-btn st-star" type="button" aria-pressed="false"></button>
      <button class="btn sm st-alarm" type="button" title="${esc(sym)} için fiyat alarmı kur">${BELL}Alarm kur</button>`;
    star(box.querySelector('.st-star'), sym);
    box.querySelector('.st-alarm').onclick = () => {
      const s = window.__stock && window.__stock.sym === sym ? window.__stock : null;
      AlertForm.open(sym, s?.quote?.price ?? parseLevel(document.getElementById('st-price')?.textContent));
    };
  }

  // ------------------------------------------------------------------ the market pages' card
  // One card on screen at a time: the page that drew it last. A change of the list (the star, another tab) redraws it.
  let shown = null;                 // { box, page, draw, ask }
  // (asked again: a symbol of another market may have come onto the list)
  window.addEventListener('finsent:watchlist', () => { if (shown && shown.page === Live.page && shown.box.isConnected) { shown.draw(); shown.ask(); } });

  function card(box) {
    const page = Live.page;
    const live = {};                // market -> { symbol: row }
    const draw = () => {
      if (page !== Live.page || !box.isConnected) return;
      const list = items || [];
      const body = !list.length
        ? `<div class="empty wl-empty">Takip ettiğin hisse ve coinler burada canlı fiyatlarıyla görünür. Eklemek için hisse sayfasındaki ${STAR} düğmesine bas.</div>`
        : `<div class="rows">${list.map((i) => {
          const p = rowPrice(i, live[i.market]?.[i.symbol]);
          const dollar = i.market === 'crypto' || i.market === 'us';
          return `<div class="row wl-row"><a class="wl-link" href="#/hisse/${esc(i.symbol)}">
            <span class="sym">${esc(i.symbol)}</span><span class="name">${esc((i.title || '').replace(/\s*\(örnek veri\)/, ''))}</span>
            <span class="px num">${p.live ? '<i class="live-dot"></i>' : ''}${dollar ? '$' : ''}${px(p.price)}</span>${p.change === null || p.change === undefined ? '<span class="chg flat num">–</span>' : chg(p.change)}</a>
            <button class="icon-btn wl-bell" type="button" data-sym="${esc(i.symbol)}" title="${esc(i.symbol)} için alarm kur" aria-label="${esc(i.symbol)} için alarm kur">${BELL}</button></div>`;
        }).join('')}</div>`;
      box.innerHTML = `<div class="card reveal wl-card"><div class="card-head"><h2>Takip listem</h2><span class="hint">${list.length ? `${list.length} sembol` : ''}</span></div>${body}</div>`;
      box.querySelectorAll('.wl-bell').forEach((b) => b.onclick = () => {
        const i = list.find((x) => x.symbol === b.dataset.sym);
        AlertForm.open(b.dataset.sym, i ? rowPrice(i, live[i.market]?.[i.symbol]).price : null);
      });
    };
    // Live prices of the markets on the list, only of its symbols. A market the page itself watches is read from the
    // page's own request (Live.latest: the one in flight on the beat, so the rows keep step with the table under
    // them rather than one beat behind); the others are asked for on the page's beat, every three minutes.
    const ask = () => {
      if (page !== Live.page || !box.isConnected) return;
      const by = {};
      (items || []).forEach((i) => (by[i.market] ||= []).push(i.symbol));
      for (const [m, syms] of Object.entries(by)) {
        const got = Live.latest(m) || api(`/live?market=${m}&symbols=${syms.map(encodeURIComponent).join(',')}`).catch(() => null);
        got.then((a) => {
          if (!a) return;
          live[m] = Object.fromEntries((a.rows || []).map((r) => [r.symbol, r]));
          draw();
        });
      }
    };
    shown = { box, page, draw, ask };
    load(true).then(() => { draw(); ask(); });          // read again on each visit: the list may have changed on another device
    Live.every(ask);
  }

  // ------------------------------------------------------------------ the alert form
  const AlertForm = (() => {
    function open(sym, price) {
      document.querySelector('dialog.al-dlg')?.close();
      const d = document.createElement('dialog');
      d.className = 'dlg al-dlg';
      d.innerHTML = `<form method="dialog" class="al-form" novalidate>
        <div class="dlg-head"><h2>${esc(sym)} için alarm</h2>
          <button class="icon-btn" type="button" data-close title="Kapat" aria-label="Kapat"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>
        <div class="dlg-body">
          <label class="al-lbl" for="al-kind">Ne zaman haber verelim?</label>
          <select class="field" id="al-kind">${KINDS.map((k) => `<option value="${k.kind}">${esc(k.label)}</option>`).join('')}</select>
          <label class="al-lbl" for="al-value">Değer</label>
          <div class="al-val"><input class="field num" id="al-value" inputmode="decimal" autocomplete="off" spellcheck="false"><span class="muted small" id="al-unit"></span></div>
          <p class="muted small al-read" id="al-read" aria-live="polite"></p>
          <label class="al-lbl" for="al-note">Not <span class="muted small">(isteğe bağlı)</span></label>
          <input class="field" id="al-note" maxlength="250" autocomplete="off" placeholder="ör. stop seviyesi">
          <p class="al-err" id="al-err" role="alert"></p>
          <p class="note" style="margin:6px 0 0">Alarm düzenli olarak kontrol edilir; tetiklenince zil menüsünde görünür.</p>
        </div>
        <div class="dlg-foot"><button class="btn" type="button" data-close>Vazgeç</button><button class="btn primary" type="submit" id="al-save">Alarmı kur</button></div></form>`;
      document.body.appendChild(d);
      const $d = (s) => d.querySelector(s);
      const kind = $d('#al-kind'), value = $d('#al-value'), unit = $d('#al-unit'), err = $d('#al-err'), read = $d('#al-read');
      const now = Number(price) > 0 ? Number(price) : null;
      // a price is said back the way the app prints it, so "1.330" read as 1,33 (or the other way) shows before saving
      const echo = () => {
        const v = kind.value.startsWith('price') ? parseLevel(value.value, now) : null;
        read.textContent = v !== null && v > 0 ? `= ${px(v)}` : '';
      };
      const fill = () => {
        const k = KINDS.find((x) => x.kind === kind.value);
        value.value = String(defaultLevel(kind.value, now)).replace('.', ',');
        unit.textContent = k.unit === 'pct' ? '%' : k.unit === 'rsi' ? '0–100' : now ? `şu an ${px(now)}` : '';
        err.textContent = '';
        echo();
      };
      kind.onchange = fill;
      value.oninput = () => { err.textContent = ''; echo(); };
      fill();
      d.addEventListener('close', () => d.remove());
      d.addEventListener('click', (e) => { if (e.target === d || e.target.closest('[data-close]')) d.close(); });
      $d('form').onsubmit = async (e) => {
        e.preventDefault();
        const b = alertBody(sym, kind.value, value.value, $d('#al-note').value, now);
        if (b.error) { err.textContent = b.error; value.focus(); return; }
        const save = $d('#al-save');
        save.disabled = true;
        try {
          const r = await api('/alerts', { method: 'POST', body: JSON.stringify(b.body) });
          d.close();
          toast(`Alarm kuruldu: ${r.text || sym}`);
          window.dispatchEvent(new Event('finsent:alerts'));          // the bell menu lists it
          // the browser asks once, now that there is something to tell (the bell asked only when it was opened)
          try { if (window.Notification && Notification.permission === 'default') Notification.requestPermission(); } catch { /* ignore */ }
        } catch (ex) {
          err.textContent = ex.message;                                // the limit of active alerts, an unknown symbol
          save.disabled = false;
        }
      };
      d.showModal();
      value.focus();
      value.select();
      return d;
    }
    return { open };
  })();

  window.Watch = { load, has, toggle, star, mountActions, card };
  window.AlertForm = AlertForm;
})();
