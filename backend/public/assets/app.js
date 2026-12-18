// FinSent dashboard - hash-routed single page app over the PHP API.
'use strict';

// ------------------------------------------------------------------ helpers
// A missing element yields a detached stand-in, so late responses from a page the user
// already left write into nothing instead of throwing.
const $ = (s, el = document) => el.querySelector(s) || document.createElement('div');
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const nf = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
const num = (v, d = 2) => (v === null || v === undefined || isNaN(v) ? '–' : nf(d).format(Number(v)));
const pct = (v, d = 2, sign = true) => (v === null || v === undefined || isNaN(v) ? '–' : `${sign && v > 0 ? '+' : ''}${nf(d).format(v * 100)}%`);
const dirCls = (v) => (v > 0 ? 'up' : v < 0 ? 'down' : 'flat');
const arrow = (v) => (v > 0 ? '▲' : v < 0 ? '▼' : '•');
const chg = (v, d = 2) => `<span class="chg ${dirCls(v)} num">${arrow(v)} ${pct(v, d)}</span>`;
const money = (v) => {
  if (v === null || v === undefined) return '–';
  const a = Math.abs(v);
  if (a >= 1e9) return `${num(v / 1e9, 1)} mr ₺`;
  if (a >= 1e6) return `${num(v / 1e6, 1)} mn ₺`;
  return `${num(v, 0)} ₺`;
};
// ------------------------------------------------------------------ markets
// Borsa İstanbul is the home market, with everything built on it (KAP, custody, broker
// distribution, funds, the model). Crypto pairs and US stocks are priced in dollars and have the
// pages that need prices only: market, chart, pairs, the scan, the strategy lab, paper portfolios.
const MARKETS = {
  bist: { name: 'BIST', long: 'Borsa İstanbul', currency: 'TRY', benchmark: 'XU100', benchName: 'BIST 100', asset: 'Hisse', search: 'Hisse, altın, döviz ara… (THYAO, altın, dolar)', pair: 'PGSUS/THYAO' },
  crypto: { name: 'Kripto', long: 'Kripto paralar', currency: 'USD', benchmark: 'BTCUSDT', benchName: 'Bitcoin', asset: 'Coin', search: 'Coin, hisse, altın ara… (BTC, ETH, altın)', pair: 'ETHUSDT/BTCUSDT' },
  us: { name: 'ABD', long: 'ABD hisseleri', currency: 'USD', benchmark: 'SPX', benchName: 'S&P 500', asset: 'Hisse', search: 'Hisse, coin, altın ara… (AAPL, NVDA, dolar)', pair: 'AAPL/MSFT' },
};
const BIST_ONLY = new Set(['bildirimler', 'sinyaller', 'model', 'takas', 'akd', 'fonlar', 'viop', 'tarayici']);
let MARKET = (() => { try { const m = localStorage.getItem('finsent.market'); return MARKETS[m] ? m : 'bist'; } catch { return 'bist'; } })();
// decimals a price needs: 2 from one upwards, four significant digits below (a coin can cost a millionth of a dollar)
const pxDec = (p) => { const a = Math.abs(Number(p)); return !isFinite(a) || a === 0 || a >= 1 ? 2 : Math.min(12, 3 - Math.floor(Math.log10(a))); };
const px = (v) => (v === null || v === undefined || isNaN(v) ? '–' : num(v, pxDec(v)));
// decimals of a metal's or a currency's price, the same wherever it is printed (the market page's tiles, the metals
// page, the search box, the symbol page): a currency pair to four, anything else to two from ten upwards and three below
const instDec = (symbol, v) => (/^(USD|EUR)TRY$/.test(symbol) ? 4 : Math.abs(Number(v)) >= 10 ? 2 : 3);
const cashIn = (v, currency = 'TRY') => {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return '–';
  if (currency !== 'USD') return money(Number(v));
  const a = Math.abs(v), s = v < 0 ? '−' : '';
  if (a >= 1e9) return `${s}$${num(a / 1e9, 1)} mr`;
  if (a >= 1e6) return `${s}$${num(a / 1e6, 1)} mn`;
  return `${s}$${num(a, a >= 1000 ? 0 : 2)}`;
};
const MONTHS = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
const fdate = (s, time = false) => {
  if (!s) return '–';
  const d = new Date(String(s).replace(' ', 'T'));
  if (isNaN(d)) return esc(s);
  const base = `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
  return time ? `${base}, ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` : base;
};

async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch(`/api${path}`, { headers: { 'Content-Type': 'application/json' }, ...opts });
  } catch (e) {
    if (e.name === 'AbortError') throw e;          // the page took the question back (a newer search): nothing is wrong
    // on a shared copy this is how an ended sign-in looks: the request is sent off to the sign-in page of another site
    window.dispatchEvent(new Event('finsent:unreachable'));
    throw e;
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) window.dispatchEvent(new Event('finsent:signedout'));
  // a paid model call was (or would have been) made: the day's count on screen is out of date
  if (opts.method === 'POST' && /^\/(strategy\/(generate|fix|review)|analyze|insights\/|social\/)/.test(path)) window.dispatchEvent(new Event('finsent:llm'));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
  return data;
}
// the owner of the copy (at home: always); a guest is not shown the operator's commands and task names
const isOwner = () => !window.finsentMe || window.finsentMe().owner !== false;
function toast(msg) {
  const t = $('#toast'); t.textContent = msg; t.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove('show'), 2800);
}
function countUp(el, to, d = 2, dur = 700) {
  const start = performance.now(), run = (el._count = (el._count || 0) + 1);       // a later value written to the element ends the count (el._count moves on)
  const step = (now) => {
    if (el._count !== run) return;
    const k = Math.min(1, (now - start) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = num(to * e, d);
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
const skel = (h = 120) => `<div class="skeleton" style="height:${h}px"></div>`;

// ------------------------------------------------------------------ live prices
// Between two daily closes the pipeline keeps the latest price of every symbol (market_live,
// GET /api/live): Borsa İstanbul about 15 minutes behind, crypto and US as fresh as the job that
// fetches them. A page that shows prices watches the markets it needs: each is asked for once
// when the page opens and once more every three minutes while the tab is in sight. With no live
// rows nothing changes: a watcher is told of an empty answer and the page keeps its daily closes.
const ftime = (s) => {      // "7 Ara 14:45" from "2026-12-07 14:45:00"
  const d = new Date(String(s || '').replace(' ', 'T'));
  return isNaN(d) ? '' : `${d.getDate()} ${MONTHS[d.getMonth()]} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};
const Live = (() => {
  const EVERY = 180e3;
  const kept = {};            // market -> { at, answer }
  const asking = {};          // market -> the request in flight
  let watchers = [];          // [{ market, fn }] of the page on screen
  let beats = [];             // what else that page repeats on the same beat (the stock page's quote)
  const taps = [];            // listeners that outlive the pages: told of every answer a page asked for, they ask for nothing (the brand mark)
  let last = Date.now();
  const ask = (market) => (asking[market] ||= api(`/live?market=${market}`).then((a) => {
    a.map = Object.fromEntries((a.rows || []).map((r) => [r.symbol, r]));
    kept[market] = { at: Date.now(), answer: a };
    taps.forEach((fn) => { try { fn(market, a); } catch (e) { console.error(e); } });
    return a;
  }).catch(() => kept[market]?.answer || null).finally(() => { delete asking[market]; }));
  // a watcher of a page the user has left is not told
  const tell = (list, market, a) => { if (a) list.filter((w) => w.market === market && watchers.includes(w)).forEach((w) => { try { w.fn(a); } catch (e) { console.error(e); } }); };
  const refresh = () => {
    last = Date.now();
    const now = watchers.slice();
    for (const market of new Set(now.map((w) => w.market))) ask(market).then((a) => tell(now, market, a));
    beats.slice().forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
  };
  setInterval(() => { if (!document.hidden && (watchers.length || beats.length)) refresh(); }, EVERY);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - last > EVERY && (watchers.length || beats.length)) refresh(); });
  return {
    // fn(answer) now and after every refresh; answer.map is symbol -> row
    watch(market, fn) {
      const w = { market, fn }, k = kept[market];
      watchers.push(w);
      if (k && Date.now() - k.at < EVERY) Promise.resolve().then(() => tell([w], market, k.answer));
      else ask(market).then((a) => tell([w], market, a));
    },
    every(fn) { beats.push(fn); },
    // the last answer held for a market, if it is still fresh (no request is made): the search box reads prices from it
    held(market) { const k = kept[market]; return k && Date.now() - k.at < 2 * EVERY ? k.answer : null; },
    // The page's answer for a market without a request of its own, or null: the one in flight (a beat runs right after
    // refresh starts the page's requests, so held() would still give the answer of the beat before), else one from
    // this beat.
    latest(market) { const k = kept[market]; return asking[market] || (k && Date.now() - k.at < EVERY ? Promise.resolve(k.answer) : null); },
    // one answer for a market, from what is held or asked for once; it watches nothing
    once(market) { const a = this.held(market); return a ? Promise.resolve(a) : ask(market); },
    // fn(market, answer) whenever a page's request for a market is answered; it stays through page changes and causes no request
    tap(fn) { taps.push(fn); },
    // Another page. `page` counts them: a page that waited for an answer compares it with what it
    // was when it began, and stops if the user has moved on (it would watch for a page that is gone).
    page: 0,
    reset() { watchers = []; beats = []; this.page++; },
    // The date in the header. `text` is what the page says of its last daily close; once a market's
    // live prices are of a later day than `day`, the header says when they are from and how far behind.
    header(market, day, text, same = false) {
      $('#asof').textContent = text;
      if (day) this.watch(market, (a) => { $('#asof').textContent = Live.newer(a, day, same) ? Live.stamp(a) : text; });
    },
    // are the live rows of a later day than the last daily close (`same`: or of that day, for a market that never closes)?
    newer: (a, day, same = false) => !!(a && a.rows && a.rows.length && a.day && day && (same ? a.day >= String(day).slice(0, 10) : a.day > String(day).slice(0, 10))),
    // how far behind the source the prices run; nothing to say of it once the session is over
    // One symbol's live row, when its own bar is of a later day than `day`. The "instrument" market is
    // several markets (the index stops at 18:00, the metals trade into the night): each row is judged by its own bar.
    of(a, symbol, day, same = false) {
      const q = a && a.map ? a.map[symbol] : null, on = q && q.bar_time ? String(q.bar_time).slice(0, 10) : '', d = day ? String(day).slice(0, 10) : '';
      return q && on && d && (same ? on >= d : on > d) ? q : null;
    },
    lag: (a) => (a && a.session === 'closed' ? 'seans kapalı' : a && a.delay_min > 0 ? `${a.delay_min} dk gecikmeli` : ''),
    stamp: (a) => `Fiyatlar: ${ftime(a.as_of)}${Live.lag(a) ? ` · ${Live.lag(a)}` : ''}`,
    // what a number taken from a live row is marked with: "Gün içi" and "7 Ara 14:45 · 15 dk gecikmeli",
    // or "Son fiyat" and "4 Ara 18:05 · seans kapalı" between the close and the day's finished bar
    word: (a) => (a.session === 'closed' ? 'Son fiyat' : 'Gün içi'),
    when: (a) => [ftime(a.as_of), Live.lag(a)].filter(Boolean).join(' · '),
    tag: (a) => `${Live.word(a).toLocaleLowerCase('tr')} · ${Live.when(a)}`,
    short: (a) => `${Live.word(a).toLocaleLowerCase('tr')} · ${ftime(a.as_of)}`,                 // for a card's corner
    change: (q) => (q && q.change_pct !== null && q.change_pct !== undefined ? q.change_pct / 100 : null),
  };
})();

// ------------------------------------------------------------------ brand mark
// The crossbar of the F is the BIST 100's last 20 daily closes and the tile at its tip is today:
// green or red by the day's direction, breathing while the session is open (assets/brand-mark.js).
// The mark repeats no request of its own. Its closes are the market page's own summary; today's
// value and the session come with the live answers of whatever page is on screen (Live.tap). Only
// when the app opens on another page does it ask, once, for the summary and two one-row answers.
// A page without prices so leaves it where it was. Without the script, without data or after any
// error the drawing written into the page stays: the resting line with a gold tile.
const Brand = (() => {
  const B = window.BrandMark;
  const STOCK = 'THYAO';      // any listed stock with a live row: only the exchange's session flag is read from its answer
  let slots = [], summary = null, index = null, bist = null, asked = false, calm = 0;
  const draw = () => {
    try {
      const data = B.fromApi(summary, index, bist);
      slots.forEach((el) => B.update(el, data));
      // "open" is what the last answer said. When no page has asked for two beats, the mark stops saying it.
      clearTimeout(calm);
      if (data.open) calm = setTimeout(() => { bist = null; draw(); }, 400e3);
    } catch (e) { console.error(e); }
  };
  try {
    if (B) {
      slots = $$('[data-brand]');
      slots.forEach((el) => B.mount(el, { size: Number(el.dataset.brand) || 22, title: '' }));
      Live.tap((market, a) => {
        if (market === 'instrument') index = a; else if (market === 'bist') bist = a; else return;
        draw();
      });
    }
  } catch (e) { console.error(e); slots = []; }
  return {
    // The market page's request for GET /api/market-summary passes through here: the mark reads its
    // closes from the answer, which goes on to the page unchanged (and so does a failure).
    summary(request) {
      asked = true;
      return request.then((m) => {
        if (B && m && Array.isArray(m.index)) { summary = { as_of: m.as_of, index: m.index.slice(-20) }; draw(); }
        return m;
      });
    },
    // once, after the first page began: if that page was not the market page, nobody has asked for the mark's data
    start() {
      if (!B || !slots.length || asked) return;
      this.summary(api('/market-summary')).catch(() => {});
      api('/live?market=instrument&symbols=XU100').then((a) => { index ||= a; draw(); }).catch(() => {});
      api(`/live?market=bist&symbols=${STOCK}`).then((a) => { bist ||= a; draw(); }).catch(() => {});
    },
  };
})();

// ------------------------------------------------------------------ vocabulary (no raw codes on screen)
const LABEL = { positive: ['Olumlu', 'pos'], negative: ['Olumsuz', 'neg'], neutral: ['Nötr', ''], mixed: ['Karışık', 'acc'] };
const labelPill = (l) => (LABEL[l] ? `<span class="pill ${LABEL[l][1]}">${LABEL[l][0]}</span>` : '');
const sentColor = (l) => (l === 'positive' ? css('--up') : l === 'negative' ? css('--down') : css('--neutral'));
const EVENT = {
  financial_report: 'Finansal rapor', dividend: 'Temettü', capital_increase: 'Sermaye artırımı', buyback: 'Pay geri alımı',
  new_business: 'Yeni iş / sözleşme', legal: 'Hukuki süreç', rating: 'Kredi notu', m_and_a: 'Birleşme / satın alma',
  debt: 'Borçlanma', governance: 'Yönetim / genel kurul', operations: 'Operasyon', investment: 'Yatırım',
  regulatory: 'Düzenleyici', other: 'Diğer',
};
const PATTERN = {
  doji: ['Doji', 'Açılış ve kapanış neredeyse aynı: alıcı ile satıcı arasında kararsızlık.'],
  hammer: ['Çekiç', 'Düşüş sonrası gün içi satış baskısı geri alındı; dönüş işareti olabilir.'],
  shooting_star: ['Kayan yıldız', 'Yükseliş sonrası yukarıda satış geldi; zayıflama işareti olabilir.'],
  bullish_engulfing: ['Yutan boğa', 'Yükselen mum bir önceki düşen mumu tamamen kapladı.'],
  bearish_engulfing: ['Yutan ayı', 'Düşen mum bir önceki yükselen mumu tamamen kapladı.'],
  golden_cross: ['Altın kesişim', '50 günlük ortalama 200 günlüğü yukarı kesti: uzun vadeli trend güçleniyor.'],
  death_cross: ['Ölüm kesişimi', '50 günlük ortalama 200 günlüğü aşağı kesti: uzun vadeli trend zayıflıyor.'],
  macd_bullish_cross: ['MACD al kesişimi', 'Momentum yukarı döndü.'],
  macd_bearish_cross: ['MACD sat kesişimi', 'Momentum aşağı döndü.'],
  rsi_oversold: ['Aşırı satım (RSI)', 'RSI 30 altına indi: satışlar aşırıya kaçmış olabilir.'],
  rsi_overbought: ['Aşırı alım (RSI)', 'RSI 70 üstüne çıktı: yükseliş aşırıya kaçmış olabilir.'],
  bollinger_breakout_up: ['Üst bant kırılımı', 'Fiyat Bollinger üst bandının üzerine çıktı: güçlü hareket.'],
  bollinger_breakout_down: ['Alt bant kırılımı', 'Fiyat Bollinger alt bandının altına indi: sert satış.'],
  volume_spike: ['Hacim patlaması', 'İşlem hacmi olağanın çok üzerinde.'],
};
const DIR = { bullish: ['Yükseliş', 'pos', '▲'], bearish: ['Düşüş', 'neg', '▼'], neutral: ['Kararsız', 'neu', '•'] };
// What a pattern's own past says of its arrow (GET /api/patterns `track`, pipeline/finsent/pattern_track.py): what its
// signals did over the next 5 sessions against the same day's average stock. A green or red arrow reads as "buy" or
// "sell"; it is kept only where the record backs the label. Elsewhere the row gets the neutral dot and says why.
// { label, word, cls, icon, tag, line, short, rank }: word is the label where it may be read as a direction (backed, or
// nothing measured at all), '' elsewhere; rank orders a list by evidence (backed first, reversed last). The record was
// measured on signals of at least track.min_strength: a weaker one (``strength`` given and below it) is not covered by it.
const PATTERN_TAG = { none: 'yön kanıtı yok', reversed: 'geçmişte ters yönde' };
function patternRecord(track, pattern, direction, strength) {
  const [label, cls, icon] = DIR[direction] || DIR.neutral;
  if (!track || direction === 'neutral' || !DIR[direction]) return { label, word: label, cls, icon, tag: '', line: '', short: '', rank: 1 };
  const weak = strength !== undefined && strength !== null && Number(strength) + 1e-9 < (track.min_strength ?? 0);
  if (weak) return { label, word: '', cls: 'neu', icon: DIR.neutral[2], tag: PATTERN_TAG.none, line: 'Zayıf sinyal: geçmiş yalnızca güçlü sinyaller için ölçüldü', short: '', rank: 1 };
  const t = track.rows?.[`${pattern}|${direction}`];
  const verdict = t ? t.verdict : 'none';
  const has = t && t.ex5 !== null && t.ex5 !== undefined;
  const line = has ? `Geçmişte 5 günde ortalama hisseye göre ${pct(t.ex5, 1)} (${num(t.n, 0)} sinyal)` : '';
  // a list row on a phone has room for this much; it still names the baseline, or it reads as the stock's own return
  const short = has ? `ort. hisseye göre 5 günde ${pct(t.ex5, 1)}` : '';
  if (verdict === 'agrees') return { label, word: label, cls, icon, tag: '', line, short, rank: 0 };
  return { label, word: '', cls: 'neu', icon: DIR.neutral[2], tag: PATTERN_TAG[verdict] || PATTERN_TAG.none, line, short, rank: verdict === 'reversed' ? 2 : 1 };
}
// the default filter of #/sinyaller: what its button says, before the record exists and after
const supportedButton = (track) => (track
  ? ['Yönü tutanlar', 'Geçmişte, maliyet öncesi, etiketinin yönünde ve bir al-sat maliyetinden büyük sonuç vermiş formasyonlar']
  : ['Yön bildirenler', 'Yön bildiren bütün formasyonlar (geçmiş kayıt henüz yok)']);
function patternDetail(p) {
  const d = p.detail || {};
  if (d.volume_ratio) return `Hacim 20 günlük ortalamanın ${num(d.volume_ratio, 1)} katı`;
  if (d.rsi_14) return `RSI ${num(d.rsi_14, 0)}`;
  if (d.sma_50 && d.sma_200) return `50G ort. ${num(d.sma_50)} · 200G ort. ${num(d.sma_200)}`;
  if (d.bb_upper) return `Kapanış ${num(d.close)} · üst bant ${num(d.bb_upper)}`;
  if (d.bb_lower) return `Kapanış ${num(d.close)} · alt bant ${num(d.bb_lower)}`;
  return '';
}
const CHECK = {
  non_empty: ['Veri geldi', 'Kaynaktan kayıt alındı'], missing_market_days: ['Eksik işlem günü', 'Borsa açıkken verisi eksik gün'],
  missing_symbol_observations: ['Eksik hisse verisi', 'İşlem günlerinde eksik kalan hisse kayıtları'],
  null_close: ['Boş kapanış fiyatı', ''], non_positive_close: ['Geçersiz fiyat', 'Sıfır veya negatif kapanış'],
  ohlc_consistency: ['Fiyat tutarlılığı', 'Kapanış gün içi en düşük-en yüksek aralığında mı'],
  abnormal_daily_move_gt_25pct: ['Aşırı günlük hareket', '%25 üzeri değişim (bölünme/bedelsiz olabilir)'],
  duplicate_keys: ['Tekrarlanan kayıt', ''], missing_symbol: ['Sembolsüz bildirim', ''], missing_subject: ['Konusuz bildirim', ''],
  missing_published_at: ['Tarihsiz bildirim', ''], empty_text: ['Boş bildirim metni', ''],
  published_outside_window: ['Tarih aralığı dışında', ''], unknown_symbols: ['Tanınmayan sembol', 'Fiyat verisi olmayan kodlar (fon, tahvil ihraççısı vb.)'],
};
const TASK = { load_serving_db: 'Veritabanı güncellemesi' };
const STAT = { market_daily: 'fiyat', disclosures: 'bildirim', disclosure_sentiment: 'duygu skoru', event_returns: 'tepki ölçümü', patterns: 'sinyal' };

