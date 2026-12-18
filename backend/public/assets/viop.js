// FinSent: VİOP, Borsa İstanbul's futures and options market (#/viop, #/viop/opsiyon, #/viop/{ASSET}, and a card on
// the stock page). End of day only ("gün sonu"): every figure comes from the exchange's public daily bulletin
// (www.borsaistanbul.com/data/vadeli/viop_YYYYMMDD.csv, about 20:00 Istanbul), which the host's viop job
// (pipeline/finsent/viop.py, weekdays 20:25 and 21:55) writes into three tables. GET /api/viop answers the last
// session: every underlying, totals and five futures curves; GET /api/viop/{symbol} one underlying: its contracts, the
// last session's option chain and up to 520 sessions of history. Nothing here is live (no live dot, no Live.header).
// Ratios arrive as fractions (0.0171 = 1.71 %); prices are in the underlying's own unit (asset.quote).
'use strict';

(function () {
  // ---- pure: VİOP labels, numbers and groupings (backend/tests/js/viop.test.js) ----
  const VIOP_MONTHS = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
  const VIOP_MON = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
  const VIOP_MAIN = ['XU030', 'XLBNK', 'USDTRY', 'EURTRY', 'XAUTRY', 'XAUUSD', 'XAGUSD'];
  const VIOP_TILES = ['XU030', 'USDTRY', 'XAUTRY', 'XAUUSD'];
  const VIOP_CURVES = ['USDTRY', 'XU030', 'XAUTRY', 'XAUUSD', 'XAGUSD'];
  const VIOP_FX3 = new Set(['USDTRY', 'EURTRY', 'CNHTRY', 'RUBTRY', 'USDTRYP']), VIOP_FX4 = new Set(['EURUSD', 'GBPUSD']);
  // Takasbank, BIST 30 price scan range; update by hand. Nothing refreshes it, so past VIOP_MARGIN_DAYS the page stops
  // printing a margin and leverage worked out from it (Takasbank changes the parameter often when markets are rough)
  const VIOP_MARGIN = { rate: 0.114, asof: '2026-12-01' };
  const VIOP_MARGIN_DAYS = 45;
  const VIOP_SPOT_SRC = { close: 'hissenin kapanışı', yahoo: 'endeksin kapanışı', usd_try: 'kur, 18:50 civarı' };
  const VIOP_INSTRUMENT = { USDTRY: 'USDTRY', EURTRY: 'EURTRY', ALTIN: 'XAUTRY', XAUUSD: 'XAUUSD', XAGUSD: 'XAGUSD', XPTUSD: 'XPTUSD', XPDUSD: 'XPDUSD' };
  // what one contract holds, after its size (an index contract is points × TL, a stock's is shares: both by quote and group)
  const VIOP_UNIT = { USDTRY: 'dolar', USDTRYP: 'dolar', EURTRY: 'euro', XAUTRY: 'gram', CNHTRY: 'yuan', XAUUSD: 'ons', XAGUSD: 'ons', XPTUSD: 'ons', XPDUSD: 'ons' };
  // the columns of GET /api/viop/{symbol}'s history, oldest row first
  const VIOP_HCOLS = ['date', 'near_code', 'near_settle', 'near_chg', 'spot', 'basis', 'carry', 'cal_carry', 'fut_oi', 'fut_oi_change', 'fut_value_tl', 'pc_oi'];
  const viopBlank = (v) => v === null || v === undefined || v === '' || !Number.isFinite(Number(v));
  const VIOP_NF = {};
  function viopNum(v, d = 2) {
    if (viopBlank(v)) return '–';
    VIOP_NF[d] ||= new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
    return VIOP_NF[d].format(Number(v));
  }
  const viopYm = (s) => { const [y, m] = String(s || '').split('-').map(Number); return { y, m }; };
  function viopMonth(ym) {
    if (!ym) return '';
    const { y, m } = viopYm(ym);
    return VIOP_MONTHS[m - 1] && y ? `${VIOP_MONTHS[m - 1]} ${y}` : '';
  }
  function viopMonthShort(ym) {
    if (!ym) return '';
    const { y, m } = viopYm(ym);
    return VIOP_MON[m - 1] && y ? `${VIOP_MON[m - 1]} ${String(y).slice(2)}` : '';
  }
  function viopDay(iso) {
    const [y, m, d] = String(iso || '').slice(0, 10).split('-').map(Number);
    return y && VIOP_MON[m - 1] && d ? `${d} ${VIOP_MON[m - 1]} ${y}` : '';
  }
  // when a contract ends, in words: its month, or for a series without one (electricity's yearly and quarterly) its day
  function viopWhen(month, expiry) {
    return month ? viopMonth(month) : viopDay(expiry);
  }
  // the nearest contract's stat label, "Yakın vade · Aralık 2026" ("Yakın vade · 28 Ara 2026" without a month), and the
  // nearest and next as a pair, "Aralık 2026 → Şubat 2027"
  function viopNearLabel(a) {
    const w = viopWhen(a?.near_month, a?.near_expiry);
    return w ? `Yakın vade · ${w}` : 'Yakın vade';
  }
  function viopPair(a) {
    const n = viopWhen(a?.near_month, a?.near_expiry), x = viopWhen(a?.next_month, a?.next_expiry);
    return n && x ? `${n} → ${x}` : n;
  }
  // A contract in words, never its code: "BIST 30 · Aralık 2026", "Dolar/TL · 11 Ara 2026 · esnek".
  function viopContract(row, name) {
    const r = row || {};
    let s = r.flex ? `${name} · ${viopDay(r.expiry)} · esnek`
      : r.contract_month ? `${name} · ${viopMonth(r.contract_month)}` : `${name} · vade ${viopDay(r.expiry)}`;
    if (Number(r.adj) > 0) s += ' · uyarlanmış';
    return s;
  }
  // decimals of a settlement price or a strike: a premium below one to four, the currencies to three or four,
  // points and rates whole from a thousand up, anything else one decimal from a thousand up
  function viopDec(asset, quote, v) {
    const a = Math.abs(Number(v));
    if (a < 1) return 4;
    if (VIOP_FX4.has(asset)) return 4;
    if (VIOP_FX3.has(asset)) return 3;
    if (quote === 'puan' || quote === 'oran') return a >= 1000 ? 0 : 2;
    return a >= 1000 ? 1 : 2;
  }
  function viopPrice(asset, quote, v, unit = true) {
    if (viopBlank(v)) return '–';
    const s = viopNum(v, viopDec(asset, quote, v));
    if (!unit) return s;
    return quote === 'TL' ? `${s} ₺` : quote === 'USD' ? `$${s}` : quote === 'oran' ? `%${s}` : s;
  }
  // "13.893 × 10 TL", "320,55 × 100 pay", "51,974 × 1.000 dolar": the settlement price times what one contract holds
  function viopSizeText(row) {
    if (!row || viopBlank(row.size)) return '';
    const size = Number(row.size);
    const n = viopNum(size, Number.isInteger(size) ? 0 : Number.isInteger(size * 10) ? 1 : 2);
    const unit = row.quote === 'puan' ? 'TL' : row.grp === 'pay' ? 'pay' : VIOP_UNIT[row.asset] || '';
    return `${viopPrice(row.asset, row.quote, row.near_settle, false)} × ${n}${unit ? ` ${unit}` : ''}`;
  }
  // what the price and the open interest did together; says what happened, never which side bought
  function viopOiRead(chg, oiChange) {
    const c = Number(chg), o = Number(oiChange);
    if (viopBlank(chg) || viopBlank(oiChange) || c === 0 || o === 0) return '';
    if (c > 0) return o > 0 ? 'Fiyat yükselirken yeni pozisyon açıldı' : 'Fiyat yükselirken pozisyon kapatıldı';
    return o > 0 ? 'Fiyat düşerken yeni pozisyon açıldı' : 'Fiyat düşerken pozisyon kapatıldı';
  }
  function viopPc(a) {
    if (!a || !(Number(a.opt_series) > 0)) return 'opsiyonu yok';
    if (viopBlank(a.pc_oi)) return 'oran için açık pozisyon az';
    return viopNum(a.pc_oi, 2);
  }
  // put open interest over call open interest with the pipeline's floors (viop.PC_OI_SIDE, PC_OI_TOTAL): both sides at
  // least 100 contracts and together at least 1.000, else null
  const VIOP_PC_SIDE = 100, VIOP_PC_TOTAL = 1000;
  function viopPcOi(callOi, putOi) {
    const c = Number(callOi) || 0, p = Number(putOi) || 0;
    return c >= VIOP_PC_SIDE && p >= VIOP_PC_SIDE && c + p >= VIOP_PC_TOTAL ? p / c : null;
  }
  // the option chain's summary: the chosen expiry's call and put open interest and the ratio of those two numbers; the
  // underlying's ratio over every expiry follows, said so, when it has more than one expiry
  function viopChainSum(e, a, many) {
    const r = viopPcOi(e?.call_oi, e?.put_oi);
    const all = many && a && !viopBlank(a.pc_oi) ? ` (tüm vadelerde ${viopNum(a.pc_oi, 2)})` : '';
    return `Alım AP ${viopNum(e?.call_oi ?? 0, 0)} · satım AP ${viopNum(e?.put_oi ?? 0, 0)} · satım/alım ${r === null ? 'oranı için açık pozisyon az' : viopNum(r, 2)}${all}`;
  }
  // one contract's notional and the initial margin at the dated Takasbank rate; per1 = a 1 % move as a share of the margin
  function viopLeverage(settle, size, rate) {
    const notional = Number(settle) * Number(size);
    return { notional, margin: Math.round((notional * rate) / 100) * 100, ratePct: Math.round(rate * 100), per1: Math.round(1 / rate) };
  }
  // the hand-kept margin rate, if it is still recent enough to print a TL figure from it (else null)
  function viopMarginRate(margin, today, maxDays = VIOP_MARGIN_DAYS) {
    const a = Date.parse(`${String(margin?.asof || '').slice(0, 10)}T00:00:00Z`), b = Date.parse(`${String(today || '').slice(0, 10)}T00:00:00Z`);
    if (!Number.isFinite(a) || !Number.isFinite(b) || !(margin.rate > 0)) return null;
    const age = (b - a) / 864e5;
    return age >= 0 && age <= maxDays ? margin.rate : null;
  }
  // at least two weekdays strictly between the last session and today: bulletins are missing (or there were holidays)
  function viopStale(asOf, today) {
    const day = (s) => {
      const iso = s instanceof Date ? `${s.getFullYear()}-${String(s.getMonth() + 1).padStart(2, '0')}-${String(s.getDate()).padStart(2, '0')}` : String(s || '').slice(0, 10);
      const t = Date.parse(`${iso}T00:00:00Z`);
      return Number.isFinite(t) ? t : null;
    };
    const a = day(asOf), b = day(today);
    if (a === null || b === null) return false;
    let n = 0;
    for (let t = a + 864e5; t < b; t += 864e5) {
      const w = new Date(t).getUTCDay();
      if (w !== 0 && w !== 6 && ++n >= 2) return true;
    }
    return false;
  }
  function viopGroups(assets) {
    const list = Array.isArray(assets) ? assets : [];
    const by = new Map(list.map((a) => [a.asset, a]));
    const n = (x) => Number(x) || 0;
    const pick = (keys) => keys.filter((k) => by.has(k)).map((k) => by.get(k));
    return {
      main: pick(VIOP_MAIN),
      tiles: pick(VIOP_TILES),
      stocks: list.filter((a) => a.grp === 'pay').sort((x, y) => n(y.fut_value_tl) - n(x.fut_value_tl)),
      others: list.filter((a) => a.grp !== 'pay' && !VIOP_MAIN.includes(a.asset))
        .sort((x, y) => n(y.fut_value_tl) - n(x.fut_value_tl) || n(y.fut_oi) - n(x.fut_oi)),
      options: list.filter((a) => n(a.opt_series) > 0).sort((x, y) => n(y.call_oi) + n(y.put_oi) - (n(x.call_oi) + n(x.put_oi))),
    };
  }
  // one underlying's standard expiries, nearest first, as points of a curve
  function viopCurve(points) {
    return (Array.isArray(points) ? points : []).slice().sort((x, y) => String(x.expiry).localeCompare(String(y.expiry)))
      .map((p) => ({ label: p.contract_month ? viopMonthShort(p.contract_month) : viopDay(p.expiry), settle: p.settle, days: p.days,
        carry: p.carry ?? null, cal_carry: p.cal_carry ?? null, traded: Number(p.volume) > 0, code: p.code,
        month: p.contract_month ?? null, expiry: p.expiry, chg: p.chg ?? null, volume: p.volume, oi: p.oi, oi_change: p.oi_change }));
  }
  // the history's rows as objects (the API sends columns and rows, oldest first)
  function viopRows(history) {
    const cols = (history && history.columns) || VIOP_HCOLS;
    return ((history && history.rows) || []).map((r) => (Array.isArray(r) ? Object.fromEntries(cols.map((c, i) => [c, r[i]])) : r));
  }
  // The nearest contract's own daily changes chained from 100: a roll takes the new contract's own change, so the
  // index has no roll jump. Rows: the history's rows (arrays in `columns` order, or objects).
  function viopIndex(rows, columns = VIOP_HCOLS) {
    let v = 100;
    return viopRows({ columns, rows }).map((r, i) => {
      if (i > 0) v *= 1 + (Number(r.near_chg) || 0);
      return { date: r.date, value: v };
    });
  }
  function viopRange(rows, r) {
    const n = { '3a': 63, '6a': 126, '1y': 252 }[r];
    const list = Array.isArray(rows) ? rows : [];
    return n ? list.slice(-n) : list.slice();
  }
  // an expiry's strikes, the one nearest the underlying's price marked (ties: the lower strike)
  function viopChainRows(expiry, ref) {
    const strikes = (expiry && expiry.strikes) || [];
    let best = -1;
    if (!viopBlank(ref)) {
      strikes.forEach((s, i) => {
        if (best < 0) { best = i; return; }
        const d = Math.abs(s.strike - ref), b = Math.abs(strikes[best].strike - ref);
        if (d < b || (d === b && s.strike < strikes[best].strike)) best = i;
      });
    }
    return strikes.map((s, i) => ({ ...s, hl: i === best }));
  }
  // a table's rows by one column (or a function of the row); empty values last whichever way
  function viopSort(rows, key, dir = -1) {
    const get = typeof key === 'function' ? key : (r) => r[key];
    const blank = (x) => x === null || x === undefined || x === '' || (typeof x === 'number' && !Number.isFinite(x));
    return (Array.isArray(rows) ? rows : []).slice().sort((a, b) => {
      const x = get(a), y = get(b);
      if (blank(x) || blank(y)) return blank(x) - blank(y);
      if (typeof x === 'string' || typeof y === 'string') return String(x).localeCompare(String(y), 'tr') * dir;
      return (x - y) * dir;
    });
  }
  // ---- end pure ----

  // ------------------------------------------------------------------ texts (every user-visible sentence of the page)
  const T_HONEST = "<b>Gün sonu verisi.</b> Rakamlar Borsa İstanbul'un her işlem günü akşam (yaklaşık 20:00'de) yayımladığı VİOP günlük bülteninden gelir; seans içinde değişmez, canlı fiyat değildir. FinSent bülteni iş günleri 20:25'te alır. Vadeli işlemler ve opsiyonlar kaldıraçlıdır; vadelide ve opsiyon satışında zarar yatırılan teminatı aşabilir.";
  const T_STALE = (asOf) => `Son bülten ${fdate(asOf)} tarihli. Arada tatil yoksa sonraki bültenler henüz alınamadı.`;
  const T_NOTREADY = "VİOP verisi henüz yüklenmedi. Borsa İstanbul'un akşam bülteni alınınca (iş günleri 20:25'ten sonra) dolacak.";
  const T_NOSPOT = 'Bu sözleşme için uygulamada aynı güne ait güvenilir spot fiyat yok';
  // the figures are those of the last session, which is not today on weekends, on holidays and every weekday before 20:25
  const T_UNTRADED = "Bu seansta işlem yok: uzlaşma fiyatı önceki günün ya da Borsa'nın teorik fiyatı";
  const T_UNTRADED_TIP = 'bu seansta işlem yok';
  const T_EXPIRY_DAY = 'bu seansta sona erdi';
  const T_MAIN = "Spota göre fark ve yıllık taşıma faiz farkını ve beklenen temettüyü yansıtır; fiyatın vade sonunda o seviyede olacağını söylemez. Spot fiyatı olmayan sözleşmelerde (BIST Likit Banka, euro, altın, gümüş) taşıma maliyetini vadeler arası fark gösterir. BIST 30'un spotu endeksin gün sonu kapanışıdır (Yahoo Finance).";
  const T_CURVE = 'Her nokta aynı dayanağın başka bir vadedeki sözleşmesidir. Uzak vadenin daha pahalı olması çoğunlukla faiz farkından (taşıma maliyeti) gelir; fiyatın o tarihte o seviyede olacağını söylemez. Soluk noktalarda o gün işlem yoktur.';
  const T_CURVE_USD = 'Dolar/TL vadeli fiyatları TL ile dolar faizi arasındaki farkı yansıtır, kurun geleceği için tahmin değildir. Spot kur akşam 18:50 civarındaki değerdir; uzlaşma fiyatı 18:00–18:10 işlemlerinden çıkar, aradaki saat farkı küçük bir sapma yaratabilir.';
  const T_STOCKS = 'Spota göre fark, yakın vade uzlaşma fiyatının hissenin aynı günkü kapanışından yüzde farkıdır; faizi ve beklenen temettüyü içerir. Nakit temettüde sözleşme uyarlanmaz, bu yüzden temettü öncesinde vadeli fiyat hissenin altında kalabilir. İşlem hacmi, açık pozisyon ve AP değişimi bütün vadelerin toplamıdır; vade geçişinde yanıltmaz.';
  const T_OTHERS = "Bu sözleşmelerde işlem çok seyrektir; fiyatların çoğu önceki günün ya da Borsa'nın teorik fiyatıdır.";
  const T_OPTIONS = (t) => `VİOP'ta opsiyon işlemi azdır: bu seansta ${num(t.opt_series, 0)} seriden yalnızca ${num(t.opt_traded, 0)} seri işlem gördü. Satım/alım oranı, satım opsiyonlarındaki açık pozisyonun alım opsiyonlarındakine oranıdır; yalnızca iki tarafta da en az 100, toplamda en az 1.000 sözleşme varsa gösterilir. Yüksek oran düşüş beklentisi demek değildir: satım opsiyonu çoğu zaman elde tutulan hisseyi korumak için alınır ve her sözleşmenin bir satıcısı da vardır. “En çok AP”, en yakın vadede en çok açık pozisyonun bulunduğu kullanım fiyatıdır; destek ya da hedef seviyesi değildir.`;
  // the spot clause only when the chart has a spot line, the roll sentence only when the range has a roll
  const T_H_PRICE = (n, spot) => `Çizgi her gün o günkü yakın vadenin uzlaşma fiyatıdır${spot ? '; gri kesikli çizgi dayanağın aynı günkü fiyatıdır' : ''}.`
    + (n ? ` Bu aralıkta yakın vade ${n} kez değişti (işaretli günler): geçiş günündeki sıçrama vadeler arası farktır, fiyat hareketi değildir.` : '');
  const T_H_INDEX = 'Yakın vadenin kendi günlük değişimleri zincirlenir (başlangıç 100). Vade geçişinde yeni sözleşmenin kendi değişimi alınır, bu yüzden geçiş sıçraması yoktur. Teminatın getirisi ve işlem maliyeti dahil değildir.';
  const T_H_CARRY = 'Altın çizgi spota göre yıllık taşıma, gri kesikli çizgi yakın ve sonraki vade arasındaki yıllık farktır; ikisi de faiz farkını ve beklenen temettüyü yansıtır, tahmin değildir. Boş günlerde hesap yapılamadı: vadeye 10 günden az kalmıştı, işlem yoktu ya da güvenilir spot fiyat yoktu.';
  const T_H_OI = 'Bütün vadelerin toplam açık pozisyonu (sözleşme). Vadesi biten sözleşmeler kapandığı için vade sonlarında düşer.';
  const T_CHAIN = 'Yalnızca açık pozisyonu ya da bu seansta işlemi olan seriler listelenir. Fiyatlar bir pay, bir endeks puanı ya da 1 dolar içindir; bir sözleşme 100 pay, endeks puanı × 10 TL ya da 1.000 dolardır. VİOP opsiyonları Avrupa tipidir: yalnızca vade sonunda kullanılır. Opsiyon alan ödediği primi tamamen kaybedebilir; opsiyon satanın zararı aldığı primi çok aşabilir. Yalnızca son seansın zinciri tutulur.';
  const T_CHAIN_USD = 'Dolar/TL opsiyonlarında kullanım fiyatı ve prim 1 dolar içindir (bültende 1.000 dolar için yazılır).';
  const T_CHAIN_FLEX = 'Küçük halkayla işaretli seriler esnektir.';      // a narrow page shows the "esnek" pill as a ring
  const T_ADVICE = 'Bu sayfa bilgi amaçlıdır; alım-satım önerisi ya da yatırım tavsiyesi değildir.';
  const T_LEVERAGE = (L, settle, size) => `Vadeli işlemler kaldıraçlıdır. Son uzlaşma fiyatıyla bir BIST 30 sözleşmesi ${num(L.notional, 0)} TL'lik endeks tutarını temsil eder (${num(settle, 0)} × ${num(size, 0)} TL). Başlangıç teminatı bunun yalnızca bir bölümüdür: Takasbank'ın ${fdate(VIOP_MARGIN.asof)} tarihli parametresiyle yaklaşık %${L.ratePct}, yani yaklaşık ${num(L.margin, 0)} TL. Bu durumda endeksteki %1'lik bir hareket, yatırılan teminata oranla yaklaşık %${L.per1} kâr ya da zarar demektir. Zarar yatırılan teminatı aşabilir; aracı kurumlar daha yüksek teminat isteyebilir.`;
  // when the hand-kept rate is too old to print: the lesson without a figure that may be wrong
  const T_LEVERAGE_OLD = "Vadeli işlemler kaldıraçlıdır. Başlangıç teminatı sözleşme tutarının yalnızca bir bölümüdür; güncel oranı Takasbank'tan ve aracı kurumunuzdan öğrenin. Zarar yatırılan teminatı aşabilir.";
  const sourceLink = (source) => `<a href="${esc(source.url)}" target="_blank" rel="noopener" style="color:var(--accent-text)">${esc(source.name)}</a>`;
  const T_SOURCE = (source, day, updated) => `Kaynak: ${sourceLink(source)} · ${fdate(day)} seansı · güncellendi ${fdate(updated, true)}. Veriler kişisel araştırma için gösterilir; toplu olarak dışa aktarılmaz.`;
  const T_CARD = (a, asOf) => `Gün sonu verisi (${fdate(asOf)} seansı).${a.size ? ` Bir sözleşme ${esc(viopSizeText(a).replace(/^.*× /, ''))}${a.notional_tl ? `; son uzlaşma fiyatıyla yaklaşık ${money(a.notional_tl)}` : ''}.` : ''} Vadeli işlemler kaldıraçlıdır; zarar yatırılan teminatı aşabilir. Yatırım tavsiyesi değildir.`;
  const GLOSSARY = [
    ['Vadeli sözleşme', 'İleri bir tarihte, bugünden belirlenen fiyattan alma ya da satma yükümlülüğü. Bir pay vadelisi 100 pay, BIST 30 vadelisi endeks puanı × 10 TL, dolar/TL vadelisi 1.000 dolardır.'],
    ['Uzlaşma fiyatı', "Gün sonunda kâr-zararın ve teminatın hesaplandığı resmî fiyat. Seansın son 10 dakikasındaki işlemlerin ağırlıklı ortalamasıdır; işlem olmayan sözleşmede önceki günün fiyatı ya da Borsa'nın teorik fiyatıdır."],
    ['Vade ve yakın vade', 'Vade, sözleşmenin sona erdiği gündür. Yakın vade, en erken sona erecek standart sözleşmedir; işlemlerin çoğu ondadır.'],
    ['Açık pozisyon (AP)', 'Gün sonunda kapatılmamış sözleşme sayısı. Her sözleşmenin bir alıcısı ve bir satıcısı vardır; artması yeni pozisyon açıldığını gösterir, kimin alıcı kimin satıcı olduğunu göstermez.'],
    ['Spota göre fark', 'Vadeli fiyatın, dayanağın aynı günkü fiyatından yüzde farkı. Faizden, beklenen temettüden ve iki fiyatın oluştuğu saatlerin farkından oluşur; bir fiyat tahmini değildir.'],
    ['Yıllık taşıma', 'Spota göre farkın vadeye kalan güne bölünüp bir yıla çevrilmiş hâli (basit faiz). Piyasanın kullandığı yaklaşık faizi gösterir; vadeye 10 günden az kalınca gösterilmez.'],
    ['Vadeler arası yıllık fark', 'İki vadenin uzlaşma fiyatları arasındaki farkın yıllık hâli. Spot fiyat gerektirmez; spot fiyatı olmayan sözleşmelerde taşıma maliyetini bu gösterir.'],
    ['Vade geçişi', 'Yakın vade dolunca sürekli seri bir sonraki vadeye geçer; geçiş günündeki sıçrama vadeler arası farktır, fiyat hareketi değildir.'],
    ['Esnek sözleşme', 'Vadesi ve kullanım fiyatı yatırımcının isteğiyle açılan standart dışı seri; işlemi seyrektir.'],
    ['Uyarlanmış sözleşme', 'Bedelsiz ya da bedelli sermaye artırımı gibi bir şirket işleminden sonra açık pozisyonların taşındığı, büyüklüğü değişmiş sözleşme. Bunlarda spota göre fark hesaplanmaz.'],
    ['Opsiyon', "Alım opsiyonu vade sonunda dayanağı kullanım fiyatından alma, satım opsiyonu satma hakkıdır; prim bu hakkın bedelidir. VİOP'taki opsiyonlar Avrupa tipidir."],
    ['Fiyat ve açık pozisyon birlikte', 'Fiyat yükselirken açık pozisyon artıyorsa yükselişte yeni pozisyonlar açılmış, azalıyorsa pozisyonlar kapatılmıştır; düşüşte de aynı okuma geçerlidir. Bu eşleşme olanı anlatır, olacak olanı söylemez.'],
  ];
  const LIMITS = [
    'Gün sonu verisidir: seans içi fiyat yoktur, veriler her işlem günü akşamı bir kez güncellenir.',
    'Akşam seansında (19:00–23:00) yapılan işlemler bir sonraki işlem gününe sayılır.',
    "İşlemi olmayan sözleşmelerin uzlaşma fiyatı gerçek bir işlemden değil, önceki günden ya da Borsa'nın teorik hesabından gelir; bu yüzden onlarla fark ve oran hesaplanmaz.",
    "Spota göre fark yalnızca paylarda (aynı günün kapanışı), BIST 30'da (endeksin kapanışı, Yahoo Finance) ve dolar/TL'de (akşam 18:50 civarındaki kur) hesaplanır. Altında spot karşılaştırması yapılmaz: uygulamadaki ons fiyatları da vadeli kontrattır.",
    'Pay vadelilerinde spota göre fark, sayfanın veri toplamaya başladığı günden itibaren vardır; daha eski günlerin kapanışları bölünme ve bedelsizlere göre düzeltildiği için kullanılmaz.',
    'Opsiyonlarda yalnızca son seansın zinciri tutulur; geçmiş için dayanak bazında toplamlar vardır.',
  ];
  // every table head's title (several heads share one text)
  const HELP = {
    'Uzlaşma': 'Gün sonunda kâr-zararın ve teminatın hesaplandığı resmî fiyat',
    'Değişim': 'Uzlaşma fiyatının önceki seansın uzlaşma fiyatına göre değişimi',
    'Kalan gün': 'Vadeye kalan takvim günü',
    'Spota göre fark': 'Vadeli fiyatın dayanağın aynı günkü fiyatından yüzde farkı',
    'Yıllık': 'Spota göre farkın bir yıla çevrilmiş hâli (basit faiz); vadeye 10 günden az kalınca gösterilmez',
    'Vadeler arası (yıllık)': 'Yakın vade ile sonraki vade arasındaki farkın yıllık hâli; spot fiyat gerektirmez',
    'Yakın vadeye göre yıllık': 'Bu vadenin yakın vadeye göre farkının yıllık hâli',
    'İşlem hacmi': 'İşlem gören tutar, TL; ana tablolarda bütün vadelerin toplamı',
    'İşlem (adet)': 'İşlem gören sözleşme sayısı',
    'Açık pozisyon': 'Gün sonunda kapatılmamış sözleşme sayısı',
    'AP değişimi': 'Açık pozisyonun önceki seansa göre değişimi',
    'Kapanış': 'Hissenin aynı günkü kapanış fiyatı',
    'Gün içi aralık': 'Emir defterinde oluşan en düşük ve en yüksek fiyat',
    'Satım/alım AP': 'Satım opsiyonlarındaki açık pozisyonun alım opsiyonlarındakine oranı',
    'En çok AP': 'En yakın vadede en çok açık pozisyonun bulunduğu kullanım fiyatı; destek ya da hedef seviyesi değildir',
    'Prim hacmi': 'Bu seansta opsiyonlar için ödenen prim, TL',
    'Kullanım fiyatı': 'Opsiyonun dayanağı alma ya da satma hakkı verdiği fiyat',
  };
  const HELP_AS = { 'Spota göre yıllık': 'Yıllık', 'En çok AP: alım': 'En çok AP', 'En çok AP: satım': 'En çok AP', 'Açık poz.': 'Açık pozisyon', 'İşlem': 'İşlem (adet)' };
  const help = (label) => HELP[label] || HELP[HELP_AS[label]] || '';
  // the asset page's futures table: [label, class, right-aligned]. Its last column is each contract against the nearest
  // (pipeline viop.derive's cal_carry of a futures row), so from the third expiry on it is not "near → next".
  const FUT_COLS = [['Sözleşme', '', false], ['Vade', 'vp-wide'], ['Kalan gün'], ['Uzlaşma'], ['Değişim'], ['Gün içi aralık', 'vp-wide'], ['İşlem (adet)', 'vp-wide'],
    ['İşlem hacmi'], ['Açık pozisyon'], ['AP değişimi'], ['Spota göre fark'], ['Yıllık'], ['Yakın vadeye göre yıllık', 'vp-wide']];
  // #/viop/opsiyon's table: [key, label, class, numeric]. On a narrow page the name, both open interests and their ratio
  // stay; the rest leaves (app.css .vp-wide).
  const OPT_COLS = [['name', 'Dayanak', '', false], ['opt_traded', 'İşlem gören seri', 'vp-wide'], ['call_volume', 'Alım (adet)', 'vp-wide'],
    ['put_volume', 'Satım (adet)', 'vp-wide'], ['call_oi', 'Alım AP'], ['put_oi', 'Satım AP'], ['pc_oi', 'Satım/alım AP'],
    ['call_top_strike', 'En çok AP: alım', 'vp-wide'], ['put_top_strike', 'En çok AP: satım', 'vp-wide'], ['opt_premium_tl', 'Prim hacmi', 'vp-wide']];

  // ------------------------------------------------------------------ small pieces
  const none = (v) => v === null || v === undefined || v === '' || Number.isNaN(Number(v));
  const price = (a, v, unit = true) => viopPrice(a.asset, a.quote, v, unit);
  const chgOr = (v) => (none(v) ? '–' : chg(v));
  const signed = (v) => (none(v) ? '–' : `<span class="${dirCls(v)}">${v > 0 ? '+' : ''}${num(v, 0)}</span>`);
  const empty = (t) => `<div class="empty">${t}</div>`;
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const nearRow = (a) => ({ contract_month: a.near_month, expiry: a.near_expiry, flex: false, adj: 0 });
  const spotTitle = (a) => (none(a.spot) ? T_NOSPOT : `Spot: ${price(a, a.spot)} (${VIOP_SPOT_SRC[a.spot_src] || ''})`);
  // a contract's name cell: "BIST 30 · Aralık 2026" on one line; on a narrow page the name above the rest (app.css .vp-name)
  const nameCell = (a) => {
    const full = a.near_month || a.near_expiry ? viopContract(nearRow(a), a.name) : a.name, rest = full.slice(String(a.name).length + 3);
    return `<td class="vp-name"><b>${esc(a.name)}</b>${rest ? `<span class="vp-sep"> · </span><span class="vp-when">${esc(rest)}</span>` : ''}</td>`;
  };
  const go = (asset) => ` style="cursor:pointer" onclick="location.hash='#/viop/${esc(asset)}'"`;
  // a table head: [label, class, right-aligned]; its title is the term's help text
  const thead = (cols) => `<tr>${cols.map(([label, cls = '', right = true]) => `<th${cls ? ` class="${cls}"` : ''}${help(label) ? ` title="${esc(help(label))}"` : ''}${right ? ' style="text-align:right"' : ''}>${label}</th>`).join('')}</tr>`;
  // a sortable head: [key, label, class, numeric]; one line, two on a narrow page (app.css th.vp-sh)
  const sortHead = (cols, sort) => `<tr>${cols.map(([k, label, cls = '', n = true]) => `<th data-k="${k}" class="vp-sh${cls ? ` ${cls}` : ''}" title="${esc(help(label) || 'Sıralamak için tıkla')}" style="cursor:pointer${n ? ';text-align:right' : ''}">${label}${sort.key === k ? (sort.dir < 0 ? ' ↓' : ' ↑') : ''}</th>`).join('')}</tr>`;
  const bindSort = (box, sort, redraw, textKeys = []) => $$('th[data-k]', box).forEach((th) => (th.onclick = () => {
    const k = th.dataset.k;
    if (sort.key === k) sort.dir = -sort.dir; else { sort.key = k; sort.dir = textKeys.includes(k) ? 1 : -1; }
    redraw();
  }));
  const tickNum = (v) => num(v, Math.abs(v) >= 1000 ? 0 : Math.abs(v) >= 100 ? 1 : 2);
  const tickCount = (v) => { const a = Math.abs(v); return a >= 1e6 ? `${num(v / 1e6, 1)} mn` : a >= 1e3 ? `${num(v / 1e3, 0)} bin` : num(v, 0); };

  // The last /api/viop answer, for a few minutes: the two tabs, the underlying pages and the stock card read the same one.
  let kept = null;
  function overview() {
    if (kept && Date.now() - kept.at < 180e3) return kept.p;
    const p = api('/viop');
    kept = { at: Date.now(), p };
    p.catch(() => { if (kept && kept.p === p) kept = null; });
    return p;
  }

  // ------------------------------------------------------------------ the guide: terms, limits, leverage, source
  function guideHtml(d, xu030Row) {
    const xu = xu030Row;
    const rate = viopMarginRate(VIOP_MARGIN, todayIso());
    const L = rate && xu && !none(xu.near_settle) && Number(xu.near_settle) > 0 && !none(xu.size) ? viopLeverage(xu.near_settle, xu.size, rate) : null;
    const day = d.last_day || d.as_of, updated = d.updated_at || (d.asset && d.asset.updated_at);
    return `<div class="grid g-2" style="margin-top:16px">
      <div class="card reveal" style="animation-delay:.2s"><div class="card-head"><h2>Nasıl okunmalı?</h2><span class="hint">terimler</span></div>
        <dl class="kv vp-gloss">${GLOSSARY.map(([t, x]) => `<dt>${t}</dt><dd>${x}</dd>`).join('')}</dl></div>
      <div class="card reveal" style="animation-delay:.24s"><div class="card-head"><h2>Sınırları</h2><span class="hint">okumadan güvenme</span></div>
        <ul class="clean">${LIMITS.map((x) => `<li>${x}</li>`).join('')}</ul>
        ${L ? `<p class="note" style="margin:12px 0 0">${T_LEVERAGE(L, xu.near_settle, xu.size)}</p>` : xu && !rate ? `<p class="note" style="margin:12px 0 0">${T_LEVERAGE_OLD}</p>` : ''}
        ${d.risk ? `<p class="note" style="margin:10px 0 0">${esc(d.risk)}</p>` : ''}
        <p class="note" style="margin:10px 0 0">${T_ADVICE}</p>
        ${d.source ? `<p class="note" style="margin:10px 0 0">${T_SOURCE(d.source, day, updated)}</p>` : ''}</div>
    </div>`;
  }
  const honest = (asOf) => `${viopStale(asOf, todayIso()) ? `<div class="fresh-stale reveal">${T_STALE(asOf)}</div>` : ''}<div class="gfc-honest reveal">${T_HONEST}</div>`;

  // ------------------------------------------------------------------ #/viop and #/viop/opsiyon: the market
  const head = (tab) => `<div class="page-head"><div><h1>VİOP</h1><div class="sub" id="vp-sub">Vadeli işlem ve opsiyon piyasası · gün sonu verisi</div></div>
    <div class="seg" id="vp-tabs"><button class="${tab ? '' : 'on'}" data-t="">Vadeli</button><button class="${tab ? 'on' : ''}" data-t="opsiyon">Opsiyon</button></div></div>`;

  async function pageMarket(v, tab) {
    v.innerHTML = `${head(tab)}<div id="vp-body">${skel(64)}<div class="tiles" style="margin-top:16px">${'<div class="tile"><div class="skeleton" style="height:76px"></div></div>'.repeat(5)}</div>
      <div class="card" style="margin-top:16px">${skel(320)}</div></div>`;
    $$('#vp-tabs button').forEach((b) => (b.onclick = () => { const h = b.dataset.t ? '#/viop/opsiyon' : '#/viop'; if (location.hash !== h) location.hash = h; }));
    const page = Live.page;
    let d;
    try { d = await overview(); } catch (e) {
      if (page !== Live.page) return;
      $('#vp-body').innerHTML = `<div class="card">${empty(esc(e.message))}</div>`;
      $('#asof').textContent = '';
      return;
    }
    if (page !== Live.page) return;            // the answer came after the user had left the page
    if (!d.ready) { $('#vp-body').innerHTML = `<div class="card">${empty(T_NOTREADY)}</div>`; $('#asof').textContent = ''; return; }
    $('#asof').textContent = `VİOP: ${fdate(d.as_of)} seansı`;
    $('#vp-sub').textContent = `Vadeli işlem ve opsiyon piyasası · ${fdate(d.as_of)} seansı · gün sonu verisi`;
    const g = viopGroups(d.assets);
    const xu = g.main.find((a) => a.asset === 'XU030') || null;
    $('#vp-body').innerHTML = honest(d.as_of) + (tab ? optionsHtml(d, g) : futuresHtml(d, g)) + guideHtml(d, xu);
    if (tab) wireOptions(g);
    else wireFutures(d, g);
  }

  const nowrap = (s) => `<span style="white-space:nowrap">${s}</span>`;      // a figure and its unit stay on one line
  const tileHtml = (a) => {
    const second = !none(a.basis) ? `spota göre ${nowrap(pct(a.basis))} · ${nowrap(`yıllık ${pct(a.carry, 1, false)}`)}`
      : !none(a.cal_carry) ? `vadeler arası ${nowrap(`yıllık ${pct(a.cal_carry, 1, false)}`)}` : '';
    return `<a class="tile" href="#/viop/${esc(a.asset)}" title="${esc(viopContract(nearRow(a), a.name))}">
      <div class="t-top"><span class="muted small">${esc(a.name)} · ${viopWhen(a.near_month, a.near_expiry)}</span></div>
      <div class="t-val num">${price(a, a.near_settle)}</div>
      <div class="t-bot"><span class="small">${chgOr(a.near_chg)} · ${num(a.near_days, 0)} gün</span></div>
      <div class="t-bot muted small"><span>${second}</span></div></a>`;
  };

  function futuresHtml(d, g) {
    const t = d.totals || {};
    const curveKeys = VIOP_CURVES.filter((k) => (d.curves?.[k] || []).length);
    return `<div class="tiles reveal" style="margin-top:16px;animation-delay:.03s">${g.tiles.map(tileHtml).join('')}
        <div class="tile"><div class="t-top"><span class="muted small">Günün işlem hacmi</span></div><div class="t-val num">${money(t.fut_value_tl)}</div>
          <div class="t-bot"><span class="muted small">vadeli · opsiyon primi ${nowrap(money(t.opt_premium_tl))}</span></div></div></div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.06s"><div class="card-head" style="flex-wrap:wrap"><h2>Ana sözleşmeler: piyasa neyi fiyatlıyor?</h2><span class="hint">yakın vade · uzlaşma fiyatı</span></div>
        ${mainTable(g.main)}<p class="note" style="margin:12px 0 0">${T_MAIN}</p></div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.09s"><div class="card-head" style="flex-wrap:wrap"><h2>Vade eğrisi: uzak vadeler neden pahalı?</h2><span class="hint" id="vp-curve-hint"></span></div>
        ${curveKeys.length ? `<div class="seg" id="vp-curve-seg" style="margin-bottom:12px">${curveKeys.map((k) => `<button data-k="${k}">${esc(curveName(d, k))}</button>`).join('')}</div>
          <div id="vp-curve-body"></div><p class="note" id="vp-curve-note" style="margin:12px 0 0"></p>` : empty('Bu dayanakta karşılaştırılacak ikinci vade yok.')}</div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.12s"><div class="card-head" style="flex-wrap:wrap"><h2>Pay vadelileri</h2><span class="hint">${num(g.stocks.length, 0)} hisse · yakın vade · işlem hacmine göre</span></div>
        <div class="toolbar" style="margin-bottom:12px"><input class="field" type="search" id="vp-stock-q" placeholder="Hisse ara" autocomplete="off" spellcheck="false"></div>
        <div id="vp-stocks"></div><p class="note" style="margin:12px 0 0">${T_STOCKS}</p></div>
      ${g.others.length ? `<details class="card reveal vp-more" style="margin-top:16px;animation-delay:.15s"><summary><h2>Diğer sözleşmeler (${num(g.others.length, 0)}): endeksler, çapraz kurlar, metaller, elektrik, faiz, tahvil</h2></summary>
        ${othersTable(g.others)}<p class="note" style="margin:12px 0 0">${T_OTHERS}</p></details>` : ''}`;
  }

  function mainTable(list) {
    if (!list.length) return empty('Bu seansta ana sözleşme yok.');
    const cols = [['Sözleşme', '', false], ['Kalan gün', 'vp-wide'], ['Uzlaşma'], ['Değişim'], ['Spota göre fark'], ['Yıllık'], ['Vadeler arası (yıllık)', 'vp-wide'],
      ['İşlem hacmi'], ['Açık pozisyon'], ['AP değişimi']];
    return `<div class="tbl-wrap"><table class="tbl wt wl">${thead(cols)}${list.map((a) => `<tr${go(a.asset)}>
      ${nameCell(a)}<td class="num vp-wide">${num(a.near_days, 0)}</td>
      <td class="num">${price(a, a.near_settle)}</td><td class="num">${chgOr(a.near_chg)}</td>
      <td class="num" title="${esc(spotTitle(a))}">${pct(a.basis)}</td><td class="num">${pct(a.carry, 1, false)}</td><td class="num vp-wide">${pct(a.cal_carry, 1, false)}</td>
      <td class="num">${money(a.fut_value_tl)}</td><td class="num">${num(a.fut_oi, 0)}</td><td class="num">${signed(a.fut_oi_change)}</td></tr>`).join('')}</table></div>`;
  }

  function othersTable(list) {
    const cols = [['Sözleşme', '', false], ['Uzlaşma'], ['Değişim'], ['İşlem hacmi'], ['Açık pozisyon']];
    return `<div class="tbl-wrap" style="margin-top:14px"><table class="tbl wt wl">${thead(cols)}${list.map((a) => `<tr${go(a.asset)}>
      ${nameCell(a)}<td class="num">${price(a, a.near_settle)}</td>
      <td class="num">${chgOr(a.near_chg)}</td><td class="num">${money(a.fut_value_tl)}</td><td class="num">${num(a.fut_oi, 0)}</td></tr>`).join('')}</table></div>`;
  }

  const CURVE_NAME = { USDTRY: 'Dolar/TL', XU030: 'BIST 30', XAUTRY: 'Gram altın', XAUUSD: 'Ons altın', XAGUSD: 'Ons gümüş' };
  const curveName = (d, k) => (d.assets || []).find((a) => a.asset === k)?.name || CURVE_NAME[k] || k;

  function drawCurve(d, key) {
    const a = (d.assets || []).find((x) => x.asset === key) || { asset: key, quote: key === 'XU030' ? 'puan' : /USD$/.test(key) ? 'USD' : 'TL' };
    const pts = viopCurve(d.curves[key]);
    $$('#vp-curve-seg button').forEach((b) => b.classList.toggle('on', b.dataset.k === key));
    $('#vp-curve-hint').textContent = `${num(pts.length, 0)} vade · uzlaşma fiyatı`;
    $('#vp-curve-note').textContent = T_CURVE + (key === 'USDTRY' ? ` ${T_CURVE_USD}` : '');
    if (pts.length < 2) { $('#vp-curve-body').innerHTML = empty('Bu dayanakta karşılaştırılacak ikinci vade yok.'); return; }
    const cols = [['Vade', '', false], ['Kalan gün'], ['Uzlaşma'], ['Değişim'], ['Spota göre yıllık'], ['Yakın vadeye göre yıllık'], ['İşlem (adet)'], ['Açık pozisyon'], ['AP değişimi']];
    $('#vp-curve-body').innerHTML = `<div class="chart-fill" style="min-height:300px"><canvas id="vp-curve"></canvas></div>
      <div class="tbl-wrap" style="margin-top:14px"><table class="tbl wt wl">${thead(cols)}${pts.map((p) => `<tr${p.traded ? '' : ` class="vp-dim" title="${esc(T_UNTRADED)}"`}>
        <td style="white-space:nowrap">${p.month ? viopMonth(p.month) : viopDay(p.expiry)}</td><td class="num">${num(p.days, 0)}</td><td class="num">${price(a, p.settle)}</td>
        <td class="num">${chgOr(p.chg)}</td><td class="num">${pct(p.carry, 1, false)}</td><td class="num">${pct(p.cal_carry, 1, false)}</td>
        <td class="num">${num(p.volume, 0)}</td><td class="num">${num(p.oi, 0)}</td><td class="num">${signed(p.oi_change)}</td></tr>`).join('')}</table></div>`;
    const acc = css('--accent'), dim = '#6e6d68';
    const el = document.getElementById('vp-curve');
    const tip = (p) => `Uzlaşma ${price(a, p.settle)} · ${num(p.days, 0)} gün`
      + (!p.traded ? ` · ${T_UNTRADED_TIP}`
        : `${none(p.carry) ? '' : ` · spota göre yıllık ${pct(p.carry, 1, false)}`}${none(p.cal_carry) ? '' : ` · yakın vadeye göre yıllık ${pct(p.cal_carry, 1, false)}`}`);
    chart('vp-curve', {
      type: 'line',
      data: { labels: pts.map((p) => p.label), datasets: [{ data: pts.map((p) => p.settle), borderColor: acc, backgroundColor: acc, borderWidth: 2, tension: 0,
        pointRadius: 3, pointHoverRadius: 5, pointBackgroundColor: pts.map((p) => (p.traded ? acc : dim)), pointBorderColor: pts.map((p) => (p.traded ? acc : dim)) }] },
      options: { maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
        onResize: (c, size) => { c.options.scales.x.ticks.maxTicksLimit = xTicks(size.width, 8); },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (c) => tip(pts[c.dataIndex]) } } },
        scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: xTicks(el?.parentElement?.clientWidth || 0, 8), maxRotation: 0 } },
          y: { position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, ticks: { maxTicksLimit: 5, callback: tickNum } } } },
    });
  }

  function wireFutures(d, g) {
    const curveKeys = VIOP_CURVES.filter((k) => (d.curves?.[k] || []).length);
    if (curveKeys.length) {
      drawCurve(d, curveKeys.includes('USDTRY') ? 'USDTRY' : curveKeys[0]);
      $('#vp-curve-seg').onclick = (e) => { const b = e.target.closest('button[data-k]'); if (b && !b.classList.contains('on')) drawCurve(d, b.dataset.k); };
    }
    // the stock futures: filter, sort, the first 15 or all
    const st = { sort: { key: 'fut_value_tl', dir: -1 }, all: false };
    const COLS = [['asset', 'Hisse', '', false], ['near_settle', 'Uzlaşma'], ['near_chg', 'Değişim'], ['spot', 'Kapanış', 'vp-wide'], ['basis', 'Spota göre fark'],
      ['carry', 'Yıllık', 'vp-wide'], ['fut_value_tl', 'İşlem hacmi'], ['fut_oi', 'Açık pozisyon'], ['fut_oi_change', 'AP değişimi'], ['pc_oi', 'Satım/alım AP', 'vp-wide']];
    const box = $('#vp-stocks');
    const table = () => {
      const q = foldTr($('#vp-stock-q').value.trim()).toUpperCase();
      const list = viopSort(g.stocks.filter((a) => !q || a.asset.includes(q)), st.sort.key, st.sort.dir);
      const shown = q || st.all ? list : list.slice(0, 15);
      box.innerHTML = `<div class="tbl-wrap"><table class="tbl wt wl">${sortHead(COLS, st.sort)}${shown.map((a) => `<tr>
        <td style="white-space:nowrap"><a href="#/viop/${esc(a.asset)}"><b>${esc(a.asset)}</b></a> <a class="muted vp-go" href="#/hisse/${esc(a.asset)}" title="Hisse sayfası">↗</a></td>
        <td class="num">${price(a, a.near_settle)}</td><td class="num">${chgOr(a.near_chg)}</td>
        <td class="num vp-wide">${a.spot_src === 'close' ? price(a, a.spot) : '–'}</td><td class="num" title="${esc(spotTitle(a))}">${pct(a.basis)}</td>
        <td class="num vp-wide">${pct(a.carry, 1, false)}</td><td class="num">${money(a.fut_value_tl)}</td><td class="num">${num(a.fut_oi, 0)}</td>
        <td class="num">${signed(a.fut_oi_change)}</td><td class="num vp-wide"${none(a.pc_oi) ? ` title="${esc(viopPc(a))}"` : ''}>${none(a.pc_oi) ? '–' : viopNum(a.pc_oi, 2)}</td></tr>`).join('')}</table></div>
        ${list.length ? '' : empty('Eşleşen yok')}
        ${!q && list.length > 15 ? `<button class="btn sm" id="vp-stock-more" style="margin-top:10px">${st.all ? "İlk 15'i göster" : `Tümünü göster (${num(list.length, 0)})`}</button>` : ''}`;
      bindSort(box, st.sort, table, ['asset']);
      const more = document.getElementById('vp-stock-more');
      if (more) more.onclick = () => { st.all = !st.all; table(); };
    };
    $('#vp-stock-q').oninput = table;
    table();
  }

  function optionsHtml(d, g) {
    const t = d.totals || {};
    const stat = (l, v, sub) => `<div class="stat"><div class="l">${l}</div><div class="v num">${v}</div><div class="d">${sub}</div></div>`;
    return `<div class="stats reveal" style="margin-top:16px;grid-template-columns:repeat(4,minmax(0,1fr));animation-delay:.03s">
        ${stat('Opsiyon prim hacmi', money(t.opt_premium_tl), `işlem gören seri: ${num(t.opt_traded, 0)} / ${num(t.opt_series, 0)}`)}
        ${stat('Açık pozisyonu olan seri', num(t.opt_with_oi, 0), 'alım ve satım birlikte')}
        ${stat('Alım AP (toplam)', num(t.call_oi, 0), '')}${stat('Satım AP (toplam)', num(t.put_oi, 0), '')}</div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.06s"><div class="card-head" style="flex-wrap:wrap"><h2>Opsiyonlar: açık pozisyon nerede?</h2><span class="hint">dayanak bazında · tüm vadeler</span></div>
        <div id="vp-opts">${g.options.length ? '' : empty('Bu seansta opsiyon yok.')}</div><p class="note" style="margin:12px 0 0">${T_OPTIONS(t)}</p></div>`;
  }

  function wireOptions(g) {
    if (!g.options.length) return;
    const st = { sort: { key: 'total', dir: -1 } };
    const COLS = OPT_COLS;
    const box = $('#vp-opts');
    const strike = (a, v) => (none(v) ? '–' : price(a, v, false));
    const table = () => {
      const key = st.sort.key === 'total' ? (r) => (Number(r.call_oi) || 0) + (Number(r.put_oi) || 0) : st.sort.key;
      const list = viopSort(g.options, key, st.sort.dir);
      box.innerHTML = `<div class="tbl-wrap"><table class="tbl wt wl">${sortHead(COLS, st.sort)}${list.map((a) => `<tr${go(a.asset)}>
        <td><b>${esc(a.name)}</b></td><td class="num vp-wide">${num(a.opt_traded, 0)} / ${num(a.opt_series, 0)}</td>
        <td class="num vp-wide">${num(a.call_volume, 0)}</td><td class="num vp-wide">${num(a.put_volume, 0)}</td>
        <td class="num">${num(a.call_oi, 0)}</td><td class="num">${num(a.put_oi, 0)}</td>
        <td class="num"${none(a.pc_oi) ? ` title="${esc(viopPc(a))}"` : ''}>${none(a.pc_oi) ? '–' : viopNum(a.pc_oi, 2)}</td>
        <td class="num vp-wide">${strike(a, a.call_top_strike)}</td><td class="num vp-wide">${strike(a, a.put_top_strike)}</td><td class="num vp-wide">${money(a.opt_premium_tl)}</td></tr>`).join('')}</table></div>`;
      bindSort(box, st.sort, table, ['name']);
    };
    table();
  }

  // ------------------------------------------------------------------ #/viop/{ASSET}: one underlying
  async function pageAsset(v, key) {
    v.innerHTML = `<div class="page-head"><div><div class="muted small"><a href="#/viop">← VİOP</a></div><h1 id="vp-h1">&nbsp;</h1>
        <div class="sub" id="vp-sub">Gün sonu verisi</div></div></div>
      <div id="vp-body"><div class="stats">${'<div class="stat"><div class="skeleton" style="height:44px"></div></div>'.repeat(4)}</div>
        <div class="card" style="margin-top:16px">${skel(340)}</div></div>`;
    const page = Live.page;
    let d, o;
    try {
      [d, o] = await Promise.all([api(`/viop/${encodeURIComponent(key)}`), overview().catch(() => null)]);
    } catch (e) {
      if (page !== Live.page) return;
      $('#vp-h1').textContent = 'VİOP';
      $('#vp-body').innerHTML = `<div class="card">${empty(esc(e.message))}</div>`;
      $('#asof').textContent = '';
      return;
    }
    if (page !== Live.page) return;
    if (!d.ready || !d.asset) { $('#vp-h1').textContent = 'VİOP'; $('#vp-body').innerHTML = `<div class="card">${empty(T_NOTREADY)}</div>`; $('#asof').textContent = ''; return; }
    const a = d.asset;
    $('#vp-h1').textContent = `${a.name}: ${Number(a.opt_series) > 0 ? 'vadeli ve opsiyon' : 'vadeli işlemler'}`;
    $('#vp-sub').innerHTML = `Gün sonu verisi · ${fdate(d.last_day)} seansı${a.grp === 'pay' ? ` · <a href="#/hisse/${esc(a.asset)}" style="color:var(--accent-text);white-space:nowrap">Hisse sayfası →</a>` : ''}`;
    $('#asof').textContent = `VİOP: ${fdate(d.as_of)} seansı`;
    const xu = a.asset === 'XU030' ? a : (o && o.ready ? (o.assets || []).find((x) => x.asset === 'XU030') : null) || null;
    const futures = d.futures || [];
    const nflex = futures.filter((f) => f.flex).length;
    const hist = viopRows(d.history);
    const chainFlex = ((d.options && d.options.expiries) || []).some((e) => (e.strikes || []).some((s) => s.call?.flex || s.put?.flex));
    $('#vp-body').innerHTML = `
      ${d.current === false ? `<div class="fresh-stale reveal">Bu dayanakta ${fdate(d.last_day)} seansından sonra sözleşme yok.</div><div class="gfc-honest reveal">${T_HONEST}</div>` : honest(d.as_of)}
      ${assetStats(a)}
      <div class="card reveal" style="margin-top:16px;animation-delay:.05s"><div class="card-head"><h2>Geçmiş</h2><span class="hint">yakın vade · gün sonu</span></div>
        ${hist.length < 2 ? empty('Geçmiş henüz birikmedi.') : `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="seg" id="vp-hview">${[['price', 'Fiyat'], ['index', 'Getiri'], ['carry', 'Taşıma'], ['oi', 'Açık pozisyon']].map(([k, l]) => `<button data-v="${k}" class="${k === 'price' ? 'on' : ''}">${l}</button>`).join('')}</div>
          <div class="seg" id="vp-hrange">${[['3a', '3A'], ['6a', '6A'], ['1y', '1Y'], ['tum', 'Tümü']].map(([k, l]) => `<button data-r="${k}" class="${k === '1y' ? 'on' : ''}">${l}</button>`).join('')}</div></div>
          <div class="chart-legend" id="vp-hlegend" style="position:static;margin-bottom:10px"></div>
          <div class="chart-fill" style="min-height:300px"><canvas id="vp-hist"></canvas></div>
          <p class="note" id="vp-hnote" style="margin:10px 0 0"></p>`}</div>
      <div class="card reveal" style="margin-top:16px;animation-delay:.1s"><div class="card-head" style="flex-wrap:wrap"><h2>Vadeli sözleşmeler</h2><span class="hint">${fdate(d.last_day)} · uzlaşma fiyatı</span></div>
        ${nflex ? `<label class="check-l" style="margin-bottom:10px"><input type="checkbox" id="vp-flex"> Esnek vadeleri de göster (${num(nflex, 0)})</label>` : ''}
        <div id="vp-fut"></div></div>
      ${Number(a.opt_series) > 0 ? `<div class="card reveal" style="margin-top:16px;animation-delay:.15s"><div class="card-head" style="flex-wrap:wrap"><h2>Opsiyon zinciri</h2><span class="hint" id="vp-chain-hint"></span></div>
        ${d.options && (d.options.expiries || []).length ? `<div style="margin-bottom:10px"><select class="field sm" id="vp-exp" style="padding-right:26px">${d.options.expiries.map((e, i) => `<option value="${i}">${viopDay(e.expiry)} · ${num(e.days, 0)} gün${e.flex_only ? ' · esnek' : ''}</option>`).join('')}</select></div>
          <p class="note" id="vp-chain-sum" style="margin:0 0 10px"></p><div id="vp-chain"></div>
          <p class="note" style="margin:12px 0 0">${T_CHAIN}${a.asset === 'USDTRY' ? ` ${T_CHAIN_USD}` : ''}${chainFlex ? `<span class="vp-narrow-t"> ${T_CHAIN_FLEX}</span>` : ''}</p>`
          : empty('Bu dayanağın opsiyonlarında bu seansta ne açık pozisyon ne işlem var.')}</div>` : ''}
      ${guideHtml(d, xu)}`;
    if (hist.length >= 2) wireHistory(a, hist, d.rolls || []);
    wireFutureRows(a, futures);
    if (Number(a.opt_series) > 0 && d.options && (d.options.expiries || []).length) wireChain(a, d.options.expiries);
  }

  function assetStats(a) {
    const stat = (l, v, sub, cls = '') => `<div class="stat"><div class="l">${l}</div><div class="v num ${cls}">${v}</div><div class="d">${sub}</div></div>`;
    const read = viopOiRead(a.near_chg, a.fut_oi_change);
    const oi = none(a.fut_oi_change) ? '' : `<span class="${dirCls(a.fut_oi_change)}">${arrow(a.fut_oi_change)} ${a.fut_oi_change > 0 ? '+' : ''}${num(a.fut_oi_change, 0)}</span> sözleşme`;
    const months = viopPair(a);
    return `<div class="stats reveal" style="margin-top:16px">
      ${stat(viopNearLabel(a), price(a, a.near_settle), `${chgOr(a.near_chg)} · ${a.near_days ? `${num(a.near_days, 0)} gün kaldı` : T_EXPIRY_DAY}`)}
      ${!none(a.basis) ? stat('Spota göre fark', pct(a.basis), `${!none(a.carry) ? `yıllık ${pct(a.carry, 1, false)}` : 'yıllık: vadeye 10 günden az'} · spot ${price(a, a.spot)} (${VIOP_SPOT_SRC[a.spot_src] || ''})`)
        : stat('Vadeler arası fark', !none(a.cal_carry) ? `yıllık ${pct(a.cal_carry, 1, false)}` : '–', months)}
      ${stat('Açık pozisyon (tüm vadeler)', num(a.fut_oi, 0), `${oi}${read ? `<br><span class="muted">${read}</span>` : ''}`)}
      ${stat('İşlem hacmi (tüm vadeler)', money(a.fut_value_tl), `${num(a.fut_volume, 0)} sözleşme`)}
      ${a.notional_tl ? stat('Bir sözleşme', `≈ ${money(a.notional_tl)}`, esc(viopSizeText(a))) : ''}</div>`;
  }

  function wireHistory(a, hist, rolls) {
    const st = { view: 'price', range: '1y' };
    const rollSet = new Set(rolls);
    const acc = css('--accent'), grey = '#8a8984';
    const key = (color, label, dashed = false) => `<span style="white-space:nowrap"><span class="line-key${dashed ? ' dashed' : ''}" style="background:${color}"></span>${label}</span>`;
    const dot = (label) => `<span style="white-space:nowrap"><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:#f0efea;margin-right:6px;vertical-align:middle"></span>${label}</span>`;
    const line = (label, data, color, extra = {}) => ({ type: 'line', label, data, borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.2, spanGaps: true, ...extra });
    const draw = () => {
      const rows = viopRange(hist, st.range);
      const labels = rows.map((r) => fdate(r.date));
      const el = document.getElementById('vp-hist');
      let sets, legend, note, tick = tickNum, fmt = (v) => tickNum(v), type = 'line';
      if (st.view === 'price') {
        const rolled = rows.map((r) => rollSet.has(r.date));
        const n = rolled.filter(Boolean).length, spot = rows.some((r) => !none(r.spot));
        sets = [line('Uzlaşma', rows.map((r) => r.near_settle), acc, { pointRadius: rolled.map((x) => (x ? 4 : 0)), pointBackgroundColor: '#f0efea', pointBorderColor: '#f0efea' })];
        if (spot) sets.push(line('Spot', rows.map((r) => r.spot), grey, { borderDash: [4, 3], borderWidth: 1.2, spanGaps: false }));
        legend = [key(acc, 'Yakın vade uzlaşma fiyatı'), spot ? key(grey, 'Spot', true) : '', n ? dot('Vade geçişi') : ''].join('');
        note = T_H_PRICE(n, spot);
        fmt = (v) => price(a, v);
      } else if (st.view === 'index') {
        sets = [line('Getiri', viopIndex(rows).map((x) => x.value), acc)];
        legend = key(acc, 'Yakın vade, zincirlenmiş (başlangıç 100)');
        note = T_H_INDEX;
        fmt = (v) => num(v, 1);
      } else if (st.view === 'carry') {
        const pc = (x) => (none(x) ? null : Number(x) * 100);
        sets = [line('Spota göre yıllık %', rows.map((r) => pc(r.carry)), acc, { spanGaps: false }),
          line('Vadeler arası yıllık %', rows.map((r) => pc(r.cal_carry)), grey, { borderDash: [4, 3], borderWidth: 1.2, spanGaps: false })];
        legend = key(acc, 'Spota göre yıllık %') + key(grey, 'Vadeler arası yıllık %', true);
        note = T_H_CARRY;
        tick = (v) => `${num(v, 0)}%`;
        fmt = (v) => `${num(v, 1)}%`;
      } else {
        type = 'bar';
        sets = [{ type: 'bar', label: 'Açık pozisyon', data: rows.map((r) => r.fut_oi), backgroundColor: 'rgba(138,137,132,.45)', borderRadius: 2, categoryPercentage: 1, barPercentage: 0.85 }];
        legend = key('rgba(138,137,132,.45)', 'Açık pozisyon (tüm vadeler)');
        note = T_H_OI;
        tick = tickCount;
        fmt = (v) => `${num(v, 0)} sözleşme`;
      }
      $('#vp-hlegend').innerHTML = legend;
      $('#vp-hnote').textContent = note;
      chart('vp-hist', {
        type,
        data: { labels, datasets: sets },
        options: { maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
          onResize: (c, size) => { c.options.scales.x.ticks.maxTicksLimit = xTicks(size.width); },
          plugins: { legend: { display: false }, tooltip: { ...tooltip, displayColors: sets.length > 1, boxWidth: 8, boxHeight: 8, boxPadding: 4,
            callbacks: { label: (c) => (none(c.parsed.y) ? null : ` ${c.dataset.label}: ${fmt(c.parsed.y)}`),
              afterBody: (items) => (st.view === 'price' && items.length && rollSet.has(rows[items[0].dataIndex]?.date) ? ['Vade geçişi'] : []) } } },
          scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: xTicks(el?.parentElement?.clientWidth || 0), maxRotation: 0 } },
            y: { position: 'right', grid: { color: 'rgba(255,255,255,.04)' }, ticks: { maxTicksLimit: 5, callback: tick } } } },
      });
    };
    $('#vp-hview').onclick = (e) => { const b = e.target.closest('button[data-v]'); if (!b || st.view === b.dataset.v) return; st.view = b.dataset.v; $$('#vp-hview button').forEach((x) => x.classList.toggle('on', x === b)); draw(); };
    $('#vp-hrange').onclick = (e) => { const b = e.target.closest('button[data-r]'); if (!b || st.range === b.dataset.r) return; st.range = b.dataset.r; $$('#vp-hrange button').forEach((x) => x.classList.toggle('on', x === b)); draw(); };
    draw();
  }

  function wireFutureRows(a, futures) {
    const byExp = (x, y) => String(x.expiry).localeCompare(String(y.expiry)) || (Number(x.adj) || 0) - (Number(y.adj) || 0);
    const std = futures.filter((f) => !f.flex).sort(byExp), flex = futures.filter((f) => f.flex).sort(byExp);
    const cols = FUT_COLS;
    const label = (f) => `${f.flex ? viopDay(f.expiry) : f.contract_month ? viopMonth(f.contract_month) : `vade ${viopDay(f.expiry)}`}${f.flex ? ' <span class="pill">esnek</span>' : ''}${Number(f.adj) > 0 ? ' <span class="pill">uyarlanmış</span>' : ''}`;
    const range = (f) => (none(f.low) || none(f.high) ? '–' : `${price(a, f.low, false)}–${price(a, f.high, false)}`);
    const draw = () => {
      const rows = [...std, ...(document.getElementById('vp-flex')?.checked ? flex : [])];
      $('#vp-fut').innerHTML = rows.length ? `<div class="tbl-wrap"><table class="tbl wt wl">${thead(cols)}${rows.map((f) => `<tr${Number(f.volume) === 0 ? ` class="vp-dim" title="${esc(T_UNTRADED)}"` : ''}>
        <td style="white-space:nowrap">${label(f)}</td><td class="num vp-wide">${viopDay(f.expiry)}</td><td class="num">${num(f.days, 0)}</td>
        <td class="num">${price(a, f.settle)}</td><td class="num">${chgOr(f.chg)}</td><td class="num vp-wide">${range(f)}</td><td class="num vp-wide">${num(f.volume, 0)}</td>
        <td class="num">${money(f.value_tl)}</td><td class="num">${num(f.oi, 0)}</td><td class="num">${signed(f.oi_change)}</td>
        <td class="num">${pct(f.basis)}</td><td class="num">${pct(f.carry, 1, false)}</td><td class="num vp-wide">${pct(f.cal_carry, 1, false)}</td></tr>`).join('')}</table></div>`
        : empty('Bu seansta standart vade yok; esnek vadeleri göstermek için kutuyu işaretle.');
    };
    const box = document.getElementById('vp-flex');
    if (box) box.onchange = draw;
    draw();
  }

  function wireChain(a, expiries) {
    const ref = !none(a.spot) ? Number(a.spot) : a.near_settle;
    const pick = Math.max(0, expiries.findIndex((e) => !e.flex_only));
    const sel = document.getElementById('vp-exp');
    sel.value = String(pick);
    const draw = () => {
      const e = expiries[Number(sel.value)] || expiries[0];
      const rows = viopChainRows(e, ref);
      const max = Math.max(1, ...rows.flatMap((r) => [Number(r.call?.oi) || 0, Number(r.put?.oi) || 0]));
      $('#vp-chain-hint').textContent = `${viopDay(e.expiry)} vadesi · ${num(e.days, 0)} gün`;
      $('#vp-chain-sum').textContent = viopChainSum(e, a, expiries.length > 1);
      // the bar's length is a share of the expiry's largest open interest (--w, 0 to 1); app.css sets how much of the cell that is
      const bar = (s) => `<div class="sharebar"><i style="--w:${Math.round(Math.max(0.033, (Number(s.oi) || 0) / max) * 1000) / 1000}"></i><span class="num">${num(s.oi, 0)}</span></div>`;
      const side = (s, call) => {
        if (!s) return call ? '<td class="num">–</td><td class="num">–</td><td class="num vp-wide">–</td>' : '<td class="num vp-wide">–</td><td class="num">–</td><td class="num">–</td>';
        const idle = Number(s.volume) === 0;      // no trade this session: the settlement is the previous one or a theoretical price
        const td = (cls, html) => `<td class="${cls}${idle ? ' muted' : ''}"${idle ? ` title="${esc(T_UNTRADED)}"` : ''}>${html}</td>`;
        const flex = s.flex ? '<span class="pill vp-flex" title="Esnek seri">esnek</span>' : '';
        const cells = [td('num', bar(s)), td('num', `${flex}${num(s.volume, 0)}`), td('num vp-wide', price(a, s.settle, false))];
        return (call ? cells : cells.reverse()).join('');
      };
      const kp = (v) => price(a, v, false);
      // a long ladder scrolls in its own box with the heads in sight, opened at the strike nearest the underlying
      $('#vp-chain').innerHTML = `<div class="tbl-wrap vp-chain-wrap"><table class="tbl vp-chain"><thead>
        <tr><th colspan="3" class="vp-wide" style="text-align:center">Alım (call)</th><th colspan="2" class="vp-narrow" style="text-align:center">Alım (call)</th>
          <th class="vp-k" rowspan="2" title="${esc(help('Kullanım fiyatı'))}">Kullanım fiyatı</th>
          <th colspan="3" class="vp-wide" style="text-align:center">Satım (put)</th><th colspan="2" class="vp-narrow" style="text-align:center">Satım (put)</th></tr>
        <tr><th title="${esc(help('Açık poz.'))}">Açık poz.</th><th title="${esc(help('İşlem'))}">İşlem</th><th class="vp-wide" title="${esc(help('Uzlaşma'))}">Uzlaşma</th>
          <th class="vp-wide" title="${esc(help('Uzlaşma'))}">Uzlaşma</th><th title="${esc(help('İşlem'))}">İşlem</th><th title="${esc(help('Açık poz.'))}">Açık poz.</th></tr></thead>
        <tbody>${rows.map((r) => `<tr${r.hl ? ` class="hl" title="${esc(`Dayanağın fiyatına en yakın kullanım fiyatı (${price(a, ref)})`)}"` : ''}>${side(r.call, true)}<td class="num vp-k">${kp(r.strike)}</td>${side(r.put, false)}</tr>`).join('')}</tbody>
        </table></div>`;
      const wrap = $('#vp-chain .vp-chain-wrap'), hl = wrap.querySelector('tr.hl');
      if (hl) wrap.scrollTop = Math.max(0, hl.offsetTop - wrap.clientHeight / 2);
    };
    sel.onchange = draw;
    draw();
  }

  // ------------------------------------------------------------------ the page: one route, three views
  window.pageViop = async function pageViop(v, arg) {
    if (!arg) return pageMarket(v, '');
    if (String(arg).toLowerCase() === 'opsiyon') return pageMarket(v, 'opsiyon');
    let key = '';
    try { key = decodeURIComponent(arg).toUpperCase(); } catch { key = ''; }
    if (!/^[A-Z0-9]{1,12}$/.test(key)) {
      v.innerHTML = `<div class="page-head"><div><div class="muted small"><a href="#/viop">← VİOP</a></div><h1>VİOP</h1></div></div><div class="empty">Geçersiz dayanak kodu.</div>`;
      $('#asof').textContent = '';
      return;
    }
    return pageAsset(v, key);
  };

  // ------------------------------------------------------------------ the stock page's card
  // Drawn only for a stock (or a currency or metal) with futures: it reads the kept market answer, so a stock without
  // contracts costs no request of its own and shows nothing at all.
  window.loadViop = async function loadViop(sym) {
    const key = VIOP_INSTRUMENT[sym] || sym;
    let d;
    try { d = await overview(); } catch { return; }
    if (!d || !d.ready) return;
    const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
    if (here !== sym || document.getElementById('vp-card')) return;
    const a = (d.assets || []).find((x) => x.asset === key);
    if (!a) return;
    const anchor = ['akd-card', 'tk-card', 'fc-card', 'gold-card'].map((id) => document.getElementById(id)).find(Boolean)
      || document.getElementById('st-chart')?.closest('.card');
    if (!anchor) return;
    const stat = (l, v, sub) => `<div class="stat"><div class="l">${l}</div><div class="v num">${v}</div><div class="d">${sub}</div></div>`;
    const months = viopPair(a);
    anchor.insertAdjacentHTML('afterend', `<div class="card reveal" id="vp-card" style="margin-top:16px">
      <div class="card-head" style="flex-wrap:wrap"><h2>${a.grp === 'pay' ? 'VİOP: bu hissenin vadelisi' : `VİOP: ${esc(a.name)} vadelisi`}</h2><a class="hint" href="#/viop/${esc(key)}">VİOP ayrıntısı →</a></div>
      <div class="stats" style="grid-template-columns:repeat(4,minmax(0,1fr))">
        ${stat(viopNearLabel(a), price(a, a.near_settle), `${chgOr(a.near_chg)} · ${num(a.near_days, 0)} gün`)}
        ${!none(a.basis) ? stat('Spota göre fark', pct(a.basis), !none(a.carry) ? `yıllık ${pct(a.carry, 1, false)}` : 'yıllık: vadeye 10 günden az')
          : stat('Vadeler arası fark', !none(a.cal_carry) ? `yıllık ${pct(a.cal_carry, 1, false)}` : '–', months)}
        ${stat('Açık pozisyon', num(a.fut_oi, 0), `${signed(a.fut_oi_change)} sözleşme · tüm vadeler`)}
        ${stat('Opsiyon', viopPc(a), none(a.pc_oi) ? '' : 'satım/alım açık pozisyon oranı')}</div>
      <p class="note" style="margin:12px 0 0">${T_CARD(a, d.as_of)}${d.source ? ` Kaynak: ${sourceLink(d.source)}.` : ''}</p></div>`);
  };
})();
