// FinSent: the visitor's own Binance account (#/binance). Connect it with an API key (kept encrypted on the server,
// never shown again), see the balances, place market orders by hand, and let saved Strategy Lab strategies trade it
// (bots: the strategies run on the always-on host in a sandbox once a day, the server places the orders).
'use strict';

(function () {
  const NET_KEY = 'finsent.binance.network';
  const NETS = { testnet: 'Deneme ağı (testnet)', live: 'Gerçek hesap' };
  const usd = (v, d = 2) => (v === null || v === undefined || Number.isNaN(Number(v)) ? '–' : `${num(Number(v), d)} USDT`);
  const qtyTxt = (v) => num(Number(v), Number(v) >= 100 ? 2 : Number(v) >= 1 ? 4 : 8);
  let cryptoList = null;

  window.pageBinance = async function pageBinance(v) {
    let net = 'testnet';
    try { net = localStorage.getItem(NET_KEY) === 'live' ? 'live' : 'testnet'; } catch { /* private mode */ }
    v.innerHTML = `
      <div class="page-head"><div><h1>Binance hesabım</h1>
        <div class="sub">Kendi Binance hesabını bağla; elle işlem yap ya da kayıtlı stratejilerin senin yerine işlem yapsın</div></div>
        <div class="seg" id="bn-net">${Object.entries(NETS).map(([k, t]) => `<button data-v="${k}" class="${k === net ? 'on' : ''}">${t}</button>`).join('')}</div></div>
      <div id="bn-body"><div class="card"><div class="skeleton" style="height:120px"></div></div></div>`;
    $$('#bn-net button').forEach((b) => (b.onclick = () => {
      net = b.dataset.v;
      try { localStorage.setItem(NET_KEY, net); } catch { /* ignore */ }
      $$('#bn-net button').forEach((x) => x.classList.toggle('on', x === b));
      render();
    }));
    if (!cryptoList) api('/symbols?market=crypto').then((l) => { cryptoList = Array.isArray(l) ? l : []; }).catch(() => { cryptoList = []; });

    async function render() {
      const body = $('#bn-body');
      let o;
      try { o = await api('/exchange'); } catch (e) { body.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
      if (!o.vault) {
        body.innerHTML = `<div class="card"><h2>Binance bağlantısı henüz açık değil</h2>
          <p class="muted">Anahtarlar sunucuda şifreli tutulur; bunun için uygulamanın sahibinin sunucuya bir şifreleme anahtarı
          (<code>FINSENT_VAULT_KEY</code>) eklemesi gerekiyor. Eklendiğinde bu sayfa açılır.</p></div>`;
        return;
      }
      const key = o.keys.find((k) => k.network === net);
      const bots = o.bots.filter((b) => b.network === net);
      const orders = o.orders.filter((x) => x.network === net);
      body.innerHTML = `
        ${net === 'live' ? '<div class="note bn-warn">Gerçek hesap: buradaki emirler gerçek parayla Binance\'te gerçekleşir. Önce deneme ağında dene. Yazılanlar yatırım tavsiyesi değildir.</div>' : ''}
        ${key ? connected(key) : connectForm(net)}
        ${key ? `<div class="grid g-hero" style="margin-top:16px">
          <div class="card col" id="bn-bal"><div class="card-head"><h2>Bakiyeler</h2><button class="btn sm" id="bn-refresh">Yenile</button></div><div class="skeleton" style="height:120px"></div></div>
          <div class="card">${orderForm(net)}</div></div>
          <div class="card" style="margin-top:16px">${botsCard(bots, o.limits, net)}</div>
          <div class="card" style="margin-top:16px"><div class="card-head"><h2>Son emirler</h2><span class="hint">${NETS[net]}</span></div>${ordersTable(orders, bots)}</div>` : ''}`;
      if (!key) { wireConnect(); return; }
      $('#bn-forget').onclick = async () => {
        if (!confirm(`${NETS[net]} için kayıtlı anahtar silinsin mi? Bu hesaptaki botlar durur (coinlerin Binance'te kalır).`)) return;
        try { await api(`/exchange/keys/${net}/delete`, { method: 'POST' }); toast('Anahtar silindi'); } catch (e) { toast(e.message); }
        render();
      };
      $('#bn-refresh').onclick = balances;
      balances();
      wireOrder();
      wireBots(bots);
    }

    function connected(k) {
      const p = k.permissions || {};
      const ip = net === 'live' ? (p.ipRestrict ? '<span class="up">IP kısıtı var</span>' : '<span class="down">IP kısıtı yok: Binance\'te anahtarı sunucunun IP adresleriyle sınırlaman önerilir</span>') : '';
      return `<div class="card bn-conn"><div><b>Bağlı</b> · anahtar <span class="num">${esc(k.hint)}</span> · ${NETS[net]}
          ${ip ? ` · ${ip}` : ''}<div class="muted small">Eklendi ${fdate(k.created_at, true)}${k.checked_at ? ` · son kontrol ${fdate(k.checked_at, true)}` : ''}.
          Anahtarın sunucuda şifreli duruyor ve bu sayfaya geri gönderilmiyor. Para çekme izni olan anahtar kabul edilmez.</div></div>
        <button class="btn sm" id="bn-forget">Bağlantıyı kaldır</button></div>`;
    }

    function connectForm(n) {
      const steps = n === 'testnet'
        ? `<ol class="bn-steps"><li><a href="https://testnet.binance.vision/" target="_blank" rel="noopener">testnet.binance.vision</a> adresine GitHub hesabınla gir.</li>
            <li><b>Generate HMAC_SHA256 Key</b> ile bir anahtar oluştur.</li><li><b>API Key</b> ve <b>Secret Key</b> değerlerini aşağıya yapıştır.</li></ol>
           <p class="muted small">Deneme ağında para gerçek değildir: botlarını ve emirlerini önce burada dene.</p>`
        : `<ol class="bn-steps"><li>Binance'te <b>Profil → API Yönetimi → API Oluştur</b> (sistem tarafından oluşturulan anahtar).</li>
            <li>İzinlerden yalnızca <b>Okumayı Etkinleştir</b> ve <b>Spot ve Marjin İşlemini Etkinleştir</b> açık kalsın.</li>
            <li><b>Para çekmeyi asla açma.</b> Açıksa anahtar reddedilir; hesaplar arası aktarım izni de reddedilir.</li>
            <li>Önerilen: anahtarı IP adresiyle sınırla (sunucunun çıkış IP adreslerini uygulamanın sahibinden iste).</li></ol>`;
      return `<div class="card"><h2>${NETS[n]} bağla</h2>${steps}
        <form id="bn-connect" class="bn-form" autocomplete="off">
          <input class="field" name="api_key" placeholder="API Key" autocomplete="off" spellcheck="false" autocapitalize="none">
          <input class="field" name="api_secret" type="password" placeholder="Secret Key" autocomplete="new-password" spellcheck="false" autocapitalize="none">
          <button class="btn primary" type="submit">Bağla</button></form>
        <p class="muted small">Anahtar Binance'e sorularak denenir, sonra sunucuda AES-256 ile şifrelenmiş olarak saklanır ve bir daha gösterilmez.
          İstediğin an buradan ya da Binance'ten silebilirsin.</p></div>`;
    }

    function wireConnect() {
      const f = $('#bn-connect');
      f.onsubmit = async (e) => {
        e.preventDefault();
        const btn = f.querySelector('button');
        btn.disabled = true; btn.textContent = 'Binance\'e soruluyor…';
        try {
          const r = await api('/exchange/keys', { method: 'POST', body: JSON.stringify({ network: net, api_key: f.api_key.value.trim(), api_secret: f.api_secret.value.trim() }) });
          f.reset();
          toast(r.ip_restricted === false ? 'Bağlandı. Öneri: anahtarı Binance\'te IP ile sınırla.' : 'Bağlandı');
          render();
        } catch (err) { toast(err.message); btn.disabled = false; btn.textContent = 'Bağla'; }
      };
    }

    async function balances() {
      const box = $('#bn-bal');
      if (!box) return;
      try {
        const a = await api(`/exchange/account?network=${net}`);
        box.innerHTML = `<div class="card-head"><h2>Bakiyeler</h2><div class="toolbar" style="margin:0"><span class="hint">toplam ≈ ${usd(a.total_usdt)}</span>
            <button class="btn sm" id="bn-refresh">Yenile</button></div></div>
          ${a.balances.length ? `<div class="tbl-wrap scroll" style="max-height:340px"><table class="tbl"><tr><th>Varlık</th><th>Serbest</th><th>Emirde</th><th>Değer</th></tr>
            ${a.balances.map((b) => `<tr><td><b>${esc(b.asset)}</b></td><td class="num">${qtyTxt(b.free)}</td><td class="num">${b.locked ? qtyTxt(b.locked) : ''}</td>
              <td class="num">${b.usdt !== null ? usd(b.usdt) : '<span class="muted">–</span>'}</td></tr>`).join('')}</table></div>`
            : '<div class="empty">Hesapta bakiye yok.</div>'}
          ${a.can_trade ? '' : '<p class="down small">Binance bu hesapta işlem izni vermiyor.</p>'}`;
        $('#bn-refresh').onclick = balances;
      } catch (e) {
        box.innerHTML = `<div class="card-head"><h2>Bakiyeler</h2><button class="btn sm" id="bn-refresh">Yenile</button></div><div class="down small">${esc(e.message)}</div>`;
        $('#bn-refresh').onclick = balances;
      }
    }

    function orderForm(n) {
      return `<div class="card-head"><h2>Elle emir</h2><span class="hint">piyasa emri · ${NETS[n]}</span></div>
        <div class="pp-form">
          <div class="sym-input pick" style="min-height:38px;display:block"><input id="bn-sym" class="field" placeholder="Parite (BTCUSDT, ETHUSDT…)" autocomplete="off" spellcheck="false" autocapitalize="characters"><div class="search-results" id="bn-res"></div></div>
          <div class="seg" id="bn-side"><button data-v="buy" class="on">Al</button><button data-v="sell">Sat</button></div>
          <input type="number" class="field" id="bn-amt" placeholder="Tutar (USDT)" min="0" step="0.01">
          <label class="small muted" id="bn-all-l" hidden><input type="checkbox" id="bn-all"> Serbest bakiyenin hepsini sat</label>
          <button class="btn primary" id="bn-go">Emri gönder</button>
        </div>
        <p class="muted small" style="margin:10px 0 0">Emir Binance'e o anki piyasa fiyatından gider. Binance'in en küçük işlem tutarı çoğu paritede 5 USDT'dir; komisyonu Binance alır.</p>`;
    }

    function wireOrder() {
      let side = 'buy';
      const sym = $('#bn-sym');
      if (window.symbolPicker) window.symbolPicker(sym, $('#bn-res'), () => (cryptoList || []).filter((s) => /USDT$/.test(s.symbol)), null, 8);
      $$('#bn-side button').forEach((b) => (b.onclick = () => {
        side = b.dataset.v;
        $$('#bn-side button').forEach((x) => x.classList.toggle('on', x === b));
        $('#bn-all-l').hidden = side !== 'sell';
        if (side !== 'sell') $('#bn-all').checked = false;
        $('#bn-amt').disabled = $('#bn-all').checked;
      }));
      $('#bn-all').onchange = () => { $('#bn-amt').disabled = $('#bn-all').checked; };
      $('#bn-go').onclick = async () => {
        const symbol = sym.value.trim().toUpperCase(), all = side === 'sell' && $('#bn-all').checked, amt = Number($('#bn-amt').value);
        if (!/^[A-Z0-9]{2,15}USDT$/.test(symbol)) { toast('Bir USDT paritesi yaz (ör. BTCUSDT)'); return; }
        if (!all && !(amt > 0)) { toast('USDT olarak bir tutar gir'); return; }
        const what = all ? `${symbol}: serbest bakiyenin hepsi satılacak` : `${symbol}: ${num(amt, 2)} USDT'lik ${side === 'buy' ? 'alım' : 'satış'}`;
        if (!confirm(`${net === 'live' ? 'GERÇEK HESAPTA ' : 'Deneme ağında '}piyasa emri verilecek.\n\n${what}\n\nOnaylıyor musun?`)) return;
        const btn = $('#bn-go');
        btn.disabled = true;
        try {
          const r = await api('/exchange/order', { method: 'POST', body: JSON.stringify({ network: net, symbol, side, quote_usdt: all ? null : amt, all }) });
          toast(`${r.side === 'buy' ? 'Alındı' : 'Satıldı'}: ${qtyTxt(r.qty)} ${symbol.replace(/USDT$/, '')} · ${usd(r.quote)}`);
          $('#bn-amt').value = '';
          render();
        } catch (e) { toast(e.message); btn.disabled = false; }
      };
    }

    function botsCard(bots, limits, n) {
      const status = { active: ['çalışıyor', 'pos'], paused: ['duraklatıldı', 'acc'] };
      return `<div class="card-head"><h2>Strateji botları</h2><span class="hint">en çok ${limits.bots} bot · bot başına en çok ${limits.symbols} parite</span></div>
        <p class="muted small" style="margin-top:0">Bir bot, Strateji Laboratuvarı'nda kaydettiğin bir kripto stratejisini her gün Türkiye saatiyle 03:50'de, kapanan günlük muma göre çalıştırır
          ve kendi bütçesini stratejinin istediği dağılıma getirir: önce satar, sonra kalan parayla alır. Yalnızca kendi aldığı coinleri satar; senin önceden tuttuklarına dokunmaz.
          Strateji kodu sunucuda ağ ve dosya erişimi olmayan kapalı bir ortamda çalışır.</p>
        ${bots.length ? `<div class="bn-bots">${bots.map((b) => {
          const st = status[b.status] || [b.status, ''];
          const t = b.last_signal?.targets || {};
          const pos = b.positions.map((p) => `${esc(p.symbol.replace(/USDT$/, ''))} ${qtyTxt(p.qty)}`).join(' · ');
          return `<div class="bn-bot" data-id="${b.id}"><div class="bn-bot-h"><b>${esc(b.name)}</b> <span class="pill ${st[1]}">${st[0]}</span>
              <span class="muted small">${b.symbols.map(esc).join(', ')}</span></div>
            <div class="small">Bütçe ${usd(b.budget_usdt)} · botun nakdi ${usd(b.cash_usdt)} · tek emir en çok ${usd(b.max_order_usdt, 0)}</div>
            <div class="small">${pos ? `Elindeki: ${pos}` : '<span class="muted">Henüz coin almadı.</span>'}</div>
            ${b.last_signal ? `<div class="small muted">Son sinyal ${esc(b.last_signal.as_of)}: ${Object.keys(t).length ? Object.entries(t).map(([s, w]) => `${esc(s.replace(/USDT$/, ''))} %${num(w * 100, 0)}`).join(', ') : 'hepsi nakit'}</div>` : ''}
            ${b.last_status ? `<div class="small muted">${esc(b.last_status)}</div>` : '<div class="small muted">İlk çalışma bu gece 03:50\'de.</div>'}
            <div class="toolbar" style="margin:6px 0 0;gap:6px">${b.status === 'active' ? '<button class="btn sm" data-act="pause">Duraklat</button>' : '<button class="btn sm" data-act="resume">Sürdür</button>'}
              <button class="btn sm" data-act="sell">Hepsini sat ve duraklat</button><button class="btn sm" data-act="delete">Sil</button></div></div>`;
        }).join('')}</div>` : '<div class="empty" style="padding:14px">Henüz bot yok.</div>'}
        <details class="bn-new" ${bots.length ? '' : 'open'}><summary>Yeni bot</summary>
          <form id="bn-bot-form" class="bn-form" style="margin-top:10px">
            <select class="field" name="strategy_id"><option value="">Strateji yükleniyor…</option></select>
            <input class="field" name="budget_usdt" type="number" min="${limits.min_budget}" step="1" placeholder="Bütçe (USDT)">
            <input class="field" name="max_order_usdt" type="number" min="5" step="1" placeholder="Tek emirde en çok (USDT)">
            ${n === 'live' ? '<label class="small"><input type="checkbox" name="confirm_live"> Gerçek parayla işlem yapacağını ve kararların sana ait olduğunu biliyorum</label>' : ''}
            <button class="btn primary" type="submit">Botu başlat</button></form>
          <p class="muted small">Yalnızca kripto (USDT paritesi) işleyen ve günlük mumla çalışan stratejiler listelenir. Strateji yoksa
            <a href="#/strateji">Strateji Laboratuvarı</a>'nda piyasayı kripto seçip bir strateji kaydet.</p></details>`;
    }

    async function wireBots(bots) {
      $$('.bn-bot [data-act]').forEach((b) => (b.onclick = async () => {
        const id = b.closest('.bn-bot').dataset.id, act = b.dataset.act;
        const bot = bots.find((x) => String(x.id) === id);
        let body = {};
        if (act === 'sell' && !confirm(`${net === 'live' ? 'GERÇEK HESAPTA ' : ''}"${bot.name}" botunun aldığı bütün coinler piyasa fiyatından satılacak ve bot duraklayacak. Onaylıyor musun?`)) return;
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
        render();
      }));
      const f = $('#bn-bot-form');
      if (!f) return;
      try {
        const list = (await api('/strategies')).strategies || [];
        const ok = list.filter((s) => (s.config?.symbols || []).some((x) => /^[A-Z0-9]{2,15}USDT$/.test(String(x))) && (s.config?.timeframe || '1d') === '1d');
        f.strategy_id.innerHTML = ok.length ? `<option value="">Strateji seç</option>${ok.map((s) => `<option value="${s.id}">${esc(s.name)} · ${esc((s.config.symbols || []).slice(0, 4).join(', '))}${(s.config.symbols || []).length > 4 ? '…' : ''}</option>`).join('')}`
          : '<option value="">Kayıtlı kripto stratejin yok</option>';
      } catch { f.strategy_id.innerHTML = '<option value="">Stratejiler okunamadı</option>'; }
      f.onsubmit = async (e) => {
        e.preventDefault();
        const budget = Number(f.budget_usdt.value), max = Number(f.max_order_usdt.value) || budget;
        if (!f.strategy_id.value) { toast('Bir strateji seç'); return; }
        if (!confirm(`${net === 'live' ? 'GERÇEK HESAPTA ' : 'Deneme ağında '}${num(budget, 0)} USDT bütçeli bir bot başlayacak. Her gece 03:50'de stratejin çalışıp emir verecek. Onaylıyor musun?`)) return;
        try {
          await api('/exchange/bots', { method: 'POST', body: JSON.stringify({ network: net, strategy_id: Number(f.strategy_id.value), budget_usdt: budget,
            max_order_usdt: max, confirm_live: !!f.confirm_live?.checked }) });
          toast('Bot başladı: ilk çalışma bu gece 03:50\'de');
          render();
        } catch (err) { toast(err.message); }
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