// ------------------------------------------------------------------ charts (Chart.js defaults)
Chart.defaults.color = '#6e6d68';
Chart.defaults.borderColor = 'rgba(255,255,255,.05)';
Chart.defaults.font.family = 'Inter, system-ui, sans-serif';
Chart.defaults.font.size = 11;
Chart.defaults.animation.duration = 900;
Chart.defaults.animation.easing = 'easeOutQuart';
// axes and tooltips without a callback are formatted by Intl with this locale; left unset it is the browser's, and a
// phone in English shows '16,000' (sixteen, to a Turkish reader) under a headline of '10.922,50'
Chart.defaults.locale = 'tr-TR';
// a percent tick in the site's own format ('2,5%', as pct() writes it): a hand-built `${v}%` prints '2.5%' whatever the locale
const tickNum = (v) => num(v, [0, 1].find((d) => Math.abs(v * 10 ** d - Math.round(v * 10 ** d)) < 1e-6) ?? 2);
const tickPct = (v) => `${tickNum(v)}%`;
// the Lab writes percents the Turkish way ('%10', its tooltips and figures too): its axes follow, so one chart never mixes the two
const tickPctTr = (v) => `%${tickNum(v)}`;
const tooltip = { backgroundColor: '#18181b', borderColor: '#2e2e32', borderWidth: 1, titleColor: '#f4f4f2', bodyColor: '#a3a29d', padding: 10, displayColors: false, cornerRadius: 8 };
const charts = {};
const INSTRUMENTS = new Set(['ALTIN', 'XAUUSD', 'GUMUS', 'XAGUSD', 'PLATIN', 'PALADYUM', 'XPTUSD', 'XPDUSD', 'USDTRY', 'EURTRY', 'XU100', 'SPX']);
const USD_QUOTED = new Set(['XAUUSD', 'XAGUSD', 'XPTUSD', 'XPDUSD', 'SPX']);
const GOLDISH = new Set(['ALTIN', 'XAUUSD', 'GUMUS', 'XAGUSD']);
const METALS = new Set(['ALTIN', 'XAUUSD', 'GUMUS', 'XAGUSD', 'PLATIN', 'PALADYUM', 'XPTUSD', 'XPDUSD']);      // the precious-metals page (#/madenler)
function spark(values, w = 120, h = 34) {
  if (!values?.length) return '';
  const mn = Math.min(...values), mx = Math.max(...values), r = mx - mn || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - ((v - mn) / r) * (h - 4) - 2}`).join(' ');
  const up = values.at(-1) >= values[0];
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" style="display:block"><polyline points="${pts}" fill="none" stroke="${up ? css('--up') : css('--down')}" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
}
function chart(id, cfg) { charts[id]?.destroy(); const el = document.getElementById(id); if (el) charts[id] = new Chart(el, cfg); }
function areaGradient(ctx, color) {
  const g = ctx.createLinearGradient(0, 0, 0, ctx.canvas.clientHeight || 200);
  g.addColorStop(0, color + '40'); g.addColorStop(1, color + '00'); return g;
}
// how many dates fit along the bottom of a line chart: on a narrow canvas (a phone, a small card) six run into each other
const xTicks = (width, wide = 6) => (width > 0 && width < 420 ? Math.min(3, wide) : wide);
// the dated x axis of a chart drawn without lineChart(): as many dates as the canvas holds, with a gap so two labels never
// touch ('9 Eyl 202412 Haz 2025'); fitDates() recounts them when the canvas changes width
const dateTicks = (id, wide = 6, more = {}) => ({ maxTicksLimit: xTicks(document.getElementById(id)?.parentElement?.clientWidth || 0, wide),
  maxRotation: 0, autoSkipPadding: 12, ...more });
const fitDates = (wide = 6) => (c, size) => { c.options.scales.x.ticks.maxTicksLimit = xTicks(size.width, wide); };
// a log axis puts a tick at every 1..9 of a decade (and ignores maxTicksLimit), which stacks into an unreadable block on a
// short chart: keep 1, 2 and 5 of each decade, or, over a narrow range where that leaves fewer than three, every n-th one
function thinLogTicks(axis) {
  const t = axis.ticks; if (t.length <= 6) return;
  const lead = (v) => v / 10 ** Math.floor(Math.log10(v) + 1e-9);
  const keep = t.filter((x) => x.value > 0 && [1, 2, 5].some((k) => Math.abs(lead(x.value) - k) < 1e-6));
  const every = Math.ceil(t.length / 5);
  axis.ticks = keep.length >= 3 ? keep : t.filter((_, i) => i % every === 0);
}
function lineChart(id, labels, values, color, opts = {}) {
  const el = document.getElementById(id); if (!el) return;
  const wide = opts.ticks ?? 6;
  chart(id, {
    type: 'line',
    data: { labels, datasets: [{ data: values, borderColor: color, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4,
      pointHoverBackgroundColor: color, fill: true, backgroundColor: (c) => areaGradient(c.chart.ctx, color), tension: 0.25 }] },
    options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
      onResize: (c, size) => { c.options.scales.x.ticks.maxTicksLimit = xTicks(size.width, wide); },
      plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (c) => num(c.parsed.y, opts.d ?? 2) } } },
      scales: { x: { display: opts.axes !== false, grid: { display: false }, ticks: { maxTicksLimit: xTicks(el.parentElement?.clientWidth || 0, wide), maxRotation: 0 } },
        y: { display: opts.axes !== false, position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, ticks: { maxTicksLimit: 5 } } } },
  });
}

// ------------------------------------------------------------------ shared UI pieces
// The index card's breadth and volume count every BIST stock of the day (OverviewController::market), not the hundred
// in the index under its heading; the brief beside it quotes the press's BIST 100 figures, so each says what it counts.
const breadthWord = (n) => `Borsa geneli, ${num(n, 0)} hisse`;
const heroVolume = (v) => (Number(v) > 0 ? ` · borsa geneli işlem hacmi ${money(Number(v))}` : '');
const symLink = (s) => `<a href="#/hisse/${esc(s)}" class="sym">${esc(s)}</a>`;
function moverRows(rows) {
  if (!rows?.length) return '<div class="empty">Veri yok</div>';
  return `<div class="rows">${rows.map((r) => `<a class="row" href="#/hisse/${esc(r.symbol)}">
      <span class="sym">${esc(r.symbol)}</span><span class="name">${esc(cleanTitle(r.title))}</span>
      <span class="px num">${px(r.close)}</span>${chg(r.pct_change)}</a>`).join('')}</div>`;
}
const cleanTitle = (t) => (t || '').replace(/\s*\(örnek veri\)/, '');
function meter(score) {
  const s = Math.max(-1, Math.min(1, Number(score) || 0));
  return `<div class="meter"><i style="left:${(s + 1) * 50}%;background:${s > 0.15 ? css('--up') : s < -0.15 ? css('--down') : css('--neutral')}"></i></div>
    <div class="meter-labels"><span>Olumsuz</span><span>Nötr</span><span>Olumlu</span></div>`;
}
function reactionText(d) {
  const v = d.car_3d ?? d.car_1d;
  if (v === null || v === undefined) return '';
  const h = d.car_3d !== null && d.car_3d !== undefined ? '3 günde' : '1 günde';
  return `<div class="reaction">Sonraki ${h} endekse göre <b class="${dirCls(v)}">${arrow(v)} ${pct(v, 1)}</b></div>`;
}
const looksLikeCode = (t) => !t || (t.replace(/[^A-Za-zÇĞİÖŞÜçğıöşü]/g, '').length / t.length) < 0.55;
// A disclosure in a list: KAP's subject and summary line, the model's reading as chips, and under
// them the model's short comment (what happened, why it may matter to the share): two lines, the
// whole of it and the key points on a click. `fresh` marks a row that arrived after the page's kept
// list (KapLive). The notice text itself is not in the database: the link opens it on KAP.
function newsItem(d, showSym = true, fresh = false) {
  const title = looksLikeCode(d.summary) ? d.subject : d.summary;
  const sub = title === d.summary ? d.subject : '';
  const kp = (d.key_points || []).slice(0, 3);
  const cmt = KapMerge.comment(d), topic = d.event_type ? (EVENT[d.event_type] || 'Diğer') : '', cls = KapMerge.classText(d.disclosure_class);
  return `<div class="news${fresh ? ' fresh' : ''}" data-id="${esc(d.disclosure_id || '')}">
    <div class="meta"><span class="sdot" style="background:${sentColor(d.label)}"></span>
      ${showSym ? symLink(d.symbol) : ''}<span>${fdate(d.published_at, true)}</span>${labelPill(d.label)}
      ${topic ? `<span class="pill">${esc(topic)}</span>` : ''}${cls && cls !== topic ? `<span class="pill kap-class" title="KAP'taki bildirim sınıfı">${esc(cls)}</span>` : ''}
      ${fresh ? '<span class="new-mark" title="Sayfa açıldıktan sonra ya da son veri güncellemesinden sonra gelen bildirim">yeni</span>' : ''}</div>
    <div class="title">${esc(title)}</div>${sub ? `<div class="muted small" style="margin:-2px 0 4px">${esc(sub)}</div>` : ''}
    ${cmt ? `<div class="cmt" title="Yapay zekânın bildirime yorumu; yatırım tavsiyesi değildir. Tamamı için tıklayın." onclick="this.closest('.news').classList.toggle('open')">${esc(cmt)}</div>` : ''}
    ${kp.length ? `<div class="why">${kp.map(esc).join(' · ')}</div>` : ''}
    ${reactionText(d)}
    ${d.url ? `<div class="note" style="margin-top:6px"><a href="${esc(d.url)}" target="_blank" rel="noopener" class="muted">KAP'ta aç ↗</a></div>` : ''}
  </div>`;
}

// ------------------------------------------------------------------ KAP as it arrives
// Disclosures reach the database every few minutes and leave no data version, so the kept lists
// (/api/disclosures, the home page's signals) stand still between two versions. A page that lists
// disclosures follows them here: it asks /api/kap-live for what is newer than its list when it
// opens, on the page's three-minute beat and when the tab comes back in sight (Live.every), and
// the new rows are put into the list where they belong. Nothing else on the page is drawn again:
// the scroll position and a row that was opened stay as they are. The times are KAP's own, echoed
// by the server: the first question asks from the newest row of the kept list, the next ones from
// a little before the newest disclosure the server named (KapMerge.since), and what comes twice is
// dropped by its id. The merge itself is assets/kap-live.js (tested under node).
const KapLive = (() => {
  const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const row = (box, id) => [...box.children].find((el) => el.dataset && el.dataset.id === id) || null;
  function place(f, box, m) {
    // where scroll anchoring is not the browser's own doing, a reader who has scrolled down keeps the row they were reading in place
    const own = !(window.CSS && CSS.supports && CSS.supports('overflow-anchor', 'auto'));
    const inner = box.scrollHeight > box.clientHeight + 1 && getComputedStyle(box).overflowY !== 'visible';
    const sc = inner ? box : document.scrollingElement, h0 = box.scrollHeight, top0 = sc.scrollTop;
    const reading = inner ? top0 > 0 : box.getBoundingClientRect().top < 0;
    [...box.children].forEach((el) => { if (el.classList.contains('empty') || el.classList.contains('skeleton')) el.remove(); });
    m.dropped.forEach((id) => row(box, id)?.remove());
    const added = new Set(m.added);
    for (let i = m.items.length - 1; i >= 0; i--) {         // from the end: the row a new one goes before is already there
      const d = m.items[i];
      if (!added.has(d.disclosure_id) || row(box, d.disclosure_id)) continue;
      const t = document.createElement('div');
      t.innerHTML = newsItem(d, f.showSym, true);
      let next = null;
      for (let j = i + 1; j < m.items.length && !next; j++) next = row(box, m.items[j].disclosure_id);
      box.insertBefore(t.firstElementChild, next);
    }
    for (const id of m.changed) {                           // a reading that arrived later (a model's after the word list's); a row the reader has open is left alone
      const el = row(box, id), d = m.items.find((x) => x.disclosure_id === id);
      if (el && d && !el.classList.contains('open')) el.outerHTML = newsItem(d, f.showSym, el.classList.contains('fresh'));
    }
    if (own && reading) sc.scrollTop = top0 + (box.scrollHeight - h0);
  }
  async function look(f) {
    const gen = f.gen, p = new URLSearchParams({ limit: f.limit });
    if (f.since) p.set('since', f.since);
    if (f.symbol) p.set('symbol', f.symbol);
    let a;
    try { a = await api(`/kap-live?${p}`); } catch { return; }          // the next beat asks again
    if (f.page !== Live.page || gen !== f.gen) return;                  // the user left, or the list was drawn again with other filters
    const box = f.box ? f.box() : null;
    if (f.box && !(box && box.isConnected)) return;
    const m = KapMerge.merge(f.items, a.items || [], { cap: f.cap, fits: f.fits });
    if (box && (m.added.length || m.changed.length || m.dropped.length)) place(f, box, m);
    f.items = m.items;
    m.added.forEach((id) => f.fresh.add(id));
    m.dropped.forEach((id) => f.fresh.delete(id));
    if (!f.looks++ && a.more && !f.fits) f.unsent = Math.max(0, (a.count || 0) - (a.items || []).length);     // more arrived than one answer carries
    f.asOf = a.as_of || f.asOf;
    f.since = KapMerge.since(a.as_of) || f.since;
    f.at = Date.now();
    try { f.onLook && f.onLook(f, m); } catch (e) { console.error(e); }
  }
  return {
    // Follows a list. opt: box() the list's element (none: only the times are followed), items the
    // kept rows it shows, symbol, fits(row) for a filtered list, cap, showSym, limit, onLook(feed, merge).
    // `since`: the newest disclosure the kept answer knew of, for a list that does not show its newest rows on top.
    follow(opt) {
      const f = { symbol: '', showSym: true, cap: 0, limit: 50, fits: null, box: null, onLook: null, ...opt, page: Live.page, gen: 0, looks: 0, unsent: 0, at: 0, asOf: null, fresh: new Set() };
      f.items = (opt.items || []).slice();
      f.since = opt.since || KapMerge.newest(f.items);
      Live.every(() => look(f));
      look(f);
      return {
        feed: f,
        // the list was drawn again (other filters): follow it from its own newest row
        set(items, more = {}) { Object.assign(f, more, { items: (items || []).slice(), since: KapMerge.newest(items), gen: f.gen + 1, looks: 0, unsent: 0, fresh: new Set() }); look(f); },
        // more kept rows were appended below (the next page of the list)
        more(items) { const have = new Set(f.items.map((d) => d.disclosure_id)); f.items = f.items.concat((items || []).filter((d) => !have.has(d.disclosure_id))); },
        has: (id) => f.items.some((d) => d.disclosure_id === id),
      };
    },
    // "3 yeni bildirim" for a list's count line ('' when nothing arrived)
    arrived: (f) => KapMerge.arrived(f.fresh.size + f.unsent, f.unsent ? f.fresh.size : 0),
    // "Son bildirim: 14:32 · 2 dk önce kontrol edildi"
    line: (f) => (f.at ? [f.asOf ? `Son bildirim: ${KapMerge.clock(f.asOf, today(), MONTHS)}` : '', KapMerge.checked(Date.now() - f.at)].filter(Boolean).join(' · ') : ''),
  };
})();

// ------------------------------------------------------------------ page: market
// BIST 100's change in the hero. idx: its daily closes up to the stocks' last session (asOf); q: its live
// row, of a later day (Live.of) or null. With a live row the change is measured from the last daily close
// when that close is of asOf, the session before, so it is the one the line below draws (the source's own
// previous close of BIST 100 has been a session or two old). When the index's daily row is behind
// (daily-instrument failed, Yahoo was late) that close is older still, and the row's own change is used:
// the backend measures it from a stored close it has checked is not stale.
const heroChange = (idx, q, asOf) => {
  if (!q) return Number(idx.at(-1).v) / Number(idx.at(-2).v) - 1;
  const prev = idx.at(-1);
  return asOf && String(prev.d).slice(0, 10) === String(asOf).slice(0, 10) ? q.price / Number(prev.v) - 1 : Live.change(q);
};

async function pageMarket(v) {
  if (MARKET !== 'bist') return window.pageWorld(v, MARKET);
  const page = Live.page;
  v.innerHTML = `
    <div class="page-head"><div><h1>Piyasa</h1><div class="sub" id="mk-sub">Borsa İstanbul günlük görünüm</div></div></div>
    <div id="wl-box" class="wl-box"></div>
    <div class="grid g-hero">
      <div class="card reveal col"><div class="card-head"><h2>BIST 100</h2><div class="seg" id="idx-range">
        <button data-d="30">1A</button><button data-d="90" class="on">3A</button><button data-d="365">1Y</button></div></div>
        <div class="hero-value num" id="idx-val">–</div><div class="hero-meta" id="idx-meta"></div><div id="idx-breadth"></div>
        <div class="chart-fill" style="margin-top:14px"><canvas id="idx-chart"></canvas></div></div>
      <div class="card reveal" style="animation-delay:.05s"><div class="card-head"><h2>Günün özeti</h2><span class="hint" id="brief-src"></span></div>
        <div id="brief">${skel(160)}</div></div>
    </div>
    <div class="tiles reveal" id="instr" style="margin-top:16px;animation-delay:.08s">${'<div class="tile"><div class="skeleton" style="height:56px"></div></div>'.repeat(5)}</div>
    <div class="grid g-3" style="margin-top:16px">
      <div class="card reveal" style="animation-delay:.1s"><div class="card-head"><h2>En çok yükselenler</h2><span class="hint mk-live"></span></div><div id="gainers">${skel(200)}</div></div>
      <div class="card reveal" style="animation-delay:.14s"><div class="card-head"><h2>En çok düşenler</h2><span class="hint mk-live"></span></div><div id="losers">${skel(200)}</div></div>
      <div class="card reveal" style="animation-delay:.18s"><div class="card-head"><h2>En çok işlem görenler</h2><span class="hint" id="mk-act-hint"></span></div><div id="active">${skel(200)}</div></div>
    </div>
    <div class="grid g-2" style="margin-top:16px">
      <div class="stack fill">
        <div class="card reveal" style="animation-delay:.22s"><div class="card-head"><h2>X'te en çok konuşulanlar</h2><span class="hint" id="social-src">Grok X taraması</span></div><div id="social">${skel(220)}</div></div>
        <div class="card reveal" style="animation-delay:.26s"><div class="card-head"><h2>Haberler fiyatı nasıl etkiledi?</h2><span class="hint">KAP bildirimi sonrası, endekse göre</span></div><div id="impact">${skel(220)}</div></div>
      </div>
      <div class="card reveal follow" style="animation-delay:.3s"><div class="card-head"><h2>Öne çıkan KAP bildirimleri</h2><a href="#/bildirimler" class="hint">Tümü →</a></div><div id="news" class="fill-scroll">${skel(260)}</div></div>
    </div>`;

  // gold, silver and FX tiles: the daily close, and over it the live price once that is of a later day
  let tiles = [], instLive = null;
  const drawTiles = () => {
    $('#instr').innerHTML = tiles.map((t) => {
      const q = Live.of(instLive, t.symbol, t.as_of);
      const val = q ? q.price : t.close, ch = q ? Live.change(q) : t.change_1d;
      const year = q && t.change_1y !== null && t.close > 0 ? (1 + t.change_1y) * (q.price / t.close) - 1 : t.change_1y;
      return `<a class="tile" href="#/hisse/${t.symbol}"${q ? ` title="${esc(Live.tag({ ...instLive, as_of: q.bar_time }))}"` : ''}>
      <div class="t-top"><span class="muted small">${q ? '<i class="live-dot"></i>' : ''}${esc(t.name)}</span><span class="${dirCls(ch)} small num">${arrow(ch)} ${pct(ch, 2)}</span></div>
      <div class="t-val num">${t.usd_quoted ? '$' : ''}${num(val, instDec(t.symbol, val))}${t.usd_quoted ? '' : ' ₺'}</div>
      <div class="t-bot"><span class="muted small">1Y ${pct(year, 1)}</span>${spark(q ? [...t.spark, q.price] : t.spark)}</div></a>`;
    }).join('');
  };
  window.Watch?.card($('#wl-box'));                    // the person's own list first (watchlist.js)
  api('/instruments').then((list) => { if (page === Live.page) { tiles = list; drawTiles(); } }).catch(() => { $('#instr').innerHTML = ''; });
  const [m, brief, social, es, ov] = await Promise.all([
    Brand.summary(api('/market-summary')), api('/brief').catch(() => null), api('/social-trending').catch(() => null), api('/event-study'), api('/overview')]);
  if (page !== Live.page) return;                       // the user left while the answers were on their way

  Live.header('bist', m.as_of, m.as_of ? `Son işlem günü: ${fdate(m.as_of)}` : '');
  // index hero: the last daily close, or the session in progress when the live rows are of a later day
  const idx = m.index || [];
  let idxDays = 90, idxLive = null, live = null;       // idxLive: the index's live row; live: { a, breadth, gainers, losers, active } from the stocks' live rows
  const drawIdx = () => {
    const all = idxLive ? [...idx, { d: String(idxLive.bar_time).slice(0, 10), v: idxLive.price }] : idx;
    const cut = all.slice(-Math.round(idxDays * 0.69));
    lineChart('idx-chart', cut.map((r) => fdate(r.d)), cut.map((r) => Number(r.v)), css('--accent'));
  };
  const drawHero = (first = false) => {
    if (idx.length < 2) return;
    const last = idxLive ? idxLive.price : Number(idx.at(-1).v);
    const ch = heroChange(idx, idxLive, m.as_of);
    const val = $('#idx-val');
    if (first) countUp(val, last, 2); else { val._count = (val._count || 0) + 1; val.textContent = num(last, 2); }
    const b = live ? live.breadth : (m.breadth || {});
    const n = Number(b.up || 0) + Number(b.down || 0) + Number(b.flat || 0), tot = n || 1;
    const vol = heroVolume(b.volume);
    $('#idx-meta').innerHTML = idxLive
      ? `${chg(ch)}<span class="pill acc">${Live.word(instLive)}</span><span class="muted small">${esc(Live.when({ ...instLive, as_of: idxLive.bar_time }))}</span>`
      : `${chg(ch)}<span class="muted small">${fdate(m.as_of)} kapanış${vol}</span>`;
    $('#idx-breadth').innerHTML = `<div class="breadth"><span style="flex-grow:${b.up};background:var(--up)"></span>
      <span style="flex-grow:${b.flat};background:var(--neutral)"></span><span style="flex-grow:${b.down};background:var(--down)"></span></div>
      <div class="legend-row"><span><span class="sw" style="background:var(--up)"></span>${b.up} yükselen</span>
      <span><span class="sw" style="background:var(--neutral)"></span>${b.flat} değişmeyen</span>
      <span><span class="sw" style="background:var(--down)"></span>${b.down} düşen</span><span class="muted">${breadthWord(n)}: %${num(b.up / tot * 100, 0)} yükselişte${live ? ` · ${esc(Live.short(live.a))}${vol}` : ''}</span></div>`;
  };
  const drawMovers = () => {
    $('#gainers').innerHTML = moverRows(live ? live.gainers : m.gainers);
    $('#losers').innerHTML = moverRows(live ? live.losers : m.losers);
    $('#active').innerHTML = moverRows(live ? live.active : m.active);
    $$('.mk-live').forEach((el) => { el.textContent = live ? Live.short(live.a) : ''; });
    $('#mk-act-hint').textContent = live ? (live.byVolume ? Live.short(live.a) : `hacim: ${fdate(m.as_of)}`) : '';
    $('#mk-sub').textContent = live ? `Borsa İstanbul · ${Live.tag(live.a)} · son kesinleşen kapanış ${fdate(m.as_of)}` : 'Borsa İstanbul günlük görünüm';
  };
  if (idx.length > 1) {
    drawHero(true);
    drawIdx();
    $$('#idx-range button').forEach((btn) => btn.onclick = () => {
      $$('#idx-range button').forEach((x) => x.classList.toggle('on', x === btn)); idxDays = Number(btn.dataset.d); drawIdx();
    });
  }
  drawMovers();
  // today's picture from the live rows, while the daily close of the session is not in yet
  Live.watch('instrument', (a) => {
    instLive = a;
    drawTiles();
    const q = Live.of(a, 'XU100', m.as_of), was = idxLive?.price;
    idxLive = q || null;
    if (idx.length > 1 && (q?.price !== was)) { drawHero(); drawIdx(); }
  });
  Live.watch('bist', async (a) => {
    if (!Live.newer(a, m.as_of)) { if (live) { live = null; drawHero(); drawMovers(); } return; }
    await symbolsLoading;                               // names and the last session's traded value come with the symbol list
    const info = Object.fromEntries((MARKET === 'bist' ? SYMBOLS : []).map((s) => [s.symbol, s]));
    const rows = a.rows.filter((r) => r.change_pct !== null && r.change_pct !== undefined);
    const breadth = { up: 0, down: 0, flat: 0, volume: 0 };
    rows.forEach((r) => { breadth[r.change_pct > 0 ? 'up' : r.change_pct < 0 ? 'down' : 'flat']++; breadth.volume += r.volume ? r.volume * r.price : 0; });
    const row = (r) => ({ symbol: r.symbol, title: info[r.symbol]?.title, close: r.price, pct_change: Live.change(r) });
    // movers among the names that traded at least 50 mn TL in their last full session, as on the daily page
    const liquid = rows.filter((r) => Number(info[r.symbol]?.volume_try) >= 5e7).sort((x, y) => y.change_pct - x.change_pct);
    const byVolume = rows.filter((r) => r.volume).length > rows.length / 2;
    const active = byVolume ? rows.slice().sort((x, y) => (y.volume || 0) * y.price - (x.volume || 0) * x.price).slice(0, 6).map(row)
      : (m.active || []).map((r) => (a.map[r.symbol] ? { ...row(a.map[r.symbol]), title: r.title } : r));
    live = { a, breadth, byVolume, gainers: liquid.slice(0, 6).map(row), losers: liquid.slice(-6).reverse().map(row), active };
    drawHero();
    drawMovers();
  });

  // brief
  if (brief) {
    const p = brief.payload || {};
    const mood = { risk_on: ['Risk iştahı yüksek', 'pos'], risk_off: ['Riskten kaçış', 'neg'], neutral: ['Nötr', ''], mixed: ['Karışık', 'acc'] }[p.mood] || ['', ''];
    $('#brief-src').textContent = `${fdate(brief.as_of)} · Grok`;
    $('#brief').innerHTML = `<div class="chips" style="margin-bottom:10px"><span class="pill ${mood[1]}">${mood[0]}</span></div>
      <p class="clamp" id="brief-text" style="margin:0 0 6px;color:var(--text-2)">${esc(p.summary || brief.summary)}</p>
      <button class="linkbtn" onclick="document.getElementById('brief-text').classList.toggle('open');this.textContent=this.textContent==='Devamını oku'?'Daralt':'Devamını oku'">Devamını oku</button>
      ${(p.drivers || []).length ? `<div class="note" style="margin:12px 0 4px">Etkenler</div><ul class="clean">${p.drivers.slice(0, 4).map((d) => `<li>${esc(d)}</li>`).join('')}</ul>` : ''}
      ${(p.stocks_in_focus || []).length ? `<div class="note" style="margin:12px 0 6px">Öne çıkan hisseler</div><div class="chips">${p.stocks_in_focus.slice(0, 8).map((s) =>
        `<a class="pill" href="#/hisse/${esc(s.symbol)}" title="${esc(s.reason)}">${esc(s.symbol)}</a>`).join('')}</div>` : ''}`;
  } else {
    $('#brief').innerHTML = '<div class="empty">Günlük özet henüz oluşturulmadı. Akşam pipeline çalışınca dolacak.</div>';
  }

  // X: the stocks talked about most, as the host's last look ranked them (the list is kept apart from the
  // data version: a tab that comes back into sight after the noon look asks for it again)
  drawXList(social);
  let xAsked = Date.now();
  Live.every(() => {                                    // the page's three-minute beat; the list is asked for again every quarter of an hour
    if (Date.now() - xAsked < X_AGAIN_MS) return;
    xAsked = Date.now();
    api('/social-trending').then((t) => { if (page === Live.page) drawXList(t); }).catch(() => {});
  });

  // impact (event study in plain words)
  const by = Object.fromEntries((es.by_label || []).map((r) => [r.label, r]));
  const imp = (l, txt) => {
    const r = by[l]; if (!r) return '';
    return `<div class="row" style="cursor:default"><span class="sdot" style="background:${sentColor(l)}"></span>
      <span style="flex:1">${txt}<div class="muted small">${num(r.n, 0)} bildirim</div></span>
      <span class="num ${dirCls(r.car_3d)}" style="font-weight:600">${arrow(r.car_3d)} ${pct(r.car_3d, 1)}</span></div>`;
  };
  $('#impact').innerHTML = `<div class="rows">${imp('negative', 'Olumsuz haber sonrası')}${imp('neutral', 'Nötr bildirim sonrası')}${imp('positive', 'Olumlu haber sonrası')}</div>
    <p class="note" style="margin:12px 0 0">Bildirimden sonraki 3 işlem gününde hissenin BIST 100'e göre ortalama getirisi. Grok'un bildirime verdiği etikete göre gruplandı.</p>`;

  // news
  $('#news').innerHTML = (ov.recent_signals || []).length ? ov.recent_signals.slice(0, 8).map((d) => newsItem(d)).join('') : '<div class="empty">Bildirim yok</div>';
  // the list is the clear readings of the last days, the strongest of a day first: a disclosure that arrives
  // with a clear reading goes on top of it. Asked from the newest disclosure this answer knew of, not from
  // the newest it lists (a day's weaker readings are not listed, and are not new)
  KapLive.follow({ box: () => $('#news'), items: (ov.recent_signals || []).slice(0, 8), since: ov.disclosures?.last_at, cap: 8, limit: 100,
    fits: (d) => KapMerge.fits(d, { strong: true }) });
}

// ------------------------------------------------------------------ page: stock
let lw = null;
// The stock page's sections, in the order they usually stand, with the tab that jumps to each: the first of its
// ids on the page (a gold page has gfc-card where a stock has fc-card). A section a market does not have is
// left out, so the strip is the page's own.
const ST_SECTIONS = [['Grafik', ['px-card']], ['Özet', ['st-sum']], ['Tahmin', ['fc-card', 'gfc-card', 'mb-card']], ['Analiz', ['gold-card', 'wa-sec']],
  ['Takas/AKD', ['tk-card', 'akd-card']], ['VİOP', ['vp-card']], ['Fonlar', ['fh-card']], ['Finansallar', ['fin-card']], ['Yorum', ['st-talk']], ['KAP', ['kap-card']]];
const stockSections = (has) => ST_SECTIONS.map(([label, ids]) => ({ label, id: ids.find(has) })).filter((s) => s.id);
// the section a tap on tab i leads to: its own while it is on the page, else the next one still there (a lazy card
// that found nothing removes itself), else the nearest above
const sectionFor = (secs, i, alive) => secs.slice(i).concat(secs.slice(0, i).reverse()).find(alive) || null;
// A strip of section tabs under the header (a phone only, app.css): a tap scrolls to the section, and the tab of
// the section on screen is lit as the page scrolls (scroll-spy). All sections stay on the page: their loaders and
// the live KAP list keep working as they are. Rebuilt when a card arrives or leaves (VİOP, a market's own cards).
function stockTabs(v) {
  const nav = $('#st-tabs'), body = v.querySelector('.st-body');
  if (!nav || !body) return;
  const page = Live.page;
  let secs = [], cur = -1, raf = 0;
  const shown = () => nav.offsetParent !== null;
  const top = () => document.querySelector('.topbar')?.offsetHeight || 0;
  const offset = () => top() + nav.offsetHeight + 8;
  const mark = (i) => {
    cur = i;
    [...nav.children].forEach((b, k) => { b.classList.toggle('on', k === i); if (k === i) b.setAttribute('aria-current', 'location'); else b.removeAttribute('aria-current'); });
    const b = nav.children[i];
    if (b) nav.scrollTo({ left: b.offsetLeft - (nav.clientWidth - b.offsetWidth) / 2, behavior: 'smooth' });
  };
  const spy = () => {
    if (!shown() || !secs.length) return;
    const line = offset() + 4;
    let i = 0;
    secs.forEach((s, k) => { if (s.el.isConnected && s.el.getBoundingClientRect().top <= line) i = k; });
    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) i = secs.length - 1;     // the last sections can never reach the line
    if (i !== cur) mark(i);
  };
  const build = () => {
    const found = stockSections((id) => { const el = document.getElementById(id); return !!el && !el.hidden; })
      .map((s) => ({ ...s, el: document.getElementById(s.id) }))
      .sort((a, b) => (a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    const sig = found.map((s) => s.id).join();
    if (sig === nav.dataset.sig) return;
    nav.dataset.sig = sig;
    secs = found;
    cur = -1;
    nav.hidden = found.length < 3;
    nav.innerHTML = found.map((s, i) => `<button type="button" data-i="${i}">${esc(s.label)}</button>`).join('');
    spy();
  };
  // a card above the target can grow while the page scrolls (its data arrives as it comes near): aligned once more
  // at the end. The Takas/AKD and Fonlar cards load as they come near and remove themselves when there is nothing
  // to show (most small stocks have no fund holders): a target gone on the way gives way to the next section that
  // is still there, so the page does not stop in the middle of another card.
  const go = (i) => {
    const list = secs;
    const target = () => sectionFor(list, i, (s) => s.el.isConnected)?.el;
    let el = target();
    if (!el) return;
    const y = () => el.getBoundingClientRect().top + window.scrollY - offset();
    window.scrollTo({ top: y(), behavior: 'smooth' });
    let done = false;
    const fix = () => {
      if (done) return;
      done = true;
      if (!el.isConnected) el = target();
      if (el && Math.abs(el.getBoundingClientRect().top - offset()) > 4) window.scrollTo({ top: y() });
    };
    if ('onscrollend' in window) window.addEventListener('scrollend', fix, { once: true });
    setTimeout(fix, 1200);
  };
  nav.onclick = (e) => {
    const b = e.target.closest('button');
    const i = b ? Number(b.dataset.i) : -1;
    if (!secs[i]) return;
    mark(i);
    go(i);
  };
  const place = () => { nav.style.top = `${top()}px`; };
  const onScroll = () => {
    if (!nav.isConnected) { window.removeEventListener('scroll', onScroll); window.removeEventListener('resize', place); return; }
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; spy(); });
  };
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', place);
  let queued = false;
  const watch = new MutationObserver(() => {
    if (page !== Live.page || !nav.isConnected) { watch.disconnect(); return; }
    if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; build(); }); }
  });
  watch.observe(body, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
  place();
  build();
}
// The chart card's tools on a phone: the interval row stays, range and currency fold into "⋯", the drawing tools
// open with the pencil (a finger drawing on a phone-sized chart is the exception). On a wide screen all are in sight.
let stockToolsBound = false;
function stockTools() {
  const card = $('#px-card'), more = $('#more-btn'), pen = $('#draw-btn');
  if (!card) return;
  more.onclick = (e) => {
    e.stopPropagation();
    const on = card.classList.toggle('more-open');
    more.setAttribute('aria-expanded', String(on));
    // the indicator menu (chart-ind.js) opens at the same spot: one at a time
    const ind = document.getElementById('ind-menu');
    if (on && ind && !ind.hidden) { ind.hidden = true; document.getElementById('ind-btn')?.setAttribute('aria-expanded', 'false'); }
  };
  pen.onclick = () => {
    const on = card.classList.toggle('draw-open');
    pen.setAttribute('aria-pressed', String(on));
    pen.classList.toggle('on', on);
    if (!on) window.__draw?.setTool(null);        // closed: a half-armed tool would catch the next tap on the chart
  };
  if (stockToolsBound) return;
  stockToolsBound = true;
  document.addEventListener('click', (e) => {
    const c = document.getElementById('px-card');
    if (c?.classList.contains('more-open') && !e.target.closest('#st-more, #more-btn')) {
      c.classList.remove('more-open');
      document.getElementById('more-btn')?.setAttribute('aria-expanded', 'false');
    }
  });
}
// fn once the element comes within a screen or so of the view (or at once, where the browser cannot tell)
function whenNear(id, fn) {
  const el = document.getElementById(id);
  if (!el) return;
  if (!('IntersectionObserver' in window)) { fn(); return; }
  const io = new IntersectionObserver((seen) => {
    if (!seen.some((e) => e.isIntersecting)) return;
    io.disconnect();
    if (el.isConnected) fn();
  }, { rootMargin: '600px 0px' });
  io.observe(el);
  window.addEventListener('hashchange', () => io.disconnect(), { once: true });     // left the page before scrolling down
}
// The key figures beside the returns: valuation from the latest statements (financials.js finRatios, a light answer:
// the statements wait for their card) and the average daily turnover. A figure that does not exist (a loss-making firm's P/E, a coin's book) is left out.
async function renderValuation(sym, m, withFin) {
  const box = $('#st-val');
  if (!box) return;
  const usd = m.market !== 'bist';
  const item = (l, v, t) => `<span class="st-v" title="${esc(t)}"><span class="muted">${l}</span> <b class="num">${v}</b></span>`;
  const vol = Number(m.stats?.avg_volume_1y);
  const tail = vol > 0 ? [item('Ort. günlük hacim', usd ? cashIn(vol, 'USD') : money(vol), 'Son 1 yılın ortalama günlük işlem hacmi')] : [];
  const paint = (head) => { const all = [...head, ...tail]; box.innerHTML = all.join(''); box.hidden = !all.length; };
  paint([]);
  if (!withFin || !window.finRatios) return;
  let d;
  try { d = await window.finRatios(sym); } catch { return; }
  if (!box.isConnected || window.__stock?.sym !== sym) return;
  const r = d?.ratios || {}, cur = d?.currency;
  const amount = (v) => (cur === 'USD' ? cashIn(v, 'USD') : money(v));
  paint([
    r.pe > 0 ? item('F/K', num(r.pe, 1), `Fiyat / son 12 ay hisse başı kâr${r.price_date ? ` · ${fdate(r.price_date)} fiyatıyla` : ''}`) : '',
    r.pb > 0 ? item('PD/DD', num(r.pb, 2), 'Piyasa değeri / defter değeri (özkaynak)') : '',
    r.market_cap > 0 ? item('Piyasa değeri', amount(r.market_cap), 'Hisse sayısı × fiyat') : '',
  ].filter(Boolean));
}
async function pageStock(v, sym) {
  if (!sym) {
    const list = await api(`/symbols?market=${MARKET}`);
    sym = (list[0] && list[0].symbol) || 'ASELS';
    location.replace(`#/hisse/${sym}`); return;
  }
  sym = sym.toUpperCase();
  // The page in the order a phone reads it: the price and its chart first, then the key figures, then the cards, with
  // a strip of section tabs to jump between them (stockTabs). A wide screen keeps the figures above the chart (app.css).
  // #st-actions is the header's place for the stock's own buttons (watchlist, alert).
  const ICON = { ind: '<svg viewBox="0 0 24 24"><path d="M3 17l5-6 4 3 4-7 5 6"/><path d="M3 21h18"/></svg>',
    pen: '<svg viewBox="0 0 24 24"><path d="M4 20l4-1 11-11-3-3L5 16z"/><path d="M14 6l3 3"/></svg>',
    more: '<svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/></svg>' };
  v.innerHTML = `
    <div class="page-head st-head">
      <div class="st-id"><div class="muted small" id="st-name">&nbsp;</div><div class="st-title"><h1>${esc(sym)}</h1><div class="st-actions st-acts" id="st-actions"></div></div></div>
      <div class="st-quote"><div class="hero-value num" id="st-price">–</div><div class="hero-meta" style="justify-content:flex-end" id="st-chg"></div></div>
    </div>
    <nav class="st-tabs" id="st-tabs" aria-label="Sayfanın bölümleri" hidden></nav>
    <div id="st-alert"></div>
    <div class="st-body">
    <div class="card reveal" id="px-card" style="margin-top:16px;animation-delay:.05s">
      <div class="card-head st-chart-head"><h2>Fiyat</h2>
        <div class="toolbar st-tools" style="margin:0">
          <div class="seg" id="st-int">${['15m:15dk', '1h:1S', '4h:4S', '1d:G', '1w:H', '1mo:A'].map((x) => { const [k, l] = x.split(':'); return `<button data-i="${k}" class="${k === '1d' ? 'on' : ''}" title="${{ '15m': '15 dakikalık mum (son ~3 ay)', '1h': 'Saatlik mum (son ~3 yıl)', '4h': '4 saatlik mum (son ~3 yıl)', '1d': 'Günlük mum', '1w': 'Haftalık mum', '1mo': 'Aylık mum' }[k]}">${l}</button>`; }).join('')}</div>
          <div class="st-more" id="st-more"><div class="st-more-g" id="st-range-g"><span class="st-more-l">Aralık</span>
            <div class="seg" id="st-range">${['1m:1A', '3m:3A', '6m:6A', '1y:1Y', '5y:5Y', 'all:Tümü'].map((x) => { const [k, l] = x.split(':'); return `<button data-r="${k}" class="${k === '1y' ? 'on' : ''}">${l}</button>`; }).join('')}</div></div>
            <div class="st-more-g"><span class="st-more-l">Para birimi</span><div class="seg" id="st-cur"><button data-c="TRY" class="on">₺</button><button data-c="USD">$</button></div></div></div>
          <div class="st-btns">
            <button class="btn st-ind-btn" id="ind-btn" aria-expanded="false" aria-controls="ind-menu" title="Göstergeler ve karşılaştırma">${ICON.ind}Göstergeler<span class="ind-n" id="ind-n"></span></button>
            <button class="icon-btn st-mob" id="draw-btn" aria-pressed="false" title="Çizim araçları">${ICON.pen}</button>
            <button class="icon-btn st-mob" id="more-btn" aria-expanded="false" aria-controls="st-more" title="Aralık ve para birimi">${ICON.more}</button>
          </div>
        </div></div>
      <div class="ind-menu" id="ind-menu" hidden></div>
      <div class="draw-bar" id="draw-bar">
        <button data-tool="select" class="on" title="Seç (çizime tıkla, Delete ile sil)"><svg viewBox="0 0 24 24"><path d="M5 3l12 9-5.5 1L15 20l-3 1.5-3.5-7L5 18z"/></svg></button>
        <button data-tool="trend" title="Trend çizgisi"><svg viewBox="0 0 24 24"><path d="M4 19L20 5"/><circle cx="4" cy="19" r="1.6"/><circle cx="20" cy="5" r="1.6"/></svg></button>
        <button data-tool="hline" title="Yatay çizgi"><svg viewBox="0 0 24 24"><path d="M3 12h18"/></svg></button>
        <button data-tool="channel" title="Kanal (paralel)"><svg viewBox="0 0 24 24"><path d="M3 15L17 5M7 20L21 10"/></svg></button>
        <button data-tool="fib" title="Fibonacci düzeltmesi"><svg viewBox="0 0 24 24"><path d="M4 5h16M4 9h16M4 12h16M4 15h16M4 19h16" opacity=".8"/></svg></button>
        <button data-tool="rect" title="Dikdörtgen"><svg viewBox="0 0 24 24"><rect x="4" y="6" width="16" height="12" rx="1"/></svg></button>
        <button data-tool="clear" title="Tüm çizimleri sil"><svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg></button>
        <span class="draw-hint" id="draw-hint"></span>
      </div>
      <div class="chart-wrap"><div id="st-legend" class="chart-legend"></div><div id="st-chart" class="price-chart"></div></div>
      <div class="ind-panes" id="st-panes"></div>
      <div class="chips" id="draw-list" style="margin-top:8px"></div>
      <div class="chart-note"><span class="ind-keys" id="ind-keys"></span>
        <span id="kap-key">▲▼ KAP bildirimi (yeşil olumlu, kırmızı olumsuz)</span>
        <span id="live-key" hidden><span class="line-key live-candle"></span>Son mum gün içi fiyatı: kesinleşmedi</span>
        <span id="settle-key" hidden>Kaynak çoğu gün yalnızca kapanış fiyatını veriyor: o günlerin mumu bir önceki kapanıştan çizildi</span>
        <span style="margin-left:auto">Grafik: <a href="https://www.tradingview.com/" target="_blank" rel="noopener">TradingView Lightweight Charts</a></span></div>
    </div>
    <section class="st-sum reveal" id="st-sum" aria-label="Özet">
      <div class="stats" id="st-stats">${'<div class="stat"><div class="skeleton" style="height:38px"></div></div>'.repeat(6)}</div>
      <div class="st-val" id="st-val" hidden></div>
    </section>
    <div class="card reveal" id="fc-card" style="margin-top:16px;animation-delay:.08s"><div class="card-head"><h2>Sırada ne olabilir?</h2><span class="hint">Hisseler arası sıralama · geçmişte test edildi</span></div><div id="fc">${skel(150)}</div></div>
    <div class="card reveal" id="mb-card" style="margin-top:16px;animation-delay:.085s" hidden><div class="card-head"><h2>Model sepeti</h2><a class="hint" href="#/model">Ayrı bir strateji · kanıt ve sınırlar →</a></div><div id="fc-model"></div></div>
    <div class="card reveal" id="tk-card" style="margin-top:16px;animation-delay:.09s"><div class="card-head"><h2>Takas: hisse kimde duruyor?</h2><span class="hint"></span></div><div id="tk">${skel(220)}</div></div>
    <div class="card reveal" id="akd-card" style="margin-top:16px;animation-delay:.095s"><div class="card-head"><h2>Aracı kurum dağılımı: kim aldı, kim sattı?</h2><span class="hint"></span></div><div id="akd">${skel(220)}</div></div>
    <div class="card reveal" id="fh-card" style="margin-top:16px;animation-delay:.1s"><div class="card-head"><h2>Bu hisseyi tutan fonlar</h2><span class="hint"></span></div><div id="fh">${skel(160)}</div></div>
    <div class="card reveal" id="fin-card" style="margin-top:16px;animation-delay:.1s"><div class="card-head"><h2>Mali tablolar: bilanço, gelir tablosu, nakit akışı</h2><span class="hint"></span></div><div id="fin">${skel(240)}</div></div>
    <div class="grid g-2" style="margin-top:16px">
     <div class="stack fill" id="st-talk">
      <div class="card reveal" style="animation-delay:.1s"><div class="card-head"><h2>Yapay zekâ yorumu</h2><button class="btn" id="ins-go">
        <svg viewBox="0 0 24 24"><path d="M12 3l2.2 5.8L20 11l-5.8 2.2L12 19l-2.2-5.8L4 11l5.8-2.2z"/></svg>Yorum üret</button></div>
        <div id="ins"><div class="empty">Teknik sinyaller, KAP haberleri ve X duygusunu birlikte yorumlatmak için "Yorum üret"e bas.</div></div></div>
      <div class="card reveal" style="animation-delay:.12s"><div class="card-head"><h2>X'te ne konuşuluyor?</h2><button class="btn" id="soc-go">
        <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>Şimdi ara</button></div><div id="soc">${skel(140)}</div></div>
      <div class="card reveal" style="animation-delay:.14s"><div class="card-head"><h2>Teknik sinyaller</h2><span class="hint">Son 60 gün</span></div><div id="sig">${skel(220)}</div></div>
     </div>
      <div class="card reveal follow" id="kap-card" style="animation-delay:.16s"><div class="card-head"><h2>KAP bildirimleri</h2><span class="hint" id="kap-n"></span></div><div id="kap" class="fill-scroll">${skel(220)}</div></div>
    </div>
    </div>`;
  stockTools();
  stockTabs(v);

  window.Watch?.mountActions($('#st-actions'), sym);      // the star (takip listesi) and "Alarm kur" (watchlist.js)
  $$('#draw-bar [data-tool]').forEach((b) => b.onclick = () => {
    const t = b.dataset.tool;
    if (t === 'clear') { if (confirm('Bu hissedeki tüm çizimler silinsin mi?')) window.__draw?.clear(); return; }
    window.__draw?.setTool(t === 'select' ? null : t);
  });
  // the currency is the symbol's own until the user picks one: the server knows which symbols are priced in dollars
  const st = { range: '1y', interval: '1d', currency: null };
  const load = async () => {
    const intraday = ['15m', '1h', '4h'].includes(st.interval);
    $('#st-range-g').style.display = intraday ? 'none' : '';
    $('#st-chart').style.opacity = '.35';
    try {
      const m = await api(`/market/${sym}?range=${st.range}&interval=${st.interval}${st.currency ? `&currency=${st.currency}` : ''}`);
      st.currency = m.currency;
      $$('#st-cur button').forEach((x) => x.classList.toggle('on', x.dataset.c === st.currency));
      drawPrice(m);
      window.dispatchEvent(new Event('finsent:chart'));
      return m;
    } catch (e) { toast(e.message); throw e; } finally { $('#st-chart').style.opacity = '1'; }
  };
  window.__stock = { sym, quote: null, st, overlays: [], apply: async (actions) => {
    let reload = false;
    for (const a of actions || []) {
      if (a.type === 'clear') { window.__stock.overlays = []; window.__draw?.clear('agent'); }
      else if (a.type === 'set_view') {
        if (a.interval) st.interval = a.interval;
        if (a.range) st.range = a.range;
        if (a.currency) st.currency = a.currency;
        reload = true;
      } else if (['trendline', 'channel', 'fib'].includes(a.type) && Array.isArray(a.points) && window.__draw) {
        const pts = a.points.filter((q) => q && q.date && isFinite(q.price)).map((q) => ({ t: window.__draw.naiveMs(String(q.date).slice(0, 16)), p: Number(q.price) }));
        if (pts.length >= (a.type === 'channel' ? 3 : 2)) window.__draw.add([{ type: a.type === 'trendline' ? 'trend' : a.type, pts, label: a.label || null }]);
      } else if (a.type === 'hline' || a.type === 'marker') window.__stock.overlays.push(a);
    }
    if (reload) {
      $$('#st-int button').forEach((x) => x.classList.toggle('on', x.dataset.i === st.interval));
      $$('#st-range button').forEach((x) => x.classList.toggle('on', x.dataset.r === st.range));
      $$('#st-cur button').forEach((x) => x.classList.toggle('on', x.dataset.c === st.currency));
      await load().catch(() => {});
    } else renderOverlays();
    document.getElementById('st-chart')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  } };
  let m;
  const page = Live.page;
  try { m = await load(); } catch (e) { if (page === Live.page) v.innerHTML = `<div class="empty">${esc(sym)} için veri bulunamadı.</div>`; return; }
  if (page !== Live.page) return;                       // the user left while the bars were on their way
  if (window.__pendingChart?.length) { const q = window.__pendingChart.splice(0); window.__stock.apply(q); }
  const segBind = (id, key, attr) => $$(`#${id} button`).forEach((b) => b.onclick = async () => {
    $$(`#${id} button`).forEach((x) => x.classList.toggle('on', x === b));
    st[key] = b.dataset[attr];
    if (key === 'interval') {  // a sensible default window per candle size
      st.range = { '1w': '5y', '1mo': 'all' }[st.interval] || (st.interval === '1d' ? '1y' : st.range);
      $$('#st-range button').forEach((x) => x.classList.toggle('on', x.dataset.r === st.range));
    }
    await load().catch(() => {});
  });
  segBind('st-range', 'range', 'r');
  segBind('st-int', 'interval', 'i');
  segBind('st-cur', 'currency', 'c');
  $('#st-name').textContent = cleanTitle(m.title) || ' ';
  renderStats(m.stats);
  $('#asof').textContent = `Son kapanış: ${fdate(m.to)}`;

  const market = m.market || 'bist';
  if (market !== MARKET && !INSTRUMENTS.has(sym)) setMarket(market, false);     // a link into another market: the selector follows
  loadQuote(sym, m.stats, m.usd_quoted ? '$' : '', m);
  Live.every(() => loadQuote(sym, m.stats, m.usd_quoted ? '$' : '', m));
  window.ChartInd?.mount(market, sym);
  if (market !== 'bist') {   // crypto / US: none of the Borsa İstanbul cards (KAP, custody, broker distribution, funds, the model)
    ['fc-card', 'mb-card', 'tk-card', 'akd-card', 'fh-card', 'kap-key'].forEach((id) => document.getElementById(id)?.remove());
    const company = market === 'us' && !INSTRUMENTS.has(sym);
    if (company) window.loadFinancials?.(sym);        // US companies' statements come from SEC
    else document.getElementById('fin-card')?.remove();
    renderValuation(sym, m, company);
    document.querySelectorAll('#soc-go, #ins-go').forEach((b) => b.closest('.grid')?.remove());
    document.getElementById('sig')?.closest('.grid')?.remove();
    window.renderWorldAsset?.(sym, m);
    return;
  }
  if (INSTRUMENTS.has(sym)) {   // gold / FX / index: no KAP, forecast or X cards - show cross-asset analysis instead
    document.getElementById('kap-key')?.remove();        // gold, FX and the indices have no KAP disclosures to mark
    document.getElementById('mb-card')?.remove();
    $('#fc-card').outerHTML = `<div class="card reveal" id="gold-card" style="margin-top:16px"><div class="card-head"><h2>${sym === 'ALTIN' || sym === 'XAUUSD' ? 'Altın analizi' : 'Karşılaştırmalı görünüm'}</h2>
      ${sym === 'XU100' || sym === 'SPX' ? '<span class="hint">Gram altın, ons, döviz ve borsa</span>' : '<a class="hint" href="#/madenler">Kıymetli madenler sayfası →</a>'}</div><div id="gold">${skel(260)}</div></div>`;
    document.querySelectorAll('#soc-go, #ins-go').forEach((b) => b.closest('.grid')?.remove());
    document.getElementById('sig')?.closest('.grid')?.remove();
    document.getElementById('tk-card')?.remove();
    document.getElementById('akd-card')?.remove();
    document.getElementById('fh-card')?.remove();
    document.getElementById('fin-card')?.remove();
    if (METALS.has(sym)) {       // the range model exists for gold and silver; platinum and palladium say plainly that they have none
      $('#gold-card').insertAdjacentHTML('beforebegin', `<div class="card reveal" id="gfc-card" style="margin-top:16px"><div class="card-head"><h2>Sırada ne olabilir?</h2>
        <span class="hint">${GOLD_FC.has(sym) ? 'Oynaklık modeli · 2012–2026 ileri yürüyen testte kalibre' : ''}</span></div><div id="gfc">${skel(GOLD_FC.has(sym) ? 220 : 60)}</div></div>`);
      renderGoldForecast(sym, m.to, m.stats?.close);
    }
    window.loadViop?.(sym);
    renderGold(sym);
    return;
  }
  loadForecast(sym, m.to, m.stats?.close);
  // the cards further down are asked for as they come near the screen: most visits never scroll past the forecast
  whenNear('fc-card', () => window.loadModelRank?.(sym));
  whenNear('tk-card', () => window.loadTakas?.(sym));
  whenNear('akd-card', () => window.loadAkd?.(sym));
  window.loadViop?.(sym);
  whenNear('fh-card', () => window.loadFundHolders?.(sym));
  window.loadFinancials?.(sym);
  renderValuation(sym, m, true);
  loadNewsAlert(sym);
  whenNear('soc', () => loadSocial(sym));
  $('#soc-go').onclick = () => runSocial(sym);
  $('#ins-go').onclick = () => runInsight(sym);

  const [pats, disc] = await Promise.all([api(`/patterns?symbol=${sym}&limit=40`), api(`/disclosures?symbol=${sym}&limit=15`)]);
  const recent = pats.items.filter((p) => (Date.parse(m.to) - Date.parse(p.trade_date)) / 864e5 <= 60);
  $('#sig').innerHTML = recent.length ? recent.slice(0, 10).map((p) => {
    const [name, desc] = PATTERN[p.pattern] || [p.pattern, ''];
    const R = patternRecord(pats.track, p.pattern, p.direction, p.strength);
    const det = patternDetail(p);
    return `<div class="signal"><div class="ic ${R.cls}">${R.icon}</div><div style="flex:1;min-width:0">
      <div class="t">${esc(name)} <span class="muted small" style="font-weight:400">· ${fdate(p.trade_date)}</span>${R.tag ? ` <span class="pill">${R.tag}</span>` : ''}</div>
      <div class="d">${esc(desc)}${det ? ` <span class="muted">(${esc(det)})</span>` : ''}</div>${R.line ? `<div class="muted small">${R.line}</div>` : ''}</div>
      <div title="Sinyal gücü"><div class="note">${R.word}</div><div class="strength"><i style="width:${Math.round(p.strength * 100)}%"></i></div></div></div>`;
  }).join('') : '<div class="empty">Son 60 günde belirgin sinyal yok</div>';
  $('#kap-n').textContent = disc.total ? `${disc.total} bildirim` : '';
  $('#kap').innerHTML = disc.items.length ? disc.items.map((d) => newsItem(d, false)).join('') : '<div class="empty">Bu hisse için KAP bildirimi yok</div>';
  if (page !== Live.page || MARKET !== 'bist') return;
  KapLive.follow({ box: () => $('#kap'), items: disc.items, symbol: sym, showSym: false, cap: 40, onLook(f, m) {
    const n = KapLive.arrived(f);
    if ($('#kap-n') && n) $('#kap-n').textContent = `${disc.total + f.fresh.size + f.unsent} bildirim · ${f.fresh.size + f.unsent} yeni`;
    // a strongly negative disclosure has just arrived: the badge above the chart is asked for again
    if (m.added.some((id) => { const d = f.items.find((x) => x.disclosure_id === id); return d && d.label === 'negative' && Number(d.score) <= -0.7; })) loadNewsAlert(sym);
  } });
}


