// FinSent: broker distribution ("aracı kurum dağılımı"): which exchange member bought and sold how
// much of each stock. The pipeline stores every finished session (pipeline/finsent/akd.py); this
// file shows the last day, week, month and three months: a card on the stock page, a market-wide
// page and one page per member. Custody ("takas") is where the shares sit; this is the trading.
'use strict';

(function () {
  const KEY = 'finsent.akd.window';
  const NAMES = { 1: '1 gün', 5: '1 hafta', 21: '1 ay', 63: '3 ay' };
  const none = (v) => v === null || v === undefined || v === '' || isNaN(v);
  const share = (v, d = 1) => (none(v) ? '–' : `%${num(v, d)}`);
  const lots = (v) => {
    const a = Math.abs(v || 0);
    return a >= 1e9 ? `${num(v / 1e9, 2)} mr` : a >= 1e6 ? `${num(v / 1e6, 1)} mn` : a >= 1e4 ? `${num(v / 1e3, 0)} bin` : num(v, 0);
  };
  const price = (v) => (none(v) ? '–' : num(v, Number(v) >= 100 ? 1 : 2));
  const short = (s, n = 28) => { const t = String(s || ''); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };
  const brokerLink = (code, name) => `<a href="#/akd/kurum/${encodeURIComponent(code)}">${esc(short(name || code))}</a>`;
  let win = Number(localStorage.getItem(KEY)) || 5;

  // The window switch: a stored history shorter than the window says how many sessions it really covers.
  const switcher = (id, windows) => `<div class="seg" id="${id}">${(windows || []).map((w) => {
    const d = Number(w.window_days), partial = Number(w.sessions) < d;
    return `<button data-w="${d}" class="${d === win ? 'on' : ''}" title="${fdate(w.first_date)} – ${fdate(w.last_date)} · ${num(w.sessions, 0)} işlem günü">${NAMES[d] || `${d} gün`}${partial && d > 1 ? ` <span class="muted">(${num(w.sessions, 0)} gün)</span>` : ''}</button>`;
  }).join('')}</div>`;
  const onSwitch = (id, reload) => {
    const box = document.getElementById(id);
    if (box) box.onclick = (e) => { const b = e.target.closest('button[data-w]'); if (!b) return; win = Number(b.dataset.w); localStorage.setItem(KEY, String(win)); reload(); };
  };
  const span = (w) => (w.sessions > 1 ? `${fdate(w.first_date)} – ${fdate(w.last_date)} · ${num(w.sessions, 0)} işlem günü` : fdate(w.last_date));
  // a window that is not loaded (first day of a new store): fall back to the widest one there is
  async function get(path) {
    try { return await api(`${path}?w=${win}`); } catch (e) { if (win === 5) throw e; win = 5; return api(`${path}?w=5`); }
  }

  // ------------------------------------------------------------------ stock page: who bought, who sold
  const side = (rows, dir) => {
    if (!rows.length) return '<div class="empty">Yok</div>';
    const max = Math.max(...rows.map((r) => Math.abs(Number(r.net_lots)))) || 1;
    return `<div class="tbl-wrap"><table class="tbl tk-tbl"><tr><th>Kurum</th><th style="width:30%">Net lot</th><th>Net tutar</th>
      <th title="${dir > 0 ? 'Dönemdeki alışlarının' : 'Dönemdeki satışlarının'} ortalama fiyatı">${dir > 0 ? 'Ort. alış' : 'Ort. satış'}</th>
      <th title="Kurumlar arasında el değiştiren lotlardaki payı">Pay</th></tr>
      ${rows.map((r) => `<tr><td>${brokerLink(r.broker, r.name)}</td>
        <td><div class="sharebar"><i class="${dir > 0 ? 'pos' : 'neg'}" style="width:${Math.abs(Number(r.net_lots)) / max * 58}%;flex:none"></i><span class="num">${lots(Math.abs(Number(r.net_lots)))}</span></div></td>
        <td class="num ${dir > 0 ? 'up' : 'down'}">${money(Math.abs(Number(r.net_value)))}</td>
        <td class="num">${price(dir > 0 ? r.avg_buy : r.avg_sell)}</td><td class="num">${share(Number(r.net_share_pct), 0)}</td></tr>`).join('')}</table></div>`;
  };

  // The members that bought most and sold most over the stored history, their net lots added up day by day:
  // a line that climbs steadily is a member that kept buying, a step is one day's trade.
  function drawLeaders(lead) {
    const total = (m) => m.net.reduce((a, b) => a + b, 0);
    const strength = ['ff', 'a8', '66'];                    // the largest of each side is drawn strongest
    const pick = (dir, color) => lead.members.filter((m) => dir * total(m) > 0).slice(0, 3).map((m, i) => ({ m, color: color + strength[i] }));
    const sets = [...pick(1, css('--up')), ...pick(-1, css('--down'))];
    if (!sets.length) return;
    const running = (xs) => { let t = 0; return xs.map((x) => (t += x)); };
    document.getElementById('akd-legend').innerHTML = sets.map(({ m, color }) => `<span style="white-space:nowrap"><span class="line-key" style="background:${color}"></span>${esc(short(m.name, 24))} <span class="num ${total(m) > 0 ? 'up' : 'down'}">${total(m) > 0 ? '+' : '−'}${lots(Math.abs(total(m)))}</span></span>`).join('');
    chart('akd-chart', {
      type: 'line',
      data: { labels: lead.dates.map((x) => fdate(x)), datasets: sets.map(({ m, color }) => ({ label: m.name, data: running(m.net), borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: 0, pointHoverRadius: 3, tension: 0.12 })) },
      options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, displayColors: true, boxWidth: 8, boxHeight: 8, callbacks: { label: (c) => ` ${c.dataset.label}: ${lots(c.parsed.y)} lot` } } },
        scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 7, maxRotation: 0 } },
          y: { position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, ticks: { maxTicksLimit: 5, callback: (v) => lots(v) } } } },
    });
  }

  window.loadAkd = async function loadAkd(sym) {
    const card = document.getElementById('akd-card');
    if (!card) return;
    let d;
    try { d = await get(`/akd/${sym}`); } catch { card.remove(); return; }
    const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
    if (!card.isConnected || here !== sym) return;
    const t = d.totals, hist = d.history.slice(-8).reverse();
    const lead = d.leaders && d.leaders.dates.length > 2 ? d.leaders : null;
    card.querySelector('.hint').textContent = span(d.window);
    document.getElementById('akd').innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:14px">
        ${switcher('akd-win', d.windows)}<a href="#/akd" class="small" style="color:var(--accent-text)">Tüm piyasa →</a></div>
      <div class="stats" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:16px">
        <div class="stat"><div class="l">İşlem hacmi</div><div class="v num">${money(t.value)}</div><div class="d">${lots(t.lots)} lot · ${num(t.members, 0)} kurum</div></div>
        <div class="stat"><div class="l" title="Net alan kurumların, net satan kurumlardan aldığı lot">Kurumlar arasında el değiştiren</div><div class="v num">${share(t.net_pct)}</div><div class="d">${lots(t.net_lots)} lot · hacmin payı</div></div>
        <div class="stat"><div class="l">İlk 5 alıcının payı</div><div class="v num">${share(t.top5_buy_pct, 0)}</div><div class="d">el değiştiren lotlarda · ${num(t.net_buyers, 0)} kurum net alıcı</div></div>
        <div class="stat"><div class="l">İlk 5 satıcının payı</div><div class="v num">${share(t.top5_sell_pct, 0)}</div><div class="d">el değiştiren lotlarda · ${num(t.net_sellers, 0)} kurum net satıcı</div></div>
      </div>
      <div class="grid g-2" style="align-items:start">
        <div><div class="note" style="margin-bottom:6px;color:var(--text)">Net alan kurumlar</div>${side(d.buyers, 1)}</div>
        <div><div class="note" style="margin-bottom:6px;color:var(--text)">Net satan kurumlar</div>${side(d.sellers, -1)}</div>
      </div>
      ${lead ? `<div class="note" style="margin:18px 0 6px;color:var(--text)">Biriken net lot · son ${num(lead.dates.length, 0)} işlem gününde en çok alan ve en çok satan üçer kurum</div>
        <div id="akd-legend" class="note" style="display:flex;flex-wrap:wrap;gap:6px 16px;margin-bottom:8px"></div><div style="height:230px"><canvas id="akd-chart"></canvas></div>` : ''}
      ${hist.length > 1 ? `<div class="note" style="margin:16px 0 6px;color:var(--text)">Gün gün: en çok alan ve en çok satan kurum</div>
        <div class="tbl-wrap"><table class="tbl"><tr><th>Gün</th><th>Hacim</th><th title="Kurumlar arasında el değiştiren lotların hacme oranı">El değiştiren</th><th>En çok alan</th><th>Net alımı</th><th>En çok satan</th><th>Net satışı</th></tr>
        ${hist.map((x) => `<tr><td>${fdate(x.trade_date)}</td><td class="num">${money(Number(x.value))}</td><td class="num">${share(Number(x.net_lots) / Number(x.lots) * 100, 0)}</td>
          <td>${x.top_buyer ? brokerLink(x.top_buyer, x.top_buyer_name) : '–'}</td><td class="num up">${none(x.top_buyer_value) ? '–' : money(Number(x.top_buyer_value))}</td>
          <td>${x.top_seller ? brokerLink(x.top_seller, x.top_seller_name) : '–'}</td><td class="num down">${none(x.top_seller_value) ? '–' : money(Math.abs(Number(x.top_seller_value)))}</td></tr>`).join('')}</table></div>` : ''}
      <p class="note" style="margin:12px 0 0">${esc(d.note)} Takas kartı payların nerede durduğunu, bu kart o günlerde kimin alıp sattığını gösterir.</p>`;
    onSwitch('akd-win', () => window.loadAkd(sym));
    if (lead) drawLeaders(lead);
  };

  // ------------------------------------------------------------------ page: market-wide and one member
  window.pageAkd = async function pageAkd(v, arg) {
    if (arg === 'kurum') return pageMember(v, decodeURIComponent(location.hash.split('/')[3] || ''));
    v.innerHTML = `<div class="page-head"><div><h1>Aracı kurum dağılımı</h1><div class="sub">Hangi kurum hangi hisseyi aldı, hangisini sattı</div></div><div id="akd-head"></div></div><div id="akdp">${skel(420)}</div>`;
    let d;
    try { d = await get('/akd'); } catch (e) { $('#akdp').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (!d.ready) { $('#akdp').innerHTML = '<div class="empty">Aracı kurum dağılımı henüz yüklenmedi. Akşamki veri akışı çalışınca dolacak.</div>'; return; }
    $('#akd-head').innerHTML = switcher('akdp-win', d.windows);
    const pairs = (list, key) => (list.length ? `<div class="rows">${list.map((x) => `<a class="row" href="#/hisse/${esc(x.symbol)}"><span class="sym">${esc(x.symbol)}</span>
      <span class="name">${esc(short(x.name, 34))}</span>
      <span class="num small muted" title="Hissenin dönemdeki hacmine oranı">${share(Math.abs(Number(x.volume_pct)), 0)}</span>
      <span class="num ${dirCls(Number(x.net_value))}" style="width:104px;text-align:right">${key === 'pct' ? `${lots(Math.abs(Number(x.net_lots)))} lot` : money(Math.abs(Number(x.net_value)))}</span></a>`).join('')}</div>` : '<div class="empty">Veri yok</div>');
    const floor = money(d.min_daily_value);
    $('#akdp').innerHTML = `
      <div class="grid g-2">
        <div class="card reveal"><div class="card-head"><h2>En büyük net alımlar</h2><span class="hint">kurum · hacimdeki payı · net tutar</span></div>${pairs(d.bought)}</div>
        <div class="card reveal" style="animation-delay:.04s"><div class="card-head"><h2>En büyük net satışlar</h2><span class="hint">kurum · hacimdeki payı · net tutar</span></div>${pairs(d.sold)}</div>
        <div class="card reveal" style="animation-delay:.08s"><div class="card-head"><h2>Alımı tek kurumda toplanan hisseler</h2><span class="hint">kurumun net alımı ÷ hissenin hacmi</span></div>${pairs(d.one_buyer, 'pct')}</div>
        <div class="card reveal" style="animation-delay:.12s"><div class="card-head"><h2>Satışı tek kurumda toplanan hisseler</h2><span class="hint">kurumun net satışı ÷ hissenin hacmi</span></div>${pairs(d.one_seller, 'pct')}</div>
      </div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Kurumlar</h2><span class="hint">${span(d.window)} · ${num(d.stocks, 0)} hisse · toplam ${money(d.value)}</span></div>
        <div class="tbl-wrap"><table class="tbl"><tr><th>Kurum</th><th title="Dönemde işlem gören tutarın (alış + satış) içindeki payı">İşlem payı</th><th>Alış</th><th>Satış</th><th title="Alış eksi satış">Net</th><th>Hisse</th></tr>
          ${d.brokers.map((x) => `<tr><td><b>${brokerLink(x.broker, x.name)}</b></td><td class="num">${share(Number(x.share_pct))}</td><td class="num">${money(Number(x.buy_value))}</td>
            <td class="num">${money(Number(x.sell_value))}</td><td class="num ${dirCls(Number(x.net_value))}">${money(Number(x.net_value))}</td><td class="num">${num(x.stocks, 0)}</td></tr>`).join('')}</table></div></div>
      <div class="card reveal" style="margin-top:16px" id="akd-study"></div>
      <p class="note" style="margin:14px 2px 0">${esc(d.note)} "Tek kurumda toplanan" listeleri, dönemde günde ortalama ${floor} üzerinde işlem gören hisselerle sınırlıdır.
        Bir kurumun net alımı, o hisseyi kendi müşterileri arasında alıp satmasını içermez; yalnızca öteki kurumlardan aldığı fazlayı gösterir.</p>`;
    onSwitch('akdp-win', () => window.pageAkd(v));
    renderStudy();
  };

  // ------------------------------------------------------------------ the study: does a month's distribution say anything about the next one?
  const MEASURES = { top5_buy: 'İlk 5 net alıcının alımı ÷ hacim', top1_buy: 'En büyük net alıcının alımı ÷ hacim', top5_sell: 'İlk 5 net satıcının satışı ÷ hacim',
    turn_between: 'Kurumlar arasında el değiştiren lot ÷ hacim', breadth: 'Net alan − net satan kurum sayısı', buy_hhi: 'Net alımın yoğunlaşması',
    conc_gap: 'Alımın yoğunlaşması − satışın yoğunlaşması', bofa: 'Bank of America’nın net alımı ÷ hacim', foreign: 'Yabancı sermayeli kurumların net alımı ÷ hacim',
    retail: 'Midas’ın net alımı ÷ hacim', persist: 'Bu ayın ilk 5 alıcısının önceki aydaki neti', buy_price_gap: 'İlk 5 alıcının alış fiyatı ÷ ayın ortalama fiyatı',
    member_following: 'Kurumların net alımı, geçmiş isabetlerine göre ağırlıklı' };
  // raw: the measure against the next 20 sessions; held: the same with the month's own return and liquidity held fixed
  const verdict = (raw, held) => {
    const a = Math.abs(raw), c = none(held) ? a : Math.abs(held), same = none(held) || Math.sign(raw) === Math.sign(held);
    if (a >= 3 && c >= 3 && same) return ['anlamlı', raw > 0 ? 'pos' : 'neg'];
    if (a >= 3) return ['kontrolle zayıflıyor', 'acc'];
    if (c >= 3) return ['yalnızca kontrolle', 'acc'];
    return a >= 2 ? ['zayıf işaret', 'acc'] : ['etki yok', ''];
  };
  async function renderStudy() {
    const box = $('#akd-study');
    if (!box) return;
    let st;
    try { st = await api('/akd-study'); } catch { box.remove(); return; }
    const sig = (st.signals || []).filter((x) => x.f20 && !none(x.f20.ic) && !none(x.f20.t));
    if (!sig.length) { box.remove(); return; }
    const held = Object.fromEntries((st.with_controls || []).map((x) => [x.signal, x.t]));
    const rows = sig.map((x) => ({ ...x, held: held[x.signal], verdict: verdict(x.f20.t, held[x.signal]) }));
    // the walk-forward test has its own, shorter period: it needs two years of each member's record first
    const mf = st.member_following && st.member_following.f20 && !none(st.member_following.f20.t) ? st.member_following : null;
    if (mf) { const h = mf.with_controls ? mf.with_controls.t : null; rows.push({ ...mf, held: h, walk: true, verdict: verdict(mf.f20.t, h) }); }
    const solid = rows.filter((x) => x.verdict[0] === 'anlamlı').length;
    box.innerHTML = `<div class="card-head"><h2>Aracı kurum dağılımı getiriyi öngörüyor mu?</h2><span class="hint">${num(st.month_ends, 0)} ay sonu · ${fdate(st.from)} – ${fdate(st.to)} · sonraki 20 işlem günü</span></div>
      <div class="tbl-wrap"><table class="tbl"><tr><th>Ölçü (ayın toplamından)</th><th title="Ölçü ile sonraki getiri arasındaki sıra korelasyonu">İlişki</th><th>t</th><th>Aynı yönlü yıl</th>
        <th title="En yüksek beşte bir − en düşük beşte bir, sonraki 20 işlem günü">Üst − alt dilim</th><th title="Ayın kendi getirisi ve hissenin likiditesi sabit tutulduğunda ölçünün t değeri">Kontrollü t</th><th>Yorum</th></tr>
        ${rows.map((x) => `<tr><td>${esc(MEASURES[x.signal] || x.signal)}${x.walk ? ' <span class="muted">†</span>' : ''}</td><td class="num">${num(x.f20.ic, 3)}</td><td class="num">${num(x.f20.t, 1)}</td>
          <td class="num">${esc(x.f20.years_same_sign)}</td><td class="num ${dirCls(x.f20.q5_minus_q1)}">${pct(x.f20.q5_minus_q1, 1)}</td>
          <td class="num">${none(x.held) ? '–' : num(x.held, 1)}</td><td><span class="pill ${x.verdict[1]}">${x.verdict[0]}</span></td></tr>`).join('')}</table></div>
      <p class="note" style="margin:10px 0 0">Her ay sonunda o günün en çok işlem gören ${num(st.universe || 300, 0)} hissesi, ayın aracı kurum dağılımından çıkarılan ölçüye göre sıralandı;
        getiri, ayın son işlem gününden sonraki günün kapanışından ölçüldü. Ölçüler sonuçlar görülmeden önce belirlendi.
        ${rows.length} ölçü birden sınandığı için |t| 3'ün altındaki sonuçlar şansla açıklanabilir${solid ? `; ${solid} ölçü bu eşiği kontrollerle birlikte geçiyor` : '; bu eşiği kontrollerle birlikte geçen ölçü yok'}.
        Geçmişin sınamasıdır, gelecek için güvence değildir.</p>
      ${mf ? `<p class="note" style="margin:6px 0 0">† İleriye dönük sınama: her kurumun hissedeki net alımı, o kurumun net alımlarını o güne kadar getirinin ne ölçüde izlediğine göre ağırlıklandırıldı
        (en az iki yıllık geçmiş gerekir; ${num(mf.months, 0)} ay, ${fdate(mf.from)} – ${fdate(mf.to)}, ${num(mf.members_with_a_record, 0)} kurum). Hiçbir ayın ölçüsü o aydan sonrasını bilmez.</p>` : ''}`;
  }

  async function pageMember(v, code) {
    v.innerHTML = `<div class="page-head"><div><div class="muted small"><a href="#/akd">← Aracı kurum dağılımı</a></div><h1 id="am-name">${esc(code)}</h1><div class="sub" id="am-sub"></div></div><div id="am-head"></div></div><div id="am">${skel(380)}</div>`;
    let d;
    try { d = await get(`/akd/broker/${encodeURIComponent(code)}`); } catch (e) { $('#am').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    $('#am-name').textContent = d.broker.name;
    $('#am-sub').innerHTML = `${span(d.window)} · ${num(d.stocks, 0)} hissede işlem · <a href="#/takas/kurum/${encodeURIComponent(d.broker.code)}" style="color:var(--accent-text)">takastaki pozisyonları →</a>`;
    $('#am-head').innerHTML = switcher('am-win', d.windows);
    const table = (rows, dir) => (rows.length ? `<div class="tbl-wrap"><table class="tbl"><tr><th>Hisse</th><th>Şirket</th><th>Net tutar</th><th>Net lot</th>
      <th title="Kurumun net ${dir > 0 ? 'alımının' : 'satışının'} hissenin dönemdeki hacmine oranı">Hacimdeki payı</th><th title="Hissenin hacminde bu kurumun alış ve satışlarının payı">İşlem payı</th></tr>
      ${rows.map((x) => `<tr><td>${symLink(x.symbol)}</td><td class="muted small">${esc(short(cleanTitle(x.title || ''), 30))}</td>
        <td class="num ${dir > 0 ? 'up' : 'down'}">${money(Math.abs(Number(x.net_value)))}</td><td class="num">${lots(Math.abs(Number(x.net_lots)))}</td>
        <td class="num">${share(Math.abs(Number(x.volume_pct)))}</td><td class="num">${share(Number(x.share_pct))}</td></tr>`).join('')}</table></div>` : '<div class="empty">Yok</div>');
    $('#am').innerHTML = `
      <div class="stats" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:16px">
        <div class="stat"><div class="l">Alış</div><div class="v num">${money(d.buy_value)}</div><div class="d">dönemdeki pay alımları</div></div>
        <div class="stat"><div class="l">Satış</div><div class="v num">${money(d.sell_value)}</div><div class="d">dönemdeki pay satışları</div></div>
        <div class="stat"><div class="l">Net</div><div class="v num ${dirCls(d.net_value)}">${money(d.net_value)}</div><div class="d">alış eksi satış</div></div>
      </div>
      <div class="grid g-2" style="align-items:start">
        <div class="card reveal"><div class="card-head"><h2>En çok net aldıkları</h2><span class="hint">ilk ${d.bought.length}</span></div>${table(d.bought, 1)}</div>
        <div class="card reveal" style="animation-delay:.04s"><div class="card-head"><h2>En çok net sattıkları</h2><span class="hint">ilk ${d.sold.length}</span></div>${table(d.sold, -1)}</div>
      </div>
      <p class="note" style="margin:14px 2px 0">${esc(d.note)}</p>`;
    onSwitch('am-win', () => pageMember(v, code));
  }
})();
