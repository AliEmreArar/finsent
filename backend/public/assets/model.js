// FinSent: the model basket (walk-forward ranking model with its evidence) and custody ("takas")
// pages, plus the two cards they add to the stock page. Data comes ready from the pipeline.
'use strict';

(function () {
  const pp = (v, d = 1) => (v === null || v === undefined || isNaN(v) ? '–' : `${v > 0 ? '+' : ''}${num(v, d)} puan`);
  const share = (v, d = 1) => (v === null || v === undefined || isNaN(v) ? '–' : `%${num(v, d)}`);
  const delta = (v, d = 2) => (v === null || v === undefined || isNaN(v) || Math.abs(v) < 0.005 ? '<span class="muted">–</span>'
    : `<span class="num ${dirCls(v)}">${arrow(v)} ${num(Math.abs(v), d)}</span>`);
  const lots = (v) => {
    const a = Math.abs(v || 0);
    return a >= 1e9 ? `${num(v / 1e9, 2)} mr` : a >= 1e6 ? `${num(v / 1e6, 1)} mn` : a >= 1e3 ? `${num(v / 1e3, 0)} bin` : num(v, 0);
  };
  const KIND = { foreign: 'Yabancı saklama', fund: 'Fon', bank: 'Banka', broker: 'Aracı kurum', other: 'Diğer' };
  const quint = (r) => (r >= 0.8 ? ['en iyi beşte bir', 'pos'] : r >= 0.6 ? ['üst orta', ''] : r > 0.4 ? ['orta', ''] : r > 0.2 ? ['alt orta', ''] : ['en zayıf beşte bir', 'neg']);
  const C = () => ({ model: css('--accent'), universe: '#d8d6cf', index: '#8a8984' });
  // The record nobody could have fitted (alpha.live_record): the basket in force from the close it was taken at, and
  // every basket since the first was published, against the universe and BIST 100 over the same sessions. The page
  // leans on a backtest; this is the number that builds or breaks trust in it, so it stands above the table.
  function liveRecord(L) {
    if (!L || !L.chained) return '';
    const cur = L.current || L.chained, ch = L.chained, one = !L.current || ch.periods <= 1;
    const stat = (label, v, d) => `<div class="stat"><div class="l">${label}</div><div class="v num ${dirCls(v)}">${pct(v, 1)}</div><div class="d">${d}</div></div>`;
    // the gap of two returns, in points: '1,8%' would read as 1,8 per cent of the universe's result
    const gap = cur.basket !== null && cur.universe !== null ? cur.basket - cur.universe : null;
    return `<div class="stats" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:12px">
        ${stat(L.current ? 'Bu sepet' : `Yayından beri (${num(ch.periods, 0)} sepet)`, cur.basket, `${fdate(cur.from)} kapanışından beri · ${num(cur.sessions, 0)} işlem günü`)}
        ${stat(`Evren (eşit ağırlık)`, cur.universe, gap === null ? 'aynı günler' : `sepet ${num(Math.abs(gap) * 100, 1)} puan ${gap >= 0 ? 'önde' : 'geride'}`)}
        ${stat('BIST 100', cur.index, 'aynı günler')}</div>
      ${one ? '' : `<p class="note" style="margin:0 0 10px">Yayından beri (${fdate(ch.from)}, ${num(ch.periods, 0)} sepet, zincirleme): sepet
        <b class="${dirCls(ch.basket)}">${pct(ch.basket, 1)}</b> · evren ${pct(ch.universe, 1)} · BIST 100 ${pct(ch.index, 1)}</p>`}
      <p class="note" style="margin:0 0 12px">Bu, sepet yayımlandıktan sonraki sonuçtur; yukarıdaki geçmiş sınamasından ayrıdır. Sepet, seçildiği günün ertesindeki
        kapanışta alınmış sayılır; maliyet ve tavan/taban kilitleri dahildir. Birkaç haftalık sonuç tek başına bir şey kanıtlamaz.</p>`;
  }
  // Fund-share bands of the custody study (scripts/takas_overlay_lab.py), lowest first
  const BANDS = ['yok', '%0–1', '%1–3', '%3–7', '%7–15', '%15–30', "%30'un üzeri"];
  const PENSION_BANDS = ['yok', '%0–0,5', '%0,5–2', '%2–5', "%5'in üzeri"];
  const yuzde = (v, d = 1) => `%${num(Math.abs(v) * 100, d)}`;      // a size inside a sentence: the wording carries the direction
  const fundCell = (x) => {
    if (x.fund_pct === null || x.fund_pct === undefined) return '<span class="muted">–</span>';
    const flag = x.fund_flag === 'dense' ? ' <span class="pill acc" title="Takasının %30\'dan fazlası yatırım fonlarında: ortalaması iyi, sert düşüşlerde en çok kaybeden grup">yoğun</span>'
      : x.fund_flag === 'low' ? ' <span class="pill neg" title="Fonlarda neredeyse hiç yok: bu gruptaki hisseler geçmişte geride kaldı">düşük</span>' : '';
    return `<span class="num">${share(x.fund_pct)}</span>${flag}`;
  };

  // ------------------------------------------------------------------ page: model basket
  window.pageModel = async function pageModel(v) {
    v.innerHTML = `<div class="page-head"><div><h1>Model sepeti</h1>
      <div class="sub">En çok işlem gören hisseler arasında, önümüzdeki bir ayda evrenin önünde kalması en olası olanlar · geçmiş sınamasıyla birlikte</div></div></div>
      <div id="mb">${skel(420)}</div>`;
    // the answer can come after the user has moved on: then the header and the chart are another page's
    const page = Live.page;
    let d;
    try { d = await api('/model-basket'); } catch (e) { if (page === Live.page) $('#mb').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (page !== Live.page) return;
    const b = d.backtest, r = d.rules, s = d.signal, c1 = r.cost_bps_per_side[0], c2 = r.cost_bps_per_side[1];
    $('#asof').textContent = `Son işlem günü: ${fdate(d.as_of)}`;
    const yearRows = b.by_year.map((y) => `<tr><td>${y.year}</td><td class="num ${dirCls(y.strategy)}">${pct(y.strategy, 0)}</td>
      <td class="num ${dirCls(y.bench)}">${pct(y.bench, 0)}</td><td class="num ${dirCls(y.excess)}" style="white-space:nowrap"><b>${arrow(y.excess)} ${pct(Math.abs(y.excess), 1, false)}</b></td></tr>`).join('');
    const qMax = Math.max(...b.quintiles.map((x) => Math.abs(x))) || 1;
    const table = (rows, sinceCol) => `<div class="tbl-wrap"><table class="tbl"><tr><th>Hisse</th><th class="m-hide">Şirket</th><th title="Sepetin seçildiği gün, evrendeki sırası (100 = en iyi)">Skor sırası</th>
      <th title="Son kapanışa göre sırası">Bugün</th>${sinceCol ? '<th title="Sinyal günündeki kapanıştan beri (sepet bir sonraki günün kapanışında alınır)">Sinyalden beri</th>' : '<th>Son 20 gün</th>'}<th class="m-hide" title="Evren içinde oynaklık sırası (düşük = sakin)">Oynaklık</th>
      <th class="m-hide" title="52 haftalık zirveye yakınlık sırası">Zirveye yakınlık</th><th title="Takasta emeklilik ve yatırım fonlarının payı. Bilgi amaçlıdır; sepetin seçiminde kullanılmaz">Fon payı</th><th class="m-hide">Günlük işlem</th></tr>
      ${rows.map((x) => `<tr><td>${symLink(x.symbol)}</td><td class="muted small m-hide">${esc(cleanTitle(x.title || '').slice(0, 34))}</td>
        <td class="num">${num(x.score_pct * 100, 0)}</td><td class="num">${x.score_pct_today === null ? '–' : num(x.score_pct_today * 100, 0)}</td>
        <td>${sinceCol ? (x.since_signal === null ? '<span class="muted">–</span>' : chg(x.since_signal, 1)) : chg(x.ret_20, 1)}</td>
        <td class="num m-hide">${x.vol_pct === null ? '–' : num(x.vol_pct * 100, 0)}</td><td class="num m-hide">${x.near_high_pct === null ? '–' : num(x.near_high_pct * 100, 0)}</td>
        <td style="white-space:nowrap">${fundCell(x)}</td><td class="num m-hide">${money(x.traded_value)}</td></tr>`).join('')}</table></div>`;

    $('#mb').innerHTML = `
      <div class="stats reveal" style="grid-template-columns:repeat(4,minmax(0,1fr))">
        <div class="stat"><div class="l">Evrenin üzerinde, yıllık</div><div class="v num ${dirCls(b.excess)}">${pct(b.excess, 1)}</div>
          <div class="d">işlem başına %${num(c1 / 100, 2)} maliyetle · %${num(c2 / 100, 2)} ile ${pct(b.excess_high_cost, 1)}</div></div>
        <div class="stat"><div class="l">Önde kapattığı yıl</div><div class="v num">${b.years_ahead} / ${b.years_total}</div>
          <div class="d">${fdate(b.from)} – ${fdate(b.to)}</div></div>
        <div class="stat"><div class="l">En büyük düşüş</div><div class="v num down">${pct(b.max_drawdown, 0)}</div>
          <div class="d">evrenin kendisi ${pct(b.universe_max_drawdown, 0)}</div></div>
        <div class="stat"><div class="l">Dolar bazında, yıllık</div><div class="v num ${dirCls(b.usd_cagr.strategy)}">${pct(b.usd_cagr.strategy, 1)}</div>
          <div class="d">evren ${pct(b.usd_cagr.universe, 1)} · BIST 100 ${pct(b.usd_cagr.index, 1)}</div></div>
      </div>
      <div class="grid g-hero" style="margin-top:16px">
        <div class="card reveal col"><div class="card-head"><h2>Geçmiş sınaması</h2><span class="hint">${fdate(b.from)} – ${fdate(b.to)} · maliyet sonrası · 100 = başlangıç</span></div>
          <div class="chart-legend" style="position:static;margin-bottom:10px" id="mb-legend"></div>
          <div class="chart-fill" style="min-height:300px"><canvas id="mb-chart"></canvas></div>
          <p class="note" style="margin:10px 0 0">100 ile başlayan logaritmik ölçek, lira bazında. Sepet: her ${r.hold_sessions} işlem gününde bir, skoru en yüksek ${r.basket} hisse, eşit ağırlık.
            Model her yıl yalnızca o yıldan önceki veriyle eğitildi; işlemler sinyalden bir gün sonraki kapanışta, maliyet düşülerek yapıldı.
            Evren: o gün en çok işlem gören ${r.universe_top} hisse, eşit ağırlık, aynı maliyetle.</p></div>
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Yıl yıl</h2><span class="hint">sepet · evren · fark</span></div>
          <table class="tbl"><tr><th>Yıl</th><th>Sepet</th><th>Evren</th><th>Fark</th></tr>${yearRows}</table></div>
      </div>
      <div class="grid g-2" style="margin-top:16px">
        <div class="card reveal"><div class="card-head"><h2>Skor ne kadar ayırt ediyor?</h2><span class="hint">sonraki ${r.hold_sessions} işlem günü, evrene göre</span></div>
          <div class="qbars">${b.quintiles.map((x, i) => `<div class="qbar"><span class="ql">${['En düşük skor', '2. dilim', '3. dilim', '4. dilim', 'En yüksek skor'][i]}</span>
            <span class="qt"><i class="${x >= 0 ? 'pos' : 'neg'}" style="width:${Math.abs(x) / qMax * 50}%;${x >= 0 ? 'left:50%' : `right:50%`}"></i></span>
            <span class="num ${dirCls(x)}">${pct(x, 2)}</span></div>`).join('')}</div>
          <p class="note" style="margin:12px 0 0">Hisseler skora göre beş eşit dilime ayrıldı. Ayrım en çok alt uçta: modelin asıl becerisi <b style="color:var(--text)">uzak durulacak hisseleri</b> bulmak.
            Düşük skorlular tipik olarak oynak, yakın zamanda tavan yapmış ve zirvesinden uzak hisseler. Yüksek skorlular ortalamada daha sakin olanlar; ama tek bir dönemin sepeti bu ortalamadan sapabilir.</p></div>
        <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Sınırları</h2><span class="hint">okumadan güvenme</span></div>
          <ul class="clean">
            <li>Bu bir geçmiş sınaması. İleride aynı farkın oluşacağının garantisi yok.</li>
            <li>Sepet bir hisse portföyü: piyasa düşerken o da düştü (en kötü dönemde ${pct(b.max_drawdown, 0)}).</li>
            <li>Fark, en çok işlem gören 100 hissede belirgin biçimde küçülüyor; asıl katkı 100–200. sıradaki hisselerden geliyor. Büyük tutarlarda alım-satım farkı (makas) bu avantajı yer.</li>
            <li>2017–2019'da fark küçüktü; etki 2020 sonrasında güçlendi. Rejim değişirse zayıflayabilir.</li>
            <li>Farkın büyüklüğü modele bağlı: başka model ayarlarıyla yılda +%4 ile +%13 arasında çıktı (aşağıdaki tablo).</li>
            <li>Geçmiş veri bugün hâlâ işlem gören hisselerden oluşuyor; borsadan çıkanlar yok.</li>
            <li>Tek bir başlangıç günü şansa bağlıdır; sınama ${r.hold_sessions} farklı başlangıç gününün ortalamasıdır.</li>
          </ul></div>
      </div>
      ${extraCards(d)}
      <div class="card reveal" style="margin-top:16px"><div class="card-head" style="flex-wrap:wrap"><h2>Yürürlükteki sepet</h2>
          <span class="hint">${s.pending ? `${fdate(s.date)} akşamı seçildi · bir sonraki işlem gününün kapanışında geçerli olur`
            : `${fdate(s.date)} kapanışındaki skorlarla seçildi · ${fdate(s.tradable_from)} kapanışından itibaren geçerli`}
            · sonraki yenileme ${s.next_is_estimate ? 'yaklaşık ' : ''}${fdate(s.next_date)} (${s.sessions_left} işlem günü)</span></div>
        ${d.entered.length || d.left.length ? `<div class="chips" style="margin-bottom:12px">
          ${d.entered.map((x) => `<a class="pill pos" href="#/hisse/${esc(x)}" title="Sepete girdi">+ ${esc(x)}</a>`).join('')}
          ${d.left.map((x) => `<a class="pill" href="#/hisse/${esc(x)}" title="Sepetten çıktı">− ${esc(x)}</a>`).join('')}</div>` : ''}
        ${liveRecord(d.live)}
        ${table(d.basket, true)}
        <div class="toolbar" style="margin:14px 0 0;align-items:center" id="mb-follow"></div>
        <p class="note" style="margin:10px 0 0">${esc(d.disclaimer)}</p>
        ${d.basket.some((x) => x.fund_pct !== null && x.fund_pct !== undefined) ? `<p class="note" style="margin:6px 0 0">Fon payı takas verisinden gelir ve sepetin seçiminde kullanılmaz.
          Fonlarda neredeyse hiç olmayan hisseler geçmişte geride kaldı; takasının %30'dan fazlası fonlarda olanlar ise sert düşüşte en çok kaybedenler oldu.
          <a href="#/takas" style="color:var(--accent-text)">Çalışma →</a></p>` : ''}</div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Modelin bugün uzak durduğu hisseler</h2>
        <span class="hint">evrendeki en düşük ${d.avoid.length} skor · ${fdate(d.as_of)}</span></div>
        ${table(d.avoid, false)}
        <p class="note" style="margin:10px 0 0">Geçmişte en düşük skorlu beşte birlik dilim, sonraki ${r.hold_sessions} işlem gününde evrenin ortalama
          <b class="down">${pct(b.quintiles[0], 1)}</b> gerisinde kaldı. Ortalama bir eğilimdir; tek tek hisseler için hüküm değildir.</p></div>`;

    const col = C();
    const sets = [['Model sepeti', b.curve.strategy, col.model, 2, []], [`Evren (${r.universe_top} hisse)`, b.curve.universe, col.universe, 1.4, []], ['BIST 100', b.curve.index, col.index, 1.2, [4, 3]]];
    $('#mb-legend').innerHTML = sets.map(([l, data, c, , dash]) => `<span><i class="line-key${dash.length ? ' dashed' : ''}" style="background:${c}"></i>${esc(l)} <b class="num">${num(data.at(-1) * 100, 0)}</b></span>`).join('');
    chart('mb-chart', {
      type: 'line',
      data: { labels: b.curve.dates, datasets: sets.map(([label, data, c, w, dash]) => ({ label, data: data.map((x) => x * 100), borderColor: c, borderWidth: w, borderDash: dash, pointRadius: 0, pointHoverRadius: 3, fill: false, tension: 0 })) },
      options: { maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false }, onResize: fitDates(8),
        plugins: { legend: { display: false }, tooltip: { ...tooltip, displayColors: true, boxWidth: 8, boxHeight: 2,
          callbacks: { title: (it) => fdate(it[0].label), label: (c) => ` ${c.dataset.label}: ${num(c.parsed.y, 0)}` } } },
        scales: { x: { grid: { display: false }, ticks: dateTicks('mb-chart', 8, { callback(v) { return String(this.getLabelForValue(v)).slice(0, 4); } }) },
          y: { type: 'logarithmic', position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, afterBuildTicks: thinLogTicks, ticks: { callback: (x) => num(x, 0) } } } },
    });
    renderFollowers(d);
  };

  // Two cards that depend on optional payload fields: how much the result depends on the model,
  // and the simple trend rules on BIST 100 as an optional market filter.
  function extraCards(d) {
    const sv = d.sensitivity, mf = d.market_filter;
    if (!sv && !mf) return '';
    const sens = sv ? `<div class="card reveal"><div class="card-head"><h2>Model ayarı değişince</h2><span class="hint">aynı sınama, başka modeller</span></div>
        <table class="tbl"><tr><th>Model</th><th>Evren üstü, yıllık</th><th>t</th><th>Önde yıl</th></tr>
        ${sv.variants.map((x) => `<tr><td>${esc(x.name)}</td><td class="num">${x.excess !== undefined ? pct(x.excess, 1) : `${pct(x.excess_low, 1)} … ${pct(x.excess_high, 1)}`}</td>
          <td class="num">${num(x.t, 1)}</td><td class="num">${x.years_ahead} / ${d.backtest.years_total}</td></tr>`).join('')}</table>
        <p class="note" style="margin:10px 0 0">Sepetin evren üstü farkı modele göre <b style="color:var(--text)">${pct(Math.min(...sv.variants.map((x) => x.excess ?? x.excess_low)), 0)} ile ${pct(Math.max(...sv.variants.map((x) => x.excess ?? x.excess_high)), 0)}</b> arasında değişti.
          Bütün modellerde aynı kalan şey alt uç: en düşük skorlu beşte bir, 20 işlem gününde evrenin %${num(Math.abs(sv.bottom_quintile_high) * 100, 1)} – %${num(Math.abs(sv.bottom_quintile_low) * 100, 1)} gerisinde kaldı.</p></div>` : '';
    const bt = mf?.backtest, k = mf ? mf.rules.filter((x) => x.long).length : 0;
    const filt = mf ? `<div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Piyasa filtresi</h2><span class="hint">isteğe bağlı · otomatik uygulanmaz</span></div>
        <div class="chips" style="margin-bottom:10px">${mf.rules.map((x) => `<span class="pill ${x.long ? 'pos' : ''}" title="BIST 100 üzerinde tek parametreli trend kuralı">${x.long ? '▲' : '•'} ${esc(x.name)} ${x.long ? 'alımda' : 'nakitte'}</span>`).join('')}</div>
        <p style="margin:0 0 10px;color:var(--text-2)">Bugün ${mf.rules.length} kuraldan <b style="color:var(--text)">${k}</b> tanesi alımda: filtre uygulansaydı sepetin <b style="color:var(--text)">%${num(mf.exposure_today * 100, 0)}</b> kadarı yatırımda, kalanı nakitte olurdu.</p>
        <table class="tbl"><tr><th></th><th>En büyük düşüş</th><th title="Nakdin hiç getirmediği varsayımıyla">Yıllık (nakit getirisiz)</th><th>Yatırımda</th></tr>
          <tr><td>Sepet, her zaman yatırımda</td><td class="num down">${pct(bt.basket_max_drawdown, 0)}</td><td class="num">${pct(bt.basket_cagr, 1)}</td><td class="num">%100</td></tr>
          <tr><td>Sepet + filtre</td><td class="num down">${pct(bt.max_drawdown, 0)}</td><td class="num">${pct(bt.cagr_no_cash, 1)}</td><td class="num">%${num(bt.avg_exposure * 100, 0)}</td></tr></table>
        <p class="note" style="margin:10px 0 0">Dört basit trend kuralı (BIST 100 üzerinde), sermaye aralarında eşit bölünmüş: kaç kural alımdaysa sepetin o kadarı yatırımda.
          Düşüşü yaklaşık yarıya indirdi; karşılığında nakitte beklenen sürenin getirisinden vazgeçilir (nakit faiz getiriyorsa fark kapanır).
          Kuralların endeksi <i>zamanlama</i> becerisi kanıtlanmış değil: etki esas olarak daha az süre riskte kalmaktan geliyor.</p></div>` : '';
    return `<div class="grid g-2" style="margin-top:16px">${sens}${filt}</div>`;
  }

  // when the followers are traded: on the always-on copy by the server's evening job, at home by the evening data flow
  const followWhen = () => (window.finsentMe && window.finsentMe().shared ? 'iş günleri 20:15 dolayında' : 'bu kopyada akşamki veri akışı çalıştığında');

  function renderFollowers(d) {
    const box = $('#mb-follow');
    const links = (d.followers || []).map((f) => `<a class="pill acc" href="#/portfoy/${f.id}">${esc(f.name)} →</a>`).join('');
    box.innerHTML = `${links ? `<span class="muted small">Bu sepeti izleyen sanal portföy:</span>${links}` : ''}
      <button class="btn${links ? '' : ' primary'}" id="mb-new">Sepeti izleyen sanal portföy oluştur</button>
      <span class="muted small" style="flex:1;min-width:220px">Sanal parayla çalışır. Sepet her yenilendiğinde emirler, sinyalden sonraki ilk işlem gününün akşamında (${followWhen()}) o günün kapanış fiyatıyla otomatik verilir.
        Sepeti sonradan izlemeye başlayan portföy, izleyen ilk akşam yürürlükteki sepete getirilir. Gerçek emir gönderilmez.</span>`;
    $('#mb-new').onclick = async () => {
      const cash = Number(prompt('Başlangıç sanal bakiyesi (₺)?', '100000'));
      if (!(cash >= 1000)) { if (cash) toast('En az 1.000 ₺'); return; }
      try {
        const { id } = await api('/paper', { method: 'POST', body: JSON.stringify({ name: 'Model sepeti', initial_cash: cash, fee_bps: 15, model_basket: true }) });
        toast(`Sanal portföy oluşturuldu; ilk emirler ${followWhen()} verilecek`);
        location.hash = `#/portfoy/${id}`;
      } catch (e) { toast(e.message); }
    };
  }

  // ------------------------------------------------------------------ stock page: the model basket's rank
  // A card of its own, under the forecast: the basket (alpha.py, the paper portfolio follows it) ranks the most traded
  // stocks for its own holding period, the forecast (forecast3.py) ranks all stocks. Two models and two universes can
  // disagree; shown in one card the second read as a second, conflicting forecast. Its words describe the basket
  // ("sepet dışı" .. "sepete yakın"), not a buy or avoid verdict.
  window.loadModelRank = async function loadModelRank(sym) {
    const box = document.getElementById('fc-model'), card = document.getElementById('mb-card');
    if (!box || !card) return;
    let m;
    try { m = await api(`/model-score/${sym}`); } catch { card.remove(); return; }
    const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
    if (!box.isConnected || here !== sym) return;
    if (!m.in_universe) { card.remove(); return; }
    card.hidden = false;
    // the rank is of a close, like the forecast: its day is named, and past a few sessions it is not shown as today's (app.js: fcAge)
    const when = fcAge(m.as_of, m.last_day);
    if (when.old) {
      box.innerHTML = `<div class="fc-old"><b>Model sepeti sıralaması güncel değil.</b> Son sıralama ${fdate(when.asOf)} kapanışından hesaplandı; o günden beri ${when.age} iş günü geçti.
        Eskimiş sırayı bugünün sırası gibi göstermiyoruz: yeni sıralama hesaplandığında burada görünür.</div>`;
      return;
    }
    const [word, cls] = quint(m.rank_pct);
    const q = m.quintiles ? m.quintiles[Math.min(4, Math.floor(m.rank_pct * 5))] : null;
    box.innerHTML = `<div class="fc-model">
      <div><div class="note">Sepet sıralaması · en çok işlem gören ${m.universe} hisse, ${m.hold_sessions} işlem günü elde tutma · ${when.age ? `<b style="color:var(--accent-text)">${fdate(when.asOf)} kapanışı, ${when.age} iş günü önce</b>` : `${fdate(when.asOf)} kapanışı`}</div>
        <div style="margin-top:4px"><b class="num" style="font-size:18px">${num(m.rank_pct * 100, 0)}</b><span class="muted small"> / 100</span>
          <span class="pill ${cls}" style="margin-left:8px">${word}</span>${m.in_basket ? '<span class="pill acc" style="margin-left:6px">yürürlükteki sepette</span>' : ''}</div></div>
      <div style="flex:1;min-width:160px"><div class="range-bar"><i style="left:${m.rank_pct * 100}%"></i></div>
        <div class="legend-row" style="justify-content:space-between;font-size:11px"><span>sepet dışı</span><span>sepete yakın</span></div></div>
      <div class="note" style="max-width:340px">${q === null ? '' : `Geçmişte bu dilimdeki hisseler sonraki ${m.hold_sessions} işlem gününde evrenin ortalama <b class="${dirCls(q)}">${pct(q, 1)}</b> ${q >= 0 ? 'önünde' : 'gerisinde'} kaldı.`}</div></div>
      <p class="note" style="margin:0">"Sırada ne olabilir?" kartındaki sıralamadan farklı bir model ve hisse evreni: ikisi farklı sonuç verebilir, bu normaldir.</p>`;
  };

  // ------------------------------------------------------------------ stock page: takas card
  window.loadTakas = async function loadTakas(sym) {
    const card = document.getElementById('tk-card');
    if (!card) return;
    let t;
    try { t = await api(`/takas/${sym}`); } catch { card.remove(); return; }
    const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
    if (!card.isConnected || here !== sym) return;
    const s = t.summary, top = t.holders.slice(0, 12), rest = t.holders.slice(12);
    const restShare = rest.reduce((a, h) => a + Number(h.share_pct || 0), 0);
    const maxShare = Math.max(...top.map((h) => Number(h.share_pct || 0)), 1);
    const hist = t.history.filter((x) => x.foreign_pct !== null);
    card.querySelector('.hint').textContent = `${fdate(t.as_of)} · saklamadaki lotların yüzdesi`;
    $('#tk').innerHTML = `
      <div class="stats" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:16px">
        <div class="stat"><div class="l">Yabancı saklama payı</div><div class="v num">${share(s.foreign_pct)}</div><div class="d">1 ayda ${delta(s.foreign_m1)} puan · 3 ayda ${delta(s.foreign_q3)}</div></div>
        <div class="stat"><div class="l">Fon payı</div><div class="v num">${share(s.fund_pct)}</div><div class="d">emeklilik ve yatırım fonları · 1 ayda ${delta(s.fund_m1)}</div></div>
        <div class="stat"><div class="l">En büyük 5 kurum</div><div class="v num">${share(s.top5_pct)}</div><div class="d">bir ay önceki ilk 5'in değişimi ${delta(s.top5_m1)}</div></div>
        <div class="stat"><div class="l">Pozisyonu olan kurum</div><div class="v num">${num(s.holders, 0)}</div><div class="d">1 ayda artıran ${num(s.buyers_m1, 0)} · azaltan ${num(s.sellers_m1, 0)}</div></div>
      </div>${fundNote(t.fund_lines)}
      <div class="grid ${hist.length >= 3 ? 'g-hero' : ''}">
        <div class="tbl-wrap"><table class="tbl tk-tbl"><tr><th>Kurum</th><th style="width:34%">Pay</th><th title="Saklamadaki lotların yüzde puanı olarak değişim">1 gün</th><th>1 hafta</th><th>1 ay</th><th>3 ay</th></tr>
          ${top.map((h) => `<tr><td class="wrap"><a href="#/takas/kurum/${encodeURIComponent(h.broker)}"><b>${esc(h.name)}</b></a>${h.kind !== 'broker' ? ` <span class="muted small">${esc(KIND[h.kind] || '')}</span>` : ''}</td>
            <td><div class="sharebar"><i style="width:${Number(h.share_pct) / maxShare * 100}%"></i><span class="num">${share(Number(h.share_pct), 1)}</span></div></td>
            <td>${delta(h.d1_pp)}</td><td>${delta(h.w1_pp)}</td><td>${delta(h.m1_pp)}</td><td>${delta(h.q3_pp)}</td></tr>`).join('')}
          ${rest.length ? `<tr><td class="muted">Diğer ${rest.length} kurum</td><td><div class="sharebar"><i style="width:${restShare / maxShare * 100}%;opacity:.45"></i><span class="num">${share(restShare, 1)}</span></div></td><td colspan="4"></td></tr>` : ''}
        </table></div>
        <div class="col">${hist.length >= 3 ? `<div class="note" style="margin-bottom:6px">Yabancı saklama payı (%) · ${fdate(hist[0].trade_date)} – ${fdate(hist.at(-1).trade_date)}</div><div class="chart-fill" style="min-height:200px"><canvas id="tk-chart"></canvas></div>` : ''}
          <p class="note" style="margin:10px 0 0">${esc(t.note)} Değişimler, o kurumun elindeki lotun toplam saklamaya oranındaki puan farkıdır.
            <a href="#/takas" style="color:var(--accent-text)">Tüm piyasa →</a></p></div>
      </div>`;
    if (hist.length >= 3) lineChart('tk-chart', hist.map((x) => fdate(x.trade_date)), hist.map((x) => Number(x.foreign_pct)), css('--accent'), { d: 1 });
  };

  // What the stock's place in the fund-share study has meant so far (GET /takas/{sym} -> fund_lines).
  // The most telling fact comes first: dense investment-fund holding, then hardly any fund, then pension funds.
  function fundNote(lines) {
    const inv = lines && lines.investment, pen = lines && lines.pension, all = lines && lines.fund;
    if (!inv || !pen || !all) return '';
    const side = (b) => `sonraki 20 işlem gününde o ayın ortalamasının <b class="${dirCls(b.mean)}">${yuzde(b.mean)}</b> ${b.mean >= 0 ? 'önünde' : 'gerisinde'} kaldı`;
    const crash = (b) => (b.mean_crash === null || b.mean_crash === undefined ? ''
      : ` Eylül–Ekim 2026 düşüşünde bu grup ortalamanın ${yuzde(b.mean_crash, 0)} ${b.mean_crash >= 0 ? 'önünde' : 'gerisinde'} kaldı.`);
    const among = 'en çok işlem gören 300 hisse içinde';      // the study's universe: the bands say nothing measured about smaller stocks
    let text = '';
    if (inv.index === inv.of - 1) {
      text = `Takasın ${share(inv.pct)} kadarı yatırım fonlarında. 2021'den beri, ${among} payı %30'u aşanlar ${side(inv)}; ama bir ayda %30'dan fazla değer kaybetme sıklığı 2026 Ağustos'undan önce de ${yuzde(inv.lost_30_before)} idi`
        + `${inv.others_lost_30_before ? ` (ötekilerde ${yuzde(inv.others_lost_30_before)})` : ''}.${crash(inv)}`;
    } else if (all.index <= 1) {
      text = `Fonlar bu hisseyi neredeyse hiç tutmuyor (takasın ${share(all.pct)} kadarı). 2021'den beri, ${among} böyle olanlar ${side(all)}.`;
    } else if (pen.index === pen.of - 1) {
      text = `Emeklilik fonları takasın ${share(pen.pct)} kadarını tutuyor. 2021'den beri, ${among} böyle olanlarda bir ayda %30'dan fazla değer kaybı 2026 Ağustos'undan önce ${yuzde(pen.lost_30_before)} sıklıkla görüldü`
        + `${pen.others_lost_30_before ? ` (ötekilerde ${yuzde(pen.others_lost_30_before)})` : ''}.${crash(pen)}`;
    } else if (Math.abs(all.t) >= 2) {
      text = `Fon payı ${BANDS[all.index] || ''} bandında. 2021'den beri, ${among} bu banttakiler ${side(all)}.`;
    }
    return text ? `<p class="note" style="margin:-4px 0 16px">${text} Geçmişe dönük bir gözlemdir, öneri değildir. <a href="#/takas" style="color:var(--accent-text)">Çalışma →</a></p>` : '';
  }

  // ------------------------------------------------------------------ page: takas (market-wide and one holder)
  window.pageTakas = async function pageTakas(v, arg) {
    if (arg === 'kurum') return pageBroker(v, decodeURIComponent(location.hash.split('/')[3] || ''));
    v.innerHTML = `<div class="page-head"><div><h1>Takas</h1><div class="sub">Hisseler hangi kurumlarda duruyor; kim topluyor, kim azaltıyor<span id="tk-day"></span></div></div></div><div id="tkp">${skel(420)}</div>`;
    const page = Live.page;
    let d;
    try { d = await api('/takas'); } catch (e) { if (page === Live.page) $('#tkp').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (page !== Live.page) return;
    if (!d.ready) { $('#tkp').innerHTML = '<div class="empty">Takas verisi henüz yüklenmedi. Akşamki veri akışı çalışınca dolacak.</div>'; return; }
    // `sign`: a list of risers holds rises only and a list of fallers falls only (with few symbols loaded the answer's
    // "bottom five" can be the same rising stock as its "top five")
    const rows = (all, key, sign, none, d2 = 2) => {
      const list = (all || []).filter((x) => Number(x[key]) * sign > 0);
      return list.length ? `<div class="rows">${list.map((x) => `<a class="row" href="#/hisse/${esc(x.symbol)}"><span class="sym">${esc(x.symbol)}</span>
      <span class="name">${esc(cleanTitle(x.title || ''))}</span><span class="num small muted" title="Yabancı saklama payı">${share(Number(x.foreign_pct), 1)}</span>
      <span style="width:84px;text-align:right">${delta(Number(x[key]), d2)}</span></a>`).join('')}</div>` : `<div class="empty">${none}</div>`;
    };
    const brokers = d.brokers.slice(0, 40);
    // custody is published a session after trading: the date every list below is of, where it is read before them
    $('#tk-day').textContent = ` · ${fdate(d.as_of)} takası`;
    $('#asof').textContent = `Takas: ${fdate(d.as_of)}`;
    $('#tkp').innerHTML = `
      <div class="grid g-4">
        <div class="card reveal"><div class="card-head"><h2>Yabancı saklama payı en çok artanlar</h2><span class="hint">1 ayda, puan</span></div>${rows(d.foreign_up, 'foreign_m1', 1, 'Bu dönemde payı artan yok')}</div>
        <div class="card reveal" style="animation-delay:.04s"><div class="card-head"><h2>Yabancı saklama payı en çok azalanlar</h2><span class="hint">1 ayda, puan</span></div>${rows(d.foreign_down, 'foreign_m1', -1, 'Bu dönemde payı azalan yok')}</div>
        <div class="card reveal" style="animation-delay:.08s"><div class="card-head"><h2>Büyük kurumlarda toplananlar</h2><span class="hint">bir ay önceki ilk 5 kurumun pay değişimi</span></div>${rows(d.concentrating, 'top5_m1', 1, 'Bu dönemde toplanan yok')}</div>
        <div class="card reveal" style="animation-delay:.12s"><div class="card-head"><h2>Büyük kurumlardan dağılanlar</h2><span class="hint">bir ay önceki ilk 5 kurumun pay değişimi</span></div>${rows(d.dispersing, 'top5_m1', -1, 'Bu dönemde dağılan yok')}</div>
      </div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Kurumlar</h2><span class="hint">en güncel takas · ${fdate(d.as_of)} · ${d.stocks} hisse</span></div>
        <div class="tbl-wrap scroll"><table class="tbl"><tr><th>Kurum</th><th>Tür</th><th>Saklamadaki değer</th><th title="Lot değişimi × fiyat">1 hafta net</th><th>1 ay net</th><th>Hisse</th></tr>
          ${brokers.map((x) => `<tr><td class="wrap"><a href="#/takas/kurum/${encodeURIComponent(x.broker)}"><b>${esc(x.name)}</b></a></td><td class="muted small">${esc(KIND[x.kind] || '')}</td>
            <td class="num">${money(Number(x.value))}</td><td class="num ${dirCls(Number(x.net_w1))}">${money(Number(x.net_w1))}</td>
            <td class="num ${dirCls(Number(x.net_m1))}">${money(Number(x.net_m1))}</td><td class="num">${num(x.stocks, 0)}</td></tr>`).join('')}</table></div>
        <p class="note" style="margin:10px 0 0">Net değişim, kurumun elindeki lot farkının bugünkü fiyatla çarpımıdır; virman ve bedelsiz gibi hareketleri de içerir, alım-satım tutarı değildir.</p></div>
      <div class="card reveal" style="margin-top:16px" id="tk-study"></div>
      <p class="note" style="margin:14px 2px 0">${esc(d.note)} Veri ${fdate(d.first_date)} tarihinden beri ${d.days} işlem günü için kayıtlı.</p>`;
    renderTakasStudy();
  };

  async function renderTakasStudy() {
    const page = Live.page;
    let st;
    try { st = await api('/takas-study'); } catch { st = null; }
    // the card is gone once the user has moved on
    const box = page === Live.page && $('#tk-study');
    if (!box) return;
    if (!st) { box.remove(); return; }
    const sig = (st.signals || []).filter((x) => x.f20 && x.f20.ic !== null);
    if (!sig.length) { box.remove(); return; }
    const NAMES = { d_foreign_1m: 'Yabancı payı, 1 aylık değişim', d_foreign_3m: 'Yabancı payı, 3 aylık değişim', foreign: 'Yabancı payı, düzey',
      d_fund_1m: 'Fon payı, 1 aylık değişim', fund: 'Fon payı, düzey', d_inst_1m: 'Yabancı + fon, 1 aylık değişim', d_top5_1m: 'İlk 5 kurum payı, 1 aylık değişim',
      d_hhi_1m: 'Yoğunlaşma, 1 aylık değişim', hhi: 'Yoğunlaşma, düzey', breadth_1m: 'Artıran − azaltan kurum oranı', d_mlb_1m: 'Bank of America payı, 1 aylık değişim',
      d_retail_1m: 'Midas payı, 1 aylık değişim' };
    const verdict = (t) => (Math.abs(t) >= 3 ? ['anlamlı', t > 0 ? 'pos' : 'neg'] : Math.abs(t) >= 2 ? ['zayıf işaret', 'acc'] : ['etki yok', '']);
    box.innerHTML = `<div class="card-head"><h2>Takas değişimi getiriyi öngörüyor mu?</h2><span class="hint">${st.month_ends} ay sonu · ${fdate(st.from)} – ${fdate(st.to)} · sonraki 20 işlem günü</span></div>
      <div class="tbl-wrap"><table class="tbl"><tr><th>Sinyal</th><th title="Sinyal ile sonraki getiri arasındaki sıra korelasyonu">İlişki</th><th>t</th><th>Aynı yönlü yıl</th><th title="En yüksek beşte bir − en düşük beşte bir">Üst − alt dilim</th><th>Yorum</th></tr>
        ${sig.map((x) => { const [w, c] = verdict(x.f20.t); return `<tr><td class="wrap">${esc(NAMES[x.signal] || x.signal)}</td><td class="num">${num(x.f20.ic, 3)}</td><td class="num">${num(x.f20.t, 1)}</td>
          <td class="num">${esc(x.f20.years_same_sign)}</td><td class="num ${dirCls(x.f20.q5_minus_q1)}">${pct(x.f20.q5_minus_q1, 1)}</td><td><span class="pill ${c}">${w}</span></td></tr>`; }).join('')}</table></div>
      <p class="note" style="margin:10px 0 0">Her ay sonunda o günün en çok işlem gören hisseleri sinyale göre sıralandı; getiri, takas dosyasının yayımlanmasından sonraki günün kapanışından ölçüldü.
        ${sig.length} sinyal birden sınandığı için |t| 3'ün altındaki sonuçlar şansla açıklanabilir.</p>`;
    if (st.overlay && Array.isArray(st.overlay.by_level) && st.overlay.by_level.length) box.insertAdjacentHTML('beforeend', fundStudy(st.overlay, st.month_ends));
  }

  // The follow-up on the one signal that held up: what the fund share means, and what it does not
  function fundStudy(ov, months) {
    const inv = ov.by_investment || ov.by_level, pen = ov.by_pension || [], all = ov.by_level;
    const reg = (k) => ((ov.regressions || []).find((x) => x.key === k) || {}).result;
    const bk = (k) => ((ov.baskets || {}).rows || []).find((x) => x.key === k && x.cost_bps === 15);
    const ctl = reg('controls'), wm = reg('controls_model'), drop = bk('drop_bottom_fifth'), only = bk('fund_only');
    const total = all.reduce((a, x) => a + x.stock_months, 0), lowShare = (all[0].stock_months + all[1].stock_months) / total;
    // one panel per fund line: a diverging bar for the mean, then how often a month ended over 30 % down
    // before the autumn 2026 sell-off, and how the band did against the average during it
    const panel = (title, rows, labels) => {
      const max = Math.max(...rows.map((x) => Math.abs(x.mean))) || 1;
      return `<div><div class="note" style="margin-bottom:8px;color:var(--text)">${title}</div>
        <div class="qbars wide"><div class="qbar qhead"><span>Pay</span><span></span><span title="Sonraki 20 işlem gününde, o ayın ortalamasına göre">Ortalama fark</span>
          <span title="2026 Ağustos'undan önce: sonraki 20 işlem gününde %30'dan fazla değer kaybeden hisse-ayların oranı">%30+ kayıp</span>
          <span title="Ağustos ve Eylül 2026 sonundaki paya göre, izleyen 20 işlem gününde o ayın ortalamasına göre fark">2026 düşüşü</span></div>
        ${rows.map((x, i) => `<div class="qbar" title="${num(x.stock_months, 0)} hisse-ay · t ${num(x.t, 1)}"><span class="ql">${labels[i] || esc(x.band)}</span>
          <span class="qt"><i class="${x.mean >= 0 ? 'pos' : 'neg'}" style="width:${Math.abs(x.mean) / max * 50}%;${x.mean >= 0 ? 'left:50%' : 'right:50%'}"></i></span>
          <span class="num ${dirCls(x.mean)}">${pct(x.mean, 2)}</span><span class="num">${x.lost_30_before === null || x.lost_30_before === undefined ? '–' : pct(x.lost_30_before, 1, false)}</span>
          <span class="num ${x.mean_crash === null || x.mean_crash === undefined ? '' : dirCls(x.mean_crash)}">${x.mean_crash === null || x.mean_crash === undefined ? '–' : pct(x.mean_crash, 0)}</span></div>`).join('')}</div></div>`;
    };
    const topInv = inv.at(-1), topPen = pen.at(-1), noPen = pen[0];
    const items = [
      `Fonların hiç tutmadığı ya da payı %1'in altında kalan hisseler (hisse-ayların ${yuzde(lowShare, 0)} kadarı) sonraki 20 işlem gününde ortalamanın ${yuzde(all[1].mean)} – ${yuzde(all[0].mean)} gerisinde kaldı.`,
      ctl ? `Bu bir likidite ya da oynaklık etkisi değil: ikisi ve momentum hesaba katılınca da en yüksek ile en düşük fon payı arasındaki fark 20 işlem gününde ${yuzde(ctl.fund.coef)} (t ${num(ctl.fund.t, 1)})`
        + (wm ? `; fiyat modeliyle birlikte ${yuzde(wm.fund.coef)} (t ${num(wm.fund.t, 1)}).` : '.') : '',
      topInv && topInv.lost_30_before !== undefined ? `Yatırım fonu payı %30'u aşan hisseler ortalamada en iyi gruptu, ama en kırılganı da: bir ayda %30'dan fazla kayıp 2026 Ağustos'undan önce de ${yuzde(topInv.lost_30_before)} sıklıkla görüldü`
        + ` ve Eylül–Ekim 2026 düşüşünde ortalamanın ${yuzde(topInv.mean_crash, 0)} gerisinde kaldılar.` : '',
      topPen && noPen && topPen.lost_30_before !== undefined ? `Emeklilik fonları tersini gösteriyor: payları %5'i aşan hisselerde aynı kayıp ${yuzde(topPen.lost_30_before)} sıklıkla görüldü (hiç tutmadıklarında ${yuzde(noPen.lost_30_before)})`
        + ` ve bu hisseler düşüşte ortalamanın ${yuzde(topPen.mean_crash, 0)} ${topPen.mean_crash >= 0 ? 'önünde' : 'gerisinde'} kaldı.` : '',
      only ? `"Fonların tuttuğunu al" anlamına gelmiyor: yalnızca fon payı en yüksek 20 hisseden kurulan sepet evrenin yılda ${yuzde(only.excess)} ${only.excess < 0 ? 'gerisinde' : 'önünde'} kaldı ve en kötü döneminde ${yuzde(only.max_drawdown, 0)} düştü.` : '',
      drop && drop.vs_model ? `Model sepetine katkısı küçük: fon payı en düşük beşte bir sepetten çıkarılınca sepetin getirisi yılda ${yuzde(drop.vs_model.excess)} ${drop.vs_model.excess >= 0 ? 'arttı' : 'azaldı'} (t ${num(drop.vs_model.t, 1)}). İstatistiksel olarak anlamlı olmadığı için sepetin seçimine eklenmedi; yalnızca bilgi olarak gösteriliyor.` : '',
      `Fon payı, aynı ${months} ayın sonuçları görüldükten sonra öne çıkarıldı; bağımsız bir dönemde doğrulanmadı. "2026 düşüşü" sütunu tek bir olaydır.`,
    ].filter(Boolean);
    return `<div class="card-head" style="margin-top:24px"><h2>Fon payı ne söylüyor?</h2><span class="hint">fonların takastaki payına göre · sonraki 20 işlem günü</span></div>
      <div class="grid g-2" style="gap:28px">${panel('Yatırım fonlarının payı', inv, BANDS)}${pen.length ? panel('Emeklilik fonlarının payı', pen, PENSION_BANDS) : ''}</div>
      <ul class="clean" style="margin-top:16px">${items.map((x) => `<li>${x}</li>`).join('')}</ul>`;
  }

  async function pageBroker(v, code) {
    v.innerHTML = `<div class="page-head"><div><div class="muted small"><a href="#/takas">← Takas</a></div><h1 id="bk-name">${esc(code)}</h1><div class="sub" id="bk-sub"></div></div></div><div id="bk">${skel(380)}</div>`;
    let d;
    try { d = await api(`/takas/broker/${encodeURIComponent(code)}`); } catch (e) { $('#bk').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    $('#bk-name').textContent = d.broker.name;
    $('#bk-sub').innerHTML = `${esc(KIND[d.broker.kind] || '')} · ${num(d.count, 0)} hissede pozisyon · saklamadaki değer ${money(d.value)}`
      + (d.broker.kind === 'broker' ? ` · <a href="#/akd/kurum/${encodeURIComponent(d.broker.code)}" style="color:var(--accent-text)">alım ve satımları →</a>` : '');
    const list = (rows) => (rows.length ? `<div class="rows">${rows.map((x) => `<a class="row" href="#/hisse/${esc(x.symbol)}"><span class="sym">${esc(x.symbol)}</span>
      <span class="name">${esc(cleanTitle(x.title || ''))}</span><span class="num small muted">${share(Number(x.share_pct), 1)}</span>
      <span class="num ${dirCls(Number(x.net_m1))}" style="width:110px;text-align:right">${money(Number(x.net_m1))}</span></a>`).join('')}</div>` : '<div class="empty">Yok</div>');
    $('#bk').innerHTML = `<div class="grid g-2">
        <div class="card reveal"><div class="card-head"><h2>Son 1 ayda en çok artırdıkları</h2><span class="hint">lot farkı × fiyat</span></div>${list(d.bought_m1)}</div>
        <div class="card reveal" style="animation-delay:.04s"><div class="card-head"><h2>Son 1 ayda en çok azalttıkları</h2><span class="hint">lot farkı × fiyat</span></div>${list(d.sold_m1)}</div></div>
      <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>En büyük pozisyonlar</h2><span class="hint">ilk ${d.positions.length}</span></div>
        <div class="tbl-wrap scroll"><table class="tbl"><tr><th>Hisse</th><th class="m-hide">Şirket</th><th>Lot</th><th title="Hissenin saklamadaki lotları içinde bu kurumun payı">Hissedeki payı</th><th>Değer</th><th>1 hafta net</th><th>1 ay net</th><th>3 ay net</th></tr>
          ${d.positions.map((x) => `<tr><td>${symLink(x.symbol)}</td><td class="muted small m-hide">${esc(cleanTitle(x.title || '').slice(0, 34))}</td><td class="num">${lots(Number(x.lots))}</td>
            <td class="num">${share(Number(x.share_pct), 1)}</td><td class="num">${money(Number(x.value))}</td><td class="num ${dirCls(Number(x.net_w1))}">${money(Number(x.net_w1))}</td>
            <td class="num ${dirCls(Number(x.net_m1))}">${money(Number(x.net_m1))}</td><td class="num ${dirCls(Number(x.net_q3))}">${money(Number(x.net_q3))}</td></tr>`).join('')}</table></div></div>`;
  }
  void pp;
})();
