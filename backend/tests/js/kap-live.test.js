// KAP disclosures as they arrive: how the rows newer than a page's kept list are merged into it.
// node --test backend/tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const K = require('../../public/assets/kap-live.js');

const row = (id, at, more = {}) => ({ disclosure_id: `kap:${id}`, published_at: at, symbol: 'THYAO', label: 'neutral', score: 0, provider: 'xai', rationale: '', ...more });
const ids = (list) => list.map((d) => d.disclosure_id.slice(4)).join(' ');

test('new rows go on top, newest first, and nothing is listed twice', () => {
  const shown = [row(3, '2026-12-04 18:40:00'), row(2, '2026-12-04 18:10:00'), row(1, '2026-12-04 09:00:00')];
  const fresh = [row(5, '2026-12-04 18:51:39'), row(4, '2026-12-04 18:49:49'), row(3, '2026-12-04 18:40:00'), row(5, '2026-12-04 18:51:39')];
  const m = K.merge(shown, fresh);
  assert.equal(ids(m.items), '5 4 3 2 1');
  assert.deepEqual(m.added, ['kap:5', 'kap:4']);
  assert.deepEqual([m.changed, m.dropped], [[], []]);
  assert.equal(ids(shown), '3 2 1');                                    // the page's own list is not touched
  // the same answer again (the overlap of the next question): nothing is new
  const again = K.merge(m.items, fresh);
  assert.deepEqual([ids(again.items), again.added], ['5 4 3 2 1', []]);
  // answers in any order give the same list
  assert.equal(ids(K.merge(shown, fresh.slice().reverse()).items), '5 4 3 2 1');
  assert.deepEqual(K.merge([], []).items, []);
  assert.deepEqual(K.merge(null, undefined), { items: [], added: [], changed: [], dropped: [] });
});

test('a row that reached the database late takes its place by its time', () => {
  const shown = [row(9, '2026-12-04 18:40:00'), row(7, '2026-12-04 18:10:00'), row(1, '2026-12-04 09:00:00')];
  const m = K.merge(shown, [row(8, '2026-12-04 18:25:00'), row(10, '2026-12-04 18:45:00'), row(6, '2026-12-04 18:10:00')]);
  assert.equal(ids(m.items), '10 9 8 6 7 1');                           // the same minute: the arrival before the listed row
  assert.deepEqual(m.added, ['kap:10', 'kap:8', 'kap:6']);
});

test('a list that is not in time order keeps its order: the home page lists the strongest first', () => {
  const shown = [row(2, '2026-12-04 10:00:00', { score: -0.9 }), row(3, '2026-12-04 17:00:00', { score: 0.6 }), row(1, '2026-12-03 12:00:00', { score: 0.8 })];
  const m = K.merge(shown, [row(4, '2026-12-04 18:00:00')]);
  assert.equal(ids(m.items), '4 2 3 1');
});

test('the cap drops from the end, and a new row that falls beyond it is not called added', () => {
  const shown = [row(3, '2026-12-04 18:40:00'), row(2, '2026-12-04 18:10:00'), row(1, '2026-12-04 09:00:00')];
  const m = K.merge(shown, [row(4, '2026-12-04 18:50:00'), row(0, '2026-12-03 08:00:00')], { cap: 3 });
  assert.equal(ids(m.items), '4 3 2');
  assert.deepEqual([m.added, m.dropped], [['kap:4'], ['kap:1', 'kap:0']]);
  assert.equal(ids(K.merge(shown, [], { cap: 0 }).items), '3 2 1');     // no cap
});

test('a reading that changed is named, and only rows that fit the list are taken', () => {
  const shown = [row(2, '2026-12-04 18:10:00', { provider: 'lexicon', rationale: 'lexicon hits: none' }), row(1, '2026-12-04 09:00:00')];
  const read = row(2, '2026-12-04 18:10:00', { label: 'positive', score: 0.4, rationale: 'Şirket ihaleyi kazandı.' });
  const m = K.merge(shown, [read, row(1, '2026-12-04 09:00:00')]);
  assert.deepEqual([m.changed, m.added, m.items[0].label], [['kap:2'], [], 'positive']);
  const neg = K.merge(shown, [row(5, '2026-12-04 19:00:00', { label: 'negative', score: -0.8 }), row(6, '2026-12-04 19:01:00')], { fits: (d) => K.fits(d, { label: 'negative' }) });
  assert.equal(ids(neg.items), '5 2 1');
});

