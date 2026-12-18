// FinSent - the stock chart's indicators: moving averages, Bollinger, RSI and MACD under the price, and another
// symbol drawn over it for comparison. app.js (drawPrice) builds the chart and hands it here; the choices are kept
// in localStorage, so a stock opened next shows the same view. The formulas are the strategy engine's
// (strategy/engine.js, tested there), loaded the first time one of them is switched on: the default view (SMA 50/200)
// needs none of it.
(function () {
  'use strict';

  // ---- pure: chart indicator helpers (backend/tests/js/chart-ind.test.js) ----
  const IND_KEYS = ['sma', 'ema', 'bb', 'rsi', 'macd'];
  const IND_DEFAULT = Object.freeze({ sma: true, ema: false, bb: false, rsi: false, macd: false, cmp: null });
  const CMP_SYM = /^[A-Z0-9][A-Z0-9._-]{0,19}$/;
  // what was stored (or nothing, or something broken) -> a whole set of choices; `cmp` is null, 'bench' (the market's
  // own benchmark, whichever market the stock is in) or a symbol
  function indPrefs(raw) {
    const o = raw && typeof raw === 'object' ? raw : {};
    const out = {};
    for (const k of IND_KEYS) out[k] = typeof o[k] === 'boolean' ? o[k] : IND_DEFAULT[k];
    const c = typeof o.cmp === 'string' ? o.cmp.trim() : '';
    out.cmp = c === 'bench' ? 'bench' : CMP_SYM.test(c.toUpperCase()) ? c.toUpperCase() : null;
    return out;
  }
  // A pane's points on every bar of the price chart: a bar without a value yet (the first 13 of RSI 14) is a gap,
  // not left out, so bar k is the k-th point on both charts and their scrolling can be tied by bar number.
  const withGaps = (times, values) => times.map((t, i) => (Number.isFinite(values[i]) ? { time: t, value: values[i] } : { time: t }));
  // Another symbol's closes on this chart's bars: each bar takes the other's last close at or before its time (the
  // two markets need not trade at the same moments), and the line starts where both have a price, at this symbol's
  // own price there, so the gap between the two lines is the difference in return since the start of the range.
  // A close is carried at most maxGap seconds: past that (a suspended stock, a feed that stopped) the bar is a gap,
  // not a flat line that reads as current, and both returns are taken up to the last bar the two share (`to`).
  // times: ascending ('YYYY-MM-DD' strings or epoch seconds, as the chart's own); -> null when they never overlap
  const secOf = (t) => (typeof t === 'number' ? t : Date.parse(`${t}T00:00:00Z`) / 1000);
  function compareSeries(times, closes, cTimes, cCloses, maxGap = Infinity) {
    const at = new Array(times.length).fill(null);
    let j = -1;
    for (let i = 0; i < times.length; i++) {
      while (j + 1 < cTimes.length && cTimes[j + 1] <= times[i]) j++;
      if (j >= 0 && cCloses[j] > 0 && secOf(times[i]) - secOf(cTimes[j]) <= maxGap) at[i] = cCloses[j];
    }
    const i0 = at.findIndex((v, i) => v > 0 && closes[i] > 0);
    if (i0 < 0) return null;
    const k = closes[i0] / at[i0];
    let last = at.length - 1;
    while (!(at[last] > 0 && closes[last] > 0)) last--;
    return {
      values: at.map((v, i) => (i >= i0 && v > 0 ? v * k : null)),
      from: i0,
      to: last,
      own: closes[last] / closes[i0] - 1,
      other: at[last] / at[i0] - 1,
    };
  }
  // how long a compared symbol's close may stand in for bars it has none on: daily and longer bars cover a long
  // holiday (Kurban Bayramı can close a market for nine days) or three of the chart's own bars; intraday bars a
  // weekend with a holiday
  function cmpMaxGap(times, intraday) {
    if (intraday) return 4 * 86400;
    const st = [];
    for (let i = 1; i < times.length; i++) st.push(secOf(times[i]) - secOf(times[i - 1]));
    st.sort((a, b) => a - b);
    return Math.max(10 * 86400, 3 * (st[st.length >> 1] || 0));
  }
  // ---- end pure ----

  const KEY = 'finsent.chartInd';
  let prefs = indPrefs((() => { try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch { return null; } })());
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(prefs)); } catch { /* private window */ } };

  let engine = null, engineWarned = false;
  const loadEngine = () => (engine ||= window.FinSentEngine ? Promise.resolve(window.FinSentEngine) : new Promise((ok, no) => {
    const s = document.createElement('script');
    s.src = document.querySelector('meta[name="engine-src"]')?.content || '/assets/strategy/engine.js';      // app.html: with its version
    s.onload = () => (window.FinSentEngine ? ok(window.FinSentEngine) : no(new Error('engine')));
    s.onerror = () => no(new Error('engine'));
    document.head.appendChild(s);
  }).catch((e) => { engine = null; throw e; }));

  const C = { sma50: 'rgba(212,211,206,.55)', sma200: 'rgba(110,109,104,.8)', ema20: '#6fa8dc', ema50: '#d98bb0',
    bb: 'rgba(179,146,214,.6)', bbMid: 'rgba(179,146,214,.35)', rsi: '#dcae57', macd: '#6fa8dc', sig: '#dcae57', cmp: '#4fb3bf' };
  const LINE = { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
  const TOUCH = { handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true } };

  let ctx = null;             // the chart drawn last (app.js drawPrice)
  let drawn = { chart: null, series: [] };
  // RSI and MACD each get a small chart of their own under the price (#st-panes): Lightweight Charts 4 has one
  // price axis per side, so in the price chart their bands would be labelled with prices. Scrolling, zoom and the
  // crosshair's bar are tied to the price chart (link).
  let panes = [];             // { chart, el, series, key }
  let unlink = [];
  let vals = new Map();       // bar time -> { rsi, macd, sig, cmp } for the legend
  let cmpInfo = null;
  let token = 0;
  const cmpCache = new Map();

  const benchOf = (market) => MARKETS[market] || MARKETS.bist;      // app.js's markets (a global of the page)
  const cmpSymbol = (c) => (prefs.cmp === 'bench' ? benchOf(c.market).benchmark : prefs.cmp);
  const cmpName = (c, s) => (s === benchOf(c.market).benchmark ? benchOf(c.market).benchName : s);

  function clear() {
    if (drawn.chart && ctx && drawn.chart === ctx.chart) {
      drawn.series.forEach((s) => { try { drawn.chart.removeSeries(s); } catch { /* chart rebuilt */ } });
    }
    drawn = { chart: ctx?.chart || null, series: [] };
    unlink.forEach((f) => { try { f(); } catch { /* chart rebuilt */ } });
    unlink = [];
    panes.forEach((p) => { try { p.chart.remove(); } catch { /* gone with the page */ } p.el.remove(); });
    panes = [];
    vals = new Map();
    cmpInfo = null;
  }

  function addPane(x, key, label) {
    const host = document.getElementById('st-panes');
    if (!host) return null;
    const el = document.createElement('div');
    el.className = 'ind-pane';
    el.innerHTML = `<div class="ind-pane-l">${label}</div>`;
    host.appendChild(el);
    const chart = LightweightCharts.createChart(el, {
      autoSize: true,
      layout: { background: { type: 'solid', color: 'transparent' }, textColor: '#6e6d68', fontFamily: 'Inter', fontSize: 11, attributionLogo: false },
      grid: { vertLines: { color: 'rgba(255,255,255,.025)' }, horzLines: { color: 'rgba(255,255,255,.04)' } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.14, bottom: 0.08 } },
      timeScale: { borderVisible: false, visible: false, timeVisible: x.intraday, secondsVisible: false },
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal, vertLine: { color: 'rgba(255,255,255,.18)', labelBackgroundColor: '#18181b' },
        horzLine: { visible: false, labelVisible: false } },
      localization: { locale: 'tr-TR', priceFormatter: (v) => num(v, key === 'rsi' || Math.abs(v) >= 100 ? 0 : 2) },
      ...TOUCH,
    });
    const p = { chart, el, key, series: null };
    panes.push(p);
    return p;
  }

  // the panes follow the price chart: the same bars in view, the crosshair's bar, one price-axis width, and the
  // dates under the lowest chart only
  function link(x) {
    const main = x.chart, all = [main, ...panes.map((p) => p.chart)];
    main.applyOptions({ timeScale: { visible: !panes.length } });
    if (!panes.length) return;
    panes.forEach((p, i) => p.chart.applyOptions({ timeScale: { visible: i === panes.length - 1 } }));
    let busy = false;
    all.forEach((c) => {
      const f = (r) => {
        if (busy || !r) return;
        busy = true;
        all.forEach((o) => { if (o !== c) o.timeScale().setVisibleLogicalRange(r); });
        busy = false;
      };
      c.timeScale().subscribeVisibleLogicalRangeChange(f);
      unlink.push(() => c.timeScale().unsubscribeVisibleLogicalRangeChange(f));
    });
    const r = main.timeScale().getVisibleLogicalRange();
    if (r) panes.forEach((p) => p.chart.timeScale().setVisibleLogicalRange(r));
    const cross = (e) => panes.forEach((p) => {
      const v = e.time === undefined ? undefined : vals.get(e.time)?.[p.key];
      if (Number.isFinite(v)) p.chart.setCrosshairPosition(v, e.time, p.series); else p.chart.clearCrosshairPosition();
    });
    main.subscribeCrosshairMove(cross);
    unlink.push(() => main.unsubscribeCrosshairMove(cross));
    const widths = () => {
      if (!panes.length || panes[0].chart !== all[1]) return;        // redrawn meanwhile
      const w = Math.max(...all.map((c) => c.priceScale('right').width()));
      if (w > 0) all.forEach((c) => c.applyOptions({ rightPriceScale: { minimumWidth: w } }));
    };
    requestAnimationFrame(() => requestAnimationFrame(widths));
  }

  // ctx: { chart, candle, el, T, closes, intraday, interval, unit, currency, range, sym, market, onLegend }
  async function draw(c) {
    if (c) ctx = c;
    if (!ctx) return;
    const my = ++token, x = ctx, { chart, T, closes } = x;
    clear();
    chart.applyOptions({ timeScale: { visible: true } });
    const live = () => my === token && ctx === x;
    const add = (kind, opts, data, on = chart) => { const s = on[kind](opts); s.setData(data); if (on === chart) drawn.series.push(s); return s; };
    const pts = (arr) => arr.map((v, i) => ({ time: T[i], value: v })).filter((p) => Number.isFinite(p.value));
    const put = (i, k, v) => { if (Number.isFinite(v)) { const o = vals.get(T[i]) || {}; o[k] = v; vals.set(T[i], o); } };

    if (prefs.sma) {
      add('addLineSeries', { ...LINE, color: C.sma50 }, pts(sma(closes, 50)));
      add('addLineSeries', { ...LINE, color: C.sma200 }, pts(sma(closes, 200)));
    }
    keys();
    // the engine's indicators: if its script cannot be loaded, only they are left out (said once, not on every
    // range change); the compared line and the keys need none of it
    let E = null;
    if (prefs.ema || prefs.bb || prefs.rsi || prefs.macd) {
      try { E = await loadEngine(); } catch { if (live() && !engineWarned) { engineWarned = true; toast('Göstergeler yüklenemedi'); } }
      if (!live()) return;
    }
    if (E) {
      const ta = E.ta;
      if (prefs.ema) {
        add('addLineSeries', { ...LINE, color: C.ema20 }, pts(ta.ema(closes, 20)));
        add('addLineSeries', { ...LINE, color: C.ema50 }, pts(ta.ema(closes, 50)));
      }
      if (prefs.bb) {
        const b = ta.bollinger(closes, 20, 2);
        add('addLineSeries', { ...LINE, color: C.bb }, pts(b.upper));
        add('addLineSeries', { ...LINE, color: C.bbMid, lineStyle: LightweightCharts.LineStyle.Dashed }, pts(b.mid));
        add('addLineSeries', { ...LINE, color: C.bb }, pts(b.lower));
      }
      if (prefs.rsi) {
        const r = ta.rsi(closes, 14), p = addPane(x, 'rsi', 'RSI (14)');
        if (p) {
          p.series = add('addLineSeries', { ...LINE, color: C.rsi, lineWidth: 1.5, autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }, withGaps(T, r), p.chart);
          [30, 70].forEach((v) => p.series.createPriceLine({ price: v, color: 'rgba(255,255,255,.2)', lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: false }));
          r.forEach((v, i) => put(i, 'rsi', v));
        }
      }
      if (prefs.macd) {
        const m = ta.macd(closes, 12, 26, 9), p = addPane(x, 'macd', 'MACD (12, 26, 9)'), up = 'rgba(53,173,110,.45)', dn = 'rgba(194,65,59,.45)';
        if (p) {
          add('addHistogramSeries', { priceLineVisible: false, lastValueVisible: false },
            T.map((t, i) => (Number.isFinite(m.hist[i]) ? { time: t, value: m.hist[i], color: m.hist[i] >= 0 ? up : dn } : { time: t })), p.chart);
          p.series = add('addLineSeries', { ...LINE, color: C.macd }, withGaps(T, m.macd), p.chart);
          add('addLineSeries', { ...LINE, color: C.sig }, withGaps(T, m.signal), p.chart);
          m.macd.forEach((v, i) => { put(i, 'macd', v); put(i, 'sig', m.signal[i]); });
        }
      }
      link(x);
    }
    if (prefs.cmp) await compare(x, live, add, put);
    if (live()) { keys(); x.onLegend?.(); }
  }

  async function compare(x, live, add, put) {
    const s = cmpSymbol(x);
    if (!s || s === x.sym) return;
    const k = `${s}|${x.interval}|${x.range}|${x.currency}`;
    let m = cmpCache.get(k);
    if (!m) {
      try { m = await api(`/market/${encodeURIComponent(s)}?range=${x.range}&interval=${x.interval}${x.currency ? `&currency=${x.currency}` : ''}`); } catch (e) {
        if (!live()) return;
        // only a symbol that does not exist is forgotten: a dropped connection keeps the choice for the next draw
        if (e.status === 404) {
          toast(`${s} bulunamadı`);
          if (prefs.cmp !== 'bench') { prefs.cmp = null; save(); syncMenu(); }
        } else toast(`${s} için karşılaştırma verisi şimdilik alınamadı`);
        return;
      }
      cmpCache.set(k, m);
    }
    if (!live()) return;
    const bars = (m.bars || []).filter((b) => b.close !== null);
    const r = compareSeries(x.T, x.closes, bars.map((b) => barTime(b, x.intraday)), bars.map((b) => Number(b.close)), cmpMaxGap(x.T, x.intraday));
    if (!r) { toast(`${s} bu aralıkta veri vermiyor`); return; }
    add('addLineSeries', { ...LINE, color: C.cmp, lineWidth: 1.5 }, r.values.map((v, i) => ({ time: x.T[i], value: v })).filter((p) => p.value !== null));
    r.values.forEach((v, i) => put(i, 'cmp', v === null ? NaN : (v / x.closes[r.from]) - 1));
    cmpInfo = { sym: s, name: cmpName(x, s), own: r.own, other: r.other, until: r.to < x.T.length - 1 ? x.T[r.to] : null };
  }

  // the line keys under the chart (the note's first spans)
  function keys() {
    const box = document.getElementById('ind-keys');
    if (!box || !ctx) return;
    const k = (color, text, dash = false) => `<span><span class="line-key" style="background:${dash ? 'none' : color};${dash ? `border-top:1px dashed ${color};height:0` : ''}"></span>${text}</span>`;
    const u = ctx.unit;
    box.innerHTML = [
      prefs.sma ? k('#d4d3ce', `50 ${u} ort.`) + k('#6e6d68', `200 ${u} ort.`) : '',
      prefs.ema ? k(C.ema20, 'EMA 20') + k(C.ema50, 'EMA 50') : '',
      prefs.bb ? k(C.bb, 'Bollinger (20, 2)') : '',
      prefs.macd ? k(C.macd, 'MACD') + k(C.sig, 'MACD sinyali') : '',
      cmpInfo ? k(C.cmp, `${esc(cmpInfo.name)}: aralığın başında ${esc(ctx.sym)} ile eşitlendi · dönemde <b class="${cmpInfo.other >= 0 ? 'up' : 'down'}">${pct(cmpInfo.other, 1)}</b>
        <span class="muted">(${esc(ctx.sym)} ${pct(cmpInfo.own, 1)})${cmpInfo.until !== null ? ` · ${esc(cmpInfo.name)} verisi ${untilText(cmpInfo.until)} tarihinde bitiyor` : ''}</span>`) : '',
    ].join('');
    const n = IND_KEYS.filter((x) => prefs[x]).length + (prefs.cmp ? 1 : 0);
    const badge = document.getElementById('ind-n');
    if (badge) badge.textContent = n ? String(n) : '';
  }

  // a bar's time as the key writes it: 'YYYY-MM-DD' or epoch seconds (intraday; app.js barTime reads the market's
  // own clock as UTC, so it is shown in UTC to read the same as the chart's axis)
  const untilText = (t) => (typeof t === 'number'
    ? new Date(t * 1000).toLocaleString('tr-TR', { timeZone: 'UTC', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
    : new Date(`${t}T00:00:00Z`).toLocaleDateString('tr-TR', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' }));

  // what the legend adds for the bar under the cursor
  function legend(t) {
    const v = vals.get(t);
    if (!v) return '';
    return [
      v.rsi !== undefined ? `<span>RSI <b>${num(v.rsi, 0)}</b></span>` : '',
      v.macd !== undefined ? `<span>MACD <b>${num(v.macd, 2)}</b>${v.sig !== undefined ? ` / ${num(v.sig, 2)}` : ''}</span>` : '',
      v.cmp !== undefined && cmpInfo ? `<span style="color:${C.cmp}">${esc(cmpInfo.name)} ${pct(v.cmp, 1)}</span>` : '',
    ].join('');
  }

  // ---- the menu: built once the page knows the stock's market
  function menuHtml(market, sym) {
    const B = benchOf(market), custom = prefs.cmp && prefs.cmp !== 'bench' ? prefs.cmp : null;
    const box = (k, label, sub = '') => `<label class="ind-opt"><input type="checkbox" data-k="${k}"${prefs[k] ? ' checked' : ''}><span>${label}${sub ? `<span class="muted small">${sub}</span>` : ''}</span></label>`;
    const radio = (v, label) => `<label class="ind-opt"><input type="radio" name="ind-cmp" value="${esc(v)}"${(prefs.cmp || '') === v ? ' checked' : ''}><span>${label}</span></label>`;
    return `<div class="ind-h">Göstergeler</div>
      ${box('sma', 'Hareketli ortalama 50 / 200')}${box('ema', 'Üssel ortalama (EMA) 20 / 50')}${box('bb', 'Bollinger bandı (20, 2)')}
      ${box('rsi', 'RSI (14)', 'alt bölmede')}${box('macd', 'MACD (12, 26, 9)', 'alt bölmede')}
      <div class="ind-h">Karşılaştır</div>
      ${radio('', 'Yok')}${B.benchmark !== sym ? radio('bench', esc(B.benchName)) : ''}${custom && custom !== sym ? radio(custom, esc(custom)) : ''}
      <form class="ind-cmp" id="ind-cmp-form" autocomplete="off"><input id="ind-sym" maxlength="20" placeholder="Başka sembol (ör. GARAN)" aria-label="Karşılaştırılacak sembol" autocapitalize="characters" spellcheck="false">
        <button class="btn" type="submit">Ekle</button></form>`;
  }
  let menuAt = null;          // { market, sym } the menu was built for
  function syncMenu() {
    const el = document.getElementById('ind-menu');
    if (!el || !menuAt) return;
    el.innerHTML = menuHtml(menuAt.market, menuAt.sym);
    keys();
  }
  function mount(market, sym) {
    const el = document.getElementById('ind-menu'), btn = document.getElementById('ind-btn');
    if (!el || !btn) return;
    menuAt = { market, sym };
    syncMenu();
    const open = (on) => { el.hidden = !on; btn.setAttribute('aria-expanded', String(on)); };
    // the ⋯ popover (app.js stockTools) sits at the same spot: opening this one closes it
    btn.onclick = (e) => {
      e.stopPropagation();
      if (el.hidden && document.getElementById('px-card')?.classList.contains('more-open')) {
        document.getElementById('px-card').classList.remove('more-open');
        document.getElementById('more-btn')?.setAttribute('aria-expanded', 'false');
      }
      open(el.hidden);
    };
    el.onclick = (e) => e.stopPropagation();
    el.onchange = (e) => {
      const t = e.target;
      if (t.type === 'checkbox' && IND_KEYS.includes(t.dataset.k)) prefs[t.dataset.k] = t.checked;
      else if (t.name === 'ind-cmp') prefs.cmp = t.value || null;
      else return;
      save(); draw();
    };
    el.onsubmit = (e) => {
      e.preventDefault();
      const v = document.getElementById('ind-sym').value.trim().toLocaleUpperCase('tr').replace(/İ/g, 'I');
      if (!CMP_SYM.test(v)) { toast('Geçerli bir sembol yaz (ör. GARAN, XU100, BTCUSDT)'); return; }
      if (v === sym) { toast('Hisseyi kendisiyle karşılaştıramazsın'); return; }
      prefs.cmp = v; save(); syncMenu(); draw();
    };
    open(false);
  }
  // one listener for the page's life: a tap elsewhere or Escape closes the menu
  const close = () => {
    const el = document.getElementById('ind-menu');
    if (el && !el.hidden) { el.hidden = true; document.getElementById('ind-btn')?.setAttribute('aria-expanded', 'false'); }
  };
  document.addEventListener('click', close);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

  window.ChartInd = { draw, legend, mount, prefs: () => ({ ...prefs }) };
})();