const GOLD_FC = new Set(['ALTIN', 'XAUUSD', 'GUMUS', 'XAGUSD']);      // the symbols the range model is built for (pipeline: gold_forecast.TARGETS)
// how each metal is said in the forecast texts: nominative, "for ..." ("Altında" also reads as "under"), "to ..."
const METAL_TR = { GOLD: ['altın', 'Altın için', 'altına'], SILVER: ['gümüş', 'Gümüş için', 'gümüşe'], PLATINUM: ['platin', 'Platin için', 'platine'], PALLADIUM: ['paladyum', 'Paladyum için', 'paladyuma'] };
const metalOf = (sym) => (/^(XPT|PLATIN)/.test(sym) ? 'PLATINUM' : /^(XPD|PALADYUM)/.test(sym) ? 'PALLADIUM' : /^(XAG|GUMUS)/.test(sym) ? 'SILVER' : 'GOLD');
const priceDec = (p, currency) => (Math.abs(p) < 1 ? pxDec(p) : currency === 'USD' && Math.abs(p) < 100 ? 3 : 2);
const HZ_NAME = { 1: 'Yarın', 5: '1 hafta', 20: '1 ay' };
// How old a forecast is. It is computed from one day's close (`as_of`) and its horizons count
// trading days from that day. The prices beside it can be of a later day (the daily prices come
// from the server's own job, the forecasts from the machine that trains the models): "tomorrow"
// and "today" would then be said of days that are over. `age` is the weekdays from the forecast's
// close to the last price day (holidays are not known here, so it can run a day ahead around one).
// From one day on the block names the close it was computed from and its horizons lose "tomorrow";
// past FC_KEEP days it is `old`: said to be out of date instead of shown.
const FC_KEEP = 5;
function weekdaysBetween(from, to) {
  const a = Date.parse(`${String(from || '').slice(0, 10)}T00:00:00Z`), b = Date.parse(`${String(to || '').slice(0, 10)}T00:00:00Z`);
  if (isNaN(a) || isNaN(b) || b <= a) return 0;
  const days = Math.round((b - a) / 864e5), first = new Date(a).getUTCDay();      // the days a+1 .. a+days
  let n = Math.floor(days / 7) * 5;
  for (let i = 1; i <= days % 7; i++) { const dow = (first + i) % 7; if (dow !== 0 && dow !== 6) n++; }
  return n;
}
function fcAge(asOf, lastDay) {
  const age = weekdaysBetween(asOf, lastDay);
  return { age, old: age > FC_KEEP, asOf: String(asOf || '').slice(0, 10) };
}
// what a horizon is called: "Yarın" only while the forecast's day is the last price day
const hzName = (days, age = 0) => (age ? { 1: '1 gün', 5: '1 hafta', 20: '1 ay' }[days] : HZ_NAME[days]) || `${days} gün`;
const fcDay = (asOf) => { const d = new Date(`${String(asOf).slice(0, 10)}T00:00:00Z`); return isNaN(d) ? esc(asOf) : `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };
// the forecast is of an earlier close than the prices on the page: said in plain sight, above the numbers
const fcOldNote = (w) => `<div class="fc-old"><b>Bu tahmin ${fdate(w.asOf)} kapanışına göre hesaplandı.</b> O günden beri ${w.age} iş günü geçti:
  aralıklar ve olasılıklar o kapanıştan sayılır, bugünden değil. Yeni tahmin hesaplanınca burası yenilenir.</div>`;
// ... and of a close too far back to be shown as a forecast at all
const fcGone = (w) => `<div class="fc-old"><b>Tahmin güncel değil.</b> Son tahmin ${fdate(w.asOf)} kapanışından hesaplandı; o günden beri ${w.age} iş günü geçti
  ve fiyat değişti. Eskimiş aralıkları ve olasılıkları bugünün tahmini gibi göstermiyoruz: yeni tahmin hesaplandığında burada görünür.</div>`;
// Probability bands (p05/p16/p50/p84/p95 per horizon): shared by the gold and stock forecast cards.
// `when` (fcAge) and `last` (the price now) are given when the forecast may be of an earlier close than the page's prices.
function rangeBlock(horizons, close, cur, d, btnId, when = null, last = null) {
  const age = when ? when.age : 0, seen = age && Number(last) > 0 ? Number(last) : null;
  const lo = Math.min(close, seen ?? close, ...horizons.map((h) => h.p05)), hi = Math.max(close, seen ?? close, ...horizons.map((h) => h.p95));
  const x = (v) => ((v - lo) / (hi - lo || 1)) * 100;
  const cov = (h) => (h.coverage_90 === null || h.coverage_90 === undefined ? '' : `<div class="gfc-c note">Test kapsaması <b>%${num(h.coverage_90 * 100, 0)}</b> <span class="muted">(hedef %90)</span></div>`);
  const dot = age ? `${fcDay(when.asOf)} kapanışı` : 'bugün';
  return `<div class="gfc-rows">${horizons.map((h) => `
      <div class="gfc-row${age >= h.days ? ' past' : ''}">
        <div class="gfc-h"><b>${hzName(h.days, age)}</b><span class="note">${age >= h.days ? 'süresi doldu' : `${h.days} işlem günü`}</span></div>
        <div class="gfc-track" title="Açık bant: %90 olasılık · koyu bant: %68 olasılık · çizgi: medyan · nokta: ${age ? `${fcDay(when.asOf)} kapanışı${seen ? ' · halka: son fiyat' : ''}` : 'bugünkü fiyat'}">
          <i class="b90" style="left:${x(h.p05)}%;width:${x(h.p95) - x(h.p05)}%"></i>
          <i class="b68" style="left:${x(h.p16)}%;width:${x(h.p84) - x(h.p16)}%"></i>
          <i class="med" style="left:${x(h.p50)}%"></i><i class="now" style="left:${x(close)}%"></i>${seen ? `<i class="last" style="left:${x(seen)}%"></i>` : ''}
        </div>
        <div class="gfc-n num"><div>${cur}${num(h.p16, d)} – ${cur}${num(h.p84, d)} <span class="note">%68</span></div>
          <div class="note">${cur}${num(h.p05, d)} – ${cur}${num(h.p95, d)} · %90</div></div>
        ${cov(h)}
      </div>`).join('')}
    </div>
    <div class="gfc-legend note"><span><i class="sw b90"></i>%90 olasılık</span><span><i class="sw b68"></i>%68 olasılık</span><span><i class="sw med"></i>medyan</span><span><i class="sw now"></i>${dot} ${cur}${num(close, d)}</span>
      ${seen ? `<span><i class="sw last"></i>son fiyat ${cur}${num(seen, d)}</span>` : ''}
      <button class="btn" id="${btnId}" style="margin-left:auto;padding:4px 10px;font-size:12px">1 aylık aralığı grafikte göster</button></div>`;
}
function drawRange(h20, currency) {
  const S = window.__stock;
  if (!S || !h20) return;
  S.overlays = (S.overlays || []).filter((o) => !o.gold);
  S.apply([...(S.st.currency !== currency ? [{ type: 'set_view', currency }] : []),
    { type: 'hline', price: h20.p95, label: '1 ay %95', kind: 'resistance', gold: 1 }, { type: 'hline', price: h20.p84, label: '1 ay %84', kind: 'target', gold: 1 },
    { type: 'hline', price: h20.p16, label: '1 ay %16', kind: 'target', gold: 1 }, { type: 'hline', price: h20.p05, label: '1 ay %5', kind: 'support', gold: 1 }]);
}
async function renderGoldForecast(sym, lastDay = null, lastPrice = null) {
  const box = $('#gfc');
  let f;
  const none = GOLD_FC.has(sym) ? '<div class="empty">Tahmin henüz üretilmedi</div>'
    : `<div class="empty">${METAL_TR[metalOf(sym)][0].replace(/^./, (c) => c.toLocaleUpperCase('tr'))} için tahmin modeli yok: aralık tahmini yalnızca altın ve gümüş için üretiliyor.</div>`;
  try { f = await api(`/forecast/${sym}`); } catch { box.innerHTML = none; return; }
  if (f.version !== 'gold-v1') { box.innerHTML = none; return; }
  const when = fcAge(f.as_of, lastDay);
  if (when.old) { box.innerHTML = fcGone(when); return; }
  const cur = f.currency === 'USD' ? '$' : '₺', d = f.close > 1000 ? 0 : 2;
  const v = f.vol, h20 = f.horizons.find((h) => h.days === 20) || f.horizons.at(-1);
  const dirAuc = f.horizons.map((h) => h.direction_auc).filter((a) => a !== null && a !== undefined);
  const aucTxt = dirAuc.length ? dirAuc.map((a) => num(a, 2)).join(' / ') : '–';
  const unit = (r) => r.unit === 'pct' ? pct(r.value, 1) : r.unit === 'bp' ? `${r.value > 0 ? '+' : ''}${num(r.value * 100, 0)} bp` : num(r.value, r.unit === 'z' ? 2 : 1);
  const rules = Object.entries(f.rules || {});
  // `silver`: any metal but gold (the textbook "support / pressure" labels are defined for gold only)
  const [metalNom, metalLoc, metalDat] = METAL_TR[f.metal] || METAL_TR[metalOf(sym)], silver = (f.metal || metalOf(sym)) !== 'GOLD';
  const bh = (f.rules || {})['Al-tut'], beat = bh ? rules.filter(([k, r]) => k !== 'Al-tut' && r.cagr > bh.cagr).map(([k]) => k) : [];
  box.innerHTML = `
    ${when.age ? fcOldNote(when) : ''}${rangeBlock(f.horizons, f.close, cur, d, 'gfc-draw', when, lastPrice)}
    <div class="stats" style="margin:18px 0 16px">
      <div class="stat"><div class="l">Beklenen oynaklık (yıllık)</div><div class="v num">${pct(v.forecast_ann, 1, false)}</div>
        <div class="d">son 5 yıl yüzdelik dilimi: ${num(v.pctile_5y * 100, 0)}</div></div>
      <div class="stat"><div class="l">1 ayda yükseliş sıklığı</div><div class="v num">${pct(h20.up_rate_10y, 0, false)}</div><div class="d">son 10 yıl, medyan ${pct(h20.median_move_10y, 1)}</div></div>
      <div class="stat"><div class="l">200 günlük ortalamaya göre</div><div class="v num ${dirCls(f.trend.d_sma200)}">${pct(f.trend.d_sma200, 1)}</div><div class="d">zirveden ${pct(f.trend.dist_hi, 1)} · RSI ${num(f.trend.rsi, 0)}</div></div>
    </div>
    <div class="gfc-honest"><b>Yön tahmini: güvenilir bir sinyal yok.</b> 28 makro ve teknik göstergeyle eğitilen yön modelleri (lojistik regresyon, gradient boosting)
      2012'den beri her yıl ileri yürüyerek test edildi. AUC ${aucTxt} (1 gün / 1 hafta / 1 ay; 0,50 yazı-tura demek). Bu yüzden ok yerine aralık gösteriyoruz.
      ${metalLoc} tahmin edilebilen şey fiyatın <i>ne kadar</i> oynayacağı, <i>hangi yöne</i> gideceği değil.</div>
    <div class="grid g-2" style="margin-top:18px">
      <div><div class="note" style="margin-bottom:8px">Makro tablo: ${when.age ? `${fdate(f.as_of)} günkü` : 'bugünkü'} değer, son 5 yıldaki yeri</div>
        <table class="tbl"><tbody>${(f.drivers || []).map((r) => `<tr><td>${esc(r.label)}</td><td class="num">${unit(r)}</td>
          <td><div class="range-bar" style="margin:6px 0;min-width:70px"><i style="left:${r.pctile_5y * 100}%"></i></div></td>
          <td>${silver ? '<span class="note">–</span>' : r.tilt ? `<span class="pill ${r.tilt === 'destek' ? 'pos' : 'neg'}">${r.tilt === 'destek' ? `${metalDat} destek` : `${metalDat} baskı`}</span>` : '<span class="note">normal</span>'}</td></tr>`).join('')}</tbody></table>
        <p class="note" style="margin:8px 0 0">${silver ? `Destek / baskı etiketleri altının ders kitabı ilişkilerine göre tanımlı; ${metalNom} risk dönemlerinde altından farklı davranabildiği için gösterilmiyor. ` : ''}"Destek / baskı" ders kitabı ilişkisidir (güçlü dolar ve yükselen faiz baskı yapar). Kısa vadeli yön için güvenilir değildir.</p></div>
      <div><div class="note" style="margin-bottom:8px">Basit kurallar · 2012–2026, %0,05 işlem maliyetiyle</div>
        <table class="tbl"><thead><tr><th>Kural</th><th>Yıllık</th><th>Sharpe</th><th>En kötü düşüş</th><th>Piyasada</th></tr></thead><tbody>
        ${rules.map(([k, r]) => `<tr${k === 'Al-tut' ? ' class="hl"' : ''}><td>${esc(k)}</td><td class="num ${dirCls(r.cagr)}">${pct(r.cagr, 1)}</td><td class="num">${num(r.sharpe, 2)}</td>
          <td class="num down">${pct(r.maxdd, 0)}</td><td class="num">${pct(r.time_in_market, 0, false)}</td></tr>`).join('')}</tbody></table>
        <p class="note" style="margin:8px 0 0">${beat.length
          ? `${beat.map(esc).join(', ')} bu dönemde al-tut'u geçti. Aynı testte yön modelleri yazı-tura çıktığı için bunu kalıcı bir avantaj değil, olası şans olarak okuyun.`
          : 'Hiçbir zamanlama kuralı al-tut stratejisini geçemedi. Bazıları en kötü düşüşü azalttı, ama getiriden daha fazlasını kaybettirdi.'}</p></div>
    </div>
    <p class="note" style="margin:12px 0 0">${esc(f.model.range)}. Veri: ${fdate(f.as_of)} kapanışı. ${esc(f.disclaimer)}</p>`;
  $('#gfc-draw').onclick = () => drawRange(h20, f.currency);
}

async function renderGold(sym) {
  const box = $('#gold');
  let d, own = null;
  try { d = await api('/gold-analysis'); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  // Silver, platinum and palladium are not among the card's columns: the page's own metal leads the table and the
  // figures, from the metals page's answer (the periods the two answers share), so the card is about this page too.
  if (METALS.has(sym) && sym !== 'ALTIN' && sym !== 'XAUUSD') {
    try { own = ((await api('/metals')).symbols || []).find((s) => s.symbol === sym) || null; } catch { own = null; }
  }
  const OWN = { '1 ay': 'change_1m', '3 ay': 'change_3m', '1 yıl': 'change_1y', '5 yıl': 'change_5y' };
  const cols = [...(own ? [[sym, own.name]] : []), ['ALTIN', 'Gram altın'], ['XAUUSD', 'Ons ($)'], ['USDTRY', 'Dolar/TL'], ['EURTRY', 'Euro/TL'], ['XU100', 'BIST 100'], ['XU100_in_gold', 'BIST altın bazında'], ['XU100_in_usd', 'BIST dolar bazında']];
  const cell = (r, k) => (own && k === sym ? own[OWN[r.period]] : r[k]);
  const c = d.correlations_1y, dec = d.decomposition;
  box.innerHTML = `
    <div class="stats" style="margin-bottom:16px">
      ${own ? `<div class="stat"><div class="l">${esc(own.name)} · 1 yıl</div><div class="v num ${dirCls(own.change_1y)}">${pct(own.change_1y, 1)}</div>
        <div class="d">gram altın ${pct(dec.gram_gold_change_1y, 1)} · dolar ${pct(dec.from_usdtry, 1)}</div></div>`
      : `<div class="stat"><div class="l">Gram altın · 1 yıl</div><div class="v num ${dirCls(dec.gram_gold_change_1y)}">${pct(dec.gram_gold_change_1y, 1)}</div>
        <div class="d">ons ${pct(dec.from_ounce, 1)} · dolar ${pct(dec.from_usdtry, 1)}</div></div>`}
      <div class="stat"><div class="l">BIST 100 kaç gram altın?</div><div class="v num">${num(d.now.XU100 / d.now.ALTIN, 2)} gr</div><div class="d">endeks ÷ gram altın</div></div>
      <div class="stat"><div class="l">Altın / gümüş oranı</div><div class="v num" id="g-gs-now">${num(d.now.XAUUSD / d.now.XAGUSD, 1)}</div><div class="d">1 ons altın = kaç ons gümüş</div></div>
      <div class="stat"><div class="l">1 yıllık korelasyon</div><div class="v num" style="font-size:14px">Altın~Dolar ${num(c['ALTIN~USDTRY'], 2)}</div><div class="d">Altın~BIST ${num(c['ALTIN~XU100'], 2)} · Altın~Gümüş ${num(c['XAUUSD~XAGUSD'], 2)}</div></div>
    </div>
    <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Dönem</th>${cols.map(([, l]) => `<th>${l}</th>`).join('')}</tr></thead><tbody>
      ${d.returns.map((r) => `<tr><td>${esc(r.period)}</td>${cols.map(([k]) => `<td class="num ${dirCls(cell(r, k))}">${pct(cell(r, k), 1)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
    <div class="grid g-2" style="margin-top:18px">
      <div><div class="note" style="margin-bottom:6px">Borsa altın karşısında: BIST 100 kaç gram altın ediyor? (haftalık)</div><div style="height:220px"><canvas id="g-ratio"></canvas></div></div>
      <div><div class="note" style="margin-bottom:6px">Altın / gümüş oranı (haftalık)</div><div style="height:220px"><canvas id="g-gs"></canvas></div></div>
    </div>
    <p class="note" style="margin:12px 0 0">Gram altın = ons altın (COMEX vadeli, Yahoo) × USD/TRY ÷ 31,1035. Kuyumcu/banka fiyatları makas ve işçilik nedeniyle farklı olabilir. Getiriler nominaldir, temettü ve faiz dahil değildir.</p>`;
  const S = d.series, lbl = S.dates.map((x) => x.slice(0, 4));
  lineChart('g-ratio', S.dates.map((x) => fdate(x)), S.xu100_grams, css('--accent'), { d: 2 });
  lineChart('g-gs', S.dates.map((x) => fdate(x)), S.gold_silver, '#d4d3ce', { d: 1 });
  void lbl;
  // the ratio of the moment, as the metals page shows it: from the live rows once both are of a later day than the close
  Live.once('instrument').then((a) => {
    const au = Live.of(a, 'XAUUSD', d.as_of), ag = Live.of(a, 'XAGUSD', d.as_of), el = document.getElementById('g-gs-now');
    if (el && au && ag && ag.price > 0) el.textContent = num(au.price / ag.price, 1);
  });
}

function renderStats(s) {
  const rsi = s.rsi_14;
  const rsiTxt = rsi === null || rsi === undefined ? '' : rsi < 30 ? 'Aşırı satım' : rsi > 70 ? 'Aşırı alım' : 'Nötr bölge';
  const pos52 = s.high_52w > s.low_52w ? (s.close - s.low_52w) / (s.high_52w - s.low_52w) : 0.5;
  const trend = s.above_sma_200 === null ? '–' : s.above_sma_200 ? (s.above_sma_50 ? 'Güçlü yukarı' : 'Yukarı, zayıflıyor') : (s.above_sma_50 ? 'Aşağı, toparlanıyor' : 'Aşağı');
  const ret = (l, v) => `<div class="stat"><div class="l">${l}</div><div class="v num ${dirCls(v)}">${arrow(v)} ${pct(v, 1)}</div></div>`;
  $('#st-stats').innerHTML = `${ret('1 hafta', s.change_1w)}${ret('1 ay', s.change_1m)}${ret('3 ay', s.change_3m)}${ret('1 yıl', s.change_1y)}
    <div class="stat"><div class="l">52 hafta aralığı</div><div class="range-bar"><i style="left:${Math.max(0, Math.min(1, pos52)) * 100}%"></i></div>
      <div class="d num">${px(s.low_52w)} – ${px(s.high_52w)}</div></div>
    <div class="stat"><div class="l">RSI · trend</div><div class="v num">${num(rsi, 0)} <span class="small muted" style="font-weight:400">${rsiTxt}</span></div><div class="d">${trend}</div></div>`;
}

const TZ_SHIFT = 3 * 3600;  // show Istanbul wall-clock time on the intraday axis
function barTime(b, intraday) {
  if (!intraday) return b.trade_date;
  return Math.floor(Date.parse(b.trade_date.replace(' ', 'T') + ':00Z') / 1000);
}
function sma(values, n) {
  const out = []; let sum = 0;
  values.forEach((v, i) => { sum += v; if (i >= n) sum -= values[i - n]; out.push(i >= n - 1 ? sum / n : null); });
  return out;
}
// Some sources give a day's settlement and nothing else: open, high, low and close are one price
// (platinum and palladium futures on most days; gold and silver on a few). Drawn as they are, such
// a series is a row of dashes that reads as a broken chart. When they are a large part of what is
// shown, each of them is drawn from the previous close to its own, so the day's move has a body;
// `only` marks them, and the legend then names the close alone. A stock locked at its limit all
// day is one price too, but such days are few in a series: that series is left as the source gave it.
const CLOSE_ONLY_SHARE = 1 / 3;
function candleBars(bars) {
  const rows = bars.map((b) => {
    const close = Number(b.close), open = b.open !== null && b.open !== undefined ? Number(b.open) : close;
    return { open, high: Math.max(Number(b.high ?? close), open, close), low: Math.min(Number(b.low ?? close), open, close), close, only: false };
  });
  const flat = rows.map((r) => r.high - r.low <= Math.abs(r.close) * 1e-9);
  if (rows.length < 2 || flat.filter(Boolean).length / rows.length <= CLOSE_ONLY_SHARE) return rows;
  rows.forEach((r, i) => {
    if (!i || !flat[i]) return;
    const prev = rows[i - 1].close;
    Object.assign(r, { open: prev, high: Math.max(prev, r.close), low: Math.min(prev, r.close), only: true });
  });
  return rows;
}
const OVERLAY_COLOR = { support: '#35ad6e', resistance: '#c2413b', stop: '#c2413b', target: '#dcae57', neutral: '#a3a29d' };
function renderOverlays() {
  const R = window.__chartRefs, O = window.__stock?.overlays || [];
  if (!R) return;
  R.lines.forEach((l) => { try { R.candle.removePriceLine(l); } catch { /* chart rebuilt */ } });
  R.lines = [];
  const agentMarkers = [];
  for (const o of O) {
    if (o.type === 'hline' && isFinite(o.price)) {
      R.lines.push(R.candle.createPriceLine({ price: Number(o.price), color: OVERLAY_COLOR[o.kind] || OVERLAY_COLOR.neutral, lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: o.label || '' }));
    } else if (o.type === 'marker' && o.date) {
      const t = R.barFor(String(o.date).slice(0, 10));
      if (t !== null && t !== undefined) agentMarkers.push({ time: t, position: o.direction === 'down' ? 'aboveBar' : 'belowBar',
        color: '#dcae57', shape: o.direction === 'down' ? 'arrowDown' : o.direction === 'up' ? 'arrowUp' : 'circle', text: o.text || '' });
    }
  }
  R.candle.setMarkers([...R.baseMarkers, ...agentMarkers].sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0)));
}
function drawPrice(m) {
  const el = $('#st-chart');
  const intraday = ['15m', '1h', '4h'].includes(m.interval);
  const unit = { '15m': '15dk', '1h': 'saatlik', '4h': '4 saatlik', '1d': 'günlük', '1w': 'haftalık', '1mo': 'aylık' }[m.interval] || 'günlük';
  const cur = m.currency === 'USD' ? '$' : '₺';
  if (lw) { lw.remove(); lw = null; }
  lw = LightweightCharts.createChart(el, {
    autoSize: true,
    layout: { background: { type: 'solid', color: 'transparent' }, textColor: '#6e6d68', fontFamily: 'Inter', fontSize: 11, attributionLogo: false },
    grid: { vertLines: { color: 'rgba(255,255,255,.025)' }, horzLines: { color: 'rgba(255,255,255,.04)' } },
    rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.22 } },
    timeScale: { borderVisible: false, timeVisible: intraday, secondsVisible: false },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: 'rgba(255,255,255,.18)', labelBackgroundColor: '#18181b' }, horzLine: { color: 'rgba(255,255,255,.18)', labelBackgroundColor: '#18181b' } },
    localization: { locale: 'tr-TR', priceFormatter: (p) => `${num(p, priceDec(p, m.currency))}` },
    // a vertical swipe on the chart scrolls the page (the library keeps it for itself by default, and on a phone the
    // chart is most of the screen); a sideways drag still moves the bars and a pinch zooms. Touch only: the mouse is as before.
    handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
  });
  const up = css('--up'), down = css('--down');
  const bars = m.bars.filter((b) => b.close !== null);
  const candle = lw.addCandlestickSeries({ upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down, priceLineColor: 'rgba(255,255,255,.25)' });
  const small = Number(bars.at(-1)?.close);
  if (small > 0 && small < 1) {   // a price below one: the scale needs the decimals the price has
    const dec = pxDec(small);
    candle.applyOptions({ priceFormat: { type: 'price', precision: dec, minMove: Math.pow(10, -dec) } });
  }
  const T = bars.map((b) => barTime(b, intraday));
  const ohlc = candleBars(bars);
  candle.setData(ohlc.map((r, i) => ({ time: T[i], open: r.open, high: r.high, low: r.low, close: r.close })));
  const closeOnly = new Set(T.filter((t, i) => ohlc[i].only));      // the bars the source gave one price for
  const settleKey = document.getElementById('settle-key');
  if (settleKey) settleKey.hidden = !closeOnly.size;
  const vol = lw.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false });
  lw.priceScale('vol').applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
  vol.setData(bars.map((b, i) => ({ time: T[i], value: Number(b.volume_try || 0),
    color: ohlc[i].close >= ohlc[i].open ? 'rgba(53,173,110,.28)' : 'rgba(194,65,59,.28)' })));
  const closes = bars.map((b) => Number(b.close));
  // a disclosure belongs to the last bar starting on or before its event day
  const dayOf = bars.map((b) => b.trade_date.slice(0, 10));
  const barFor = (d) => { let k = -1; for (let i = 0; i < dayOf.length && dayOf[i] <= d; i++) k = i; return k < 0 ? null : T[k]; };
  const markers = (m.events || []).filter((e) => e.event_date && e.label && e.label !== 'neutral' && barFor(e.event_date) !== null)
    .map((e) => ({ time: barFor(e.event_date), position: e.label === 'positive' ? 'belowBar' : 'aboveBar',
      color: e.label === 'positive' ? up : down, shape: e.label === 'positive' ? 'arrowUp' : 'arrowDown' }))
    .sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
  const seen = new Set();
  const baseMarkers = markers.filter((x) => { const k = x.time + x.shape; if (seen.has(k)) return false; seen.add(k); return true; });
  candle.setMarkers(baseMarkers);
  window.__chartRefs = { candle, baseMarkers, barFor, lines: [], currency: m.currency, interval: m.interval, native: m.usd_quoted ? 'USD' : 'TRY',
    lastDay: bars.at(-1)?.trade_date.slice(0, 10) || null, liveDay: null, show: null };
  renderOverlays();
  window.__draw?.attach({ chart: lw, candle, el, symbol: m.symbol, currency: m.currency, intraday, interval: m.interval,
    times: bars.map((b) => window.__draw.naiveMs(b.trade_date)), lastClose: Number(bars.at(-1)?.close) });
  lw.timeScale().fitContent();
  const evByDate = {};
  (m.events || []).forEach((e) => { const t = e.event_date && barFor(e.event_date); if (t !== null && t !== undefined) (evByDate[t] ||= []).push(e); });
  const label = (t) => (intraday ? fdate(new Date((t - TZ_SHIFT) * 1000).toISOString(), true) : fdate(t));
  const legend = $('#st-legend');
  const show = (b, t) => {
    if (!b) return;
    const ch = b.close / b.open - 1;
    const ev = evByDate[t] || [];
    const d = priceDec(b.close, m.currency);
    // a bar with the close alone: its "open" is the previous close, so it is not shown as an open, a high and a low
    const prices = closeOnly.has(t) && t !== window.__chartRefs?.liveDay
      ? `<span>K <b>${cur}${num(b.close, d)}</b></span><span class="${dirCls(ch)}">${arrow(ch)} ${pct(ch)}</span><span>yalnızca kapanış fiyatı</span>`
      : `<span>A <b>${cur}${num(b.open, d)}</b></span><span>Y <b>${num(b.high, d)}</b></span>
      <span>D <b>${num(b.low, d)}</b></span><span>K <b>${cur}${num(b.close, d)}</b></span><span class="${dirCls(ch)}">${arrow(ch)} ${pct(ch)}</span>`;
    legend.innerHTML = `<span>${label(t)}</span>${prices}
      ${!intraday && t === window.__chartRefs?.liveDay ? '<span style="color:var(--accent-text)">gün içi · kesinleşmedi</span>' : ''}
      ${ev.length ? `<span style="color:var(--accent-text)">${ev.length} KAP bildirimi: ${esc((ev[0].subject || '').slice(0, 60))}</span>` : ''}
      ${window.ChartInd?.legend(t) || ''}`;
  };
  if (ohlc.length) show(ohlc.at(-1), T[T.length - 1]);
  lw.subscribeCrosshairMove((p) => { if (p.time) show(p.seriesData.get(candle), p.time); });
  window.__chartRefs.show = show;
  // the moving averages, the chosen indicators and a compared symbol (chart-ind.js); the legend is redrawn once their numbers are in
  window.ChartInd?.draw({ chart: lw, candle, el, T, closes, intraday, interval: m.interval, unit, currency: m.currency, range: m.range,
    sym: m.symbol || window.__stock?.sym, market: m.market || 'bist',
    onLegend: () => {
      if (window.__chartRefs?.candle !== candle) return;      // the chart was rebuilt meanwhile
      if (window.__chartRefs.liveDay) liveCandle(); else if (ohlc.length) show(ohlc.at(-1), T[T.length - 1]);
    } });
  liveCandle();
}
// Today's candle on the daily chart while the day is not over: the daily series ends at the last
// finished session, the quote knows the session in progress (its first, highest, lowest and last
// price). Drawn paler than a finished candle and named as unfinished in the legend and under the
// chart; only in the symbol's own currency, where no exchange rate of the moment is needed.
function liveCandle() {
  const R = window.__chartRefs, q = window.__stock?.quote, key = document.getElementById('live-key');
  if (key) key.hidden = true;
  if (!R || !q || R.interval !== '1d' || R.currency !== R.native || !R.lastDay || !q.market_time || !(Number(q.price) > 0)) return;
  // the day a price belongs to, as the daily bars are dated: the UTC date (Borsa İstanbul, the US session, a crypto day and a metals session all fall inside one)
  const dayOf = (iso) => { const t = new Date(iso); return isNaN(t) ? '' : t.toISOString().slice(0, 10); };
  const day = dayOf(q.market_time), dow = new Date(q.market_time).getUTCDay();
  const crypto = /Binance/.test(q.source || '');
  if (day <= R.lastDay || (!crypto && (dow === 0 || dow === 6))) return;
  const pts = (q.intraday || []).filter((p) => dayOf(p.t) === day).map((p) => Number(p.p)).filter((x) => x > 0);
  const close = Number(q.price), open = pts.length ? pts[0] : Number(q.previous_close) || close;
  let high = Math.max(open, close, ...pts), low = Math.min(open, close, ...pts);
  if (!crypto) {                                         // the source's own high and low of the session (a coin's are of the last 24 hours, not of the day)
    if (Number(q.day_high) >= high) high = Number(q.day_high);
    if (Number(q.day_low) > 0 && Number(q.day_low) <= low) low = Number(q.day_low);
  }
  const c = close >= open ? 'rgba(53,173,110,.45)' : 'rgba(194,65,59,.45)';
  try { R.candle.update({ time: day, open, high, low, close, color: c, wickColor: c, borderColor: c }); } catch { return; }      // the chart was rebuilt meanwhile
  R.liveDay = day;
  if (key) key.hidden = false;
  R.show?.({ open, high, low, close }, day);
}

// What the header says after a quote's time. A quote older than QUOTE_STALE_MIN minutes is the last price of a
// session that is over, not a price running 15 minutes behind (the metals page says "seans kapalı" of the same moment).
// A quote the server answered from what it kept, because the source did not answer (stale), is only the last known price.
const QUOTE_STALE_MIN = 45;
function quoteLag(source, market, ageMin, stale = false) {
  if (stale) return 'son bilinen';
  const old = !(ageMin <= QUOTE_STALE_MIN);
  if (/Binance/.test(source || '')) return old ? '' : 'canlı';
  if (old) return 'seans kapalı';
  return market === 'us' ? 'gecikmeli olabilir' : '15 dk gecikmeli';
}
async function loadQuote(sym, stats, unit = '', m = null) {
  const show = (v) => (INSTRUMENTS.has(sym) && !(v === null || v === undefined || isNaN(v)) ? num(v, instDec(sym, v)) : px(v));
  try {
    const q = await api(`/quote/${sym}`);
    if (window.__stock?.sym !== sym) return;             // the user has moved on
    const price = $('#st-price');
    price.textContent = unit + show(q.price);
    // a source that did not answer: the server sent the last price it knew (its cache or the 15-minute table) or the last close
    const close = q.stale && q.stale_from === 'close', at0 = q.stale && !close ? ftime(q.market_time || q.as_of) : '';
    const label = !q.stale ? `${esc(q.source)} · ${fdate(q.market_time, true)}`
      : close ? `Günlük kapanış · ${fdate(q.as_of)} · anlık fiyat alınamadı`
        : `Son bilinen fiyat${at0 ? ` · ${esc(at0)}` : ''} · kaynak şu an yanıt vermiyor`;
    price.classList.toggle('stale', !!q.stale);
    if (q.stale && !close && at0) price.title = `Anlık fiyat alınamadı; gösterilen ${at0} tarihli son fiyat.`;
    else price.removeAttribute('title');
    $('#st-chg').innerHTML = `${chg((q.change_pct ?? 0) / 100)}<span class="muted small" id="st-src">${label}</span>`;
    window.__stock.quote = q;
    liveCandle();
    // the header: the quote's own time (Istanbul) once it is of a later day than the last daily close
    const at = q.market_time ? new Date(Date.parse(q.market_time) + TZ_SHIFT * 1000).toISOString().slice(0, 16) : '';
    if (m && at.slice(0, 10) > String(m.to).slice(0, 10)) {
      const lag = quoteLag(q.source, m.market, (Date.now() - Date.parse(q.market_time)) / 6e4, !!q.stale);
      $('#asof').textContent = `Fiyatlar: ${ftime(at)}${lag ? ` · ${lag}` : ''}`;
    }
  } catch {
    if (window.__stock?.sym !== sym) return;             // the user has moved on: never write onto another symbol's page
    if (window.__stock.quote) {                          // a price is on screen already: keep it, and say this look failed
      const src = $('#st-src');
      if (!/ · güncellenemedi$/.test(src.textContent)) src.textContent += ' · güncellenemedi';
      return;
    }
    $('#st-price').textContent = unit + show(stats.close);
    $('#st-price').classList.remove('stale');
    $('#st-chg').innerHTML = `${chg(stats.change_1d)}<span class="muted small" id="st-src">günlük kapanış</span>`;
  }
}

// Strongly negative KAP disclosure (score <= -0.7) in the last 20 trading days: the one news signal
// that held up in the event study (about -1.6% vs BIST 100 over 20 days), shown with its evidence.
async function loadNewsAlert(sym) {
  let a;
  try { a = await api(`/news-alert/${sym}`); } catch { return; }
  const box = $('#st-alert');
  // the user may have moved to another stock (or page) while the request was in flight
  const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
  if (!a.active || !box || !box.isConnected || here !== sym) return;
  const st = a.study, top = a.items[0];
  box.innerHTML = `<div class="news-alert reveal">
    <span class="pill neg">Olumsuz KAP bildirimi</span>
    <div style="flex:1;min-width:0"><div class="t">${esc(top.subject || 'Bildirim')} <span class="muted small">· ${fdate(top.event_date)} · ${top.trading_days_ago} işlem günü önce${a.items.length > 1 ? ` · +${a.items.length - 1} bildirim daha` : ''}</span></div>
      <div class="note">${esc(KapMerge.comment(top) || (top.key_points || []).slice(0, 2).join(' · ') || top.summary || '')}</div>
      <div class="note" style="margin-top:4px">Geçmişte böyle güçlü olumsuz bildirimlerden sonra hisseler 20 işlem gününde BIST 100'ün ortalama
        <b class="down">${pct(st.excess_20d, 1)}</b> gerisinde kaldı (${num(st.n, 0)} olay, ${esc(st.period)}). Ortalama küçük ve dağınık bir etki; satış sinyali değil, risk notu.</div></div>
    ${/^https:\/\//.test(top.url || '') ? `<a class="btn" href="${esc(top.url)}" target="_blank" rel="noopener" style="padding:4px 10px;font-size:12px">KAP'ta aç</a>` : ''}</div>`;
}
async function loadForecast(sym, lastDay = null, lastPrice = null) {
  const box = $('#fc');
  charts['fc-chart']?.destroy(); delete charts['fc-chart'];
  try {
    const f = await api(`/forecast/${sym}`);
    renderForecast(box, f, lastDay, lastPrice);
  } catch (e) {
    box.innerHTML = `<div class="empty">${e.status === 404 ? 'Bu hisse için sıralama yok. Model en az bir yıllık (250 seans) işlem geçmişi olan hisseleri sıralar; yeni halka açılan hisseler bu süre dolunca eklenir.' : esc(e.message)}</div>`;
  }
}
function trustText(auc) {
  if (auc === null || auc === undefined) return ['Model yok', ''];
  if (auc >= 0.58) return ['Güvenilirlik: iyi', 'pos'];
  if (auc >= 0.54) return ['Güvenilirlik: orta', 'acc'];
  return ['Güvenilirlik: zayıf', ''];
}
function rankWords(r) {
  if (r >= 0.9) return 'en güçlü %10';
  if (r >= 0.75) return 'üst çeyrek';
  if (r <= 0.1) return 'en zayıf %10';
  if (r <= 0.25) return 'alt çeyrek';
  return 'orta bölge';
}
// Forecast v3 (pipeline/finsent/forecast3.py): no up/down arrow. Whether the whole market rises is not forecastable;
// the model orders the stocks. Per horizon: the stock's percentile among today's stocks, what stocks in that decile
// did in the out-of-sample years (beat BIST 100, excess over the day's average), the reliability of the last three
// years, and the features that push the score up and down (the model's linear part).
const signPct = (v, d = 1) => (v === null || v === undefined ? '–' : `${v > 0 ? '+' : ''}%${num(v * 100, d)}`);
// A middle decile, or one whose stocks beat the index about as often as all stocks: its past says nothing either way.
const FC_EDGE = 0.02;
const fcNoEdge = (h) => (h.decile >= 4 && h.decile <= 7) || !(Math.abs((h.bucket?.beat ?? h.base_beat) - h.base_beat) >= FC_EDGE);
// The reliability is the model's over all stocks (its recent out-of-sample rank correlation), the same for every
// stock: said once, in plain words, under the ranks, and never coloured like a verdict on this stock.
const FC_REL = { 'güçlü': 'tutarlı', orta: 'kısmen tutarlı', 'zayıf': 'tutarsız' };
// "2024'ten", "2020'den", "2026'dan": the ablative a year is read with (its last spoken word decides)
const yearFrom = (y) => {
  const n = Number(y), one = n % 10, ten = Math.floor(n / 10) % 10;
  const soft = { 0: ['den', 'dan', 'den', 'dan', 'tan', 'den', 'tan', 'ten', 'den', 'dan'][ten], 1: 'den', 2: 'den', 3: 'ten', 4: 'ten', 5: 'ten', 6: 'dan', 7: 'den', 8: 'den', 9: 'dan' }[one];
  return `${n}'${n % 100 === 0 ? 'den' : soft}`;
};
function fcModelLine(hz) {
  const parts = hz.map((h) => `${h.days === 5 ? '1 hafta' : h.days === 20 ? '1 ay' : `${h.days} gün`} ${FC_REL[h.reliability] || FC_REL['zayıf']}${
    h.ic === null || h.ic === undefined ? '' : ` (sıra korelasyonu ${num(h.ic, 2)})`}`);
  const from = hz.find((h) => h.ic_years)?.ic_years;
  return parts.length ? `Modelin tüm hisselerdeki başarısı${from ? ` (${yearFrom(from)} beri, eğitimde görülmemiş veride)` : ''}: ${parts.join(' · ')}.
    Bu hisseye özel bir güven ölçüsü değil: sıralamanın genelde tutup tutmadığını gösterir.` : '';
}
function renderForecastV3(box, f, when, lastPrice) {
  const age = when.age;
  const hz = f.horizons || [];
  const drv = f.drivers || {};
  // the drivers are the 1-month model's linear part: shown only while that horizon has a rank to explain
  const h20 = hz.find((h) => h.days === 20);
  const chip = (d, up) => `<span class="pill ${up ? 'pos' : 'neg'}" title="Hisse bu özellikte tüm hisselerin %${num(d.pct * 100, 0)}'inden yüksek">${esc(d.label)} · ${num(d.pct * 100, 0)}. yüzdelik</span>`;
  box.innerHTML = `
    ${age ? fcOldNote(when) : ''}<div class="fc-bars">${hz.map((h) => {
      const past = age >= h.days;
      const top = Math.max(1, Math.round((1 - h.rank_pct) * 100));
      if (!h.show) {
        return `<div class="fc${past ? ' past' : ''}"><div class="h">${hzName(h.days, age)} <span class="muted">· ${h.days} işlem günü</span></div>
          <div class="p flat">• Sinyal yok</div><div class="note" style="margin-top:8px">Son yıllarda bu ufukta modelin sıralaması tutarlı çalışmadı; sayı göstermiyoruz.</div></div>`;
      }
      const b = h.bucket || {}, flat = fcNoEdge(h);
      return `<div class="fc${past ? ' past' : ''}"><div class="h">${hzName(h.days, age)} <span class="muted">· ${past ? 'süresi doldu' : `${h.days} işlem günü`}</span></div>
        <div class="p ${h.rank_pct >= 0.75 ? 'up' : h.rank_pct <= 0.25 ? 'down' : 'flat'}">${esc(rankWords(h.rank_pct))}
          <span class="num" style="font-size:15px;font-weight:500"> · ${h.rank_pct >= 0.5 ? `ilk %${top}` : `son %${Math.max(1, Math.round(h.rank_pct * 100))}`}</span></div>
        <div class="range-bar" title="${num(h.n_ranked, 0)} hisse arasında ${num(h.rank_pct * 100, 0)}. yüzdelik"><i style="left:${h.rank_pct * 100}%"></i></div>
        <div class="legend-row" style="justify-content:space-between;font-size:11px"><span>zayıf</span><span>güçlü</span></div>
        <div class="note" style="margin-top:10px">Geçmişte bu dilimdeki (${h.decile}/10) hisselerin <b class="num ${flat ? '' : b.beat >= h.base_beat ? 'up' : 'down'}">%${num((b.beat ?? 0) * 100, 0)}</b>'i
          ${h.days === 5 ? '1 haftada' : '1 ayda'} BIST 100'ü geçti <span class="muted">(tüm hisselerde %${num(h.base_beat * 100, 0)})</span>;
          günün ortalamasına göre ortalama <b class="num ${flat ? '' : b.excess >= 0 ? 'up' : 'down'}">${signPct(b.excess)}</b>.
          ${flat ? '<span class="muted">Bu dilimde ortalamadan belirgin bir ayrışma yok.</span>' : ''}</div></div>`;
    }).join('')}</div>
    ${hz.length ? `<p class="note" style="margin:12px 0 0">${fcModelLine(hz)}</p>` : ''}
    ${h20?.show && (drv.up?.length || drv.down?.length) ? `<div class="note" style="margin:14px 0 6px">1 aylık sıralamayı en çok etkileyenler <span class="muted">(1 aylık model, doğrusal kısım)</span></div>
      <div style="display:flex;flex-wrap:wrap;gap:6px">${(drv.up || []).map((d) => chip(d, true)).join('')}${(drv.down || []).map((d) => chip(d, false)).join('')}</div>` : ''}
    ${f.explanation ? `<p class="callout" style="margin:14px 0 0">${esc(f.explanation)}</p>` : ''}
    <p class="note" style="margin:10px 0 0">Bu bir yön tahmini değil: piyasanın genel yönünü hiçbir model güvenilir biçimde bilemiyor. Model hisseleri birbirine göre sıralar;
      en üst dilim geçmişte ortalamada diğerlerinden iyi, en alt dilim kötü gitti, ama tek tek hisseler için çok yanılır.</p>
    ${f.ranges?.horizons?.length ? `<div class="fc-range" style="margin-top:20px">
      <div class="card-head" style="margin-bottom:10px"><h3 style="margin:0;font-size:14px">Olası fiyat aralığı</h3>
        <span class="hint">Oynaklık tahmini · yön iddiası yok</span></div>
      ${rangeBlock(f.ranges.horizons, f.ranges.close, '₺', f.ranges.close >= 1000 ? 0 : 2, 'fc-range-draw', when, lastPrice)}
      <p class="note" style="margin:10px 0 0">Beklenen yıllık oynaklık <b class="num" style="color:var(--text)">${pct(f.ranges.vol_forecast_ann, 0, false)}</b>${f.ranges.vol_pctile_5y !== undefined
        ? ` · hissenin son 5 yılına göre ${num(f.ranges.vol_pctile_5y * 100, 0)}. yüzdelik` : ''}. ${esc(f.ranges.note || '')}</p></div>` : ''}
    <p class="note" style="margin:12px 0 0">${esc(f.disclaimer || '')} · ${fdate(f.as_of)} kapanışına göre</p>`;
  const rd = box.querySelector('#fc-range-draw');
  if (rd) rd.onclick = () => drawRange(f.ranges.horizons.find((h) => h.days === 20) || f.ranges.horizons.at(-1), 'TRY');
}
function renderForecast(box, f, lastDay = null, lastPrice = null) {
  if (f.version === 'v3') {
    const w = fcAge(f.as_of, lastDay);
    if (w.old) { box.innerHTML = fcGone(w); return; }
    renderForecastV3(box, f, w, lastPrice);
    return;
  }
  const hz = (f.horizons || []);
  const when = fcAge(f.as_of, lastDay), age = when.age;
  if (when.old) { box.innerHTML = fcGone(when); return; }
  const v2 = f.version === 'v2';
  box.innerHTML = `
    ${age ? fcOldNote(when) : ''}<div class="fc-bars">${hz.map((h) => {
      const p = h.p_up, strong = Math.abs(p - 0.5) >= 0.05;
      const [tt, tc] = trustText(Math.max(h.model_auc || 0, h.beat_auc || 0) || h.model_auc);
      return `<div class="fc${age >= h.days ? ' past' : ''}"><div class="h">${hzName(h.days, age)} <span class="muted">· ${age >= h.days ? 'süresi doldu' : `${h.days} işlem günü`}</span></div>
        <div class="p ${strong ? (p > 0.5 ? 'up' : 'down') : 'flat'}">${strong ? (p > 0.5 ? '▲ Yükseliş' : '▼ Düşüş') : '• Belirsiz'}
          <span class="num" style="font-size:15px;font-weight:500"> %${num(p * 100, 0)} yükseliş ihtimali</span></div>
        <div class="prob"><span style="width:${p * 100}%"></span></div>
        ${v2 ? `<div class="note" style="margin-top:10px">Endeksi geçme ihtimali <b class="num ${h.p_beat >= 0.5 ? 'up' : 'down'}">%${num(h.p_beat * 100, 0)}</b></div>
          <div class="note" style="margin-top:6px">${age ? `${fcDay(when.asOf)} günü` : 'Bugün'} tüm hisseler arasında: <b style="color:var(--text)">${rankWords(h.rank_pct)}</b></div>
          <div class="range-bar" title="Sıra: %${num(h.rank_pct * 100, 0)}"><i style="left:${h.rank_pct * 100}%"></i></div>
          <div class="legend-row" style="justify-content:space-between;font-size:11px"><span>zayıf</span><span>güçlü</span></div>`
        : `<div class="note" style="margin-top:8px">${esc(h.basis || '')}</div>`}
        <div style="margin-top:8px"><span class="pill ${tc}" title="Son 1 yılda, eğitimde görmediği verilerde ölçüldü. AUC ${num(h.model_auc, 3)} / endeks ${num(h.beat_auc, 3)} (0,5 = yazı-tura)">${tt}</span></div></div>`;
    }).join('')}</div>
    ${v2 && hz[1] ? `<p class="note" style="margin:14px 0 0">Geçmiş isabet (son 1 yıl, eğitimde görülmemiş veri): model 1 haftalık görünümde
      <b style="color:var(--text)">en üst %10'a</b> koyduğu hisselerin <b class="up">%${num(hz[1].top_decile_hit * 100, 0)}</b>'i endeksi geçti,
      <b style="color:var(--text)">en alt %10'dakilerin</b> ise yalnızca <b class="down">%${num(hz[1].bottom_decile_hit * 100, 0)}</b>'i.</p>` : ''}
    ${f.explanation ? `<p class="callout" style="margin:14px 0 0">${esc(f.explanation)}</p>` : ''}
    ${f.analogs?.length ? `<details class="analogs" style="margin-top:16px"><summary>Geçmişte buna benzeyen anlar <span class="muted small">· yalnızca bağlam</span></summary>
      <div class="grid g-hero" style="margin-top:12px;align-items:start">
      <div><div class="note" style="margin-bottom:8px">En benzer ${f.analogs.length} durumdan sonraki 20 gün (gri) ve medyanı (amber)</div>
        <div style="height:210px"><canvas id="fc-chart"></canvas></div></div>
      <div><div class="note" style="margin-bottom:8px">En benzer anlar · 5 ve 20 gün sonra</div><div class="rows">${f.analogs.slice(0, 6).map((a) => {
        const r5 = a.path[5], r20 = a.path[a.path.length - 1];
        return `<div class="row" style="cursor:default;padding:7px 2px"><span style="flex:1">${fdate(a.date)}</span>
          <span class="num small ${dirCls(r5)}">${pct(r5, 1)}</span>
          <span class="num small ${dirCls(r20)}" style="width:62px;text-align:right">${pct(r20, 1)}</span></div>`;
      }).join('')}</div></div></div>
      <p class="note" style="margin:10px 0 0">${esc(f.analogs_note || '')}</p></details>` : ''}
    ${f.ranges?.horizons?.length ? `<div class="fc-range" style="margin-top:20px">
      <div class="card-head" style="margin-bottom:10px"><h3 style="margin:0;font-size:14px">Olası fiyat aralığı</h3>
        <span class="hint">Oynaklık tahmini · yön iddiası yok</span></div>
      ${rangeBlock(f.ranges.horizons, f.ranges.close, '₺', f.ranges.close >= 1000 ? 0 : 2, 'fc-range-draw', when, lastPrice)}
      <p class="note" style="margin:10px 0 0">Beklenen yıllık oynaklık <b class="num" style="color:var(--text)">${pct(f.ranges.vol_forecast_ann, 0, false)}</b>${f.ranges.vol_pctile_5y !== undefined
        ? ` · hissenin son 5 yılına göre ${num(f.ranges.vol_pctile_5y * 100, 0)}. yüzdelik` : ''}. ${esc(f.ranges.note || '')}</p></div>` : ''}
    <p class="note" style="margin:12px 0 0">${esc(f.disclaimer || 'Olasılıksal bir tahmindir; yatırım tavsiyesi değildir.')} · ${fdate(f.as_of)} kapanışına göre</p>`;
  const rd = box.querySelector('#fc-range-draw');
  if (rd) rd.onclick = () => drawRange(f.ranges.horizons.find((h) => h.days === 20) || f.ranges.horizons.at(-1), 'TRY');
  const det = box.querySelector('details.analogs');
  if (det && f.analogs?.length) det.addEventListener('toggle', () => { if (det.open && !charts['fc-chart']) drawAnalogs(f); });
}
function drawAnalogs(f) {
  const days = f.analogs[0].path.map((_, i) => i);
  chart('fc-chart', {
    type: 'line',
    data: { labels: days.map((d) => (d === 0 ? 'Bugün' : `+${d}`)), datasets: [
      ...f.analogs.map((a) => ({ data: a.path.map((x) => x * 100), borderColor: 'rgba(163,162,157,.16)', borderWidth: 1, pointRadius: 0, tension: .25 })),
      { data: f.analog_median.map((x) => x * 100), borderColor: css('--accent'), borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 4, tension: .25 }] },
    options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
      animation: { duration: 1100, easing: 'easeOutQuart' },
      plugins: { legend: { display: false },
        tooltip: { ...tooltip, filter: (i) => i.datasetIndex === f.analogs.length,
          callbacks: { title: (c) => (c[0].label === 'Bugün' ? 'Bugün' : `${c[0].label} işlem günü`), label: (c) => `Medyan ${pct(c.parsed.y / 100, 1)}` } } },
      scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 6 } },
        y: { position: 'right', ticks: { callback: tickPct }, grid: { color: (c) => (c.tick.value === 0 ? 'rgba(255,255,255,.18)' : 'rgba(255,255,255,.04)') } } } },
  });
}