test('filters decide as the list address would', () => {
  const d = row(1, '2026-12-04 18:00:00', { symbol: 'EPLAS', label: 'negative', score: -0.6, subject: 'Özel Durum Açıklaması (Genel)', summary: 'İHALE SONUCU hakkında', rationale: 'Şirket ihaleyi kaybetti.' });
  assert.equal(K.fits(d), true);
  assert.deepEqual([K.fits(d, { symbol: 'eplas' }), K.fits(d, { symbol: 'THYAO' })], [true, false]);
  assert.deepEqual([K.fits(d, { label: 'negative' }), K.fits(d, { label: 'positive' })], [true, false]);
  assert.deepEqual([K.fits(d, { q: 'ihale' }), K.fits(d, { q: 'İhale Sonucu' }), K.fits(d, { q: 'kaybetti' }), K.fits(d, { q: 'temettü' }), K.fits(d, { q: '  ' })], [true, true, true, false, true]);
  assert.deepEqual([K.fits(d, { strong: true }), K.fits({ ...d, score: -0.4 }, { strong: true }), K.fits({ ...d, label: 'neutral', score: 0 }, { strong: true }), K.fits({ ...d, label: null, score: null }, { strong: true })],
    [true, false, false, false]);
});

test('words match as the server LIKE does: case, circumflexes and Turkish letters do not count', () => {
  // utf8mb4_general_ci: 'kar payi' finds 'Kâr Payı' on the server, so a row arriving later must be kept by it too
  const d = row(1, '2026-12-04 18:00:00', { subject: 'Kâr Payı Dağıtım İşlemlerine İlişkin Bildirim', summary: '', rationale: '' });
  assert.deepEqual(['kar payi', 'KAR PAYI', 'kâr payı', 'islemlerine', 'ISLEMLERINE', 'dagitim', 'ILISKIN'].map((q) => K.fits(d, { q })), [true, true, true, true, true, true, true]);
  assert.deepEqual(['kar payi dagitimi', 'temettu'].map((q) => K.fits(d, { q })), [false, false]);
  assert.equal(K.fits({ ...d, subject: 'Şirket Genel Kurulu' }, { q: 'sirket genel' }), true);
});

test('the next question asks from twenty minutes before the newest disclosure the server named', () => {
  assert.equal(K.since('2026-12-04 18:51:39'), '2026-12-04 18:31:39');
  assert.equal(K.since('2026-12-05 00:05:00'), '2026-12-04 23:45:00');  // over midnight
  assert.equal(K.since('2027-01-01 00:10:00', 30), '2026-12-31 23:40:00');
  assert.equal(K.since(null), null);
  assert.equal(K.since('dün'), null);
  assert.equal(K.newest([row(1, '2026-12-04 09:00:00'), row(2, '2026-12-04 18:10:00'), row(3, null), row(4, '2026-12-03T23:59:59')]), '2026-12-04 18:10:00');
  assert.equal(K.newest([]), null);
  assert.equal(K.newest(undefined), null);
});

test('the comment under the subject: a model\'s words, never the word list\'s', () => {
  assert.equal(K.comment({ provider: 'xai', rationale: ' Şirket 84,5 milyon TL\'lik ihaleyi kazandı. Gelirine katkı yapabilir. ' }), 'Şirket 84,5 milyon TL\'lik ihaleyi kazandı. Gelirine katkı yapabilir.');
  assert.equal(K.comment({ provider: 'anthropic', rationale: 'Eski, tek cümlelik gerekçe.' }), 'Eski, tek cümlelik gerekçe.');
  assert.equal(K.comment({ provider: 'lexicon', rationale: 'lexicon hits: ortaklık' }), '');
  assert.equal(K.comment({ rationale: 'lexicon hits: none' }), '');
  assert.deepEqual([K.comment({ provider: 'xai', rationale: null }), K.comment({}), K.comment(null)], ['', '', '']);
});

test('the words of the header and the chips', () => {
  assert.deepEqual([K.classText('ODA'), K.classText('fr'), K.classText('DG'), K.classText('DKB'), K.classText('XYZ'), K.classText(null)],
    ['Özel durum', 'Finansal rapor', 'Diğer bildirim', 'Kurum bildirimi', '', '']);
  assert.deepEqual([K.checked(0), K.checked(59e3), K.checked(120e3), K.checked(59 * 60e3), K.checked(125 * 60e3), K.checked(-5), K.checked(undefined)],
    ['az önce kontrol edildi', 'az önce kontrol edildi', '2 dk önce kontrol edildi', '59 dk önce kontrol edildi', '2 sa önce kontrol edildi', '', '']);
  const months = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
  assert.equal(K.clock('2026-12-06 14:32:10', '2026-12-06', months), '14:32');
  assert.equal(K.clock('2026-12-05 22:51:38', '2026-12-06', months), '5 Ara 22:51');
  assert.equal(K.clock('', '2026-12-06', months), '');
  assert.deepEqual([K.arrived(0), K.arrived(1), K.arrived(3, 3), K.arrived(150, 100)], ['', '1 yeni bildirim', '3 yeni bildirim', '150 yeni bildirim, en yeni 100 tanesi gösteriliyor']);
});
