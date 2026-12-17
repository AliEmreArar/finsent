// FinSent: investment funds. What each fund holds (KAP's monthly portfolio reports), how it did
// (the public TEFAS returns table), how concentrated and how liquid it is. The pipeline computes
// everything (pipeline/finsent/funds.py); this file only shows it. Shares and returns arrive in percent.
'use strict';

(function () {
  const BASKET_KEY = 'finsent.funds.basket.v1';
  const none = (v) => v === null || v === undefined || v === '' || isNaN(v);
  const share = (v, d = 1) => (none(v) ? '–' : `%${num(v, d)}`);
  const ret = (v, d = 1) => (none(v) ? '<span class="muted">–</span>' : `<span class="num ${dirCls(Number(v))}">${pct(Number(v) / 100, d)}</span>`);
  const days = (v) => (none(v) ? '–' : `${num(v, Number(v) >= 10 ? 0 : 1)} gün`);
  const typeName = (u) => String(u || '').replace(/\s*Şemsiye Fonu$/i, '');
  const short = (s, n = 46) => { const t = String(s || ''); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };
  // "AK PORTFÖY YÖNETİMİ A.Ş.", "Ata Portföy Yönetimi A.Ş.", "ROTA PORTFÖY" and "... PYŞ" all read "<ad> Portföy"
  const firm = (s) => String(s || '').replace(/\s*(?:PORTF[ÖO]Y.*|PY[ŞS])$/i, ' Portföy').trim();
  const fundLink = (code) => `<a href="#/fonlar/${esc(code)}" class="sym">${esc(code)}</a>`;
  const firmLink = (key, name) => (key ? `<a href="#/fonlar/sirket/${esc(key)}">${esc(firm(name))}</a>` : esc(firm(name)));
  const period = (p, kind) => {
    if (!p) return '';
    const [y, m] = String(p).split('-');
    const name = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'][Number(m) - 1] || m;
    return `${name} ${y}${kind === 'week' ? ' (haftalık rapor)' : ''}`;
  };
  // Why a fund has no portfolio for the newest month (funds.report_status), in words. "Could not be read" is
  // only one of the reasons: most funds without a portfolio were never downloaded, and some filed nothing.
  const noReport = (status, newest) => {
    const per = period(newest) || 'son dönem';
    return ({
      unread: `${per} raporu KAP'ta, ama okunamadı (tanınmayan düzen ya da taranmış PDF)`,
      exempt: `${per} için rapor yerine muafiyet bildirimi var (yalnızca nitelikli yatırımcıya satılan fonlar portföy raporu yayımlamak zorunda değil)`,
      no_file: `${per} bildiriminde dosya eki yok`,
      pending: `${per} raporu KAP'ta, henüz indirilmedi`,
      skipped: `${per} raporu indirilmiyor (hisse tutmayan fon türü)`,
      not_filed: `KAP'ta ${per} portföy raporu yok`,
    })[status] || 'portföy raporu yok';
  };
  // Risk words used on every fund page: one place so the pages agree.
  const HELP = {
    liq: 'Pozisyonun, hissenin son 60 işlem günündeki tipik günlük işlem hacmine oranı. 1 gün: fon bu hissede bir günlük hacim kadar pozisyon tutuyor.',
    custody: 'Fonun elindeki lotun, hissenin saklamadaki toplam lotuna oranı.',
    dense: 'Takasının büyük kısmı yatırım fonlarında olan hisse. Bu hisseler Eylül–Ekim 2026 düşüşünde en çok kaybeden gruptu (Takas sayfasındaki çalışma).',
  };
  const flag = (h, limit) => (!none(h.funds_line_pct) && Number(h.funds_line_pct) > limit
    ? ` <span class="pill acc" title="${esc(HELP.dense)}">fon yoğun</span>` : '');
  const ask = (q) => `<button type="button" class="btn sm" data-ask="${esc(q)}">${esc(q)}</button>`;
  const wireAsk = (root) => root.querySelectorAll('[data-ask]').forEach((b) => { b.onclick = () => (window.askAgent ? window.askAgent(b.dataset.ask) : toast('Asistan paneli yüklenemedi')); });
  const empty = (t) => `<div class="empty">${esc(t)}</div>`;

  function readBasket() {
    try { const b = JSON.parse(localStorage.getItem(BASKET_KEY) || '[]'); return Array.isArray(b) ? b.filter((x) => x && /^[A-Z0-9]{3}$/.test(x.code)).slice(0, 12) : []; } catch { return []; }
  }
  function writeBasket(items) {
    try { localStorage.setItem(BASKET_KEY, JSON.stringify(items.slice(0, 12))); } catch { /* private mode */ }
    window.__fundBasket = items;
  }
  window.__fundBasket = readBasket();

  // ------------------------------------------------------------------ page: funds overview / one fund / one company
  window.pageFunds = async function pageFunds(v, arg) {
    if (arg === 'sirket') return pageFirm(v, decodeURIComponent(location.hash.split('/')[3] || ''));
    if (arg) return pageFund(v, decodeURIComponent(arg).toUpperCase());
    v.innerHTML = `<div class="page-head"><div><h1>Fonlar</h1><div class="sub">Fonlar hangi hisseleri tutuyor, nasıl gidiyor, ne kadar yoğun ve ne kadar likit</div></div></div><div id="fd">${skel(420)}</div>`;
    let d;
    try { d = await api('/funds'); } catch (e) { $('#fd').innerHTML = empty(e.message); return; }
    if (!d.ready) { $('#fd').innerHTML = empty('Fon verisi henüz yüklenmedi. Akşamki veri akışı çalışınca dolacak.'); return; }
    const t = d.totals, per = d.periods[0];
    const pos = (rows, key) => (rows.length ? `<div class="tbl-wrap"><table class="tbl"><tr><th>Fon</th><th>Hisse</th><th title="Fonun toplam değerindeki payı">Fondaki ağırlık</th><th>Tutar</th>
        <th title="${esc(HELP.custody)}">Takastaki payı</th><th title="${esc(HELP.liq)}">Hacim karşılığı</th></tr>
        ${rows.map((x) => `<tr><td class="wrap sm">${fundLink(x.code)} <span class="muted small">${esc(short(firm(x.founder), 22))}</span></td><td>${symLink(x.symbol)}</td><td class="num">${share(x.pct_total)}</td>
          <td class="num">${money(Number(x.value))}</td><td class="num"${key === 'custody_pct' ? ' style="color:var(--text)"' : ''}>${share(x.custody_pct, 2)}</td>
          <td class="num"${key === 'days_adv' ? ' style="color:var(--text)"' : ''}>${days(x.days_adv)}</td></tr>`).join('')}</table></div>` : empty('Veri yok'));
    const flows = (rows) => (rows.length ? `<div class="rows">${rows.map((x) => `<a class="row" href="#/fonlar/${esc(x.code)}"><span class="sym">${esc(x.code)}</span>
        <span class="name">${esc(short(x.name, 40))}</span><span class="num small muted" title="Fon büyüklüğü">${money(Number(x.nav))}</span>
        <span class="num ${dirCls(Number(x.net))}" style="width:104px;text-align:right">${money(Number(x.net))}</span></a>`).join('')}</div>` : empty('Veri yok'));
    const ch = d.changes;
    const chRows = (rows) => `<div class="rows">${rows.map((x) => `<a class="row" href="#/hisse/${esc(x.symbol)}"><span class="sym">${esc(x.symbol)}</span>
        <span class="name muted small">${num(x.adding, 0)} fon artırdı · ${num(x.cutting, 0)} azalttı</span>
        <span class="num small muted" title="Lot değişimi">${none(x.change_pct) ? 'yeni' : pct(x.change_pct / 100, 0)}</span>
        <span class="num ${dirCls(x.change_value)}" style="width:104px;text-align:right">${money(x.change_value)}</span></a>`).join('')}</div>`;
    $('#fd').innerHTML = `
      <div class="stats reveal" style="grid-template-columns:repeat(4,minmax(0,1fr))">
        <div class="stat"><div class="l">Portföyü okunan fon</div><div class="v num">${num(t.reported, 0)} <span class="muted small">/ ${num(t.funds, 0)}</span></div>
          <div class="d">${per ? `en güncel rapor: ${period(per.period)}` : 'rapor bekleniyor'}</div></div>
        <div class="stat"><div class="l">Bu fonların büyüklüğü</div><div class="v num">${money(Number(t.nav))}</div><div class="d">toplam değer, rapor tarihinde</div></div>
        <div class="stat"><div class="l">BIST hisselerindeki tutar</div><div class="v num">${money(Number(t.equity))}</div><div class="d">raporlardaki hisse pozisyonları</div></div>
        <div class="stat"><div class="l">Getiri tablosu</div><div class="v num">${fdate(t.returns_as_of)}</div><div class="d">TEFAS · ${num(t.funds, 0)} fon</div></div>
      </div>
      <div class="grid g-hero" style="margin-top:16px">
        <div class="card reveal follow low"><div class="card-head"><h2>Fonların en çok tuttuğu hisseler</h2><span class="hint">portföyü okunan fonların toplamı</span></div>
          <div class="tbl-wrap fill-scroll"><table class="tbl"><tr><th>Hisse</th><th class="m-hide">Şirket</th><th>Fon</th><th>Tutar</th><th title="Raporlayan fonların toplam lotunun, saklamadaki lota oranı">Takastaki pay</th>
            <th title="Takasta yatırım fonları satırının payı (tüm yatırım fonları)">Yatırım fonları</th></tr>
            ${d.stocks.map((x) => `<tr><td><a href="#/hisse/${esc(x.symbol)}" class="sym">${esc(x.symbol)}</a></td><td class="muted small m-hide">${esc(short(cleanTitle(x.title || ''), 30))}</td>
              <td class="num">${num(x.funds, 0)}</td><td class="num">${money(Number(x.value))}</td><td class="num">${share(x.custody_pct, 2)}</td>
              <td class="num">${share(x.funds_line_pct)}${flag(x, d.dense_pct)}</td></tr>`).join('')}</table></div></div>
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Fon türleri</h2><span class="hint">getirilerin ortancası</span></div>
          <div class="tbl-wrap"><table class="tbl"><tr><th>Tür</th><th>Fon</th><th title="Portföyü okunan fon">Okunan</th><th>1 ay</th><th>3 ay</th><th>1 yıl</th></tr>
            ${d.types.map((x) => `<tr><td>${esc(typeName(x.umbrella))}</td><td class="num">${num(x.n, 0)}</td><td class="num muted">${num(x.reported, 0)}</td>
              <td>${ret(x.r1m)}</td><td>${ret(x.r3m)}</td><td>${ret(x.r1y, 0)}</td></tr>`).join('')}</table></div>
          <p class="note" style="margin:10px 0 0">Paylarını yalnızca nitelikli yatırımcıya satan fonlar portföy dağılım raporu hazırlamak zorunda değil (bu fonların KAP bildirimlerinde dayanak olarak II-14.2 sayılı Tebliğ'in 19/2 maddesi gösteriliyor). Serbest fonların çoğunun bu yüzden yalnızca getirisi görünür.</p></div>
      </div>
      ${ch && (ch.added.length || ch.cut.length) ? `<div class="grid g-2" style="margin-top:16px">
        <div class="card reveal"><div class="card-head"><h2>Fonların artırdığı hisseler</h2><span class="hint">son iki rapor arası · ${num(ch.funds, 0)} fon · bugünkü rapor fiyatıyla</span></div>${ch.added.length ? chRows(ch.added) : empty('Yok')}</div>
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Fonların azalttığı hisseler</h2><span class="hint">son iki rapor arası</span></div>${ch.cut.length ? chRows(ch.cut) : empty('Yok')}
          <p class="note" style="margin:10px 0 0">Lot değişimi, aradaki bedelsiz sermaye artırımı ve bölünmelere göre düzeltilmiştir: lot sayısı kendiliğinden katlanan bir hisse alım sayılmaz.</p></div></div>` : ''}
      <div class="grid g-2" style="margin-top:16px">
        <div class="card reveal"><div class="card-head"><h2>Tek fonun takasta en büyük paya sahip olduğu pozisyonlar</h2><span class="hint">saklamadaki lotların yüzdesi</span></div>${pos(d.crowded, 'custody_pct')}</div>
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Hacmine göre en büyük pozisyonlar</h2><span class="hint">fondaki ağırlığı %2 ve üzeri</span></div>${pos(d.illiquid, 'days_adv')}
          <p class="note" style="margin:10px 0 0">${esc(HELP.liq)} Büyük ve az işlem gören bir pozisyon, fon satmak zorunda kalırsa fiyatı kendi aşağı çeker.</p></div>
      </div>
      <div class="grid g-2" style="margin-top:16px">
        <div class="card reveal"><div class="card-head"><h2>En çok para giren fonlar</h2><span class="hint">rapor dönemi · katılma payı ihracı − iadesi</span></div>${flows(d.inflows.filter((x) => Number(x.net) > 0))}</div>
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>En çok para çıkan fonlar</h2><span class="hint">rapor dönemi</span></div>${flows(d.outflows.filter((x) => Number(x.net) < 0))}</div>
      </div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Fon sepeti analizi</h2><span class="hint">seçtiğin fonların içine bakar: ortak hisseler, yoğunlaşma, likidite</span></div><div id="fd-basket"></div></div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head" style="flex-wrap:wrap"><h2>Fon listesi</h2><span class="hint" id="fd-count"></span></div>
        <div class="toolbar" style="margin-bottom:12px"><input class="field" id="fd-q" type="search" placeholder="Fon kodu, adı ya da portföy şirketi" style="flex:1;min-width:220px" autocomplete="off">
          <select class="field" id="fd-type"><option value="">Tüm türler</option>${d.types.map((x) => `<option value="${esc(x.umbrella)}">${esc(typeName(x.umbrella))} (${num(x.n, 0)})</option>`).join('')}</select>
          <label class="muted small" style="display:flex;gap:6px;align-items:center"><input type="checkbox" id="fd-held" checked> yalnızca portföyü okunanlar</label></div>
        <div id="fd-list">${skel(240)}</div></div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Portföy yönetim şirketleri</h2><span class="hint">portföyü okunan fonlarına göre</span></div>
        <div class="tbl-wrap scroll"><table class="tbl"><tr><th>Şirket</th><th>Fon</th><th>Büyüklük</th><th>BIST hisselerinde</th><th title="Rapor döneminde katılma payı ihracı − iadesi. '–': şirket raporlarında bu satırları doldurmuyor.">Net para girişi</th></tr>
          ${d.managers.map((x) => `<tr><td class="wrap">${firmLink(x.founder_key, x.founder)}</td><td class="num">${num(x.funds, 0)}</td><td class="num">${money(Number(x.nav))}</td>
            <td class="num">${money(Number(x.equity))}</td>${none(x.net_flow) ? '<td class="num muted" title="Şirket raporlarında para girişi ve çıkışı satırlarını doldurmuyor">–</td>'
              : `<td class="num ${dirCls(Number(x.net_flow))}">${money(Number(x.net_flow))}</td>`}</tr>`).join('')}</table></div>
        <p class="note" style="margin:10px 2px 0">Net para girişi "–" olan şirketler, raporlarındaki para girişi ve çıkışı satırlarını sıfır bırakıyor; bu "para girmedi" demek değil, bilgi yok demek.</p></div>
      <div class="toolbar" style="margin:16px 2px 0">${ask('Fonların en çok tuttuğu hisseler hangileri, hangilerinde yoğunlaşma riski var?')}${ask('Son bir ayda en çok para çıkan fonlar hangileri, ellerinde ne var?')}</div>
      <p class="note" style="margin:10px 2px 0">${esc(d.note)}</p>`;
    wireAsk($('#fd'));
    renderBasket();
    let timer = null;
    const reload = () => { clearTimeout(timer); timer = setTimeout(loadList, 220); };
    $('#fd-q').oninput = reload; $('#fd-type').onchange = loadList; $('#fd-held').onchange = loadList;
    loadList();
  };

  // ------------------------------------------------------------------ the fund table (server-side search and sort)
  let listSort = { key: 'nav', dir: 'desc' };
  const COLS = [['code', 'Kod'], ['name', 'Fon'], [null, 'Tür'], ['nav', 'Büyüklük'], ['r1m', '1 ay'], ['r3m', '3 ay'], ['r1y', '1 yıl'], ['equity', 'Hisse payı'],
    ['stocks', 'Hisse'], ['top5', 'İlk 5'], ['liq', 'Hacim karşılığı'], ['custody', 'Takasta en büyük payı'], ['risk', 'Risk']];
  async function loadList() {
    const box = document.getElementById('fd-list');
    if (!box) return;
    const q = $('#fd-q').value.trim(), type = $('#fd-type').value, held = $('#fd-held').checked;
    const qs = new URLSearchParams({ sort: listSort.key, dir: listSort.dir, limit: '120' });
    if (q) qs.set('q', q);
    if (type) qs.set('type', type);
    if (held && !q) qs.set('held', '1');          // a search looks in every fund, also those known only by their returns
    let d;
    try { d = await api(`/funds/list?${qs}`); } catch (e) { box.innerHTML = empty(e.message); return; }
    if (!box.isConnected) return;
    $('#fd-count').textContent = `${num(d.total, 0)} fon${d.total > d.rows.length ? ` · ilk ${d.rows.length} gösteriliyor` : ''}`;
    if (!d.rows.length) { box.innerHTML = empty('Bu aramaya uyan fon yok'); return; }
    const inBasket = new Set(readBasket().map((x) => x.code));
    box.innerHTML = `<div class="tbl-wrap scroll"><table class="tbl"><tr>${COLS.map(([k, label]) => `<th${k ? ` data-sort="${k}" style="cursor:pointer;white-space:nowrap"` : ''}
        ${k === 'liq' ? ` title="${esc(HELP.liq)}"` : k === 'risk' ? ' title="TEFAS risk değeri: 1 (düşük) – 7 (yüksek)"' : k === 'top5' ? ' title="En büyük 5 hissenin fondaki payı"' : ''}>${label}${listSort.key === k ? (listSort.dir === 'desc' ? ' ↓' : ' ↑') : ''}</th>`).join('')}<th></th></tr>
      ${d.rows.map((x) => `<tr><td>${fundLink(x.code)}</td><td class="wrap"><a href="#/fonlar/${esc(x.code)}">${esc(short(x.name, 52))}</a>${x.period && d.current_from && x.period < d.current_from
          ? ` <span class="pill" title="Fonun son raporu; sonrasında rapor yok. Rakamlar o tarihe ait.">${esc(period(x.period))}</span>` : ''}<div class="muted small">${firmLink(x.founder_key, x.founder)}</div></td>
        <td class="muted small">${esc(typeName(x.umbrella))}</td><td class="num">${none(x.nav) ? '–' : money(Number(x.nav))}</td><td>${ret(x.r1m)}</td><td>${ret(x.r3m)}</td><td>${ret(x.r1y, 0)}</td>
        <td class="num">${x.period ? share(x.equity_pct, 0) : '–'}</td><td class="num">${x.period ? num(x.n_stocks, 0) : '–'}</td><td class="num">${x.period ? share(x.top5_pct, 0) : '–'}</td>
        <td class="num">${days(x.liq_days)}</td><td class="num">${share(x.max_custody_pct, 2)}</td><td class="num">${none(x.risk) ? '–' : num(x.risk, 0)}</td>
        <td><button type="button" class="btn sm" data-add="${esc(x.code)}" title="Fon sepetine ekle"${inBasket.has(x.code) ? ' disabled' : ''}>${inBasket.has(x.code) ? '✓' : '+'}</button></td></tr>`).join('')}</table></div>`;
    box.querySelectorAll('th[data-sort]').forEach((th) => { th.onclick = () => {
      const k = th.dataset.sort;
      listSort = { key: k, dir: listSort.key === k && listSort.dir === 'desc' ? 'asc' : 'desc' };
      loadList();
    }; });
    box.querySelectorAll('[data-add]').forEach((b) => { b.onclick = () => { addToBasket(b.dataset.add); b.disabled = true; b.textContent = '✓'; }; });
  }

  // ------------------------------------------------------------------ basket: look through a set of funds
  function addToBasket(code) {
    const items = readBasket();
    if (items.some((x) => x.code === code)) return;
    if (items.length >= 12) { toast('Sepette en çok 12 fon olabilir'); return; }
    items.push({ code, weight: 1 });
    writeBasket(items);
    renderBasket();
    toast(`${code} fon sepetine eklendi`);
  }
  window.addFundToBasket = addToBasket;

  async function renderBasket() {
    const box = document.getElementById('fd-basket');
    if (!box) return;
    const items = readBasket();
    const head = `<div class="toolbar" style="margin-bottom:12px"><input class="field" id="fb-in" placeholder="Fon kodları, virgülle: AK3, GSP, TI2 (ağırlık için AK3:60, GSP:40)" style="flex:1;min-width:260px" autocomplete="off"
        value="${esc(items.map((x) => (x.weight !== 1 ? `${x.code}:${x.weight}` : x.code)).join(', '))}">
      <button type="button" class="btn primary" id="fb-run">İçine bak</button><button type="button" class="btn" id="fb-clear"${items.length ? '' : ' disabled'}>Temizle</button></div>`;
    box.innerHTML = `${head}<div id="fb-out">${items.length ? skel(160) : '<p class="note" style="margin:0">Listeden <b>+</b> ile fon ekle ya da kodları yaz. Sepetin hangi hisselerde toplandığını, fonların ne kadar örtüştüğünü ve likiditesini gösterir.</p>'}</div>`;
    const parse = () => $('#fb-in').value.split(/[,;\s]+/).map((p) => p.trim().toUpperCase()).filter(Boolean).map((p) => {
      const [code, w] = p.split(':');
      return { code, weight: w && Number(w.replace(',', '.')) > 0 ? Number(w.replace(',', '.')) : 1 };
    }).filter((x) => /^[A-Z0-9]{3}$/.test(x.code));
    $('#fb-run').onclick = () => { const p = parse(); if (!p.length) { toast('En az bir fon kodu yaz'); return; } writeBasket(p); renderBasket(); };
    $('#fb-in').onkeydown = (e) => { if (e.key === 'Enter') $('#fb-run').click(); };
    $('#fb-clear').onclick = () => { writeBasket([]); renderBasket(); loadList(); };
    if (!items.length) return;
    let r;
    try { r = await api('/funds/basket', { method: 'POST', body: JSON.stringify({ items }) }); } catch (e) { $('#fb-out').innerHTML = empty(e.message); return; }
    if (!document.getElementById('fb-out')) return;
    const tt = r.totals, top = r.exposure.filter((x) => x.kind === 'tr').slice(0, 15), max = Math.max(...top.map((x) => x.weight), 1);
    const R = r.returns;
    $('#fb-out').innerHTML = `
      <div class="stats" style="grid-template-columns:repeat(5,minmax(0,1fr));margin-bottom:14px">
        <div class="stat"><div class="l">BIST hisse payı</div><div class="v num">${share(tt.equity_pct, 0)}</div><div class="d">${num(tt.stocks, 0)} hisse · yabancı hisse ${share(tt.foreign_pct, 0)}</div></div>
        <div class="stat"><div class="l">En büyük 5 hisse</div><div class="v num">${share(tt.top5_pct, 0)}</div><div class="d">tek hisse en çok ${share(tt.top1_pct)}</div></div>
        <div class="stat"><div class="l">Birden çok fonda olan hisse</div><div class="v num">${num(tt.shared_stocks, 0)}</div><div class="d">fonlar aynı hisseleri tutuyorsa çeşitlenme azalır</div></div>
        <div class="stat"><div class="l" title="${esc(HELP.liq)}">Bir günlük hacmi aşan pozisyonlar</div><div class="v num">${share(tt.illiquid_pct, 0)}</div><div class="d">sepetin bu kadarı ağır pozisyonlarda</div></div>
        <div class="stat"><div class="l" title="${esc(HELP.dense)}">Fon yoğun hisselerde</div><div class="v num">${share(tt.dense_pct, 0)}</div><div class="d">ortalama risk değeri ${none(tt.risk) ? '–' : num(tt.risk, 1)} / 7</div></div>
      </div>
      ${r.covered_pct < 99.5 ? `<p class="note" style="margin:0 0 12px">Sepetin ${share(100 - r.covered_pct, 0)} kadarı portföyü elimizde olmayan fonlarda; içine bakılamadı, aşağıdaki paylar olduğundan düşük görünür.</p>` : ''}
      ${(() => { const old = r.funds.filter((x) => x.period && r.current_from && x.period < r.current_from);
        return old.length ? `<p class="note" style="margin:0 0 12px"><b>Eski rapor:</b> ${old.map((x) => `${esc(x.code)} (${esc(period(x.period))})`).join(', ')}. Bu fonlar sonrasında rapor vermedi; payları o tarihteki portföyden, bugünkü halleri değil.</p>` : ''; })()}
      <div class="grid g-hero" style="align-items:start">
        <div><div class="note" style="margin-bottom:6px">Sepetin içindeki hisseler (sepetin yüzdesi)</div>
          <div class="tbl-wrap"><table class="tbl tk-tbl"><tr><th>Hisse</th><th style="width:46%">Pay</th><th>Fon</th><th></th></tr>
          ${top.map((x) => `<tr><td>${symLink(x.symbol)}</td><td><div class="sharebar"><i style="width:${x.weight / max * 100}%"></i><span class="num">${share(x.weight)}</span></div></td>
            <td class="num">${num(x.funds, 0)}</td><td>${x.dense ? `<span class="pill acc" title="${esc(HELP.dense)}">fon yoğun</span>` : ''}</td></tr>`).join('')}</table></div></div>
        <div><table class="tbl"><tr><th>Fon</th><th>Ağırlık</th><th>1 ay</th><th>1 yıl</th><th>Hisse</th></tr>
          ${r.funds.map((x) => `<tr><td>${fundLink(x.code)}<div class="muted small">${esc(short(x.name, 34))}</div></td><td class="num">${share(x.weight, 0)}</td><td>${ret(x.r1m)}</td><td>${ret(x.r1y, 0)}</td>
            <td class="num">${x.has_report ? share(x.equity_pct, 0) : '<span class="muted" title="Bu fonun portföy raporu elimizde yok">yok</span>'}</td></tr>`).join('')}
          <tr><td><b>Sepet</b></td><td class="num">%100</td><td>${ret(R.r1m.value)}</td><td>${ret(R.r1y.value, 0)}</td><td class="num">${share(tt.equity_pct, 0)}</td></tr></table>
          ${r.overlap.length ? `<div class="note" style="margin:12px 0 6px" title="İki fonun ortak hisselerdeki paylarının küçük olanlarının toplamı">Fonlar ne kadar örtüşüyor?</div>
            <div class="chips">${r.overlap.slice().sort((a, b) => b.pct - a.pct).slice(0, 12).map((o) => `<span class="pill${o.pct >= 50 ? ' acc' : ''}">${esc(o.a)} – ${esc(o.b)} ${share(o.pct, 0)}</span>`).join('')}</div>` : ''}</div>
      </div>
      <div class="toolbar" style="margin:14px 0 0">${ask(`Fon sepetimin (${items.map((x) => x.code).join(', ')}) risk analizini yap: yoğunlaşma, örtüşme, likidite ve fon yoğun hisseler`)}</div>
      <p class="note" style="margin:8px 0 0">Geçmiş getiriler ağırlıklı ortalamadır ve geleceği göstermez. Paylar fonların son raporundaki portföye göredir.</p>`;
    wireAsk($('#fb-out'));
  }

  // ------------------------------------------------------------------ page: one fund
  async function pageFund(v, code) {
    v.innerHTML = `<div class="page-head"><div><div class="muted small"><a href="#/fonlar">← Fonlar</a></div><h1 id="ff-name">${esc(code)}</h1><div class="sub" id="ff-sub"></div></div>
      <div><button type="button" class="btn" id="ff-add">Fon sepetine ekle</button></div></div><div id="ff">${skel(420)}</div>`;
    let d;
    try { d = await api(`/funds/${encodeURIComponent(code)}`); } catch (e) { $('#ff').innerHTML = empty(e.message); return; }
    const f = d.fund, P = d.peers, has = !!f.period;
    $('#ff-name').innerHTML = `${esc(f.code)} <span style="font-weight:500;color:var(--text-2);font-size:17px">${esc(f.name)}</span>`;
    // a fund that stopped reporting still shows its last report; the status then says what became of the newest month's
    const stale = has && !!d.current_from && f.period < d.current_from;
    const missing = esc(noReport(f.report_status, d.newest_period));
    $('#ff-sub').innerHTML = [esc(typeName(f.umbrella)), f.founder ? firmLink(f.founder_key, f.founder) : null,
      has ? `rapor: ${esc(period(f.period, f.period_kind))}` : missing, stale ? missing : null,
      Number(f.on_tefas) ? 'TEFAS\'ta işlem görüyor' : null].filter(Boolean).join(' · ');
    $('#ff-add').onclick = () => addToBasket(f.code);
    // lines that round to %0,0 of the fund (odd lots, positions being closed) are counted, not listed
    const allTr = d.holdings.filter((h) => h.kind === 'tr'), tr = allTr.filter((h) => Number(h.pct_total) >= 0.005), tiny = allTr.length - tr.length;
    const fo = d.holdings.filter((h) => h.kind !== 'tr' && Number(h.pct_total) >= 0.005);
    const top = tr[0], heavy = tr.filter((h) => !none(h.days_adv) && Number(h.days_adv) > 1).sort((a, b) => b.days_adv - a.days_adv)[0];
    const big = tr.filter((h) => !none(h.custody_pct)).sort((a, b) => b.custody_pct - a.custody_pct)[0];
    const net = (Number(f.inflow) || 0) - (Number(f.outflow) || 0);
    const rk = d.rank_1y && Number(d.rank_1y.n) > 1 ? `${num(Number(d.rank_1y.better) + 1, 0)}. / ${num(d.rank_1y.n, 0)}` : null;
    const maxW = Math.max(...tr.map((h) => Number(h.pct_total)), 1);
    // a bonus issue or split between the two reports: the previous lots are restated, and the cell says so
    const split = (h) => (none(h.restated) ? '' : ` title="Arada sermaye artırımı ya da bölünme var: önceki rapordaki lot bugünkü paya çevrilerek karşılaştırıldı (×${num(h.restated, 2)})"`);
    const delta = (h) => (d.prev_period === null ? '' : `<td${split(h)}>${none(h.change_pct) ? (Number(h.prev_nominal) > 0 ? '<span class="muted">–</span>' : '<span class="pill pos">yeni</span>')
      : Math.abs(h.change_pct) < 0.5 ? '<span class="muted">aynı</span>' : ret(h.change_pct, 0)}${none(h.restated) ? '' : ' <span class="muted small">*</span>'}</td>`);
    const risks = has ? [
      top ? `En büyük pozisyon <b>${esc(top.symbol)}</b>: fonun ${share(top.pct_total)} kadarı. İlk 5 hisse ${share(f.top5_pct, 0)}.` : 'Portföyde BIST hissesi yok.',
      none(f.liq_days) ? null : `Pozisyonlar ortalamada hisselerin <b>${days(f.liq_days)}</b>lük tipik işlem hacmi kadar; fonun ${share(f.illiquid_pct, 0)} kadarı bir günlük hacmi aşan pozisyonlarda${heavy ? ` (en ağırı ${esc(heavy.symbol)}: ${days(heavy.days_adv)})` : ''}.`,
      big ? `Takasta en büyük payı <b>${esc(big.symbol)}</b>: hissenin saklamadaki lotlarının ${share(big.custody_pct, 2)} kadarı bu fonda.` : null,
      none(f.dense_pct) ? null : (Number(f.dense_pct) > 0 ? `Fonun <b>${share(f.dense_pct, 0)}</b> kadarı, takasının %${num(d.dense_pct, 0)}'undan fazlası yatırım fonlarında olan hisselerde. ${HELP.dense.split('. ').slice(1).join('. ')}`
        : `Portföyde takası yatırım fonlarında yoğunlaşmış (%${num(d.dense_pct, 0)} üzeri) hisse yok.`),
      !(Number(f.inflow) > 0 || Number(f.outflow) > 0) ? null : `Rapor döneminde fona ${money(Number(f.inflow) || 0)} girdi, ${money(Number(f.outflow) || 0)} çıktı: net <b class="${dirCls(net)}">${money(net)}</b>${Number(f.nav) > 0 ? ` (büyüklüğün ${share(Math.abs(net) / Number(f.nav) * 100)} kadarı)` : ''}.`,
    ].filter(Boolean) : [];
    const months = d.monthly.filter((m) => !none(m.price));
    $('#ff').innerHTML = `
      <div class="stats reveal" style="grid-template-columns:repeat(5,minmax(0,1fr))">
        <div class="stat"><div class="l">Büyüklük</div><div class="v num">${has ? money(Number(f.nav)) : '–'}</div><div class="d">${has ? `toplam değer · ${fdate(f.period_end)}` : 'rapor yok'}</div></div>
        <div class="stat"><div class="l">1 ay</div><div class="v">${ret(f.r1m)}</div><div class="d">tür ortancası ${P ? ret(P.r1m) : '–'}</div></div>
        <div class="stat"><div class="l">1 yıl</div><div class="v">${ret(f.r1y)}</div><div class="d">tür ortancası ${P ? ret(P.r1y) : '–'}${rk ? ` · sıra ${rk}` : ''}</div></div>
        <div class="stat"><div class="l">BIST hisse payı</div><div class="v num">${has ? share(f.equity_pct, 0) : '–'}</div><div class="d">${has ? `${num(f.n_stocks, 0)} hisse · yabancı hisse ${share(f.foreign_pct, 0)}` : ''}</div></div>
        <div class="stat"><div class="l">Risk değeri</div><div class="v num">${none(f.risk) ? '–' : `${num(f.risk, 0)} <span class="muted small">/ 7</span>`}</div><div class="d">TEFAS · getiri oynaklığına göre</div></div>
      </div>
      <div class="grid g-hero" style="margin-top:16px">
        <div class="card reveal col"><div class="card-head"><h2>Getiriler</h2><span class="hint">TEFAS · ${fdate(f.returns_as_of)} · yüzde</span></div>
          ${none(f.r1m) && none(f.r1y) ? empty('Bu fon için getiri verisi yok') : `<div class="chart-legend" style="position:static;margin-bottom:8px" id="ff-legend"></div><div class="chart-fill" style="min-height:230px"><canvas id="ff-ret"></canvas></div>`}
          ${months.length >= 3 ? `<div class="note" style="margin:14px 0 6px">Dönem sonu birim fiyatı (raporlardan)</div><div class="chart-fill" style="min-height:170px"><canvas id="ff-price"></canvas></div>` : ''}</div>
        <div class="stack fill">
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Risk özeti</h2><span class="hint">son rapordaki portföye göre</span></div>
          ${has ? `${stale ? `<p class="note" style="margin:0 0 10px"><b>Eski rapor.</b> Bu portföy fonun son raporundan (${esc(fdate(f.period_end))}); ${missing}. Fonun bugünkü hali değil.</p>` : ''}<ul class="clean">${risks.map((x) => `<li>${x}</li>`).join('')}</ul>`
            : empty(`${noReport(f.report_status, d.newest_period)}. Fonun içine bakılamıyor; getiriler solda.`)}
          ${d.assets.length ? `<div class="note" style="margin:14px 0 6px">Varlık dağılımı (dönem ortalaması)</div>${d.assets.slice(0, 7).map((a) => `<div class="qbar" style="grid-template-columns:150px minmax(0,1fr) 54px"><span class="ql">${esc(a.class)}</span>
            <span class="sharebar"><i style="width:${Math.min(100, Number(a.pct))}%"></i></span><span class="num">${share(a.pct, 0)}</span></div>`).join('')}` : ''}</div>
          ${d.monthly.length >= 2 ? `<div class="card reveal" style="animation-delay:.08s"><div class="card-head"><h2>Rapor geçmişi</h2></div><div class="tbl-wrap scroll" style="max-height:360px"><table class="tbl"><tr><th>Rapor tarihi</th><th>Büyüklük</th><th>Birim fiyat</th>
              <th title="Raporun kendi dönemi: aylık raporda ay, haftalık raporda hafta">Dönem getirisi</th><th>BIST payı</th><th>Hisse</th><th title="Katılma payı ihracı − iadesi; '–': rapor bu satırları doldurmuyor">Net para</th></tr>
            ${d.monthly.slice().reverse().map((m) => { const flow = none(m.inflow) && none(m.outflow) ? null : (Number(m.inflow) || 0) - (Number(m.outflow) || 0);
              return `<tr><td>${esc(fdate(m.period_end))}${m.period_kind === 'week' ? ' <span class="muted small">hafta</span>' : ''}</td><td class="num">${money(Number(m.nav))}</td>
                <td class="num">${none(m.price) ? '–' : num(m.price, 4)}</td><td>${ret(m.r_period)}</td><td class="num">${share(m.equity_pct, 0)}</td><td class="num">${none(m.n_stocks) ? '–' : num(m.n_stocks, 0)}</td>
                <td class="num ${flow === null ? 'muted' : dirCls(flow)}">${flow === null ? '–' : money(flow)}</td></tr>`; }).join('')}</table></div></div>` : ''}
        </div>
      </div>
      ${has ? `<div class="card reveal" style="margin-top:16px"><div class="card-head" style="flex-wrap:wrap"><h2>Portföydeki hisseler</h2>
          <span class="hint">${esc(period(f.period, f.period_kind))} sonu${d.prev_period ? ` · değişim ${esc(period(d.prev_period))} raporuna göre` : ''}</span></div>
        ${tr.length ? `<div class="tbl-wrap"><table class="tbl tk-tbl"><tr><th>Hisse</th><th class="m-hide">Şirket</th><th style="width:24%" title="Fonun toplam değerindeki payı">Ağırlık</th><th>Tutar</th><th>Lot</th>${d.prev_period ? '<th title="Lot sayısındaki değişim">Değişim</th>' : ''}
            <th title="${esc(HELP.liq)}">Hacim karşılığı</th><th title="${esc(HELP.custody)}">Takastaki payı</th><th></th></tr>
          ${tr.map((h) => `<tr><td>${symLink(h.symbol)}</td><td class="muted small m-hide">${esc(short(cleanTitle(h.title || ''), 30))}</td>
            <td><div class="sharebar"><i style="width:${Math.max(0, Number(h.pct_total)) / maxW * 100}%"></i><span class="num">${share(h.pct_total)}</span></div></td>
            <td class="num">${money(Number(h.value))}</td><td class="num">${num(h.nominal, 0)}</td>${delta(h)}
            <td class="num${!none(h.days_adv) && Number(h.days_adv) > 1 ? '' : ' muted'}">${days(h.days_adv)}</td><td class="num">${share(h.custody_pct, 2)}</td><td>${flag(h, d.dense_pct)}</td></tr>`).join('')}</table></div>
          ${tiny > 0 ? `<p class="note" style="margin:8px 0 0">Ayrıca fonun binde birinden küçük ${num(tiny, 0)} kalem var (küsurat lotlar, kapanmakta olan pozisyonlar).</p>` : ''}` : empty('Bu fonun son raporunda BIST hissesi yok')}
        ${d.exited.length ? `<div class="note" style="margin:12px 0 6px">Önceki raporda olup bu raporda olmayanlar</div><div class="chips">${d.exited.filter((x) => x.kind === 'tr').map((x) => `<a class="pill" href="#/hisse/${esc(x.symbol)}">− ${esc(x.symbol)} <span class="muted">${share(x.pct_total)}</span></a>`).join('')}</div>` : ''}
        ${fo.length ? `<div class="note" style="margin:14px 0 6px">Yabancı hisseler</div><div class="chips">${fo.slice(0, 24).map((x) => `<span class="pill">${esc(x.symbol)} <span class="muted">${share(x.pct_total)}</span></span>`).join('')}</div>` : ''}</div>` : ''}
      <div class="toolbar" style="margin:16px 2px 0">${ask(`${f.code} fonunun risk analizini yap: yoğunlaşma, likidite, takastaki payları`)}${ask(`${f.code} fonu benzer fonlara göre nasıl gitmiş, neden?`)}${tr.length ? ask(`${f.code} fonunun en büyük hisselerinde son KAP haberleri neler?`) : ''}</div>
      <p class="note" style="margin:10px 2px 0">${esc(d.note)}</p>`;
    wireAsk($('#ff'));
    if (!(none(f.r1m) && none(f.r1y))) {
      const keys = [['r1m', '1 ay'], ['r3m', '3 ay'], ['r6m', '6 ay'], ['rytd', 'Yılbaşından'], ['r1y', '1 yıl']];
      const acc = css('--accent'), grey = '#8a8984';
      $('#ff-legend').innerHTML = `<span><i class="line-key" style="background:${acc}"></i>${esc(f.code)}</span>${P ? `<span><i class="line-key" style="background:${grey}"></i>${esc(typeName(f.umbrella))} ortancası (${num(P.n, 0)} fon)</span>` : ''}`;
      chart('ff-ret', { type: 'bar',
        data: { labels: keys.map((k) => k[1]), datasets: [{ label: f.code, data: keys.map((k) => (none(f[k[0]]) ? null : Number(f[k[0]]))), backgroundColor: acc, borderRadius: 4, maxBarThickness: 26 },
          ...(P ? [{ label: 'Tür ortancası', data: keys.map((k) => (none(P[k[0]]) ? null : Number(P[k[0]]))), backgroundColor: grey, borderRadius: 4, maxBarThickness: 26 }] : [])] },
        options: { maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
          plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (c) => ` ${c.dataset.label}: ${pct(c.parsed.y / 100, 1)}` } } },
          scales: { x: { grid: { display: false } }, y: { position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, ticks: { maxTicksLimit: 6, callback: (x) => `${num(x, 0)}%` } } } } });
    }
    if (months.length >= 3) lineChart('ff-price', months.map((m) => fdate(m.period_end)), months.map((m) => Number(m.price)), css('--accent'), { d: 4 });
  }

  // ------------------------------------------------------------------ page: one management company
  async function pageFirm(v, key) {
    v.innerHTML = `<div class="page-head"><div><div class="muted small"><a href="#/fonlar">← Fonlar</a></div><h1 id="fm-name">Portföy şirketi</h1><div class="sub" id="fm-sub"></div></div></div><div id="fm">${skel(380)}</div>`;
    let d;
    try { d = await api(`/funds/founder/${encodeURIComponent(key)}`); } catch (e) { $('#fm').innerHTML = empty(e.message); return; }
    $('#fm-name').textContent = firm(d.founder) || key;
    const read = Number(d.totals.reported) || 0, old = Number(d.totals.old_reports) || 0, fromOld = !!d.totals.from_old_reports;
    $('#fm-sub').textContent = read
      ? `${num(d.totals.funds, 0)} fon, ${num(read, 0)} tanesinin portföyü okundu · okunanların büyüklüğü ${money(d.totals.nav)} · BIST hisselerinde ${money(d.totals.equity)}`
      : fromOld ? `${num(d.totals.funds, 0)} fon · güncel portföy raporu yok · ${num(old, 0)} fonun son raporu var (en yenisi ${period(d.totals.old_period)}): o tarihte büyüklük ${money(d.totals.nav)}, BIST hisselerinde ${money(d.totals.equity)}`
        : `${num(d.totals.funds, 0)} fon · hiçbirinin portföyü elimizde yok, yalnızca getirileri var`;
    // the reasons, counted: "8 fon: KAP'ta Ekim 2026 portföy raporu yok"
    const reasons = new Map();
    d.funds.filter((x) => x.report_status && x.report_status !== 'read').forEach((x) => reasons.set(x.report_status, (reasons.get(x.report_status) || 0) + 1));
    const whyNot = [...reasons].sort((a, b) => b[1] - a[1]).map(([s, n]) => `${num(n, 0)} fon: ${noReport(s, d.newest_period)}`);
    const maxS = Math.max(...d.holdings.map((h) => Number(h.share_pct)), 1);
    const more = fromOld ? `fonların son raporlarından (en yenisi ${period(d.totals.old_period)}) · güncel değil`
      : Number(d.totals.stocks) > d.holdings.length ? `en büyük ${d.holdings.length} hisse · toplam ${num(d.totals.stocks, 0)} hisse` : 'şirketin fonlarındaki toplam';
    // the report a fund's row is from, when it is not a current one
    const oldTag = (x) => (x.period && d.current_from && x.period < d.current_from ? ` <span class="pill" title="Fonun son raporu; sonrasında rapor yok">${esc(period(x.period))}</span>` : '');
    $('#fm').innerHTML = `
      <div class="card reveal"><div class="card-head"><h2>Fonları</h2><span class="hint">portföyü okunan ve getirisi bilinen fonlar</span></div>
        <div class="tbl-wrap"><table class="tbl"><tr><th>Kod</th><th>Fon</th><th>Tür</th><th>Büyüklük</th><th>1 ay</th><th>1 yıl</th><th>Hisse payı</th><th>İlk 5</th><th title="${esc(HELP.liq)}">Hacim karşılığı</th></tr>
          ${d.funds.map((x) => `<tr><td>${fundLink(x.code)}</td><td class="wrap"><a href="#/fonlar/${esc(x.code)}">${esc(short(x.name, 56))}</a>${oldTag(x)}</td><td class="muted small">${esc(typeName(x.umbrella))}</td>
            <td class="num">${none(x.nav) ? '–' : money(Number(x.nav))}</td><td>${ret(x.r1m)}</td><td>${ret(x.r1y, 0)}</td><td class="num">${x.period ? share(x.equity_pct, 0) : '–'}</td>
            <td class="num">${x.period ? share(x.top5_pct, 0) : '–'}</td><td class="num">${days(x.liq_days)}</td></tr>`).join('')}</table></div>
        ${whyNot.length ? `<p class="note" style="margin:10px 2px 0">Güncel raporu olmayan fonlar: ${esc(whyNot.join(' · '))}.</p>` : ''}</div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Fonlarının birlikte tuttuğu hisseler</h2><span class="hint">${more}</span></div>
        ${d.holdings.length ? `<div class="tbl-wrap"><table class="tbl tk-tbl"><tr><th>Hisse</th><th class="m-hide">Şirket</th><th style="width:22%" title="Şirketin fonlarındaki toplam hisse tutarı içindeki payı">Hisse portföyündeki payı</th><th>Tutar</th><th>Fon</th>
            <th title="${esc(HELP.custody)}">Takastaki payı</th><th title="${esc(HELP.liq)}">Hacim karşılığı</th><th></th></tr>
          ${d.holdings.map((h) => `<tr><td>${symLink(h.symbol)}</td><td class="muted small m-hide">${esc(short(cleanTitle(h.title || ''), 28))}</td>
            <td><div class="sharebar"><i style="width:${Number(h.share_pct) / maxS * 100}%"></i><span class="num">${share(h.share_pct)}</span></div></td><td class="num">${money(Number(h.value))}</td>
            <td class="num">${num(h.funds, 0)}</td><td class="num">${share(h.custody_pct, 2)}</td><td class="num${!none(h.days_adv) && Number(h.days_adv) > 1 ? '' : ' muted'}">${days(h.days_adv)}</td><td>${flag(h, d.dense_pct)}</td></tr>`).join('')}</table></div>`
        : empty('Bu şirketin fonlarının raporlarında BIST hissesi yok')}</div>
      <div class="toolbar" style="margin:16px 2px 0">${ask(`${firm(d.founder)} fonlarının birlikte tuttuğu hisselerde yoğunlaşma ve likidite riski var mı?`)}</div>
      <p class="note" style="margin:10px 2px 0">${esc(d.note)}</p>`;
    wireAsk($('#fm'));
  }

  // ------------------------------------------------------------------ stock page: which funds hold it
  window.loadFundHolders = async function loadFundHolders(sym) {
    const card = document.getElementById('fh-card');
    if (!card) return;
    let d;
    try { d = await api(`/funds/stock/${sym}`); } catch { card.remove(); return; }
    const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
    if (!card.isConnected || here !== sym) return;
    const gone = d.old_reports || [];
    if (!d.funds.length && !d.exited.length && !gone.length) { card.remove(); return; }
    const T = d.totals, top = d.funds.slice(0, 10), rest = d.funds.length - top.length;
    const goneShare = gone.reduce((s, x) => s + (Number(x.custody_pct) || 0), 0);
    const moved = (x) => (x.prev_period === null ? '<span class="muted">–</span>' : x.is_new ? '<span class="pill pos">yeni</span>' : none(x.change_pct) ? '<span class="muted">–</span>'
      : Math.abs(x.change_pct) < 0.5 ? '<span class="muted">aynı</span>' : ret(x.change_pct, 0));
    card.querySelector('.hint').textContent = `fonların son portföy raporlarına göre · ${num(T.funds, 0)} fon`;
    $('#fh').innerHTML = `
      <div class="stats" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:16px">
        <div class="stat"><div class="l">Tutan fon</div><div class="v num">${num(T.funds, 0)}</div><div class="d">portföyü okunan fonlar içinde</div></div>
        <div class="stat"><div class="l">Fonlardaki tutar</div><div class="v num">${money(T.value)}</div><div class="d">${num(T.nominal, 0)} lot</div></div>
        <div class="stat"><div class="l" title="Bu fonların toplam lotunun, saklamadaki lota oranı">Takastaki payları</div><div class="v num">${share(T.custody_pct, 2)}</div><div class="d">raporu okunan fonların toplamı</div></div>
        <div class="stat"><div class="l" title="Takasta yatırım fonları satırının payı: bütün yatırım fonları">Tüm yatırım fonları</div><div class="v num">${share(T.funds_line_pct)}</div>
          <div class="d">${!none(T.funds_line_pct) && Number(T.funds_line_pct) > d.dense_pct ? 'fon yoğun hisse' : 'takas verisinden'}</div></div>
      </div>
      ${top.length ? `<div class="tbl-wrap"><table class="tbl"><tr><th>Fon</th><th>Portföy şirketi</th><th title="Fonun toplam değerindeki payı">Fondaki ağırlık</th><th>Tutar</th><th title="${esc(HELP.custody)}">Takastaki payı</th>
          <th title="${esc(HELP.liq)}">Hacim karşılığı</th><th title="Önceki rapora göre lot değişimi">Değişim</th></tr>
        ${top.map((x) => `<tr><td class="wrap">${fundLink(x.code)} <span class="muted small">${esc(short(x.name, 34))}</span></td><td class="small">${firmLink(x.founder_key, x.founder)}</td><td class="num">${share(x.pct_total)}</td>
          <td class="num">${money(Number(x.value))}</td><td class="num">${share(x.custody_pct, 2)}</td><td class="num">${days(x.days_adv)}</td><td>${moved(x)}</td></tr>`).join('')}</table></div>` : ''}
      ${rest > 0 ? `<p class="note" style="margin:8px 0 0">ve ${num(rest, 0)} fon daha.</p>` : ''}
      ${d.exited.length ? `<div class="note" style="margin:12px 0 6px">Son raporunda bu hisseden çıkan fonlar</div><div class="chips">${d.exited.slice(0, 16).map((x) => `<a class="pill" href="#/fonlar/${esc(x.code)}">− ${esc(x.code)} <span class="muted">${money(Number(x.value))}</span></a>`).join('')}</div>` : ''}
      ${gone.length ? `<div class="note" style="margin:16px 0 6px"><b>Rapor vermeyi bırakan fonların son raporlarında</b> · ${num(gone.length, 0)} fon${goneShare > 0 ? `, o tarihte saklamadaki lotların ${share(goneShare)} kadarı` : ''} ·
          yukarıdaki toplamlara dahil değil, bugünkü durum bilinmiyor</div>
        <div class="tbl-wrap"><table class="tbl"><tr><th>Fon</th><th>Portföy şirketi</th><th>Son rapor</th><th title="Fonun o tarihteki toplam değerindeki payı">Fondaki ağırlık</th><th>Tutar</th>
          <th title="Fonun lotu ÷ hissenin o tarihte saklamadaki toplam lotu">Takastaki payı</th><th title="${esc(HELP.liq)}">Hacim karşılığı</th></tr>
        ${gone.slice(0, 12).map((x) => `<tr><td class="wrap">${fundLink(x.code)} <span class="muted small">${esc(short(x.name, 34))}</span></td><td class="small">${firmLink(x.founder_key, x.founder)}</td><td class="small">${esc(fdate(x.period_end))}</td>
          <td class="num">${share(x.pct_total)}</td><td class="num">${money(Number(x.value))}</td><td class="num">${share(x.custody_pct, 2)}</td><td class="num">${days(x.days_adv)}</td></tr>`).join('')}</table></div>` : ''}
      <p class="note" style="margin:10px 0 0">${esc(d.note)} <a href="#/fonlar" style="color:var(--accent-text)">Tüm fonlar →</a></p>`;
  };
})();
