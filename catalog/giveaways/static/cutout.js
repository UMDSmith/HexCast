// Cuts the plain background out of a prize picture, in the tab. The soundboard's chroma key goes by hue only, so
// white, grey and black are all the same to it: right for a green screen, wrong for a product photo on white (a
// black power supply would go with the background). This one goes by the colour itself, and by default only takes
// what is connected to the picture's edge, so white print on the product stays.
//
//   HexCutout.run(rgba, w, h, {tolerance, shadows, everywhere, spots}) -> {data, removed, box}
//     rgba       the picture's pixels (not changed)
//     tolerance  0-100: how far from the background's colour still counts as background
//     shadows    also take the soft shadow the product throws on the background (on unless false): the background's
//                colour getting darker little by little, up to the hard step where the product starts
//     everywhere also take the background's colour where the edge does not reach it (gaps between cables)
//     spots      [[x, y], ...] (0-1 of the picture): places clicked; what is connected there and alike goes too
//     data       the new pixels; removed: the share that went (0-1); box: [x, y, w, h] of what is left, or null
//   HexCutout.plainWhite(rgba, w, h) -> is it a picture on white (all four corners)?
(function (root) {
  'use strict';

  function run(src, w, h, opts) {
    opts = opts || {};
    var n = w * h, out = new Uint8ClampedArray(src), label = new Uint8Array(n), stack = new Int32Array(n), cols = [];
    var tol = opts.tolerance == null ? 20 : +opts.tolerance, thr = 4 + Math.max(0, Math.min(100, tol)) * 1.5, thr2 = thr * thr;

    function dist2(i, c) {
      var o = i * 4, r = src[o] - c[0], g = src[o + 1] - c[1], b = src[o + 2] - c[2];
      return r * r + g * g + b * b;
    }
    function clear(i) { return src[i * 4 + 3] < 8; }
    // the average around a point: one noisy pixel does not decide the colour
    function colourAt(x, y) {
      var c = [0, 0, 0], k = 0;
      for (var yy = Math.max(0, y - 1); yy <= Math.min(h - 1, y + 1); yy++)
        for (var xx = Math.max(0, x - 1); xx <= Math.min(w - 1, x + 1); xx++) {
          var o = (yy * w + xx) * 4;
          if (src[o + 3] < 8) continue;
          c[0] += src[o]; c[1] += src[o + 1]; c[2] += src[o + 2]; k++;
        }
      return k ? c.map(function (v) { return v / k; }) : null;
    }
    var shadows = opts.shadows !== false;
    function shade(i, from, c) {
      var o = i * 4, f = from * 4, k = (src[o] + src[o + 1] + src[o + 2]) / (c[0] + c[1] + c[2] + 1);
      if (k < 0.4 || k > 1.03) return false;
      for (var q = 0; q < 3; q++)
        if (Math.abs(src[o + q] - src[f + q]) > 8 || Math.abs(src[o + q] - c[q] * k) > 14) return false;
      return true;
    }
    function flood(starts, id, c) {
      var top = 0;
      function visit(i, from) {
        if (label[i] || !(clear(i) || dist2(i, c) <= thr2 || (shadows && from >= 0 && shade(i, from, c)))) return;
        label[i] = id; stack[top++] = i;
      }
      starts.forEach(function (s) { visit(s, -1); });
      while (top) {
        var i = stack[--top], x = i % w;
        if (x > 0) visit(i - 1, i);
        if (x < w - 1) visit(i + 1, i);
        if (i >= w) visit(i - w, i);
        if (i < n - w) visit(i + w, i);
      }
    }

    var edge = [], x, y, i;
    for (x = 0; x < w; x++) edge.push(x, (h - 1) * w + x);
    for (y = 1; y < h - 1; y++) edge.push(y * w, y * w + w - 1);
    [[0, 0], [w - 1, 0], [0, h - 1], [w - 1, h - 1]].forEach(function (p) {
      var c = colourAt(p[0], p[1]);
      if (!c || label[p[1] * w + p[0]]) return;              // see-through already, or taken with another corner
      cols.push(c); flood(edge, cols.length, c);
    });
    (opts.spots || []).slice(0, 60).forEach(function (s) {
      var px = Math.max(0, Math.min(w - 1, Math.round(s[0] * (w - 1)))), py = Math.max(0, Math.min(h - 1, Math.round(s[1] * (h - 1))));
      var c = colourAt(px, py);
      if (!c || label[py * w + px]) return;
      cols.push(c); flood([py * w + px], cols.length, c);
    });
    if (opts.everywhere) {
      for (i = 0; i < n; i++)
        for (var k = 0; k < cols.length && !label[i]; k++) if (dist2(i, cols[k]) <= thr2) label[i] = k + 1;
    }

    // Specks: tiny bits left on their own (noise in a jpg's background) go too.
    var least = Math.min(60, n * 0.0002), seen = new Uint8Array(n);
    for (var s0 = 0; cols.length && s0 < n; s0++) {
      if (label[s0] || seen[s0]) continue;
      var head = 0, tail = 0;
      seen[s0] = 1; stack[tail++] = s0;
      while (head < tail) {
        var at = stack[head++], ax = at % w;
        [ax > 0 ? at - 1 : -1, ax < w - 1 ? at + 1 : -1, at - w, at + w < n ? at + w : -1].forEach(function (nb) {
          if (nb >= 0 && !label[nb] && !seen[nb]) { seen[nb] = 1; stack[tail++] = nb; }
        });
      }
      if (tail < least) for (head = 0; head < tail; head++) label[stack[head]] = 1;
    }

    // The rim: its pixels are a blend of the product and the background. How much of each comes from the most
    // product-like pixel next to it; the background's part is taken out, so no light fringe is left.
    var removed = 0, x0 = w, y0 = h, x1 = -1, y1 = -1;
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) {
      i = y * w + x;
      var o = i * 4;
      if (label[i]) { out[o + 3] = 0; removed++; continue; }
      var id = 0, near = 9, xx, yy, j;
      for (yy = Math.max(0, y - 2); yy <= Math.min(h - 1, y + 2); yy++)
        for (xx = Math.max(0, x - 2); xx <= Math.min(w - 1, x + 2); xx++) {
          j = label[yy * w + xx];
          var d = (yy - y) * (yy - y) + (xx - x) * (xx - x);
          if (j && d < near) { near = d; id = j; }
        }
      if (id) {
        var bg = cols[id - 1], own = Math.sqrt(dist2(i, bg)), far = own;
        for (yy = Math.max(0, y - 3); yy <= Math.min(h - 1, y + 3); yy++)
          for (xx = Math.max(0, x - 3); xx <= Math.min(w - 1, x + 3); xx++) {
            j = yy * w + xx;
            if (!label[j] && !clear(j)) far = Math.max(far, Math.sqrt(dist2(j, bg)));
          }
        var a = far > 0 ? own / far : 1;
        if (a < 0.06) a = 0;
        else for (var q = 0; q < 3; q++) out[o + q] = bg[q] + (src[o + q] - bg[q]) / a;
        out[o + 3] = src[o + 3] * a;
      }
      if (out[o + 3] > 8) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
    }
    return {data: out, removed: removed / n, box: x1 < 0 ? null : [x0, y0, x1 - x0 + 1, y1 - y0 + 1]};
  }

  function plainWhite(d, w, h) {
    return [0, w - 1, (h - 1) * w, h * w - 1].every(function (i) {
      return d[i * 4 + 3] > 250 && Math.min(d[i * 4], d[i * 4 + 1], d[i * 4 + 2]) > 235;
    });
  }

  root.HexCutout = {run: run, plainWhite: plainWhite};
})(typeof window === 'undefined' ? globalThis : window);
