// FinSent - sharing the app with invited people: who is signed in, what they may use, their
// feedback and the owner's answers, and the notices a shared copy needs (first visit, a new
// version went live, the session ended). At home (no sign-in) only the feedback inbox shows.
'use strict';
(() => {
  let ME = { email: null, owner: true, shared: false, logout: null, version: null, llm: null, feedback: { new: 0, answers: 0 } };
  window.finsentMe = () => ME;

  const KIND = { hata: 'Hata', oneri: 'Öneri', soru: 'Soru' };
  const STATE = { yeni: ['Yeni', 'acc'], okundu: ['Okundu', ''], tamam: ['Tamamlandı', 'pos'] };
  const el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };

  // ---------------------------------------------------------------- the bar at the top: new version, session ended
  const bar = el('<div class="sysbar" id="sysbar" role="status"><span></span><button class="btn sm primary" type="button"></button></div>');
  document.body.appendChild(bar);
  function showBar(text, action, fn) {
    bar.querySelector('span').textContent = text;
    const b = bar.querySelector('button'); b.textContent = action; b.onclick = fn;
    bar.classList.add('on');
  }
  const reload = () => location.reload();

  // ---------------------------------------------------------------- dialogs
  function dialog(title, body, foot = '') {
    const d = el(`<dialog class="dlg"><div class="dlg-head"><h2>${esc(title)}</h2>
      <button class="icon-btn" type="button" data-close title="Kapat"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>
      <div class="dlg-body">${body}</div>${foot ? `<div class="dlg-foot">${foot}</div>` : ''}</dialog>`);
    document.body.appendChild(d);
    d.addEventListener('close', () => d.remove());
    d.addEventListener('click', (e) => { if (e.target === d || e.target.closest('[data-close]')) d.close(); });
    d.showModal();
    return d;
  }

  // ---------------------------------------------------------------- first visit of a guest
  function welcome() {
    const key = `finsent.welcome.1.${ME.email}`;
    try { if (localStorage.getItem(key)) return; } catch { return; }
    const limit = ME.llm && ME.llm.limit !== null ? ME.llm.limit : null;
    const d = dialog('FinSent\'e hoş geldin', `<p class="dlg-lead">Bu uygulama herkese açık değil; yalnızca davet edilen kişiler kullanıyor. Başlamadan bilmen gerekenler:</p>
      <ul class="dlg-list">
        <li><b>Yatırım tavsiyesi değildir.</b> Gördüğün her şey geçmiş veriye dayanan analizdir; sanal portföyler gerçek emir göndermez.</li>
        <li><b>Veriler kişisel kullanım içindir.</b> Fiyat, takas ve aracı kurum verileri lisanslı kaynaklardan gelir; ekran görüntüsünü ve veriyi başkalarıyla paylaşma, bağlantıyı başkasına verme.</li>
        <li><b>Senin alanın sana özel.</b> Sanal portföylerin, stratejilerin, alarmların ve grafik çizimlerin yalnızca sana görünür.</li>
        <li><b>Yapay zekâ sınırlı.</b> ${limit !== null ? `Asistan ve diğer yapay zekâ özellikleri günde ${limit} kullanımla sınırlı` : 'Asistan ve diğer yapay zekâ özellikleri günlük bir kotayla sınırlı'}; kota gece yarısı sıfırlanır.</li>
        <li><b>Gördüğünü yaz.</b> Bir hata, eksik ya da fikir olursa üstteki <i>Geri bildirim</i> düğmesinden yaz; mesajın, giriş adresinle birlikte yalnızca uygulamanın sahibine gider.</li>
      </ul>
      <p class="note">Veriler gecikmeli olabilir; uygulama sahibinin bilgisayarı kapalıyken site açılmaz.</p>`,
      '<button class="btn primary" type="button" data-close>Anladım</button>');
    d.addEventListener('close', () => { try { localStorage.setItem(key, '1'); } catch { /* private mode */ } });
  }

  // ---------------------------------------------------------------- feedback
  const fbItem = (m, owner) => {
    const [st, cls] = STATE[m.status] || [m.status, ''];
    const meta = m.meta || {};
    const where = [m.page ? `<a href="${esc(m.page)}" data-close>${esc(m.page)}</a>` : '', meta.market ? esc(meta.market) : '', meta.viewport ? esc(meta.viewport) : ''].filter(Boolean).join(' · ');
    return `<div class="fb-item" data-id="${Number(m.id)}">
      <div class="fb-meta"><span class="pill">${esc(KIND[m.kind] || m.kind)}</span><span class="pill ${cls}">${esc(st)}</span>
        ${owner ? `<b>${m.from ? esc(m.from) : 'Sen'}</b>` : ''}<span>${fdate(m.created_at, true)}</span>${where ? `<span>${where}</span>` : ''}</div>
      <div class="fb-text">${esc(m.message)}</div>
      ${m.reply ? `<div class="callout fb-reply"><div class="muted small">${owner ? 'Yanıtın' : 'Yanıt'} · ${fdate(m.replied_at, true)}</div><div class="fb-text">${esc(m.reply)}</div></div>` : ''}
      ${owner ? `<div class="fb-act">${m.status !== 'okundu' ? '<button class="btn sm" type="button" data-st="okundu">Okundu</button>' : ''}
        ${m.status !== 'tamam' ? '<button class="btn sm" type="button" data-st="tamam">Tamamlandı</button>' : ''}
        ${m.from ? `<button class="btn sm" type="button" data-reply>${m.reply ? 'Yanıtı değiştir' : 'Yanıtla'}</button>` : ''}</div>` : ''}</div>`;
  };

  async function openFeedback() {
    const owner = ME.owner;
    const d = dialog(owner ? 'Geri bildirimler' : 'Geri bildirim', owner
      ? '<div id="fb-list"><div class="empty">Yükleniyor…</div></div>'
      : `<form id="fb-form"><div class="seg" id="fb-kind" role="group" aria-label="Tür">
          <button type="button" data-k="hata">Hata</button><button type="button" data-k="oneri" class="on">Öneri</button><button type="button" data-k="soru">Soru</button></div>
        <textarea class="field" id="fb-text" maxlength="4000" placeholder="Ne gördün, ne bekliyordun? Kısa da olur."></textarea>
        <div class="fb-send"><span class="note">Bulunduğun sayfa (${esc(location.hash || '#/piyasa')}) ve giriş adresin mesaja eklenir.</span>
          <button class="btn primary" type="submit">Gönder</button></div></form>
        <h3 class="dlg-h3">Gönderdiklerin</h3><div id="fb-list"><div class="empty">Yükleniyor…</div></div>`);
    const list = d.querySelector('#fb-list');
    const load = async () => {
      let r;
      try { r = await api('/feedback'); } catch (e) { list.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
      list.innerHTML = r.items.length ? r.items.map((m) => fbItem(m, owner)).join('')
        : `<div class="empty">${owner ? 'Henüz geri bildirim yok. Uygulamayı paylaştığın kişilerin yazdıkları burada görünür.' : 'Henüz bir şey yazmadın.'}</div>`;
      if (!owner && ME.feedback.answers) { api('/feedback/seen', { method: 'POST', body: '{}' }).catch(() => {}); ME.feedback.answers = 0; badge(); }
      if (owner) { ME.feedback.new = r.new; badge(); }
    };
    if (owner) {
      list.onclick = async (e) => {
        const item = e.target.closest('.fb-item'); if (!item) return;
        const id = item.dataset.id;
        const st = e.target.closest('[data-st]');
        if (st) { st.disabled = true; try { await api(`/feedback/${id}`, { method: 'POST', body: JSON.stringify({ status: st.dataset.st }) }); } catch (err) { toast(err.message); } load(); return; }
        if (e.target.closest('[data-reply]') && !item.querySelector('.fb-reply-form')) {
          const old = item.querySelector('.fb-reply .fb-text')?.textContent || '';
          const f = el(`<form class="fb-reply-form"><textarea class="field" maxlength="4000" placeholder="Yanıtın yalnızca bu kişiye görünür."></textarea>
            <div class="fb-send"><span class="note">Boş bırakıp kaydedersen yanıt silinir.</span><button class="btn sm primary" type="submit">Kaydet</button></div></form>`);
          f.querySelector('textarea').value = old;
          item.appendChild(f); f.querySelector('textarea').focus();
          f.onsubmit = async (ev) => {
            ev.preventDefault();
            try { await api(`/feedback/${id}`, { method: 'POST', body: JSON.stringify({ reply: f.querySelector('textarea').value }) }); toast('Yanıt kaydedildi'); } catch (err) { toast(err.message); }
            load();
          };
        }
      };
    } else {
      let kind = 'oneri';
      d.querySelectorAll('#fb-kind button').forEach((b) => (b.onclick = () => {
        kind = b.dataset.k; d.querySelectorAll('#fb-kind button').forEach((x) => x.classList.toggle('on', x === b));
      }));
      const text = d.querySelector('#fb-text');
      setTimeout(() => text.focus(), 50);
      d.querySelector('#fb-form').onsubmit = async (ev) => {
        ev.preventDefault();
        const message = text.value.trim();
        if (message.length < 3) { toast('Birkaç kelime yaz'); return; }
        const btn = ev.target.querySelector('button[type=submit]'); btn.disabled = true;
        try {
          await api('/feedback', { method: 'POST', body: JSON.stringify({ kind, message, page: location.hash || '#/piyasa',
            meta: { market: typeof MARKET === 'string' ? MARKET : '', viewport: `${window.innerWidth}x${window.innerHeight}`, version: ME.version || '' } }) });
          text.value = ''; toast('Teşekkürler, mesajın iletildi');
          load();
        } catch (err) { toast(err.message); }
        btn.disabled = false;
      };
    }
    load();
  }
  window.openFeedback = openFeedback;

  function badge() {
    const n = ME.owner ? ME.feedback.new : ME.feedback.answers;
    const b = document.getElementById('fb-n'); if (!b) return;
    b.textContent = n || ''; b.classList.toggle('on', n > 0);
    const btn = document.getElementById('fb-btn');
    if (btn) btn.title = ME.owner ? (n ? `${n} yeni geri bildirim` : 'Geri bildirimler') : (n ? 'Mesajına yanıt var' : 'Geri bildirim yaz');
  }

  // ---------------------------------------------------------------- who is signed in, how much is left
  function renderWho() {
    const foot = document.getElementById('llm-quota');
    if (foot) foot.textContent = ME.llm && ME.llm.limit !== null ? `Yapay zekâ: bugün ${ME.llm.used}/${ME.llm.limit}` : '';
    const wrap = document.getElementById('who-wrap'); if (!wrap) return;
    wrap.hidden = !(ME.shared && ME.email);
    if (wrap.hidden) return;
    document.getElementById('who').textContent = ME.email.split('@')[0].slice(0, 18);
    document.getElementById('who').title = ME.email;
    document.getElementById('who-menu').innerHTML = `<div class="who-mail">${esc(ME.email)}</div>
      <div class="muted small">${ME.owner ? 'Uygulamanın sahibi' : 'Davetli kullanıcı'}</div>
      ${ME.logout ? `<a class="btn sm" href="${esc(ME.logout)}">Çıkış yap</a>` : ''}`;
  }

  async function refresh() {
    let r;
    try { r = await api('/me'); } catch { return false; }
    const before = ME.version;
    ME = r;
    renderWho(); badge();
    // the files being served changed since this page loaded: a new version went live
    if (ME.shared && before && r.version && r.version !== before) showBar('Uygulamanın yeni sürümü yayınlandı.', 'Yenile', reload);
    return true;
  }
  window.addEventListener('finsent:llm', () => { refresh(); });

  // ---------------------------------------------------------------- the owner's view of sharing (Sistem page)
  window.renderSharing = async (host) => {
    if (!ME.owner) return;
    host.innerHTML = `<div class="card" style="margin-top:16px"><div class="card-head"><h2>Paylaşım</h2>
      <span class="hint">${ME.shared ? 'Bu, davetlilerin gördüğü yayın kopyası' : 'Davet ettiğin kişiler ve kullanımları'}</span></div><div id="sh-body">${skel(120)}</div></div>`;
    let r;
    try { r = await api('/users'); } catch (e) { $('#sh-body', host).innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    const guests = r.users.filter((u) => !u.is_owner);
    const rows = r.users.map((u) => `<tr><td>${esc(u.email)}${u.is_owner ? ' <span class="pill acc">sen</span>' : ''}</td>
      <td class="muted">${fdate(u.first_seen)}</td><td>${fdate(u.last_seen, true)}</td>
      <td class="num">${num(u.llm_today, 0)}${u.is_owner ? '' : ` / ${num(r.limits.per_guest, 0)}`}</td><td class="num">${num(u.llm_week, 0)}</td>
      <td class="num">${num(u.portfolios, 0)}</td><td class="num">${num(u.strategies, 0)}</td><td class="num">${num(u.messages, 0)}</td></tr>`).join('');
    $('#sh-body', host).innerHTML = `<div class="stats" style="margin-bottom:14px">
        <div class="stat"><div class="l">Giriş yapan davetli</div><div class="v num">${num(guests.length, 0)}</div></div>
        <div class="stat"><div class="l">Davetlilerin bugünkü yapay zekâ kullanımı</div><div class="v num">${num(r.guests_today, 0)} <span class="muted small">/ ${num(r.limits.all_guests, 0)}</span></div></div>
        <div class="stat"><div class="l">Senin bugünkü kullanımın</div><div class="v num">${num(r.owner_today, 0)}</div></div>
        <div class="stat"><div class="l">Yeni geri bildirim</div><div class="v num">${num(ME.feedback.new, 0)}</div><div class="d"><a href="#" id="sh-fb">Geri bildirimleri aç →</a></div></div></div>
      ${r.users.length ? `<div class="tbl-wrap"><table class="tbl wt"><thead><tr><th>E-posta</th><th>İlk giriş</th><th>Son giriş</th><th class="num">YZ bugün</th><th class="num">YZ 7 gün</th>
        <th class="num">Portföy</th><th class="num">Strateji</th><th class="num">Mesaj</th></tr></thead><tbody>${rows}</tbody></table></div>`
        : '<div class="empty">Paylaşılan adresten henüz kimse giriş yapmadı. Kurulum ve davet adımları: docs/paylasim.md</div>'}
      <p class="note" style="margin:12px 0 0">Kimin girebileceğini Cloudflare'deki erişim politikası belirler; burada yalnızca giriş yapmış olanlar görünür. Kişi başı günlük yapay zekâ kotası ${num(r.limits.per_guest, 0)} çağrıdır.</p>`;
    $('#sh-fb', host).onclick = (e) => { e.preventDefault(); openFeedback(); };
  };

  // ---------------------------------------------------------------- start
  window.initShare = async () => {
    const right = document.querySelector('.topbar-right');
    const toggle = document.getElementById('agent-toggle');
    if (right && !document.getElementById('fb-btn')) {
      right.insertBefore(el(`<div class="bell-wrap"><button class="icon-btn" id="fb-btn" type="button" title="Geri bildirim">
        <svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg><span class="bell-n" id="fb-n"></span></button></div>`), toggle);
      right.appendChild(el('<div class="who-wrap" id="who-wrap" hidden><button class="btn sm" id="who" type="button"></button><div class="bell-menu who-menu" id="who-menu"></div></div>'));
      document.getElementById('fb-btn').onclick = openFeedback;
      document.getElementById('who').onclick = (e) => { e.stopPropagation(); document.getElementById('who-menu').classList.toggle('open'); };
      document.addEventListener('click', (e) => { if (!e.target.closest('.who-wrap')) document.getElementById('who-menu')?.classList.remove('open'); });
    }
    const foot = document.getElementById('llm-status');
    if (foot && !document.getElementById('llm-quota')) foot.insertAdjacentHTML('afterend', '<div class="sidebar-foot" id="llm-quota" style="margin-top:6px"></div>');
    if (!(await refresh())) return;
    // new feedback, an answer, a new version published under the visitor's feet: look every few minutes
    setInterval(() => { if (!document.hidden) refresh(); }, 180000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    if (!ME.shared) return;
    if (!ME.owner) welcome();
    // the sign-in at Cloudflare lasts a day or so; after that every request is turned away
    let told = 0;
    const ended = () => {
      if (Date.now() - told < 30000) return;
      told = Date.now();
      showBar('Bağlantı kesildi ya da oturumun sona erdi.', 'Yeniden giriş yap', reload);
    };
    window.addEventListener('finsent:signedout', ended);
    window.addEventListener('finsent:unreachable', ended);
  };
})();
