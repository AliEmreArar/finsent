// What the assistant proposes and the user confirms: a plan (a new virtual portfolio, orders in one,
// a reset or delete, several alerts to set up, alerts to delete) arrives from the server as an event, is drawn as a card, and is
// carried out by the browser through the ordinary endpoints when the user presses the button.
// This file holds everything about a plan that needs no DOM and no network: the card's HTML, the
// requests a confirmation makes, what state a card is in, and the note the model later reads about
// it. It runs in the browser (window.AgentPlan) and under node (backend/tests/js/agent-plan.test.js).
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.AgentPlan = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const nf = (min, max) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: min, maximumFractionDigits: max });
  const num = (v, d = 2) => (v === null || v === undefined || !Number.isFinite(Number(v)) ? '–' : nf(d, d).format(Number(v)));
  /** Money in a portfolio's currency: whole units from a thousand upwards, two decimals below. */
  const money = (v, currency = 'TRY') => {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return '–';
    const a = Math.abs(v), s = num(a, a >= 1000 ? 0 : 2), neg = v < 0 ? '−' : '';
    return currency === 'USD' ? `${neg}$${s}` : `${neg}${s} ₺`;
  };
  /** A price: two decimals from one upwards, four significant digits below (a coin can cost a millionth of a dollar). */
  const price = (p) => {
    const a = Math.abs(Number(p));
    if (!Number.isFinite(a)) return '–';
    return num(p, a === 0 || a >= 1 ? 2 : Math.min(12, 3 - Math.floor(Math.log10(a))));
  };
  /** Shares: whole, or for a market that trades fractions up to six decimals without trailing zeros. */
  const qty = (n, fractional) => (n === null || n === undefined || !Number.isFinite(Number(n)) ? '–' : fractional ? nf(0, 6).format(Number(n)) : nf(0, 0).format(Number(n)));
  const pct = (v, d = 1) => (v === null || v === undefined || !Number.isFinite(Number(v)) ? '–' : `%${num(v, d)}`);

  const MARKET = { bist: 'Borsa İstanbul', crypto: 'Kripto', us: 'ABD hisseleri' };
  const KIND = { paper_create: 'Yeni sanal portföy', paper_orders: 'Sanal portföy emirleri', paper_manage: 'Sanal portföy', alerts: 'Alarmlar' };
  const PAGES = ['piyasa', 'hisse', 'cift', 'bildirimler', 'sinyaller', 'model', 'takas', 'akd', 'fonlar', 'viop', 'madenler', 'tarama', 'tarayici', 'strateji', 'stratejiler', 'portfoy', 'analiz'];

  /** A plan as the panel keeps it: the plan, where it stands, and what applying it gave. */
  function record(plan, session) {
    return { plan, state: 'pending', session, results: [], accountId: null, note: null, error: null };
  }

  /**
   * Where a card stands for the page that draws it. A plan can be applied only by the page load that
   * received it: one read back from an earlier visit is `expired` (it can be renewed, which prices it
   * again), and one that was being applied when the page went away is `interrupted` (never run twice).
   */
  function view(rec, session) {
    const s = rec && rec.state;
    if (s === 'done' || s === 'cancelled' || s === 'failed') return s;
    if (rec.session !== session) return s === 'applying' ? 'interrupted' : 'expired';
    return s === 'checking' || s === 'applying' ? s : 'pending';
  }

  /** The body of one paper order, as POST /api/paper/{id}/order takes it. */
  function orderBody(o, title) {
    const body = { symbol: o.symbol, side: o.side, note: `Asistan planı${title ? `: ${title}` : ''}`.slice(0, 120) };
    if (o.side === 'buy') {
      if (o.mode === 'shares') body.shares = o.shares; else body.amount = o.amount;       // an amount: the engine sizes it at its own price
    } else if (o.mode !== 'all') body.shares = o.shares;                                  // no size at all sells the whole position
    return body;
  }

  /**
   * The requests a confirmation makes, in order. `{id}` stands for the portfolio: the plan's own, or
   * the one the first step opens. `row` is the line of the card a step belongs to.
   */
  function steps(plan) {
    const out = [];
    if (plan.kind === 'paper_create') {
      const c = plan.create || {};
      out.push({ key: 'create', path: '/paper', body: { name: c.name, market: c.market, initial_cash: c.initial_cash, fee_bps: c.fee_bps } });
    }
    if (plan.kind === 'paper_create' || plan.kind === 'paper_orders') {
      (plan.orders || []).forEach((o, i) => out.push({ key: `order-${i}`, row: i, path: '/paper/{id}/order', body: orderBody(o, plan.title) }));
    }
    if (plan.kind === 'paper_manage' && (plan.action === 'reset' || plan.action === 'delete')) {
      out.push({ key: 'manage', path: `/paper/{id}/${plan.action}`, body: {} });
    }
    if (plan.kind === 'alerts') {
      (plan.alerts || []).forEach((a, i) => out.push({ key: `alert-${i}`, row: i, path: '/alerts',
        body: { symbol: a.symbol, kind: a.kind, value: a.value, note: a.note || null } }));
      // alerts to delete follow the ones to set up; the number in the address is the alert's own, checked to be one
      const n = (plan.alerts || []).length;
      (plan.removals || []).forEach((a, i) => {
        if (Number.isInteger(a.id) && a.id > 0) out.push({ key: `unalert-${i}`, row: n + i, label: a.symbol, path: `/alerts/${a.id}/delete`, body: {} });
      });
    }
    return out;
  }

  /** How the steps went: results[i] belongs to steps(plan)[i]; rows are the card's lines (orders or alerts). */
  function outcome(rec) {
    const st = steps(rec.plan), rows = st.filter((s) => s.row !== undefined);
    let ok = 0, failed = 0;
    const errors = [];
    st.forEach((s, i) => {
      const r = (rec.results || [])[i];
      if (s.row === undefined) { if (r && !r.ok) errors.push(r.error || 'hata'); return; }
      if (r && r.ok) ok++;
      else if (r) { failed++; errors.push(`${s.label || s.body.symbol}: ${r.error || 'hata'}`); }
    });
    return { rows: rows.length, ok, failed, done: (rec.results || []).filter(Boolean).length, steps: st.length, errors };
  }
  const resultOfRow = (rec, i) => { const idx = steps(rec.plan).findIndex((s) => s.row === i); return idx < 0 ? null : (rec.results || [])[idx] || null; };

  /**
   * What the paper engine really did with a plan's orders, from the answers it gave: money in and out, fees, and
   * the cash that leaves. A fill can differ from the planned line (the engine prices at confirm time) and a line
   * can fail, so once a plan has run the card shows these and not the planned sums.
   */
  function fills(rec) {
    const st = steps(rec.plan), t = rec.plan.totals || {};
    let buy = 0, sell = 0, fees = 0, n = 0, cash = Number(t.cash_before);
    st.forEach((s, i) => {
      const r = (rec.results || [])[i];
      if (s.row === undefined || !r || !r.ok || r.shares === undefined) return;
      const gross = Number(r.shares) * Number(r.price), total = Number.isFinite(Number(r.total)) ? Number(r.total) : gross;
      n++;
      fees += Math.abs(total - gross);
      if (s.body.side === 'sell') { sell += gross; cash += total; } else { buy += gross; cash -= total; }
    });
    return { n, buy, sell, fees, cash: Number.isFinite(cash) ? cash : null };
  }

  const what = (plan) => (plan.kind === 'alerts' ? 'alarm' : plan.kind === 'paper_manage' ? 'işlem' : 'emir');
  // "out of N ...": written out per word, because the ending follows the word's last vowel (alarmdan, emirden)
  const outOf = (plan) => (plan.kind === 'alerts' ? 'alarmdan' : plan.kind === 'paper_manage' ? 'işlemden' : 'emirden');
  /** One sentence on how applying went. */
  function outcomeText(rec) {
    const o = outcome(rec), p = rec.plan;
    if (p.kind === 'paper_manage') return o.errors.length ? `Yapılamadı: ${o.errors[0]}` : p.action === 'delete' ? 'Portföy silindi.' : 'Portföy sıfırlandı.';
    if (p.kind === 'paper_create' && !o.rows) return o.errors.length ? `Portföy açılamadı: ${o.errors[0]}` : 'Portföy açıldı.';
    if (p.kind === 'alerts' && (p.removals || []).length) {      // alerts set up and alerts deleted are counted apart
      let made = 0, gone = 0;
      steps(p).forEach((s, i) => { const r = (rec.results || [])[i]; if (r && r.ok) { if (s.key.startsWith('unalert')) gone++; else made++; } });
      const said = [(p.alerts || []).length ? `${made} alarm kuruldu` : null, `${gone} alarm silindi`].filter(Boolean).join(', ');
      return `${said}.${o.failed ? ` ${o.failed} tanesi olmadı.` : ''}`;
    }
    const head = p.kind === 'paper_create' && rec.accountId ? 'Portföy açıldı. ' : '';
    if (!o.failed) return `${head}${o.ok} ${what(p)} ${p.kind === 'alerts' ? 'kuruldu' : 'gerçekleşti'}.`;
    return `${head}${o.rows} ${outOf(p)} ${o.ok} tanesi ${p.kind === 'alerts' ? 'kuruldu' : 'gerçekleşti'}, ${o.failed} tanesi olmadı.`;
  }

  /** What the model is told, in later turns, about a card of an earlier answer. */
  function historyNote(rec, session) {
    const t = `"${String(rec.plan.title || '').replace(/["\]\[]/g, '')}"`;
    const v = view(rec, session);
    if (v === 'done') {
      const o = outcome(rec);
      return `[Panel notu: kullanıcı ${t} planını onayladı ve plan uygulandı. ${outcomeText(rec)}${rec.accountId || rec.plan.account ? ` Portföy numarası ${rec.accountId || rec.plan.account.id}.` : ''}`
        + `${o.errors.length ? ` Olmayanlar: ${o.errors.slice(0, 5).join('; ')}.` : ''}]`;
    }
    if (v === 'cancelled') return `[Panel notu: kullanıcı ${t} planından vazgeçti; uygulanmadı.]`;
    if (v === 'failed') return `[Panel notu: ${t} planı uygulanamadı${rec.error ? `: ${rec.error}` : ''}.]`;
    if (v === 'interrupted') return `[Panel notu: ${t} planının uygulanması yarıda kesildi; ne kadarının gerçekleştiği portföye bakılarak görülür.]`;
    if (v === 'expired') return `[Panel notu: ${t} planının kartı eski bir oturumdan kaldı ve artık uygulanamaz; istenirse plan yeniden hazırlanmalı.]`;
    return `[Panel notu: ${t} planı kartta onay bekliyor; henüz uygulanmadı.]`;
  }

  /** Where an open_app_page event may take the browser: a page of the app and nothing else. The screener alone takes
   *  its filters after "?" (plain names, numbers and the few words of its lists; the page reads only the ones it knows). */
  function navTarget(ev) {
    const m = /^#\/([a-z]+)((?:\/[A-Za-z0-9]{1,12}){0,2})(\?[a-z0-9_=&.-]{1,400})?$/.exec(String((ev && ev.hash) || ''));
    if (!m || !PAGES.includes(m[1]) || (m[3] && m[1] !== 'tarayici')) return null;
    return { hash: `#/${m[1]}${m[2]}${m[3] || ''}`, market: MARKET[ev.market] ? ev.market : null };
  }

  // ------------------------------------------------------------------ the card
  const mark = (r) => (!r ? '' : r.ok ? '<span class="pl-ok" title="Gerçekleşti">✓</span>' : `<span class="pl-bad" title="${esc(r.error || 'hata')}">!</span>`);

  function orderRows(rec) {
    const p = rec.plan, create = p.kind === 'paper_create';
    const head = create
      ? '<tr><th>Sembol</th><th class="r">Ağırlık</th><th class="r">Adet</th><th class="r">Fiyat</th><th class="r">Tutar</th><th></th></tr>'
      : '<tr><th>İşlem</th><th>Sembol</th><th class="r">Adet</th><th class="r">Fiyat</th><th class="r">Tutar</th><th class="r" title="Plandan sonra portföydeki payı">Pay</th><th></th></tr>';
    const rows = (p.orders || []).map((o, i) => {
      const r = resultOfRow(rec, i), f = r && r.ok ? r : null;        // what the engine really filled, once it has
      const n = f && f.shares !== undefined ? f.shares : o.shares, px = f && f.price !== undefined ? f.price : o.price;
      const gross = f && f.shares !== undefined ? f.shares * f.price : o.gross;
      const sym = `<b title="${esc(o.title || o.symbol)}">${esc(o.symbol)}</b>`;
      const cells = `<td class="r">${qty(n, p.fractional)}</td><td class="r">${price(px)}</td><td class="r">${money(gross, p.currency)}</td>`;
      return create
        ? `<tr class="${r ? (r.ok ? 'ok' : 'bad') : ''}"><td>${sym}</td><td class="r">${pct(o.weight)}</td>${cells}<td class="st">${mark(r)}</td></tr>`
        : `<tr class="${r ? (r.ok ? 'ok' : 'bad') : ''}"><td><span class="${o.side === 'buy' ? 'up' : 'down'}">${o.side === 'buy' ? 'Al' : o.mode === 'all' ? 'Sat (tümü)' : 'Sat'}</span></td><td>${sym}</td>${cells}<td class="r">${pct(o.weight)}</td><td class="st">${mark(r)}</td></tr>`;
    }).join('');
    return `<div class="pl-rows"><table class="pl-table"><thead>${head}</thead><tbody>${rows}</tbody></table></div>`;
  }

  function alertRows(rec) {
    const made = rec.plan.alerts || [], gone = rec.plan.removals || [];
    const tag = (cls, text) => (made.length && gone.length ? `<span class="${cls}">${text}</span> ` : '');      // told apart only when a card does both
    const cls = (r) => (r ? (r.ok ? 'ok' : 'bad') : '');
    return `<div class="pl-rows"><table class="pl-table"><tbody>${made.map((a, i) => {
      const r = resultOfRow(rec, i);
      return `<tr class="${cls(r)}"><td>${tag('up', 'Kur')}<b>${esc(a.text)}</b>${a.now !== null && a.now !== undefined ? `<span class="pl-dim"> · şu an ${String(a.kind).startsWith('rsi') ? num(a.now, 1) : price(a.now)}</span>` : ''}`
        + `${a.note ? `<div class="pl-dim">${esc(a.note)}</div>` : ''}</td><td class="st">${mark(r)}</td></tr>`;
    }).join('')}${gone.map((a, i) => {
      const r = resultOfRow(rec, made.length + i);
      return `<tr class="${cls(r)}"><td>${tag('down', 'Sil')}<b>${esc(a.text)}</b><span class="pl-dim"> · ${a.fired ? 'tetiklenmiş' : 'bekliyor'}</span>`
        + `${a.note ? `<div class="pl-dim">${esc(a.note)}</div>` : ''}</td><td class="st">${mark(r)}</td></tr>`;
    }).join('')}</tbody></table></div>`;
  }

  function sums(rec, v) {
    const p = rec.plan, t = p.totals;
    if (!t) return '';
    const cell = (l, x) => `<div><span>${l}</span><b>${x}</b></div>`;
    if (v === 'done' || v === 'failed' || v === 'interrupted') {
      // the plan has run (or was refused before it could): what the engine filled, not what was planned
      const f = fills(rec), opened = p.kind !== 'paper_create' || !!rec.accountId;
      return `<div class="pl-sums">${f.sell || t.sell ? cell('Gerçekleşen satış', money(f.sell, p.currency)) : ''}${cell('Gerçekleşen alım', money(f.buy, p.currency))}`
        + `${cell('Komisyon', money(f.fees, p.currency))}${opened && f.cash !== null && v !== 'interrupted' ? cell('Kalan nakit', money(f.cash, p.currency)) : ''}`
        + `${Math.abs(f.buy - t.buy) > 0.005 || Math.abs(f.sell - (t.sell || 0)) > 0.005 ? cell('Planlanan alım', `<i>${money(t.buy, p.currency)}</i>`) : ''}</div>`;
    }
    return `<div class="pl-sums">${t.sell ? cell('Satış', money(t.sell, p.currency)) : ''}${cell('Alım', money(t.buy, p.currency))}${cell('Komisyon', money(t.fees, p.currency))}`
      + `${cell('Kalan nakit', `${money(t.cash_after, p.currency)} <i>${pct(t.cash_pct_after)}</i>`)}</div>`;
  }

  function sub(p) {
    const a = p.account;
    if (p.kind === 'paper_create') return `${MARKET[p.market] || ''} · başlangıç ${money((p.create || {}).initial_cash, p.currency)} · sanal para`;
    if (p.kind === 'paper_orders') return `${esc(a.name)} · değer ${money(a.value, p.currency)} · nakit ${money(a.cash, p.currency)}`;
    if (p.kind === 'paper_manage') return `${a.positions} pozisyon · ${a.trade_count} işlem · değer ${money(a.value, p.currency)}`;
    return '';
  }

  /** The foot of the card: buttons while it waits, progress while it runs, the result afterwards. */
  function foot(rec, session) {
    const v = view(rec, session), p = rec.plan, o = outcome(rec);
    const open = (rec.accountId || (p.account && p.account.id)) && !(p.kind === 'paper_manage' && p.action === 'delete') && p.kind !== 'alerts'
      ? '<button type="button" class="btn sm" data-act="open">Portföyü aç</button>' : '';
    const note = rec.note ? `<div class="pl-note">${esc(rec.note)}</div>` : '';
    if (v === 'pending') {
      return `${note}<div class="pl-actions"><button type="button" class="btn sm primary" data-act="apply">Onayla ve uygula</button>`
        + '<button type="button" class="btn sm" data-act="cancel">Vazgeç</button></div>';
    }
    if (v === 'checking') return '<div class="pl-state"><span class="spinner"></span> Fiyatlar ve portföy denetleniyor…</div>';
    if (v === 'applying') return `<div class="pl-state"><span class="spinner"></span> Uygulanıyor… ${o.done} / ${o.steps}</div>`;
    if (v === 'done') {
      return `<div class="pl-state ${o.failed ? 'part' : 'good'}">${esc(outcomeText(rec))}</div>`
        + `${o.errors.length ? `<ul class="pl-list bad">${o.errors.slice(0, 8).map((e) => `<li>${esc(e)}</li>`).join('')}</ul>` : ''}`
        + `${open ? `<div class="pl-actions">${open}</div>` : ''}`;
    }
    if (v === 'failed') return `<div class="pl-state bad">Uygulanamadı${rec.error ? `: ${esc(rec.error)}` : '.'}</div>${open && rec.accountId ? `<div class="pl-actions">${open}</div>` : ''}`;
    if (v === 'cancelled') return '<div class="pl-state">Vazgeçildi; hiçbir şey yapılmadı.</div>';
    if (v === 'interrupted') {
      return `<div class="pl-state part">Uygulama yarıda kesildi. Ne kadarının gerçekleştiğini portföyden gör; bu kart yeniden uygulanamaz.</div>${open ? `<div class="pl-actions">${open}</div>` : ''}`;
    }
    return `${note}<div class="pl-state">Bu plan önceki oturumdan kaldı; fiyatlar ve portföy değişmiş olabilir.</div>`
      + '<div class="pl-actions"><button type="button" class="btn sm" data-act="renew">Planı yenile</button><button type="button" class="btn sm" data-act="cancel">Kaldır</button></div>';
  }

  /** The whole card. Every text that came from the model or the database is escaped. */
  function card(rec, session) {
    const p = rec.plan, v = view(rec, session);
    const list = (cls, items) => (items && items.length ? `<ul class="pl-list ${cls}">${items.map((x) => `<li>${x}</li>`).join('')}</ul>` : '');
    const table = p.kind === 'alerts' ? alertRows(rec) : (p.orders || []).length ? orderRows(rec) : '';
    const advice = p.kind === 'paper_create' || p.kind === 'paper_orders' ? ' Yatırım tavsiyesi değildir.' : '';
    return `<div class="plan-card is-${v}" data-plan="${esc(p.id)}">`
      + `<div class="pl-head"><span class="pl-kind">${KIND[p.kind] || 'Plan'}</span><b class="pl-title">${esc(p.title)}</b>${sub(p) ? `<div class="pl-sub">${sub(p)}</div>` : ''}</div>`
      + table + sums(rec, v)
      + list('warn', (p.warnings || []).map(esc))
      + (p.dropped && p.dropped.length ? `<div class="pl-drop"><span>Plana girmeyenler</span>${list('', p.dropped.map((d) => `<b>${esc(d.symbol)}</b>: ${esc(d.reason)}`))}</div>` : '')
      + ((p.unchanged || []).length ? `<div class="pl-dim">Değişmeyenler: ${p.unchanged.map(esc).join(', ')}</div>` : '')
      + `<div class="pl-notes">${(p.notes || []).map(esc).join(' ')}${advice}</div>`
      + `<div class="pl-foot">${foot(rec, session)}</div></div>`;
  }

  return { record, view, steps, orderBody, outcome, outcomeText, fills, historyNote, navTarget, card, money, price, qty, pct, esc, PAGES };
});