// ------------------------------------------------------------------ X: what is talked about
// The host looks at X twice a day (12:45 and in the evening): one Grok search ranks the Borsa İstanbul
// stocks talked about most (GET /api/social-trending), and the first few get a detailed read
// (GET /api/social/{symbol}). X search gives samples of posts, not counts: the page says "≈" and
// "tarama", never a number of posts as a fact. When X was not asked the list is our own order
// (turnover, moves, scored KAP news) and says so.
const X_MOOD = { bullish: ['Yükseliş beklentisi', 'pos'], bearish: ['Düşüş beklentisi', 'neg'], mixed: ['Karışık', 'acc'], neutral: ['Nötr', ''] };
const X_VOLUME = { high: 'çok konuşuluyor', medium: 'konuşuluyor', low: 'az konuşuluyor' };
const X_SHOWN = 8;                  // rows of the home card before "tümünü göster"
const X_AGAIN_MS = 15 * 60e3;       // an open market page asks for the list again this often (it changes twice a day)
// whole days from one calendar day to another ("2026-12-04", "2026-12-06" -> 2); the days are the server's (Istanbul), not this clock's
const xDays = (day, today) => Math.round((Date.parse(`${String(today).slice(0, 10)}T00:00:00Z`) - Date.parse(`${String(day).slice(0, 10)}T00:00:00Z`)) / 864e5);
const xDay = (s) => { const [, m, d] = String(s).slice(0, 10).split('-').map(Number); return `${d} ${MONTHS[m - 1]}`; };      // "6 Ara"
// the card's corner: where the order comes from and when the look was made
function xListHint(t) {
  if (!t || !t.rows || !t.rows.length) return 'Grok X taraması';
  return `${t.source === 'x' ? 'Grok X taraması' : 'Kendi verimiz'} · ${ftime(t.fetched_at) || xDay(t.as_of)}`;
}
// the sentence over the list when it is not today's look at X; '' when it is
function xListNote(t) {
  if (!t || !t.rows || !t.rows.length) return '';
  const old = xDays(t.as_of, t.today);
  if (t.source !== 'x') {
    return old <= 0 ? 'Bugün X taraması yapılmadı; liste işlem hacmi ve KAP haberlerine göre.'
      : `X taraması yapılmadı; liste ${xDay(t.as_of)} günü hazırlandı, işlem hacmi ve KAP haberlerine göre.`;
  }
  if (old <= 0) return '';
  return old === 1 ? `Bu liste dünkü taramadan (${xDay(t.as_of)}); bugün henüz tarama yapılmadı.`
    : `Bu liste ${old} gün önceki taramadan (${xDay(t.as_of)}); o günden beri yeni tarama yapılmadı.`;
}
// "≈7 gönderi · çok konuşuluyor": what Grok saw of a stock in its samples; '' for a row of our own order
const xSeen = (r) => [r.posts > 0 ? `≈${r.posts} gönderi` : '', X_VOLUME[r.volume] || ''].filter(Boolean).join(' · ');
// the stock page: why this stock was looked at ("Bugün X'te en çok konuşulan 3. hisse"); '' when it is in no list of the last week
function xPicked(tr, today) {
  if (!tr || !(tr.rank > 0)) return '';
  const old = xDays(tr.as_of, today);
  const when = old <= 0 ? 'Bugün' : old === 1 ? 'Dün' : `${xDay(tr.as_of)} günü`;
  return tr.source === 'x' ? `${when} X'te en çok konuşulan ${tr.rank}. hisse`
    : `${when} öne çıkanlar listesinde ${tr.rank}. sırada (işlem hacmi ve KAP haberlerine göre; X taranmadı)`;
}
// when a stock's detailed read was made: "6 Ara 13:53" and, from two days on, how old it is
function xReadWhen(r, today) {
  const old = xDays(r.as_of, today), at = r.created_at && String(r.created_at).slice(0, 10) === String(r.as_of).slice(0, 10) ? ftime(r.created_at) : xDay(r.as_of);
  return `Son okuma: ${at}${old >= 2 ? ` · ${old} gün önce` : ''}`;
}
function drawXList(t, all = false) {
  const box = $('#social'), rows = (t && t.rows) || [];
  $('#social-src').textContent = xListHint(t);
  if (!rows.length) { box.innerHTML = '<div class="empty">Son 7 günde X taraması yapılmadı.</div>'; return; }
  const note = xListNote(t), shown = all ? rows : rows.slice(0, X_SHOWN);
  box.innerHTML = `${note ? `<p class="note x-note">${esc(note)}</p>` : ''}
    <div class="x-list">${shown.map((r) => {
    const mood = X_MOOD[r.mood], seen = xSeen(r);
    return `<a class="x-row" href="#/hisse/${esc(r.symbol)}" title="${esc(cleanTitle(r.title) || r.symbol)}">
      <span class="x-rank num">${r.rank}</span>
      <span class="x-body"><span class="x-top"><span class="sym">${esc(r.symbol)}</span>${mood ? `<span class="pill ${mood[1]}">${mood[0]}</span>` : ''}
        ${seen ? `<span class="x-seen muted small">${esc(seen)}</span>` : ''}</span>
        <span class="x-why">${esc(r.reason || cleanTitle(r.title) || '')}</span></span></a>`;
  }).join('')}</div>
    ${rows.length > shown.length ? `<button class="btn x-more" type="button">Tümünü göster (${rows.length})</button>` : ''}
    <p class="note x-foot">${t.source === 'x' ? 'Sıralama, Grok’un X aramasında gördüğü örnek gönderilere dayanır; kesin sayım değildir. ' : ''}Yatırım tavsiyesi değildir.</p>`;
  const more = box.querySelector('.x-more');
  if (more) more.onclick = () => drawXList(t, true);
}
let socListed = null, socToday = null;      // the stock page: where the stock stands in the last list, and the server's day
function renderSocial(r) {
  const box = $('#soc');
  const today = socToday || new Date().toLocaleDateString('sv-SE'), picked = xPicked(socListed, today);
  const why = picked ? `<p class="x-picked"><span class="pill acc">${esc(picked)}</span>${socListed.fetched_at ? `<span class="muted small">tarama: ${esc(ftime(socListed.fetched_at))}</span>` : ''}</p>` : '';
  if (!r) {
    box.innerHTML = picked
      ? `${why}${socListed.reason ? `<p style="margin:0 0 10px;color:var(--text-2)">${esc(socListed.reason)}</p>` : ''}
         <p class="note" style="margin:0">Bu hisse için ayrıntılı X okuması yapılmadı; “Şimdi ara” ile yapılabilir.</p>`
      : '<div class="empty">Bu hisse için henüz X araması yapılmadı.</div>';
    return;
  }
  const old = xDays(r.as_of, today);                    // days since the stored search
  box.innerHTML = `${why}<div style="display:flex;align-items:baseline;gap:10px;margin-bottom:10px;flex-wrap:wrap">
      <span class="big-label ${r.label === 'positive' ? 'up' : r.label === 'negative' ? 'down' : r.label === 'mixed' ? 'acc' : 'flat'}">${(LABEL[r.label] || ['–'])[0]}</span>
      <span class="muted small">${esc(xReadWhen(r, today))}${r.posts_fetched ? ` · ${r.posts_fetched} gönderi tarandı` : ''}</span></div>
    ${old >= 3 ? `<p class="note" style="margin:0 0 10px">Bu özet ${old} gün önceki aramadan kalma; bugün konuşulanlar için “Şimdi ara”ya bas.</p>` : ''}
    ${meter(r.score)}
    <div class="legend-row" style="margin:12px 0"><span><span class="sw" style="background:var(--up)"></span>Boğa %${num((r.bullish_share || 0) * 100, 0)}</span>
      <span><span class="sw" style="background:var(--down)"></span>Ayı %${num((r.bearish_share || 0) * 100, 0)}</span></div>
    <p style="margin:0 0 12px;color:var(--text-2)">${esc(r.summary)}</p>
    ${(r.themes || []).length ? `<div class="chips" style="margin-bottom:12px">${r.themes.map((t) => `<span class="pill">${esc(t)}</span>`).join('')}</div>` : ''}
    ${(r.notable_posts || []).slice(0, 3).map((p) => `<div class="post">${esc(p.text)} ${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener">↗</a>` : ''}</div>`).join('')}`;
}
async function loadSocial(sym) {
  socListed = null; socToday = null;
  try { const r = await api(`/social/${sym}`); socListed = r.trending || null; socToday = r.today || null; renderSocial(r.history[0]); $('#soc-go').disabled = !r.grok; }
  catch { renderSocial(null); }
}
async function runSocial(sym) {
  const b = $('#soc-go'); b.disabled = true; b.innerHTML = '<span class="spinner"></span> Grok arıyor…';
  try { const r = await api(`/social/${sym}`, { method: 'POST', body: '{}' }); renderSocial({ created_at: null, ...r }); }
  catch (e) { toast(e.message); }
  b.disabled = false; b.innerHTML = '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>Şimdi ara';
}
// A signal of the AI reading says which way it points: "Olumlu: ...", "Olumsuz: ..." or "Nötr: ..." (the list holds all kinds).
function insightSignal(s) {
  const m = /^\s*(Olumlu|Olumsuz|Nötr)\s*:\s*(.*)$/s.exec(String(s));
  return m ? `<span class="${{ Olumlu: 'up', Olumsuz: 'down', Nötr: 'flat' }[m[1]]}">${m[1]}:</span> ${esc(m[2])}` : esc(s);
}
async function runInsight(sym) {
  const b = $('#ins-go'), box = $('#ins'); b.disabled = true;
  box.innerHTML = '<div class="empty"><span class="spinner"></span> Yorum hazırlanıyor…</div>';
  try {
    const r = await api(`/insights/${sym}`, { method: 'POST', body: '{}' });
    const bias = { bullish: ['Olumlu görünüm', 'pos'], bearish: ['Olumsuz görünüm', 'neg'], neutral: ['Nötr', ''], mixed: ['Karışık sinyaller', 'acc'] }[r.bias] || ['', ''];
    box.innerHTML = `<div class="chips" style="margin-bottom:10px"><span class="pill ${bias[1]}">${bias[0]}</span></div>
      <p style="margin:0 0 14px;color:var(--text-2)">${esc(r.summary)}</p>
      <div class="grid g-2"><div><div class="note">Sinyaller</div><ul class="clean">${r.signals.map((s) => `<li>${insightSignal(s)}</li>`).join('')}</ul></div>
      <div><div class="note">Riskler</div><ul class="clean">${r.risks.map((s) => `<li>${esc(s)}</li>`).join('')}</ul></div></div>
      <p class="note" style="margin:10px 0 0">${r.provider === 'rules' ? 'Kural tabanlı özet' : 'Grok'} · yatırım tavsiyesi değildir</p>`;
  } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  b.disabled = false;
}


// ------------------------------------------------------------------ page: pair analysis
const fshort = (x) => { const d = new Date(x); return `${MONTHS[d.getMonth()]} ${String(d.getFullYear()).slice(2)}`; };
async function pagePair(v, a, b) {
  a = (a || 'PGSUS').toUpperCase(); b = (b || 'THYAO').toUpperCase();
  v.innerHTML = `
    <div class="page-head"><div><h1>Çift analizi</h1><div class="sub">İki hisse birlikte nasıl hareket ediyor, biri diğerini takip ediyor mu, bundan para kazanılır mı?</div></div>
      <div class="toolbar" style="margin:0"><span class="pick"><input class="field" id="p-a" value="${esc(a)}" placeholder="Sembol ya da ad" style="width:140px"><div class="search-results" id="p-a-res"></div></span><span class="muted">vs</span>
        <span class="pick"><input class="field" id="p-b" value="${esc(b)}" placeholder="Sembol ya da ad" style="width:140px"><div class="search-results" id="p-b-res"></div></span><button class="btn" id="p-go">Karşılaştır</button>
        <div class="seg" id="p-range">${['1y:1Y', '3y:3Y', '5y:5Y', 'all:Tümü'].map((x) => { const [k, l] = x.split(':'); return `<button data-r="${k}" class="${k === '3y' ? 'on' : ''}">${l}</button>`; }).join('')}</div></div></div>
    <div class="stats reveal" id="p-stats">${'<div class="stat"><div class="skeleton" style="height:38px"></div></div>'.repeat(4)}</div>
    <div class="grid g-hero" style="margin-top:16px">
      <div class="card reveal col"><div class="card-head"><h2>Fiyatlar (başlangıç = 100)</h2><span class="hint" id="p-legend"></span></div><div class="chart-fill" style="min-height:300px"><canvas id="p-price"></canvas></div></div>
      <div class="card reveal col" style="animation-delay:.05s"><div class="card-head"><h2>Fiyat makası</h2><span class="hint">60 günlük z-skoru</span></div>
        <div class="chart-fill" style="min-height:220px"><canvas id="p-z"></canvas></div>
        <p class="note" id="p-z-note" style="margin:10px 0 0"></p></div>
    </div>
    <div id="p-research"></div>`;
  const go = () => { location.hash = `#/cift/${$('#p-a').value.trim().toUpperCase()}/${$('#p-b').value.trim().toUpperCase()}`; };
  $('#p-go').onclick = go;
  // both boxes suggest from the selected market's list (and gold, FX and the index on Borsa İstanbul), by symbol or by name
  const pairList = () => [...(MARKET === 'bist' ? SEARCH_EXTRA.filter((x) => !x.needs || x.needs === 'metals').map((x) => ({ ...x, weight: SEARCH_PINNED })) : []), ...SYMBOLS];
  symbolPicker($('#p-a'), $('#p-a-res'), pairList, () => $('#p-b').focus());
  symbolPicker($('#p-b'), $('#p-b-res'), pairList, go);
  let range = '3y';
  const load = async () => {
    let d;
    try { d = await api(`/pair/${a}/${b}?range=${range}`); } catch (e) { $('#p-stats').innerHTML = `<div class="stat"><div class="empty">${esc(e.message)}</div></div>`; return; }
    const S = d.summary, s = d.series, z = S.last_z;
    $('#p-stats').innerHTML = `
      <div class="stat"><div class="l">Getiri korelasyonu</div><div class="v num">${num(S.corr, 2)}</div><div class="d">${S.corr > 0.7 ? 'Çok güçlü' : S.corr > 0.5 ? 'Güçlü' : S.corr > 0.3 ? 'Orta' : 'Zayıf'} · ${num(S.days, 0)} gün</div></div>
      <div class="stat"><div class="l">Son 60 gün korelasyon</div><div class="v num">${num(S.last_corr, 2)}</div></div>
      <div class="stat"><div class="l">Beta (${esc(a)} / ${esc(b)})</div><div class="v num">${num(S.beta, 2)}</div><div class="d">${esc(b)} %1 oynayınca ${esc(a)} ort. %${num(S.beta, 2)}</div></div>
      <div class="stat"><div class="l">Makas şu an</div><div class="v num ${z > 1 ? 'down' : z < -1 ? 'up' : ''}">${z > 0 ? '+' : ''}${num(z, 2)}σ</div>
        <div class="d">${z > 1 ? `${esc(a)} göreceli pahalı` : z < -1 ? `${esc(a)} göreceli ucuz` : 'Normal aralıkta'}</div></div>`;
    $('#p-legend').innerHTML = `<span class="sw" style="background:var(--accent)"></span>${esc(a)} &nbsp; <span class="sw" style="background:#d4d3ce"></span>${esc(b)}`;
    chart('p-price', { type: 'line', data: { labels: s.dates.map((x) => fdate(x)), datasets: [
        { label: a, data: s.a, borderColor: css('--accent'), borderWidth: 1.8, pointRadius: 0, tension: .15 },
        { label: b, data: s.b, borderColor: '#d4d3ce', borderWidth: 1.4, pointRadius: 0, tension: .15 }] },
      options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false }, onResize: fitDates(7), plugins: { legend: { display: false }, tooltip: { ...tooltip, displayColors: true } },
        scales: { x: { grid: { display: false }, ticks: dateTicks('p-price', 7) }, y: { position: 'right', grid: { color: 'rgba(255,255,255,.04)' } } } } });
    chart('p-z', { type: 'line', data: { labels: s.dates.map(fshort), datasets: [
        { data: s.z, borderColor: '#d4d3ce', borderWidth: 1.2, pointRadius: 0, tension: .1 },
        { data: s.z.map(() => 2), borderColor: 'rgba(194,65,59,.5)', borderDash: [4, 4], borderWidth: 1, pointRadius: 0 },
        { data: s.z.map(() => -2), borderColor: 'rgba(53,173,110,.5)', borderDash: [4, 4], borderWidth: 1, pointRadius: 0 }] },
      options: { maintainAspectRatio: false, onResize: fitDates(4), plugins: { legend: { display: false }, tooltip: { ...tooltip, filter: (i) => i.datasetIndex === 0, callbacks: { label: (c) => `z = ${num(c.parsed.y, 2)}` } } },
        scales: { x: { grid: { display: false }, ticks: dateTicks('p-z', 4) }, y: { position: 'right', grid: { color: (c) => (c.tick.value === 0 ? 'rgba(255,255,255,.18)' : 'rgba(255,255,255,.04)') } } } } });
    $('#p-z-note').textContent = `Makas = log(${a}) − beta × log(${b}). +2σ üstü: ${a} ${b}'ya göre pahalı; −2σ altı: ucuz. Kesikli çizgiler ±2σ.`;
    renderPairResearch(d);
  };
  $$('#p-range button').forEach((x) => x.onclick = () => { $$('#p-range button').forEach((y) => y.classList.toggle('on', y === x)); range = x.dataset.r; load(); });
  load();
}

