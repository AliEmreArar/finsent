// The assistant panel's markdown and source chips: node --test backend/tests/js
// The samples are shapes the model really wrote (citation markers, bare addresses, lists with blank lines).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { md, sources, sourceLabel } = require('../../public/assets/agent-md.js');

test('a citation marker becomes a small numbered link, not raw brackets', () => {
  const html = md('Geri alım sürüyor [[1]](https://x.com/SMRadar_2026/status/2129269822890418223).');
  assert.match(html, /<a href="https:\/\/x\.com\/SMRadar_2026\/status\/2129269822890418223" target="_blank" rel="noopener" class="cite-n">1<\/a>\./);
  assert.ok(!html.includes('[['));
});

test('a bare address is linked and shown by its source; the sentence keeps its punctuation', () => {
  const html = md('Kaynak: https://x.com/SMRadar_2026/status/2129269822890418223. Ayrıca (bkz. https://www.kap.org.tr/tr/Bildirim/1?a=1&b=2).');
  assert.match(html, /<a href="https:\/\/x\.com\/SMRadar_2026\/status\/2129269822890418223"[^>]*>@SMRadar_2026<\/a>\. Ayrıca/);
  assert.match(html, /<a href="https:\/\/www\.kap\.org\.tr\/tr\/Bildirim\/1\?a=1&amp;b=2"[^>]*>kap\.org\.tr<\/a>\)\./);
});

test('a markdown link keeps its text and is not linked twice', () => {
  const html = md('[CNBC-e, 4 Aralık](https://www.cnbce.com/borsa/haber-h43325) yazdı.');
  assert.equal(html, '<p><a href="https://www.cnbce.com/borsa/haber-h43325" target="_blank" rel="noopener">CNBC-e, 4 Aralık</a> yazdı.</p>');
});

test('a quoted line is a quote, not a line that begins with a bracket', () => {
  assert.equal(md('> Yatırım tavsiyesi değildir.'), '<blockquote>Yatırım tavsiyesi değildir.</blockquote>');
  assert.equal(md('Not:\n> **İlk** satır\n> ikinci satır\n\nSonra.'), '<p>Not:</p><blockquote><b>İlk</b> satır<br>ikinci satır</blockquote><p>Sonra.</p>');
  assert.equal(md('5 > 3 doğrudur'), '<p>5 &gt; 3 doğrudur</p>');                      // only at the start of a line
});

test('a table column the rule row marks with a colon is aligned: prices sit under each other', () => {
  const html = md('| Hisse | Fiyat | Not |\n|---|---:|:---:|\n| THYAO | 317,25 | iyi |');
  assert.match(html, /<th>Hisse<\/th><th style="text-align:right">Fiyat<\/th><th style="text-align:center">Not<\/th>/);
  assert.match(html, /<td>THYAO<\/td><td style="text-align:right">317,25<\/td><td style="text-align:center">iyi<\/td>/);
  assert.ok(!md('| A | B |\n|---|---|\n| 1 | 2 |').includes('text-align'));            // no colon, no alignment
});

test('underscores make bold and tildes strike out, around words only', () => {
  assert.equal(md('__kalın__ ve ~~eski~~ fiyat'), '<p><b>kalın</b> ve <s>eski</s> fiyat</p>');
  assert.equal(md('snake__case__name ve `__init__`'), '<p>snake__case__name ve <code>__init__</code></p>');
  assert.equal(md('~ 5 ~ 6 ~~'), '<p>~ 5 ~ 6 ~~</p>');
});

test('a numbered list stays one list across blank lines and continuation lines', () => {
  const html = md('1. **5 Aralık 2026** – Teknik analiz:  \nhttps://x.com/a/status/1  \n\n2. **5 Aralık 2026** – Geri alım\n\n3. Üçüncü');
  assert.equal((html.match(/<ol/g) || []).length, 1);
  assert.equal((html.match(/<li>/g) || []).length, 3);
  assert.match(html, /Teknik analiz:<br><a href="https:\/\/x\.com\/a\/status\/1"/);
});

test('a list that resumes after a paragraph keeps its number', () => {
  const html = md('1. Bir\n\nAraya giren paragraf.\n\n2. İki');
  assert.match(html, /<ol><li>Bir<\/li><\/ol><p>Araya giren paragraf\.<\/p><ol start="2"><li>İki<\/li><\/ol>/);
});

test('a rule, a heading and an indented bullet', () => {
  assert.equal(md('---'), '<hr>');
  assert.equal(md('## Rakamlar'), '<h4>Rakamlar</h4>');
  assert.equal(md('- Üst madde\n  - alt madde'), '<ul><li>Üst madde</li><li class="sub">alt madde</li></ul>');
});

