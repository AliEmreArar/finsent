// FinSent - the sign-in page (giris.html), the one page a visitor without a session gets on a shared copy: sign in with
// e-mail and password, sign up with the invite code (also how a forgotten password is replaced), wait for the owner's
// approval, and the owner's own one-time mail link. The page carries no inline script: its Content-Security-Policy
// allows scripts from this site only, so everything it does is here.
'use strict';

(() => {
  // ---- pure: sign-in page helpers (backend/tests/js/giris.test.js) ----
  // The address as the server keeps it (SignIn::normEmail): no spaces or zero-width characters, a Turkish keyboard's
  // İ and ı as i, lower case.
  const normEmail = (s) => String(s ?? '').replace(/[\s​-‍﻿]+/gu, '').replace(/[İı]/g, 'i').toLowerCase();
  // What a typed address lacks, before anything is sent ('' when it looks like one).
  const emailProblem = (e) => (!e ? 'E-posta adresini yaz.' : /^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$/.test(e) ? '' : 'E-posta adresi eksik görünüyor (ör. ad@ornek.com).');
  // Turkish letters folded to plain ones, as the server compares a password with the address (SignIn::fold).
  const fold = (s) => String(s ?? '').trim().replace(/[İIıŞşĞğÜüÖöÇç]/g, (c) => ({ İ: 'i', I: 'i', ı: 'i', Ş: 's', ş: 's', Ğ: 'g', ğ: 'g', Ü: 'u', ü: 'u', Ö: 'o', ö: 'o', Ç: 'c', ç: 'c' }[c])).toLowerCase();
  // The two password rules the page can tell at once; the list of common passwords stays on the server.
  function pwHint(pw, email) {
    if ([...String(pw ?? '')].length < 8) return 'Şifre en az 8 karakter olmalı.';
    const f = fold(pw), e = fold(email);
    if (e && (f === e || f === e.split('@')[0])) return 'Şifre e-posta adresinle aynı olamaz.';
    return '';
  }
  // The invite link (…?davet=CODE) opens on sign-up; any other visit on sign-in.
  const defaultTab = (search) => (/(^|[?&])davet=/.test(String(search ?? '')) ? 'kayit' : 'giris');
  // Where to go once signed in: the app page that was asked for (#/hisse/THYAO), never anything that is not a plain route.
  // a page's address, with the settings a page keeps after "?" (the screener's filters: names, numbers, = and &)
  const nextUrl = (hash) => (/^#\/[A-Za-z0-9_/.%-]*(\?[A-Za-z0-9_.%=&-]*)?$/.test(String(hash ?? '')) ? `/${hash}` : '/');
  // The text under a form after a failed request, and a second line when there is something to try.
  function errorFor(where, status, message) {
    if (!status) return { text: 'Sunucuya ulaşılamadı. İnternet bağlantını kontrol edip yeniden dene.', hint: '' };
    if (where === 'giris' && status === 401) {
      return { text: message || 'E-posta ya da şifre hatalı.', hint: "Henüz şifre belirlemediysen ya da şifreni unuttuysan 'Davetle kayıt ol' sekmesini kullan." };
    }
    if (status >= 500) return { text: 'Bir sorun oldu. Biraz sonra yeniden dene.', hint: '' };
    return { text: message || 'Bir sorun oldu. Biraz sonra yeniden dene.', hint: '' };
  }
  // ---- end pure ----

  const $ = (id) => document.getElementById(id);

  // the mark above the name, drawn again with its entrance (the drawing in the page stays if this fails)
  try {
    document.querySelectorAll('[data-brand]').forEach((el) => window.BrandMark.mount(el, { size: Number(el.dataset.brand), title: '', intro: true }));
  } catch { /* the still drawing stays */ }

  // ---------------------------------------------------------------- the server
  async function call(path, body) {
    let res;
    try {
      res = await fetch(`/api/giris/${path}`, body
        ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin', body: JSON.stringify(body) }
        : { credentials: 'same-origin', cache: 'no-store' });
    } catch {
      throw Object.assign(new Error(''), { status: 0 });
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(typeof data.error === 'string' ? data.error : ''), { status: res.status });
    return data;
  }

  // A button that is waiting for the server says so; past 4 s it says the server may be waking up (the free plan sleeps).
  function busy(btn, label) {
    const text = btn.textContent;
    btn.disabled = true;
    btn.textContent = label;
    const slow = setTimeout(() => { btn.textContent = 'Sunucu yanıt vermekte gecikiyor; bir dakika sürebilir…'; }, 4000);
    return () => { clearTimeout(slow); btn.disabled = false; btn.textContent = text; };
  }

  function say(id, text, hint = '') {
    const box = $(id);
    box.textContent = text;
    if (hint) {
      const h = document.createElement('span');
      h.className = 'hint';
      h.textContent = hint;
      box.appendChild(h);
    }
  }

  // Signed in: the app opens on the page that was asked for. replace() keeps the sign-in page out of the history; when
  // only the part after # would change, replace() would not load the page again, so it is reloaded (the # stays).
  function enter(kind) {
    try { sessionStorage.setItem('finsent.hello', kind); } catch { /* private mode */ }
    const url = nextUrl(location.hash);
    const to = new URL(url, location.href);
    if (to.hash && to.pathname === location.pathname && to.search === location.search) location.reload();
    else location.replace(url);
  }

  // ---------------------------------------------------------------- views
  const VIEWS = ['giris', 'kayit', 'waiting', 'denied', 'sahip', 'sahip-sent'];
  function show(view) {
    VIEWS.forEach((v) => { $(v).hidden = v !== view; });
    const tabbed = view === 'giris' || view === 'kayit';
    $('tabs').hidden = !tabbed;
    $('tab-giris').setAttribute('aria-selected', String(view === 'giris'));
    $('tab-kayit').setAttribute('aria-selected', String(view === 'kayit'));
    $('to-sahip-row').hidden = !tabbed;
    if (view !== 'kayit') $('k-expired').hidden = true;
  }
  // the address typed on one form goes with the visitor to the next
  const EMAILS = ['g-email', 'k-email', 's-email'];
  function carryEmail(to) {
    if ($(to).value.trim()) return;
    const from = EMAILS.map((id) => $(id).value.trim()).find(Boolean);
    if (from) $(to).value = from;
  }
  function goTab(view) {
    show(view);
    carryEmail(view === 'kayit' ? 'k-email' : view === 'sahip' ? 's-email' : 'g-email');
  }
  document.querySelectorAll('[data-tab]').forEach((b) => b.addEventListener('click', () => goTab(b.dataset.tab)));
  $('tab-giris').addEventListener('click', () => goTab('giris'));
  $('tab-kayit').addEventListener('click', () => goTab('kayit'));
  $('tabs').addEventListener('keydown', (e) => {       // the arrow keys move between the two tabs
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    const next = $('giris').hidden ? 'giris' : 'kayit';
    goTab(next);
    $(`tab-${next}`).focus();
  });
  $('to-sahip').addEventListener('click', () => goTab('sahip'));

  // "Göster" / "Gizle" inside a password field
  document.querySelectorAll('.pw-show').forEach((b) => b.addEventListener('click', () => {
    const input = $(b.getAttribute('aria-controls'));
    const visible = input.type === 'password';
    input.type = visible ? 'text' : 'password';
    b.textContent = visible ? 'Gizle' : 'Göster';
    b.setAttribute('aria-pressed', String(visible));
    input.focus();
  }));
  const hidePasswords = () => document.querySelectorAll('.pw-show').forEach((b) => {
    $(b.getAttribute('aria-controls')).type = 'password';
    b.textContent = 'Göster';
    b.setAttribute('aria-pressed', 'false');
  });

  // ---------------------------------------------------------------- the invite code: it travels in the owner's link (?davet=…)
  const fromLink = new URLSearchParams(location.search).get('davet') || '';
  let invite = fromLink;
  try { if (fromLink) localStorage.setItem('finsent.davet', fromLink); else invite = localStorage.getItem('finsent.davet') || ''; } catch { /* private mode */ }
  function inviteKnown(prefix, known) {
    $(`${prefix}-invite-known`).hidden = !known;
    $(`${prefix}-invite-row`).hidden = known;
  }
  for (const p of ['k', 's']) {
    $(`${p}-invite`).value = invite;
    inviteKnown(p, !!invite);
  }
  document.querySelectorAll('[data-invite-change]').forEach((b) => b.addEventListener('click', () => {
    const id = b.dataset.inviteChange;
    inviteKnown(id[0], false);
    $(id).focus();
    $(id).select();
  }));
  const keepInvite = (code) => { try { if (code) localStorage.setItem('finsent.davet', code); } catch { /* private mode */ } };

  // ---------------------------------------------------------------- sign in
  $('f-giris').addEventListener('submit', async (e) => {
    e.preventDefault();
    say('g-err', '');
    const email = normEmail($('g-email').value), password = $('g-pw').value;
    const bad = emailProblem(email);
    if (bad) { say('g-err', bad); $('g-email').focus(); return; }
    if (!password) { say('g-err', 'Şifreni yaz.'); $('g-pw').focus(); return; }
    hidePasswords();
    const done = busy($('g-send'), 'Giriş yapılıyor…');
    try {
      await call('gir', { email, password, remember: $('g-remember').checked });
      enter('giris');
    } catch (err) {
      done();
      const f = errorFor('giris', err.status, err.message);
      say('g-err', f.text, f.hint);
    }
  });
  $('forgot').addEventListener('click', () => {
    const box = $('forgot-box');
    box.hidden = !box.hidden;
    $('forgot').setAttribute('aria-expanded', String(!box.hidden));
  });
  $('forgot-go').addEventListener('click', () => {
    const typed = $('g-email').value.trim();
    goTab('kayit');
    if (typed) $('k-email').value = typed;
    ($('k-name').value.trim() ? $('k-pw') : $('k-name')).focus();
  });

  // ---------------------------------------------------------------- sign up (and a new password): the owner approves
  let timer = null;
  let left = false;          // "Başa dön" pressed: an answer still on its way must not bring the waiting view back
  function waiting(r) {
    left = false;
    $('code').textContent = r.code || '';
    show('waiting');
    clearInterval(timer);
    timer = setInterval(poll, 4000);
  }
  async function poll() {
    let r;
    try { r = await call('durum'); } catch { return; }
    if (r.status === 'approved') { clearInterval(timer); enter('kayit'); return; }
    if (r.status === 'pending') { if (!timer && !left) waiting(r); return; }
    const wasWaiting = !$('waiting').hidden;
    clearInterval(timer);
    timer = null;
    if (r.status === 'denied') show('denied');
    else if (r.status === 'expired') { goTab('kayit'); $('k-expired').hidden = false; }
    else if (wasWaiting) goTab(defaultTab(location.search));     // the request is gone
  }

  $('f-kayit').addEventListener('submit', async (e) => {
    e.preventDefault();
    say('k-err', '');
    const name = $('k-name').value.trim(), email = normEmail($('k-email').value), password = $('k-pw').value, code = $('k-invite').value.trim();
    const stop = (text, id) => { say('k-err', text); if (id) { if (id === 'k-invite') inviteKnown('k', false); $(id).focus(); } };
    if (!name) return stop('Adını yaz.', 'k-name');
    const bad = emailProblem(email);
    if (bad) return stop(bad, 'k-email');
    if (!password) return stop('Şifreni yaz.', 'k-pw');
    const hint = pwHint(password, email);
    if (hint) return stop(hint, 'k-pw');
    if (!code) return stop('Davet kodunu yaz.', 'k-invite');
    hidePasswords();
    const done = busy($('k-send'), 'Gönderiliyor…');
    try {
      const r = await call('iste', { name, email, password, invite: code, remember: $('k-remember').checked });
      done();
      keepInvite(code);
      $('k-pw').value = '';
      waiting(r);
    } catch (err) {
      done();
      const f = errorFor('kayit', err.status, err.message);
      say('k-err', f.text, f.hint);
      if (err.status === 403) inviteKnown('k', false);       // a wrong or old code: let them type it
    }
  });
  $('wait-back').addEventListener('click', () => { clearInterval(timer); timer = null; left = true; goTab('giris'); });
  $('again').addEventListener('click', () => goTab('kayit'));

  // ---------------------------------------------------------------- the owner: a one-time link by mail
  $('f-sahip').addEventListener('submit', async (e) => {
    e.preventDefault();
    say('s-err', '');
    const email = normEmail($('s-email').value), code = $('s-invite').value.trim();
    const bad = emailProblem(email);
    if (bad) { say('s-err', bad); $('s-email').focus(); return; }
    if (!code) { say('s-err', 'Davet kodunu yaz.'); inviteKnown('s', false); $('s-invite').focus(); return; }
    const done = busy($('s-send'), 'Gönderiliyor…');
    try {
      await call('sahip', { email, invite: code });
      done();
      show('sahip-sent');
    } catch (err) {
      done();
      const f = errorFor('sahip', err.status, err.message);
      say('s-err', f.text, f.hint);
      if (err.status === 403) inviteKnown('s', false);
    }
  });

  // ---------------------------------------------------------------- start
  // the page ships its submit buttons disabled: only now, with every handler in place, can a form be sent
  ['g-send', 'k-send', 's-send'].forEach((id) => { $(id).disabled = false; });
  goTab(defaultTab(location.search));
  try {
    if (sessionStorage.getItem('finsent.out') === '1') { $('out-line').hidden = false; sessionStorage.removeItem('finsent.out'); }
  } catch { /* private mode */ }
  poll();         // a request this browser made earlier: waiting, approved meanwhile, turned down or dropped
})();