// The smallest Granger p-value of a time frame (B's past says something of A's next bar). The one stored pair was
// written with the key granger_thyao_to_pgsus_p; granger_b_to_a_p is the general name for any other.
const grangerP = (x) => { const g = x.granger_b_to_a_p || x.granger_thyao_to_pgsus_p || {}; const v = Object.values(g).filter(Number.isFinite); return v.length ? Math.min(...v) : null; };

// The research card's conclusion, read from its own numbers rather than written for one pair (5 % level throughout).
function pairVerdict(an, TF) {
  const SCALE = { '1d': 'günlük', '60m': 'saatlik', '15m': '15 dakikalık' }, name = (k) => SCALE[k] || TF[k].toLowerCase();
  const frames = Object.keys(TF).filter((k) => an[k]);
  const day = an['1d'] || an[frames[0]] || {};
  // the same day's moves: how strongly they go the same way, or the opposite way when the correlation is negative
  const c = day.corr, s = Math.abs(c), strength = s > 0.7 ? 'çok güçlü biçimde' : s > 0.5 ? 'güçlü biçimde' : s > 0.3 ? 'orta düzeyde' : 'zayıf biçimde';
  const together = !Number.isFinite(c) || s < 0.1 ? 'İki hissenin <b>aynı andaki</b> hareketleri arasında belirgin bir bağ yok.'
    : c > 0 ? `İki hissenin <b>aynı andaki</b> hareketleri ${strength} birbirine bağlı.`
    : `İki hisse <b>aynı anda</b> ${strength} ters yönde hareket ediyor.`;
  const lagged = frames.filter((k) => grangerP(an[k]) !== null && grangerP(an[k]) < 0.05).map(name);
  const tested = frames.filter((k) => grangerP(an[k]) !== null).map(name);
  const reverting = frames.filter((k) => Number.isFinite(an[k].coint_p) && an[k].coint_p < 0.05).map(name);
  const lagText = !tested.length ? ''
    : lagged.length ? `<b>Gecikmeli takip</b> ${lagged.join(', ')} ölçekte var (p &lt; 0,05)${lagged.length < tested.length ? `; ${tested.filter((x) => !lagged.includes(x)).join(', ')} ölçekte yok` : ''}.`
    : `<b>Gecikmeli takip</b> hiçbir ölçekte (${tested.join(', ')}) görülmüyor.`;
  const revText = reverting.length
    ? `Makas ${reverting.join(', ')} ölçekte ortalamasına dönme eğiliminde; yine de bu geçmişe dair bir bulgu, garanti değil.`
    : 'Makas uzun vadede ortalamasına dönmüyor, yani "açılan makas kapanır" varsayımı bu çift için güvenilir değil.';
  return `${together} ${lagText} ${revText}`;
}

