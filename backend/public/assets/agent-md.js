// What the assistant panel shows of an answer: its markdown as HTML, and its sources as chips.
// No DOM is touched here, so the same code runs in the browser (window.AgentMd) and under
// node (backend/tests/js/agent-md.test.js).
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.AgentMd = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  /** "@handle" for a post on X, "X gönderisi" for a post whose address has no handle, else the host. */
  function sourceLabel(url) {
    let u;
    try { u = new URL(url); } catch { return String(url || ''); }
    const host = u.hostname.replace(/^www\./, '');
    if (/^(x|twitter)\.com$/i.test(host)) {
      const first = u.pathname.split('/').filter(Boolean)[0] || '';
      if (/^[A-Za-z0-9_]{1,15}$/.test(first) && !/^(i|search|hashtag|home|explore|intent|share)$/i.test(first)) return `@${first}`;
      return 'X gönderisi';
    }
    return host;
  }

  /** One line's inline markdown; the input is raw text, the output is safe HTML. */
  function inline(src) {
    const kept = [];
    const keep = (html) => `\u0001${kept.push(html) - 1}\u0001`;
    const link = (href, text, cls) => `<a href="${href}" target="_blank" rel="noopener"${cls ? ` class="${cls}"` : ''}>${text}</a>`;
    let s = esc(src);
    // code first: nothing inside it is markdown
    s = s.replace(/`([^`]+)`/g, (_, code) => keep(`<code>${code}</code>`));
    // the model's citation markers, [[3]](https://...): a small numbered link
    s = s.replace(/\[\[(\d{1,3})\]\]\((https?:\/\/[^)\s]+)\)/g, (_, n, href) => keep(link(href, n, 'cite-n')));
    // [text](https://...)
    s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, text, href) => keep(link(href, emphasis(text))));
    // an address written bare: linked, shown by its source so a long address does not break the line
    s = s.replace(/https?:\/\/[^\s<]+/g, (m) => {
      let href = m, tail = '';
      const cut = /(?:&quot;|&gt;|[.,;:!?'’”])+$/.exec(href);
      if (cut) { tail = cut[0] + tail; href = href.slice(0, -cut[0].length); }
      while (href.endsWith(')') && (href.match(/\(/g) || []).length < (href.match(/\)/g) || []).length) { tail = ')' + tail; href = href.slice(0, -1); }
      return keep(link(href, esc(sourceLabel(href.replace(/&amp;/g, '&'))))) + tail;
    });
    return emphasis(s).replace(/\u0001(\d+)\u0001/g, (_, i) => kept[Number(i)]);
  }

  /**
   * Bold (two stars, or two underscores around a word), italics and struck-out text (two tildes). A single star is
   * italics only around a word: "3*2=6 ve 4*5" stays as written, and so does a name like snake__case__name.
   */
  function emphasis(s) {
    return s.replace(/\*\*(?=\S)([^*\n]*?\S)\*\*/g, '<b>$1</b>')
      .replace(/(^|[\s(\[“"'])__(?=\S)([^_\n]*?\S)__(?=$|[\s.,;:!?)\]”"'])/g, '$1<b>$2</b>')
      .replace(/(^|[\s(\[“"'])\*(\S(?:[^*\n]*?\S)?)\*(?=$|[\s.,;:!?)\]”"'])/g, '$1<i>$2</i>')
      .replace(/~~(?=\S)([^~\n]*?\S)~~/g, '<s>$1</s>');
  }

  /**
   * The subset of markdown the model writes: paragraphs, #-headings, bullet and numbered lists (one list across
   * blank lines, a number kept when a list resumes, one level of nesting, continuation lines), tables (a column the
   * rule row marks with a colon is aligned right or centred: prices under each other), quoted lines (>), rules,
   * and fenced code (``` ... ```), which is shown as written: escaped, in one block, with no markdown inside.
   */
  function md(src) {
    const lines = String(src ?? '').replace(/\r/g, '').split('\n');
    let html = '', list = null, item = false, gap = false, table = [], code = null, quote = [];
    const closeItem = () => { if (item) { html += '</li>'; item = false; } };
    const flushList = () => { if (list) { closeItem(); html += `</${list}>`; list = null; } gap = false; };
    const flushTable = () => {
      if (!table.length) return;
      const cells = (r) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => inline(c.trim()));
      const isRule = (r) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(r);
      const rows = table.filter((r) => !isRule(r)).map(cells);
      const head = table.length > 1 && isRule(table[1]);
      // |---|---:|:---:| : the colons of the rule row say where a column's text sits
      const sides = head ? table[1].trim().replace(/^\||\|$/g, '').split('|').map((c) => { const t = c.trim(); return t.endsWith(':') ? (t.startsWith(':') ? 'center' : 'right') : ''; }) : [];
      const at = (i) => (sides[i] ? ` style="text-align:${sides[i]}"` : '');
      table = [];
      if (!rows.length) return;
      const body = (head ? rows.slice(1) : rows).map((r) => `<tr>${r.map((c, i) => `<td${at(i)}>${c}</td>`).join('')}</tr>`).join('');
      html += `<div class="md-table"><table>${head ? `<thead><tr>${rows[0].map((c, i) => `<th${at(i)}>${c}</th>`).join('')}</tr></thead>` : ''}<tbody>${body}</tbody></table></div>`;
    };
    // lines that begin with ">" are one quoted block
    const flushQuote = () => {
      if (!quote.length) return;
      const said = quote.map((q) => inline(q.trim())).filter(Boolean).join('<br>');
      quote = [];
      if (said) html += `<blockquote>${said}</blockquote>`;
    };
    const openItem = (kind, text, sub, number) => {
      if (list !== kind) {
        flushList();
        html += kind === 'ol' && number > 1 ? `<ol start="${number}">` : `<${kind}>`;
        list = kind;
      }
      closeItem();
      gap = false;
      html += `<li${sub ? ' class="sub"' : ''}>${inline(text)}`;
      item = true;
    };
    const flushCode = () => {
      if (code === null) return;
      html += `<pre class="md-code"><code>${esc(code.join('\n'))}</code></pre>`;
      code = null;
    };
    for (const raw of lines) {
      const l = raw.trimEnd();
      // a fence opens (with or without a language name) and a bare fence closes; everything between is kept as it is
      if (code !== null) { if (/^\s*(```+|~~~+)\s*$/.test(l)) flushCode(); else code.push(raw); continue; }
      if (/^\s*(```+|~~~+)\s*[\w+#.-]*\s*$/.test(l)) { flushTable(); flushList(); code = []; continue; }
      let m;
      if ((m = l.match(/^\s*>\s?(.*)$/))) { flushTable(); flushList(); quote.push(m[1]); continue; }
      flushQuote();
      if (/^\s*\|.*\|\s*$/.test(l)) { flushList(); table.push(l); continue; }
      flushTable();
      if (!l.trim()) { if (list) gap = true; continue; }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { flushList(); html += '<hr>'; continue; }
      if ((m = l.match(/^(\s*)[-*•]\s+(.*)/))) {
        // an indented bullet under a numbered item or under a bullet is a sub-item of the list that is open
        const sub = m[1].length >= 2 && list !== null;
        openItem(sub ? list : 'ul', m[2], sub, 0);
        continue;
      }
      if ((m = l.match(/^\s*(\d{1,3})[.)]\s+(.*)/))) { openItem('ol', m[2], false, Number(m[1])); continue; }
      if (item && (!gap || /^\s{2,}\S/.test(l))) { html += `<br>${inline(l.trim())}`; gap = false; continue; }      // the item goes on
      flushList();
      if ((m = l.match(/^#{1,4}\s+(.*)/))) { html += `<h4>${inline(m[1].replace(/\s+#+\s*$/, ''))}</h4>`; continue; }
      html += `<p>${inline(l)}</p>`;
    }
    flushList(); flushTable(); flushQuote(); flushCode();      // an answer cut off inside a fence still shows its code
    return html;
  }

  /**
   * The source chips under an answer: the addresses the model consulted that the answer does not already link
   * in its text, each once, labelled by who it is (the handle of an X post, else the site), a repeated label numbered.
   * @param {{url:string,title?:string}[]} citations @param {string} text the answer's markdown @param {number} max
   * @returns {{url:string,label:string,title:string}[]}
   */
  function sources(citations, text, max = 8) {
    // one key per source: a post on X is its number (the model cites x.com/i/status/1 and links x.com/name/status/1)
    const bare = (u) => {
      const post = /^https?:\/\/(?:www\.)?(?:x|twitter)\.com\/[^/]+\/status\/(\d+)/i.exec(u);
      return post ? `x:${post[1]}` : u.replace(/[.,;:!?)]+$/, '').replace(/\/$/, '');
    };
    const seen = new Set((String(text ?? '').match(/https?:\/\/[^\s)\]<>"]+/g) || []).map(bare));      // already a link in the answer
    const out = [], count = {};
    for (const c of citations || []) {
      const url = String(c?.url || '');
      if (!/^https?:\/\//i.test(url) || seen.has(bare(url))) continue;
      seen.add(bare(url));
      const label = sourceLabel(url);
      count[label] = (count[label] || 0) + 1;
      if (label === 'X gönderisi' && count[label] > 3) continue;      // posts without a name say little as chips
      const title = c.title && c.title !== url && !/^\d+$/.test(String(c.title)) ? String(c.title) : url;
      out.push({ url, label: count[label] > 1 ? `${label} ${count[label]}` : label, title });
      if (out.length >= max) break;
    }
    return out;
  }

  return { md, inline, sources, sourceLabel, esc };
});
