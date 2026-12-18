// FinSent: the markets beyond Borsa İstanbul (crypto pairs, US stocks) and the scan that puts the
// same simple measures to all three. Daily bars come from the pipeline (finsent world-update).
'use strict';

(function () {
  const none = (x) => x === null || x === undefined || Number.isNaN(Number(x));
  const SOURCE = {
    crypto: 'Binance spot · USDT çiftleri · günlük mum (gün, UTC gece yarısında kapanır) · fiyatlar dolar',
    us: 'S&P 500 üyeleri · günlük kapanış · fiyatlar dolar',
  };
  const WHAT = {
    crypto: 'En çok işlem gören 150 çift gösterilir; araştırma tarafında listeden çıkmış çiftler de dahil 700\'den fazlasının geçmişi saklanır. Sabit coinler, kaldıraçlı ve başka varlığa endeksli tokenlar dışarıda.',
    us: 'S&P 500\'ün bugünkü üyeleri (Wikipedia listesi) ve Yahoo Finance günlük fiyatları. Endeksten çıkmış hisseler burada yok; geçmişe dönük sonuçlar bu yüzden olduğundan iyi görünür.',
  };
  // the asset's name with its Turkish endings: plural, "of the ...s", "of the ...", "with the ..."
  const NOUN = { crypto: { many: 'coinler', ofMany: 'coinlerin', of: 'coinin', with: 'coinle' },
                 us: { many: 'hisseler', ofMany: 'hisselerin', of: 'hissenin', with: 'hisseyle' } };

  // ------------------------------------------------------------------ the market page
  window.pageWorld = async function pageWorld(v, market) {
    const M = MARKETS[market];
    v.innerHTML = `
      <div class="page-head"><div><h1>${esc(M.long)}</h1><div class="sub">${esc(SOURCE[market])}</div></div></div>
      <div id="wl-box" class="wl-box"></div>
      <div class="grid g-hero">
        <div class="card reveal col"><div class="card-head"><h2><a href="#/hisse/${M.benchmark}">${esc(M.benchName)}</a></h2><div class="seg" id="w-range">
          <button data-d="30">1A</button><button data-d="90" class="on">3A</button><button data-d="365">1Y</button></div></div>
          <div class="hero-value num" id="w-val">–</div><div class="hero-meta" id="w-meta"></div><div id="w-breadth"></div>
          <div class="chart-fill" style="margin-top:14px;min-height:160px"><canvas id="w-chart"></canvas></div></div>
        <div class="card reveal col" style="animation-delay:.05s"><div class="card-head"><h2>Piyasanın durumu</h2><span class="hint" id="w-asof"></span></div>
          <div id="w-state" class="col grow">${skel(210)}</div></div>
      </div>
      <div class="grid g-3" style="margin-top:16px">
        <div class="card reveal" style="animation-delay:.1s"><div class="card-head"><h2>En çok yükselenler</h2><span class="hint w-live"></span></div><div id="w-gain">${skel(200)}</div></div>
        <div class="card reveal" style="animation-delay:.14s"><div class="card-head"><h2>En çok düşenler</h2><span class="hint w-live"></span></div><div id="w-lose">${skel(200)}</div></div>
        <div class="card reveal" style="animation-delay:.18s"><div class="card-head"><h2>En çok işlem görenler</h2><span class="hint w-live"></span></div><div id="w-act">${skel(200)}</div></div>
      </div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.22s"><div class="card-head" style="flex-wrap:wrap"><h2 id="w-all">Tümü</h2>
        <span class="hint w-live" style="margin-left:auto"></span>
        <input class="field" id="w-filter" placeholder="Sembol ya da ad ile süz…" autocomplete="off" spellcheck="false" style="width:240px"></div>
        <div id="w-table">${skel(320)}</div>
        <p class="note" style="margin:12px 0 0">${esc(WHAT[market])} Yatırım tavsiyesi değildir.</p></div>`;
    let d;
    const page = Live.page;
    window.Watch?.card($('#wl-box'));                  // the person's own list first (watchlist.js)
    try { d = await api(`/world/${market}`); } catch (e) { if (page === Live.page && document.getElementById('w-table')) v.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (page !== Live.page || !document.getElementById('w-table')) return;       // the answer came after the user had left the page
    if (!d.as_of || !d.rows.length) {
      v.innerHTML = `<div class="page-head"><div><h1>${esc(M.long)}</h1></div></div><div class="card"><div class="empty">Bu piyasanın verisi henüz yüklenmedi.
        Veri akışı bir sonraki çalışmasında getirir; elle: <code>finsent world-update --market ${market}</code></div></div>`;
      return;
    }
    // a crypto day never closes: live rows of the day of the last daily bar are already newer than it
    const sameDay = market === 'crypto';
    Live.header(market, d.as_of, `Son gün: ${fdate(d.as_of)}`, sameDay);
    $('#w-asof').textContent = `${fdate(d.as_of)} kapanışı`;

    // benchmark: its last daily close, or its live row once the live prices are of a later day
    const series = d.benchmark.series || [];
    let days = 90, live = null, bench = null;          // live: the market's live answer while it is newer than the daily close; bench: the benchmark's row in it
    const draw = () => {
      const all = bench ? [...series.filter((r) => r.d < live.day), { d: live.day, v: bench.price }] : series;
      const cut = all.slice(-Math.round(days * (market === 'crypto' ? 1 : 0.69)));
      lineChart('w-chart', cut.map((r) => fdate(r.d)), cut.map((r) => Number(r.v)), css('--accent'));
    };
    const hero = () => {
      if (series.length < 2) return;
      const last = bench ? bench.price : Number(series.at(-1).v), prev = Number(series.at(-2).v);
      $('#w-val').textContent = `${market === 'crypto' ? '$' : ''}${num(last, 2)}`;
      let b = d.breadth;
      if (live) {                                       // who is up and who is down, from the live rows
        b = { up: 0, down: 0, flat: 0, value: d.breadth.value };
        rows.filter((r) => !none(r.change_1d)).forEach((r) => { b[r.change_1d > 0 ? 'up' : r.change_1d < 0 ? 'down' : 'flat']++; });
      }
      const tot = (b.up + b.down + b.flat) || 1;
      $('#w-meta').innerHTML = bench
        ? `${chg(Live.change(bench))}<span class="pill acc">${Live.word(live)}</span><span class="muted small">${esc(Live.when(live))}</span>`
        : `${chg(last / prev - 1)}<span class="muted small">${fdate(series.at(-1).d)} kapanışı · gösterilen ${NOUN[market].ofMany} işlem hacmi ${cashIn(b.value, 'USD')}</span>`;
      $('#w-breadth').innerHTML = `<div class="breadth"><span style="flex-grow:${b.up};background:var(--up)"></span>
        <span style="flex-grow:${b.flat};background:var(--neutral)"></span><span style="flex-grow:${b.down};background:var(--down)"></span></div>
        <div class="legend-row"><span><span class="sw" style="background:var(--up)"></span>${b.up} yükselen</span>
        <span><span class="sw" style="background:var(--neutral)"></span>${b.flat} değişmeyen</span>
        <span><span class="sw" style="background:var(--down)"></span>${b.down} düşen</span><span class="muted">%${num(b.up / tot * 100, 0)} yükselişte${live ? ` · ${esc(Live.short(live))}` : ''}</span></div>`;
    };
    if (series.length > 1) {
      $$('#w-range button').forEach((btn) => (btn.onclick = () => {
        $$('#w-range button').forEach((x) => x.classList.toggle('on', x === btn)); days = Number(btn.dataset.d); draw();
      }));
    }

    // the state of the market, from the rows themselves
    const rows = d.rows;
    rows.forEach((r) => { r.daily = { close: r.close, change_1d: r.change_1d, change_1w: r.change_1w, change_1m: r.change_1m, change_3m: r.change_3m, change_1y: r.change_1y }; });
    hero();
    if (series.length > 1) draw();
    const share = (key) => { const k = rows.filter((r) => r[key] !== null && r[key] !== undefined); return k.length ? k.filter((r) => r[key]).length / k.length : null; };
    const median = (key) => { const a = rows.map((r) => r[key]).filter((x) => !none(x)).sort((x, y) => x - y); return a.length ? a[Math.floor(a.length / 2)] : null; };
    const bar = (label, s, hint) => (s === null ? '' : `<div class="qbar" title="${esc(hint)}" style="grid-template-columns:minmax(0,1.5fr) minmax(0,1fr) 46px"><span class="ql">${label}</span>
      <div class="sharebar"><i style="width:${Math.max(1, s * 100)}%"></i></div><span class="num">%${num(s * 100, 0)}</span></div>`);
    const rsi = rows.filter((r) => !none(r.rsi_14));
    const med = (l, key) => `<div class="stat"><div class="l">${l}</div><div class="v num ${dirCls(median(key))}">${pct(median(key), 1)}</div></div>`;
    $('#w-state').innerHTML = `<div class="qbars">
        ${bar('200 günlük ortalamasının üstünde', share('above_sma_200'), 'Uzun vadeli yükseliş eğilimindekilerin payı')}
        ${bar('50 günlük ortalamasının üstünde', share('above_sma_50'), 'Kısa vadeli yükseliş eğilimindekilerin payı')}
        ${rsi.length ? bar('RSI 30\'un altında (aşırı satım)', rsi.filter((r) => r.rsi_14 < 30).length / rsi.length, '14 günlük RSI') : ''}
        ${rsi.length ? bar('RSI 70\'in üstünde (aşırı alım)', rsi.filter((r) => r.rsi_14 > 70).length / rsi.length, '14 günlük RSI') : ''}</div>
      <div class="note" style="margin:14px 0 6px">Ortanca ${NOUN[market].of} getirisi</div>
      <div class="stats" style="grid-template-columns:repeat(4,minmax(0,1fr))">${med('1 hafta', 'change_1w')}${med('1 ay', 'change_1m')}${med('3 ay', 'change_3m')}${med('1 yıl', 'change_1y')}</div>
      <div class="chips push-down" style="padding-top:14px"><a class="pill acc" href="#/tarama">Bu piyasada hangi ölçü işe yaradı? →</a>
        <a class="pill" href="#/strateji">Strateji dene</a><a class="pill" href="#/portfoy">Sanal portföy</a></div>`;

    const movers = (list) => (list.length ? `<div class="rows">${list.map((r) => `<a class="row" href="#/hisse/${esc(r.symbol)}">
        <span class="sym">${esc(r.symbol)}</span><span class="name">${esc(r.title || '')}</span>
        <span class="px num">${px(r.close)}</span>${chg(r.pct_change)}</a>`).join('')}</div>` : '<div class="empty">Veri yok</div>');
    // the movers of the daily close, or of the session in progress: the same rule either way (traded enough for the move to mean something)
    const drawMovers = () => {
      let g = d.gainers, l = d.losers, a = d.active;
      if (live) {
        const pick = (r) => ({ symbol: r.symbol, title: r.title, close: r.close, pct_change: r.change_1d });
        const moved = rows.filter((r) => !none(r.change_1d));
        const liquid = moved.filter((r) => (r.value ?? 0) >= d.min_value).sort((x, y) => y.change_1d - x.change_1d);
        g = liquid.slice(0, 6).map(pick); l = liquid.slice(-6).reverse().map(pick);
        a = moved.slice().sort((x, y) => (y.value ?? 0) - (x.value ?? 0)).slice(0, 6).map(pick);
      }
      $('#w-gain').innerHTML = movers(g);
      $('#w-lose').innerHTML = movers(l);
      $('#w-act').innerHTML = movers(a);
      $$('.w-live').forEach((el) => { el.textContent = live ? Live.short(live) : ''; });
      // a coin's live change is the last 24 hours' (what every exchange shows), not the UTC day's of the daily bars
      if (live && market === 'crypto') { const el = $$('.w-live').at(-1); if (el) el.textContent += ' · gün sütunu: son 24 saat'; }
    };
    drawMovers();

    // every asset, sortable
    $('#w-all').textContent = `Tüm ${NOUN[market].many} (${rows.length})`;
    const COLS = [['symbol', 'Sembol', false], ['title', 'Ad', false], ['close', 'Fiyat', true], ['change_1d', 'Gün', true], ['change_1w', '1 hafta', true],
      ['change_1m', '1 ay', true], ['change_3m', '3 ay', true], ['change_1y', '1 yıl', true], ['rsi_14', 'RSI', true], ['value_30d', 'Hacim (30 gün ort.)', true]];
    const sort = { key: 'value_30d', dir: -1 };
    const ret = (x) => `<td class="num ${dirCls(x)}">${pct(x, 1)}</td>`;
    const table = () => {
      const q = String($('#w-filter').value || '').trim().toUpperCase();
      const list = rows.filter((r) => !q || r.symbol.includes(q) || (r.title || '').toUpperCase().includes(q)).sort((a, b) => {
        const x = a[sort.key], y = b[sort.key];
        if (none(x) && typeof x !== 'string') return 1;
        if (none(y) && typeof y !== 'string') return -1;
        return (typeof x === 'string' ? x.localeCompare(y) : x - y) * sort.dir;
      });
      // `wl`: the symbol column stays in sight while the table moves sideways; on a narrow page the name column (`c-name`) leaves
      $('#w-table').innerHTML = `<div class="tbl-wrap scroll"><table class="tbl wt wl"><tr>${COLS.map(([k, l, n]) =>
        `<th data-k="${k}"${k === 'title' ? ' class="c-name"' : ''} style="cursor:pointer;white-space:nowrap${n ? ';text-align:right' : ''}" title="Sıralamak için tıkla">${l}${sort.key === k ? (sort.dir < 0 ? ' ↓' : ' ↑') : ''}</th>`).join('')}</tr>
        ${list.map((r) => `<tr style="cursor:pointer" onclick="location.hash='#/hisse/${esc(r.symbol)}'"><td><b>${esc(r.symbol)}</b></td><td class="muted c-name">${esc((r.title || '').slice(0, 34))}</td>
          <td class="num">${px(r.close)}</td>${ret(r.change_1d)}${ret(r.change_1w)}${ret(r.change_1m)}${ret(r.change_3m)}${ret(r.change_1y)}
          <td class="num">${num(r.rsi_14, 0)}</td><td class="num">${cashIn(r.value_30d, 'USD')}</td></tr>`).join('')}</table></div>
        ${list.length ? '' : '<div class="empty">Eşleşen yok</div>'}`;
      $$('#w-table th').forEach((th) => (th.onclick = () => {
        const k = th.dataset.k;
        if (sort.key === k) sort.dir = -sort.dir; else { sort.key = k; sort.dir = k === 'symbol' || k === 'title' ? 1 : -1; }
        table();
      }));
    };
    $('#w-filter').oninput = table;
    table();

    // Live prices over the daily rows: the price and the day's change come from the live row, the longer
    // changes are carried on to the live price. Nothing happens while the live rows are not newer.
    let seen = '';
    Live.watch(market, (a) => {
      if (!document.getElementById('w-table')) return;
      const on = Live.newer(a, d.as_of, sameDay);
      const key = on ? `${a.as_of}|${a.rows.length}` : '';
      if (key === seen) return;
      seen = key;
      live = on ? a : null;
      bench = on ? a.map[M.benchmark] || null : null;
      rows.forEach((r) => {
        const q = on ? a.map[r.symbol] : null, o = r.daily;
        const k = q && o.close > 0 ? q.price / o.close : 1;
        const adj = (x) => (none(x) ? x : (1 + x) * k - 1);
        r.close = q ? q.price : o.close;
        r.change_1d = q ? Live.change(q) : o.change_1d;
        r.change_1w = adj(o.change_1w); r.change_1m = adj(o.change_1m); r.change_3m = adj(o.change_3m); r.change_1y = adj(o.change_1y);
      });
      hero();
      if (series.length > 1) draw();
      drawMovers();
      table();
    });
  };

  // ------------------------------------------------------------------ an asset's card (crypto / US): what replaces the BIST cards
  window.renderWorldAsset = async function renderWorldAsset(sym, m) {
    const market = m.market, M = MARKETS[market];
    // after the key figures (a phone reads the chart, the figures, then this); the stock page's tabs name it "Analiz"
    const anchor = document.getElementById('st-sum') || document.getElementById('st-chart')?.closest('.card');
    if (!anchor) return;
    anchor.insertAdjacentHTML('afterend', `<div class="grid g-2" id="wa-sec" style="margin-top:16px">
      <div class="card reveal"><div class="card-head"><h2>${esc(M.benchName)} ile karşılaştırma</h2><a class="hint" href="#/cift/${esc(sym)}/${M.benchmark}">Çift grafiği →</a></div><div id="wa-cmp">${skel(170)}</div></div>
      <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Bu ${NOUN[market].with} ne yapılabilir?</h2></div>
        <div class="chips" style="margin-bottom:12px"><a class="pill acc" href="#/strateji">Strateji laboratuvarında sına</a><a class="pill" href="#/portfoy">Sanal portföyde al-sat</a>
          <a class="pill" href="#/tarama">Bu piyasada sınanan ölçüler</a></div>
        <p class="muted small" style="margin:0;line-height:1.6">${market === 'crypto'
          ? 'Fiyat Binance\'in herkese açık verisinden gelir: günlük geçmiş, anlık fiyat ve 15 dk / 1 saat / 4 saat mumları. Sanal portföyde emirler bu fiyatla, sanal dolarla ve bu uygulamanın içinde gerçekleşir; hiçbir borsaya emir gitmez.'
          : 'Fiyat Yahoo Finance\'ten gelir: bölünmeye göre düzeltilmiş günlük geçmiş ve seans içi mumlar. Sanal portföyde emirler bu fiyatla, sanal dolarla ve bu uygulamanın içinde gerçekleşir; hiçbir aracı kuruma emir gitmez.'}
          KAP, takas, aracı kurum dağılımı, fon ve model kartları yalnızca Borsa İstanbul hisselerinde vardır.</p></div></div>`);
    if (sym === M.benchmark) { $('#wa-cmp').innerHTML = '<div class="empty">Bu, piyasanın kıyas varlığı.</div>'; return; }
    try {
      const b = (await api(`/market/${M.benchmark}?range=1m`)).stats;
      const s = m.stats;
      const row = (l, k) => { const diff = none(s[k]) || none(b[k]) ? null : s[k] - b[k];
        return `<tr><td>${l}</td><td class="num ${dirCls(s[k])}">${pct(s[k], 1)}</td><td class="num ${dirCls(b[k])}">${pct(b[k], 1)}</td>
          <td class="num ${dirCls(diff)}"><b>${diff === null ? '–' : `${diff > 0 ? '+' : ''}${num(diff * 100, 1)} puan`}</b></td></tr>`; };
      $('#wa-cmp').innerHTML = `<div class="tbl-wrap"><table class="tbl wt"><tr><th>Dönem</th><th style="text-align:right">${esc(sym)}</th><th style="text-align:right">${esc(M.benchName)}</th><th style="text-align:right">Fark</th></tr>
        ${row('1 hafta', 'change_1w')}${row('1 ay', 'change_1m')}${row('3 ay', 'change_3m')}${row('1 yıl', 'change_1y')}</table></div>
        <p class="note" style="margin:10px 0 0">Ortalama günlük işlem hacmi (1 yıl): ${cashIn(s.avg_volume_1y, 'USD')}</p>`;
    } catch { $('#wa-cmp').innerHTML = '<div class="empty">Karşılaştırma yüklenemedi.</div>'; }
  };

  // ------------------------------------------------------------------ the scan: the same measures in three markets
  const MEASURE = {
    rev_5: ['Son 5 günün getirisi', 'kısa vadeli geri dönüş'], ret_20: ['Son 20 günün getirisi', ''], ret_60: ['Son 60 günün getirisi', ''],
    mom_12_1: ['Momentum', '250 gün öncesinden 20 gün öncesine getiri'], vol_20: ['Oynaklık', 'son 20 gün'],
    max_20: ['En büyük günlük artış', 'son 20 gün; "piyango" etkisi'], ivol_60: ['Piyasadan bağımsız oynaklık', 'son 60 gün'],
    beta_60: ['Beta', 'kıyas varlığına duyarlılık, 60 gün'], skew_60: ['Çarpıklık', 'günlük getirilerin, 60 gün'],
    amihud_20: ['Likidite azlığı', 'işlem tutarı başına fiyat hareketi'], log_liq: ['İşlem hacmi', '60 günlük ortanca'],
    vol_surge: ['Hacim sıçraması', 'bugünkü hacim / 20 günlük ortalama'], dist_hi: ['Zirveye yakınlık', '252 günün en yükseğine uzaklık'],
    d_sma200: ['200 günlük ortalamaya uzaklık', ''], taker_20: ['Alıcı baskısı (20 gün)', 'alıcının fiyatı kabul ettiği işlemlerin payı'],
    taker_5: ['Alıcı baskısı (5 gün)', ''], trade_size: ['İşlem büyüklüğü', 'ortalama işlem tutarı, kendi 120 günlük düzeyine göre'],
    div_yield: ['Temettü verimi', 'son 250 günün nakit temettüsü / fiyat'],
  };
  const EXPECT = { 1: 'yüksek olan', '-1': 'düşük olan', 0: 'ön beklenti yok' };
  const ORDER = ['bist', 'us', 'crypto'];
  const strong = (t, th) => !none(t) && Math.abs(t) >= th;
  // off: ' mk-off' on the cells of a market a phone does not show (one market at a time there, app.css)
  const cell = (x, th, off = '') => {
    if (!x || none(x.ic)) return `<td class="num muted${off}">–</td><td class="num muted${off}">–</td>`;
    const s = strong(x.t, th);
    return `<td class="num ${s ? dirCls(x.ic) : 'muted'}${off}" title="${esc(x.years_same_sign)} yılda aynı yön">${s ? '<b>' : ''}${x.ic > 0 ? '+' : ''}${num(x.ic, 3)}${s ? '</b>' : ''}</td>
      <td class="num ${s ? '' : 'muted'}${off}">${num(x.t, 1)}</td>`;
  };

  window.pageScan = async function pageScan(v) {
    // this page tests measures; one who came here to pick stocks by F/K or RSI is sent to the screener
    v.innerHTML = `<div class="page-head"><div><h1>Tarama</h1><div class="sub">Aynı ölçüler, aynı sınama, üç piyasada: bir kural gerçek emirlerle izlenseydi işe yarar mıydı?</div></div>
        <a class="pill acc" href="#/tarayici" title="Borsa İstanbul hisselerini F/K, RSI, hacim ve model sırasına göre süz">Hisse mi arıyorsun? Hisse tarayıcı →</a></div>
      <div id="sc-body">${skel(420)}</div>`;
    let d;
    try { d = await api('/world-scan'); } catch (e) { $('#sc-body').innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (!document.getElementById('sc-body')) return;       // the answer came after the user had left the page
    const have = ORDER.filter((k) => d.available && d.markets && d.markets[k]);
    if (!have.length) {
      // the command is the operator's: a guest is told only that the result is not there yet
      $('#sc-body').innerHTML = `<div class="card"><div class="empty">Tarama henüz çalıştırılmadı${isOwner() ? ' (<code>python scripts/world_scan.py --save</code>)' : ': sonuçlar hazırlandığında burada görünür'}.</div></div>`;
      return;
    }
    const th = d.threshold_t || 3;
    const st = { h: 'f20', market: have.includes(MARKET) ? MARKET : have[0] };
    const render = () => {
      const mk = d.markets[st.market];
      const sigs = d.signals.filter((s) => have.some((k) => d.markets[k].tests[s.key]));
      const passed = (k) => Object.values(d.markets[k].tests).filter((t) => strong(t[st.h]?.t, th)).length;
      const bars = st.h === 'f5' ? 5 : 20;
      const basketOf = (t) => (t.baskets ? Object.entries(t.baskets) : []);
      // a phone shows one market's columns at a time (three side by side were wider than the screen): the chosen one
      const off = (k) => (k === st.market ? '' : ' mk-off');
      const detail = d.signals.filter((s) => mk.tests[s.key]).map((s) => {
        const t = mk.tests[s.key], x = t[st.h] || {};
        const n = basketOf(t).length;
        return basketOf(t).map(([side, b], i) => `<tr>${i === 0 ? `<td class="stick wrap sm" rowspan="${n}">${esc((MEASURE[s.key] || [s.key])[0])}</td>` : ''}
          <td>${side === 'high' ? 'üst beşte bir' : 'alt beşte bir'}</td>
          <td class="num ${strong(b.t, th) ? dirCls(b.excess) : ''}">${strong(b.t, th) ? '<b>' : ''}${pct(b.excess, 1)}${strong(b.t, th) ? '</b>' : ''}</td><td class="num">${num(b.t, 1)}</td>
          <td class="num">${esc(b.years_ahead)}</td>
          ${i === 0 ? `<td class="num" rowspan="${n}">${none(x.ic) ? '–' : `${x.ic > 0 ? '+' : ''}${num(x.ic, 3)}`}</td><td class="num" rowspan="${n}">${num(x.t, 1)}</td>
            <td class="num" rowspan="${n}">${esc(x.years_same_sign || '')}</td>
            <td class="num ${dirCls(x.q5_minus_q1)}" rowspan="${n}">${pct(x.q5_minus_q1, 2)}</td>` : ''}</tr>`).join('');
      }).join('');
      const model = (k) => { const m = d.markets[k].model; if (!m) return `<td class="muted${off(k)}">yeterli veri yok</td>`;
        return `<td class="wrap${off(k)}"><div class="num"><b class="${strong(m.t, th) ? dirCls(m.ic) : ''}">${m.ic > 0 ? '+' : ''}${num(m.ic, 3)}</b> <span class="muted">t ${num(m.t, 1)} · ${esc(m.years_same_sign)} yıl</span></div>
          <div class="num small muted">üst − alt beşte bir ${pct(m.q5_minus_q1, 2)} (t ${num(m.spread_t, 1)})</div>
          <div class="num" style="margin-top:6px">sepet <b class="${strong(m.basket.t, th) ? dirCls(m.basket.excess) : ''}">${pct(m.basket.excess, 1)}</b> <span class="muted">evrene göre, yılda · t ${num(m.basket.t, 1)} · ${esc(m.basket.years_ahead)} yıl önde</span></div>
          <div class="small muted">${fdate(m.from)} – ${fdate(m.to)} · en iyi ${m.basket_size} · sepet yılda ${pct(m.basket.cagr, 0)}, evren ${pct(m.basket.bench_cagr, 0)}</div></td>`; };
      const trend = (k) => { const t = d.markets[k].trend; if (!t) return `<td class="muted${off(k)}">–</td>`;
        return `<td class="wrap${off(k)}"><div class="small muted">${esc(t.benchmark)} · ${fdate(t.from)} – ${fdate(t.to)}</div>
          <div class="num" style="margin-top:4px">filtreyle <b>${pct(t.filter.cagr, 1)}</b> <span class="muted">yılda · en derin düşüş ${pct(t.filter.max_drawdown, 0)}</span></div>
          <div class="num">elde tutarak ${pct(t.hold.cagr, 1)} <span class="muted">yılda · en derin düşüş ${pct(t.hold.max_drawdown, 0)}</span></div>
          <div class="small muted">zamanın %${num(t.time_in_market * 100, 0)}'inde piyasada · yılda ${num(t.switches_per_year, 0)} değişiklik</div></td>`; };
      // the follow-up that was added after the first results: the model's basket behind the market filter
      const followUp = () => {
        const withF = have.filter((k) => d.markets[k].model && d.markets[k].model.with_filter);
        if (!withF.length) return '';
        const ROWS = [['filtered', 'Model sepeti, piyasa filtresiyle'], ['basket', 'Model sepeti, hep piyasada'], ['universe', 'Evrenin tamamı, eşit ağırlık'], ['benchmark', 'Kıyas varlığını elde tutmak']];
        const sel = withF.includes(st.market) ? st.market : withF[0];
        const f = d.markets[sel].model.with_filter;
        const hide = (k) => (k === sel ? '' : ' mk-off');
        const years = Object.keys(f.basket.by_year || {});
        // how much of the result is one year's: the rest of the period compounded without the filtered basket's best year
        const best = years.reduce((a, y) => (f.filtered.by_year[y] > f.filtered.by_year[a] ? y : a), years[0]);
        const rest = (key) => years.filter((y) => y !== best).reduce((p, y) => p * (1 + f[key].by_year[y]), 1) - 1;
        const oneYear = years.length > 2 ? `<p class="note" style="margin:10px 0 0"><b>Tek yıla ne kadar bağlı?</b> ${esc(d.markets[sel].name)} için en iyi yıl (${best}) çıkarılınca kalan ${years.length - 1} yılın toplam getirisi:
            filtreli sepet <b class="${dirCls(rest('filtered'))}">${pct(rest('filtered'), 0)}</b>, filtresiz sepet <b class="${dirCls(rest('basket'))}">${pct(rest('basket'), 0)}</b>,
            kıyas varlığını elde tutmak <b class="${dirCls(rest('benchmark'))}">${pct(rest('benchmark'), 0)}</b>.</p>` : '';
        return `<div class="card reveal" style="margin-top:16px"><div class="card-head" style="flex-wrap:wrap"><h2>Ek sınama: model sepeti, piyasa düşerken kenarda</h2>
            <span class="pill acc" title="Bu sınama ilk sonuçlar görüldükten sonra eklendi">sonradan eklendi</span></div>
          <div class="tbl-wrap"><table class="tbl wt"><tr><th rowspan="2">Ne tutuluyor?</th>${withF.map((k) => `<th class="${hide(k)}" colspan="2" style="text-align:center">${esc(d.markets[k].name)}
              <span class="muted small" style="font-weight:400">${fdate(d.markets[k].model.from).slice(-4)}–${fdate(d.markets[k].model.to).slice(-4)}</span></th>`).join('')}</tr>
            <tr>${withF.map((k) => `<th class="${hide(k)}" style="text-align:right">Yılda</th><th class="${hide(k)}" style="text-align:right">En derin düşüş</th>`).join('')}</tr>
            ${ROWS.map(([key, label], i) => `<tr class="${i === 0 ? 'hl' : ''}"><td class="wrap sm">${label}</td>${withF.map((k) => { const x = d.markets[k].model.with_filter[key];
              return `<td class="num ${dirCls(x.cagr)}${hide(k)}">${pct(x.cagr, 1)}</td><td class="num${hide(k)}">${pct(x.max_drawdown, 0)}</td>`; }).join('')}</tr>`).join('')}
            <tr><td class="muted wrap sm">Filtreyle piyasada geçen süre</td>${withF.map((k) => `<td class="num muted${hide(k)}" colspan="2">%${num(d.markets[k].model.with_filter.time_in_market * 100, 0)}</td>`).join('')}</tr>
          </table></div>
          <div class="note" style="margin:14px 0 6px">${esc(d.markets[sel].name)}: yıl yıl getiri</div>
          <div class="tbl-wrap"><table class="tbl wt"><tr><th>Yıl</th>${ROWS.map(([, l]) => `<th style="text-align:right">${l}</th>`).join('')}</tr>
            ${years.map((y) => `<tr><td>${y}</td>${ROWS.map(([key]) => { const v = f[key].by_year[y]; return `<td class="num ${dirCls(v)}">${pct(v, 0)}</td>`; }).join('')}</tr>`).join('')}</table></div>
          ${oneYear}
          <p class="note" style="margin:12px 0 0">İlk tarama, modelin coinleri BIST hisseleri kadar tutarlı sıraladığını, ama yalnızca alım yapan sepetin zirvesinden %86 düştüğünü gösterdi. Bunun üzerine ayarlanacak hiçbir şeyi olmayan tek bir soru eklendi:
            aynı sepet, paranın yalnızca dört trend kuralının izin verdiği kadarı piyasadayken (karar kapanışta, uygulama ertesi kapanışta; kalan nakit faizsiz).
            <b>Bu bir kanıt değil, gözlemdir:</b> sonuçlar görüldükten sonra eklendi ve her piyasada kıyas varlığının tek bir geçmişine dayanıyor. BIST satırında nakit faizsiz sayıldığı için filtre olduğundan zayıf görünür.
            Doğrulamanın yolu geriye bakmak değil, bundan sonrasını sanal portföyle izlemektir.</p></div>`;
      };
      $('#sc-body').innerHTML = `
        <div class="card reveal"><div class="card-head" style="flex-wrap:wrap"><h2>Hangi ölçü hangi piyasada getiriyle ilişkili?</h2>
          <div class="seg" id="sc-h"><button data-h="f5" class="${st.h === 'f5' ? 'on' : ''}">Sonraki 5 gün</button><button data-h="f20" class="${st.h === 'f20' ? 'on' : ''}">Sonraki 20 gün</button></div>
          <div class="seg m-only" id="sc-m1">${have.map((k) => `<button data-m="${k}" class="${st.market === k ? 'on' : ''}">${esc(d.markets[k].name)}</button>`).join('')}</div></div>
          <div class="tbl-wrap"><table class="tbl wt"><tr><th rowspan="2">Ölçü</th><th rowspan="2" title="Akademik yazının beklediği yön">Yazındaki beklenti</th>
            ${have.map((k) => `<th class="${off(k)}" colspan="2" style="text-align:center">${esc(d.markets[k].name)}</th>`).join('')}</tr>
            <tr>${have.map((k) => `<th class="${off(k)}" style="text-align:right" title="Ölçü ile sonraki getiri arasındaki sıra korelasyonu">İlişki</th><th class="${off(k)}" style="text-align:right">t</th>`).join('')}</tr>
            ${sigs.map((s) => `<tr><td class="wrap sm" title="${esc((MEASURE[s.key] || ['', ''])[1])}">${esc((MEASURE[s.key] || [s.key])[0])}${s.only ? ` <span class="muted small">yalnızca ${esc(d.markets[s.only]?.name || s.only)}</span>` : ''}</td>
              <td class="muted small wrap sm">${EXPECT[s.expected]}${s.expected ? ' daha iyi getirir' : ''}</td>
              ${have.map((k) => cell(d.markets[k].tests[s.key]?.[st.h], th, off(k))).join('')}</tr>`).join('')}
            <tr class="hl"><td class="wrap" colspan="2">Eşiği geçen ölçü sayısı (|t| ≥ ${num(th, 0)})</td>${have.map((k) => `<td class="num${off(k)}" colspan="2">${passed(k)} / ${Object.keys(d.markets[k].tests).length}</td>`).join('')}</tr>
          </table></div>
          <p class="note" style="margin:12px 0 0">İlişki: her gün evrendeki varlıklar ölçüye göre sıralandığında, bu sıranın sonraki ${bars} günün getiri sırasıyla korelasyonu (artı: ölçüsü yüksek olan daha iyi getirdi).
            Getiri, işaret gününden <b>sonraki</b> günün kapanışından ölçülür; günler birbirinin üstüne binmez. Koyu yazılanlar eşiği geçenlerdir: piyasa başına elli kadar sınama yapıldığı için |t| 2 düzeyindeki sonuçların birkaçı şansla çıkar.
            Ölçüler, beklenen yönler, evrenler ve maliyetler sonuçlar görülmeden önce sabitlendi.</p>
          <div class="legend-row" style="margin-top:10px">${have.map((k) => { const m = d.markets[k]; return `<span><b>${esc(m.name)}</b>: ${fdate(m.from)} – ${fdate(m.to)} · günde ortanca ${m.assets_median} varlık${m.survivors_only ? ' · <span class="down">yalnızca bugünkü üyeler</span>' : ''}</span>`; }).join('')}</div>
        </div>

        <div class="card reveal" style="margin-top:16px"><div class="card-head" style="flex-wrap:wrap"><h2>Alınıp satılabilir mi? Maliyetten sonra sepetler</h2>
          <div class="seg" id="sc-m">${have.map((k) => `<button data-m="${k}" class="${st.market === k ? 'on' : ''}">${esc(d.markets[k].name)}</button>`).join('')}</div></div>
          <div class="tbl-wrap"><table class="tbl wt"><tr><th class="stick">Ölçü</th><th>Sepet</th>
            <th style="text-align:right" title="Sepetin, evrenin tamamını eşit ağırlıkla tutmaya göre yıllık farkı; maliyetler düşülmüş">Evrene göre, yılda</th><th style="text-align:right">t</th><th style="text-align:right">Önde olduğu yıl</th>
            <th style="text-align:right" title="Ölçü ile sonraki getiri arasındaki sıra korelasyonu">İlişki</th><th style="text-align:right">t</th><th style="text-align:right">Aynı yönlü yıl</th>
            <th style="text-align:right" title="En yüksek beşte bir − en düşük beşte bir, sonraki ${bars} gün">Üst − alt beşte bir</th></tr>
            ${detail}</table></div>
          <p class="note" style="margin:12px 0 0">Sepet: yazının iyi dediği beşte bir (beklenti yoksa iki uç da), eşit ağırlıkla, her 20 günde yenilenir; yalnızca alım yapılır (açığa satış yok).
            Alım-satım maliyeti tek yön binde ${num(mk.cost_bps / 10, 1)}. Kıyas, aynı evrenin tamamını aynı maliyetle eşit ağırlıkta tutmaktır; o evren bu dönemde yılda ${pct(mk.universe_cagr, 0)} getirdi.
            ${mk.survivors_only ? '<span class="down">Bu piyasada yalnızca endeksin bugünkü üyeleri var; batan ya da endeksten çıkan hisseler yok. Düzeyler olduğundan iyi görünür.</span>' : ''}</p>
        </div>

        <div class="grid g-2" style="margin-top:16px">
          <div class="card reveal"><div class="card-head"><h2>BIST'teki model, her piyasada kendi geçmişiyle</h2></div>
            <div class="tbl-wrap"><table class="tbl wt"><tr>${have.map((k) => `<th class="${off(k)}">${esc(d.markets[k].name)}</th>`).join('')}</tr><tr style="vertical-align:top">${have.map(model).join('')}</tr></table></div>
            <p class="note" style="margin:12px 0 0">Model sepetinin arkasındaki sıralama modeli (aynı özellikler, aynı ayarlar, 20 günlük hedef) her piyasada yalnızca o piyasanın geçmişiyle eğitildi ve
              her yıl, o yıldan önceki veriyle sınandı. Sepet: en iyi puanlı varlıklar, eşit ağırlık, 20 günde bir, maliyet sonrası.</p></div>
          <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Piyasa filtresi: düşerken kenarda durmak</h2></div>
            <div class="tbl-wrap"><table class="tbl wt"><tr>${have.map((k) => `<th class="${off(k)}">${esc(d.markets[k].name)}</th>`).join('')}</tr><tr style="vertical-align:top">${have.map(trend).join('')}</tr></table></div>
            <p class="note" style="margin:12px 0 0">Dört standart tek parametreli trend kuralı (${esc((d.markets[have[0]].trend?.rules || []).join(', '))}) kıyas varlığına uygulandı: kuralların kaçı "al" diyorsa paranın o kadarı piyasada.
              Karar günün kapanışında verilir, ertesi günün kapanışında uygulanır; hepsi dolar cinsinden, nakit faizsiz. Tek bir varlığın tek bir geçmişi olduğu için bu bir kanıt değil, bir gözlemdir.</p></div>
        </div>
        ${followUp()}
        <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Nasıl okunmalı?</h2></div>
          <ul class="clean" style="margin:0;color:var(--text-2);line-height:1.7">
            <li>Bir ilişkinin eşiği geçmesi, ondan para kazanılabildiği anlamına gelmez: ikinci tablo aynı ölçüyü maliyetten sonra, yalnızca alım yaparak sınar. İkisi birden tutmuyorsa ölçü işlenebilir değildir.</li>
            <li>ABD sonuçlarında hayatta kalma yanlılığı var: evren, endeksin <b>bugünkü</b> üyeleri. ABD'de eşiği geçen iki ölçü (likidite azlığı ve düşük işlem hacmi, yani "küçük olan daha iyi getirdi")
              tam da bu yanlılığın üreteceği sonuçtur: bugünün üyeleri arasında geçmişte küçük olanlar, büyüyüp endekse girmiş olanlardır. Bir bulgu sayılmamalı.</li>
            <li>Kripto geçmişi kısa (2019'dan bugüne) ve evreni küçük (50 çift); birkaç coin bir sepetin sonucunu tek başına belirleyebilir. Listeden çıkan bir çiftin son fiyatı burada son mumudur; elinde tutan daha fazlasını kaybetti.</li>
            <li>Geçmişin sınamasıdır; gelecek için güvence değildir. Yatırım tavsiyesi değildir.</li>
          </ul></div>`;
      $$('#sc-h button').forEach((b) => (b.onclick = () => { st.h = b.dataset.h; render(); }));
      $$('#sc-m button, #sc-m1 button').forEach((b) => (b.onclick = () => { st.market = b.dataset.m; render(); }));
    };
    render();
    $('#asof').textContent = d.updated_at ? `Tarama: ${fdate(d.updated_at)}` : '';
  };
})();
