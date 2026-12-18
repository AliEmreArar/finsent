// FinSent: companies' financial statements ("mali tablolar") on the stock page: a few key ratios,
// then the balance sheet, income statement and cash flow with the periods as columns. The host
// fills the tables (pipeline/finsent/financials.py: Borsa İstanbul from the reports filed with KAP
// as İş Yatırım compiles them, US stocks from SEC filings); GET /api/financials/{symbol} answers a
// company's last five years. The income statement and the cash flow are filed cumulative from the
// start of the fiscal year: the quarterly view shows each quarter as the difference of two filings.
// The card asks for its data only when it comes into view.
'use strict';

(function () {
  // ---- pure: periods, columns and numbers (backend/tests/js/financials.test.js) ----
  const FIN_MONTHS = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
  const FLOWS = new Set(['is', 'cf']);                                  // cumulative from the start of the fiscal year
  const PER_SHARE = new Set(['3ZD', '3ZE', '3ZF', '3ZG', 'EPSDiluted']); // a few liras or dollars a share: never in millions
  // a column's name: the month the quarter ends in, or the fiscal year
  const finLabel = (p, mode) => {
    const [y, m] = String(p.period_end || p.period).split('-').map(Number);
    return mode === 'y' ? String(p.fiscal_year) : `${FIN_MONTHS[m - 1]} ${y}`;
  };
  // The columns of one statement, newest first. mode 'y': the fiscal years' own periods (12 months).
  // mode 'q': every quarter; a cumulative statement's quarter is the period less the one three months
  // before it in the same fiscal year (the first quarter is its own). A line missing from a document is
  // zero there (the serving database leaves zeros out); a quarter whose previous period is missing has
  // no figures (items null).
  function finColumns(periods, statement, mode, max) {
    const byKey = new Map(periods.map((p) => [`${p.fiscal_year}-${p.months}`, p]));
    const pick = mode === 'y' ? periods.filter((p) => p.months === 12) : periods;
    return pick.slice(0, max ?? (mode === 'y' ? 5 : 8)).map((p) => {
      let items = p.items || {};
      const derived = mode === 'q' && FLOWS.has(statement) && p.months > 3;
      if (derived) {
        const prev = byKey.get(`${p.fiscal_year}-${p.months - 3}`);
        if (prev) {
          const out = {};
          for (const c of new Set([...Object.keys(items), ...Object.keys(prev.items || {})])) out[c] = (items[c] ?? 0) - (prev.items[c] ?? 0);
          items = out;
        } else items = null;
      }
      return { key: p.period, label: finLabel(p, mode), end: p.period_end, months: p.months, items, derived };
    });
  }
  // The rows of one statement with a figure in at least one column.
  function finRows(lines, columns, statement) {
    return lines.filter((l) => l.statement === statement)
      .map((l) => ({ ...l, values: columns.map((c) => (c.items ? (c.items[l.code] ?? null) : null)) }))
      .filter((r) => r.values.some((v) => v !== null && v !== 0));
  }
  // One unit for a whole table, from its largest amount: millions (whole ones from ten billion up), thousands, or as it is.
  function finUnit(values) {
    const max = Math.max(0, ...values.filter((v) => Number.isFinite(v)).map((v) => Math.abs(v)));
    if (max >= 1e8) return { div: 1e6, name: 'milyon', dec: max >= 1e10 ? 0 : 1 };
    if (max >= 1e5) return { div: 1e3, name: 'bin', dec: 0 };
    return { div: 1, name: '', dec: 0 };
  }
  function finCell(v, unit, code) {
    if (v === null || v === undefined || !Number.isFinite(v)) return '–';
    const f = (d) => new Intl.NumberFormat('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
    if (PER_SHARE.has(code)) return f(2).format(v);
    const out = f(unit.dec).format(v / unit.div);
    return out === '-0' || out === '-0,0' ? out.slice(1) : out;
  }
  // ---- end pure ----

  const KEY = 'finsent.fin.view';
  let view = (() => { try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch { return {}; } })();
  view = { st: view.st || 'bs', mode: view.mode === 'y' ? 'y' : 'q' };
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(view)); } catch { /* private window */ } };
  const amount = (v, cur) => (v === null || v === undefined ? '–' : cur === 'USD' ? cashIn(v, 'USD') : money(v));
  const times = (v, d = 1) => (v === null || v === undefined ? '–' : num(v, d));
  const share = (v) => (v === null || v === undefined ? '–' : pct(v, 1, false));
  const periodName = (p) => (p ? `${fdate(p.period_end)}${p.months < 12 ? ` (${p.months} aylık)` : ' (yıllık)'}` : '–');

  function tiles(d) {
    const s = d.summary, r = d.ratios, cur = d.currency, company = d.group === 'XI_29' || d.group === 'US_GAAP';
    const loss = s.net_profit_ttm !== null && s.net_profit_ttm <= 0;
    // a bank's equity and an insurer's equity and profit are totals, minorities included (the API's basis)
    const basis = d.basis || { equity: 'ana ortaklık payı', net: 'ana ortaklık payı' };
    const list = [
      ['Son 12 ay net kâr', amount(s.net_profit_ttm, cur), s.net_profit_ttm === null ? 'hesaplanamadı (önceki yıl eksik)' : basis.net, s.net_profit_ttm],
      ['F/K', times(r.pe), loss ? 'zararda: anlamlı değil' : r.price ? `fiyat ${px(r.price)} · ${fdate(r.price_date)}` : 'fiyat yok'],
      ['PD/DD', times(r.pb, 2), r.market_cap ? `piyasa değeri ${amount(r.market_cap, cur)}` : 'fiyat yok'],
      ['Özkaynak kârlılığı', share(s.roe), 'son 12 ay net kâr / özkaynak', s.roe],
      ...(company ? [
        ['Net borç', amount(s.net_debt, cur), s.net_debt !== null && s.net_debt < 0 ? 'net nakit: nakit borçtan fazla' : 'finansal borç − nakit ve kısa vadeli yatırım'],
        ['Brüt marj', share(s.gross_margin), 'son 12 ay'],
        ['Net marj', share(s.net_margin), 'son 12 ay', s.net_margin],
      ] : [
        ['Toplam aktif', amount(s.total_assets, cur), 'dönem sonu'],
        ['Özkaynak', amount(s.equity, cur), basis.equity],
      ]),
    ];
    return `<div class="stats" style="margin-bottom:16px">${list.map(([l, v, sub, sign]) => `<div class="stat"><div class="l">${l}</div>
      <div class="v num ${sign === undefined || sign === null ? '' : dirCls(sign)}">${v}</div><div class="d">${esc(sub)}</div></div>`).join('')}</div>`;
  }

  function table(d) {
    const cols = finColumns(d.periods, view.st, view.mode);
    const rows = finRows(d.lines, cols, view.st);
    if (!cols.length || !rows.length) return `<div class="empty">${view.mode === 'y' ? 'Bu tabloda yıllık dönem yok.' : 'Bu tabloda veri yok.'}</div>`;
    const unit = finUnit(rows.filter((r) => !PER_SHARE.has(r.code)).flatMap((r) => r.values));
    const what = view.st === 'bs' ? 'dönem sonu bakiyeleri' : view.st === 'ex' ? 'raporlandığı gibi' : view.mode === 'y' ? 'yıllık' : 'çeyreklik (kümülatif raporların farkı)';
    const head = cols.map((c) => `<th style="text-align:right" title="Dönem sonu ${esc(fdate(c.end))}">${esc(c.label)}</th>`).join('');
    const body = rows.map((r) => `<tr class="${r.depth === 0 ? 'hl' : ''}"><td class="wrap sm" style="padding-left:${8 + 14 * r.depth}px">${esc(r.label)}</td>
      ${r.values.map((v) => `<td class="num ${v < 0 ? 'down' : ''}" style="text-align:right">${finCell(v, unit, r.code)}</td>`).join('')}</tr>`).join('');
    return `<div class="note" style="margin:0 0 6px">Tutarlar ${unit.name ? `${unit.name} ` : ''}${d.currency === 'USD' ? 'dolar' : 'TL'} · ${what}</div>
      <div class="tbl-wrap"><table class="tbl tk-tbl"><tr><th>Kalem</th>${head}</tr>${body}</table></div>`;
  }

  function draw(d) {
    const box = document.getElementById('fin');
    if (!box) return;
    const have = Object.entries(d.statements).filter(([k]) => d.lines.some((l) => l.statement === k));
    if (!have.some(([k]) => k === view.st)) view.st = have[0]?.[0] || 'bs';
    const seg = (id, items, on) => `<div class="seg" id="${id}">${items.map(([k, name]) => `<button data-k="${k}" class="${k === on ? 'on' : ''}">${esc(name)}</button>`).join('')}</div>`;
    const newest = d.periods[0];
    box.innerHTML = `${tiles(d)}
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:12px">
        ${seg('fin-st', have, view.st)}${seg('fin-mode', [['q', 'Çeyreklik'], ['y', 'Yıllık']], view.mode)}</div>
      <div id="fin-tbl">${table(d)}</div>
      <p class="note" style="margin:12px 0 0">${esc(d.note)} Kaynak: <a href="${esc(d.source.url)}" target="_blank" rel="noopener" style="color:var(--accent-text)">${esc(d.source.name)}</a>
        · son dönem ${periodName(newest)}${d.fetched_at ? ` · alındı ${fdate(d.fetched_at)}` : ''}.</p>`;
    const bind = (id, key) => {
      document.getElementById(id).onclick = (e) => {
        const b = e.target.closest('button[data-k]');
        if (!b || view[key] === b.dataset.k) return;
        view[key] = b.dataset.k;
        save();
        document.querySelectorAll(`#${id} button`).forEach((x) => x.classList.toggle('on', x === b));
        document.getElementById('fin-tbl').innerHTML = table(d);
      };
    };
    bind('fin-st', 'st');
    bind('fin-mode', 'mode');
  }

  // One answer per stock and address for a few minutes. Every stock page asks for the light one (finRatios: F/K,
  // PD/DD, market value for app.js renderValuation, and whether this card has anything to show); the statements
  // themselves (a few hundred KB of periods and lines) only when the card comes near the screen.
  const KEEP_MS = 10 * 60e3;
  const asked = new Map();
  const once = (path) => {
    const k = asked.get(path);
    if (k && Date.now() - k.at < KEEP_MS) return k.p;
    const p = api(path);
    asked.set(path, { at: Date.now(), p });
    p.catch(() => { if (asked.get(path)?.p === p) asked.delete(path); });
    return p;
  };
  window.finData = (sym) => once(`/financials/${encodeURIComponent(sym)}`);
  window.finRatios = (sym) => once(`/financials/${encodeURIComponent(sym)}/ratios`);

  async function fill(sym, card) {
    let d;
    try { d = await window.finData(sym); } catch { card.remove(); return; }
    const here = decodeURIComponent(location.hash.split('/')[2] || '').toUpperCase();
    if (!card.isConnected || here !== sym) return;
    if (!d.periods?.length) { card.remove(); return; }
    card.querySelector('.hint').textContent = `${d.group_name} · son dönem ${periodName(d.periods[0])}`;
    draw(d);
  }

  // Asked for when the card comes near the screen: most visits of a stock page never scroll this far.
  window.loadFinancials = function loadFinancials(sym) {
    const card = document.getElementById('fin-card');
    if (!card) return;
    // a stock without statements loses the card at once, not when it is scrolled to: the page's section tabs
    // (app.js stockTabs) then never offer a section that disappears as it is reached. The light answer tells.
    window.finRatios(sym).then((d) => { if (!d.has_periods) card.remove(); }, (e) => { if (e?.status === 404) card.remove(); });
    if (!('IntersectionObserver' in window)) { fill(sym, card); return; }
    const watch = new IntersectionObserver((seen) => {
      if (!seen.some((e) => e.isIntersecting)) return;
      watch.disconnect();
      fill(sym, card);
    }, { rootMargin: '300px 0px' });
    watch.observe(card);
    window.addEventListener('hashchange', () => watch.disconnect(), { once: true });     // left the page before scrolling down
  };
})();
