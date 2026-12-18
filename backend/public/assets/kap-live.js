// KAP disclosures as they arrive: what a page that lists disclosures does with the rows newer than
// its kept list (GET /api/kap-live). The pipeline adds disclosures every few minutes without leaving
// a data version, so a kept list stands still between two versions; the page asks for what is newer
// and puts it on top. No DOM is touched and no clock is read here, so the same code runs in the
// browser (window.KapMerge; the DOM part is KapLive in app.js) and under node
// (backend/tests/js/kap-live.test.js). Every time is one KAP stamped, as the server writes it
// ("2026-12-04 18:51:39").
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.KapMerge = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /** The page asks again from this long before the newest disclosure it was told of: a notice
   *  can reach the database some minutes after others with a later stamp (its text is fetched,
   *  then a model reads it). What comes twice is dropped by its id. */
  const OVERLAP_MIN = 20;
  /** KAP's classes, as a reader would say them. */
  const CLASS = { ODA: 'Özel durum', FR: 'Finansal rapor', DG: 'Diğer bildirim', DKB: 'Kurum bildirimi' };

  // A stamp as a number that only orders and subtracts (read as if it were UTC: no time zone is involved).
  const stamp = (s) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(String(s ?? ''));
    return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) : NaN;
  };
  const two = (n) => String(n).padStart(2, '0');
  const text = (ms) => {
    const d = new Date(ms);
    return `${d.getUTCFullYear()}-${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())} ${two(d.getUTCHours())}:${two(d.getUTCMinutes())}:${two(d.getUTCSeconds())}`;
  };

  /** The newest publication time among rows, or null. */
  function newest(items) {
    let best = null, at = -Infinity;
    for (const d of items || []) {
      const t = stamp(d && d.published_at);
      if (t > at) { at = t; best = text(t); }
    }
    return best;
  }

  /** The time the next question asks from: the server's `as_of` less the overlap; null when it cannot be read. */
  function since(asOf, minutes = OVERLAP_MIN) {
    const t = stamp(asOf);
    return Number.isNaN(t) ? null : text(t - minutes * 60e3);
  }

  /**
   * The list after the rows that arrived: `shown` is what the page lists (its order is kept as it
   * is), `fresh` what the server answered. A row the page already lists is not added again; when
   * its reading has changed since (a model's reading replacing the word list's) it is named in
   * `changed`. Each new row goes before the first listed row that is not newer than it, new rows
   * among themselves newest first. `cap` holds the list to that many rows, dropping from the end.
   * Returns { items, added: [ids, in list order], changed: [ids], dropped: [ids] }.
   */
  function merge(shown, fresh, opt = {}) {
    const items = (shown || []).slice();
    const at = new Map(items.map((d, i) => [d.disclosure_id, i]));
    const added = [], changed = [];
    const seen = new Set();
    const rows = (fresh || []).filter((d) => d && d.disclosure_id && !seen.has(d.disclosure_id) && seen.add(d.disclosure_id));
    const isNew = [];
    for (const d of rows) {
      if (opt.fits && !opt.fits(d)) continue;
      const i = at.get(d.disclosure_id);
      if (i === undefined) { isNew.push(d); continue; }
      const old = items[i];
      if (old.label !== d.label || old.score !== d.score || (old.rationale || '') !== (d.rationale || '') || old.provider !== d.provider) {
        items[i] = d;
        changed.push(d.disclosure_id);
      }
    }
    isNew.sort((a, b) => stamp(b.published_at) - stamp(a.published_at));
    let from = 0;                                   // new rows are newest first, so each is placed after the one before it
    for (const d of isNew) {
      const t = stamp(d.published_at);
      let i = from;
      while (i < items.length && stamp(items[i].published_at) > t) i++;
      items.splice(i, 0, d);
      from = i + 1;
    }
    const cap = opt.cap > 0 ? opt.cap : Infinity;
    const dropped = items.length > cap ? items.splice(cap).map((d) => d.disclosure_id) : [];
    const gone = new Set(dropped);
    for (const d of items) if (isNew.includes(d)) added.push(d.disclosure_id);
    return { items, added, changed: changed.filter((id) => !gone.has(id)), dropped };
  }

  // Text as the server's LIKE compares it: the column is utf8mb4_general_ci, where case, circumflexes and the Turkish
  // letters do not count (kâr = kar, ş = s, ı = i = İ = I). An exact match here kept 'kar payi' out of every row that
  // arrived after the first page, though the server had matched the same rows on it.
  const fold = (s) => String(s ?? '').toLocaleLowerCase('tr').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/ı/g, 'i');

  /**
   * Whether a row belongs in a list with these filters, the way GET /api/disclosures would decide:
   * symbol, label, words (in the subject, the summary line or the model's comment), and `strong`
   * for the home page's list (a clear reading by a model: not neutral, |score| at least 0.5).
   */
  function fits(d, f = {}) {
    if (f.symbol && String(d.symbol || '').toUpperCase() !== String(f.symbol).toUpperCase()) return false;
    if (f.label && d.label !== f.label) return false;
    if (f.q) {
      const q = fold(f.q).trim();
      if (q && ![d.subject, d.summary, d.rationale].some((t) => fold(t).includes(q))) return false;
    }
    if (f.strong && !(d.label && d.label !== 'neutral' && Math.abs(Number(d.score)) >= 0.5)) return false;
    return true;
  }

  /**
   * The comment shown under a disclosure's subject: what the model wrote in `rationale` (two
   * sentences since December 2026, one before). The word-list scorer writes its matched words
   * there, which is not a comment: nothing is shown for it.
   */
  function comment(d) {
    const t = String((d && d.rationale) || '').trim();
    if (!t || (d && d.provider === 'lexicon') || /^lexicon\b/i.test(t)) return '';
    return t;
  }

  /** KAP's class as a chip's text; '' for a class this code does not know. */
  const classText = (c) => CLASS[String(c || '').toUpperCase()] || '';

  /** "az önce kontrol edildi", "2 dk önce kontrol edildi": how long ago the page last asked (milliseconds). */
  function checked(ms) {
    if (!(ms >= 0)) return '';
    const min = Math.floor(ms / 60e3);
    if (min < 1) return 'az önce kontrol edildi';
    return min < 60 ? `${min} dk önce kontrol edildi` : `${Math.floor(min / 60)} sa önce kontrol edildi`;
  }

  /** "14:32" from a stamp, with the day in front ("5 Ara 14:32") when it is not `day` ("2026-12-06"). */
  function clock(s, day, months) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(String(s ?? ''));
    if (!m) return '';
    const hm = `${m[4]}:${m[5]}`;
    return `${m[1]}-${m[2]}-${m[3]}` === day ? hm : `${+m[3]} ${(months || [])[+m[2] - 1] || `${m[2]}.`} ${hm}`;
  }

  /** "3 yeni bildirim"; when the server holds more than it sent: "150 yeni bildirim, en yeni 100'ü gösteriliyor". */
  function arrived(count, shown) {
    if (!(count > 0)) return '';
    return shown > 0 && shown < count ? `${count} yeni bildirim, en yeni ${shown} tanesi gösteriliyor` : `${count} yeni bildirim`;
  }

  return { merge, since, newest, fits, comment, classText, checked, clock, arrived, OVERLAP_MIN };
});
