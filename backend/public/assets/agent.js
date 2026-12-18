// The assistant panel ("Özgür Demirtaş'a sor": a joke name for an AI assistant; the engine is Grok):
// streams the server-side tool loop and applies chart actions.
'use strict';
(function () {
  const $a = (s) => document.querySelector(s);
  const KEY = 'finsent.agent.history.v1';
  const TOOL = {
    get_price_history: 'Fiyat geçmişi', get_technical_indicators: 'İndikatörler', find_support_resistance: 'Destek / direnç',
    get_patterns: 'Formasyonlar', get_kap_disclosures: 'KAP bildirimleri', news_impact_study: 'Haber etki analizi',
    get_forecast: 'Model tahmini', get_social_sentiment: 'X duygusu', compare_stocks: 'Hisse karşılaştırma',
    screen_stocks: 'Hisse taraması', backtest_strategy: 'Strateji testi', market_overview: 'Piyasa özeti', chart_actions: 'Grafiğe çizim', remember_memory: 'Hafızaya yazılıyor', forget_memory: 'Hafızadan siliniyor', get_user_drawings: 'Çizimlerin okunuyor', create_alert: 'Alarm kuruluyor', list_alerts: 'Alarmlar', get_watchlist: 'Takip listen',
    open_strategy_lab: 'Strateji Laboratuvarı açılıyor', get_saved_strategies: 'Kayıtlı stratejiler', get_paper_portfolio: 'Sanal portföy',
    list_paper_accounts: 'Sanal portföylerin', get_paper_account: 'Portföy ayrıntısı', rank_stocks: 'Varlık sıralaması',
    propose_paper_portfolio: 'Portföy planı hazırlanıyor', propose_paper_orders: 'Emir planı hazırlanıyor', propose_paper_change: 'Portföy işlemi hazırlanıyor',
    propose_alerts: 'Alarm planı hazırlanıyor', open_app_page: 'Sayfa açılıyor', data_catalog: 'Veri kataloğu', get_study: 'Kayıtlı çalışma', get_world_market: 'Piyasa görünümü',
    get_takas: 'Takas', get_akd: 'Aracı kurum dağılımı', get_broker_trades: 'Kurumun işlemleri', get_model_basket: 'Model sepeti', funds_overview: 'Fonların genel görünümü', search_funds: 'Fon taraması', get_fund: 'Fon portföyü',
    get_fund_holders: 'Hisseyi tutan fonlar', get_fund_company: 'Portföy şirketi', analyze_fund_basket: 'Fon sepeti analizi',
    get_financials: 'Mali tablolar', get_viop: 'VİOP verileri',
  };
  const SUGGEST = {
    hisse: (s) => [`${s} için destek ve direnç seviyelerini bul, grafiğe çiz`, `${s}'da RSI ve MACD ne söylüyor? Trend güçlü mü?`,
      `${s}'ın son KAP haberleri fiyatı nasıl etkiledi?`, `${s}'da 50/200 SMA kesişim stratejisi son 5 yılda al-tut'u yener miydi?`,
      `${s}'ı 4 saatlik ve dolar bazında göster, ne görüyorsun?`],
    default: () => ['Bugün piyasada ne oldu? Öne çıkan hisseler hangileri?', 'Sitedeki verilere göre en iyi 20 hisseden eşit ağırlıklı 100.000 TL\'lik bir sanal portföy oluştur',
      'RSI 35 altında ama 200 günlük ortalamanın üzerinde olan likit hisseleri bul', 'Olumsuz KAP haberlerinden sonra hisseler ortalama ne kadar düşüyor?',
      'Model sepetindeki her hisse için %5 düşüş alarmı hazırla'],
    portfoy: () => ['Sanal portföyüm nasıl gidiyor? En çok kazandıran ve kaybettiren pozisyonlar hangileri?', 'Portföyümü eşit ağırlığa göre yeniden dengele',
      'Son 3 ayda en çok yükselen 10 likit hisseden yeni bir sanal portföy kur, %10 nakitte kalsın', 'Portföyümdeki hisseler birlikte mi hareket ediyor, yeterince çeşitli mi?'],
    fon: (f) => [`${f} fonunun risk analizini yap: yoğunlaşma, likidite, takastaki payları`, `${f} fonu benzer fonlara göre nasıl gitmiş?`,
      `${f} fonunun en büyük hisselerinde son KAP haberleri neler?`, `${f} ile benzer hisseleri tutan başka fonlar var mı?`],
    fonlar: (basket) => [...(basket.length ? [`Fon sepetimin (${basket.join(', ')}) risk analizini yap: yoğunlaşma, örtüşme, likidite`] : []),
      'Fonların en çok tuttuğu hisseler hangileri, hangilerinde yoğunlaşma riski var?', 'Son bir yılda en iyi giden hisse senedi fonları hangileri, ellerinde ne var?',
      'Tek bir fonun takasta en büyük paya sahip olduğu hisseler hangileri?', 'Son raporda en çok para çıkan fonlar hangileri?'],
  };
  let history = [];
  let busy = false;
  let snap = false;
  try { history = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch { history = []; }
  // The conversation is the person's own and is kept on the server too (GET/POST /api/agent/history), so it opens the
  // same on every device. This browser's copy is shown first; a change is sent a moment later. If it cannot be sent it
  // is marked, and the next page load sends it before anything is read back.
  const DIRTY = 'finsent.agent.history.dirty';
  let syncTimer = null;
  const pushHistory = () => {
    clearTimeout(syncTimer); syncTimer = null;
    fetch('/api/agent/history', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ history: history.slice(-30) }) })
      .then((r) => { if (!r.ok) throw new Error(); try { localStorage.removeItem(DIRTY); } catch { /* ignore */ } })
      .catch(() => { try { localStorage.setItem(DIRTY, '1'); } catch { /* ignore */ } });
  };
  const save = () => {
    try { localStorage.setItem(KEY, JSON.stringify(history.slice(-30))); localStorage.setItem(DIRTY, '1'); } catch { /* private mode */ }
    clearTimeout(syncTimer); syncTimer = setTimeout(pushHistory, 1200);
  };
  window.addEventListener('pagehide', () => { if (syncTimer) pushHistory(); });
  (async () => {
    let dirty = false;
    try { dirty = localStorage.getItem(DIRTY) === '1'; } catch { /* ignore */ }
    if (dirty) { pushHistory(); return; }                  // this device has the newest turns
    try {
      const r = await fetch('/api/agent/history', { cache: 'no-store' });
      if (!r.ok) return;
      const j = await r.json();
      if (!Array.isArray(j.history) || busy || JSON.stringify(j.history) === JSON.stringify(history.slice(-30))) return;
      history = j.history;
      try { localStorage.setItem(KEY, JSON.stringify(history)); } catch { /* ignore */ }
      if (document.body.classList.contains('agent-open') && !memView) renderHistory();
    } catch { /* offline: this browser's copy stays */ }
  })();

  // ---------------------------------------------------------------- context
  function context() {
    const [path, query] = location.hash.split('?');
    const [, page = 'piyasa', a, b] = path.split('/');
    const ctx = { page, market: typeof MARKET === 'string' ? MARKET : 'bist' };      // bist | crypto | us: the market selected in the sidebar
    if (page === 'hisse' && a) {
      Object.assign(ctx, { symbol: a.toUpperCase() }, window.__stock?.st || {});
      const dr = window.__draw?.summary?.() || [];
      if (dr.length) ctx.drawings = dr;
    }
    if (page === 'cift') ctx.pair = [a, b];
    if (page === 'tarayici' && query) ctx.screen = query.slice(0, 600);       // the screener's filters (AgentController::screenContext checks them)
    if (page === 'viop' && a && a.toLowerCase() !== 'opsiyon') ctx.symbol = decodeURIComponent(a).toUpperCase();      // the underlying on screen
    if (page === 'portfoy' && /^\d{1,9}$/.test(a || '')) ctx.account_id = Number(a);      // the portfolio on screen: "bu portföy"
    if (page === 'fonlar') {                       // the fund, the management company or the fund basket on screen
      if (a === 'sirket' && b) ctx.fund_company = decodeURIComponent(b);
      else if (a) ctx.fund = decodeURIComponent(a).toUpperCase();
      const basket = (window.__fundBasket || []).slice(0, 12);
      if (basket.length) ctx.fund_basket = basket;
    }
    return ctx;
  }
  function renderCtx() {
    const c = context();
    const parts = [c.page === 'viop' ? 'VİOP' : null, c.drawings?.length ? `${c.drawings.length} çizim` : null, c.symbol, c.interval && { '15m': '15dk', '1h': '1S', '4h': '4S', '1d': 'Günlük', '1w': 'Haftalık', '1mo': 'Aylık' }[c.interval],
      c.currency === 'USD' ? 'USD' : c.symbol && c.page !== 'viop' ? 'TL' : null, c.pair && c.pair.join(' / '), c.account_id && 'ekrandaki sanal portföy',
      c.fund && `${c.fund} fonu`, c.fund_company && 'portföy şirketi', c.page === 'fonlar' && !c.fund && !c.fund_company ? 'fonlar' : null,
      c.fund_basket && `sepet: ${c.fund_basket.map((x) => x.code).join(', ')}`].filter(Boolean);
    $a('#agent-ctx').textContent = parts.length ? `Bağlam: ${parts.join(' · ')}` : 'Bağlam: piyasa geneli';
  }

  // ---------------------------------------------------------------- markdown and sources (agent-md.js, tested under node)
  const md = (s) => window.AgentMd.md(s);
  // The chips under an answer. The list is worked out once, when the answer arrives, and kept with it in the history,
  // so the chips are still there when the panel is drawn again (closed and opened, or the page reloaded).
  const cites = (list) => (Array.isArray(list) && list.length ? `<div class="cites"><span class="cites-h">Kaynaklar</span>${list.filter((c) => /^https?:\/\//i.test(String(c && c.url))).map((c) =>
    `<a href="${esc(c.url)}" target="_blank" rel="noopener" title="${esc(c.title)}">${esc(c.label)}</a>`).join('')}</div>` : '');

  // ---------------------------------------------------------------- rendering
  const body = () => $a('#agent-body');
  function scroll() { body().scrollTop = body().scrollHeight; }

  // ---------------------------------------------------------------- plans: the assistant proposes, the user confirms (agent-plan.js)
  // A plan comes from the server as an event of the answer stream (never from the answer's text), is kept with the
  // answer in the history, and is carried out here, by the ordinary endpoints, when its button is pressed.
  const P = window.AgentPlan;
  const SESSION = Math.random().toString(36).slice(2);      // cards received by this page load; older ones are shown but cannot be applied
  const running = new Set();                                 // plans being checked or applied right now: a second press does nothing
  let live = [];                                             // the plans of the answer being written (not in the history yet)
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const planOf = (id) => [...history.flatMap((h) => h.plans || []), ...live].find((r) => r.plan.id === id) || null;
  const plansHtml = (list) => (list && list.length ? `<div class="plans">${list.map((r) => P.card(r, SESSION)).join('')}</div>` : '');
  // What the model reads of earlier turns: the text, and for an answer that carried a card, what became of the card.
  const forModel = (list) => list.map((h) => ({ role: h.role,
    content: h.role === 'assistant' && h.plans?.length ? `${h.content}\n\n${h.plans.map((r) => P.historyNote(r, SESSION)).join('\n')}` : h.content }));
  // Keep the line being worked on inside the table's own scroll box (a long plan shows nine lines at a time).
  function follow(rows) {
    const marked = rows.querySelectorAll('tbody tr.ok, tbody tr.bad');
    const last = marked[marked.length - 1];
    const cur = last ? last.nextElementSibling || last : null;
    if (!cur) return;
    const head = rows.querySelector('thead')?.offsetHeight || 0, top = cur.offsetTop, bottom = top + cur.offsetHeight;
    if (bottom > rows.scrollTop + rows.clientHeight) rows.scrollTop = bottom - rows.clientHeight;
    else if (top - head < rows.scrollTop) rows.scrollTop = Math.max(0, top - head);
  }
  // A card is drawn again on every step of its plan. The new element does not fade in (that is for a card's first
  // appearance: the .is-new class the 'plan' event adds), the table keeps its place, and when the card changes state
  // its foot (the result, the note, the buttons) is brought into view: the answer text above can push it below the fold.
  function paint(rec) {
    const el = body().querySelector(`.plan-card[data-plan="${rec.plan.id}"]`);
    if (!el) return;                                         // the panel was redrawn or cleared: the record still holds the truth
    const top = el.querySelector('.pl-rows')?.scrollTop || 0;
    el.outerHTML = P.card(rec, SESSION);
    const card = body().querySelector(`.plan-card[data-plan="${rec.plan.id}"]`);
    const rows = card && card.querySelector('.pl-rows');
    const stepping = rec.state === 'applying' && (rec.results || []).length > 0;
    if (rows) { rows.scrollTop = top; if (stepping) follow(rows); }
    if (card && !stepping) card.querySelector('.pl-foot')?.scrollIntoView({ block: 'nearest' });
  }
  const reprice = async (rec) => (await api('/agent/plan', { method: 'POST', body: JSON.stringify(rec.plan.request) })).plan;
  async function applyPlan(rec) {
    if (P.view(rec, SESSION) !== 'pending' || running.has(rec.plan.id)) return;
    running.add(rec.plan.id);
    try {
      // the same plan priced now: if a price or the portfolio moved since the card was drawn, the user sees the new one first
      rec.state = 'checking'; rec.note = null; paint(rec);
      let fresh;
      try { fresh = await reprice(rec); } catch (e) {
        if (e.status === 409 || e.status === 400) { rec.state = 'failed'; rec.error = `plan artık geçerli değil (${e.message})`; } else { rec.state = 'pending'; rec.note = `Şu an denetlenemedi: ${e.message}`; }
        save(); paint(rec); return;
      }
      if (fresh.stamp !== rec.plan.stamp) {
        rec.plan = { ...fresh, id: rec.plan.id }; rec.state = 'pending';
        rec.note = 'Fiyatlar ya da portföy değişti; plan güncellendi. Tabloya bakıp yeniden onayla.';
        save(); paint(rec); return;
      }
      rec.state = 'applying'; rec.results = []; save(); paint(rec);
      const steps = P.steps(rec.plan);
      let id = rec.plan.account ? rec.plan.account.id : null;
      for (let i = 0; i < steps.length; i++) {
        const s = steps[i];
        if (s.path.includes('{id}') && id === null) { rec.results[i] = { ok: false, error: 'portföy açılamadı' }; continue; }
        try {
          const d = await api(s.path.replace('{id}', id), { method: 'POST', body: JSON.stringify(s.body) });
          if (s.key === 'create') { id = d.id; rec.accountId = d.id; }
          rec.results[i] = { ok: true, ...(d.shares !== undefined ? { shares: d.shares, price: d.price, total: d.total } : {}) };
        } catch (e) {
          rec.results[i] = { ok: false, error: e.message };
          if (s.key === 'create' || s.key === 'manage') break;      // nothing to trade in, nothing more to do
        }
        save(); paint(rec);
        if (i < steps.length - 1) await wait(150);                  // one order at a time, unhurried: each asks for a price
      }
      const o = P.outcome(rec);
      rec.state = o.ok > 0 || (!o.rows && !o.errors.length) ? 'done' : 'failed';
      if (rec.state === 'failed') rec.error = o.errors[0] || null;
      save(); paint(rec);
      if (rec.plan.kind === 'alerts') window.dispatchEvent(new Event('finsent:alerts'));
      else if (location.hash.startsWith('#/portfoy')) window.dispatchEvent(new HashChangeEvent('hashchange'));     // the page on screen shows the old state
    } finally { running.delete(rec.plan.id); }
  }
  async function renewPlan(rec) {
    if (running.has(rec.plan.id)) return;
    running.add(rec.plan.id);
    try {
      const fresh = await reprice(rec);
      Object.assign(rec, P.record({ ...fresh, id: rec.plan.id }, SESSION), { note: 'Plan bugünkü fiyatlarla yeniden hesaplandı.' });
    } catch (e) { rec.note = `Plan yenilenemedi: ${e.message}`; }
    running.delete(rec.plan.id);
    save(); paint(rec);
  }
  async function goTo(hash, market) {
    if (market && typeof MARKET === 'string' && market !== MARKET && typeof setMarket === 'function') await setMarket(market, false);
    if (location.hash !== hash) location.hash = hash; else window.dispatchEvent(new HashChangeEvent('hashchange'));
  }
  $a('#agent-body').addEventListener('click', (e) => {
    const btn = e.target.closest('.plan-card [data-act]');
    const rec = btn && planOf(btn.closest('.plan-card').dataset.plan);
    if (!rec) return;
    const act = btn.dataset.act;
    if (act === 'apply') applyPlan(rec);
    else if (act === 'renew') renewPlan(rec);
    else if (act === 'cancel' && !running.has(rec.plan.id)) { rec.state = 'cancelled'; save(); paint(rec); }
    else if (act === 'open') goTo(`#/portfoy/${rec.accountId || rec.plan.account?.id}`, rec.plan.market);
  });
  // ---------------------------------------------------------------- lasting memory ("Hafıza"): the person sees and edits it
  let memView = false;
  async function renderMemory() {
    memView = true;
    $a('#agent-mem').classList.add('on');
    body().innerHTML = '<div class="msg bot"><p>Yükleniyor…</p></div>';
    let list = [], max = 60;
    try { const r = await api('/memory'); list = r.memories || []; max = r.max || max; } catch (e) { body().innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
    if (!memView) return;
    body().innerHTML = `<div class="mem">
      <p class="muted small">Asistan her sohbete bu listeyle başlar. Kendin ekleyebilir ya da silebilirsin; sohbet sırasında
        "bunu hatırla" dersen asistan da ekler. Şifre, kart ya da anahtar gibi gizli bilgiler yazılmaz.</p>
      <form class="mem-add"><input class="field" maxlength="300" placeholder="ör. Orta riskliyim, 5 yıllık vadeyle yatırım yapıyorum">
        <button class="btn" type="submit">Ekle</button></form>
      ${list.length ? `<ul class="mem-list">${list.map((m) => `<li><span>${esc(m.text)}</span><span class="muted small">${m.source === 'agent' ? 'asistan' : 'sen'} · ${esc(String(m.created_at).slice(0, 10))}</span>
        <button class="pill-x" data-del="${m.id}" title="Sil">✕</button></li>`).join('')}</ul>` : '<p class="muted">Hafıza şimdilik boş.</p>'}
      <p class="muted small">${list.length} / ${max} kayıt</p>
      <button class="btn ghost" type="button" data-back>Sohbete dön</button></div>`;
    body().querySelector('[data-back]').onclick = closeMemory;
    body().querySelectorAll('[data-del]').forEach((b) => b.onclick = async () => {
      try { await api(`/memory/${b.dataset.del}/delete`, { method: 'POST' }); } catch (e) { toast(e.message); }
      renderMemory();
    });
    body().querySelector('.mem-add').onsubmit = async (e) => {
      e.preventDefault();
      const inp = e.target.querySelector('input'), text = inp.value.trim();
      if (!text) return;
      try { await api('/memory', { method: 'POST', body: JSON.stringify({ text }) }); inp.value = ''; } catch (err) { toast(err.message); }
      renderMemory();
    };
  }
  function closeMemory() { memView = false; $a('#agent-mem').classList.remove('on'); renderHistory(); }

  function renderHistory() {
    memView = false; $a('#agent-mem')?.classList.remove('on');
    body().innerHTML = '';
    if (!history.length) {
      const c = context();
      const list = c.page === 'hisse' && c.symbol ? SUGGEST.hisse(c.symbol) : c.page === 'fonlar' && c.fund ? SUGGEST.fon(c.fund)
        : c.page === 'fonlar' ? SUGGEST.fonlar((c.fund_basket || []).map((x) => x.code)) : c.page === 'portfoy' ? SUGGEST.portfoy() : SUGGEST.default();
      body().innerHTML = `<div class="msg bot"><p>Merhaba. Ben FinSent'in yapay zekâ asistanıyım; paneldeki isim bir şaka, gerçek Özgür Demirtaş'la bir ilgim yok.</p>
        <p>Bir hisseyi, altını, fonları ya da piyasanın genelini sorabilirsin. Fiyata ve göstergelere, KAP haberlerine, takasa ve model tahminine bakarım;
        gerekirse grafiğe seviye çizer, web'de ve X'te güncel haber ararım.</p>
        <p>İş de yaptırabilirsin: sitedeki verilerle hisse seçip sanal portföy kurarım, portföyünü yeniden dengelerim, toplu alarm hazırlarım, istediğin sayfayı açarım.
        Verini değiştiren işleri (portföy açma, emir, sıfırlama, silme, toplu alarm) önce bir kartta gösteririm; sen onaylamadan hiçbiri yapılmaz.
        Tek istisna, senin istediğin tek bir alarm: onu doğrudan kurarım. Yazdıklarım yatırım tavsiyesi değildir.</p></div>
        <div class="suggest">${list.map((q) => `<button type="button">${esc(q)}</button>`).join('')}</div>`;
      body().querySelectorAll('.suggest button').forEach((btn) => btn.onclick = () => send(btn.textContent));
      return;
    }
    for (const h of history) {
      const d = document.createElement('div');
      d.className = `msg ${h.role === 'user' ? 'user' : 'bot'}`;
      if (h.role === 'user') d.textContent = h.content;
      else d.innerHTML = md(h.content) + cites(h.sources) + plansHtml(h.plans) + (h.meta ? `<div class="meta-line">${h.meta}</div>` : '');
      body().appendChild(d);
    }
    scroll();
  }

  // ---------------------------------------------------------------- chart actions
  window.__pendingChart = window.__pendingChart || [];
  function applyChart(symbol, actions) {
    const cur = context();
    if (symbol && (cur.page !== 'hisse' || (cur.symbol || '').toUpperCase() !== symbol.toUpperCase())) {
      window.__pendingChart.push(...actions);
      location.hash = `#/hisse/${symbol.toUpperCase()}`;
      return;
    }
    if (window.__stock?.apply) window.__stock.apply(actions);
    else window.__pendingChart.push(...actions);
  }

  // ---------------------------------------------------------------- send
  async function send(text) {
    text = (text || '').trim();
    if (!text || busy) return;
    busy = true;
    $a('#agent-send').disabled = true;
    if (memView) renderHistory();                        // the memory list was open: back to the conversation
    if (!history.length) body().innerHTML = '';
    history.push({ role: 'user', content: text });
    const u = document.createElement('div'); u.className = 'msg user'; u.textContent = text; body().appendChild(u);
    const bot = document.createElement('div'); bot.className = 'msg bot';
    bot.innerHTML = '<div class="steps"></div><div class="answer"><span class="typing"><i></i><i></i><i></i></span><span class="typing-s"></span></div><div class="plans"></div>';
    body().appendChild(bot); scroll();
    const steps = bot.querySelector('.steps'), answer = bot.querySelector('.answer'), plans = bot.querySelector('.plans');
    const stepEls = {};                                        // tool name -> its rows still running, oldest first
    live = [];
    const t0 = performance.now();
    // a planning turn can take half a minute or more: past the first seconds the wait is counted beside the dots
    const tick = setInterval(() => {
      const el = answer.querySelector('.typing-s'), secs = Math.round((performance.now() - t0) / 1000);
      if (el && secs >= 5) el.textContent = `${secs} sn`;
    }, 1000);
    try {
      let image = null;
      if (snap && typeof lw !== 'undefined' && lw) {
        try { const shot = lw.takeScreenshot(); image = (window.__draw?.composite(shot) || shot).toDataURL('image/png'); } catch { image = null; }
        snap = false; $a('#agent-snap').classList.remove('on');
      }
      const res = await fetch('/api/agent', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, context: context(), history: forModel(history.slice(0, -1).slice(-10)), image }) });
      if (!res.ok || !res.body) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.error || res.statusText);
      }
      const reader = res.body.getReader(), dec = new TextDecoder();
      let buf = '', done = false;
      while (!done) {
        const r = await reader.read();
        if (r.done) break;
        buf += dec.decode(r.value, { stream: true });
        let nl;
        while ((nl = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, nl).trim(); buf = buf.slice(nl + 1);
          if (!line) continue;
          const ev = JSON.parse(line);
          if (ev.type === 'tool') {
            const label = ev.label || TOOL[ev.name] || ev.name;
            const a = ev.args || {}, n = (x) => (Array.isArray(x) && x.length ? x.length : 0);
            const arg = [a.symbol, a.a && `${a.a}/${a.b}`, a.interval, a.strategy,
              ev.name === 'rank_stocks' && [{ bist: 'BIST', crypto: 'kripto', us: 'ABD' }[a.market || 'bist'], a.limit && `ilk ${a.limit}`].filter(Boolean).join(' · '),
              n(a.positions) && `${n(a.positions)} varlık`, n(a.orders) && `${n(a.orders)} emir`, n(a.targets) && `${n(a.targets)} hedef`, n(a.alerts) && `${n(a.alerts)} alarm`,
              ev.name === 'open_app_page' && a.page].filter(Boolean).join(' · ');
            const el = document.createElement('div'); el.className = 'step';
            el.innerHTML = `<span class="s-ic"><span class="spinner" style="width:10px;height:10px;border-width:1.5px"></span></span><span>${esc(label)}</span><span class="s-arg">${esc(arg)}</span>`;
            steps.appendChild(el); (stepEls[ev.name] = stepEls[ev.name] || []).push(el); scroll();
            if (ev.server) setTimeout(() => { el.classList.add('done'); el.querySelector('.s-ic').textContent = '✓'; }, 400);
          } else if (ev.type === 'tool_done') {
            if (ev.name === 'create_alert') window.dispatchEvent(new Event('finsent:alerts'));
            const el = (stepEls[ev.name] || []).shift();
            if (el) { el.classList.add(ev.ok ? 'done' : 'fail'); el.querySelector('.s-ic').textContent = ev.ok ? '✓' : '!'; }
          } else if (ev.type === 'plan' && ev.plan && ev.plan.id) {
            const rec = P.record(ev.plan, SESSION);                 // drawn at once: the user reads the card while the summary is written
            live.push(rec);
            plans.insertAdjacentHTML('beforeend', P.card(rec, SESSION));
            plans.lastElementChild.classList.add('is-new');         // fades in once; later redraws of the card do not
            scroll();
          } else if (ev.type === 'nav') {
            const to = P.navTarget(ev);
            if (to) goTo(to.hash, to.market);
          } else if (ev.type === 'lab') {
            window.__labHandoff = { description: ev.description, symbols: ev.symbols, from: ev.from, to: ev.to };
            if (location.hash.startsWith('#/strateji') && window.labReceive) window.labReceive();
            else location.hash = '#/strateji';
          } else if (ev.type === 'chart') {
            applyChart(ev.symbol, ev.actions || []);
          } else if (ev.type === 'answer') {
            const secs = ((performance.now() - t0) / 1000).toFixed(0);
            const meta = `${ev.usage?.tool_calls || 0} araç · ${secs} sn · yapay zekâ · ${esc(ev.model || 'Grok')}`;      // the engine, named plainly
            const sources = window.AgentMd.sources(ev.citations, ev.text);
            answer.innerHTML = md(ev.text) + cites(sources);
            bot.insertAdjacentHTML('beforeend', `<div class="meta-line">${meta}</div>`);
            history.push({ role: 'assistant', content: ev.text, meta, ...(sources.length ? { sources } : {}), ...(live.length ? { plans: live } : {}) }); save();
            live = [];
            done = true;
          } else if (ev.type === 'error') {
            throw new Error(ev.text);
          }
        }
      }
      if (!done) throw new Error('Bağlantı yanıt gelmeden kapandı.');
    } catch (e) {
      answer.innerHTML = `<div class="msg err">${String(e.message || e).replace(/</g, '&lt;')}</div>`;
      // a card that was already shown stays a card (it can still be confirmed); without one the turn is forgotten
      if (live.length) history.push({ role: 'assistant', content: 'Plan hazırlandı ama yanıt tamamlanamadı.', plans: live }); else history.pop();
      live = [];
      save();
    }
    clearInterval(tick);
    busy = false;
    $a('#agent-send').disabled = false;
    scroll();
    window.dispatchEvent(new Event('finsent:llm'));     // one more of the day's paid calls is used
  }

  // ---------------------------------------------------------------- wiring
  function toggle(open) {
    document.body.classList.toggle('agent-open', open ?? !document.body.classList.contains('agent-open'));
    if (document.body.classList.contains('agent-open')) { renderCtx(); renderHistory(); setTimeout(() => $a('#agent-text').focus(), 300); }
    try { localStorage.setItem('finsent.agent.open', document.body.classList.contains('agent-open') ? '1' : '0'); } catch { /* ignore */ }
    window.dispatchEvent(new Event('resize'));
  }
  // Pages hand a ready question to the panel (their "ask" buttons): open it, then ask.
  window.askAgent = (text) => { toggle(true); send(text); };
  $a('#agent-toggle').onclick = () => toggle();
  $a('#agent-close').onclick = () => toggle(false);
  $a('#agent-new').onclick = () => { history = []; save(); renderHistory(); };
  $a('#agent-mem').onclick = () => (memView ? closeMemory() : renderMemory());
  $a('#agent-snap').onclick = () => {
    if (typeof lw === 'undefined' || !lw) { toast('Grafik görüntüsü için bir hisse sayfası açık olmalı'); return; }
    snap = !snap; $a('#agent-snap').classList.toggle('on', snap);
    toast(snap ? 'Grafik görüntüsü bir sonraki mesaja eklenecek' : 'Grafik görüntüsü kaldırıldı');
  };
  const ta = $a('#agent-text');
  ta.addEventListener('input', () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(140, ta.scrollHeight)}px`; });
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $a('#agent-form').requestSubmit(); } });
  $a('#agent-form').onsubmit = (e) => { e.preventDefault(); const t = ta.value; ta.value = ''; ta.style.height = 'auto'; send(t); };
  document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); toggle(); } });
  window.addEventListener('hashchange', () => { if (document.body.classList.contains('agent-open')) { renderCtx(); if (!history.length) renderHistory(); } });
  window.addEventListener('finsent:chart', renderCtx);
  try { if (localStorage.getItem('finsent.agent.open') === '1') toggle(true); } catch { /* ignore */ }

  // ---------------------------------------------------------------- alerts
  const KIND_ICON = { price_above: '▲', price_below: '▼', rsi_above: 'RSI ▲', rsi_below: 'RSI ▼', change_above: '% ▲', change_below: '% ▼' };
  async function refreshAlerts() {
    let r;
    try { r = await fetch('/api/alerts').then((x) => x.json()); } catch { return; }
    const n = $a('#bell-n');
    n.textContent = r.unseen || ''; n.classList.toggle('on', r.unseen > 0);
    const menu = $a('#bell-menu');
    // on a stock page the menu offers that stock's form at the top (watchlist.js AlertForm); elsewhere it says where to set one
    const sym = /^#\/hisse\/[^/]+/.test(location.hash) && window.__stock?.sym && window.AlertForm ? window.__stock.sym : null;
    const head = sym ? `<button class="btn sm al-new" type="button" data-sym="${esc(sym)}">+ ${esc(sym)} için alarm kur</button>` : '';
    menu.innerHTML = head + (r.alerts.length ? r.alerts.map((a) => `<div class="al ${a.triggered_at ? 'fired' : ''}"><span class="ai"></span>
        <div><div><a href="#/hisse/${esc(a.symbol)}"><b>${esc(a.symbol)}</b></a> ${KIND_ICON[a.kind] || ''} ${esc(a.text.replace(a.symbol + ' ', ''))}</div>
        <div class="muted small">${a.triggered_at ? `Tetiklendi: ${esc(a.triggered_at.slice(0, 16))} · değer ${esc(a.triggered_value)}` : 'Bekliyor'}${a.note ? ` · ${esc(a.note)}` : ''}</div></div>
        <button class="x" data-id="${Number(a.id)}" title="Sil">✕</button></div>`).join('')
      : `<div class="empty">Alarm yok. Hisse sayfasındaki "Alarm kur" düğmesiyle kurabilir ya da asistana "THYAO 310 TL'yi geçerse haber ver" diyebilirsin.</div>`);
    menu.querySelector('.al-new')?.addEventListener('click', (e) => {
      e.stopPropagation(); menu.classList.remove('open');
      const q = window.__stock?.quote;
      window.AlertForm.open(sym, q && window.__stock.sym === sym ? q.price : null);
    });
    menu.querySelectorAll('.x').forEach((b) => b.onclick = async (e) => { e.stopPropagation(); await fetch(`/api/alerts/${b.dataset.id}/delete`, { method: 'POST' }); refreshAlerts(); });
  }
  async function checkAlerts() {
    try {
      // from a hidden tab the check still runs (it raises the desktop notification) but is not counted as use of the
      // session, so a browser left alone still reaches the idle end of a session that is not remembered
      const r = await fetch('/api/alerts/check', { method: 'POST', headers: document.hidden ? { 'X-FinSent-Background': '1' } : {} }).then((x) => x.json());
      for (const f of r.fired || []) {
        // one the host saw fire while no page was open carries its time (f.at): it is told with it, not as "now"
        const when = f.at ? `${ftime(f.at)} itibarıyla ${f.current}` : `şu an ${f.current}`;
        toast(`🔔 ${f.text} — ${when}`);
        try { if (window.Notification && Notification.permission === 'granted') new Notification('FinSent alarmı', { body: `${f.text} (${when})${f.note ? ' · ' + f.note : ''}` }); } catch { /* ignore */ }
      }
      if ((r.fired || []).length) refreshAlerts();
    } catch { /* offline */ }
  }
  $a('#bell').onclick = async (e) => {
    e.stopPropagation();
    const m = $a('#bell-menu'); m.classList.toggle('open');
    if (m.classList.contains('open')) {
      await refreshAlerts();
      fetch('/api/alerts/seen', { method: 'POST' }).then(() => { $a('#bell-n').classList.remove('on'); });
      try { if (window.Notification && Notification.permission === 'default') Notification.requestPermission(); } catch { /* ignore */ }
    }
  };
  document.addEventListener('click', (e) => { if (!e.target.closest('.bell-wrap')) $a('#bell-menu').classList.remove('open'); });
  window.addEventListener('finsent:alerts', refreshAlerts);
  refreshAlerts(); checkAlerts(); setInterval(checkAlerts, 60000);
})();
