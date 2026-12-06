/* FinSent brand mark. Two gold bars in 2:1 isometric make the stem and the top of an F; its crossbar is
   a gold ribbon folded along the last 20 daily closes of the BIST 100, and the tile at its tip is today.
   No dependencies. Browser: window.BrandMark. Node: module.exports.
   Every shape says its own fill and stroke: app.css gives every <svg> on the page an outline
   (svg { fill: none; stroke: currentColor }), and a shape that left either out would inherit it. */
(function (root) {
  'use strict';
  var GOLD = { deep: '#6b4a12', mid: '#bf8a2e', light: '#dcae57', lit: '#f1d595' };
  var UP = '#35ad6e', DOWN = '#c2413b';
  var G = { T: 10, W: 34, H: 38, D: 7, TH: 3.4, TILE: 3, JOINT: 12, AMP: 7 };   // bar thickness, arm length, stem height; ribbon depth and thickness; today's tile; where the ribbon leaves the stem and how far it may go
  // the resting line of the brand, used when there is no data: rise, dip, higher rise (heights above the joint)
  var REST_AT = [0, 6, 12, 19], REST = (function () {
    var at = [[0, 0], [6, 4.2], [12, 1.8], [19, 7]], out = [];
    for (var i = 0, j = 0; i < 20; i++) { while (at[j + 1][0] < i) j++; out.push(at[j][1] + (at[j + 1][1] - at[j][1]) * (i - at[j][0]) / (at[j + 1][0] - at[j][0])); }
    return out;
  })();

  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function pts(list) { return list.map(function (p) { return (+p[0].toFixed(2)) + ',' + (+p[1].toFixed(2)); }).join(' '); }
  function mix(a, b, t) {
    var x = parseInt(a.slice(1), 16), y = parseInt(b.slice(1), 16), o = '#';
    for (var s = 16; s >= 0; s -= 8) { var c = Math.round(((x >> s) & 255) + (((y >> s) & 255) - ((x >> s) & 255)) * t); o += (c < 16 ? '0' : '') + c.toString(16); }
    return o;
  }

  /* closes (oldest first) -> { rise: 20 heights above the joint, dir: 'up' | 'down' | 'flat' | null, data } */
  function reading(closes) {
    var c = (closes || []).map(Number).filter(function (v) { return isFinite(v) && v > 0; }).slice(-20);
    if (c.length < 5) return { rise: REST, dir: null, data: false };
    var r = c.map(function (v) { return v / c[0] - 1; });
    var top = Math.max.apply(null, r.map(Math.abs));
    var amp = clamp(top * 100 * 0.6, G.AMP * 0.4, G.AMP);     // a quiet month is folded shallower, never flat; 10 % or more uses all the room
    var rise = [];
    for (var j = 0; j < 20; j++) { var x = j * (c.length - 1) / 19, i = Math.floor(x), f = x - i; rise.push((top > 0 ? (r[i] + ((i + 1 < r.length ? r[i + 1] : r[i]) - r[i]) * f) / top : 0) * amp); }
    var last = c[c.length - 1], prev = c[c.length - 2];
    return { rise: rise, dir: last > prev ? 'up' : last < prev ? 'down' : 'flat', data: true };
  }
  var serial = 0;
  function tier(size) { return size >= 200 ? 20 : size >= 96 ? 10 : size >= 56 ? 7 : 5; }

  /* The small drawings, one per pixel grid: the stem's verticals on whole or half pixels, the ribbon one straight ramp.
     a: bar thickness, x0 / yb: the foot of the stem's front face, W / H: arm length and stem height, hj / ht: the ribbon at
     the stem and at its tip, th / dp: its thickness and depth, tile: the length of today's tile. All in pixels. */
  var SMALL = {
    14: { a: 2, x0: 5, yb: 13.5, W: 7, H: 9, hj: 3, ht: 4, th: 1.25, dp: 1, tile: 0 },
    16: { a: 2.5, x0: 5.5, yb: 15.5, W: 8.5, H: 10, hj: 3.25, ht: 4.5, th: 1.25, dp: 1.5, tile: 2.5 },
    22: { a: 3.5, x0: 7.5, yb: 21.5, W: 11.5, H: 14, hj: 4.75, ht: 6.5, th: 1.5, dp: 2, tile: 3 }
  };
  function smallGrid(size) { return size <= 15 ? 14 : size < 22 ? 16 : size < 32 ? 22 : 16; }
  function small(g, tint, mono) {
    var s = SMALL[g], P = function (u, h, d) { return [s.x0 + u - d, s.yb - u / 2 - h - d / 2]; };
    var poly = function (fill, list, op, cls) {
      return '<polygon' + (cls ? ' class="' + cls + '"' : '') + ' fill="' + (mono ? 'currentColor' : fill) + '" stroke="none"' + (mono && mono !== 'flat' && op ? ' fill-opacity="' + op + '"' : '') + ' points="' + pts(list) + '"/>';
    };
    var o = 0.4, ramp = function (u) { return s.hj + (s.ht - s.hj) * (u - s.a) / (s.W - s.a); }, uT = s.W - s.tile;
    var top = [P(s.a, s.hj, 0), P(s.W, s.ht, 0), P(s.W, s.ht, s.dp), P(s.a, s.hj, s.dp)];
    var tile = [P(uT, ramp(uT), 0), P(s.W, s.ht, 0), P(s.W, s.ht, s.dp), P(uT, ramp(uT), s.dp)];
    return poly(GOLD.light, [P(0, s.H, 0), P(0, s.H - o, 0), P(s.W, s.H - o, 0), P(s.W, s.H, 0), P(s.W, s.H, s.a), P(0, s.H, s.a)])        // top of the upper bar, tucked under the face
      + poly(GOLD.deep, [P(0, 0, 0), P(o, 0, 0), P(o, s.H, 0), P(0, s.H, 0), P(0, s.H, s.a), P(0, 0, s.a)], '.5')                          // the dark side
      + poly(GOLD.light, top) + (s.tile && !mono ? poly(tint || GOLD.lit, tile, 0, tint ? 'brand-today' : '') : '')                       // the ribbon and today's tile
      + poly(GOLD.mid, [P(s.a, s.hj, 0), P(s.W, s.ht, 0), P(s.W, s.ht - s.th, 0), P(s.a, s.hj - s.th, 0)], '.78')                         // the ribbon's edge
      + poly(GOLD.mid, [P(0, 0, 0), P(s.a, 0, 0), P(s.a, s.H - s.a, 0), P(s.W, s.H - s.a, 0), P(s.W, s.H, 0), P(0, s.H, 0)], '.78');      // the two bars
  }

  function body(o) {
    var size = o.size || 64, mono = o.mono || false, read = o.reading || reading(o.closes), k = o.k == null ? 1 : o.k;
    var tint = read.dir === 'up' ? UP : read.dir === 'down' ? DOWN : null;
    if (size < 40) { var g = smallGrid(size); return { box: g, html: small(g, tint, mono) }; }
    var T = G.T, W = o.W || G.W, H = o.H || G.H, X0 = 32 - (W - T) / 2, Y0 = 62;
    var P = function (u, h, d) { return [X0 + u - d, Y0 - u / 2 - h - d / 2]; };
    var n = read.data ? tier(size) : REST_AT.length, us = [], hs = [], i, uT = W - G.TILE;
    for (i = 0; i < n; i++) {
      var at = read.data ? Math.round(i * 19 / (n - 1)) : REST_AT[i];             // which of the 20 heights this fold takes; the resting line has its own three folds at every size
      us.push(T + (uT - T) * at / 19);
      hs.push(G.JOINT + read.rise[at]);
      if (i) hs[i] = Math.max(hs[i], hs[i - 1] - 0.8 * (us[i] - us[i - 1]));       // never steeper than the line of sight
    }
    us.push(W); hs.push(hs[n - 1]);                                                // today's tile lies flat
    // k < 1: the ribbon has only come so far out of the stem
    var reach = T + (W - T) * k, m = us.length;
    if (k < 1) {
      for (i = 1; i < m; i++) if (us[i] >= reach) { var f = (reach - us[i - 1]) / (us[i] - us[i - 1]); hs[i] = hs[i - 1] + (hs[i] - hs[i - 1]) * f; us[i] = reach; m = i + 1; break; }
    }
    var html = '', c = function (name) { return mono ? 'currentColor' : name; };
    var rich = !mono && size >= 96 && o.flat !== true, id = 'bm' + (++serial);
    var grad = function (k, a, b, p, q) { return '<linearGradient id="' + id + k + '" gradientUnits="userSpaceOnUse" x1="' + p[0] + '" y1="' + p[1] + '" x2="' + q[0] + '" y2="' + q[1] + '"><stop stop-color="' + a + '"/><stop offset="1" stop-color="' + b + '"/></linearGradient>'; };
    if (rich) html += '<defs>' + grad('t', '#e7bf6f', '#d8a850', P(W, H, T / 2), P(0, H, T / 2)) + grad('s', '#7b5617', '#5c3f0e', P(0, H, T / 2), P(0, 0, T / 2)) + grad('f', '#cb983c', '#ad7b25', P(T / 2, H, 0), P(T / 2, 0, 0)) + '</defs>';
    var paint = function (k, flat) { return rich ? 'url(#' + id + k + ')' : c(flat); };
    var dim = function (op) { return mono && mono !== 'flat' ? ' fill-opacity="' + op + '" stroke-opacity="0"' : ''; };
    var poly = function (fill, list, extra) { return '<polygon fill="' + fill + '" stroke="' + fill + '" stroke-width=".3" stroke-linejoin="round" points="' + pts(list) + '"' + (extra || '') + '/>'; };
    // far to near: the top of the upper bar, the dark side, the ribbon's panels, its edge, then the two bars' faces
    html += poly(paint('t', GOLD.light), [P(0, H, 0), P(W, H, 0), P(W, H, T), P(0, H, T)]);
    html += poly(paint('s', GOLD.deep), [P(0, 0, 0), P(0, H, 0), P(0, H, T), P(0, 0, T)], dim(.5));
    if (k > 0.02) {
      for (i = m - 2; i >= 0; i--) {
        var slope = (hs[i + 1] - hs[i]) / (us[i + 1] - us[i]), last = k === 1 && i === m - 2;
        var tone = last ? mix(GOLD.light, GOLD.lit, 0.35) : slope >= 0 ? mix(GOLD.light, GOLD.lit, clamp(slope * 1.5, 0, 1)) : mix(GOLD.light, GOLD.deep, clamp(-slope * 1.1, 0, 0.8));
        var quad = [P(us[i], hs[i], 0), P(us[i + 1], hs[i + 1], 0), P(us[i + 1], hs[i + 1], G.D), P(us[i], hs[i], G.D)];
        html += poly(c(tone), quad, slope < 0 ? dim(.7) : '');
        if (last && tint && !mono) html += '<polygon class="brand-today" fill="' + tint + '" stroke="none" points="' + pts(quad) + '"/>';
      }
      var edge = [], under = [];
      for (i = 0; i < m; i++) { edge.push(P(us[i], hs[i], 0)); under.unshift(P(us[i], hs[i] - G.TH, 0)); }
      html += poly(c(GOLD.mid), edge.concat(under), dim(.78));
    }
    html += poly(paint('f', GOLD.mid), [P(0, 0, 0), P(T, 0, 0), P(T, H - T, 0), P(W, H - T, 0), P(W, H, 0), P(0, H, 0)], dim(.78));
    if (!mono && size >= 56) {
      // lit edges: the upper bar's, and the ribbon's, which is the chart line
      html += '<g fill="none" stroke="' + GOLD.lit + '" stroke-width="' + (size >= 128 ? 0.5 : 0.7) + '" stroke-linejoin="round" stroke-linecap="round">'
            + '<polyline points="' + pts([P(0.2, H - 0.2, 0), P(W - 0.2, H - 0.2, 0)]) + '"/>' + (rich ? '<polyline stroke="#d3a147" points="' + pts([P(0.2, H - 0.4, 0), P(0.2, 0.2, 0)]) + '"/>' : '') + (k > 0.02 ? '<polyline class="brand-line" points="' + pts(edge) + '"/>' : '') + '</g>';
    }
    return { box: 64, html: html };
  }

  function render(o) {
    o = o || {};
    var size = o.size || 64, b = body(o), read = o.reading || reading(o.closes);
    var cls = 'brand-mark' + (read.dir === 'up' ? ' is-up' : read.dir === 'down' ? ' is-down' : '') + (o.open && read.data ? ' is-open' : '');
    return '<svg class="' + cls + '" xmlns="http://www.w3.org/2000/svg" width="' + size + '" height="' + size + '" viewBox="0 0 ' + b.box + ' ' + b.box + '"'
      + (o.title === '' ? ' aria-hidden="true"' : ' role="img" aria-label="' + (o.title || 'FinSent') + '"') + '>' + b.html + '</svg>';
  }

  var still = function () { return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches; };
  /* Put the mark in `el` (its content is replaced). opts: { size, closes, open, mono, title, intro } */
  function mount(el, opts) {
    opts = opts || {};
    var st = el._brand = { size: opts.size || 64, mono: opts.mono || false, title: opts.title, open: !!opts.open, reading: reading(opts.closes), raf: 0 };
    if (opts.intro && st.size >= 40 && !still()) play(el, 1200); else draw(el, 1);
    return el;
  }
  /* New data for a mounted mark: { closes, open }. A field left out keeps its value. Fewer than 5 closes: the resting line. */
  function update(el, data) {
    var st = el._brand; if (!st) return mount(el, data);
    data = data || {};
    var was = st.open, from = st.reading, to = 'closes' in data ? reading(data.closes) : from;
    if ('open' in data) st.open = !!data.open;
    st.reading = to;
    var moved = to.dir !== from.dir || to.rise.join() !== from.rise.join();
    if (!moved && was === st.open) return el;                    // nothing new: the drawing is left alone, its breathing is not restarted
    if (moved && st.size >= 40 && !still()) return morph(el, from, to, 700);
    cancelAnimationFrame(st.raf); draw(el, 1);
    return el;
  }
  function draw(el, k, read) {
    var st = el._brand;
    el.innerHTML = render({ size: st.size, mono: st.mono, title: st.title, open: st.open && k === 1 && !read, reading: read || st.reading, k: k });
  }
  function run(el, ms, frame) {
    var st = el._brand, t0 = 0; cancelAnimationFrame(st.raf);
    var step = function (now) { t0 = t0 || now; var p = Math.min(1, (now - t0) / ms); frame(p); if (p < 1) st.raf = requestAnimationFrame(step); };
    frame(0); st.raf = requestAnimationFrame(step);
    return el;
  }
  function play(el, ms) { return run(el, ms, function (p) { draw(el, p < 1 ? 1 - Math.pow(1 - p, 3) : 1); }); }
  function morph(el, from, to, ms) {
    return run(el, ms, function (p) {
      var e = 1 - Math.pow(1 - p, 3);
      if (p < 1) draw(el, 1, { rise: to.rise.map(function (v, i) { return from.rise[i] + (v - from.rise[i]) * e; }), dir: to.dir, data: to.data }); else draw(el, 1);
    });
  }
  /* What the app's own answers say. summary: GET /api/market-summary. index: GET /api/live?market=instrument&symbols=XU100.
     bist: GET /api/live?market=bist&symbols=<a listed stock> (only its `session` is read). Any of them may be null. */
  function fromApi(summary, index, bist) {
    var closes = ((summary && summary.index) || []).map(function (r) { return Number(r.v); });
    var row = index && index.rows ? index.rows.filter(function (r) { return r.symbol === 'XU100'; })[0] : null;
    var fresh = !!(row && summary && summary.as_of && String(row.bar_time).slice(0, 10) > String(summary.as_of).slice(0, 10));
    if (fresh) closes.push(Number(row.price));            // the session in progress stands as today's close
    return { closes: closes.slice(-20), open: fresh && !!bist && bist.session === 'open' };
  }

  var api = { render: render, mount: mount, update: update, fromApi: fromApi, reading: reading };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.BrandMark = api;
})(typeof window !== 'undefined' ? window : this);