function renderPairResearch(d) {
  const box = $('#p-research');
  const R = d.research;
  if (!R) { box.innerHTML = `<div class="card" style="margin-top:16px"><div class="empty">Bu çift için ayrıntılı araştırma (gecikme analizi, strateji testleri) henüz çalıştırılmadı.</div></div>`; return; }
  const [A, B] = R.pair, an = R.analysis, bt = R.backtest, dly = bt.daily;
  const TF = { '1d': 'Günlük', '60m': 'Saatlik', '15m': '15 dakika' };
  const tfRows = Object.entries(TF).filter(([k]) => an[k]).map(([k, l]) => {
    const x = an[k], lead = x.lead_lag['1'] ?? x.lead_lag[1], gp = grangerP(x);
    return `<tr><td>${l}</td><td class="num">${num(x.corr, 2)}</td><td class="num">${num(lead, 3)}</td>
      <td>${gp === null ? '<span class="muted">–</span>' : gp < 0.05 ? `<span class="pill acc">var (p=${num(gp, 3)})</span>` : `<span class="pill">yok (p=${num(gp, 2)})</span>`}</td>
      <td>${x.coint_p < 0.05 ? '<span class="pill pos">var</span>' : `<span class="pill">yok (p=${num(x.coint_p, 2)})</span>`}</td></tr>`;
  }).join('');
  const costs = ['0bps', '5bps', '10bps', '15bps'];
  const cu = bt['catch_up_5m'];
  box.innerHTML = `
    <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>${esc(B)} → ${esc(A)}: takip ediyor mu?</h2><span class="hint">Araştırma · ${fdate(R.generated_at, true)}</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Zaman dilimi</th><th>Aynı anda korelasyon</th><th>1 bar sonra (${esc(B)}→${esc(A)})</th><th>${esc(B)}, ${esc(A)} için öngörü veriyor mu?</th><th>Makas ortalamaya dönüyor mu?</th></tr></thead><tbody>${tfRows}</tbody></table></div>
      <p class="callout" style="margin:14px 0 0">${pairVerdict(an, TF)}</p></div>

    <div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Günlük stratejiler · gerçek test (${esc(dly.out_of_sample[0].slice(0, 4))}–${esc(dly.out_of_sample[1].slice(0, 4))})</h2>
      <div class="seg" id="bt-cost">${costs.map((c, i) => `<button data-c="${c}" class="${i === 2 ? 'on' : ''}">${c.replace('bps', '')} bp</button>`).join('')}</div></div>
      <div class="grid g-hero" style="align-items:start"><div style="height:280px"><canvas id="bt-eq"></canvas></div><div id="bt-table"></div></div>
      <p class="note" style="margin:10px 0 0">Parametreler yalnızca ${esc(dly.in_sample[0].slice(0, 4))}–${esc(dly.in_sample[1].slice(0, 4))} verisiyle seçildi; grafik ve tablo hiç görülmemiş sonraki dönemi gösteriyor. Maliyet: işlem başına, her taraf için (bp = binde 0,1).</p></div>

    ${cu ? `<div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>"${esc(A)} yetişir" stratejisi · 5 dakikalık</h2><span class="hint">Test: ${fdate(cu.out_of_sample[0])} – ${fdate(cu.out_of_sample[1])}</span></div>
      <p style="margin:0 0 12px;color:var(--text-2)">Kural: 5 dakikalık bir barda ${esc(B)}, ${esc(A)}'dan (beta düzeltmeli) <b>%${num(cu.best_in_sample.thr * 100, 1)}</b>'ten fazla öne geçerse ${esc(A)} alınır,
        <b>${cu.best_in_sample.hold * 5} dakika</b> sonra satılır. Gece pozisyon taşınmaz.</p>
      <div class="grid g-hero" style="align-items:start"><div style="height:220px"><canvas id="cu-eq"></canvas></div>
      <div class="rows">${cu.oos.long.by_cost.map((x) => `<div class="row" style="cursor:default"><span style="flex:1">${x.strategy.replace('long @ ', 'Maliyet ').replace('bps/side', ' bp')}<div class="muted small">${x.trades} işlem · kazanma %${num(x.win_rate * 100, 0)}</div></span>
        <span class="num ${dirCls(x.avg_trade)}">${pct(x.avg_trade, 3)}/işlem</span><b class="num ${dirCls(x.total_return)}" style="width:70px;text-align:right">${pct(x.total_return, 1)}</b></div>`).join('')}</div></div>
      <p class="callout" style="margin:14px 0 0">Brüt kazanç işlem başına ~%${num(cu.oos.long.gross_avg_trade * 100, 2)} (rastgele girişte %${num(cu.oos.long.random_entry_avg * 100, 2)}). Taraf başına ~${num(cu.oos.long.gross_avg_trade / 2 * 1e4, 0)} bp maliyete kadar kârlı;
        normal komisyonla zarar ediyor. Test sadece birkaç haftalık veriye dayanıyor (Yahoo 5 dk veriyi 60 gün tutuyor); sistem bundan sonra 5 dakikalık veriyi her gün biriktiriyor.</p></div>` : ''}`;
  const drawBt = (cost) => {
    const rows = [['Çift işlemi (al/sat)', dly.pairs_oos_by_cost[cost]], ['Ucuz olana geç', dly.switch_oos_by_cost[cost]],
      [`${B} tut`, dly.buy_hold_oos[B]], [`${A} tut`, dly.buy_hold_oos[A]]];
    $('#bt-table').innerHTML = `<table class="tbl"><thead><tr><th>Strateji</th><th>Yıllık</th><th>En büyük düşüş</th><th>Sharpe</th></tr></thead><tbody>
      ${rows.map(([n, x]) => `<tr><td>${esc(n)}</td><td class="num ${dirCls(x.annualised)}">${pct(x.annualised, 1)}</td><td class="num down">${pct(x.max_drawdown, 0)}</td><td class="num">${num(x.sharpe, 2)}</td></tr>`).join('')}</tbody></table>
      <p class="note" style="margin:10px 0 0">Ucuz olana geçiş stratejisi, sadece ${esc(B)} tutmaktan daha az kazandırdı ve daha riskliydi.</p>`;
  };
  drawBt('10bps');
  $$('#bt-cost button').forEach((x) => x.onclick = () => { $$('#bt-cost button').forEach((y) => y.classList.toggle('on', y === x)); drawBt(x.dataset.c); });
  const E = dly.equity_oos;
  const lines = [['pairs', 'Çift işlemi', css('--accent'), 2.2], ['switch', 'Ucuz olana geç', '#d4d3ce', 1.6], [B, `${B} tut`, '#8a8984', 1.2], [A, `${A} tut`, '#5a5955', 1.2]];
  chart('bt-eq', { type: 'line', data: { labels: E.dates.map((x) => fdate(x)), datasets: lines.map(([k, l, c, w]) => ({ label: l, data: E[k], borderColor: c, borderWidth: w, pointRadius: 0, tension: .15 })) },
    options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false }, onResize: fitDates(6),
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, boxHeight: 2, color: '#a3a29d' } }, tooltip: { ...tooltip, displayColors: true, callbacks: { label: (c) => `${c.dataset.label}: ${num(c.parsed.y, 2)}x` } } },
      scales: { x: { grid: { display: false }, ticks: dateTicks('bt-eq', 6) }, y: { type: 'logarithmic', position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, afterBuildTicks: thinLogTicks, ticks: { callback: (v) => `${num(v, 1)}x` } } } } });
  if (cu?.oos_trades_long?.length) {
    let eq = 1; const pts = cu.oos_trades_long.map((t) => (eq *= 1 + t.r - 0.002));
    let eg = 1; const gross = cu.oos_trades_long.map((t) => (eg *= 1 + t.r));
    chart('cu-eq', { type: 'line', data: { labels: cu.oos_trades_long.map((t, i) => i + 1), datasets: [
        { label: 'Maliyetsiz', data: gross.map((x) => (x - 1) * 100), borderColor: '#d4d3ce', borderWidth: 1.4, pointRadius: 0, stepped: true },
        { label: '10 bp/taraf', data: pts.map((x) => (x - 1) * 100), borderColor: css('--accent'), borderWidth: 2, pointRadius: 0, stepped: true }] },
      options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, boxHeight: 2, color: '#a3a29d' } }, tooltip: { ...tooltip, callbacks: { title: (c) => `${c[0].label}. işlem`, label: (c) => `${c.dataset.label}: ${pct(c.parsed.y / 100, 1)}` } } },
        scales: { x: { grid: { display: false }, title: { display: true, text: 'işlem sırası', color: '#6e6d68' } }, y: { position: 'right', ticks: { callback: tickPct }, grid: { color: (c) => (c.tick.value === 0 ? 'rgba(255,255,255,.18)' : 'rgba(255,255,255,.04)') } } } } });
  }
}

// ------------------------------------------------------------------ page: KAP feed

async function pageNews(v, tab) {
  v.innerHTML = `<div class="page-head"><div><h1>KAP bildirimleri</h1><div class="sub">Bildirimler, Grok duygu analizi ve fiyata etkisi</div><div class="sub kap-live-line" id="n-live"></div></div>
      <div class="seg" id="n-tab"><button data-t="akis" class="${tab !== 'etki' ? 'on' : ''}">Akış</button><button data-t="etki" class="${tab === 'etki' ? 'on' : ''}">Etki analizi</button></div></div>
    <div id="n-body"></div>`;
  $$('#n-tab button').forEach((b) => b.onclick = () => { location.hash = `#/bildirimler/${b.dataset.t}`; });
  const body = $('#n-body');
  // when the newest disclosure is from, and when the page last asked: said on both tabs, and kept current between two looks
  const page = Live.page;
  let feed = null;
  const says = (f) => { feed = f || feed; const el = $('#n-live'); if (el && feed) el.textContent = KapLive.line(feed); };
  const tick = setInterval(() => { if (page !== Live.page) clearInterval(tick); else says(); }, 30e3);
  if (tab === 'etki') { KapLive.follow({ limit: 1, onLook: says }); return pageImpact(body); }
  return pageNewsFeed(body, says);
}

