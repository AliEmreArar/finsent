// FinSent - the visitor's own page (#/profil): the name the app shows, the password, the sessions open on this and
// other devices, and the day's AI allowance. There is no menu item: the header's menu and the strip for guests without
// a password lead here (#/profil/sifre puts the cursor in the new-password field). One GET /api/me/profile draws it,
// and every change draws it again from a new answer.
'use strict';

(() => {
  // ---- pure: profile helpers (backend/tests/js/share.test.js) ----
  const P_LONG = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
  const P_SHORT = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
  // the case endings a month's name takes (Ocak'a, Eylül'e; Ocak'ta, Nisan'da)
  const P_TO = ['a', 'a', 'a', 'a', 'a', 'a', 'a', 'a', 'e', 'e', 'a', 'a'];
  const P_AT = ['ta', 'ta', 'ta', 'da', 'ta', 'da', 'da', 'ta', 'de', 'de', 'da', 'ta'];
  // the ending "in" a number takes as it is read out: 2026'da, 2027'de, 2025'te, 2040'ta (from: add n)
  function numAt(n) {
    const one = n % 10, ten = Math.floor(n / 10) % 10;
    if (one) return ['', 'de', 'de', 'te', 'te', 'te', 'da', 'de', 'de', 'da'][one];
    if (ten) return ['', 'da', 'de', 'da', 'ta', 'de', 'ta', 'te', 'de', 'da'][ten];
    return 'de';                                                        // yüz, bin
  }
  const pad2 = (v) => String(v).padStart(2, '0');
  // A database time ("2026-12-15 10:02:11", Istanbul) as the browser's own clock reads it, like app.js's fdate.
  function parseTs(ts) {
    const m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/.exec(String(ts ?? ''));
    return m ? new Date(+m[1], m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0)) : null;
  }
  // When a session ends, in words: remembered (30 days), not remembered (the browser, or 12 hours), or made before v2.
  function sessionLine(s) {
    const end = parseTs(s && s.ends_at), rem = s ? s.remember : null;
    const day = end ? `${end.getDate()} ${P_LONG[end.getMonth()]}` : '';
    if (rem === true || rem === 1) return day ? `30 gün hatırlanıyor · ${day}'${P_TO[end.getMonth()]} dek` : '30 gün hatırlanıyor';
    if (rem === false || rem === 0) return 'Tarayıcı kapanınca ya da 12 saatte biter';
    return day ? `En geç ${day}'${P_AT[end.getMonth()]} biter` : 'Eski oturum';
  }
  // How long ago: şimdi, 5 dk önce, bugün 09:12, dün 22:14, 3 Ara 14:20.
  function when(ts, now = new Date()) {
    const d = parseTs(ts);
    if (!d) return '';
    const n = now instanceof Date ? now : new Date(now);
    const min = (n - d) / 60000;
    if (min < 2) return 'şimdi';
    if (min < 60) return `${Math.floor(min)} dk önce`;
    const hm = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
    const today = new Date(n.getFullYear(), n.getMonth(), n.getDate());
    if (d >= today) return `bugün ${hm}`;
    if (d >= new Date(n.getFullYear(), n.getMonth(), n.getDate() - 1)) return `dün ${hm}`;
    return `${d.getDate()} ${P_SHORT[d.getMonth()]} ${hm}`;
  }
  // How a session was opened (access_sessions.via).
  const VIA = { sifre: 'şifreyle', onay: 'sahibin onayıyla', baglanti: 'giriş bağlantısıyla', onaysiz: 'onaysız (eski yol)' };
  const viaLabel = (via) => (via === null || via === undefined || via === '' ? 'eski oturum' : VIA[via] || String(via));
  // "Aralık 2026'dan beri" (membership), "15 Aralık 2026'da" (when the password was set)
  function sinceText(ts) {
    const d = parseTs(ts);
    return d ? `${P_LONG[d.getMonth()]} ${d.getFullYear()}'${numAt(d.getFullYear())}n beri` : '';
  }
  function onDay(ts) {
    const d = parseTs(ts);
    return d ? `${d.getDate()} ${P_LONG[d.getMonth()]} ${d.getFullYear()}'${numAt(d.getFullYear())}` : '';
  }
  // ---- end pure ----

  window.finsentProfile = { viaLabel, when, sessionLine };

  const ICON_PHONE = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/></svg>';
  const ICON_DESK = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>';
  const PW_NOTE = 'En az 8 karakter. Birkaç kelimeyi yan yana yazmak kolay hatırlanır, zor tahmin edilir.';

  // A yes/no question in the app's dialog (share.js); confirm() when that is missing.
  const ask = (title, text, yes) => new Promise((done) => {
    if (!window.finsentDialog) { done(window.confirm(`${title}\n\n${text}`)); return; }
    const d = window.finsentDialog(title, `<p class="dlg-lead" style="margin:0">${esc(text)}</p>`,
      `<button class="btn" type="button" data-close>Vazgeç</button><button class="btn primary" type="button" data-yes>${esc(yes)}</button>`);
    let ok = false;
    d.querySelector('[data-yes]').onclick = () => { ok = true; d.close(); };
    d.addEventListener('close', () => done(ok));
  });
  const post = (path, body = {}) => api(path, { method: 'POST', body: JSON.stringify(body) });
  const pwField = (id, label, auto, note = '') => `<div class="prof-fld"><label for="${id}">${label}</label>
      <span class="pw-wrap"><input class="field" id="${id}" type="password" maxlength="256" autocomplete="${auto}" autocapitalize="none" spellcheck="false"${note ? ` aria-describedby="${id}-note"` : ''}><button class="pw-show" type="button" aria-controls="${id}" aria-pressed="false">Göster</button></span>
      ${note ? `<p class="note" id="${id}-note">${note}</p>` : ''}</div>`;

  window.pageProfile = async function pageProfile(v, arg) {
    v.innerHTML = `<div class="page-head"><div><h1>Profil</h1><div class="sub">Hesabın, şifren ve açık oturumların</div></div></div>
      <div id="pf-body" class="prof">${skel(240)}</div>`;
    await draw(arg === 'sifre');
  };

  async function draw(focusPw = false) {
    let p;
    try { p = await api('/me/profile'); } catch (e) {
      $('#pf-body').innerHTML = `<div class="card"><div class="empty">${esc(e.message)}</div></div>`;
      return;
    }
    const body = $('#pf-body');
    if (!body.isConnected) return;                       // the visitor has moved on
    if (p.signin === 'none') {
      body.innerHTML = '<div class="card"><div class="empty">Bu kopya giriş istemez; profil yalnızca paylaşılan kopyada vardır.</div></div>';
      return;
    }
    const owner = p.kind === 'owner', pw = p.password || null, me = p.session || {};
    const noPw = !owner && pw && !pw.set;
    body.innerHTML = `<div class="grid g-2 prof-cols">
        <div class="prof-col">${account(p, owner)}${pw ? password(p, pw, owner, noPw) : ''}</div>
        <div class="prof-col">${p.session && Array.isArray(p.sessions) ? sessions(p.sessions, me) : ''}${allowance(p.llm, owner)}</div></div>
      ${p.signin === 'approval' ? '<div class="prof-out"><button class="btn" type="button" id="pf-out">Çıkış yap</button></div>' : ''}`;
    wire(p, owner);
    if (focusPw) {
      const f = document.getElementById('pf-new');
      if (f) { f.scrollIntoView({ block: 'center' }); f.focus({ preventScroll: true }); }
    }
  }

  // ---------------------------------------------------------------- cards
  function account(p, owner) {
    const row = (l, v) => `<div class="prof-row"><dt>${l}</dt><dd>${v}</dd></div>`;
    // a guest's name is kept only by the approval sign-in (with Cloudflare Access there is no person row to keep it on)
    const editable = owner || p.signin === 'approval';
    return `<div class="card prof-card"><div class="card-head"><h2>Hesap</h2></div><dl class="prof-rows">
      ${row('Ad', `<div id="pf-name"><span>${p.name ? esc(p.name) : '<span class="muted">–</span>'}</span>${editable ? ' <button class="linkbtn" type="button" id="pf-name-edit">Değiştir</button>' : ''}</div>`)}
      ${p.email ? row('E-posta', `${esc(p.email)}${owner ? '' : '<div class="note">Giriş adresin. Değişmesi gerekirse uygulamanın sahibine yaz.</div>'}`) : ''}
      ${row('Hesap türü', owner ? '<span class="pill acc">Uygulamanın sahibi</span>' : '<span class="pill">Davetli</span>')}
      ${p.since ? row('Üyelik', esc(sinceText(p.since))) : ''}
      ${p.invite ? row('Davet kodu', `<span class="num prof-code">${esc(p.invite)}</span> <button class="linkbtn" type="button" id="pf-copy">Kopyala</button>
        <div class="note">Şifreni unutursan yeni şifre belirlerken gerekir. Başkasıyla paylaşma.</div>`) : ''}</dl></div>`;
  }

  function password(p, pw, owner, noPw) {
    const user = p.email ? `<input type="email" name="username" autocomplete="username" value="${esc(p.email)}" hidden readonly>` : '';
    let inner;
    if (!pw.can_set) inner = `<p class="note prof-why">${esc(pw.why_not || 'Şifre bu hesapta belirlenemiyor.')}</p>`;
    else if (!pw.set) {
      inner = `<p class="prof-lead">Henüz şifren yok. Şifre belirlersen başka cihazlardan e-posta ve şifrenle girersin.</p>
        <form id="pf-pw" class="prof-form" novalidate>${user}${pwField('pf-new', 'Yeni şifre', 'new-password', PW_NOTE)}
          <div class="err small" id="pf-pw-err" role="alert"></div>
          <div><button class="btn primary" type="submit">Şifreyi belirle</button></div></form>`;
    } else {
      inner = `<p class="prof-lead">${pw.set_at ? `Şifren ${esc(onDay(pw.set_at))} belirlendi.` : 'Şifren belirlendi.'}</p>
        <form id="pf-pw" class="prof-form" novalidate>${user}${pwField('pf-cur', 'Şu anki şifren', 'current-password')}${pwField('pf-new', 'Yeni şifre', 'new-password', PW_NOTE)}
          <label class="check-l"><input type="checkbox" id="pf-others" checked> Diğer cihazlardaki oturumlarımı kapat</label>
          <div class="err small" id="pf-pw-err" role="alert"></div>
          <div><button class="btn primary" type="submit">Şifreyi değiştir</button></div></form>
        ${owner ? '' : '<p class="note">Şu anki şifreni hatırlamıyor musun? Çıkış yap, giriş sayfasında "Davetle kayıt ol"dan yeni şifre belirle; uygulamanın sahibi onaylar.</p>'}`;
    }
    return `<div class="card prof-card prof-pw${noPw ? ' prof-first' : ''}"><div class="card-head"><h2>Şifre</h2></div>${inner}</div>`;
  }

  function sessions(list, me) {
    const others = list.filter((s) => !s.current);
    // a session the old door opened ends only itself until the owner vouches for it: the server refuses the others
    const locked = me.via === 'onaysiz';
    const why = ' title="Bu cihaz onaysız açıldı: önce uygulamanın sahibi onaylamalı."';
    const rows = list.map((s) => `<div class="sess-row" data-sid="${Number(s.id)}">
        <div class="sess-ico">${/iPhone|Android|iPad/.test(s.device || '') ? ICON_PHONE : ICON_DESK}</div>
        <div class="sess-main"><div><b>${esc(s.device || 'Bilinmeyen cihaz')}</b>${s.current ? ' <span class="pill acc">Bu cihaz</span>' : ''}</div>
          <div class="muted small">Açıldı ${fdate(s.created_at, true)} · son kullanım ${esc(when(s.last_seen))}</div>
          <div class="muted small">${esc(sessionLine(s))} · ${esc(viaLabel(s.via))}</div></div>
        <div>${s.current ? '<button class="btn sm" type="button" data-self>Çıkış yap</button>' : `<button class="btn sm" type="button" data-end${locked ? ` disabled${why}` : ''}>Kapat</button>`}</div></div>`).join('');
    return `<div class="card prof-card"><div class="card-head"><h2>Oturumlar</h2><span class="hint">${list.length} cihaz</span></div>
      ${rows}
      ${others.length ? '' : '<p class="note" style="margin:10px 0 0">Başka cihazda açık oturumun yok.</p>'}
      <div class="prof-foot"><button class="btn sm" type="button" id="pf-others-out"${!others.length || locked ? ' disabled' : ''}${locked ? why : ''}>Diğer cihazlardan çıkış yap</button></div></div>`;
  }

  function allowance(llm, owner) {
    if (!llm) return '';
    const capped = llm.limit !== null && llm.limit !== undefined;
    const share = capped && llm.limit > 0 ? Math.min(100, Math.round((llm.used / llm.limit) * 100)) : 0;
    return `<div class="card prof-card"><div class="card-head"><h2>Yapay zekâ hakkın</h2></div>
      <div class="prof-llm num">${capped && !owner ? `Bugün ${num(llm.used, 0)} / ${num(llm.limit, 0)}` : `Bugün ${num(llm.used, 0)} kullanım · sınır yok`}</div>
      ${capped && !owner ? `<div class="prof-bar" role="meter" aria-valuemin="0" aria-valuemax="${Number(llm.limit)}" aria-valuenow="${Number(llm.used)}"><i style="width:${share}%"></i></div>` : ''}
      <p class="note" style="margin:10px 0 0">Asistana her mesaj, strateji üretme ve düzeltme, metin analizi ve X araması birer kullanım sayılır. Her gece yarısı (İstanbul saati) yenilenir.</p></div>`;
  }

  // ---------------------------------------------------------------- what the buttons do
  function wire(p, owner) {
    const host = $('#pf-body');
    const redraw = async (toastText) => {
      if (toastText) toast(toastText);
      if (window.finsentRefreshMe) await window.finsentRefreshMe();
      await draw();
    };
    host.querySelectorAll('.pw-show').forEach((b) => (b.onclick = () => {
      const input = document.getElementById(b.getAttribute('aria-controls'));
      const shown = input.type === 'password';
      input.type = shown ? 'text' : 'password';
      b.textContent = shown ? 'Gizle' : 'Göster';
      b.setAttribute('aria-pressed', String(shown));
      input.focus();
    }));

    // the name
    const nameEdit = host.querySelector('#pf-name-edit');
    if (nameEdit) nameEdit.onclick = () => {
      const box = $('#pf-name', host);
      box.innerHTML = `<form class="prof-name-form" novalidate><input class="field" id="pf-name-in" maxlength="60" autocomplete="name" aria-label="Ad">
        <button class="btn sm primary" type="submit">Kaydet</button><button class="btn sm" type="button" data-cancel>Vazgeç</button>
        <div class="err small" role="alert"></div></form>`;
      const f = box.querySelector('form'), input = f.querySelector('input');
      input.value = p.name || '';
      input.focus();
      f.querySelector('[data-cancel]').onclick = () => draw();
      f.onsubmit = async (e) => {
        e.preventDefault();
        const name = input.value.trim();
        if (!name) { f.querySelector('.err').textContent = 'Adını yaz.'; return; }
        f.querySelector('[type=submit]').disabled = true;
        try { await post('/me/name', { name }); } catch (err) {
          f.querySelector('.err').textContent = err.message;
          f.querySelector('[type=submit]').disabled = false;
          return;
        }
        redraw('Adın kaydedildi');
      };
    };
    const copyBtn = host.querySelector('#pf-copy');
    if (copyBtn) copyBtn.onclick = async () => {
      try { await navigator.clipboard.writeText(p.invite); toast('Davet kodu kopyalandı'); } catch { window.prompt('Kopyala:', p.invite); }
    };

    // the password
    const form = host.querySelector('#pf-pw');
    if (form) form.onsubmit = async (e) => {
      e.preventDefault();
      const err = form.querySelector('#pf-pw-err'), cur = form.querySelector('#pf-cur'), nw = form.querySelector('#pf-new');
      err.textContent = '';
      if (cur && !cur.value) { err.textContent = 'Şu anki şifreni yaz.'; cur.focus(); return; }
      if (!nw.value) { err.textContent = 'Yeni şifreyi yaz.'; nw.focus(); return; }
      if ([...nw.value].length < 8) { err.textContent = 'Şifre en az 8 karakter olmalı.'; nw.focus(); return; }
      const endOthers = !!form.querySelector('#pf-others')?.checked;
      form.querySelectorAll('input[type=text]').forEach((x) => { if (x.id) x.type = 'password'; });
      const btn = form.querySelector('[type=submit]');
      btn.disabled = true;
      let r;
      try {
        r = await post('/me/password', { current: cur ? cur.value : null, password: nw.value, end_others: endOthers });
      } catch (x) {
        err.textContent = x.message;
        btn.disabled = false;
        return;
      }
      const n = Number(r.ended) || 0;
      redraw(cur ? `Şifren değiştirildi${n > 0 ? ` · ${n} cihazdaki oturum kapandı` : ''}` : 'Şifren kaydedildi. Öbür cihazlarından e-posta ve şifrenle girebilirsin.');
    };

    // the sessions
    const bare = !owner && p.password && !p.password.set;
    const warn = 'Henüz şifren yok: o cihazlara yeniden girmek için davet kodu ve onay gerekecek. Yine de kapatılsın mı?';
    host.querySelectorAll('[data-end]').forEach((b) => (b.onclick = async () => {
      if (bare && !(await ask('Oturum kapatılsın mı?', warn, 'Kapat'))) return;
      b.disabled = true;
      try {
        const r = await post(`/me/sessions/${b.closest('[data-sid]').dataset.sid}/end`);
        if (r.signed_out) { location.reload(); return; }
        redraw('Oturum kapatıldı');
      } catch (x) { toast(x.message); b.disabled = false; }
    }));
    host.querySelectorAll('[data-self]').forEach((b) => (b.onclick = () => (window.finsentSignOut ? window.finsentSignOut() : post('/giris/cik').finally(() => location.reload()))));
    const others = host.querySelector('#pf-others-out');
    if (others) others.onclick = async () => {
      if (bare && !(await ask('Diğer oturumlar kapatılsın mı?', warn, 'Kapat'))) return;
      others.disabled = true;
      try {
        const r = await post('/me/sessions/end-others');
        redraw(`${Number(r.ended) || 0} cihazdaki oturum kapatıldı`);
      } catch (x) { toast(x.message); others.disabled = false; }
    };
    const out = host.querySelector('#pf-out');
    if (out) out.onclick = () => (window.finsentSignOut ? window.finsentSignOut() : post('/giris/cik').finally(() => location.reload()));
  }
})();
