// FinSent: the stock screener (#/tarayici). Every Borsa İstanbul stock on the newest price day, filtered on the
// server (GET /api/screen, backend/src/Services/Screener.php: the same screener the assistant's screen_stocks uses)
// and sorted here. The page asks for the whole market at once (about 630 rows) with its filters but not the sort (one
// screen, one answer the server keeps), so a click on a
// column sorts at once without asking again; the answer says `more` only if it was cut, and then a new sort is asked of
// the server. The filters live in the address (#/tarayici?max_pe=10&rsi_below=30), so a screen can be sent to someone.
'use strict';

(function () {
  // ---- pure: screener filters, address and sort (backend/tests/js/screener.test.js) ----
  // the number filters the server knows (Screener::RANGES), each a field of the form
  const SCR_NUMS = ['min_price', 'max_price', 'min_change_pct', 'max_change_pct', 'min_change_5d', 'max_change_5d', 'min_change_20d', 'max_change_20d',
    'rsi_above', 'rsi_below', 'min_volume_mn', 'min_volume_ratio', 'min_rank_5d', 'min_rank_20d', 'max_pe', 'max_pb', 'min_mcap_mn', 'max_mcap_mn', 'min_roe'];
  const SCR_FLAGS = ['above_sma50', 'below_sma50', 'above_sma200', 'below_sma200'];
  const SCR_KINDS = { company: 'Şirket', bank: 'Banka', insurer: 'Sigorta' };
  // the filters that read the financial statements (the kind too: it is the statements' layout); a copy without them
  // (the dev database, a host before its first load) cannot apply them, so they are dropped rather than hidden
  const SCR_VAL = ['max_pe', 'max_pb', 'min_mcap_mn', 'max_mcap_mn', 'min_roe', 'kind'];
  const SCR_VAL_SORTS = ['pe', 'pb', 'mcap', 'roe'];
  // a signal of the day (the patterns table: golden_cross, rsi_oversold, ...): a name, checked as the server checks it
  const SCR_PATTERN = /^[a-z0-9_]{1,40}$/;
  // sort name (the server's) -> the row's column and its natural direction (Screener::SORTS)
  const SCR_SORTS = {
    symbol: ['symbol', 'asc'], price: ['close', 'desc'], change: ['change_pct', 'desc'], change_5d: ['change_5d_pct', 'desc'],
    change_20d: ['change_20d_pct', 'desc'], rsi: ['rsi', 'asc'], volume: ['volume_mn_try', 'desc'], volume_ratio: ['volume_ratio', 'desc'],
    sma50: ['pct_vs_sma50', 'desc'], sma200: ['pct_vs_sma200', 'desc'], forecast_5d: ['forecast_rank_5d_pct', 'desc'],
    forecast_20d: ['forecast_rank_20d_pct', 'desc'], pe: ['pe', 'asc'], pb: ['pb', 'asc'], mcap: ['mcap_mn_try', 'desc'], roe: ['roe_pct', 'desc'],
  };
  // ready-made screens: one tap fills the form (a liquidity floor where a thin stock would fill the list)
  const SCR_PRESETS = [
    { id: 'cheap', label: 'Ucuz F/K', title: 'F/K en çok 10, günlük hacim en az 10 mn ₺', f: { max_pe: 10, min_volume_mn: 10, sort: 'pe' } },
    { id: 'oversold', label: 'Aşırı satım', title: 'RSI 30\'un altında', f: { rsi_below: 30, sort: 'rsi' } },
    { id: 'burst', label: 'Hacim patlaması', title: 'Günün hacmi son 20 seansın ortalamasının en az 2 katı', f: { min_volume_ratio: 2, min_volume_mn: 10, sort: 'volume_ratio' } },
    { id: 'model', label: 'Modelin ilk %10\'u', title: 'Tahmin modelinin 20 seanslık sırasında ilk %10', f: { min_rank_20d: 90, sort: 'forecast_20d' } },
    { id: 'trend', label: 'SMA200 üstü', title: 'Kapanış 200 günlük ortalamanın üstünde', f: { above_sma200: true, min_volume_mn: 10, sort: 'change_20d' } },
    { id: 'pb', label: 'PD/DD 1\'in altı', title: 'Piyasa değeri özkaynağından az', f: { max_pb: 1, min_volume_mn: 10, sort: 'pb' } },
  ];
  // a number as one types it in Turkish: "10.000" is ten thousand, "1.000,5" and "2,5" have a decimal comma; a dot
  // alone with other than three digits after it ("1.5") is a decimal point. NaN when it is not a number.
  function scrNum(raw) {
    let s = String(raw ?? '').replace(/\s/g, '').replace(/^[−–]/, '-');
    if (s.includes(',')) s = s.replace(/\./g, '').replace(',', '.');
    else if (/^[-+]?\d{1,3}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, '');
    return /^[-+]?(\d+(\.\d*)?|\.\d+)$/.test(s) ? Number(s) : NaN;
  }
  // a number as the address and the server write it: no exponent, at most 8 decimals (Screener::num writes the same)
  const scrNumStr = (n) => { const s = n.toFixed(8).replace(/\.?0+$/, ''); return s === '-0' ? '0' : s; };
  // the form's fields (name -> what was typed) -> the filters, and the names of the fields that hold no number
  function scrForm(values) {
    const f = {}, bad = [];
    for (const k of SCR_NUMS) {
      const raw = String(values[k] ?? '').trim();
      if (raw === '') continue;
      const n = scrNum(raw);
      if (Number.isFinite(n) && Math.abs(n) < 1e15) f[k] = n; else bad.push(k);
    }
    for (const k of SCR_FLAGS) if (values[k]) f[k] = true;
    if (SCR_KINDS[values.kind]) f.kind = values.kind;
    if (SCR_PATTERN.test(values.pattern || '')) f.pattern = values.pattern;
    return { f, bad };
  }
  // the part of the address after "?" -> the filters, only the known ones and only numbers where numbers belong.
  // The address is the machine's: scrQuery writes "1.234" for 1,234, so a dot is a decimal point here (the form is Turkish)
  function scrParse(query) {
    const p = new URLSearchParams(String(query || '').replace(/^[^?]*\?/, ''));
    const f = {};
    for (const k of SCR_NUMS) {
      const raw = p.get(k);
      if (raw === null || raw.trim() === '') continue;
      const n = Number(raw.replace(',', '.'));
      if (Number.isFinite(n)) f[k] = n;
    }
    for (const k of SCR_FLAGS) if (p.get(k) === '1' || p.get(k) === 'true') f[k] = true;
    if (SCR_KINDS[p.get('kind')]) f.kind = p.get('kind');
    if (SCR_PATTERN.test(p.get('pattern') || '')) f.pattern = p.get('pattern');
    if (SCR_SORTS[p.get('sort')]) f.sort = p.get('sort');
    if (p.get('dir') === 'asc' || p.get('dir') === 'desc') f.dir = p.get('dir');
    return f;
  }
  // the filters -> the query string, in a fixed order (one screen, one address: the server keeps answers by it).
  // withSort false: the filters alone, the page's request (the whole market comes back and is sorted here, so one
  // screen is one address the server keeps whatever the sort; the sort goes along only when an answer was cut)
  function scrQuery(f, withSort = true) {
    const p = new URLSearchParams();
    for (const k of SCR_NUMS) if (Number.isFinite(f[k]) && Math.abs(f[k]) < 1e15) p.set(k, scrNumStr(f[k]));
    for (const k of SCR_FLAGS) if (f[k]) p.set(k, '1');
    if (SCR_KINDS[f.kind]) p.set('kind', f.kind);
    if (SCR_PATTERN.test(f.pattern || '')) p.set('pattern', f.pattern);
    if (withSort && SCR_SORTS[f.sort]) {
      p.set('sort', f.sort);
      if (f.dir && f.dir !== SCR_SORTS[f.sort][1]) p.set('dir', f.dir);      // the natural direction goes without saying
    }
    return p.toString();
  }
  // whether the form holds exactly a preset's filters (its chip is then lit)
  function scrIsPreset(f, preset) {
    return scrQuery({ ...f, sort: undefined }, false) === scrQuery({ ...preset.f, sort: undefined }, false);
  }
  // rows sorted by a sort name; the empty ones last whichever way (a stock with no P/E is not the cheapest), then by symbol
  function scrSort(rows, sort, dir) {
    const [col, nat] = SCR_SORTS[sort] || SCR_SORTS.volume;
    const d = (dir || nat) === 'asc' ? 1 : -1;
    const blank = (v) => v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v));
    return [...rows].sort((a, b) => {
      const x = a[col], y = b[col];
      if (blank(x) || blank(y)) return blank(x) === blank(y) ? String(a.symbol).localeCompare(String(b.symbol)) : blank(x) ? 1 : -1;
      if (col === 'symbol') return d * String(x).localeCompare(String(y));
      return x === y ? String(a.symbol).localeCompare(String(b.symbol)) : d * (x < y ? -1 : 1);
    });
  }
  // the answer's columns and rows -> a list of objects
  const scrRows = (d) => (d && Array.isArray(d.rows) ? d.rows.map((r) => Object.fromEntries(d.columns.map((c, i) => [c, r[i]]))) : []);
  // how many filters are set (the form's toggle says it when the form is closed)
  const scrCount = (f) => SCR_NUMS.filter((k) => Number.isFinite(f[k])).length + SCR_FLAGS.filter((k) => f[k]).length + (SCR_KINDS[f.kind] ? 1 : 0)
    + (SCR_PATTERN.test(f.pattern || '') ? 1 : 0);
  // the filters without the ones on the financial statements, and the names taken out
  function scrNoVal(f) {
    const out = { ...f }, dropped = SCR_VAL.filter((k) => k in f && f[k] !== undefined);
    for (const k of dropped) delete out[k];
    if (SCR_VAL_SORTS.includes(f.sort)) { delete out.sort; delete out.dir; }
    return { f: out, dropped };
  }
  // the notes under the list: cut short by the server, valuation filters dropped (no financial statements on this copy)
  const scrNotes = (more, droppedCount) => (more ? '<p class="note">Liste uzun olduğu için kesildi; filtre ekleyince hepsi görünür.</p>' : '')
    + (droppedCount ? '<p class="note">Bu kopyada mali tablo verisi yok; değerleme ve şirket türü filtreleri kaldırıldı.</p>' : '');
  // ---- end pure ----

  const PAGE = 100;                 // rows drawn at once; the rest one tap away (a phone draws 630 cards slowly)
  // the table's columns: [sort name, head, title, cell]
  const signed = (v, d = 1) => (v === null || v === undefined ? '<span class="muted">–</span>'
    : `<span class="${dirCls(v)}">${v > 0 ? '+' : ''}${num(v, d)}%</span>`);
  const plain = (v, d = 1) => (v === null || v === undefined ? '<span class="muted">–</span>' : num(v, d));
  const rank = (v) => (v === null || v === undefined ? '<span class="muted" title="Bu ufukta güvenilir sıra yok">–</span>'
    : `<span class="${v >= 80 ? 'up' : v <= 20 ? 'down' : ''}">${num(v, 0)}</span>`);
  const mcap = (v) => (v === null || v === undefined ? '<span class="muted">–</span>' : money(v * 1e6));
  const COLS = [
    ['symbol', 'Hisse', '', (r) => `<a href="#/hisse/${esc(r.symbol)}"><b>${esc(r.symbol)}</b></a>${r.kind && r.kind !== 'company' ? ` <span class="pill">${esc(SCR_KINDS[r.kind])}</span>` : ''}`],
    ['price', 'Fiyat', 'Son kapanış (₺)', (r) => px(r.close)],
    ['change', 'Gün', 'Günlük değişim', (r) => signed(r.change_pct, 2)],
    ['change_5d', '5 seans', '5 seanslık değişim', (r) => signed(r.change_5d_pct)],
    ['change_20d', '20 seans', '20 seanslık değişim', (r) => signed(r.change_20d_pct)],
    ['rsi', 'RSI', 'RSI (14)', (r) => plain(r.rsi)],
    ['sma50', 'SMA50', 'Kapanışın 50 günlük ortalamaya uzaklığı', (r) => signed(r.pct_vs_sma50)],
    ['sma200', 'SMA200', 'Kapanışın 200 günlük ortalamaya uzaklığı', (r) => signed(r.pct_vs_sma200)],
    ['volume', 'Hacim', 'Günün işlem hacmi (mn ₺)', (r) => plain(r.volume_mn_try)],
    ['volume_ratio', 'Hacim/ort.', 'Günün hacmi / son 20 seansın ortalaması', (r) => (r.volume_ratio === null ? '<span class="muted">–</span>' : `${num(r.volume_ratio, 1)}×`)],
    ['pe', 'F/K', 'Son 12 ay net kâra göre; zarardaysa boş', (r) => plain(r.pe)],
    ['pb', 'PD/DD', 'Piyasa değeri / özkaynak', (r) => plain(r.pb, 2)],
    ['mcap', 'Piy. değeri', 'Kapanış × ödenmiş sermaye', (r) => mcap(r.mcap_mn_try)],
    ['roe', 'ÖKK', 'Özkaynak kârlılığı (son 12 ay)', (r) => signed(r.roe_pct)],
    ['forecast_5d', 'Model 5 seans', 'Tahmin modelinin 5 seanslık sırası (100 = en iyi). Göreli sıra, yön tahmini değil', (r) => rank(r.forecast_rank_5d_pct)],
    ['forecast_20d', 'Model 20 seans', 'Tahmin modelinin 20 seanslık sırası (100 = en iyi). Göreli sıra, yön tahmini değil', (r) => rank(r.forecast_rank_20d_pct)],
  ];
  const VALUATION = new Set(['pe', 'pb', 'mcap', 'roe']);
  // the form: [name, label, placeholder] by group; the yes/no ones are selects
  const FORM = [
    ['Fiyat ve hacim', [['min_price', 'Fiyat en az', '₺'], ['max_price', 'Fiyat en çok', '₺'], ['min_volume_mn', 'Hacim en az', 'mn ₺'], ['min_volume_ratio', 'Hacim / 20 seans ort.', 'örn. 2']]],
    ['Değişim (%)', [['min_change_pct', 'Gün en az', '%'], ['max_change_pct', 'Gün en çok', '%'], ['min_change_5d', '5 seans en az', '%'], ['max_change_5d', '5 seans en çok', '%'],
      ['min_change_20d', '20 seans en az', '%'], ['max_change_20d', '20 seans en çok', '%']]],
    ['Teknik', [['rsi_above', 'RSI üstünde', 'örn. 50'], ['rsi_below', 'RSI altında', 'örn. 30'], ['sma50', 'SMA50'], ['sma200', 'SMA200'], ['pattern', 'Bugünkü sinyal']]],
    ['Model sırası (0-100)', [['min_rank_5d', '5 seans en az', 'örn. 80'], ['min_rank_20d', '20 seans en az', 'örn. 90']]],
    ['Şirket ve değerleme', [['kind', 'Şirket türü'], ['max_pe', 'F/K en çok', 'örn. 10'], ['max_pb', 'PD/DD en çok', 'örn. 1'], ['min_mcap_mn', 'Piy. değeri en az', 'mn ₺'], ['max_mcap_mn', 'Piy. değeri en çok', 'mn ₺'], ['min_roe', 'ÖKK en az', '%']]],
  ];

  // the fields that are a choice, not a number
  const AVG = [['', 'Fark etmez'], ['above', 'Üstünde'], ['below', 'Altında']];
  // the signals by their names on the Sinyaller page (app.js PATTERN)
  const SELECTS = { kind: [['', 'Hepsi'], ...Object.entries(SCR_KINDS)], sma50: AVG, sma200: AVG,
    pattern: [['', 'Fark etmez'], ...Object.entries(typeof PATTERN === 'object' ? PATTERN : {}).map(([k, [t]]) => [k, t])] };

  window.pageScreener = async function pageScreener(v) {
    let f = scrParse(location.hash);
    let data = null, rows = [], shown = PAGE, req = 0, dropped = [];
    const narrow = () => window.matchMedia('(max-width: 700px)').matches;
    v.innerHTML = `<div class="page-head"><div><h1>Hisse tarayıcı</h1><div class="sub">Borsa İstanbul'daki bütün hisseler, son kapanışa göre. Filtre seç, sonucu istediğin sütuna göre sırala.</div></div></div>
      <div class="chips scr-presets" id="scr-presets"></div>
      <details class="card scr-form" id="scr-form"${narrow() ? '' : ' open'}><summary><h2>Filtreler</h2><span class="muted small" id="scr-n"></span></summary>
        <form id="scr-f" autocomplete="off"><div class="scr-groups">
          ${FORM.map(([g, fields]) => `<fieldset class="scr-group${g === 'Şirket ve değerleme' ? ' scr-val' : ''}"><legend>${esc(g)}</legend><div class="scr-fields">${fields.map(([k, l, ph]) =>
            `<label class="scr-fld"><span>${esc(l)}</span>${SELECTS[k] ? `<select class="field sm" name="${k}">${SELECTS[k].map(([val, t]) => `<option value="${val}">${esc(t)}</option>`).join('')}</select>`
              : `<input class="field sm" name="${k}" inputmode="decimal" placeholder="${esc(ph)}" aria-describedby="scr-err">`}</label>`).join('')}</div></fieldset>`).join('')}
        </div>
        <p class="msg err" id="scr-err" role="alert" hidden></p>
        <div class="scr-actions"><button class="btn primary" type="submit">Tara</button><button class="btn" type="button" id="scr-clear">Temizle</button>
          <span class="muted small">Sektör verisi yok; şirket türü mali tablo biçimine göre (şirket, banka, sigorta).</span></div></form>
      </details>
      <div class="card"><div class="card-head scr-head"><h2 id="scr-count">Sonuçlar</h2><span class="hint" id="scr-asof"></span></div>
        <div class="scr-sortbar" id="scr-sortbar"></div><div id="scr-out">${skel(360)}</div></div>`;
    const form = $('#scr-f');
    // this render's own list: a later render of the page (another #/tarayici?... address) has its own, and an
    // answer that arrives for this one then has nowhere to go
    const outEl = $('#scr-out');

    // the form shows the filters; reading it back gives them (sort and direction are kept from before)
    const fill = () => {
      for (const k of SCR_NUMS) {
        form.elements[k].value = Number.isFinite(f[k]) ? num(f[k], (scrNumStr(f[k]).split('.')[1] || '').length) : '';
        form.elements[k].removeAttribute('aria-invalid');
      }
      $('#scr-err').hidden = true;
      form.elements.kind.value = f.kind || '';
      const pat = form.elements.pattern;
      if (f.pattern && ![...pat.options].some((o) => o.value === f.pattern)) pat.add(new Option(f.pattern, f.pattern));   // a signal the list does not name (from a link)
      pat.value = f.pattern || '';
      form.elements.sma50.value = f.above_sma50 ? 'above' : f.below_sma50 ? 'below' : '';
      form.elements.sma200.value = f.above_sma200 ? 'above' : f.below_sma200 ? 'below' : '';
      const n = scrCount(f);
      $('#scr-n').textContent = n ? `${n} filtre` : '';
      $('#scr-presets').innerHTML = SCR_PRESETS.map((p) => `<button type="button" class="pill${scrIsPreset(f, p) ? ' acc' : ''}" data-p="${p.id}" title="${esc(p.title)}">${esc(p.label)}</button>`).join('');
    };
    // null when a field holds no number: it is marked and named, not quietly dropped (a screen without it is another screen)
    const read = () => {
      const values = { kind: form.elements.kind.value, pattern: form.elements.pattern.value };
      for (const k of SCR_NUMS) values[k] = form.elements[k].value;
      for (const s of ['sma50', 'sma200']) { const w = form.elements[s].value; if (w) values[`${w}_${s}`] = true; }
      const { f: nf, bad } = scrForm(values);
      for (const k of SCR_NUMS) form.elements[k].toggleAttribute('aria-invalid', bad.includes(k));
      const err = $('#scr-err');
      err.hidden = !bad.length;
      if (bad.length) {
        const label = (k) => form.elements[k].closest('.scr-fld').querySelector('span').textContent;
        err.textContent = `Sayı değil: ${bad.map(label).join(', ')}. Örnek: 10.000 ya da 2,5`;
        form.elements[bad[0]].focus();
        return null;
      }
      return { ...nf, sort: f.sort, dir: f.dir };
    };
    // the address follows the screen without reloading the page (a hashchange would draw it again)
    const remember = () => { const q = scrQuery(f); history.replaceState(null, '', `#/tarayici${q ? `?${q}` : ''}`); };

    // withSort: only after an answer came back cut (`more`): its rows are then the first ones in that order
    async function load(withSort = false) {
      const mine = ++req;
      outEl.innerHTML = skel(360);
      let d;
      try { d = await api(`/screen?${scrQuery(f, withSort)}`); } catch (e) { if (mine === req && outEl.isConnected) outEl.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
      if (mine !== req || !outEl.isConnected) return;        // a newer screen, the page drawn again, or the user left it
      if (!d.financials && d.as_of) {
        // no financial statements on this copy: a valuation filter would leave nothing, under a fieldset that is hidden
        const nv = scrNoVal(f);
        if (nv.dropped.length || nv.f.sort !== f.sort) {
          f = nv.f;
          remember(); fill();
          if (nv.dropped.length) { dropped = nv.dropped; return load(); }       // the rows came under those filters: ask again
        }
      }
      if (d.more && !withSort && f.sort) return load(true);          // cut: the server's order decides which rows came
      data = d;
      rows = scrRows(d);
      shown = PAGE;
      draw();
    }

    function draw() {
      const out = outEl;
      const cols = COLS.filter(([k]) => data.financials || !VALUATION.has(k));
      v.querySelectorAll('.scr-val').forEach((el) => { el.hidden = !data.financials; });
      const sorted = data.more ? rows : scrSort(rows, f.sort || 'volume', f.dir);
      $('#scr-count').textContent = data.as_of ? `${num(sorted.length, 0)}${data.more ? '+' : ''} hisse` : 'Sonuçlar';
      $('#scr-asof').textContent = data.as_of ? `${fdate(data.as_of)} kapanışı${data.forecast_as_of ? ` · model ${fdate(data.forecast_as_of)}` : ''}` : '';
      const sort = f.sort || 'volume', dir = f.dir || SCR_SORTS[sort][1];
      $('#scr-sortbar').innerHTML = `<label class="muted small">Sırala <select class="field sm" id="scr-sort">${cols.map(([k, h]) => `<option value="${k}"${k === sort ? ' selected' : ''}>${esc(h)}</option>`).join('')}</select></label>
        <button type="button" class="btn sm" id="scr-dir" title="Yönü çevir">${dir === 'asc' ? '↑ Artan' : '↓ Azalan'}</button>`;
      $('#scr-sort').onchange = (e) => resort(e.target.value, null);
      $('#scr-dir').onclick = () => resort(sort, dir === 'asc' ? 'desc' : 'asc');
      if (!data.as_of) { out.innerHTML = '<div class="empty">Fiyat verisi yok.</div>'; return; }
      const cut = scrNotes(data.more, dropped.length);        // before the empty list's return, which shows it too
      if (!sorted.length) { out.innerHTML = `<div class="empty">Bu filtrelere uyan hisse yok. Bir filtreyi gevşet.</div>${cut}`; return; }
      const list = sorted.slice(0, shown);
      const more = sorted.length > shown ? `<div class="scr-more"><button type="button" class="btn" id="scr-more">${num(Math.min(PAGE, sorted.length - shown), 0)} hisse daha göster</button>
        <span class="muted small">${num(sorted.length - shown, 0)} kaldı</span></div>` : '';
      if (narrow()) {
        // a phone: one card a stock, the numbers that are there as short labelled values
        out.innerHTML = `<div class="scr-cards">${list.map((r) => `<a class="scr-card" href="#/hisse/${esc(r.symbol)}">
            <div class="scr-card-top"><b>${esc(r.symbol)}</b>${r.kind && r.kind !== 'company' ? `<span class="pill">${esc(SCR_KINDS[r.kind])}</span>` : ''}<span class="num scr-px">${px(r.close)}</span>${r.change_pct === null ? '' : chg(r.change_pct / 100)}</div>
            <div class="scr-kv">${cols.filter(([k]) => !['symbol', 'price', 'change'].includes(k)).map(([k, h, , cell]) => {
              const html = cell(r);
              return html.includes('>–<') ? '' : `<span><i>${esc(h)}</i> <span class="num">${html}</span></span>`;
            }).join('')}</div></a>`).join('')}</div>${more}${cut}`;
      } else {
        // a button in each head: a keyboard reaches it and a screen reader says it can be pressed
        out.innerHTML = `<div class="tbl-wrap scroll"><table class="tbl scr-tbl"><thead><tr>${cols.map(([k, h, t]) => `<th data-sort="${k}"${t ? ` title="${esc(t)}"` : ''}
            class="${k === 'symbol' ? '' : 'num'}${k === sort ? ' on' : ''}" aria-sort="${k === sort ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}"><button type="button">${esc(h)}${k === sort ? (dir === 'asc' ? ' ↑' : ' ↓') : ''}</button></th>`).join('')}</tr></thead>
          <tbody>${list.map((r) => `<tr>${cols.map(([k, , , cell]) => `<td class="${k === 'symbol' ? '' : 'num'}">${cell(r)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${more}${cut}`;
        out.querySelectorAll('th[data-sort] > button').forEach((b) => {
          const k = b.parentElement.dataset.sort;
          b.onclick = () => { resort(k, k === sort ? (dir === 'asc' ? 'desc' : 'asc') : null); out.querySelector(`th[data-sort="${k}"] > button`)?.focus(); };
        });
      }
      const m = document.getElementById('scr-more');
      if (m) m.onclick = () => { shown += PAGE; draw(); };
    }

    // a new sort: at once when the whole answer is here, from the server when it was cut
    function resort(sort, dir) {
      f = { ...f, sort, dir: dir && dir !== SCR_SORTS[sort][1] ? dir : undefined };
      remember();
      fill();
      if (data && data.more) load(true); else { shown = PAGE; draw(); }
    }

    form.onsubmit = (e) => {
      e.preventDefault();
      const nf = read();
      if (!nf) return;
      f = nf; dropped = [];
      remember(); fill(); load();
      if (narrow()) $('#scr-form').open = false;          // a phone: the list is what one wants to see next
    };
    $('#scr-clear').onclick = () => { f = {}; dropped = []; remember(); fill(); load(); };
    $('#scr-presets').onclick = (e) => {
      const b = e.target.closest('[data-p]');
      if (!b) return;
      const p = SCR_PRESETS.find((x) => x.id === b.dataset.p);
      f = scrIsPreset(f, p) ? {} : { ...p.f };             // a lit chip clears its screen again
      dropped = [];
      remember(); fill(); load();
    };
    remember();                                           // the address in the page's own form (a hand-made link: 30,5 -> 30.5, unknown names gone)
    fill();
    load();
  };
})();
