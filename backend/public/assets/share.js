// FinSent - sharing the app with invited people: who is signed in (the name and initials in the header, the menu
// with the profile and signing out), what they may use, their feedback and the owner's answers, the notices a shared
// copy needs (first visit, a new version went live, the session ended, no password yet), and the owner's Sistem card
// of who is let in. At home (no sign-in) only the feedback inbox shows.
'use strict';
(() => {
  let ME = { email: null, owner: true, shared: false, logout: null, version: null, llm: null, feedback: { new: 0, answers: 0 }, name: null, password: null, session: null };
  window.finsentMe = () => ME;

  // ---- pure: header and banner helpers (backend/tests/js/share.test.js) ----
  const MONTHS_LONG = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
  const firstChar = (s) => [...String(s ?? '')][0] || '';
  // The avatar's letters: the first and the last word of the name, in Turkish capitals (ılgaz -> I, işıl -> İ); without a name,
  // the first letter of the address.
  function initials(name, email) {
    const words = String(name ?? '').trim().split(/\s+/).filter(Boolean);
    if (words.length) return `${firstChar(words[0])}${words.length > 1 ? firstChar(words[words.length - 1]) : ''}`.toLocaleUpperCase('tr');
    return firstChar(String(email ?? '').trim()).toLocaleUpperCase('tr');
  }
  // The name beside the avatar: the first word, at most 14 characters; without a name, the address before the @.
  function shortName(name, email) {
    const first = String(name ?? '').trim().split(/\s+/)[0] || String(email ?? '').split('@')[0] || '';
    const chars = [...first];
    return chars.length > 14 ? `${chars.slice(0, 13).join('')}…` : first;
  }
  // "14 Ocak" from "2027-01-14 10:02:11"
  function dayMonth(ts) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(ts ?? ''));
    return m ? `${Number(m[3])} ${MONTHS_LONG[Number(m[2]) - 1]}` : '';
  }
  // Whole days from one calendar day (YYYY-MM-DD) to the day of a time; null when either cannot be read.
  function daysTo(fromIso, ts) {
    const a = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(fromIso ?? '')), b = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(ts ?? ''));
    if (!a || !b) return null;
    return Math.round((Date.UTC(+b[1], b[2] - 1, +b[3]) - Date.UTC(+a[1], a[2] - 1, +a[3])) / 864e5);
  }
  // The strip that asks a guest without a password to set one: hide | show | sticky (the session ends within three days,
  // it cannot be put off) | vouch (a session the old e-mail-only door opened: the owner must vouch for it first).
  function nagState(me, todayIso, dismissedIso) {
    if (!me || !me.shared || me.owner || me.signin !== 'approval' || me.password !== false) return 'hide';
    if (me.session && me.session.via === 'onaysiz') return 'vouch';
    const left = daysTo(todayIso, me.session && me.session.ends_at);
    if (left !== null && left <= 3) return 'sticky';
    if (dismissedIso && dismissedIso === todayIso) return 'hide';
    return 'show';
  }
  // ---- end pure ----

  const KIND = { hata: 'Hata', oneri: 'Öneri', soru: 'Soru' };
  const STATE = { yeni: ['Yeni', 'acc'], okundu: ['Okundu', ''], tamam: ['Tamamlandı', 'pos'] };
  const el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };

  // ---------------------------------------------------------------- the bar at the top: new version, session ended, server out of reach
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
        <li><b>Yatırım tavsiyesi değildir.</b> Gördüğün her şey geçmiş veriye dayanan analizdir; sanal portföyler gerçek emir göndermez. Binance sayfası davetliler için yalnızca deneme ağında (sahte parayla) çalışır.</li>
        <li><b>Veriler kişisel kullanım içindir.</b> Fiyat, takas ve aracı kurum verileri lisanslı kaynaklardan gelir; ekran görüntüsünü ve veriyi başkalarıyla paylaşma, bağlantıyı başkasına verme.</li>
        <li><b>Senin alanın sana özel.</b> Sanal portföylerin, stratejilerin, alarmların ve grafik çizimlerin yalnızca sana görünür.</li>
        <li><b>Yapay zekâ sınırlı.</b> ${limit !== null ? `Asistan ve diğer yapay zekâ özellikleri günde ${limit} kullanımla sınırlı` : 'Asistan ve diğer yapay zekâ özellikleri günlük bir kotayla sınırlı'}; kota gece yarısı sıfırlanır.</li>
        <li><b>Girişin.</b> Öbür cihazlarından e-posta ve şifrenle girersin. Şifreni unutursan giriş sayfasındaki "Davetle kayıt ol"dan yeni şifre belirlersin; uygulamanın sahibi onaylar. Adını ve oturumlarını Profil sayfasında görürsün.</li>
        <li><b>Gördüğünü yaz.</b> Bir hata, eksik ya da fikir olursa üstteki <i>Geri bildirim</i> düğmesinden yaz; mesajın, giriş adresinle birlikte yalnızca uygulamanın sahibine gider.</li>
      </ul>
      <p class="note">Veriler gecikmeli olabilir. Site bir süre kullanılmazsa uykuya geçer; ilk açılış bir dakika kadar sürebilir.</p>`,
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
    // people waiting to be let in: a mark on the Sistem menu item, and one line when the number grows
    const waiting = ME.owner && ME.access ? ME.access.pending : 0;
    const nav = document.querySelector('.sidebar nav a[data-route="sistem"]');
    if (nav) {
      let mark = nav.querySelector('.nav-n');
      if (!mark) { mark = document.createElement('span'); mark.className = 'nav-n'; nav.appendChild(mark); }
      mark.textContent = waiting || ''; mark.classList.toggle('on', waiting > 0);
      nav.title = waiting ? `${waiting} kişi erişim bekliyor` : '';
      window.Tabbar?.sync();                            // on a phone the mark shows on the "Menü" tab
    }
    if (waiting > badge.seen) toast(`${waiting} kişi erişim bekliyor · Sistem sayfasından onayla`);
    badge.seen = waiting;
    if (waiting !== badge.shown && document.getElementById('sh-access')) window.renderSharing(document.getElementById('y-share'));
    badge.shown = waiting;
  }
  badge.seen = 0; badge.shown = 0;

  // ---------------------------------------------------------------- who is signed in, how much is left
  const noPassword = () => ME.signin === 'approval' && !ME.owner && ME.password === false;
  function renderWho() {
    const foot = document.getElementById('llm-quota');
    if (foot) foot.textContent = ME.llm && ME.llm.limit !== null ? `Yapay zekâ: bugün ${ME.llm.used}/${ME.llm.limit}` : '';
    const wrap = document.getElementById('who-wrap'); if (!wrap) return;
    wrap.hidden = !(ME.shared && ME.email);
    if (wrap.hidden) return;
    const name = ME.name || '', bare = noPassword();
    const who = document.getElementById('who');
    who.innerHTML = `<span class="who-av">${esc(initials(name, ME.email))}${bare ? '<span class="who-dot" role="img" aria-label="Şifre belirlenmedi"></span>' : ''}</span><span class="who-name">${esc(shortName(name, ME.email))}</span>`;
    who.title = name ? `${name} · ${ME.email}` : ME.email;
    who.setAttribute('aria-label', `${name || ME.email}${bare ? ' · Şifre belirlenmedi' : ''}`);
    document.getElementById('who-menu').innerHTML = `${name ? `<div class="who-full">${esc(name)}</div>` : ''}<div class="who-mail">${esc(ME.email)}</div>
      <div class="muted small">${ME.owner ? 'Uygulamanın sahibi' : 'Davetli kullanıcı'}</div>
      ${bare ? '<a class="who-warn small" href="#/profil/sifre"><span class="who-dot-i"></span>Şifre belirlenmedi</a>' : ''}
      <a class="btn sm" href="#/profil">Profil ve oturumlar</a>
      ${ME.logout ? `<a class="btn sm" href="${esc(ME.logout)}">Çıkış yap</a>` : ME.signin === 'approval' ? '<button class="btn sm" type="button" id="who-out">Çıkış yap</button>' : ''}`;
    const out = document.getElementById('who-out');
    if (out) out.onclick = () => { document.getElementById('who-menu').classList.remove('open'); signOut(); };
  }

  // Signing out. A guest without a password is asked first: without one, this device needs the invite code and the
  // owner's approval again. The sign-in page then says "Çıkış yaptın." and comes back to the same page.
  async function leave() {
    try { await api('/giris/cik', { method: 'POST', body: '{}' }); } catch { /* the session is gone either way */ }
    try { sessionStorage.setItem('finsent.out', '1'); } catch { /* private mode */ }
    location.reload();
  }
  function signOut() {
    if (!noPassword()) return leave();
    const d = dialog('Henüz şifren yok', '<p class="dlg-lead" style="margin:0">Çıkış yaparsan bu cihaza yeniden girmek için davet kodu ve uygulamanın sahibinin onayı gerekir. Önce şifre belirlemek ister misin?</p>',
      '<button class="btn primary" type="button" data-pw>Şifre belirle</button><button class="btn" type="button" data-out>Yine de çıkış yap</button>');
    d.querySelector('[data-pw]').onclick = () => { d.close(); location.hash = '#/profil/sifre'; };
    d.querySelector('[data-out]').onclick = () => { d.close(); leave(); };
    return Promise.resolve();
  }

  // ---------------------------------------------------------------- the strip for guests without a password
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const nagKey = () => `finsent.pwnag.${ME.email}`;
  function renderNag() {
    const old = document.getElementById('pw-nag');
    let state = 'hide';
    if (!/^#\/profil(\/|$)/.test(location.hash)) {           // the profile page is where the password is set
      let dismissed = null;
      try { dismissed = localStorage.getItem(nagKey()); } catch { /* private mode */ }
      state = nagState(ME, todayIso(), dismissed);
    }
    if (state === 'hide') { if (old) old.remove(); return; }
    const date = dayMonth(ME.session && ME.session.ends_at);
    const lead = '<b>Hesabına şifre belirle.</b>';
    const ends = date ? ` Bu oturum ${date} tarihinde biter; şifre belirlemezsen yeniden davet kodu ve onay gerekecek.` : '';
    const text = state === 'vouch'
      ? '<span><b>Bu cihaz onaysız açıldı.</b> Şifre belirleyebilmen için uygulamanın sahibinin bu oturumu onaylaması gerekiyor; ona yaz.</span>'
      : state === 'sticky'
        ? `<span class="nag-wide">${lead} Başka bir telefondan ya da bilgisayardan e-posta ve şifrenle gireceksin; şifren yoksa yeni bir cihazda davet kodu ve uygulamanın sahibinin onayı gerekir.${ends}</span><span class="nag-narrow">${lead}${ends}</span>`
        : `<span class="nag-wide">${lead} Başka bir telefondan ya da bilgisayardan e-posta ve şifrenle gireceksin; şifren yoksa yeni bir cihazda davet kodu ve uygulamanın sahibinin onayı gerekir.${date ? ` Bu oturum en geç ${date} tarihinde biter.` : ''}</span><span class="nag-narrow">${lead} Öbür cihazlarından e-posta ve şifrenle gireceksin.</span>`;
    const go = state === 'vouch' ? '<a class="btn sm" href="#/profil">Ayrıntı</a>'
      : '<a class="btn sm primary" href="#/profil/sifre"><span class="nag-wide">Şifre belirle</span><span class="nag-narrow">Belirle</span></a>';
    const later = state === 'show' ? '<button class="btn sm nag-wide" type="button" data-later>Sonra</button><button class="x nag-narrow" type="button" data-later title="Sonra" aria-label="Sonra">×</button>' : '';
    const nag = el(`<div class="nag" id="pw-nag" role="region" aria-label="Şifre"><div class="nag-t">${text}</div><div class="nag-act">${go}${later}</div></div>`);
    nag.querySelectorAll('[data-later]').forEach((b) => (b.onclick = () => {
      try { localStorage.setItem(nagKey(), todayIso()); } catch { /* private mode */ }
      nag.remove();
    }));
    if (old) old.replaceWith(nag);
    else document.querySelector('.topbar')?.after(nag);
  }
  window.addEventListener('hashchange', () => { if (ME.shared) renderNag(); });

  // One toast after the sign-in page let the visitor in (giris.js leaves the word in sessionStorage).
  function greet() {
    let kind = null;
    try { kind = sessionStorage.getItem('finsent.hello'); sessionStorage.removeItem('finsent.hello'); } catch { return; }
    if (!kind) return;
    const first = ME.name ? shortName(ME.name, '') : '';
    const hi = first ? `Hoş geldin, ${first}.` : 'Hoş geldin.';
    toast(kind === 'kayit' ? `${hi} Öbür cihazlarından e-posta ve şifrenle girebilirsin.` : hi);
    if (kind === 'kayit') { clearTimeout(toast._t); toast._t = setTimeout(() => document.getElementById('toast')?.classList.remove('show'), 6000); }   // a longer line stays longer
  }

  async function refresh() {
    let r;
    try { r = await api('/me'); } catch { return false; }
    const before = ME.version;
    ME = r;
    renderWho(); badge();
    if (ME.shared) renderNag();
    // the files being served changed since this page loaded: a new version went live
    if (ME.shared && before && r.version && r.version !== before) showBar('Uygulamanın yeni sürümü yayınlandı.', 'Yenile', reload);
    return true;
  }
  window.addEventListener('finsent:llm', () => { refresh(); });
  // for the profile page (profil.js)
  window.finsentDialog = dialog;
  window.finsentRefreshMe = refresh;
  window.finsentSignOut = signOut;

  // ---------------------------------------------------------------- the owner's view of sharing (Sistem page)
  const STATUS = { approved: ['İçeride', 'pos'], pending: ['Onay bekliyor', 'acc'], blocked: ['Engelli', 'neg'] };
  const copy = async (text, done) => {
    try { await navigator.clipboard.writeText(text); toast(done); } catch { window.prompt('Kopyala:', text); }
  };

  // what a waiting request is, as the server reads the address now (pending[].note)
  const NOTE = { new: ['Yeni', ''], device: ['Yeni cihaz', 'acc'], reset: ['Şifre yenileme', 'acc'], old: ['Yeni cihaz (eski istek)', 'acc'] };
  const NOTE_TEXT = {
    old: 'Bu adres zaten içeride. İstek şifreli girişten önce yapıldı, içinde şifre yok: onaylarsan yalnızca bu cihaz içeri alınır, şifresi değişmez. Kodu arkadaşına sormadan onaylama.',
    device: 'Bu adres zaten içeride ama şifresi yok: yeni cihazından giriyor olabilir. Onaylarsan yazdığı şifre belirlenir. Kodu arkadaşına sormadan onaylama.',
    reset: 'Bu adres zaten içeride ve şifresi var: şifresini unutmuş olabilir. Onaylarsan yeni şifresi geçerli olur, bütün oturumları kapanır. Kodu arkadaşına sormadan onaylama.',
  };
  const RESULT = { ok: 'Girdi', failed: 'Hatalı şifre', cleared: 'Hatalı şifre (onaydan önce)', flood: 'Çok sayıda hatalı deneme (sana e-posta gitti)' };
  // profil.js's helpers, read when a list is drawn (profil.js loads after this file)
  const viaText = (v) => esc(window.finsentProfile ? window.finsentProfile.viaLabel(v) : v || 'eski oturum');
  const ago = (ts) => (window.finsentProfile ? esc(window.finsentProfile.when(ts)) : fdate(ts, true));
  const shOpen = new Set();          // whose sessions are unfolded in the Kişiler table (kept across redraws)
  let shLogins = false;              // "Son girişler" left open

  window.renderSharing = async (host) => {
    if (!ME.owner || !host) return;
    if (!host.firstChild) {
      host.innerHTML = `<div class="card" style="margin-top:16px"><div class="card-head"><h2>Paylaşım</h2>
        <span class="hint">${ME.shared ? 'Bu, davetlilerin gördüğü yayın kopyası' : 'Davet ettiğin kişiler ve kullanımları'}</span></div><div id="sh-body">${skel(160)}</div></div>`;
    }
    let u, a;
    try { [u, a] = await Promise.all([api('/users'), api('/access')]); } catch (e) { $('#sh-body', host).innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    ME.access = { pending: a.pending.length }; badge.shown = a.pending.length; badge.seen = Math.max(badge.seen, a.pending.length);
    const approval = a.signin !== 'access';      // people are let in by the owner's approval (at home: that is the default of the shared copy)

    // one row per person: what the door knows (approval sign-in) joined with what they use
    const rows = new Map();
    for (const p of a.people) {
      rows.set(p.email, { email: p.email, name: p.name, status: p.status, devices: p.devices, last: p.last_seen,
        has_password: p.has_password, pass_set_at: p.pass_set_at, fails_today: p.fails_today });
    }
    for (const x of u.users) rows.set(x.email, { ...(rows.get(x.email) || { email: x.email }), ...x, last: x.last_seen || rows.get(x.email)?.last });
    const people = [...rows.values()];
    const guests = people.filter((x) => !x.is_owner);
    const known = new Set(a.people.filter((p) => p.status === 'approved').map((p) => p.email));

    const pending = a.pending.map((r) => {
      const note = NOTE[r.note] ? r.note : known.has(r.email) ? 'device' : 'new';
      const [label, cls] = NOTE[note], again = note !== 'new';
      const shown = again && r.stored_name ? r.stored_name : (r.name || r.email);
      return `<div class="acc-req" data-id="${Number(r.id)}">
        <div><div><span class="pill ${cls}">${label}</span> <b>${esc(shown)}</b> <span class="muted">${esc(r.email)}</span></div>
          ${again && r.name ? `<div class="muted small">yazdığı ad: ${esc(r.name)}</div>` : ''}
          <div class="muted small">${esc(r.device || '')} · ${fdate(r.created_at, true)}${r.ip ? ` · ${esc(r.ip)}` : ''}</div>
          ${again ? `<div class="note" style="color:var(--accent-text)">${NOTE_TEXT[note]}</div>` : ''}</div>
        <div class="acc-code num" title="Arkadaşının ekranındaki doğrulama kodu">${esc(r.code)}</div>
        <div class="acc-act"><button class="btn sm primary" type="button" data-do="approve">Onayla</button>
          <button class="btn sm" type="button" data-do="deny">Reddet</button>${note === 'new' ? '<button class="btn sm" type="button" data-do="block" title="Reddet ve bu adresten gelen istekleri bir daha gösterme">Engelle</button>' : ''}</div></div>`;
    }).join('');

    const invite = !approval ? '' : `<div class="acc-invite">
        <div><div class="l">Davet bağlantısı</div>
          ${a.invite.link ? `<div class="acc-link">${esc(a.invite.link)}</div>`
            : `<div class="acc-link">Davet kodu: <b>${esc(a.invite.code)}</b></div><div class="note">Paylaşım başlayınca bağlantı burada görünür (paylasim.bat).</div>`}
          <div class="note">Davetliler bir kez kayıt olur, sonra her cihazdan e-posta ve şifreleriyle girer. ${a.mail.configured && a.mail.to.length ? `Bu bağlantıyı kullanan biri erişim istediğinde ${esc(a.mail.to.join(', '))} adresine e-posta gelir; oradan ya da buradan onaylarsın.`
            : 'E-posta ayarlı değil: istekler yalnızca burada görünür (.env: RESEND_API_KEY ve FINSENT_OWNER_EMAILS).'}</div></div>
        <div class="acc-act">${a.invite.link ? '<button class="btn sm" type="button" id="sh-copy">Bağlantıyı kopyala</button>' : ''}
          ${a.invite.fixed ? '' : '<button class="btn sm" type="button" id="sh-rotate" title="Eski bağlantıyla artık yeni istek yapılamaz; içeride olanlar etkilenmez">Kodu yenile</button>'}
          ${a.address && a.mail.to.length ? `<button class="btn sm" type="button" id="sh-owner" title="Paylaşılan adreste sahip olarak oturum açmak için tek kullanımlık bağlantı${ME.session ? ' (e-postana gelir)' : ''}">Kendi giriş bağlantım</button>` : ''}</div></div>`;

    // sessions opened by the old e-mail-only door that nobody vouched for yet
    const legacy = (a.legacy || []).map((x) => `<div class="sess-row" data-sid="${Number(x.session_id)}">
        <div class="sess-main"><div><b>${esc(x.name || x.email)}</b> <span class="muted">${esc(x.email)}</span></div>
          <div class="muted small">${esc(x.device || '')}${x.ip ? ` · ${esc(x.ip)}` : ''} · açıldı ${fdate(x.created_at, true)} · son ${ago(x.last_seen)}</div></div>
        <div class="acc-act"><button class="btn sm" type="button" data-legacy="vouch">Tanıdık</button><button class="btn sm" type="button" data-legacy="end">Kapat</button></div></div>`).join('');

    const cols = approval ? 11 : 7;          // the columns of the Kişiler table, for a row of sessions under a person
    const table = people.length ? `<div class="tbl-wrap"><table class="tbl wt sh-tbl"><thead><tr><th>Kişi</th>${approval ? '<th>Durum</th><th>Şifre</th><th class="num">Cihaz</th>' : ''}<th>Son giriş</th>
        <th class="num">YZ bugün</th><th class="num">YZ 7 gün</th><th class="num">Portföy</th><th class="num">Strateji</th><th class="num">Mesaj</th>${approval ? '<th></th>' : ''}</tr></thead><tbody>
        ${people.map((x) => { const [st, cls] = STATUS[x.status] || ['', '']; return `<tr data-email="${esc(x.email)}" data-name="${esc(x.name || '')}">
          <td>${x.name ? `${esc(x.name)} <span class="muted small">${esc(x.email)}</span>` : esc(x.email)}${x.is_owner ? ' <span class="pill acc">sen</span>' : ''}</td>
          ${approval ? `<td>${st ? `<span class="pill ${cls}">${st}</span>` : ''}</td>
            <td>${x.has_password === undefined || x.is_owner ? '' : x.has_password ? `<span class="pill" title="${x.pass_set_at ? `Belirlendi: ${fdate(x.pass_set_at, true)}` : ''}">var</span>` : '<span class="pill acc">yok</span>'}${x.fails_today > 0 ? ` <span class="down small">${num(x.fails_today, 0)} hatalı</span>` : ''}</td>
            <td class="num">${x.devices === undefined ? '' : `<button class="btn sm sh-dev" type="button" data-sessions aria-expanded="${shOpen.has(x.email)}">${num(x.devices, 0)} ▾</button>`}</td>` : ''}
          <td>${x.last ? fdate(x.last, true) : '<span class="muted">–</span>'}</td>
          <td class="num">${num(x.llm_today || 0, 0)}${x.is_owner ? '' : ` / ${num(u.limits.per_guest, 0)}`}</td><td class="num">${num(x.llm_week || 0, 0)}</td>
          <td class="num">${num(x.portfolios || 0, 0)}</td><td class="num">${num(x.strategies || 0, 0)}</td><td class="num">${num(x.messages || 0, 0)}</td>
          ${approval ? `<td class="num"><div class="acc-act" style="justify-content:flex-end;flex-wrap:nowrap">${x.is_owner || !x.status ? '' : x.status === 'blocked' ? '<button class="btn sm" type="button" data-person="unblock">Engeli kaldır</button>'
            : `${x.has_password ? '<button class="btn sm" type="button" data-clear>Şifresini sil</button>' : ''}<button class="btn sm" type="button" data-person="block" title="${x.status === 'approved' ? 'Oturumları hemen sonlanır' : 'Bu adresten gelen istekler bir daha gösterilmez'}">${x.status === 'approved' ? 'Erişimi kaldır' : 'Engelle'}</button>`}</div></td>` : ''}</tr>`; }).join('')}
        </tbody></table></div>` : `<div class="empty">Henüz kimse giriş yapmadı. Kurulum: docs/paylasim.md</div>`;

    const logins = approval && Array.isArray(a.logins) ? `<details class="sh-logins" id="sh-logins"${shLogins ? ' open' : ''}><summary>Son girişler · son 24 saatte ${num(a.fails_today || 0, 0)} hatalı deneme</summary>
        ${a.logins.length ? `<div class="tbl-wrap"><table class="tbl wt sh-tbl"><thead><tr><th>Zaman</th><th>Kişi</th><th>Sonuç</th><th>Cihaz</th><th>IP</th></tr></thead><tbody>
          ${a.logins.map((l) => `<tr><td>${fdate(l.at, true)}</td><td>${l.name ? `${esc(l.name)} <span class="muted small">${esc(l.email)}</span>` : esc(l.email)}</td>
            <td class="${l.result === 'ok' ? '' : 'down'}">${l.result === 'ok' && l.mailed ? 'Girdi · yeni cihaz (sana e-posta gitti)' : esc(RESULT[l.result] || l.result)}</td>
            <td>${esc(l.device || '')}</td><td class="muted">${esc(l.ip || '')}</td></tr>`).join('')}</tbody></table></div>`
          : '<div class="empty">Henüz şifreyle giriş yok.</div>'}</details>` : '';

    $('#sh-body', host).innerHTML = `<div class="stats" style="margin-bottom:14px">
        <div class="stat"><div class="l">İçerideki davetli</div><div class="v num">${num(approval ? guests.filter((x) => x.status === 'approved').length : guests.length, 0)}</div></div>
        <div class="stat"><div class="l">Davetlilerin bugünkü yapay zekâ kullanımı</div><div class="v num">${num(u.guests_today, 0)} <span class="muted small">/ ${num(u.limits.all_guests, 0)}</span></div></div>
        <div class="stat"><div class="l">Senin bugünkü kullanımın</div><div class="v num">${num(u.owner_today, 0)}</div></div>
        <div class="stat"><div class="l">Yeni geri bildirim</div><div class="v num">${num(ME.feedback.new, 0)}</div><div class="d"><a href="#" id="sh-fb">Geri bildirimleri aç →</a></div></div></div>
      ${invite}
      <div id="sh-access">${pending ? `<h3 class="dlg-h3" style="margin-top:16px">Erişim bekleyenler</h3>${pending}` : ''}</div>
      ${legacy ? `<h3 class="dlg-h3" style="margin-top:16px">Onaysız açılmış oturumlar</h3>
        <p class="note" style="margin:0 0 4px">Bir süre, onaylı bir adres davet kodu ve onay olmadan başka bir cihazdan girebiliyordu. Bu yolla açılmış ve hâlâ açık oturumlar aşağıda. Tanıdığın bir cihazsa "Tanıdık" de: o kişi bu cihazdan şifre belirleyebilir. Tanımıyorsan "Kapat".</p>
        <div id="sh-legacy">${legacy}</div>` : ''}
      <h3 class="dlg-h3" style="margin-top:16px">Kişiler</h3>${table}
      ${logins}
      <p class="note" style="margin:12px 0 0">${approval ? 'Davetliler her cihazdan e-posta ve şifreleriyle girer; daha önce girmedikleri bir cihazdan girince sana e-posta gelir. Şifresini unutan davet koduyla yeniden ister, sen onaylarsın. Kişi başı günlük yapay zekâ kotası '
        : 'Kimin girebileceğini Cloudflare\'deki erişim politikası belirler; burada yalnızca giriş yapmış olanlar görünür. Kişi başı günlük yapay zekâ kotası '}${num(u.limits.per_guest, 0)} çağrıdır.</p>`;

    const again = () => window.renderSharing(host);
    $('#sh-fb', host).onclick = (e) => { e.preventDefault(); openFeedback(); };
    const act = async (path, body, done) => { try { await api(path, { method: 'POST', body: JSON.stringify(body) }); if (done) toast(done); } catch (e) { toast(e.message); } again(); };
    host.querySelectorAll('.acc-req [data-do]').forEach((b) => (b.onclick = () => {
      const id = b.closest('.acc-req').dataset.id;
      b.disabled = true;
      act(`/access/requests/${id}`, { action: b.dataset.do }, b.dataset.do === 'approve' ? 'İçeri alındı' : b.dataset.do === 'block' ? 'Engellendi' : 'Reddedildi');
    }));
    host.querySelectorAll('[data-person]').forEach((b) => (b.onclick = () => {
      const email = b.closest('tr').dataset.email;
      if (b.dataset.person === 'block' && !window.confirm(`${email} adresinin erişimi kaldırılsın mı? Açık oturumları hemen sonlanır.`)) return;
      act('/access/people', { email, action: b.dataset.person }, b.dataset.person === 'block' ? 'Erişim kaldırıldı' : 'Engel kaldırıldı: yeniden isteyebilir');
    }));
    host.querySelectorAll('[data-clear]').forEach((b) => (b.onclick = () => {
      const tr = b.closest('tr'), email = tr.dataset.email, who = tr.dataset.name || email;
      const d = dialog(`${who} adlı kişinin şifresi silinsin mi?`, `<p class="dlg-lead">Yeni bir cihazdan girmek için davet kodu ve senin onayın gerekir. Açık oturumları sürer; uygulamayı açınca yeni şifre belirlemesi istenir.</p>
        <label class="check-l"><input type="checkbox" data-end> Açık oturumlarını da kapat (hesabı başkası kullanıyor olabilirse)</label>`,
        '<button class="btn primary" type="button" data-ok>Şifreyi sil</button><button class="btn" type="button" data-close>Vazgeç</button>');
      d.querySelector('[data-ok]').onclick = () => {
        const end = d.querySelector('[data-end]').checked;
        d.close();
        act('/access/people', { email, action: 'clear-password', end_sessions: end }, end ? 'Şifre silindi · oturumları kapandı' : 'Şifre silindi');
      };
    }));
    host.querySelectorAll('[data-legacy]').forEach((b) => (b.onclick = () => {
      const id = b.closest('[data-sid]').dataset.sid, vouch = b.dataset.legacy === 'vouch';
      b.disabled = true;
      act(`/access/sessions/${id}/${vouch ? 'vouch' : 'end'}`, {}, vouch ? 'Tanıdık: bu cihazdan şifre belirleyebilir' : 'Oturum kapatıldı');
    }));
    // a person's sessions, unfolded under their row
    const unfold = async (tr) => {
      const email = tr.dataset.email;
      tr.nextElementSibling?.classList.contains('sh-sess') && tr.nextElementSibling.remove();
      const sub = el(`<table><tbody><tr class="sh-sess"><td colspan="${cols}"><div class="sess-list">${skel(40)}</div></td></tr></tbody></table>`).querySelector('tr');
      tr.after(sub);
      const box = sub.querySelector('.sess-list');
      let r;
      try { r = await api(`/access/sessions?email=${encodeURIComponent(email)}`); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
      const list = r.sessions || [];
      box.innerHTML = `${list.length ? list.map((x) => `<div class="sess-line${x.live ? '' : ' ended'}" data-sid="${Number(x.id)}">
          <span>${esc(x.device || 'Bilinmeyen cihaz')} · ${viaText(x.via)} · açıldı ${fdate(x.created_at, true)} · son ${ago(x.last_seen)}${x.ip ? ` · ${esc(x.ip)}` : ''}${x.live ? '' : ' · <span class="muted">kapandı</span>'}</span>
          ${x.live ? '<button class="btn sm" type="button" data-end-one>Kapat</button>' : ''}</div>`).join('') : '<div class="muted small">Oturum yok.</div>'}
        ${list.some((x) => x.live) ? '<div style="margin-top:8px"><button class="btn sm" type="button" data-end-all>Tüm oturumlarını kapat</button></div>' : ''}`;
      box.querySelectorAll('[data-end-one]').forEach((x) => (x.onclick = () => {
        x.disabled = true;
        act(`/access/sessions/${x.closest('[data-sid]').dataset.sid}/end`, {}, 'Oturum kapatıldı');
      }));
      const all = box.querySelector('[data-end-all]');
      if (all) all.onclick = () => { all.disabled = true; act('/access/people', { email, action: 'end-sessions' }, 'Oturumları kapatıldı'); };
    };
    host.querySelectorAll('[data-sessions]').forEach((b) => {
      const tr = b.closest('tr');
      b.onclick = () => {
        const email = tr.dataset.email;
        if (shOpen.has(email)) { shOpen.delete(email); b.setAttribute('aria-expanded', 'false'); if (tr.nextElementSibling?.classList.contains('sh-sess')) tr.nextElementSibling.remove(); return; }
        shOpen.add(email); b.setAttribute('aria-expanded', 'true'); unfold(tr);
      };
      if (shOpen.has(tr.dataset.email)) unfold(tr);
    });
    const lg = host.querySelector('#sh-logins'); if (lg) lg.ontoggle = () => { shLogins = lg.open; };
    const c = host.querySelector('#sh-copy'); if (c) c.onclick = () => copy(a.invite.link, 'Davet bağlantısı kopyalandı');
    const r = host.querySelector('#sh-rotate'); if (r) r.onclick = () => { if (window.confirm('Davet kodu yenilensin mi? Eski bağlantıyla artık yeni istek yapılamaz; içeride olanlar etkilenmez.')) act('/access/invite', {}, 'Davet kodu yenilendi'); };
    const o = host.querySelector('#sh-owner'); if (o) o.onclick = async () => {
      // on the shared copy the link goes to the owner's mailbox only; at home the answer carries it
      try {
        const x = await api('/access/owner-link', { method: 'POST', body: '{}' });
        if (x.url) copy(x.url, `Giriş bağlantın kopyalandı (${x.minutes} dakika geçerli, bir kez kullanılır)`);
        else toast(`Giriş bağlantın e-postana gönderildi (${x.minutes} dakika geçerli, bir kez kullanılır)`);
      } catch (e) { toast(e.message); }
    };
  };

  // ---------------------------------------------------------------- start
  window.initShare = async () => {
    const right = document.querySelector('.topbar-right');
    const toggle = document.getElementById('agent-toggle');
    if (right && !document.getElementById('fb-btn')) {
      right.insertBefore(el(`<div class="bell-wrap"><button class="icon-btn" id="fb-btn" type="button" title="Geri bildirim">
        <svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg><span class="bell-n" id="fb-n"></span></button></div>`), toggle);
      right.appendChild(el('<div class="who-wrap" id="who-wrap" hidden><button class="who-btn" id="who" type="button" aria-haspopup="true"></button><div class="bell-menu who-menu" id="who-menu"></div></div>'));
      document.getElementById('fb-btn').onclick = openFeedback;
      document.getElementById('who').onclick = (e) => { e.stopPropagation(); document.getElementById('who-menu').classList.toggle('open'); };
      document.addEventListener('click', (e) => { if (!e.target.closest('.who-wrap') || e.target.closest('.who-menu a')) document.getElementById('who-menu')?.classList.remove('open'); });
    }
    const foot = document.getElementById('llm-status');
    if (foot && !document.getElementById('llm-quota')) foot.insertAdjacentHTML('afterend', '<div class="sidebar-foot" id="llm-quota" style="margin-top:6px"></div>');
    if (!(await refresh())) return;
    // new feedback, an answer, a new version published under the visitor's feet: look every few minutes
    setInterval(() => { if (!document.hidden) refresh(); }, 180000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    greet();
    if (!ME.shared) return;
    if (!ME.owner) welcome();
    // a request turned away for want of a session (401), or one that never reached the server: each says so once in a while
    const told = {};
    const tell = (kind, text, action) => {
      if (Date.now() - (told[kind] || 0) < 30000) return;
      told[kind] = Date.now();
      showBar(text, action, reload);
    };
    window.addEventListener('finsent:signedout', () => tell('out', 'Oturumun sona erdi. Yeniden giriş yapman gerekiyor.', 'Giriş yap'));
    window.addEventListener('finsent:unreachable', () => tell('net', 'Sunucuya ulaşılamıyor. İnternet bağlantını kontrol et; site bir süredir kullanılmadıysa açılması bir dakika sürebilir.', 'Yeniden dene'));
  };
})();