async function pageImpact(v) {
  v.innerHTML = `<div class="toolbar"><input class="field" id="i-sym" placeholder="Hisse filtresi (boş = tüm borsa)" style="width:230px"><button class="btn" id="i-go">Uygula</button><span class="muted small" id="i-span"></span></div>
    <div class="stats" id="i-labels">${'<div class="stat"><div class="skeleton" style="height:48px"></div></div>'.repeat(3)}</div>
    <div class="grid g-hero" style="margin-top:16px">
      <div class="card"><div class="card-head"><h2>Bildirim türüne göre 3 günlük tepki</h2><span class="hint">Endekse göre ortalama, olumlu vs olumsuz</span></div><div id="i-chart-wrap" style="height:460px"><canvas id="i-chart"></canvas></div></div>
      <div class="card col"><div class="card-head"><h2>Yıllara göre</h2><span class="hint">3 günlük ortalama tepki</span></div><div class="chart-fill" style="min-height:220px"><canvas id="i-year"></canvas></div>
        <p class="note" style="margin:12px 0 0">Her nokta o yıl Grok'un olumlu (yeşil) ya da olumsuz (kırmızı) bulduğu bildirimlerden sonraki 3 işlem gününde hissenin BIST 100'e göre ortalama getirisi.</p></div>
    </div>
    <div class="card" style="margin-top:16px"><div class="card-head"><h2>Konuya göre: tepki ve sonrası</h2><span class="hint">Tüm borsa · haftalık güncellenir</span></div><div id="i-topics">${skel(200)}</div></div>
    <div class="card" style="margin-top:16px"><div class="card-head"><h2>Ayrıntılı tablo</h2><span class="hint">En az 15 olay</span></div><div id="i-table"></div></div>`;
  const load = async () => {
    const sym = $('#i-sym').value.trim().toUpperCase();
    const d = await api(`/news-impact${sym ? `?symbol=${sym}` : ''}`);
    $('#i-span').textContent = `${num(d.span.n, 0)} olay · ${num(d.span.symbols, 0)} hisse · ${fdate(d.span.f)} – ${fdate(d.span.t)}`;
    const L = Object.fromEntries(d.by_label.map((r) => [r.label, r]));
    $('#i-labels').innerHTML = ['positive', 'negative', 'neutral'].map((l) => {
      const r = L[l]; if (!r) return '';
      return `<div class="stat"><div class="l">${LABEL[l][0]} bildirim sonrası <span class="muted">· ${num(r.n, 0)}</span></div>
        <div class="v num ${dirCls(r.car_3d)}">${arrow(r.car_3d)} ${pct(Number(r.car_3d), 2)} <span class="small muted" style="font-weight:400">3 gün</span></div>
        <div class="d num">1g ${pct(Number(r.car_1d), 2)} · 5g ${pct(Number(r.car_5d), 2)} · endeksi geçen %${num(r.pos_share * 100, 0)}</div></div>`;
    }).join('');
    const types = {};
    d.by_type.forEach((r) => { (types[r.event_type] ||= {})[r.label] = r; });
    const names = Object.keys(types).filter((t) => types[t].positive || types[t].negative)
      .sort((a, b) => ((types[b].positive?.n || 0) + (types[b].negative?.n || 0)) - ((types[a].positive?.n || 0) + (types[a].negative?.n || 0))).slice(0, 13);
    $('#i-chart-wrap').style.height = `${Math.max(220, names.length * 34 + 60)}px`;
    chart('i-chart', { type: 'bar', data: { labels: names.map((t) => EVENT[t] || t), datasets: [
        { label: 'Olumlu', data: names.map((t) => (types[t].positive ? Number(types[t].positive.car_3d) * 100 : null)), backgroundColor: css('--up'), borderRadius: 4, barThickness: 10 },
        { label: 'Olumsuz', data: names.map((t) => (types[t].negative ? Number(types[t].negative.car_3d) * 100 : null)), backgroundColor: css('--down'), borderRadius: 4, barThickness: 10 }] },
      options: { indexAxis: 'y', maintainAspectRatio: false,
        plugins: { legend: { position: 'bottom', labels: { boxWidth: 8, boxHeight: 8, color: '#a3a29d' } },
          tooltip: { ...tooltip, displayColors: true, callbacks: { label: (c) => { const r = types[names[c.dataIndex]][c.datasetIndex ? 'negative' : 'positive']; return `${c.dataset.label}: ${pct(c.parsed.x / 100, 2)} · ${num(r?.n, 0)} olay`; } } } },
        scales: { x: { grid: { color: (c) => (c.tick.value === 0 ? 'rgba(255,255,255,.25)' : 'rgba(255,255,255,.04)') }, ticks: { callback: tickPct } },
          y: { grid: { display: false }, ticks: { color: '#a3a29d' } } } } });
    const years = [...new Set(d.by_year.map((r) => r.y))];
    const Y = (l) => years.map((y) => { const r = d.by_year.find((x) => x.y === y && x.label === l); return r && r.n >= 20 ? Number(r.car_3d) * 100 : null; });
    chart('i-year', { type: 'line', data: { labels: years, datasets: [
        { label: 'Olumlu', data: Y('positive'), borderColor: css('--up'), backgroundColor: css('--up'), borderWidth: 2, pointRadius: 3, tension: .25 },
        { label: 'Olumsuz', data: Y('negative'), borderColor: css('--down'), backgroundColor: css('--down'), borderWidth: 2, pointRadius: 3, tension: .25 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 8, boxHeight: 8, color: '#a3a29d' } }, tooltip: { ...tooltip, displayColors: true, callbacks: { label: (c) => `${c.dataset.label}: ${pct(c.parsed.y / 100, 2)}` } } },
        scales: { x: { grid: { display: false } }, y: { position: 'right', ticks: { callback: tickPct }, grid: { color: (c) => (c.tick.value === 0 ? 'rgba(255,255,255,.25)' : 'rgba(255,255,255,.04)') } } } } });
    const cell = (r) => (r ? `<td class="num ${dirCls(r.car_3d)}">${pct(Number(r.car_3d), 2)}</td><td class="num muted">${num(r.n, 0)}</td>` : '<td class="muted">–</td><td></td>');
    $('#i-table').innerHTML = `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Bildirim türü</th><th>Olumlu → 3g</th><th>n</th><th>Olumsuz → 3g</th><th>n</th><th>Nötr → 3g</th><th>n</th></tr></thead><tbody>
      ${Object.keys(types).sort((a, b) => (EVENT[a] || a).localeCompare(EVENT[b] || b, 'tr')).map((t) => `<tr><td class="wrap sm">${esc(EVENT[t] || t)}</td>${cell(types[t].positive)}${cell(types[t].negative)}${cell(types[t].neutral)}</tr>`).join('')}</tbody></table></div>
      <p class="note" style="margin:10px 0 0">Tepki: bildirimin piyasaya yansıdığı ilk günden önceki kapanıştan itibaren, hissenin BIST 100'e göre getirisi. Ortalama değerler aykırı olaylardan etkilenebilir.</p>`;
  };
  $('#i-go').onclick = load;
  $('#i-sym').onkeydown = (e) => { if (e.key === 'Enter') load(); };
  load();
  loadTopics();
}
const VERDICT_CLS = { 'sonrasında da sürüyor': 'pos', 'sonrasında geri veriyor': 'neg', 'sonrasında düşüş sürüyor': 'neg', 'aynı gün fiyatlanıyor': 'acc' };
async function loadTopics() {
  const box = $('#i-topics');
  let d;
  try { d = await api('/kap-topics'); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (!d.available || !d.rows?.length) { box.innerHTML = `<div class="empty">Konu çalışması henüz üretilmedi${isOwner() ? ' (haftalık pipeline görevi: kap_topics)' : ''}.</div>`; return; }
  const rows = d.rows.filter((r) => r.label === null).sort((a, b) => Math.abs(b.t_drift20) + Math.abs(b.t_reaction) / 2 - Math.abs(a.t_drift20) - Math.abs(a.t_reaction) / 2);
  const t = (v) => `<span class="muted small">t ${num(v, 1)}</span>`;
  box.innerHTML = `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Konu</th><th>n</th><th>Olay günü</th><th>Sonraki 5 gün</th><th>Sonraki 20 gün</th><th>Tutarlılık</th><th>Okuma</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td class="wrap sm">${esc(r.topic)}</td><td class="num muted">${num(r.n, 0)}</td>
      <td class="num ${dirCls(r.reaction)}">${pct(r.reaction, 2)} ${t(r.t_reaction)}</td><td class="num ${dirCls(r.drift5)}">${pct(r.drift5, 2)}</td>
      <td class="num ${dirCls(r.drift20)}">${pct(r.drift20, 2)} ${t(r.t_drift20)}</td>
      <td class="num muted" title="20 günlük etkinin ortalamayla aynı yönde olduğu yıl sayısı">${r.years_same_sign_20}/${r.years} yıl</td>
      <td><span class="pill ${VERDICT_CLS[r.verdict] || ''}">${esc(r.verdict)}</span></td></tr>`).join('')}</tbody></table></div>
    <p class="note" style="margin:10px 0 0">${esc(d.method || '')} Dönem ${d.period ? `${fdate(d.period[0])} – ${fdate(d.period[1])}` : '–'}.
      "Sonrasında" sütunları, haberi yayımlandıktan sonra gören birinin hâlâ yakalayabileceği farkı gösterir; |t| 2,5'in altı rastlantıdan ayırt edilemez.
      İşlem maliyeti dahil değildir; yatırım tavsiyesi değildir.</p>`;
}

async function pageNewsFeed(v, says = () => {}) {
  v.innerHTML = `<div class="toolbar"><div class="seg" id="n-label"><button data-l="" class="on">Tümü</button><button data-l="positive">Olumlu</button>
      <button data-l="negative">Olumsuz</button><button data-l="neutral">Nötr</button></div>
      <input class="field" id="n-sym" placeholder="Sembol" style="width:110px"><input class="field" id="n-q" placeholder="Metinde ara" style="flex:1;min-width:160px">
      <span class="muted small" id="n-total"></span></div>
    <div class="card"><div id="n-list" class="news-cols">${skel(400)}</div><div style="text-align:center;margin-top:12px"><button class="btn" id="n-more">Daha fazla</button></div></div>`;
  // A text search reads every notice of the last two years on the server (no index serves it): it starts at
  // SEARCH_MIN letters, 600 ms after typing stops, and a newer one takes back the one still running. It comes
  // without a total ("25+ sonuç"): counting would read them all a second time.
  const SEARCH_MIN = 3;
  // `hint`: a search too short to send. It stays in the header (the live feed's minute count would otherwise write
  // the old list's number over it), and the old list is dimmed: it is not what the box asks for.
  let offset = 0, label = '', live = null, total = 0, asked = 0, more = false, capped = false, searching = null, ctrl = null, hint = '';
  const page = Live.page;
  const count = (f) => {
    const n = f ? KapLive.arrived(f) : '';
    // past the server's page cap there are more, but no page goes to them: "İlk 2.025 sonuç" says so without a button
    const head = !searching ? `${num(total, 0)} bildirim`
      : `${capped ? 'İlk ' : ''}${num(offset, 0)}${more ? '+' : ''} sonuç · ${searching}`;
    if ($('#n-total')) $('#n-total').textContent = hint || `${head}${n ? ` · ${n}` : ''}`;
  };
  const load = async (reset) => {
    const want = { label, symbol: $('#n-sym').value.trim().toUpperCase(), q: $('#n-q').value.trim() };
    hint = want.q && [...want.q].length < SEARCH_MIN ? `Aramak için en az ${SEARCH_MIN} harf yaz` : '';
    $('#n-list').style.opacity = hint ? '.4' : '';
    if (hint) {                                           // nothing is asked; a search still running is not wanted either
      ctrl?.abort(); asked++; $('#n-more').style.display = 'none'; count(); return;
    }
    if (reset) { offset = 0; $('#n-list').innerHTML = skel(400); }
    const p = new URLSearchParams({ limit: 25, offset }), turn = ++asked;
    if (want.label) p.set('label', want.label);
    if (want.symbol) p.set('symbol', want.symbol);
    if (want.q) p.set('q', want.q);
    ctrl?.abort(); ctrl = new AbortController();
    try {
      const r = await api(`/disclosures?${p}`, { signal: ctrl.signal });
      if (page !== Live.page || turn !== asked) return;       // the user left, or asked for another list meanwhile
      const items = reset || !live ? r.items : r.items.filter((d) => !live.has(d.disclosure_id));      // a row that arrived meanwhile is listed once
      const html = items.map((d) => newsItem(d)).join('');
      if (reset) $('#n-list').innerHTML = html || '<div class="empty">Sonuç yok</div>'; else $('#n-list').insertAdjacentHTML('beforeend', html);
      offset = (r.offset ?? offset) + r.items.length;           // where the server really read from: it clamps a deep search
      total = r.total ?? 0;
      more = r.more ?? offset < total;
      capped = !!r.capped;
      searching = want.q ? (r.searched_from ? `${fdate(r.searched_from)} sonrası` : 'tüm dönem') : null;
      $('#n-more').style.display = more ? '' : 'none';
      // the rows that arrived after this kept list go on top of it, with the same filters
      const filtered = want.label || want.q;
      const how = { symbol: /^[A-Z0-9]{1,12}$/.test(want.symbol) ? want.symbol : '', limit: 100, fits: filtered || want.symbol ? (d) => KapMerge.fits(d, want) : null };
      if (!reset) live.more(items);
      else if (live) live.set(r.items, how);
      else live = KapLive.follow({ box: () => $('#n-list'), items: r.items, ...how, onLook(f) { count(f); says(f); } });
      count(live.feed);
    } catch (e) { if (page === Live.page && turn === asked && e.name !== 'AbortError') $('#n-list').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  $$('#n-label button').forEach((b) => b.onclick = () => { $$('#n-label button').forEach((x) => x.classList.toggle('on', x === b)); label = b.dataset.l; load(true); });
  let t; [['#n-sym', 350], ['#n-q', 600]].forEach(([s, wait]) => $(s).oninput = () => { clearTimeout(t); t = setTimeout(() => load(true), wait); });
  $('#n-more').onclick = () => load(false);
  load(true);
}

// ------------------------------------------------------------------ page: signals
// the evidence card of #/sinyaller: every measured pattern, backed ones first, with what its signals did afterwards
function patternEvidence(track) {
  if (!track) return '';
  const rows = Object.entries(track.rows).map(([k, t]) => { const [pattern, direction] = k.split('|'); return { pattern, direction, t, R: patternRecord(track, pattern, direction) }; })
    .filter((x) => x.direction !== 'neutral').sort((a, b) => a.R.rank - b.R.rank || b.t.n - a.t.n);
  const word = { agrees: ['yönünü tuttu', 'pos'], none: ['belirgin etkisi yok', ''], reversed: ['geçmişte ters yönde', 'neg'] };
  return `<div class="card reveal" style="margin-top:16px"><div class="card-head"><h2>Bu formasyonlar geçmişte ne yaptı?</h2>
      <span class="hint">${fdate(track.from)} – ${fdate(track.to)} · güçlü sinyaller</span></div>
    <div class="tbl-wrap scroll"><table class="tbl"><tr><th>Formasyon</th><th>Yön</th><th>Sinyal</th><th title="Sinyal günündeki kapanıştan 5 işlem günü sonrasına, aynı gün ortalama hisseye göre">5 gün</th>
      <th title="Aynı ölçü, 20 işlem günü">20 gün</th><th>Yorum</th></tr>
      ${rows.map(({ pattern, direction, t }) => { const [w, c] = word[t.verdict] || word.none; return `<tr><td>${esc((PATTERN[pattern] || [pattern])[0])}</td>
        <td title="${DIR[direction][0]}">${DIR[direction][2]}</td><td class="num">${num(t.n, 0)}</td><td class="num ${dirCls(t.ex5)}">${pct(t.ex5, 2)}</td>
        <td class="num ${dirCls(t.ex20)}">${pct(t.ex20, 2)}</td><td>${c ? `<span class="pill ${c}">${w}</span>` : `<span class="muted small">${w}</span>`}</td></tr>`; }).join('')}</table></div>
    <p class="note" style="margin:10px 0 0">Formasyonlar fiyatın ne yaptığını betimler; al-sat önerisi değildir. Tablodaki rakamlar, sitenin sakladığı güçlü sinyallerin
      ardından hissenin aynı gün bütün hisselerin ortalamasına göre ne yaptığıdır. "Yönünü tuttu" için ortalamanın etiketin yönünde, tesadüf sayılamayacak
      kadar belirgin (t ≥ ${num(track.t_min ?? 2, 0)}) ve en az ${pct(track.min_edge ?? 0.005, 1, false)} olması gerekir. Rakamlar komisyon ve alış-satış farkı
      düşülmeden hesaplandı. Geçmiş ortalamalar tek tek hisseler için hüküm değildir.</p></div>`;
}

async function pageSignals(v) {
  v.innerHTML = `<div class="page-head"><div><h1>Teknik sinyaller</h1><div class="sub">Son işlem gününde tespit edilen formasyonlar · her birinin geçmişiyle</div></div></div>
    <div class="toolbar"><div class="seg" id="s-dir"><button data-d="supported" class="on" >Yönü tutanlar</button><button data-d="bullish">▲ Yükseliş</button><button data-d="bearish">▼ Düşüş</button><button data-d="neutral">• Kararsız</button></div>
      <div class="seg" id="s-str"><button data-s="0">Hepsi</button><button data-s="0.5" class="on">Güçlü</button><button data-s="0.8">Çok güçlü</button></div>
      <input class="field" type="date" id="s-date"></div>
    <div class="grid g-hero"><div class="card follow tall"><div class="card-head"><h2>Sinyaller</h2><span class="hint" id="s-count"></span></div><div id="s-list" class="fill-scroll">${skel(420)}</div></div>
      <div class="card col"><div class="card-head"><h2>Dağılım</h2><span class="hint">Formasyon türüne göre</span></div><div class="chart-fill" style="min-height:340px"><canvas id="s-chart"></canvas></div></div></div>
    <div id="s-evidence"></div>`;
  const page = Live.page;
  let dir = 'supported', str = '0.5', shown = 30, last = null, asked = 0;
  // the list as last answered; "Daha fazla göster" draws more of it without asking again
  const draw = () => {
    const r = last;
    const items = r.items.map((x) => ({ x, R: patternRecord(r.track, x.pattern, x.direction, x.strength) }))
      .sort((a, b) => a.R.rank - b.R.rank || b.x.strength - a.x.strength);       // evidence first, then strength
    $('#s-count').textContent = `${num(r.total ?? r.items.length, 0)} sinyal${r.total > r.items.length ? ` · ilk ${num(r.items.length, 0)}` : ''}`;
    $('#s-list').innerHTML = items.length ? `<div class="rows cols-2 wide">${items.slice(0, shown).map(({ x, R }) => {
      const [name] = PATTERN[x.pattern] || [x.pattern];
      const sub = [patternDetail(x), R.short].filter(Boolean).map(esc).join(' · ');
      return `<a class="row" href="#/hisse/${esc(x.symbol)}"><span class="signal" style="padding:0;border:0"><span class="ic ${R.cls}" title="${esc(R.label)}">${R.icon}</span></span>
        <span class="sym">${esc(x.symbol)}</span><span style="flex:1;min-width:0">${esc(name)}${R.tag ? ` <span class="pill">${R.tag}</span>` : ''}<div class="muted small">${sub}</div></span>
        <span class="px num">${num(x.close)}</span>${chg(x.pct_change)}</a>`;
    }).join('')}</div>${items.length > shown ? '<div style="text-align:center;margin-top:12px"><button class="btn" id="s-more">Daha fazla göster</button></div>' : ''}`
      : `<div class="empty">${dir === 'supported' && r.track ? 'Bu tarihte geçmişte yönünü tutmuş bir formasyon yok' : 'Bu filtrede sinyal yok'}</div>`;
    if ($('#s-more')) $('#s-more').onclick = () => { shown += 30; draw(); };
  };
  const load = async () => {
    const p = new URLSearchParams({ limit: 500, min_strength: str, direction: dir });
    if ($('#s-date').value) p.set('date', $('#s-date').value);
    const mine = ++asked;                              // a slower earlier answer must not overwrite a later filter's
    let r;
    try { r = await api(`/patterns?${p}`); } catch (e) {
      if (page !== Live.page || mine !== asked) return;
      $('#s-count').textContent = '';
      $('#s-list').innerHTML = `<div class="empty">${esc(e.message)}</div>`;
      return;
    }
    if (page !== Live.page || mine !== asked) return;
    last = r;
    // before the record is first computed the default is every pattern that names a direction, and says so
    const b = $('#s-dir [data-d="supported"]');
    [b.textContent, b.title] = supportedButton(r.track);
    if (!$('#s-date').value && r.items[0]) $('#s-date').value = r.items[0].trade_date;
    draw();
    $('#s-evidence').innerHTML = patternEvidence(r.track);
    const agg = {};
    r.summary.forEach((s) => { const k = (PATTERN[s.pattern] || [s.pattern])[0]; agg[k] = agg[k] || { bullish: 0, bearish: 0, neutral: 0 }; agg[k][s.direction] += Number(s.n); });
    const names = Object.keys(agg).sort((a, b) => (agg[b].bullish + agg[b].bearish + agg[b].neutral) - (agg[a].bullish + agg[a].bearish + agg[a].neutral));
    chart('s-chart', { type: 'bar',
      data: { labels: names, datasets: [['bullish', css('--up'), 'Yükseliş'], ['bearish', css('--down'), 'Düşüş'], ['neutral', css('--neutral'), 'Kararsız']].map(([k, c, l]) => ({
        label: l, data: names.map((n) => agg[n][k]), backgroundColor: c, borderRadius: 4, borderSkipped: false, barThickness: 12 })) },
      options: { indexAxis: 'y', maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 8, boxHeight: 8, color: '#a3a29d' } }, tooltip },
        scales: { x: { stacked: true, grid: { color: 'rgba(255,255,255,.04)' } }, y: { stacked: true, grid: { display: false }, ticks: { color: '#a3a29d' } } } } });
  };
  $$('#s-dir button').forEach((b) => b.onclick = () => { $$('#s-dir button').forEach((x) => x.classList.toggle('on', x === b)); dir = b.dataset.d; shown = 30; load(); });
  $$('#s-str button').forEach((b) => b.onclick = () => { $$('#s-str button').forEach((x) => x.classList.toggle('on', x === b)); str = b.dataset.s; shown = 30; load(); });
  $('#s-date').onchange = () => { shown = 30; load(); };
  load();
}

// ------------------------------------------------------------------ page: live analysis
function pageAnalyze(v) {
  v.innerHTML = `<div class="page-head"><div><h1>Canlı analiz</h1><div class="sub">Bir KAP bildirimini veya haberi yapıştır, yapay zekâ hisseye etkisini değerlendirsin.</div></div></div>
    <div class="grid g-hero"><div class="card">
      <textarea class="field" id="a-text">Şirketimiz ile yurt dışında yerleşik bir müşteri arasında 85 milyon USD tutarında, 3 yıl süreli tedarik sözleşmesi imzalanmıştır.</textarea>
      <div class="toolbar" style="margin:12px 0 0"><input class="field" id="a-sym" placeholder="Sembol (isteğe bağlı)" style="width:180px">
        <button class="btn primary" id="a-go">Analiz et</button></div></div>
      <div class="card" id="a-out"><div class="empty">Sonuç burada görünecek.</div></div></div>`;
  $('#a-go').onclick = async () => {
    const out = $('#a-out'), b = $('#a-go'); b.disabled = true;
    out.innerHTML = '<div class="empty"><span class="spinner"></span> Analiz ediliyor…</div>';
    try {
      const r = await api('/analyze', { method: 'POST', body: JSON.stringify({ text: $('#a-text').value, symbol: $('#a-sym').value }) });
      out.innerHTML = `<div class="card-head"><h2>Sonuç</h2><span class="hint">${r.provider === 'lexicon' ? 'Sözlük' : 'Grok'} · ${num(r.latency_ms / 1000, 1)} sn</span></div>
        <div class="big-label ${r.score > 0.2 ? 'up' : r.score < -0.2 ? 'down' : 'flat'}" style="margin-bottom:10px">${(LABEL[r.label] || ['–'])[0]}</div>
        ${meter(r.score)}
        <dl class="kv" style="margin-top:16px"><dt>Olay tipi</dt><dd>${esc(EVENT[r.event_type] || 'Diğer')}</dd>
          <dt>Güven</dt><dd>%${num(r.confidence * 100, 0)}</dd></dl>
        ${(r.key_points || []).length ? `<div class="note" style="margin:14px 0 6px">Öne çıkanlar</div><div class="chips">${r.key_points.map((k) => `<span class="pill">${esc(k)}</span>`).join('')}</div>` : ''}
        ${r.rationale && r.provider !== 'lexicon' ? `<p class="callout" style="margin:14px 0 0">${esc(r.rationale)}</p>` : ''}
        ${r.warning ? `<p class="note down" style="margin-top:10px">Yapay zekâya ulaşılamadı, sözlük kullanıldı.</p>` : ''}`;
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
    b.disabled = false;
  };
}

// ------------------------------------------------------------------ page: system
// ------------------------------------------------------------------ system: is the data current?
// What the always-on host reported at its last hourly look (/api/host-status): every data set with its newest day and a
// state, and for the owner the jobs behind them. The age of the report is the database's own count of minutes.
const FRESH_STATE = { ok: ['güncel', 'pos'], waiting: ['bekleniyor', 'acc'], late: ['gecikmiş', 'neg'] };
const JOB_RESULT = { ok: ['tamam', 'ok'], failed: ['hata', 'fail'], timeout: ['zaman aşımı', 'fail'], busy: ['meşgul', 'warn'], skipped: ['atlandı', 'warn'] };
// a day, a time to the minute or a month, as the report writes them (2026-12-04, 2026-12-04 18:50, 2026-11)
function freshWhen(s) {
  const m = /^(\d{4})-(\d\d)(?:-(\d\d)(?:[ T](\d\d:\d\d))?)?/.exec(String(s || ''));
  if (!m) return s ? esc(s) : 'veri yok';
  if (!m[3]) return `${MONTHS[Number(m[2]) - 1]} ${m[1]}`;
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]}${m[4] ? ` ${m[4]}` : ''}`;
}
// "3 saattir", "2 gündür": how long the host has been silent
function silentFor(min) {
  const h = Math.floor(min / 60);
  return h >= 48 ? `${Math.floor(h / 24)} gündür` : `${h} saattir`;
}
async function renderFreshness(box) {
  let d;
  try { d = await api('/host-status'); } catch (e) { box.innerHTML = `<div class="empty">Veri tazeliği okunamadı: ${esc(e.message)}</div>`; return; }
  if (!box.isConnected) return;
  const hint = document.getElementById('y-fresh-hint');
  if (!d.available) {
    box.innerHTML = '<div class="fresh-stale">Sunucu işleri henüz hiç haber vermedi: verinin güncel olup olmadığı bilinmiyor.</div>';
    return;
  }
  const c = d.counts || {};
  const at = String(d.checked_at || '');
  if (hint) {
    hint.textContent = `en son denetim: ${d.age_min >= 1440 ? `${freshWhen(at)}` : at.slice(11, 16)}`
      + ` · ${c.ok || 0} güncel${c.waiting ? ` · ${c.waiting} bekleniyor` : ''}${c.late ? ` · ${c.late} gecikmiş` : ''}`;
  }
  const groups = [];
  d.sets.forEach((x) => {
    let g = groups.find((y) => y.name === (x.group || ''));
    if (!g) groups.push(g = { name: x.group || '', rows: [] });
    g.rows.push(x);
  });
  const row = (x) => {
    const [label, cls] = FRESH_STATE[x.state] || [x.state, ''];
    return `<div class="fresh-row"><span class="fn">${esc(x.name)}<div class="muted small">${esc(x.note || x.when || '')}</div></span>
      <span class="fd">${freshWhen(x.newest)}</span><span class="pill ${cls}">${esc(label)}</span></div>`;
  };
  const jobs = (d.jobs || []).map((j) => {
    const [label, cls] = j.start ? (JOB_RESULT[j.result] || [j.result || '', 'warn']) : ['hiç çalışmadı', 'warn'];
    return `<tr><td>${esc(j.job)}</td><td class="num">${j.start ? freshWhen(j.start) : '–'}</td><td class="num">${j.start ? `${num(j.seconds || 0, 0)} sn` : ''}</td>
      <td><span class="ci ${cls}">${cls === 'ok' ? '✓' : cls === 'fail' ? '✕' : '·'}</span> ${esc(label)}</td><td class="muted small wrap lg">${esc(j.note || '')}</td></tr>`;
  }).join('');
  const w = d.writer;
  box.innerHTML = `${d.stale ? `<div class="fresh-stale">Sunucu işleri ${silentFor(d.age_min)} haber vermiyor. Aşağıdaki durumlar ${freshWhen(at)} tarihli son denetime ait; veri o zamandan beri güncellenmemiş olabilir.</div>` : ''}
    <div class="fresh-groups${d.stale ? ' old' : ''}">${groups.map((g) => `<div class="fresh-group"><h3>${esc(g.name)}</h3>${g.rows.map(row).join('')}</div>`).join('')}</div>
    <p class="note" style="margin:6px 0 0">Durumlar iş günü takvimiyle hesaplanır: hafta sonu ve tatilde yeni gün beklenmez. “Bekleniyor”, günün işinin saatinin gelmiş ama henüz bitmemiş olduğunu söyler.</p>
    ${d.jobs ? `<details class="analogs" style="margin-top:12px"><summary>Sunucu işleri <span class="muted small">· ${d.jobs.length} iş${d.host ? ` · sunucu: ${esc(d.host)}` : ''}${w && w.seen ? ` · son işaret ${freshWhen(w.seen)}` : ''}</span></summary>
      <div class="tbl-wrap"><table class="tbl fresh-jobs"><thead><tr><th>İş</th><th>Son çalışma</th><th>Süre</th><th>Sonuç</th><th>Not</th></tr></thead><tbody>${jobs}</tbody></table></div></details>` : ''}`;
}

