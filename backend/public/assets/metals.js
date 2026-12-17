// FinSent: precious metals (#/madenler). Gold, silver, platinum and palladium by the gram in lira
// and by the ounce in dollars, with the dollar and the euro beside them. The history is the daily
// closes (GET /api/metals); the price of the moment is laid over it from the live rows
// (GET /api/live?market=instrument) whenever those are of a later day than the last close.
'use strict';

(function () {
  const TRY_ROW = ['ALTIN', 'GUMUS', 'PLATIN', 'PALADYUM', 'USDTRY'];
  const USD_ROW = ['XAUUSD', 'XAGUSD', 'XPTUSD', 'XPDUSD', 'EURTRY'];
  // what a symbol is called before the answer says so (a tile for a metal whose history is not loaded yet)
  const NAME = { ALTIN: 'Gram altın', GUMUS: 'Gram gümüş', PLATIN: 'Gram platin', PALADYUM: 'Gram paladyum', USDTRY: 'Dolar/TL',
    XAUUSD: 'Ons altın', XAGUSD: 'Ons gümüş', XPTUSD: 'Platin ons', XPDUSD: 'Paladyum ons', EURTRY: 'Euro/TL' };
  // The four lines of the indexed chart. No blue and no purple in this app, so the lines are told
  // apart by lightness as much as by hue: gold, near-white, grey, copper (checked with the dataviz
  // palette validator on the card's surface: colour-blind separation and contrast pass; the two
  // greys are grey on purpose). The legend above the chart names each one with its value.
  const LINES = [['ALTIN', 'Gram altın', '#dcae57'], ['GUMUS', 'Gram gümüş', '#f0efea'], ['PLATIN', 'Gram platin', '#8a8984'], ['PALADYUM', 'Gram paladyum', '#a9522a']];
  const RANGES = [['1m', '1A', 'son 1 ay', '-1 month'], ['3m', '3A', 'son 3 ay', '-3 months'], ['1y', '1Y', 'son 1 yıl', '-1 year'], ['5y', '5Y', 'son 5 yıl', '-5 years']];
  const FC = [['ALTIN', 'Gram altın'], ['XAUUSD', 'Ons altın'], ['GUMUS', 'Gram gümüş'], ['XAGUSD', 'Ons gümüş'], ['PLATIN', 'Platin'], ['PALADYUM', 'Paladyum']];
  const none = (x) => x === null || x === undefined || Number.isNaN(Number(x));
  const dec = (s, v) => instDec(s.symbol, v);       // the one rule for an instrument's decimals (app.js)
  const price = (s, v) => (none(v) ? '–' : s.currency === 'USD' ? `$${num(v, dec(s, v))}` : `${num(v, dec(s, v))} ₺`);
  const back = (day, months) => { const d = new Date(`${day}T00:00:00Z`); d.setUTCMonth(d.getUTCMonth() - months); return d.toISOString().slice(0, 10); };

  window.pageMetals = async function pageMetals(v) {
    const tilesOf = (ids) => ids.map(() => '<div class="tile"><div class="skeleton" style="height:64px"></div></div>').join('');
    v.innerHTML = `
      <div class="page-head"><div><h1>Kıymetli madenler</h1>
        <div class="sub" id="mt-sub">Altın, gümüş, platin ve paladyum: gram fiyatı lira, ons fiyatı dolar</div></div></div>
      <div class="note mt-label">Gram fiyatları (TL) ve dolar</div>
      <div class="tiles reveal" id="mt-try">${tilesOf(TRY_ROW)}</div>
      <div class="note mt-label">Ons fiyatları (dolar) ve euro</div>
      <div class="tiles reveal" id="mt-usd" style="animation-delay:.04s">${tilesOf(USD_ROW)}</div>
      <div class="stats reveal" id="mt-stats" style="margin-top:16px;animation-delay:.08s">${'<div class="stat"><div class="skeleton" style="height:44px"></div></div>'.repeat(4)}</div>
      <div class="grid g-hero" style="margin-top:16px">
        <div class="card reveal col" style="animation-delay:.1s"><div class="card-head" style="flex-wrap:wrap"><h2>Dört maden, lira ile</h2>
          <div class="seg" id="mt-range">${RANGES.map(([k, l]) => `<button data-r="${k}" class="${k === '1y' ? 'on' : ''}">${l}</button>`).join('')}</div></div>
          <div class="mt-legend" id="mt-legend"></div>
          <div class="chart-fill" style="min-height:330px"><canvas id="mt-chart"></canvas></div>
          <p class="note" style="margin:10px 0 0" id="mt-chart-note"></p></div>
        <div class="card reveal" style="animation-delay:.14s"><div class="card-head"><h2>Sarrafiye</h2><span class="hint">has altın değeri, işçilik ve makas hariç</span></div>
          <div id="mt-coins">${skel(250)}</div></div>
      </div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.18s"><div class="card-head"><h2>Karşılaştırma</h2><span class="hint" id="mt-table-hint"></span></div>
        <div id="mt-table">${skel(300)}</div></div>
      <div class="grid g-hero" style="margin-top:16px">
        <div class="card reveal mt-fc" style="animation-delay:.22s"><div class="card-head" style="flex-wrap:wrap"><h2>Sırada ne olabilir?</h2>
          <div class="seg" id="mt-fc-seg">${FC.map(([k, l]) => `<button data-s="${k}" class="${k === 'ALTIN' ? 'on' : ''}">${l}</button>`).join('')}</div></div>
          <div id="mt-fc">${skel(240)}</div></div>
        <div class="card reveal col" style="animation-delay:.26s"><div class="card-head"><h2>Altın / gümüş oranı</h2><span class="hint" id="mt-ratio-hint"></span></div>
          <div class="chart-fill" style="min-height:200px"><canvas id="mt-ratio"></canvas></div>
          <div id="mt-ratio-text" style="margin-top:12px"></div></div>
      </div>
      <p class="note" style="margin:18px 0 0" id="mt-foot">Ons fiyatları COMEX / NYMEX vadeli kontratlarıdır (Yahoo Finance, yaklaşık 15 dakika gecikmeli; spot fiyattan birkaç dolar farklı olabilir).
        Dolar/TL ve euro/TL: Yahoo Finance. Gram fiyatı = ons fiyatı × dolar/TL ÷ 31,1035. Kuyumcu ve banka fiyatları makas ve işçilik nedeniyle bundan farklıdır.
        Dönem değişimleri günlük kapanışlardan hesaplanır; gün içi fiyat varsa son değer olarak üzerine eklenir. Yatırım tavsiyesi değildir.</p>`;

    let d;
    const page = Live.page;
    try { d = await api('/metals'); } catch (e) { if (page === Live.page && document.getElementById('mt-table')) v.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (page !== Live.page || !document.getElementById('mt-table')) return;        // the answer came after the user had left the page
    if (!d.symbols || !d.symbols.length) {
      v.innerHTML = `<div class="page-head"><div><h1>Kıymetli madenler</h1></div></div><div class="card"><div class="empty">Maden ve döviz verisi henüz yüklenmedi.
        Veri akışı bir sonraki çalışmasında getirir.</div></div>`;
      return;
    }
    const by = Object.fromEntries(d.symbols.map((s) => [s.symbol, s]));
    const S = d.series || { dates: [] };
    const st = { live: null, range: '1y', sort: { key: null, dir: 1 }, fc: 'ALTIN' };

    // a symbol as it stands now: its live row when that is of a later day than its last close, its close otherwise
    const now = (s) => {
      const q = Live.of(st.live, s.symbol, s.as_of);
      const p = q ? q.price : s.close, k = s.close > 0 ? p / s.close : 1;
      const adj = (x) => (none(x) ? null : (1 + x) * k - 1);       // a period's change, carried on to the live price
      return { live: !!q, price: p, change_1d: q ? Live.change(q) : s.change_1d, change_1w: adj(s.change_1w), change_1m: adj(s.change_1m),
        change_3m: adj(s.change_3m), change_1y: adj(s.change_1y), change_5y: adj(s.change_5y), rsi_14: s.rsi_14,
        vs_sma_200: s.sma_200 ? p / s.sma_200 - 1 : null, high: Math.max(s.high_52w ?? p, p), low: Math.min(s.low_52w ?? p, p) };
    };
    const liveAny = () => d.symbols.some((s) => now(s).live);

    const tile = (id) => {
      const s = by[id];
      if (!s) return `<div class="tile mt-missing"><div class="t-top"><span class="muted small">${esc(NAME[id])}</span></div>
        <div class="t-val muted">–</div><div class="t-bot"><span class="muted small">Veri henüz yüklenmedi</span></div></div>`;
      const n = now(s);
      return `<a class="tile" href="#/hisse/${id}" title="${esc(s.title)}${n.live ? ` · ${esc(Live.tag(st.live))}` : ` · ${fdate(s.as_of)} kapanışı`}">
        <div class="t-top"><span class="muted small">${n.live ? '<i class="live-dot"></i>' : ''}${esc(s.name)}</span><span class="${dirCls(n.change_1d)} small num">${arrow(n.change_1d)} ${pct(n.change_1d, 2)}</span></div>
        <div class="t-val num">${price(s, n.price)}</div>
        <div class="t-bot"><span class="muted small" style="white-space:nowrap" title="Son 1 yıldaki değişim">1Y ${pct(n.change_1y, 1)}</span>${spark(n.live ? [...s.spark, n.price] : s.spark, 96)}</div></a>`;
    };

    const ratioNow = (r) => { const a = by[r.a], b = by[r.b]; return a && b ? now(a).price / now(b).price : r.now; };
    const stats = () => {
      const g = by.ALTIN && now(by.ALTIN), oz = by.XAUUSD && now(by.XAUUSD), fx = by.USDTRY && now(by.USDTRY);
      const gs = d.ratios.gold_silver, gp = d.ratios.gold_platinum;
      const ratio = (label, r, what) => (r ? `<div class="stat"><div class="l">${label}</div><div class="v num">${num(ratioNow(r), two(r))}</div>
        <div class="d">${what} · 5 yıl ort. ${num(r.avg_5y, two(r))}</div></div>` : `<div class="stat"><div class="l">${label}</div><div class="v muted">–</div><div class="d">Veri henüz yüklenmedi</div></div>`);
      const pos = g && g.high > g.low ? (g.price - g.low) / (g.high - g.low) : 0.5;
      const two = (r) => (r && ratioNow(r) < 10 ? 2 : 1);
      $('#mt-stats').innerHTML = `
        ${g ? `<div class="stat"><div class="l">Gram altın ${g.live ? (st.live.session === 'closed' ? '· son seans' : 'bugün') : `· ${fdate(by.ALTIN.as_of)}`}</div><div class="v num ${dirCls(g.change_1d)}">${arrow(g.change_1d)} ${pct(g.change_1d, 2)}</div>
          <div class="d">${oz && fx ? `ons ${pct(oz.change_1d, 2)} · dolar ${pct(fx.change_1d, 2)}` : ''}</div></div>` : ''}
        ${ratio('Altın / gümüş oranı', gs, '1 ons altın kaç ons gümüş')}
        ${ratio('Altın / platin oranı', gp, '1 ons altın kaç ons platin')}
        ${g ? `<div class="stat"><div class="l">Gram altın · 52 hafta aralığı</div><div class="range-bar"><i style="left:${Math.max(0, Math.min(1, pos)) * 100}%"></i></div>
          <div class="d num">${num(g.low, 0)} – ${num(g.high, 0)} ₺ · zirveden ${pct(g.price / g.high - 1, 1)}</div></div>` : ''}`;
    };

    const coins = () => {
      const g = by.ALTIN;
      if (!g) { $('#mt-coins').innerHTML = '<div class="empty">Gram altın verisi yok</div>'; return; }
      const p = now(g).price, fine = d.coins[0]?.fineness || 0.916;
      const row = (name, sub, grams) => `<div class="row" style="cursor:default"><span style="flex:1;min-width:0">${esc(name)}<div class="muted small">${sub}</div></span>
        <b class="num">${num(p * grams, 0)} ₺</b></div>`;
      $('#mt-coins').innerHTML = `<div class="rows">
        ${d.coins.map((c) => row(c.name, `${num(c.gross_g, 3)} g · 22 ayar · ${num(c.fine_g, 3)} g has altın`, c.fine_g)).join('')}
        ${row('22 ayar altın, 1 gram', `${num(fine * 1000, 0)} milyem · bilezik gramı için has karşılığı`, fine)}
        ${row('Has altın, 1 gram', 'gram altın fiyatının kendisi', 1)}</div>
        <p class="note" style="margin:12px 0 0">İçindeki has altının bugünkü değeridir; kuyumcunun alış ve satış fiyatı değildir. Satış fiyatına işçilik ve makas eklenir,
          bozdururken daha düşüğü verilir. Ağırlık ve ayar: Darphane'nin ziynet ve Cumhuriyet (Ata lira) ölçüleri.</p>`;
    };

    const COLS = [['name', 'Ad', false], ['price', 'Fiyat', true], ['change_1d', 'Gün', true], ['change_1w', '1 hafta', true], ['change_1m', '1 ay', true], ['change_3m', '3 ay', true],
      ['change_1y', '1 yıl', true], ['change_5y', '5 yıl', true], ['rsi_14', 'RSI', true], ['vs_sma_200', '200 gün ort.', true]];
    const table = () => {
      const order = [...TRY_ROW, ...USD_ROW].filter((id) => by[id]);
      let list = order.map((id) => ({ s: by[id], n: now(by[id]) }));
      if (st.sort.key) {
        const val = (r) => (st.sort.key === 'name' ? r.s.name : r.n[st.sort.key]);
        list = list.sort((a, b) => {
          const x = val(a), y = val(b);
          if (typeof x === 'string') return x.localeCompare(y, 'tr') * st.sort.dir;
          if (none(x)) return 1;
          if (none(y)) return -1;
          return (x - y) * st.sort.dir;
        });
      }
      const ret = (x, dp = 1) => `<td class="num ${dirCls(x)}">${pct(x, dp)}</td>`;
      $('#mt-table').innerHTML = `<div class="tbl-wrap"><table class="tbl wt"><tr>${COLS.map(([k, l, n]) =>
        `<th data-k="${k}" style="cursor:pointer${n ? ';text-align:right' : ''}" title="Sıralamak için tıkla">${l}${st.sort.key === k ? (st.sort.dir < 0 ? ' ↓' : ' ↑') : ''}</th>`).join('')}</tr>
        ${list.map(({ s, n }) => `<tr style="cursor:pointer" onclick="location.hash='#/hisse/${s.symbol}'"><td style="white-space:nowrap"><b>${esc(s.name)}</b> <span class="muted small m-hide">${s.symbol}</span></td>
          <td class="num">${price(s, n.price)}</td>${ret(n.change_1d, 2)}${ret(n.change_1w)}${ret(n.change_1m)}${ret(n.change_3m)}${ret(n.change_1y)}${ret(n.change_5y)}
          <td class="num">${num(n.rsi_14, 0)}</td><td class="num ${dirCls(n.vs_sma_200)}" title="Fiyat 200 günlük ortalamasının ne kadar üstünde ya da altında">${pct(n.vs_sma_200, 1)}</td></tr>`).join('')}</table></div>`;
      $('#mt-table-hint').textContent = liveAny() ? `Fiyat ve gün: ${Live.tag(st.live)} · RSI: ${fdate(d.as_of)} kapanışı` : `${fdate(d.as_of)} kapanışı`;
      $$('#mt-table th').forEach((th) => (th.onclick = () => {
        const k = th.dataset.k;
        if (st.sort.key === k) st.sort.dir = -st.sort.dir; else st.sort = { key: k, dir: k === 'name' ? 1 : -1 };
        table();
      }));
    };

    // the four metals in lira from a common start (= 100), and the gold/silver ratio over the same window
    const drawCharts = () => {
      const [, , text, mod] = RANGES.find((r) => r[0] === st.range);
      const from = back(d.as_of, { '-1 month': 1, '-3 months': 3, '-1 year': 12, '-5 years': 60 }[mod]);
      const idx = S.dates.map((x, i) => (x >= from ? i : -1)).filter((i) => i >= 0);
      const liveDay = liveAny() ? st.live.day : null;
      const narrow = window.matchMedia('(max-width: 600px)').matches;      // a phone: fewer dates along the bottom
      const labels = idx.map((i) => fdate(S.dates[i])).concat(liveDay ? [fdate(liveDay)] : []);
      const lines = LINES.filter(([id]) => by[id] && S[id]).map(([id, name, color]) => {
        const raw = idx.map((i) => S[id][i]).concat(liveDay ? [now(by[id]).price] : []);
        // 100 is the close the table's column for this window starts from, so the legend and the table say one number
        // (further back the series is weekly: its first point can be some days after that close)
        const ch = by[id][`change_${st.range}`];
        const base = !none(ch) && by[id].close > 0 && 1 + ch > 0 ? by[id].close / (1 + ch) : raw.find((x) => !none(x) && x > 0);
        return { id, name, color, data: raw.map((x) => (none(x) || !base ? null : (x / base) * 100)) };
      });
      $('#mt-legend').innerHTML = lines.map((l) => { const end = l.data.at(-1); return `<a href="#/hisse/${l.id}"><i style="background:${l.color}"></i>${esc(l.name)}
        <b class="num ${dirCls(end - 100)}">${none(end) ? '–' : pct(end / 100 - 1, 1)}</b></a>`; }).join('');
      chart('mt-chart', {
        type: 'line',
        data: { labels, datasets: lines.map((l) => ({ label: l.name, data: l.data, borderColor: l.color, backgroundColor: l.color, borderWidth: 2, pointRadius: 0,
          pointHoverRadius: 4, pointHoverBorderColor: css('--panel'), pointHoverBorderWidth: 2, tension: 0.2, spanGaps: true })) },
        options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
          plugins: { legend: { display: false }, tooltip: { ...tooltip, displayColors: true, boxWidth: 8, boxHeight: 8, boxPadding: 4,
            callbacks: { label: (c) => ` ${c.dataset.label}: ${num(c.parsed.y, 1)}` } } },
          scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: narrow ? 3 : 6, maxRotation: 0 } },
            y: { position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, ticks: { maxTicksLimit: 5 } } } },
      });
      $('#mt-chart-note').textContent = `Her maden ${text} başındaki fiyatı 100 sayılarak çizildi: 120, o günden beri lira olarak %20 arttı demektir.`
        + (lines.length < LINES.length ? ' Platin ve paladyumun geçmişi yüklenince çizgileri burada görünür.' : '');
      // ratio
      const gs = d.ratios.gold_silver;
      if (gs && S.XAUUSD && S.XAGUSD) {
        const r = idx.map((i) => (S.XAGUSD[i] ? S.XAUUSD[i] / S.XAGUSD[i] : null)).concat(liveDay ? [ratioNow(gs)] : []);
        lineChart('mt-ratio', labels, r, '#d4d3ce', { d: 1, ticks: 4 });      // a narrow card: fewer dates along the bottom than the helper's six
        $('#mt-ratio-hint').textContent = text;
        const gp = d.ratios.gold_platinum;
        const line = (label, x) => `<div class="row" style="cursor:default"><span style="flex:1">${label}</span><b class="num">${x}</b></div>`;
        $('#mt-ratio-text').innerHTML = `<div class="rows">
          ${line('Şimdi', num(ratioNow(gs), 1))}${line('1 yıl ortalaması', num(gs.avg_1y, 1))}${line('5 yıl ortalaması', num(gs.avg_5y, 1))}
          ${line('5 yılın en düşüğü – en yükseği', `${num(gs.min_5y, 1)} – ${num(gs.max_5y, 1)}`)}
          ${gp ? line('Altın / platin oranı (şimdi · 5 yıl ort.)', `${num(ratioNow(gp), 2)} · ${num(gp.avg_5y, 2)}`) : ''}</div>
          <p class="note" style="margin:10px 0 0">Bir ons altının kaç ons gümüş ettiği. Yüksek oran gümüşün altına göre ucuz, düşük oran pahalı olduğunu söyler; hangisinin ne zaman döneceğini söylemez.</p>`;
      } else {
        $('#mt-ratio-text').innerHTML = '<div class="empty">Oran için altın ve gümüş verisi gerekli</div>';
      }
    };

    // the range model (gold and silver only): the same block the symbol page shows, shorter
    const forecast = async () => {
      const sym = st.fc, box = $('#mt-fc');
      const metal = { ALTIN: 'Altın', XAUUSD: 'Altın', GUMUS: 'Gümüş', XAGUSD: 'Gümüş', PLATIN: 'Platin', PALADYUM: 'Paladyum' }[sym];
      const noModel = `<div class="empty">${metal} için tahmin modeli yok: aralık tahmini yalnızca altın ve gümüş için üretiliyor.
        Fiyatı, değişimleri ve grafiği için <a href="#/hisse/${sym}" style="color:var(--accent-text)">${metal.toLocaleLowerCase('tr')} sayfasına</a> bakabilirsin.</div>`;
      if (!d.forecasts || !d.forecasts[sym]) { box.innerHTML = GOLD_FC.has(sym) ? '<div class="empty">Tahmin henüz üretilmedi</div>' : noModel; return; }
      // a forecast of an earlier close than the prices above it: named as such, and past a few sessions not shown at all (app.js: fcAge)
      const lastDay = by[sym] ? by[sym].as_of : d.as_of;
      const known = fcAge(String(d.forecasts[sym]), lastDay);       // the answer names each forecast's day: no request for one that is out of date
      if (known.old) { box.innerHTML = fcGone(known); return; }
      box.innerHTML = skel(240);
      let f;
      try { f = await api(`/forecast/${sym}`); } catch { f = null; }
      if (st.fc !== sym || !document.getElementById('mt-fc')) return;
      if (!f || f.version !== 'gold-v1') { box.innerHTML = GOLD_FC.has(sym) ? '<div class="empty">Tahmin henüz üretilmedi</div>' : noModel; return; }
      const when = fcAge(f.as_of, lastDay);
      if (when.old) { box.innerHTML = fcGone(when); return; }
      const cur = f.currency === 'USD' ? '$' : '₺', dp = f.close > 1000 ? 0 : 2;
      const h20 = f.horizons.find((h) => h.days === 20) || f.horizons.at(-1);
      const auc = f.horizons.map((h) => h.direction_auc).filter((a) => !none(a)).map((a) => num(a, 2)).join(' / ') || '–';
      box.innerHTML = `
        ${when.age ? fcOldNote(when) : ''}${rangeBlock(f.horizons, f.close, cur, dp, 'mt-fc-draw', when, by[sym] ? now(by[sym]).price : null)}
        <div class="stats" style="margin:18px 0 16px">
          <div class="stat"><div class="l">Beklenen oynaklık (yıllık)</div><div class="v num">${pct(f.vol.forecast_ann, 1, false)}</div>
            <div class="d">son 5 yıl yüzdelik dilimi: ${num(f.vol.pctile_5y * 100, 0)}</div></div>
          <div class="stat"><div class="l">1 ayda yükseliş sıklığı</div><div class="v num">${pct(h20.up_rate_10y, 0, false)}</div><div class="d">son 10 yıl, medyan ${pct(h20.median_move_10y, 1)}</div></div>
          <div class="stat"><div class="l">200 günlük ortalamaya göre</div><div class="v num ${dirCls(f.trend.d_sma200)}">${pct(f.trend.d_sma200, 1)}</div><div class="d">zirveden ${pct(f.trend.dist_hi, 1)} · RSI ${num(f.trend.rsi, 0)}</div></div>
        </div>
        <div class="gfc-honest"><b>Yön tahmini: güvenilir bir sinyal yok.</b> Yön modelleri 2012'den beri her yıl ileri yürüyerek test edildi:
          AUC ${auc} (1 gün / 1 hafta / 1 ay; 0,50 yazı-tura demek). Bu yüzden ok yerine aralık gösteriyoruz: tahmin edilebilen şey fiyatın
          <i>ne kadar</i> oynayacağı, <i>hangi yöne</i> gideceği değil. Platin ve paladyum için model yok.</div>
        <p class="note" style="margin:12px 0 0">Aralıklar ${fdate(f.as_of)} kapanışından (${cur}${num(f.close, dp)}) hesaplandı.
          Makro tablo ve kural testleri: <a href="#/hisse/${sym}" style="color:var(--accent-text)">${esc(NAME[sym] || sym)} sayfası →</a> ${esc(f.disclaimer || 'Yatırım tavsiyesi değildir.')}</p>`;
      $('#mt-fc-draw').onclick = () => {      // the symbol's own page draws the band on its chart
        window.__pendingChart = [{ type: 'set_view', currency: f.currency },
          { type: 'hline', price: h20.p95, label: '1 ay %95', kind: 'resistance', gold: 1 }, { type: 'hline', price: h20.p84, label: '1 ay %84', kind: 'target', gold: 1 },
          { type: 'hline', price: h20.p16, label: '1 ay %16', kind: 'target', gold: 1 }, { type: 'hline', price: h20.p05, label: '1 ay %5', kind: 'support', gold: 1 }];
        location.hash = `#/hisse/${sym}`;
      };
    };

    const paint = () => {
      $('#mt-try').innerHTML = TRY_ROW.map(tile).join('');
      $('#mt-usd').innerHTML = USD_ROW.map(tile).join('');
      stats(); coins(); table(); drawCharts();
      $('#mt-sub').textContent = liveAny()
        ? `${Live.word(st.live)}: ${Live.when(st.live)} · dönem değişimleri ${fdate(d.as_of)} kapanışına kadarki günlük veriden`
        : `Son kapanış ${fdate(d.as_of)} · gram fiyatı lira, ons fiyatı dolar`;
    };
    paint();
    forecast();
    $$('#mt-range button').forEach((b) => (b.onclick = () => {
      $$('#mt-range button').forEach((x) => x.classList.toggle('on', x === b)); st.range = b.dataset.r; drawCharts();
    }));
    $$('#mt-fc-seg button').forEach((b) => (b.onclick = () => {
      $$('#mt-fc-seg button').forEach((x) => x.classList.toggle('on', x === b)); st.fc = b.dataset.s; forecast();
    }));
    Live.header('instrument', d.as_of, `Son kapanış: ${fdate(d.as_of)}`);
    let seen = '';
    Live.watch('instrument', (a) => {
      const key = `${a.as_of}|${a.rows.length}`;
      st.live = a;
      if (key === seen || !document.getElementById('mt-table')) return;      // nothing new since the last look
      seen = key;
      paint();
    });
  };
})();