test('stars are italics only around a word; arithmetic stays as written', () => {
  assert.equal(md('3*2=6 ve 4*5=20'), '<p>3*2=6 ve 4*5=20</p>');
  assert.equal(md('Bu *önemli* bir not; **%7,1** arttı.'), '<p>Bu <i>önemli</i> bir not; <b>%7,1</b> arttı.</p>');
  assert.equal(md('**Kısa cevap:** tablo karışık.'), '<p><b>Kısa cevap:</b> tablo karışık.</p>');
});

test('a table with a header row', () => {
  const html = md('| Hisse | RSI |\n|---|---:|\n| THYAO | **61** |');
  assert.equal(html, '<div class="md-table"><table><thead><tr><th>Hisse</th><th style="text-align:right">RSI</th></tr></thead><tbody><tr><td>THYAO</td><td style="text-align:right"><b>61</b></td></tr></tbody></table></div>');
});

test('markup in the answer is shown as text, never run', () => {
  const html = md('<img src=x onerror=alert(1)> [tıkla](javascript:alert(1)) `<b>`');
  assert.ok(!html.includes('<img'));
  assert.ok(!html.includes('href="javascript'));
  assert.match(html, /<code>&lt;b&gt;<\/code>/);
  assert.match(md('[a](https://e.com/"onmouseover="x)'), /href="https:\/\/e\.com\/&quot;onmouseover=&quot;x"/);
});

test('fenced code is one block, shown as written: indentation kept, no markdown inside, markup escaped', () => {
  const html = md('Şöyle:\n```python\ndef quicksort(a):\n    if len(a) < 2:\n        return a  # **kalın değil**\n\n    return a\n```\nBitti.');
  assert.equal(html, '<p>Şöyle:</p><pre class="md-code"><code>def quicksort(a):\n    if len(a) &lt; 2:\n        return a  # **kalın değil**\n\n    return a</code></pre><p>Bitti.</p>');
  assert.ok(!html.includes('```'));
  // a fence inside a list ends the list; a table line or a bullet inside the fence stays code
  assert.equal(md('- bir\n```\n| a | b |\n- x\n<script>\n```'), '<ul><li>bir</li></ul><pre class="md-code"><code>| a | b |\n- x\n&lt;script&gt;</code></pre>');
  // an answer cut off before the closing fence still shows what it has
  assert.equal(md('```js\nlet a = 1;'), '<pre class="md-code"><code>let a = 1;</code></pre>');
  // inline code is untouched
  assert.equal(md('`ctx.buy()` çağır'), '<p><code>ctx.buy()</code> çağır</p>');
});

test('source labels: the handle of an X post, else the site', () => {
  assert.equal(sourceLabel('https://x.com/SMRadar_2026/status/2129269822890418223'), '@SMRadar_2026');
  assert.equal(sourceLabel('https://twitter.com/borsaci/status/1'), '@borsaci');
  assert.equal(sourceLabel('https://x.com/i/status/2129348983961100447'), 'X gönderisi');
  assert.equal(sourceLabel('https://www.cnbce.com/borsa/haber'), 'cnbce.com');
});

test('source chips: each address once, those already linked in the answer left out, repeated labels numbered', () => {
  const text = 'Endeks düştü. [CNBC-e, 4 Aralık](https://www.cnbce.com/borsa/a-h1)';
  const list = sources([
    { url: 'https://www.cnbce.com/borsa/a-h1', title: '1' },
    { url: 'https://www.cnbce.com/borsa/b-h2', title: 'https://www.cnbce.com/borsa/b-h2' },
    { url: 'https://www.cnbce.com/borsa/b-h2', title: '2' },
    { url: 'https://www.cnbce.com/borsa/c-h3', title: 'Borsada haftanın skorları' },
    { url: 'https://x.com/i/status/1' }, { url: 'https://x.com/i/status/2' }, { url: 'https://x.com/borsaci/status/3' },
    { url: 'javascript:alert(1)' },
  ], text);
  assert.deepEqual(list.map((c) => c.label), ['cnbce.com', 'cnbce.com 2', 'X gönderisi', 'X gönderisi 2', '@borsaci']);
  assert.equal(list[1].title, 'Borsada haftanın skorları');
  assert.equal(list[0].title, 'https://www.cnbce.com/borsa/b-h2');
  assert.equal(sources(Array.from({ length: 20 }, (_, i) => ({ url: `https://e${i}.com/` })), '').length, 8);
  // the model cites a post as x.com/i/status/<id> and links it in the text under its author: one source, not two
  assert.deepEqual(sources([{ url: 'https://x.com/i/status/2128441176873115723' }, { url: 'https://x.com/i/status/99' }],
    '3 Aralık\'ta [@ilkerkulaksiz](https://x.com/ilkerkulaksiz/status/2128441176873115723) yazmış.').map((c) => c.url), ['https://x.com/i/status/99']);
  assert.deepEqual(sources(null, ''), []);
});