async function pageSystem(v) {
  v.innerHTML = `<div class="page-head"><div><h1>Sistem</h1><div class="sub">Veri tazeliği, veri akışı, veri kalitesi ve model başarımı</div></div></div>
    <div class="card fresh" style="margin-bottom:16px"><div class="card-head"><h2>Veri tazeliği</h2><span class="hint" id="y-fresh-hint"></span></div><div id="y-fresh">${skel(220)}</div></div>
    <div class="grid g-2"><div class="card"><div class="card-head"><h2>Model başarımı</h2><span class="hint">MLflow</span></div><div id="y-eval">${skel(200)}</div></div>
      <div class="card follow low"><div class="card-head"><h2>Son veri güncellemeleri</h2></div><div id="y-runs" class="fill-scroll">${skel(200)}</div></div></div>
    <div class="card" style="margin-top:16px"><div class="card-head"><h2>Veri kalitesi kontrolleri</h2><span class="hint">Hatalı veri yüklenmeden durdurulur</span></div><div id="y-dq">${skel(240)}</div></div>
    <div id="y-share"></div>`;
  renderFreshness($('#y-fresh'));                       // on its own: the cards below do not wait for it, nor it for them
  const r = await api('/pipeline');
  const e = r.evaluation;
  if (e) {
    const m = e.metrics, cls = m.classifier || {}, es = m.event_study || {}, rm = m.reaction_model;
    const best = Object.entries(cls).filter(([k]) => k !== 'lexicon').sort((a, b) => b[1].accuracy - a[1].accuracy)[0];
    $('#y-eval').innerHTML = `<div class="rows">
      ${best ? `<div class="row" style="cursor:default"><span style="flex:1">Bildirim duygu doğruluğu<div class="muted small">${esc(best[1].model)} · 80 etiketli örnek</div></span>
        <b class="num">%${num(best[1].accuracy * 100, 1)}</b></div>` : ''}
      ${cls.lexicon ? `<div class="row" style="cursor:default"><span style="flex:1">Sözlük (karşılaştırma)<div class="muted small">Yapay zekâsız temel yöntem</div></span><b class="num muted">%${num(cls.lexicon.accuracy * 100, 1)}</b></div>` : ''}
      ${es.car3d_mean_negative !== undefined ? `<div class="row" style="cursor:default"><span style="flex:1">Olumsuz haber sonrası 3 gün<div class="muted small">Endekse göre ortalama · ${num(es.n_events, 0)} olay</div></span>
        <b class="num ${dirCls(es.car3d_mean_negative)}">${pct(es.car3d_mean_negative, 1)}</b></div>
      <div class="row" style="cursor:default"><span style="flex:1">Olumlu haber sonrası 3 gün</span><b class="num ${dirCls(es.car3d_mean_positive)}">${pct(es.car3d_mean_positive, 1)}</b></div>
      <div class="row" style="cursor:default"><span style="flex:1">Fark istatistiksel olarak anlamlı mı?<div class="muted small">Welch t = ${num(es.car3d_welch_t, 1)}</div></span>
        <b>${Math.abs(es.car3d_welch_t) >= 2 ? '<span class="up">Evet</span>' : '<span class="muted">Hayır</span>'}</b></div>` : ''}
      ${rm ? `<div class="row" style="cursor:default"><span style="flex:1">Haber tepki modeli<div class="muted small">AUC ${num(rm.test_auc, 2)} · 0,5 = yazı-tura</div></span>
        <b>${rm.test_auc >= 0.55 ? '<span class="up">Kullanılabilir</span>' : '<span class="muted">Henüz güvenilir değil</span>'}</b></div>` : ''}
      </div><p class="note" style="margin:10px 0 0">Son değerlendirme: ${fdate(e.created_at, true)}</p>`;
  } else $('#y-eval').innerHTML = '<div class="empty">Henüz değerlendirme yok</div>';

  $('#y-runs').innerHTML = r.runs.length ? `<div class="rows">${r.runs.slice(0, 8).map((x) => {
    const parts = Object.entries(x.stats || {}).filter(([, n]) => n).map(([k, n]) => `${num(n, 0)} ${STAT[k] || k}`);
    return `<div class="row" style="cursor:default;align-items:flex-start"><span class="ci ${x.status === 'success' ? 'ok' : 'fail'}">${x.status === 'success' ? '✓' : '✕'}</span>
      <span style="flex:1;min-width:0">${esc(TASK[x.task] || x.task)} <span class="muted small">· ${fdate(x.window_start)} – ${fdate(x.window_end)}</span>
      <div class="muted small">${parts.join(' · ') || 'değişiklik yok'}</div></span><span class="muted small">${fdate(x.finished_at, true)}</span></div>`;
  }).join('')}</div>` : '<div class="empty">Henüz çalıştırma yok</div>';

  const latest = {};
  r.data_quality.forEach((d) => { if (!latest[d.dataset]) latest[d.dataset] = d; });
  const one = Object.values(latest).length === 1;      // a single dataset lays its checks out in two columns instead of leaving half the card empty
  $('#y-dq').innerHTML = Object.values(latest).length ? `<div class="grid ${one ? '' : 'g-2'}">${Object.values(latest).map((d) => `<div>
      <div style="display:flex;justify-content:space-between;margin-bottom:6px"><b>${d.dataset === 'market' ? 'Piyasa verisi' : 'KAP bildirimleri'}</b>
      <span class="muted small">${fdate(d.window_start)} – ${fdate(d.window_end)} · ${num(d.rows_checked, 0)} kayıt</span></div>
      <div class="${one ? 'cols-2' : ''}">${d.checks.map((c) => {
        const [name, desc] = CHECK[c.name] || [c.name, ''];
        const st = c.passed ? 'ok' : c.severity === 'error' ? 'fail' : 'warn';
        const val = typeof c.value === 'number' && c.value > 0 && c.value < 1 ? `%${num(c.value * 100, 2)}` : num(c.value, 0);
        return `<div class="check"><span class="ci ${st}">${st === 'ok' ? '✓' : st === 'warn' ? '!' : '✕'}</span>
          <span style="flex:1">${esc(name)}${desc ? `<div class="muted small">${esc(desc)}</div>` : ''}</span><span class="muted small num">${c.passed && !c.value ? '' : val}</span></div>`;
      }).join('')}</div></div>`).join('')}</div>` : '<div class="empty">Henüz kalite raporu yok</div>';
  if (window.renderSharing && document.getElementById('y-share')) window.renderSharing($('#y-share'));     // the owner's view of who the app is shared with
}

// ------------------------------------------------------------------ search
// SYMBOLS is the selected market's own list (the symbol pickers of the lab and the paper portfolio
// read it): stocks or coins only. Gold, FX and the indices are in SEARCH_EXTRA, never in here.
let SYMBOLS = [];
const SYMBOLS_OF = {};                     // market -> its list, kept for the search across markets
let symbolsLoading = Promise.resolve();    // settles when the selected market's list is in
function loadSymbols() {
  const market = MARKET;
  symbolsLoading = (async () => {
    let list = [];
    try { list = await api(`/symbols?market=${market}`); } catch { list = []; }
    SYMBOLS_OF[market] = list;
    if (market === MARKET) SYMBOLS = list;
  })();
  return symbolsLoading;
}
// The market selector: which symbols the search knows, which pages the sidebar offers.
function applyMarket() {
  const m = MARKETS[MARKET];
  $$('#market-seg button').forEach((b) => b.classList.toggle('on', b.dataset.m === MARKET));
  $$('.sidebar nav a').forEach((a) => { a.hidden = MARKET !== 'bist' && BIST_ONLY.has(a.dataset.route); });
  const pair = document.querySelector('.sidebar nav a[data-route="cift"]');
  if (pair) pair.href = `#/cift/${m.pair}`;
  const asset = document.querySelector('.sidebar nav a[data-route="hisse"] span');
  if (asset) asset.textContent = m.asset;
  $('#search').placeholder = m.search;
  fitSearchHint();                                      // shortened when the box is too narrow for it
  document.title = `FinSent · ${m.long}`;
  window.Tabbar?.sync();                                // the phone's tabs: "Hisse" or "Coin", KAP or the scan
}
async function setMarket(m, navigate = true) {
  if (!MARKETS[m] || m === MARKET) return;
  MARKET = m;
  try { localStorage.setItem('finsent.market', m); } catch { /* private mode */ }
  applyMarket();
  await loadSymbols();
  if (!navigate) return;
  if (location.hash === '#/piyasa') route(); else location.hash = '#/piyasa';
}
// What is typed is compared without case and without Turkish marks: "altın", "ALTIN" and "altin" are
// one word, "gümüş" finds GUMUS, "is bankasi" finds İŞ BANKASI.
const foldTr = (s) => String(s ?? '').toLocaleLowerCase('tr').normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/ı/g, 'i');
// Gold, silver, FX and the indices: found in every market, by what people call them (`keys`: folded words).
// `needs` names what must be loaded for the row to lead somewhere: the metals page's own list, or a market with data.
const SEARCH_EXTRA = [
  { symbol: 'ALTIN', title: 'Gram altın (TL)', kind: 'Maden', keys: 'altin gram altin gold has altin xau sari' },
  { symbol: 'XAUUSD', title: 'Ons altın (USD)', kind: 'Maden', keys: 'altin ons altin ons gold xau' },
  { symbol: 'GUMUS', title: 'Gram gümüş (TL)', kind: 'Maden', keys: 'gumus gram gumus silver xag' },
  { symbol: 'XAGUSD', title: 'Ons gümüş (USD)', kind: 'Maden', keys: 'gumus ons gumus ons silver xag' },
  { symbol: 'PLATIN', title: 'Gram platin (TL)', kind: 'Maden', keys: 'platin gram platin platinum xpt', needs: 'metals' },
  { symbol: 'XPTUSD', title: 'Platin ons (USD)', kind: 'Maden', keys: 'platin ons platin ons platinum xpt', needs: 'metals' },
  { symbol: 'PALADYUM', title: 'Gram paladyum (TL)', kind: 'Maden', keys: 'paladyum gram paladyum palladium xpd', needs: 'metals' },
  { symbol: 'XPDUSD', title: 'Paladyum ons (USD)', kind: 'Maden', keys: 'paladyum ons paladyum ons palladium xpd', needs: 'metals' },
  { symbol: 'USDTRY', title: 'Dolar / TL', kind: 'Döviz', keys: 'usd dolar dollar kur doviz usdtl amerikan dolari' },
  { symbol: 'EURTRY', title: 'Euro / TL', kind: 'Döviz', keys: 'eur euro avro kur doviz eurtl' },
  { symbol: 'XU100', title: 'BIST 100 endeksi', kind: 'Endeks', keys: 'bist100 bist 100 endeks xu100 borsa istanbul' },
  { symbol: 'SPX', title: 'S&P 500 endeksi', kind: 'Endeks', keys: 'sp500 s&p 500 endeks spx amerika', needs: 'us' },
  { symbol: 'BTCUSDT', title: 'Bitcoin', kind: 'Kripto', keys: 'btc bitcoin kripto', needs: 'crypto' },
  { symbol: 'ETHUSDT', title: 'Ethereum', kind: 'Kripto', keys: 'eth ethereum ether kripto', needs: 'crypto' },
];
// Pages, offered when their name is typed.
const SEARCH_PAGES = [
  { href: '#/madenler', title: 'Kıymetli madenler', keys: 'maden madenler kiymetli madenler degerli madenler altin gumus platin paladyum ceyrek sarrafiye emtia' },
  { href: '#/piyasa', title: 'Piyasa', keys: 'piyasa ana sayfa ozet borsa' },
  { href: '#/bildirimler', title: 'KAP bildirimleri', keys: 'kap bildirim bildirimler haber haberler' },
  { href: '#/sinyaller', title: 'Teknik sinyaller', keys: 'sinyal sinyaller teknik formasyon' },
  { href: '#/model', title: 'Model sepeti', keys: 'model sepet sepeti siralama' },
  { href: '#/takas', title: 'Takas', keys: 'takas saklama kimde' },
  { href: '#/akd', title: 'Aracı kurum dağılımı (AKD)', keys: 'akd araci kurum dagilimi kim aldi kim satti' },
  { href: '#/fonlar', title: 'Fonlar', keys: 'fon fonlar yatirim fonu tefas' },
  { href: '#/tarayici', title: 'Hisse tarayıcı', keys: 'tarayici hisse tarayici tarama filtre screener fk f/k pd/dd rsi ucuz hisse' },
  { href: '#/tarama', title: 'Tarama: üç piyasada ölçüler', keys: 'tarama olcu olculer' },
  { href: '#/strateji', title: 'Strateji laboratuvarı', keys: 'strateji stratejiler backtest geri test laboratuvar' },
  { href: '#/portfoy', title: 'Sanal portföy', keys: 'portfoy portfolyo sanal portfoy cuzdan' },
  { href: '#/analiz', title: 'Analiz', keys: 'analiz metin duygu' },
  { href: '#/sistem', title: 'Sistem', keys: 'sistem veri kalitesi paylasim' },
  { href: '#/viop', title: 'VİOP: vadeli işlemler', keys: 'viop vadeli vadeli islem kontrat turev futures' },
  { href: '#/viop/opsiyon', title: 'VİOP opsiyonları', keys: 'opsiyon opsiyonlar' },
  { href: '#/viop/XU030', title: 'BIST 30 vadeli (VİOP)', keys: 'xu030 bist30 bist 30 vadeli' },
  { href: '#/viop/USDTRY', title: 'Dolar/TL vadeli (VİOP)', keys: 'dolar vadeli usdtry vadeli' },
];
// How well a row answers the folded query: 0 the symbol itself, 1 one of its names, 2 the symbol's
// start, 3 a name's start, 4 a word of the title's start, 5 inside the title; -1 not at all.
function searchScore(q, sym, title, keys) {
  if (sym === q) return 0;
  if (keys && keys.split(' ').includes(q)) return 1;
  if (sym.startsWith(q)) return 2;
  if (keys && ` ${keys}`.includes(` ${q}`)) return 3;
  if (` ${title}`.includes(` ${q}`)) return 4;
  return q.length > 1 && title.includes(q) ? 5 : -1;
}
// Rows that answer equally well: gold, FX and the indices first (`weight` is set high for them), then the more traded
// stock. "is bankasi" is in the name of three shares; the one people mean is the one that trades.
const searchOrder = (a, b) => a[0] - b[0] || (b[1].weight || 0) - (a[1].weight || 0);
const SEARCH_PINNED = Number.MAX_VALUE;
// A symbol box that suggests as one types, by the symbol or by the company's name ("nvidia" -> NVDA, "turk hava" ->
// THYAO), with the same matching as the top search. `list()` gives the rows offered ({symbol, title, keys, weight or
// volume_try}); `onPick(symbol)` runs when one is chosen by click, Enter or Tab. Used by the pair and portfolio pages.
// `empty()`, when given, gives the rows shown before anything is typed (the Binance page: the coins one holds).
function symbolPicker(input, box, list, onPick, max = 8, empty = null) {
  let hits = [], hl = 0;
  const render = () => {
    box.innerHTML = hits.map((s, i) => `<a data-s="${esc(s.symbol)}" class="${i === hl ? 'hl' : ''}"><span class="sr-name"><b>${esc(s.symbol)}</b>${
      s.title ? `<span class="muted small">${esc(s.title)}</span>` : ''}</span></a>`).join('');
    box.classList.toggle('open', hits.length > 0);
    $$('a', box).forEach((x) => (x.onmousedown = (e) => { e.preventDefault(); pick(x.dataset.s); }));
    box.querySelector('a.hl')?.scrollIntoView({ block: 'nearest' });
  };
  const find = () => {
    const q = foldTr(input.value.trim());
    const seen = new Set(), found = [];
    if (q) for (const s of list() || []) {
      if (!s?.symbol || seen.has(s.symbol)) continue;
      const title = cleanTitle(s.title || '');
      const n = searchScore(q, foldTr(s.symbol), foldTr(title), s.keys || '');
      if (n >= 0) { seen.add(s.symbol); found.push([n, { symbol: s.symbol, title, weight: s.weight ?? (Number(s.volume_try) || 0) }]); }
    }
    else if (empty) for (const s of empty() || []) {      // nothing typed yet: the rows the page offers first (e.g. what one holds)
      if (s?.symbol && !seen.has(s.symbol)) { seen.add(s.symbol); found.push([0, { symbol: s.symbol, title: cleanTitle(s.title || ''), weight: s.weight || 0 }]); }
    }
    hits = found.sort(searchOrder).slice(0, max).map(([, r]) => r);
    hl = 0;
    render();
  };
  const pick = (sym) => { input.value = sym; hits = []; render(); onPick?.(sym); };
  input.setAttribute('autocomplete', 'off');
  input.setAttribute('spellcheck', 'false');
  input.addEventListener('input', find);
  input.addEventListener('focus', () => { if ((input.value.trim() || empty) && !hits.length) find(); });
  input.addEventListener('blur', () => setTimeout(() => { hits = []; render(); }, 120));
  input.addEventListener('keydown', (e) => {
    if (!hits.length) return;
    if (e.key === 'ArrowDown') { hl = Math.min(hl + 1, hits.length - 1); render(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { hl = Math.max(hl - 1, 0); render(); e.preventDefault(); }
    else if (e.key === 'Enter' || (e.key === 'Tab' && input.value.trim())) { pick(hits[hl].symbol); if (e.key === 'Enter') e.preventDefault(); }
    else if (e.key === 'Escape') { hits = []; render(); }
  });
  return { refresh: find };
}
if (typeof window !== 'undefined') window.symbolPicker = symbolPicker;   // the portfolio page (paper.js) uses it too
// Where the results box sits (viewport x and width). It is as wide as its rows need (`want`), not as narrow as the
// input happens to be on a phone or beside the assistant, and it stays inside the top bar, `edge` in from each side.
function searchBox(inputLeft, inputWidth, barLeft, barRight, want = 420, edge = 12) {
  const lo = barLeft + edge, hi = barRight - edge;
  const width = Math.max(Math.min(Math.max(inputWidth, want), hi - lo), 0);
  return { left: Math.max(lo, Math.min(inputLeft, hi - width)), width };
}
// The hint in the box, by the room it has: the full one with examples, the one without them, or one word.
// `measure(text)` is a text's width in the box's own font.
function searchHint(full, room, measure) {
  const short = `${full.split('…')[0]}…`;
  return [full, short].find((t) => measure(t) <= room) || 'Ara…';
}
let fitSearchHint = () => {};      // set by initSearch: the box knows its own width and font
// The markets whose prices of the moment the search box asks for: only those of the rows it shows (a live answer is a
// market's whole table, hundreds of rows for BIST), each once, and only when no fresh answer is held (held: market ->
// bool). Rows: { mk } (a page row has none). Prices in the list are the page's.
const searchWarm = (rows, held) => [...new Set(rows.map((r) => r.mk).filter(Boolean))].filter((k) => !held(k));
function initSearch() {
  loadSymbols();
  const input = $('#search'), box = $('#search-results');
  const MAX = 10;
  let hl = 0, hits = [], have = null, asked = false;
  const liveOf = {};          // market -> the last live answer the box itself asked for
  // the box under a narrow input: placed by the top bar's width (searchBox)
  const place = () => {
    const bar = input.closest('.topbar')?.getBoundingClientRect(), host = box.parentElement.getBoundingClientRect();
    if (!bar || !host.width) return;
    const at = searchBox(host.left, host.width, Math.max(bar.left, 0), Math.min(bar.right, document.documentElement.clientWidth));
    box.style.left = `${at.left - host.left}px`;
    box.style.width = `${at.width}px`;
  };
  const ruler = document.createElement('canvas').getContext('2d');
  const hint = fitSearchHint = () => {
    const cs = getComputedStyle(input);
    if (!ruler || !input.clientWidth) return;
    ruler.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    const room = input.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    input.placeholder = searchHint(MARKETS[MARKET].search, room, (t) => ruler.measureText(t).width + 2);
  };
  if (window.ResizeObserver) new ResizeObserver(() => { hint(); if (box.classList.contains('open')) place(); }).observe(input);
  document.fonts?.ready.then(hint).catch(() => {});      // the page's own font arrives after the first measure
  hint();
  // The other two markets' lists and what the metals page has: asked for once, when the box is first used.
  const widen = () => {
    if (asked) return;
    asked = true;
    Object.keys(MARKETS).filter((k) => !SYMBOLS_OF[k]).forEach((k) => api(`/symbols?market=${k}`).then((list) => { SYMBOLS_OF[k] ||= list; find(); }).catch(() => {}));
    api('/metals').then((d) => { have = Object.fromEntries((d.symbols || []).map((s) => [s.symbol, s])); find(); }).catch(() => {});
  };
  // The prices of the moment, as the pages show them: the stock page does not ask for its market's live answer, and
  // what Piyasa asked for is old after a few minutes, so the box asks itself, for the markets of the rows it shows
  // whose answer is not held. Live.once returns a held answer without a request and shares one in flight, so this is
  // one request per market shown every few minutes at most, and none for a tap on the empty box.
  const tried = {};           // market -> when the box last asked (a source that does not answer is not asked on every key)
  const warm = () => searchWarm(hits, (k) => !!Live.held(k) || Date.now() - (tried[k] || 0) < 30e3).forEach((k) => {
    tried[k] = Date.now();
    Live.once(k).then((a) => {
      if (!a) return;
      liveOf[k] = a;
      if (input.value.trim()) find();
    });
  });
  // A row's price as the page it opens shows it: the live row when its bar is of a later day than the daily close
  // (of the same day for a coin); Live.of never lets an older answer stand over a newer close.
  const fresh = (market, symbol, day, close, change) => {
    const a = Live.held(market) || liveOf[market];
    const q = Live.of(a, symbol, day, market === 'crypto');
    return q ? { close: q.price, pct_change: Live.change(q) } : { close, pct_change: change };
  };
  const find = () => {
    const q = foldTr(input.value.trim());
    hits = [];
    if (q) {
      const seen = new Set(), found = [];
      const add = (score, row) => { if (score >= 0 && !seen.has(row.key)) { seen.add(row.key); found.push([score, row]); } };
      for (const s of SEARCH_EXTRA) {
        // a row that would lead to an empty page is not offered: platinum before its history is loaded, a market with no data
        if (s.needs === 'metals' ? have && !have[s.symbol] : s.needs && SYMBOLS_OF[s.needs] && !SYMBOLS_OF[s.needs].length) continue;
        const m = have?.[s.symbol], w = !m && s.needs && s.needs !== 'metals' ? (SYMBOLS_OF[s.needs] || []).find((x) => x.symbol === s.symbol) : null;
        const p = m ? fresh('instrument', s.symbol, m.as_of, m.close, m.change_1d) : w ? fresh(s.needs, s.symbol, w.trade_date, w.close, w.pct_change) : {};
        add(searchScore(q, foldTr(s.symbol), foldTr(s.title), s.keys), { key: s.symbol, href: `#/hisse/${s.symbol}`, symbol: s.symbol, title: s.title, tag: s.kind,
          mk: m ? 'instrument' : w ? s.needs : null,
          weight: SEARCH_PINNED, dec: m ? instDec(s.symbol, p.close) : null, ...p });
      }
      for (const p of SEARCH_PAGES) {
        const n = searchScore(q, '\u0000', foldTr(p.title), p.keys);
        add(n < 0 ? n : n + 0.5, { key: p.href, href: p.href, symbol: p.title, title: '', tag: 'Sayfa' });
      }
      for (const market of [MARKET, ...Object.keys(MARKETS).filter((k) => k !== MARKET)]) {
        for (const s of (market === MARKET ? SYMBOLS : SYMBOLS_OF[market]) || []) {
          const n = searchScore(q, foldTr(s.symbol), foldTr(s.title), '');
          // a hit in another market counts a little less than the same kind of hit in the selected one
          if (n < 0) continue;
          add(n + (market === MARKET ? 0 : 0.3), { key: s.symbol, href: `#/hisse/${s.symbol}`, symbol: s.symbol, title: cleanTitle(s.title), tag: market === MARKET ? '' : MARKETS[market].name, mk: market,
            weight: Number(s.volume_try) || 0, ...fresh(market, s.symbol, s.trade_date, s.close, s.pct_change) });
        }
      }
      hits = found.sort(searchOrder).slice(0, MAX).map(([, row]) => row);
    }
    hl = Math.min(hl, Math.max(0, hits.length - 1));
    render();
    warm();
  };
  const render = () => {
    const q = input.value.trim();
    box.innerHTML = hits.length ? hits.map((s, i) => `<a href="${esc(s.href)}" class="${i === hl ? 'hl' : ''}"><span class="sr-name"><b>${esc(s.symbol)}</b>${
      s.title ? `<span class="muted small">${esc(s.title)}</span>` : ''}</span><span class="sr-side">${s.tag ? `<span class="pill">${esc(s.tag)}</span>` : ''}${
      s.close === null || s.close === undefined ? '' : `<span class="num ${dirCls(s.pct_change)}">${s.dec ? num(s.close, s.dec) : px(s.close)}</span>`}</span></a>`).join('')
      : (q ? `<div class="sr-none">“${esc(q)}” için sonuç yok</div>` : '');
    box.classList.toggle('open', hits.length > 0 || !!q);
    if (box.classList.contains('open')) place();
    box.querySelector('a.hl')?.scrollIntoView({ block: 'nearest' });
  };
  const close = () => { input.value = ''; hits = []; render(); };
  input.onfocus = () => { widen(); if (input.value.trim()) find(); };
  input.oninput = () => { widen(); hl = 0; find(); };
  input.onkeydown = (e) => {
    if (e.key === 'ArrowDown') { hl = Math.min(hl + 1, hits.length - 1); render(); e.preventDefault(); }
    if (e.key === 'ArrowUp') { hl = Math.max(hl - 1, 0); render(); e.preventDefault(); }
    if (e.key === 'Enter') {
      const q = input.value.trim();
      if (hits[hl]) { location.hash = hits[hl].href; close(); input.blur(); }
      else if (q) toast(`“${q}” için sonuç bulunamadı`);       // nothing to open: stay where we are
    }
    if (e.key === 'Escape') { close(); input.blur(); }
  };
  document.addEventListener('click', (e) => { if (!e.target.closest('.search')) { hits = []; box.classList.remove('open'); } });
  box.onclick = (e) => { if (e.target.closest('a')) close(); };
}

// ------------------------------------------------------------------ router
const ROUTES = { piyasa: pageMarket, hisse: pageStock, cift: (v, a) => pagePair(v, a, location.hash.split('/')[3]), bildirimler: (v, a) => pageNews(v, a), sinyaller: pageSignals, analiz: pageAnalyze, sistem: pageSystem,
  strateji: (v, a) => window.pageLab(v, a), stratejiler: (v) => window.pageStrategies(v),
  portfoy: (v, a) => window.pagePaper(v, a),
  model: (v) => window.pageModel(v), takas: (v, a) => window.pageTakas(v, a), akd: (v, a) => window.pageAkd(v, a), fonlar: (v, a) => window.pageFunds(v, a),
  viop: (v, a) => window.pageViop(v, a),
  madenler: (v) => window.pageMetals(v),
  binance: (v) => window.pageBinance(v),
  profil: (v, a) => window.pageProfile(v, a),
  tarama: (v) => window.pageScan(v),
  tarayici: (v) => window.pageScreener(v) };
async function route() {
  // a page's own settings may follow "?" (the screener's filters): they are the page's to read, not part of its name
  const [, name = 'piyasa', arg] = location.hash.split('?')[0].split('/');
  const page = ROUTES[name] || pageMarket;
  if (BIST_ONLY.has(name) && MARKET !== 'bist') await setMarket('bist', false);     // these pages exist for Borsa İstanbul only
  $$('.sidebar nav a').forEach((a) => a.classList.toggle('active', a.dataset.route === (ROUTES[name] ? (name === 'stratejiler' ? 'strateji' : name) : 'piyasa')));
  window.Tabbar?.sync();                               // a phone's bottom tabs light the same page (tabbar.js)
  if (window.__pageCleanup) { try { window.__pageCleanup(); } catch { /* ignore */ } window.__pageCleanup = null; }
  Live.reset();                                         // the page that watched live prices is gone
  $('#asof').textContent = '';                          // so is its date: a page that says none must not show the last one's
  if (lw && name !== 'hisse') { lw.remove(); lw = null; }
  if (name !== 'hisse') { window.__stock = null; window.__chartRefs = null; }
  const v = $('#view');
  v.classList.remove('enter'); void v.offsetWidth; v.classList.add('enter');
  window.scrollTo({ top: 0 });
  try { await page(v, arg); } catch (e) { console.error(e); v.innerHTML = `<div class="empty">Bir hata oluştu: ${esc(e.message)}</div>`; }
}
window.addEventListener('hashchange', route);

// The scripts after this one (lab.js, paper.js, model.js) define their own pages. If /health answered
// before they had loaded, a direct visit to one of those pages failed with "is not a function".
const scriptsReady = new Promise((done) => (document.readyState === 'loading'
  ? document.addEventListener('DOMContentLoaded', done, { once: true }) : done()));

(async function boot() {
  try {
    const h = await api('/health');
    // which engine writes the AI texts, said plainly: the assistant's name in the panel is a joke, this line is not
    $('#llm-status').innerHTML = `<span class="dot"></span>Sistem çalışıyor<br>${h.llm_provider === 'lexicon' ? 'Yapay zekâ kapalı (sözlük)' : `Yapay zekâ: <b>${esc(h.llm)}</b>`}`;
  } catch { $('#llm-status').textContent = 'API erişilemiyor'; }
  await scriptsReady;
  if (window.initShare) await window.initShare();     // who is signed in (a shared copy), feedback, notices
  applyMarket();
  $$('#market-seg button').forEach((b) => (b.onclick = () => setMarket(b.dataset.m)));
  initSearch();
  route();
  Brand.start();                                      // after the first page began: the market page brings the mark's data itself
})();
