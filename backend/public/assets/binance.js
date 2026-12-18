// FinSent: the visitor's own Binance account (#/binance). Connect it with an API key (kept encrypted on the server,
// never shown again), see the balances, place market orders by hand, and let saved Strategy Lab strategies trade it
// (bots: the strategies run on the always-on host in a sandbox, once a day or at every closed intraday candle, or Grok
// decides from the person's own words; the server alone places the orders).
'use strict';

(function () {
  const NET_KEY = 'finsent.binance.network';
  const NETS = { testnet: 'Deneme ağı (testnet)', live: 'Gerçek hesap' };
  const TABS = { testnet: 'Deneme ağı (önerilen)', live: 'Gerçek hesap' };      // the switch at the top; NETS names the network in sentences
  const ACK = 'canli-v1';                                                       // the version of the warnings the owner ticked before a live key
  const usd = (v, d = 2) => (v === null || v === undefined || Number.isNaN(Number(v)) ? '–' : `${num(Number(v), d)} USDT`);
  const qtyTxt = (v) => {          // up to 8 decimals for small amounts, without the trailing zeros (1 not 1,0000)
    const t = num(Number(v), Number(v) >= 100 ? 2 : Number(v) >= 1 ? 4 : 8);
    return t.includes(',') ? t.replace(/0+$/, '').replace(/,$/, '') : t;
  };
  let cryptoList = null;

  // ---- pure: binance helpers (tested: backend/tests/js/binance.test.js)
  // How much of each coin the bots hold, by asset ({ BTC: 0.01 }): a sale by hand leaves it to them unless told otherwise.
  function botQty(bots) {
    const out = {};
    for (const b of bots || []) {
      if (b.status !== 'active' && b.status !== 'paused') continue;
      for (const p of b.positions || []) {
        const a = String(p.symbol || '').replace(/USDT$/, '');
        if (a && Number(p.qty) > 0) out[a] = (out[a] || 0) + Number(p.qty);
      }
    }
    return out;
  }
  // Whether a quiet refresh may update the page in place ('part') or must draw it again ('full'): the key, the set of
  // bots or what the visitor may do on the network changed (then the cards, the forms and the buttons are not the same).
  function refreshKind(prev, next, net) {
    if (!prev || !next || prev.vault !== next.vault) return 'full';
    const key = (o) => { const k = (o.keys || []).find((x) => x.network === net); return k ? `${k.id}:${k.hint}` : ''; };
    const ids = (o) => (o.bots || []).filter((b) => b.network === net).map((b) => b.id).sort((a, b) => a - b).join(',');
    const allowed = (o) => !o.live || o.live.allowed !== false;
    return key(prev) === key(next) && ids(prev) === ids(next) && allowed(prev) === allowed(next) ? 'part' : 'full';
  }
  // How often the page asks again: every 30 s while a live or Grok bot runs (they trade on minutes), else every minute.
  const refreshEvery = (bots) => ((bots || []).some((b) => b.status === 'active' && b.mode && b.mode !== 'daily') ? 30e3 : 60e3);
  // A run of bars the quiet-bar gate kept from Grok, in words: not a decision of Grok's, so it is told apart.
  const gateText = (n) => `Grok'a sorulmadı${n > 1 ? ` (${n} mum)` : ''}: coin yok, son karar nakitti ve hiçbir kural tetiklenmeye yakın değildi; nakitte kalındı.`;
  // ---- end pure ----

  window.pageBinance = async function pageBinance(v) {
    let net = 'testnet';
    // the live tab is opened again from the last visit only when live trading is open to this visitor and a live key is
    // connected (checked once the first answer is in); otherwise the page opens on the test network
    let restoring = false;
    try { restoring = localStorage.getItem(NET_KEY) === 'live'; } catch { /* private mode */ }
    // The page asks again by itself while it is on screen (bots trade on minutes): lastO is the last answer, shown the
    // bots of this network; acting counts the visitor's requests in flight (a refresh then waits, it would draw over them).
    const myPage = Live.page;
    let lastO = null, shown = [], acting = 0, refreshing = false, refreshedAt = 0;
    v.innerHTML = `
      <div class="page-head"><div><h1>Binance hesabım</h1>
        <div class="sub">Kendi Binance hesabını bağla; elle işlem yap ya da kayıtlı stratejilerin senin yerine işlem yapsın. Önce deneme ağında (testnet) dene: orada para gerçek değildir.</div></div>
        <div class="seg" id="bn-net">${Object.entries(TABS).map(([k, t]) => `<button data-v="${k}" class="${k === net ? 'on' : ''}">${t}</button>`).join('')}</div></div>
      <div id="bn-body"><div class="card"><div class="skeleton" style="height:120px"></div></div></div>`;
    const setNet = (n, keep = true) => {
      net = n;
      if (keep) { try { localStorage.setItem(NET_KEY, net); } catch { /* ignore */ } }
      $$('#bn-net button').forEach((x) => x.classList.toggle('on', x.dataset.v === net));
    };
    $$('#bn-net button').forEach((b) => (b.onclick = () => { restoring = false; setNet(b.dataset.v); render(); }));
    if (!cryptoList) api('/symbols?market=crypto').then((l) => { cryptoList = Array.isArray(l) ? l : []; }).catch(() => { cryptoList = []; });

    async function render(pre) {
      const body = $('#bn-body');
      acct = null; side = 'buy';        // another network or a fresh look: nothing of the last answer is offered
      let o = pre;
      if (!o) {
        try { o = await api('/exchange'); } catch (e) { body.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
      }
      if (Live.page !== myPage) return;  // the user left while the answer was on its way
      lastO = o; refreshedAt = Date.now();
      if (!o.vault) {
        body.innerHTML = `<div class="card"><h2>Binance bağlantısı henüz açık değil</h2>
          <p class="muted">Anahtarlar sunucuda şifreli tutulur; bunun için uygulamanın sahibinin sunucuya bir şifreleme anahtarı
          (<code>FINSENT_VAULT_KEY</code>) eklemesi gerekiyor. Eklendiğinde bu sayfa açılır.</p></div>`;
        return;
      }
      // live trading as the server allows it to this visitor (an older server sends nothing: open as before)
      const live = o.live || { allowed: true, why: '', fresh_session: true, max_usdt: null };
      if (restoring) {
        restoring = false;
        if (net !== 'live' && live.allowed && o.keys.some((k) => k.network === 'live')) setNet('live', false);
      }
      const key = o.keys.find((k) => k.network === net);
      const bots = o.bots.filter((b) => b.network === net);
      const orders = o.orders.filter((x) => x.network === net);
      shown = bots;
      if (net === 'live' && !live.allowed) { closedLive(body, live, key, bots, orders); return; }
      if (net === 'live' && !key) {
        body.innerHTML = `${live.fresh_session === false ? '<div class="note bn-warn">Güvenlik için gerçek hesap anahtarı yalnızca son 30 dakikada açılmış bir oturumdan eklenebilir. Sistem → "Kendi giriş bağlantım"a bas, e-postana gelen bağlantıyla yeniden gir, sonra buraya dön.</div>' : ''}
          ${liveConnectCard()}`;
        wireConnect(true);
        return;
      }
      body.innerHTML = `
        ${net === 'live' ? `<div class="note bn-warn">Gerçek hesap: buradaki emirler ve botlar gerçek parayla, senin Binance hesabında işlem yapar; botlar sen ekranda değilken de çalışır. Kayıp sana aittir ve geri alınamaz. Önce deneme ağında dene, küçük bir bütçeyle başla. Yatırım tavsiyesi değildir.</div>` : ''}
        ${key ? connected(key) : connectForm(net)}
        ${key ? `<div class="grid g-hero" style="margin-top:16px">
          <div class="card col" id="bn-bal"><div class="card-head"><h2>Bakiyeler</h2><button class="btn sm" id="bn-refresh">Yenile</button></div><div class="skeleton" style="height:120px"></div></div>
          <div class="card">${orderForm(net)}</div></div>
          <div class="card" style="margin-top:16px">${botsCard(bots, o.limits, net, o.engine)}</div>
          <div class="card" style="margin-top:16px"><div class="card-head"><h2>Son emirler</h2><span class="hint">${NETS[net]}</span></div><div id="bn-orders">${ordersTable(orders, bots)}</div></div>` : ''}`;
      if (!key) { wireConnect(); return; }
      $('#bn-forget').onclick = forget;
      $('#bn-refresh').onclick = refreshAll;
      balances();
      wireOrder();
      stamp();
      wireBots(bots, o.limits, o.engine);
    }

    function connected(k) {
      const p = k.permissions || {};
      const ip = net === 'live' ? (p.ipRestrict ? '<span class="up">IP kısıtı var</span>' : '<span class="down">IP kısıtı yok: Binance\'te anahtarı sunucunun IP adresleriyle sınırlaman önerilir</span>') : '';
      return `<div class="card bn-conn"><div><b>Bağlı</b> · anahtar <span class="num">${esc(k.hint)}</span> · ${NETS[net]}
          ${ip ? ` · ${ip}` : ''}<div class="muted small">Eklendi ${fdate(k.created_at, true)}${k.checked_at ? ` · son kontrol ${fdate(k.checked_at, true)}` : ''}.
          Anahtarın sunucuda şifreli duruyor ve bu sayfaya geri gönderilmiyor. Para çekme izni olan anahtar kabul edilmez.</div></div>
        <button class="btn sm" id="bn-forget">Bağlantıyı kaldır</button></div>`;
    }

    // Live trading is closed to this visitor (a guest of a shared copy, or closed for everyone). Someone who connected a
    // live key before the rule changed keeps the ways out: sell the bots' coins, delete the bots, remove the key.
    function closedLive(body, live, key, bots, orders) {
      const guest = !isOwner();
      if (!key && !bots.length) {
        body.innerHTML = `<div class="card bn-closed"><h2>Gerçek hesap bu kopyada kapalı</h2>
          <p class="muted">${guest ? 'FinSent\'i davetle kullanıyorsun. Gerçek bir Binance hesabı bağlamak, işlem yapabilen anahtarını uygulamanın sahibinin sunucusuna emanet etmek ve botların gerçek parayla, sen ekranda değilken de işlem yapması demek. Bu yüzden davetlilere yalnızca deneme ağı açık. Stratejilerini, botlarını ve elle emirlerini deneme ağında aynen çalıştırabilirsin; orada para gerçek değildir.'
            : esc(live.why || 'Gerçek Binance hesabı bu kurulumda kapalı. Deneme ağını (testnet) kullanabilirsin.')}</p>
          <button class="btn primary" type="button" id="bn-to-test">Deneme ağına geç</button></div>`;
        $('#bn-to-test').onclick = () => { setNet('testnet'); render(); };
        return;
      }
      body.innerHTML = `<div class="note bn-warn">Bu bağlantı kural değişmeden önce eklendi. Botların artık işlem yapmaz; coinlerini satıp bağlantıyı kaldırabilirsin.</div>
        ${key ? connected(key) : ''}
        ${bots.length ? `<div class="card" style="margin-top:16px"><div class="card-head"><h2>Botlar</h2></div><div class="bn-bots">${bots.map((b) => botCard(b, true)).join('')}</div></div>` : ''}
        <div class="card" style="margin-top:16px"><div class="card-head"><h2>Son emirler</h2><span class="hint">${NETS[net]}</span></div><div id="bn-orders">${ordersTable(orders, bots)}</div></div>`;
      if (key) $('#bn-forget').onclick = forget;
      wireBotActions();
    }

    // ------------------------------------------------------------------ refreshing by itself
    // The bots, the engine line and the last orders, asked again: drawn in place, so an open "Son sinyaller", an open
    // chart and whatever is being typed in the order box or the new-bot form stay as they are. The balances are
    // Binance's own (a request that costs): they are read again by "Yenile", which also refreshes the rest.
    async function refreshQuiet(force = false) {
      if ((!force && document.hidden) || acting || refreshing || Live.page !== myPage || !$('#bn-body')) return;
      refreshing = true;
      try {
        let o;
        try { o = await api('/exchange'); } catch { return; }          // a failed refresh changes nothing on screen
        if (acting || Live.page !== myPage) return;
        if (refreshKind(lastO, o, net) === 'full') { await render(o); return; }
        lastO = o; refreshedAt = Date.now();
        const bots = o.bots.filter((b) => b.network === net), exitOnly = net === 'live' && o.live && o.live.allowed === false;
        shown = bots;
        const eng = $('.bn-engine');
        if (eng) eng.outerHTML = engineLine(o.engine, bots);
        for (const b of bots) {
          const old = $(`.bn-bot[data-id="${b.id}"]`);
          if (!old) continue;
          const tpl = document.createElement('template');
          tpl.innerHTML = botCard(b, exitOnly).trim();
          const card = tpl.content.firstElementChild;
          for (const sel of ['.bn-ticks', '.bn-prompt']) {
            const was = old.querySelector(sel), now = card.querySelector(sel);
            if (was && now) now.open = was.open;
          }
          const hist = old.querySelector('.bn-hist-d'), slot = card.querySelector('.bn-hist-d');
          if (hist && slot) slot.replaceWith(hist);    // the chart already drawn (and its toggle) moves over as it is
          old.replaceWith(card);
        }
        wireBotActions();
        const box = $('#bn-orders');
        if (box) box.innerHTML = ordersTable(o.orders.filter((x) => x.network === net), bots);
        stamp();
      } finally { refreshing = false; }
    }
    function refreshAll() { balances(); refreshQuiet(true); }
    function stamp() {
      const el = $('#bn-upd');
      if (el && refreshedAt) el.textContent = `güncellendi ${new Date(refreshedAt).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' })}`;
    }
    // the clock: one timer per visit of the page, stopped once the user has gone to another page
    const beat = () => {
      if (Live.page !== myPage) return;
      refreshQuiet().finally(() => { if (Live.page === myPage) setTimeout(beat, refreshEvery(shown)); });
    };
    setTimeout(beat, 30e3);
    const onShow = () => {
      if (Live.page !== myPage) { document.removeEventListener('visibilitychange', onShow); return; }
      if (!document.hidden && Date.now() - refreshedAt > 30e3) refreshQuiet();
    };
    document.addEventListener('visibilitychange', onShow);
    // a request of the visitor's own: a refresh in the meantime would draw over what it is doing
    const acts = async (fn) => { acting++; try { return await fn(); } finally { acting--; } };

    async function forget() {
      if (!confirm(`${NETS[net]} için kayıtlı anahtar silinsin mi? Bu hesaptaki botlar durur (coinlerin Binance'te kalır).`)) return;
      try { await api(`/exchange/keys/${net}/delete`, { method: 'POST' }); toast('Anahtar silindi'); } catch (e) { toast(e.message); }
      render();
    }

    // The owner's live tab before a live key: what connecting one means, three boxes to tick, then the key itself.
    function liveConnectCard() {
      const tick = (t) => `<label class="bn-ack"><input type="checkbox" data-ack> ${t}</label>`;
      return `<div class="card"><h2>Gerçek hesabı bağlamadan önce</h2>
        <ul class="bn-risk">
          <li>Botlar ve elle verdiğin emirler gerçek parayla, senin Binance hesabında gerçekleşir. Botlar sen ekranda değilken de işlem yapar.</li>
          <li>Kayıp tamamen sana aittir ve geri alınamaz. Strateji, yapay zekâ ya da bu uygulamadaki bir hata para kaybettirebilir.</li>
          <li>Bu bölüm gerçek bir Binance hesabında henüz uçtan uca denenmedi. Önce deneme ağında en az birkaç gün çalıştır.</li>
          <li>Canlı ve Grok botları hep açık sunucudaki canlı motora bağlıdır. Motor durursa botlar işlem yapmaz ve zarar durdur da çalışmaz.</li>
          <li>Anahtarın bu sunucuda şifreli durur. Para çekme, aktarım, vadeli ve marjin izni olan anahtar kabul edilmez. Anahtarı Binance'te bu sunucunun IP adresleriyle sınırlaman önerilir.</li>
        </ul>
        <ol class="bn-steps"><li>Binance'te <b>Profil → API Yönetimi → API Oluştur</b> (sistem tarafından oluşturulan anahtar).</li>
          <li>İzinlerden yalnızca <b>Okumayı Etkinleştir</b> ve <b>Spot ve Marjin İşlemini Etkinleştir</b> açık kalsın.</li>
          <li><b>Para çekmeyi asla açma.</b> Açıksa anahtar reddedilir; hesaplar arası aktarım, vadeli ve marjin izni de reddedilir.</li></ol>
        <form id="bn-connect" class="bn-form" autocomplete="off">
          <input class="field" name="api_key" placeholder="API Key" autocomplete="off" spellcheck="false" autocapitalize="none">
          <input class="field" name="api_secret" type="password" placeholder="Secret Key" autocomplete="new-password" spellcheck="false" autocapitalize="none">
          <div class="bn-acks bn-wide">${tick('Önce deneme ağında denedim; gerçek hesapta küçük bir bütçeyle başlayacağım.')}
            ${tick('Anahtarda yalnızca okuma ve spot işlem izni açık.')}
            ${tick('Gerçek parayla işlem yapılacağını, kararların ve kayıpların bana ait olduğunu biliyorum.')}</div>
          <button class="btn primary bn-wide" type="submit" disabled>Anladım, gerçek hesabı bağla</button></form></div>`;
    }

    // the test network's connect form (the live one is liveConnectCard: warnings and three boxes first)
    function connectForm(n) {
      const steps = `<ol class="bn-steps"><li><a href="https://testnet.binance.vision/" target="_blank" rel="noopener">testnet.binance.vision</a> adresine GitHub hesabınla gir.</li>
            <li><b>Generate HMAC_SHA256 Key</b> ile bir anahtar oluştur.</li><li><b>API Key</b> ve <b>Secret Key</b> değerlerini aşağıya yapıştır.</li></ol>
           <p class="muted small">Deneme ağında para gerçek değildir: botlarını ve emirlerini önce burada dene.</p>`;
      return `<div class="card"><h2>${NETS[n]} bağla</h2>${steps}
        <form id="bn-connect" class="bn-form" autocomplete="off">
          <input class="field" name="api_key" placeholder="API Key" autocomplete="off" spellcheck="false" autocapitalize="none">
          <input class="field" name="api_secret" type="password" placeholder="Secret Key" autocomplete="new-password" spellcheck="false" autocapitalize="none">
          <button class="btn primary" type="submit">Bağla</button></form>
        <p class="muted small">Anahtar Binance'e sorularak denenir, sonra sunucuda AES-256 ile şifrelenmiş olarak saklanır ve bir daha gösterilmez.
          İstediğin an buradan ya da Binance'ten silebilirsin.</p></div>`;
    }

    function wireConnect(ack = false) {
      const f = $('#bn-connect');
      const btn = f.querySelector('button[type=submit]'), label = btn.textContent;
      const boxes = $$('[data-ack]', f);
      const ready = () => { btn.disabled = boxes.some((x) => !x.checked); };
      boxes.forEach((x) => (x.onchange = ready));
      f.onsubmit = async (e) => {
        e.preventDefault();
        if (ack && boxes.some((x) => !x.checked)) return;
        btn.disabled = true; btn.textContent = 'Binance\'e soruluyor…';
        try {
          const r = await api('/exchange/keys', { method: 'POST', body: JSON.stringify({ network: net, api_key: f.api_key.value.trim(), api_secret: f.api_secret.value.trim(), ...(ack ? { ack: ACK } : {}) }) });
          f.reset();
          toast(r.ip_restricted === false ? 'Bağlandı. Öneri: anahtarı Binance\'te IP ile sınırla.' : 'Bağlandı');
          render();
        } catch (err) { toast(err.message); btn.textContent = label; if (ack) ready(); else btn.disabled = false; }
      };
    }

    // ------------------------------------------------------------------ balances
    // The account as Binance answered it last (balances with their USDT value and whether they trade against USDT
    // here, free USDT, and every coin with a USDT pair on this network): the order box suggests and checks from it.
    let acct = null, balQ = '', hideDust = true, side = 'buy';
    const baseOf = (v) => {
      const s = String(v || '').trim().toUpperCase();
      const b = s.length > 4 && s.endsWith('USDT') ? s.slice(0, -4) : s;
      return /^[A-Z0-9]{2,15}$/.test(b) && b !== 'USDT' ? b : '';
    };
    const held = (base) => (acct?.balances || []).find((b) => b.asset === base) || null;
    const hasPair = (base) => !acct?.pairs?.length || acct.pairs.includes(base) || !!held(base)?.pair;

    async function balances() {
      const box = $('#bn-bal');
      if (!box) return;
      try {
        acct = await api(`/exchange/account?network=${net}`);
      } catch (e) {
        box.innerHTML = `<div class="card-head"><h2>Bakiyeler</h2><button class="btn sm" id="bn-refresh">Yenile</button></div><div class="down small">${esc(e.message)}</div>`;
        $('#bn-refresh').onclick = refreshAll;
        return;
      }
      const a = acct, small = a.balances.filter((b) => b.asset !== 'USDT' && !((b.usdt || 0) >= 1)).length;
      box.innerHTML = `<div class="card-head"><h2>Bakiyeler</h2><div class="toolbar" style="margin:0"><span class="hint">toplam ≈ ${usd(a.total_usdt)}</span>
          <button class="btn sm" id="bn-refresh">Yenile</button></div></div>
        ${net === 'testnet' ? `<p class="muted small" style="margin:0 0 8px">Bu bakiyeleri Binance'in deneme ağı veriyor: her deneme hesabına USDT, BTC, ETH, BNB ve
          onlarca başka coinden sahte bakiye yüklenir; gerçek para değildir. Binance deneme ağını yaklaşık ayda bir sıfırlar, o zaman bakiyeler
          ve emir geçmişi başa döner.</p>` : ''}
        ${a.balances.length ? `<div class="bn-bal-tools"><input class="field" id="bn-bal-q" placeholder="Varlık ara (BTC, ETH…)" value="${esc(balQ)}" autocomplete="off" spellcheck="false">
            ${small ? `<label class="small muted"><input type="checkbox" id="bn-dust" ${hideDust ? 'checked' : ''}> 1 USDT altını gizle (${small})</label>` : ''}</div>
          <div class="tbl-wrap scroll" style="max-height:360px" id="bn-rows"></div>` : '<div class="empty">Hesapta bakiye yok.</div>'}
        ${a.can_trade ? '' : '<p class="down small">Binance bu hesapta işlem izni vermiyor.</p>'}`;
      $('#bn-refresh').onclick = refreshAll;
      const q = $('#bn-bal-q');
      if (q) q.oninput = () => { balQ = q.value; rows(); };
      const d = $('#bn-dust');
      if (d) d.onchange = () => { hideDust = d.checked; rows(); };
      rows();
      orderInfo();
    }

    function rows() {
      const box = $('#bn-rows');
      if (!box || !acct) return;
      const q = balQ.trim().toUpperCase();
      const list = acct.balances.filter((b) => (q ? b.asset.includes(q) : !(hideDust && b.asset !== 'USDT' && !((b.usdt || 0) >= 1))));
      const mine = botQty(shown);
      box.innerHTML = list.length ? `<table class="tbl"><tr><th>Varlık</th><th>Serbest</th><th>Emirde</th><th>Değer</th><th></th></tr>
        ${list.map((b) => `<tr><td><b>${esc(b.asset)}</b></td><td class="num">${qtyTxt(b.free)}${mine[b.asset] ? `<div class="muted small" title="Botlarının aldığı ve yönettiği miktar">botlarda ${qtyTxt(mine[b.asset])}</div>` : ''}</td><td class="num">${b.locked ? qtyTxt(b.locked) : ''}</td>
          <td class="num">${b.usdt !== null ? usd(b.usdt) : '<span class="muted">–</span>'}</td>
          <td class="bn-act">${b.pair ? `<button class="btn sm" data-buy="${esc(b.asset)}">Al</button><button class="btn sm" data-sell="${esc(b.asset)}"${b.free > 0 ? '' : ' disabled'}>Sat</button>`
            : b.asset === 'USDT' ? '' : '<span class="muted small" title="Bu ağda bu coinin USDT paritesi yok">parite yok</span>'}</td></tr>`).join('')}</table>`
        : `<div class="empty">${q ? 'Bu adla bir varlık yok.' : 'Gösterilecek bakiye yok.'}</div>`;
      $$('[data-buy]', box).forEach((x) => (x.onclick = () => fill(x.dataset.buy, 'buy')));
      $$('[data-sell]', box).forEach((x) => (x.onclick = () => fill(x.dataset.sell, 'sell')));
    }

    // A row's Al/Sat: the order box takes the pair and the side; selling starts as "all of the free balance".
    function fill(asset, s) {
      const sym = $('#bn-sym');
      if (!sym) return;
      sym.value = `${asset}USDT`;
      setSide(s);
      // "sell all" starts ticked, unless the whole free balance is the bots' (then nothing would be sold)
      const h = held(asset), bq = botQty(shown)[asset] || 0;
      $('#bn-all').checked = s === 'sell' && !(h && bq >= h.free);
      $('#bn-amt').disabled = $('#bn-all').checked;
      $('#bn-amt').value = '';
      orderInfo();
      sym.closest('.card')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      if (s === 'buy') $('#bn-amt').focus();
    }

    // ------------------------------------------------------------------ the order box
    function orderForm(n) {
      return `<div class="card-head"><h2>Elle emir</h2><span class="hint">piyasa emri · ${NETS[n]}</span></div>
        <div class="pp-form">
          <div class="sym-input pick" style="min-height:38px;display:block"><input id="bn-sym" class="field" placeholder="Coin ya da parite (BTC, ETHUSDT…)" autocomplete="off" spellcheck="false" autocapitalize="characters"><div class="search-results" id="bn-res"></div></div>
          <div class="seg" id="bn-side"><button data-v="buy" class="on">Al</button><button data-v="sell">Sat</button></div>
          <input type="number" class="field" id="bn-amt" placeholder="Tutar (USDT)" min="0" step="0.01">
          <div class="bn-pct" id="bn-pct">${[25, 50, 100].map((p) => `<button class="btn sm" data-p="${p}">%${p}</button>`).join('')}</div>
          <label class="small muted" id="bn-all-l" hidden><input type="checkbox" id="bn-all"> <span id="bn-all-t">Serbest bakiyenin hepsini sat</span></label>
          <div class="small muted" id="bn-info"></div>
          <button class="btn primary" id="bn-go">Emri gönder</button>
        </div>
        <p class="muted small" style="margin:10px 0 0">Emir Binance'e o anki piyasa fiyatından gider. Binance'in en küçük işlem tutarı çoğu paritede 5 USDT'dir; komisyonu Binance alır.
          Kutuya tıklayınca elindeki coinler çıkar; Binance'teki bütün USDT paritelerini adıyla arayabilirsin.</p>`;
    }

    function setSide(v) {
      side = v === 'sell' ? 'sell' : 'buy';
      $$('#bn-side button').forEach((x) => x.classList.toggle('on', x.dataset.v === side));
      $('#bn-all-l').hidden = side !== 'sell';
      if (side !== 'sell') $('#bn-all').checked = false;
      $('#bn-amt').disabled = $('#bn-all').checked;
      orderInfo();
    }

    // Under the box: what one has of the chosen coin and of USDT, so the amount can be chosen knowingly.
    function orderInfo() {
      const box = $('#bn-info');
      if (!box) return;
      const base = baseOf($('#bn-sym')?.value), h = base ? held(base) : null, parts = [];
      if (acct) parts.push(`Serbest USDT: <b class="num">${num(acct.free_usdt || 0, 2)}</b>`);
      const bq = base ? botQty(shown)[base] || 0 : 0;
      if (base && acct) {
        parts.push(h && h.free > 0 ? `Serbest ${esc(base)}: <b class="num">${qtyTxt(h.free)}</b>${h.price ? ` ≈ ${usd(h.free * h.price)}` : ''}` : `Hesapta ${esc(base)} yok`);
        if (bq) parts.push(`botlarında ${qtyTxt(bq)} (satışa dahil edilmez)`);
        if (!hasPair(base)) parts.push(`<span class="down">Bu ağda ${esc(base)}USDT paritesi yok</span>`);
      }
      const t = $('#bn-all-t');
      if (t) t.textContent = bq ? 'Botlara ait olmayan serbest bakiyenin hepsini sat' : 'Serbest bakiyenin hepsini sat';
      box.innerHTML = parts.join(' · ');
    }

    // The rows the box suggests: every coin with a USDT pair on this network (the coins one holds first, with the
    // amount), named where the app knows the coin.
    function pickRows() {
      const names = Object.fromEntries((cryptoList || []).map((s) => [s.symbol, s]));
      const mine = new Map((acct?.balances || []).filter((b) => b.pair).map((b) => [b.asset, b]));
      const bases = new Set([...mine.keys(), ...(acct?.pairs?.length ? acct.pairs : (cryptoList || []).map((s) => baseOf(s.symbol)).filter(Boolean))]);
      return [...bases].map((base) => {
        const sym = `${base}USDT`, n = names[sym], h = mine.get(base);
        const title = [h ? `bakiyende ${qtyTxt(h.free + h.locked)}${h.usdt ? ` ≈ ${usd(h.usdt)}` : ''}` : '', n?.title || ''].filter(Boolean).join(' · ');
        return { symbol: sym, title, keys: `${base.toLowerCase()} ${n?.keys || ''}`.trim(), weight: h ? 1e12 + (h.usdt || 0) : Number(n?.volume_try || n?.weight || 0) };
      });
    }

    function wireOrder() {
      const sym = $('#bn-sym');
      if (window.symbolPicker) {
        window.symbolPicker(sym, $('#bn-res'), pickRows, () => orderInfo(), 10,
          () => pickRows().filter((r) => r.weight >= 1e12).sort((x, y) => y.weight - x.weight).slice(0, 10));
      }
      sym.addEventListener('input', orderInfo);
      $$('#bn-side button').forEach((b) => (b.onclick = () => setSide(b.dataset.v)));
      $('#bn-all').onchange = () => { $('#bn-amt').disabled = $('#bn-all').checked; };
      $$('#bn-pct button').forEach((b) => (b.onclick = () => {
        const p = Number(b.dataset.p), base = baseOf(sym.value), h = base ? held(base) : null;
        if (side === 'sell') {
          const own = h ? Math.max(0, h.free - (botQty(shown)[base] || 0)) : 0;      // the bots' coins are not offered
          if (!h || !(own > 0) || !h.price) { toast(base ? `Hesapta satılacak (botlarına ait olmayan) ${base} yok` : 'Önce bir coin seç'); return; }
          if (p === 100) { $('#bn-all').checked = true; $('#bn-amt').disabled = true; $('#bn-amt').value = ''; return; }
          $('#bn-all').checked = false; $('#bn-amt').disabled = false;
          $('#bn-amt').value = (Math.floor(own * h.price * p) / 100).toFixed(2);
        } else {
          if (!acct || !(acct.free_usdt > 0)) { toast('Serbest USDT yok'); return; }
          $('#bn-amt').value = (Math.floor(acct.free_usdt * p) / 100).toFixed(2);
        }
      }));
      $('#bn-go').onclick = async () => {
        const base = baseOf(sym.value), symbol = base ? `${base}USDT` : '', all = side === 'sell' && $('#bn-all').checked, amt = Number($('#bn-amt').value);
        if (!symbol) { toast('Bir coin ya da USDT paritesi yaz (ör. BTC ya da BTCUSDT)'); return; }
        if (!hasPair(base)) { toast(`Bu ağda ${symbol} paritesi yok`); return; }
        if (!all && !(amt > 0)) { toast('USDT olarak bir tutar gir'); return; }
        sym.value = symbol;
        const what = all ? `${symbol}: serbest ${base} bakiyesinin hepsi satılacak` : `${symbol}: ${num(amt, 2)} USDT'lik ${side === 'buy' ? 'alım' : 'satış'}`;
        if (!confirm(`${net === 'live' ? 'GERÇEK HESAPTA ' : 'Deneme ağında '}piyasa emri verilecek.\n\n${what}\n\nOnaylıyor musun?`)) return;
        const btn = $('#bn-go');
        btn.disabled = true;
        const send = (override) => api('/exchange/order', { method: 'POST', body: JSON.stringify({ network: net, symbol, side, quote_usdt: all ? null : amt, all, ...(override ? { override_bots: true } : {}) }) });
        await acts(async () => {
          try {
            let r;
            try { r = await send(false); } catch (e) {
              // the sale would take coins a bot holds: said, and done only if the visitor says so again
              if (e.status !== 409 || side !== 'sell' || !confirm(`${e.message}\n\nYine de botların payı dahil satılsın mı?`)) throw e;
              r = await send(true);
            }
            toast(`${r.side === 'buy' ? 'Alındı' : 'Satıldı'}: ${qtyTxt(r.qty)} ${base} · ${usd(r.quote)}`);
            $('#bn-amt').value = '';
            await render();
          } catch (e) { toast(e.message); btn.disabled = false; }
        });
      };
    }

    // ------------------------------------------------------------------ bots
    // Three kinds: a saved strategy once a day (the host's 03:50 run), the same strategy on intraday candles (the host's
    // live engine runs it at every closed candle and the server trades when its weights change), and Grok deciding from
    // the person's own words. The live engine reports itself once a minute (overview.engine).
    const IV = { '1s': '1 sn', '1m': '1 dk', '3m': '3 dk', '5m': '5 dk', '15m': '15 dk', '30m': '30 dk', '1h': '1 saat', '4h': '4 saat' };
    const MODE_TXT = { daily: 'Günlük', live: 'Canlı', ai: 'Grok' };
    const TICK_TXT = { running: ['sürüyor', ''], done: ['işlem yapıldı', 'pos'], partial: ['kısmen', 'acc'], failed: ['olmadı', 'neg'],
      unchanged: ['değişmedi', ''], stopped: ['zarar durdur', 'neg'] };
    const AI_EXAMPLES = [
      "Örnek 1: BTC, 4 saatlik mumlarda 50 mumluk ortalamanın üstündeyse ve RSI 70'in altındaysa bütçenin %60'ıyla al; ortalamanın altına inerse hepsini sat.",
      'Örnek 2: ETH ile SOL arasında son 24 saatte daha güçlü olana ağırlık ver; ikisi de %3\'ten fazla düştüyse nakitte kal.',
      'Örnek 3: Borsa saldırısı, yasak gibi çok olumsuz bir haber çıkarsa hepsini sat; yoksa BTC\'de %50 kal.',
    ];
    const isStopped = (b) => b.status === 'paused' && /^Zarar durdur/.test(b.last_status || '');
    const weightsTxt = (t) => (t && Object.keys(t).length ? Object.entries(t).map(([s, w]) => `${esc(s.replace(/USDT$/, ''))} %${num(w * 100, 0)}`).join(', ') : 'hepsi nakit');
    // A candle's time in the visitor's clock: hh:mm (with seconds on a 1-second bot), the day too when it is not today.
    const barTime = (iso, sec) => {
      const d = new Date(iso);
      if (!iso || Number.isNaN(d.getTime())) return '–';
      const t = d.toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit', ...(sec ? { second: '2-digit' } : {}) });
      return d.toDateString() === new Date().toDateString() ? t : `${d.toLocaleDateString('tr-TR', { day: '2-digit', month: '2-digit' })} ${t}`;
    };

    // The gain so far (from the host's value marks, every quarter hour): value, gain on the budget, and what holding the
    // bot's coins equally from the first mark would have made. A percent of the budget, as a signed figure.
    const sgnPct = (v, d = 2) => (v === null || v === undefined ? '–' : `${v > 0 ? '+' : ''}%${num(v, d)}`);
    const cls = (v) => (v > 0 ? 'up' : v < 0 ? 'down' : '');
    function perfLine(b) {
      const pf = b.perf;
      if (!pf) return (b.mode || 'daily') === 'daily' ? '' : '<div class="small muted">Kâr/zarar, motor botun değerini ilk kez kaydedince görünür (15 dakikada bir).</div>';
      return `<div class="small bn-perf">Şu anki değer <b class="num">${usd(pf.value)}</b> · kâr/zarar <b class="num ${cls(pf.pnl)}">${pf.pnl > 0 ? '+' : ''}${usd(pf.pnl)} (${sgnPct(pf.pnl_pct)})</b>
        ${pf.hold_pct !== null && pf.hold_pct !== undefined ? ` · aynı coinleri eşit alıp tutsaydın <b class="num ${cls(pf.hold_pct)}">${sgnPct(pf.hold_pct)}</b>` : ''}
        <span class="muted">· ${barTime(pf.first_at)} → ${barTime(pf.last_at)}</span></div>`;
    }

    // the bot's chart (value against holding), its numbers, Grok's decisions (holds included) and its orders
    async function loadHistory(box, id) {
      box.innerHTML = '<div class="skeleton" style="height:160px"></div>';
      let h;
      try { h = await api(`/exchange/bots/${id}/history`); } catch (e) { box.innerHTML = `<div class="empty small">${esc(e.message)}</div>`; return; }
      const pf = h.perf;
      const dec = h.decisions || [];
      const asked = dec.filter((d) => d.kind !== 'gate').length;
      const ord = h.orders || [];
      const cid = `bn-chart-${id}`;
      // after a resume from a stop-loss the stop is measured from the cash left; the gain still from the first budget
      const rebased = h.stop_base_usdt !== undefined && Math.abs(h.stop_base_usdt - h.budget_usdt) >= 0.01;
      box.innerHTML = `${pf ? `<div class="bn-stats small">
          <div class="stat"><div class="l">Değer</div><div class="v num">${usd(pf.value)}</div></div>
          <div class="stat"><div class="l">Kâr/zarar</div><div class="v num ${cls(pf.pnl)}">${sgnPct(pf.pnl_pct)}</div></div>
          <div class="stat"><div class="l">Al-tut (eşit)</div><div class="v num ${cls(pf.hold_pct)}">${sgnPct(pf.hold_pct)}</div></div>
          <div class="stat"><div class="l">En büyük düşüş</div><div class="v num ${pf.max_drawdown_pct ? 'down' : ''}">${pf.max_drawdown_pct ? `-%${num(pf.max_drawdown_pct, 2)}` : '%0'}</div></div></div>
        <div class="small muted">Gerçekleşen ${h.filled.orders} emir, toplam ${usd(h.filled.volume_usdt, 0)} işlem hacmi (Binance her işlemde yaklaşık %0,1 komisyon alır). Bütçe ${usd(h.budget_usdt)}${rebased ? `; zarar durdur ile durduktan sonra ${h.rebased_at ? `${fdate(h.rebased_at, true)} tarihinde ` : ''}yeniden başlatıldı; zarar durdur artık ${usd(h.stop_base_usdt)} üzerinden ölçülüyor (kâr/zarar ilk bütçeye göre)` : ''}.</div>
        <div style="height:200px;margin-top:8px"><canvas id="${cid}"></canvas></div>`
        : '<div class="small muted">Henüz değer kaydı yok: motor botun değerini 15 dakikada bir yazar.</div>'}
        ${dec.length ? `<details style="margin-top:8px" open><summary class="small">Grok'un son kararları (${asked}) · bekle kararları dahil${h.gated ? ` · ${h.gated} mumda Grok'a sorulmadı` : ''}</summary>
          <table class="tbl flat small"><tr><th>Mum</th><th>Hedef</th><th>Güven</th><th>Gerekçe</th></tr>
          ${dec.map((d) => (d.kind === 'gate'
            ? `<tr class="bn-gated"><td class="num muted">${d.n > 1 ? `${barTime(d.from)} – ${barTime(d.at)}` : barTime(d.at)}</td><td colspan="3" class="wrap muted">${esc(gateText(d.n))}</td></tr>`
            : `<tr><td class="num">${barTime(d.at)}</td><td>${d.targets ? weightsTxt(d.targets) : '–'}</td>
            <td class="num">${d.confidence !== null && d.confidence !== undefined ? `%${num(d.confidence * 100, 0)}` : '–'}</td><td class="wrap muted">${esc(d.reason || '')}</td></tr>`)).join('')}</table></details>` : ''}
        ${ord.length ? `<details style="margin-top:8px"><summary class="small">Botun emirleri (${ord.length})</summary>
          <table class="tbl flat small"><tr><th>Zaman</th><th>Parite</th><th>Yön</th><th>Miktar</th><th>Tutar</th><th>Fiyat</th><th>Durum</th></tr>
          ${ord.map((o) => `<tr><td>${ftime(o.created_at)}</td><td>${esc(o.symbol)}</td><td class="${o.side === 'buy' ? 'up' : 'down'}">${o.side === 'buy' ? 'al' : 'sat'}</td>
            <td class="num">${qtyTxt(o.qty)}</td><td class="num">${usd(o.quote_usdt)}</td><td class="num">${o.price ? num(Number(o.price), 4) : '–'}</td><td>${esc(o.status)}</td></tr>`).join('')}</table></details>` : ''}`;
      if (pf && pf.series.length > 1) {
        chart(cid, {
          type: 'line',
          data: { labels: pf.series.map((x) => barTime(x[0])), datasets: [
            { label: 'Bot', data: pf.series.map((x) => x[1]), borderColor: css('--accent'), borderWidth: 2, pointRadius: 0, tension: .2 },
            { label: 'Al-tut', data: pf.series.map((x) => x[2]), borderColor: 'rgba(163,162,157,.6)', borderWidth: 1.5, borderDash: [4, 3], pointRadius: 0, tension: .2 },
            { label: 'Bütçe', data: pf.series.map(() => h.budget_usdt), borderColor: 'rgba(255,255,255,.18)', borderWidth: 1, pointRadius: 0 }] },
          options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false }, animation: false,
            plugins: { legend: { display: true, labels: { boxWidth: 10 } } },
            scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 6 } }, y: { position: 'right' } } },
        });
      }
    }

    function engineLine(e, bots) {
      if (!e) return '';
      const live = bots.filter((b) => b.mode && b.mode !== 'daily').length;
      return e.alive
        ? `<div class="bn-engine up small">● Canlı motor çalışıyor · son yoklama ${barTime(e.at)}${e.bots ? ` · ${e.bots} bot izleniyor` : ''}</div>`
        : `<div class="bn-engine ${live ? 'down' : 'muted'} small">● Canlı motor şu an çalışmıyor: canlı botlar işlem yapmaz ve zarar durdur da çalışmaz${live ? '' : ' (günlük botlar etkilenmez)'}.</div>`;
    }

    // The stop-loss as the person set it (steps of 0.5, kept with two decimals): 7.5 must not show as 8.
    const decimals = (v) => (Number.isInteger(Number(v)) ? 0 : Number.isInteger(Math.round(Number(v) * 1000) / 100) ? 1 : 2);

    function botCard(b, exitOnly = false) {
      const status = { active: ['çalışıyor', 'pos'], paused: ['duraklatıldı', 'acc'] };
      const st = isStopped(b) ? ['zarar durdur', 'neg'] : (status[b.status] || [b.status, '']);
      const mode = b.mode || 'daily', sec = b.interval === '1s';
      const pos = b.positions.map((p) => `${esc(p.symbol.replace(/USDT$/, ''))} ${qtyTxt(p.qty)}`).join(' · ');
      const rebased = b.stop_base_usdt !== undefined && Math.abs(b.stop_base_usdt - b.budget_usdt) >= 0.01;      // resumed after a stop-loss
      const limits = [b.stop_loss_pct && mode !== 'daily' ? `zarar durdur %${num(b.stop_loss_pct, decimals(b.stop_loss_pct))}${rebased ? ` (${usd(b.stop_base_usdt)} üzerinden)` : ''}` : '', mode !== 'daily' ? `günde en çok ${b.max_trades_day} emir` : ''].filter(Boolean).join(' · ');
      const ticks = b.ticks || [];
      return `<div class="bn-bot" data-id="${b.id}"><div class="bn-bot-h"><b>${esc(b.name)}</b> <span class="pill ${st[1]}">${st[0]}</span>
          <span class="pill">${MODE_TXT[mode] || esc(mode)}${b.interval ? ` · ${IV[b.interval] || esc(b.interval)}` : ''}</span>
          <span class="muted small">${b.symbols.map(esc).join(', ')}</span></div>
        <div class="small">Bütçe ${usd(b.budget_usdt)} · botun nakdi ${usd(b.cash_usdt)} · tek emir en çok ${usd(b.max_order_usdt, 0)}${limits ? ` · ${limits}` : ''}</div>
        <div class="small">${pos ? `Elindeki: ${pos}` : '<span class="muted">Henüz coin almadı.</span>'}</div>
        ${perfLine(b)}
        ${mode === 'ai' && b.prompt ? `<details class="bn-prompt small"><summary>Strateji metni</summary><div class="wrap">${esc(b.prompt)}</div>${b.news ? '<div class="muted">Haberleri ve X\'i de takip ediyor.</div>' : ''}</details>` : ''}
        ${b.last_signal ? `<div class="small muted">Son sinyal ${esc(b.last_signal.as_of)}: ${weightsTxt(b.last_signal.targets)}</div>` : ''}
        ${mode !== 'daily' && b.last_bar_at ? `<div class="small muted">Son mum ${barTime(b.last_bar_at, sec)}</div>` : ''}
        ${mode === 'ai' && b.last_reason ? `<div class="small bn-reason">Grok: ${esc(b.last_reason)}</div>` : ''}
        ${b.last_status ? `<div class="small muted">${esc(b.last_status)}</div>`
          : `<div class="small muted">${mode === 'daily' ? 'İlk çalışma bu gece 03:50\'de.' : 'İlk sinyal bir sonraki mum kapanınca.'}</div>`}
        ${ticks.length ? `<details class="bn-ticks"><summary class="small">Son sinyaller (${ticks.length})</summary>
          <table class="tbl flat small"><tr><th>Mum</th><th>Hedef</th><th>Durum</th><th></th></tr>
          ${ticks.map((t) => {
            const s = TICK_TXT[t.status] || [esc(t.status), ''];
            const why = t.error || t.reason || '';
            return `<tr><td class="num">${barTime(t.bar_at, sec)}</td><td>${t.status === 'failed' && !Object.keys(t.targets || {}).length ? '–' : weightsTxt(t.targets)}</td>
              <td><span class="pill ${s[1]}">${s[0]}</span>${t.orders ? ` ${t.orders} emir` : ''}</td><td class="muted wrap">${esc(why.length > 160 ? `${why.slice(0, 159)}…` : why)}</td></tr>`;
          }).join('')}</table></details>` : ''}
        ${mode !== 'daily' ? '<details class="bn-hist-d"><summary class="small">Performans grafiği, kararlar ve emirler</summary><div class="bn-hist"></div></details>' : ''}
        <div class="toolbar" style="margin:6px 0 0;gap:6px">${exitOnly ? '' : b.status === 'active' ? '<button class="btn sm" data-act="pause">Duraklat</button>' : '<button class="btn sm" data-act="resume">Sürdür</button>'}
          <button class="btn sm" data-act="sell">Hepsini sat ve duraklat</button><button class="btn sm" data-act="delete">Sil</button></div></div>`;
    }

    function botsCard(bots, limits, n, engine) {
      const ivs = (list) => list.map((i) => IV[i] || i).join(', ');
      return `<div class="card-head"><h2>Botlar</h2><span class="hint">en çok ${limits.bots} bot (${limits.ai_bots ?? 2}'si Grok) · bot başına en çok ${limits.symbols} parite · <span id="bn-upd"></span></span></div>
        ${engineLine(engine, bots)}
        <p class="muted small" style="margin-top:6px">Bir bot kendi bütçesini stratejinin istediği dağılıma getirir: önce satar, sonra kalan parayla alır. Yalnızca kendi aldığı coinleri satar;
          senin önceden tuttuklarına dokunmaz. <b>Günlük</b> bot Strateji Laboratuvarı'ndaki stratejini her gün Türkiye saatiyle 03:50'de kapanan günlük muma göre çalıştırır.
          <b>Canlı</b> bot aynı stratejiyi ${ivs(limits.live_intervals || Object.keys(IV))} mumlarla çalıştırır: her mum kapanınca strateji yeniden hesaplanır, hedef değişirse emir verilir.
          <b>Grok</b> botu senin yazdığın stratejiye göre her mumda (${ivs(limits.ai_intervals || ['5m', '15m', '30m', '1h', '4h'])}) Grok'a karar verdirir.
          Strateji kodu ve Grok sunucuda, anahtarlarına erişimi olmayan kapalı bir ortamda çalışır; emirleri yalnızca anahtarını şifreli tutan sunucu verir.</p>
        ${bots.length ? `<div class="bn-bots">${bots.map(botCard).join('')}</div>` : '<div class="empty" style="padding:14px">Henüz bot yok.</div>'}
        <details class="bn-new" ${bots.length ? '' : 'open'}><summary>Yeni bot</summary>
          <div class="seg bn-mode" id="bn-mode" style="margin-top:10px"><button type="button" data-v="daily" class="on">Günlük strateji</button>
            <button type="button" data-v="live">Canlı strateji (dakikalık / saniyelik)</button><button type="button" data-v="ai">Grok (yapay zekâ)</button></div>
          <form id="bn-bot-form" class="bn-form" style="margin-top:10px" autocomplete="off">
            <select class="field" name="strategy_id" data-m="daily live"><option value="">Strateji yükleniyor…</option></select>
            <select class="field" name="interval" data-m="live ai"></select>
            <textarea class="field bn-wide" name="prompt" data-m="ai" rows="5" maxlength="4000" placeholder="Stratejini yaz: ne zaman alsın, ne zaman satsın, bütçenin ne kadarını kullansın.&#10;&#10;${AI_EXAMPLES.map(esc).join('&#10;')}"></textarea>
            <input class="field" name="bot_name" data-m="ai" maxlength="120" placeholder="Bot adı (isteğe bağlı)">
            <div class="bn-wide" data-m="live ai"><div class="sym-input pick" id="bn-chips"><input id="bn-bsym" placeholder="Coin ekle (BTC, SOL…)" autocapitalize="characters"><div class="search-results" id="bn-bres"></div></div>
              <div class="muted small" id="bn-chips-note"></div></div>
            <label class="small" data-m="ai"><input type="checkbox" name="news"> Haberleri ve X'i de takip etsin
              <span class="muted">(her kararda Grok ayrıca internette ve X'te arama yapar: karar daha yavaş gelir ve daha pahalıdır)</span></label>
            <input class="field" name="budget_usdt" type="number" min="${limits.min_budget}" step="1" placeholder="Bütçe (USDT, en az ${limits.min_budget})">
            <input class="field" name="max_order_usdt" type="number" min="5" step="1" placeholder="Tek emirde en çok (USDT)">
            <input class="field" name="stop_loss_pct" type="number" min="1" max="90" step="0.5" data-m="live ai"${n === 'live' ? ' value="10" placeholder="Zarar durdur % (gerekli)"' : ' placeholder="Zarar durdur % (isteğe bağlı)"'}>
            <input class="field" name="max_trades_day" type="number" min="1" max="1000" step="1" data-m="live ai"${n === 'live' ? ' value="20"' : ''} placeholder="Günde en çok emir (${n === 'live' ? 20 : limits.max_trades_day ?? 100})">
            <div class="note bn-warn bn-wide" data-m="live ai" id="bn-fee"></div>
            ${n === 'live' ? '<label class="small"><input type="checkbox" name="confirm_live"> Gerçek parayla işlem yapacağını ve kararların sana ait olduğunu biliyorum</label>' : ''}
            <button class="btn primary" type="submit">Botu başlat</button></form>
          <p class="muted small" id="bn-new-help"></p></details>`;
    }

    // a bot's own buttons: pause or resume, sell everything and pause, delete. The bot is looked up when the button is
    // pressed, in the last answer (shown): a bot that bought in the background since is asked about its coins.
    function wireBotActions() {
      $$('.bn-bot .bn-hist-d').forEach((d) => {
        if (d.dataset.wired) return;
        d.dataset.wired = '1';
        d.addEventListener('toggle', () => { if (d.open) loadHistory(d.querySelector('.bn-hist'), d.closest('.bn-bot').dataset.id); });
      });
      $$('.bn-bot [data-act]').forEach((b) => (b.onclick = () => acts(async () => {
        const id = b.closest('.bn-bot').dataset.id, act = b.dataset.act;
        const bot = shown.find((x) => String(x.id) === id);
        if (!bot) return;
        let body = {};
        if (act === 'sell' && !confirm(`${net === 'live' ? 'GERÇEK HESAPTA ' : ''}"${bot.name}" botunun aldığı bütün coinler piyasa fiyatından satılacak ve bot duraklayacak. Onaylıyor musun?`)) return;
        if (act === 'resume' && isStopped(bot) && !confirm(`"${bot.name}" zarar durdur ile durmuştu. Sürdürürsen zarar durdur sınırı botun şu anki nakdine göre yeniden hesaplanır; kâr/zarar ilk bütçeye göre gösterilmeye devam eder. Sürdürülsün mü?`)) return;
        if (act === 'delete') {
          if (!confirm(`"${bot.name}" botu silinsin mi?`)) return;
          if (bot.positions.length) {
            if (!confirm('Botun elinde coin var. Silersen coinler Binance hesabında kalır, bot onları bir daha yönetmez. Yine de silinsin mi? (Önce satmak için İptal\'e bas ve "Hepsini sat" de.)')) return;
            body = { keep_coins: true };
          }
        }
        b.disabled = true;
        try {
          const r = await api(`/exchange/bots/${id}/${act}`, { method: 'POST', body: JSON.stringify(body) });
          if (act === 'sell') {
            const ok = (r.orders || []).filter((x) => x.ok).length, bad = (r.orders || []).filter((x) => !x.ok);
            toast(`${ok} satış yapıldı${bad.length ? `; ${bad.length} olmadı: ${bad[0].error}` : ''}`);
          }
        } catch (e) { toast(e.message); }
        await render();
      })));
    }

    async function wireBots(bots, limits, engine) {
      wireBotActions();
      const f = $('#bn-bot-form');
      if (!f) return;
      let mode = 'daily', strategies = null, chips = [];
      const maxChips = () => (mode === 'ai' ? limits.ai_symbols || 5 : limits.symbols || 10);
      const cryptoOf = (s) => (s.config?.symbols || []).map(String).filter((x) => /^[A-Z0-9]{2,15}USDT$/.test(x));

      const drawChips = () => {
        const box = $('#bn-chips'), input = $('#bn-bsym');
        $$('.pill', box).forEach((x) => x.remove());
        chips.forEach((s) => {
          const p = document.createElement('span');
          p.className = 'pill';
          p.innerHTML = `${esc(s.replace(/USDT$/, ''))}<button type="button" class="pill-x" title="Çıkar">×</button>`;
          p.querySelector('button').onclick = () => { chips = chips.filter((x) => x !== s); drawChips(); };
          box.insertBefore(p, input);
        });
        $('#bn-chips-note').textContent = `${chips.length}/${maxChips()} parite${mode === 'live' ? ' · stratejinin paritelerinden gelir, değiştirebilirsin' : ''}`;
      };
      const addChip = (v) => {
        const base = baseOf(v);
        if (!base) return false;
        if (!hasPair(base)) { toast(`Bu ağda ${base}USDT paritesi yok`); return false; }
        const sym = `${base}USDT`;
        if (!chips.includes(sym)) {
          if (chips.length >= maxChips()) { toast(`Bu bot en çok ${maxChips()} parite işler`); return false; }
          chips.push(sym);
        }
        drawChips();
        return true;
      };
      const bsym = $('#bn-bsym');
      if (window.symbolPicker) {
        window.symbolPicker(bsym, $('#bn-bres'), pickRows, (s) => { addChip(s); bsym.value = ''; }, 8,
          () => pickRows().filter((r) => r.weight >= 1e12).sort((x, y) => y.weight - x.weight).slice(0, 8));
      }
      bsym.addEventListener('keydown', (e) => {        // a coin typed in full and Enter, when the list offered nothing
        if ((e.key === 'Enter' || e.key === ',') && !e.defaultPrevented && bsym.value.trim()) {
          e.preventDefault();
          if (addChip(bsym.value)) bsym.value = '';
        }
      });

      const fillStrategies = () => {
        if (!strategies) return;
        const ok = strategies.filter((s) => cryptoOf(s).length && (mode !== 'daily' || (s.config?.timeframe || '1d') === '1d'));
        const was = f.strategy_id.value;
        f.strategy_id.innerHTML = ok.length ? `<option value="">Strateji seç</option>${ok.map((s) => `<option value="${s.id}">${esc(s.name)} · ${esc(cryptoOf(s).slice(0, 4).join(', '))}${cryptoOf(s).length > 4 ? '…' : ''}</option>`).join('')}`
          : '<option value="">Kayıtlı kripto stratejin yok</option>';
        if (ok.some((s) => String(s.id) === was)) f.strategy_id.value = was;
      };
      const setMode = (m) => {
        mode = m;
        $$('#bn-mode button').forEach((x) => x.classList.toggle('on', x.dataset.v === m));
        $$('[data-m]', f).forEach((x) => { x.hidden = !x.dataset.m.split(' ').includes(m); });
        f.stop_loss_pct.required = net === 'live' && m !== 'daily';      // a daily bot's stop-loss is never checked: it has none
        const list = m === 'ai' ? limits.ai_intervals || ['5m', '15m', '30m', '1h', '4h'] : limits.live_intervals || Object.keys(IV);
        const was = f.interval.value;
        f.interval.innerHTML = list.map((i) => `<option value="${i}">${IV[i] || i} mum</option>`).join('');
        f.interval.value = list.includes(was) ? was : (m === 'ai' || (net === 'live' && list.includes('15m')) ? '15m' : '1m');      // the live network starts slower
        if (chips.length > maxChips()) chips = chips.slice(0, maxChips());
        fillStrategies();
        drawChips();
        $('#bn-fee').innerHTML = m === 'ai'
          ? 'Her alım ve satımda Binance yaklaşık <b>%0,1 komisyon</b> alır. <b>Yapay zekânın kararları yanlış olabilir</b>: Grok yanılabilir, haberi yanlış yorumlayabilir. Önce deneme ağında dene; küçük bir bütçe ve zarar durdur kullan. Grok botu günde en çok 300 karar verir. Yatırım tavsiyesi değildir.'
          : 'Her alım ve satımda Binance yaklaşık <b>%0,1 komisyon</b> alır. Saniyelik ve dakikalık stratejiler çok sık işlem yaparsa <b>kazancın tamamı komisyona gidebilir</b>. Önce Strateji Laboratuvarı\'nda aynı mum süresiyle ve komisyonla geriye dönük dene, sonra deneme ağında çalıştır. Yatırım tavsiyesi değildir.';
        $('#bn-new-help').innerHTML = m === 'ai'
          ? 'Grok, seçtiğin mum süresinde her mum kapanınca son fiyatlara, göstergelere, botun nakdine ve elindekilere bakıp hedef dağılımı söyler; hedef değişirse emir verilir.'
          : `Yalnızca kripto (USDT paritesi) işleyen stratejiler listelenir${m === 'daily' ? ' (günlük botta yalnızca günlük mumla çalışanlar)' : ''}. Strateji yoksa
            <a href="#/strateji">Strateji Laboratuvarı</a>'nda piyasayı kripto seçip bir strateji kaydet.`;
      };
      $$('#bn-mode button').forEach((x) => (x.onclick = () => setMode(x.dataset.v)));
      f.strategy_id.onchange = () => {                  // a live bot starts with the strategy's own coins
        const s = (strategies || []).find((x) => String(x.id) === f.strategy_id.value);
        if (s && mode === 'live') { chips = cryptoOf(s).slice(0, maxChips()); drawChips(); }
      };
      setMode('daily');
      try {
        strategies = (await api('/strategies')).strategies || [];
        fillStrategies();
      } catch { f.strategy_id.innerHTML = '<option value="">Stratejiler okunamadı</option>'; }

      f.onsubmit = async (e) => {
        e.preventDefault();
        if (bsym.value.trim()) { if (addChip(bsym.value)) bsym.value = ''; else return; }
        const budget = Number(f.budget_usdt.value), max = Number(f.max_order_usdt.value) || budget;
        const opt = (el) => (el.value.trim() === '' ? null : Number(el.value));
        if (mode !== 'ai' && !f.strategy_id.value) { toast('Bir strateji seç'); return; }
        if (mode !== 'daily' && !chips.length) { toast('En az bir coin ekle'); return; }
        if (mode === 'ai' && f.prompt.value.trim().length < 20) { toast('Stratejini en az birkaç cümleyle yaz'); return; }
        if (!(budget >= limits.min_budget)) { toast(`Bütçe en az ${limits.min_budget} USDT olmalı`); return; }
        if (net === 'live' && mode !== 'daily' && opt(f.stop_loss_pct) === null) { toast('Gerçek hesapta canlı ve Grok botları için zarar durdur yüzdesi gerekli.'); f.stop_loss_pct.focus(); return; }
        const iv = IV[f.interval.value] || f.interval.value;
        const what = mode === 'daily' ? 'Her gece 03:50\'de stratejin çalışıp emir verecek.'
          : mode === 'live' ? `Stratejin her mum kapanınca (${iv}) çalışacak, hedef değişince emir verecek (her emirde Binance komisyonu ödenir).`
            : `Grok her mum kapanınca (${iv}) senin stratejine göre karar verecek, hedef değişince emir verilecek. Yapay zekânın kararları yanlış olabilir.`;
        if (!confirm(`${net === 'live' ? 'GERÇEK HESAPTA ' : 'Deneme ağında '}${num(budget, 0)} USDT bütçeli bir bot başlayacak. ${what} Onaylıyor musun?`)) return;
        const body = { network: net, mode, budget_usdt: budget, max_order_usdt: max, stop_loss_pct: mode === 'daily' ? null : opt(f.stop_loss_pct), confirm_live: !!f.confirm_live?.checked };
        if (mode !== 'ai') body.strategy_id = Number(f.strategy_id.value);
        if (mode !== 'daily') Object.assign(body, { interval: f.interval.value, symbols: chips, max_trades_day: opt(f.max_trades_day) });
        if (mode === 'ai') Object.assign(body, { prompt: f.prompt.value, news: f.news.checked, name: f.bot_name.value.trim() });
        const btn = f.querySelector('button[type=submit]');
        btn.disabled = true;
        await acts(async () => {
          try {
            await api('/exchange/bots', { method: 'POST', body: JSON.stringify(body) });
            toast(mode === 'daily' ? 'Bot başladı: ilk çalışma bu gece 03:50\'de'
              : `Bot başladı: ilk sinyal bir sonraki mum kapanınca${engine?.alive ? '' : ' (canlı motor şu an çalışmıyor)'}`);
            await render();
          } catch (err) { toast(err.message); btn.disabled = false; }
        });
      };
    }

    function ordersTable(orders, bots) {
      if (!orders.length) return '<div class="empty">Henüz emir yok.</div>';
      const botName = (id) => (id ? (bots.find((b) => String(b.id) === String(id))?.name || `bot ${id}`) : 'elle');
      return `<div class="tbl-wrap scroll" style="max-height:380px"><table class="tbl flat"><tr><th>Zaman</th><th>Parite</th><th>Yön</th><th>Miktar</th><th>Tutar</th><th>Ort. fiyat</th><th>Durum</th><th>Kaynak</th><th>Not</th></tr>
        ${orders.map((x) => `<tr><td>${fdate(x.created_at, true)}</td><td><b>${esc(x.symbol)}</b></td><td><span class="pill ${x.side === 'buy' ? 'pos' : 'neg'}">${x.side === 'buy' ? 'AL' : 'SAT'}</span></td>
          <td class="num">${x.qty !== null ? qtyTxt(x.qty) : ''}</td><td class="num">${x.quote_usdt !== null ? usd(x.quote_usdt) : ''}</td><td class="num">${x.price ? num(Number(x.price), Number(x.price) >= 1 ? 2 : 6) : ''}</td>
          <td class="${x.status === 'rejected' ? 'down' : ''} small">${({ rejected: 'olmadı', FILLED: 'gerçekleşti', PARTIALLY_FILLED: 'kısmen', EXPIRED: 'süresi doldu', CANCELED: 'iptal' })[x.status] || esc(String(x.status).toLowerCase())}</td><td class="small">${esc(botName(x.bot_id))}</td>
          <td class="muted small wrap">${esc(x.note || '')}</td></tr>`).join('')}</table></div>`;
    }

    render();
  };
})();
