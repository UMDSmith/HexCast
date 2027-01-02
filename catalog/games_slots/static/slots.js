/*
 * Hexcast Games — Slot Machine renderer                     static/slots.js
 *
 * Shared by the OBS overlay (/games/overlay) and the control panel (/games#slots).
 * Plain browser script: no modules, no dependencies, no build step.
 *
 * Registers window.HexGames.slots:
 *
 *   BASE_W, BASE_H            scene size in stage px at scale 1 (1300 x 980)
 *   THEMES                    { infernal, vegas, neon, cyberpunk, royal, frost }
 *   DEFAULTS, APPEARANCE      same values / keys as the backend
 *   LINES                     the five win lines ([row, column] places), same order as the backend
 *   drawFace(c, img, sym, x, y, w, h)   a picture framed the way the reels frame it (the tab's editor uses it)
 *   create(container, config, opts) -> instance      opts: {sound: true}
 *
 *   instance.setConfig(cfg)   instance.resize()    instance.setState(STATE)
 *   instance.reset()          instance.destroy()
 *
 * setState() takes the game's whole STATE (the server's state_view()). Everything on screen is a function of
 * the state and the time since its phase started, so a late join lands on the same frame as every other overlay.
 *
 * The roll (phase "spinning", `roll.ms` long) turns to exactly the nine pictures the server sent (roll.grid); the
 * seed only picks what flies by. The lever goes down, the reels start one after the other and stop left to right;
 * with two of a kind on a line the last reel glows. Then the phase "over": the winning lines light up, the winner
 * talks (its mouth-open picture follows the voice) and coins pour out.
 *
 * Smoothness: every picture is drawn ONCE into a tile of the size it has on screen (plus a smeared copy for the
 * fast part); the reels only ever move those tiles. The cabinet is one cached picture too.
 */
(function (root) {
  'use strict';

  var HG = root.HexGames || (root.HexGames = {});
  var BASE_W = 1300, BASE_H = 980, TAU = Math.PI * 2;

  var DEFAULTS = {
    x: 50, y: 50, scale: 0.85, theme: 'infernal', color_body: '', color_trim: '', color_light: '', title: 'Hell Slots', show_rules: true,
    show_players: true, players_max: 8, show_pays: true, show_history: true, show_say: true, sfx: true, sfx_volume: 0.6, voice_volume: 1,
    hide_when_idle: true, commands_text: '', bet_seconds: 15, spin_seconds: 6.5, result_seconds: 8, lose_seconds: 4, currency: 'coins', big_win: 15
  };
  var APPEARANCE = ['x', 'y', 'scale', 'theme', 'color_body', 'color_trim', 'color_light', 'title', 'show_rules', 'show_players', 'players_max',
    'show_pays', 'show_history', 'show_say', 'sfx', 'sfx_volume'];
  var LINES = [[[1, 0], [1, 1], [1, 2]], [[0, 0], [0, 1], [0, 2]], [[2, 0], [2, 1], [2, 2]], [[0, 0], [1, 1], [2, 2]], [[2, 0], [1, 1], [0, 2]]];

  // body: the painted metal (light, main, dark) · trim: the bright metal (highlight, main, dark) · light: bulbs, neon, display
  // paper: the reels (centre, edge) · topper / lever: which shapes the machine wears
  var SANS = "'Trebuchet MS','Segoe UI',system-ui,sans-serif", SERIF = "'Palatino Linotype','Book Antiqua',Palatino,Georgia,serif", SLAB = "'Rockwell','Roboto Slab','Bookman Old Style',Georgia,serif",
    TECH = "'Bahnschrift','DIN Alternate','Rajdhani','Roboto Condensed','Segoe UI',system-ui,sans-serif";
  var THEMES = {
    infernal: { font: SANS, fontTitle: SERIF, body: ['#6b1512', '#3a0a0b', '#120304'], trim: ['#ffe2a0', '#c98a2e', '#4a2508'], light: '#ff9a2e', light2: '#ff3b1c',
      paper: ['#fff3dc', '#d9b98c'], ink: '#fff1df', dim: '#d6b094', panel: 'rgba(24,6,5,.88)', line: 'rgba(255,146,60,.42)', good: '#ffd34f', bad: '#ff6a55', topper: 'horns', lever: 'skull', fire: true },
    vegas: { font: SANS, fontTitle: SLAB, body: ['#f0383f', '#b50f1f', '#4c0410'], trim: ['#ffffff', '#c3cbd6', '#525c6b'], light: '#ffd84a', light2: '#ff4d8d',
      paper: ['#ffffff', '#d9dde6'], ink: '#fff8ee', dim: '#e5bcc0', panel: 'rgba(48,4,14,.88)', line: 'rgba(255,216,74,.45)', good: '#ffe15a', bad: '#ff8b8b', topper: 'star', lever: 'ball' },
    neon: { font: SANS, fontTitle: SANS, body: ['#2a2145', '#15102a', '#05030d'], trim: ['#e9b8ff', '#9a3dff', '#2c0b5c'], light: '#4dff9a', light2: '#ff3df0',
      paper: ['#cfc3f2', '#54418f'], ink: '#f4edff', dim: '#b3a2dd', panel: 'rgba(12,7,28,.88)', line: 'rgba(164,92,255,.55)', good: '#5dffa6', bad: '#ff6f9f', topper: 'hex', lever: 'gem', tubes: true },
    cyberpunk: { font: TECH, fontTitle: TECH, body: ['#3d4452', '#171b24', '#050609'], trim: ['#fffcae', '#f7e600', '#5f5600'], light: '#00e5ff', light2: '#ff2a6d',
      paper: ['#e6faff', '#6c8ba0'], ink: '#ecfcff', dim: '#93b9c8', panel: 'rgba(8,11,18,.9)', line: 'rgba(247,230,0,.55)', good: '#f7e600', bad: '#ff5c8d', topper: 'fins', lever: 'gem', tubes: true, cyber: true },
    royal: { font: SANS, fontTitle: SERIF, body: ['#3b3f9c', '#1b1d5c', '#080921'], trim: ['#fff6c9', '#e0b13c', '#6b4308'], light: '#ffe27a', light2: '#7fb4ff',
      paper: ['#fffaf0', '#e2d2a8'], ink: '#f7f3ff', dim: '#b9bbe4', panel: 'rgba(10,11,40,.88)', line: 'rgba(224,177,60,.5)', good: '#ffe27a', bad: '#ff8b8b', topper: 'crown', lever: 'ball' },
    frost: { font: SANS, fontTitle: SERIF, body: ['#5aa9d6', '#1c5b8c', '#06213d'], trim: ['#ffffff', '#a9d6f0', '#33688f'], light: '#b9f3ff', light2: '#5a8bff',
      paper: ['#ffffff', '#c3dff0'], ink: '#f0fbff', dim: '#a9cbe0', panel: 'rgba(5,24,46,.88)', line: 'rgba(150,220,255,.5)', good: '#a8fff0', bad: '#ff8fa8', topper: 'ice', lever: 'gem' }
  };

  // scene layout (base px)
  var CX = 650, CW = 176, CH = 150, GAP = 8, RX = CX - (CW * 3 + GAP * 2) / 2, RY = 302, RW = CW * 3 + GAP * 2, RH = CH * 3;
  var LED = { x: 396, y: 782, w: 508, h: 46 };

  // ------------------------------------------------------------------ helpers
  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }
  function merge(a, b) { var o = {}, k; for (k in a) if (has(a, k)) o[k] = a[k]; if (b) for (k in b) if (has(b, k) && b[k] != null) o[k] = b[k]; return o; }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function smooth(a, b, x) { var t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }
  function easeOut(t) { t = clamp(t, 0, 1); return 1 - Math.pow(1 - t, 3); }
  function backOut(t) { t = clamp(t, 0, 1) - 1; return 1 + 2.7 * t * t * t + 1.7 * t * t; }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; });
  }
  function fmt(n) { n = Math.round(+n || 0); return (n < 0 ? '−' : '') + String(Math.abs(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function signed(n) { n = Math.round(+n || 0); return (n > 0 ? '+' : '') + fmt(n); }
  function mult(m) { m = +m || 0; return '×' + (m >= 100 ? String(Math.round(m)) : String(Math.round(m * 100) / 100)); }
  function hash(n) { var x = Math.sin(n * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); }
  function now() { return (root.performance && root.performance.now) ? root.performance.now() : Date.now(); }
  var raf = root.requestAnimationFrame ? root.requestAnimationFrame.bind(root) : function (f) { return setTimeout(function () { f(now()); }, 16); };
  var caf = root.cancelAnimationFrame ? root.cancelAnimationFrame.bind(root) : clearTimeout;
  function doc() { return root.document || null; }
  function rgb(s) { var n = parseInt(String(s).slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
  function rgba(s, a) { var c = rgb(s); return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')'; }
  function mix(a, b, t) {
    a = rgb(a); b = rgb(b);
    return '#' + [0, 1, 2].map(function (i) { return ('0' + Math.round(a[i] + (b[i] - a[i]) * t).toString(16)).slice(-2); }).join('');
  }
  function canvas(w, h) { var c = doc().createElement('canvas'); c.width = Math.max(1, Math.round(w)); c.height = Math.max(1, Math.round(h)); return c; }
  function rr(c, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath();
  }
  function rrp(c, x, y, w, h, r) { c.beginPath(); rr(c, x, y, w, h, r); }
  function vgrad(c, y0, y1, stops) { var g = c.createLinearGradient(0, y0, 0, y1); stops.forEach(function (s) { g.addColorStop(s[0], s[1]); }); return g; }
  function hgrad(c, x0, x1, stops) { var g = c.createLinearGradient(x0, 0, x1, 0); stops.forEach(function (s) { g.addColorStop(s[0], s[1]); }); return g; }
  var GLOWS = {};
  function glow(c, color, x, y, r, a) {                          // a soft round light (one cached sprite per colour)
    var s = GLOWS[color];
    if (!s) {
      s = GLOWS[color] = canvas(64, 64);
      var g = s.getContext('2d'), q = g.createRadialGradient(32, 32, 0, 32, 32, 32);
      q.addColorStop(0, rgba(color, 1)); q.addColorStop(0.25, rgba(color, 0.55)); q.addColorStop(0.6, rgba(color, 0.14)); q.addColorStop(1, rgba(color, 0));
      g.fillStyle = q; g.fillRect(0, 0, 64, 64);
    }
    if (a <= 0.004) return;
    c.globalAlpha = Math.min(1, a); c.drawImage(s, x - r, y - r, r * 2, r * 2); c.globalAlpha = 1;
  }

  // The theme with the streamer's own colours over it.
  function themeOf(cfg) {
    var th = merge(THEMES[cfg.theme] || THEMES.infernal, null);
    var b = /^#[0-9a-f]{6}$/i.test(cfg.color_body || '') && cfg.color_body, t = /^#[0-9a-f]{6}$/i.test(cfg.color_trim || '') && cfg.color_trim,
      l = /^#[0-9a-f]{6}$/i.test(cfg.color_light || '') && cfg.color_light;
    if (b) { th.body = [mix(b, '#ffffff', 0.22), b, mix(b, '#000000', 0.72)]; var p = rgb(mix(b, '#000000', 0.8)); th.panel = 'rgba(' + p.join(',') + ',.88)'; }
    if (t) { th.trim = [mix(t, '#ffffff', 0.62), t, mix(t, '#000000', 0.64)]; }
    if (l) { th.light = l; th.light2 = mix(l, '#ffffff', 0.35); th.line = rgba(l, 0.45); }
    return th;
  }

  // ------------------------------------------------------------------ the cabinet (drawn once per size / theme / title)
  // a bevelled metal edge along the current path
  function bevel(c, th, w, y0, y1) {
    c.lineJoin = 'round';
    c.strokeStyle = 'rgba(0,0,0,.6)'; c.lineWidth = w + 5; c.stroke();
    c.strokeStyle = vgrad(c, y0, y1, [[0, th.trim[0]], [0.18, th.trim[1]], [0.5, th.trim[2]], [0.72, th.trim[1]], [0.9, th.trim[0]], [1, th.trim[1]]]);
    c.lineWidth = w; c.stroke();
    c.strokeStyle = rgba(th.trim[0], 0.55); c.lineWidth = Math.max(1, w * 0.16); c.stroke();
  }
  function bodyPath(c) {                                          // shoulders, waist, foot
    c.beginPath();
    c.moveTo(352, 258);
    c.bezierCurveTo(330, 300, 326, 420, 332, 560); c.bezierCurveTo(336, 690, 326, 760, 304, 838); c.lineTo(296, 930);
    c.quadraticCurveTo(296, 944, 310, 944); c.lineTo(990, 944); c.quadraticCurveTo(1004, 944, 1004, 930);
    c.lineTo(996, 838); c.bezierCurveTo(974, 760, 964, 690, 968, 560); c.bezierCurveTo(974, 420, 970, 300, 948, 258);
    c.closePath();
  }
  function signPath(c, o) {                                       // the arched sign (o: grown outward by)
    c.beginPath();
    c.moveTo(372 - o, 250 + o); c.lineTo(362 - o, 160);
    c.bezierCurveTo(360 - o, 120 - o, 392 - o, 104 - o, 430, 98 - o);
    c.bezierCurveTo(540, 74 - o, 760, 74 - o, 870, 98 - o);
    c.bezierCurveTo(908 + o, 104 - o, 940 + o, 120 - o, 938 + o, 160);
    c.lineTo(928 + o, 250 + o); c.closePath();
  }

  function rivet(c, th, x, y, r) {
    var g = c.createRadialGradient(x - r * 0.35, y - r * 0.4, 0, x, y, r);
    g.addColorStop(0, th.trim[0]); g.addColorStop(0.5, th.trim[1]); g.addColorStop(1, th.trim[2]);
    c.beginPath(); c.arc(x, y, r + 1.4, 0, TAU); c.fillStyle = 'rgba(0,0,0,.55)'; c.fill();
    c.beginPath(); c.arc(x, y, r, 0, TAU); c.fillStyle = g; c.fill();
  }

  var TOPPERS = {
    horns: function (c, th) {
      [1, -1].forEach(function (s) {
        c.save(); c.translate(CX, 0); c.scale(s, 1);
        c.beginPath(); c.moveTo(196, 116); c.bezierCurveTo(262, 112, 306, 84, 308, 8); c.bezierCurveTo(352, 78, 338, 158, 272, 188); c.closePath();
        c.fillStyle = hgrad(c, 200, 335, [[0, '#2a0d0b'], [0.45, mix(th.body[0], '#000000', 0.2)], [0.75, mix(th.body[0], '#ffb27a', 0.45)], [1, '#1c0605']]);
        c.fill(); c.lineWidth = 5; c.strokeStyle = '#0c0202'; c.lineJoin = 'round'; c.stroke();
        c.save(); c.clip(); c.lineWidth = 4; c.strokeStyle = 'rgba(0,0,0,.42)';
        for (var i = 0; i < 9; i++) { var y = 178 - i * 18; c.beginPath(); c.moveTo(190 + i * 9, y - 44 + i * 2); c.quadraticCurveTo(286 + i * 2, y - 10, 356, y - 30); c.stroke(); }
        c.lineWidth = 5; c.strokeStyle = 'rgba(255,214,168,.32)'; c.beginPath(); c.moveTo(288, 172); c.bezierCurveTo(330, 140, 334, 80, 312, 24); c.stroke();
        c.restore(); c.restore();
      });
    },
    star: function (c, th) {
      var i, a;
      for (i = 0; i < 11; i++) {
        a = -Math.PI + (i + 0.5) * Math.PI / 11; var w = 0.07, far = i % 2 ? 122 : 98, y0 = 66;
        c.beginPath(); c.moveTo(CX + Math.cos(a - w) * 34, y0 + Math.sin(a - w) * 34); c.lineTo(CX + Math.cos(a) * far, y0 + Math.sin(a) * far * 0.52); c.lineTo(CX + Math.cos(a + w) * 34, y0 + Math.sin(a + w) * 34); c.closePath();
        c.fillStyle = i % 2 ? th.light : th.light2; c.fill(); c.lineWidth = 2; c.strokeStyle = 'rgba(0,0,0,.5)'; c.stroke();
      }
      c.beginPath();
      for (i = 0; i < 10; i++) { a = -Math.PI / 2 + i * Math.PI / 5; var r = i % 2 ? 22 : 50; c.lineTo(CX + Math.cos(a) * r, 64 + Math.sin(a) * r); }
      c.closePath(); c.fillStyle = vgrad(c, 10, 110, [[0, '#fffbe0'], [0.5, th.light], [1, mix(th.light, '#7a3a00', 0.6)]]); c.fill(); c.lineWidth = 5; c.lineJoin = 'round'; c.strokeStyle = th.trim[2]; c.stroke();
    },
    hex: function (c, th) {
      function hexa(x, y, r) { c.beginPath(); for (var i = 0; i < 6; i++) c.lineTo(x + Math.cos(i * Math.PI / 3 + Math.PI / 6) * r, y + Math.sin(i * Math.PI / 3 + Math.PI / 6) * r); c.closePath(); }
      [[CX - 66, 72, 27, th.light2], [CX + 66, 72, 27, th.light2], [CX, 58, 44, th.light]].forEach(function (h) {
        hexa(h[0], h[1], h[2]); c.fillStyle = 'rgba(8,4,20,.95)'; c.fill();
        c.lineJoin = 'round'; c.strokeStyle = rgba(h[3], 0.25); c.lineWidth = 14; c.stroke(); c.strokeStyle = h[3]; c.lineWidth = 5; c.stroke(); c.strokeStyle = 'rgba(255,255,255,.85)'; c.lineWidth = 1.6; c.stroke();
      });
      hexa(CX, 58, 22); c.strokeStyle = rgba(th.light2, 0.9); c.lineWidth = 4; c.stroke();
    },
    crown: function (c, th) {
      c.beginPath(); c.moveTo(560, 104); c.lineTo(540, 34); c.lineTo(596, 66); c.lineTo(650, 10); c.lineTo(704, 66); c.lineTo(760, 34); c.lineTo(740, 104); c.closePath();
      c.fillStyle = vgrad(c, 10, 110, [[0, th.trim[0]], [0.5, th.trim[1]], [1, th.trim[2]]]); c.fill(); c.lineJoin = 'round'; c.lineWidth = 5; c.strokeStyle = '#2a1602'; c.stroke();
      [[540, 32, 9, th.light2], [650, 12, 12, '#ff3d5a'], [760, 32, 9, th.light2], [650, 72, 11, '#ff3d5a'], [600, 82, 7, th.light2], [700, 82, 7, th.light2]].forEach(function (j) {
        var g = c.createRadialGradient(j[0] - j[2] * 0.3, j[1] - j[2] * 0.4, 0, j[0], j[1], j[2]); g.addColorStop(0, '#fff'); g.addColorStop(0.3, j[3]); g.addColorStop(1, mix(j[3], '#000000', 0.6));
        c.beginPath(); c.arc(j[0], j[1], j[2], 0, TAU); c.fillStyle = g; c.fill(); c.lineWidth = 2.5; c.strokeStyle = '#2a1602'; c.stroke();
      });
    },
    fins: function (c, th) {                                      // angular plates and an aerial on each side
      [1, -1].forEach(function (s) {
        c.save(); c.translate(CX, 0); c.scale(s, 1); c.lineJoin = 'miter';
        c.strokeStyle = '#07080c'; c.lineWidth = 9; c.beginPath(); c.moveTo(262, 110); c.lineTo(262, 14); c.stroke(); c.strokeStyle = th.trim[1]; c.lineWidth = 3.5; c.stroke();
        glow(c, th.light2, 262, 14, 26, 0.9); c.beginPath(); c.arc(262, 14, 5.5, 0, TAU); c.fillStyle = '#ffffff'; c.fill();
        c.beginPath(); c.moveTo(168, 120); c.lineTo(214, 44); c.lineTo(246, 44); c.lineTo(232, 78); c.lineTo(300, 78); c.lineTo(336, 128); c.lineTo(322, 206); c.lineTo(270, 206); c.closePath();
        c.fillStyle = vgrad(c, 44, 206, [[0, th.trim[0]], [0.35, th.trim[1]], [1, th.trim[2]]]); c.fill(); c.lineWidth = 6; c.strokeStyle = '#07080c'; c.stroke();
        c.beginPath(); c.moveTo(304, 94); c.lineTo(322, 128); c.lineTo(312, 190); c.strokeStyle = rgba(th.light, 0.35); c.lineWidth = 11; c.stroke(); c.strokeStyle = th.light; c.lineWidth = 4; c.stroke();
        c.fillStyle = '#07080c'; for (var i = 0; i < 3; i++) { c.beginPath(); c.moveTo(216 + i * 9, 54); c.lineTo(221 + i * 9, 54); c.lineTo(211 + i * 9, 72); c.lineTo(206 + i * 9, 72); c.closePath(); c.fill(); }
        c.restore();
      });
    },
    ice: function (c, th) {
      [[-190, 60, 26, -0.28], [190, 60, 26, 0.28], [-120, 76, 30, -0.18], [120, 76, 30, 0.18], [-58, 84, 34, -0.08], [58, 84, 34, 0.08], [0, 98, 42, 0]].forEach(function (p) {
        c.save(); c.translate(CX + p[0], 112); c.rotate(p[3]);
        c.beginPath(); c.moveTo(-p[2] * 0.6, 10); c.lineTo(-p[2] * 0.5, -p[1] * 0.6); c.lineTo(0, -p[1]); c.lineTo(p[2] * 0.5, -p[1] * 0.6); c.lineTo(p[2] * 0.6, 10); c.closePath();
        c.fillStyle = hgrad(c, -p[2] * 0.6, p[2] * 0.6, [[0, '#eafcff'], [0.45, th.light], [0.55, '#7cc4ea'], [1, '#2b6fa6']]); c.fill(); c.lineWidth = 3; c.lineJoin = 'round'; c.strokeStyle = 'rgba(6,33,61,.8)'; c.stroke();
        c.beginPath(); c.moveTo(0, -p[1]); c.lineTo(0, 10); c.strokeStyle = 'rgba(255,255,255,.65)'; c.lineWidth = 1.6; c.stroke(); c.restore();
      });
    }
  };

  var FRONT = { star: 1, hex: 1 };                                // these sit on the sign's top edge, in front of it (and of its middle bulbs)
  function drawCabinet(c, th, title) {
    var i, g;
    // the light it throws on the scene, the shadow at its foot
    g = c.createRadialGradient(CX, 480, 180, CX, 480, 560); g.addColorStop(0, rgba(th.light2, 0.2)); g.addColorStop(0.6, rgba(th.light2, 0.07)); g.addColorStop(1, rgba(th.light2, 0));
    c.fillStyle = g; c.fillRect(60, 0, 1180, BASE_H);
    c.save(); c.translate(CX, 950); c.scale(1, 0.055); g = c.createRadialGradient(0, 0, 100, 0, 0, 410); g.addColorStop(0, 'rgba(0,0,0,.75)'); g.addColorStop(1, 'rgba(0,0,0,0)');
    c.fillStyle = g; c.beginPath(); c.arc(0, 0, 410, 0, TAU); c.fill(); c.restore();

    if (!FRONT[th.topper]) (TOPPERS[th.topper] || TOPPERS.horns)(c, th);

    // the body
    bodyPath(c); c.fillStyle = hgrad(c, 296, 1004, [[0, th.body[2]], [0.08, th.body[1]], [0.16, th.body[0]], [0.3, th.body[1]], [0.7, th.body[1]], [0.84, th.body[0]], [0.92, th.body[1]], [1, th.body[2]]]); c.fill();
    c.save(); c.clip();
    c.fillStyle = vgrad(c, 258, 944, [[0, 'rgba(255,255,255,.14)'], [0.12, 'rgba(255,255,255,0)'], [0.7, 'rgba(0,0,0,0)'], [1, 'rgba(0,0,0,.55)']]); c.fillRect(280, 250, 740, 700);
    c.strokeStyle = 'rgba(255,255,255,.10)'; c.lineWidth = 10; c.beginPath(); c.moveTo(350, 280); c.bezierCurveTo(338, 420, 346, 700, 322, 850); c.stroke();
    c.restore();
    bodyPath(c); bevel(c, th, 9, 258, 944);

    // the window: a deep frame
    rrp(c, RX - 22, RY - 20, RW + 44, RH + 40, 26); c.fillStyle = vgrad(c, RY - 20, RY + RH + 20, [[0, th.body[2]], [0.5, '#000000'], [1, th.body[2]]]); c.fill();
    bevel(c, th, 13, RY - 20, RY + RH + 20);
    rrp(c, RX - 7, RY - 7, RW + 14, RH + 14, 12); c.fillStyle = '#050202'; c.fill();
    c.strokeStyle = rgba(th.trim[1], 0.8); c.lineWidth = 2; c.stroke();
    [[RX - 22, RY - 20], [RX + RW + 22, RY - 20], [RX - 22, RY + RH + 20], [RX + RW + 22, RY + RH + 20]].forEach(function (p) { rivet(c, th, p[0] + (p[0] < CX ? 8 : -8), p[1] + (p[1] < 500 ? 8 : -8), 6); });
    // the line markers beside the window
    for (i = 0; i < 3; i++) {
      [-1, 1].forEach(function (s) {
        var x = s < 0 ? RX - 30 : RX + RW + 30, y = RY + CH * (i + 0.5);
        c.beginPath(); c.moveTo(x - s * -9, y); c.lineTo(x + s * 9, y - 11); c.lineTo(x + s * 9, y + 11); c.closePath();
        c.fillStyle = th.light; c.fill(); c.lineWidth = 2; c.strokeStyle = 'rgba(0,0,0,.65)'; c.stroke();
      });
    }

    // the display strip
    rrp(c, LED.x - 9, LED.y - 9, LED.w + 18, LED.h + 18, 14); c.fillStyle = '#0a0504'; c.fill(); bevel(c, th, 6, LED.y - 9, LED.y + LED.h + 9);
    rrp(c, LED.x, LED.y, LED.w, LED.h, 8); c.fillStyle = vgrad(c, LED.y, LED.y + LED.h, [[0, '#050303'], [1, mix(th.light, '#000000', 0.9)]]); c.fill();

    // the console: a ledge with three buttons, the coin tray under it
    c.beginPath(); c.moveTo(326, 846); c.lineTo(974, 846); c.lineTo(994, 880); c.lineTo(306, 880); c.closePath();
    c.fillStyle = vgrad(c, 846, 880, [[0, mix(th.body[0], '#ffffff', 0.12)], [0.5, th.body[1]], [1, th.body[2]]]); c.fill();
    if (th.cyber) {                                               // hazard stripes, but not behind the coins in play
      c.save(); c.clip();
      [[290, 512], [788, 1010]].forEach(function (z) {
        c.save(); c.beginPath(); c.rect(z[0], 846, z[1] - z[0], 34); c.clip(); c.fillStyle = th.trim[1]; c.fillRect(z[0], 846, 230, 34); c.fillStyle = '#0a0c11';
        for (var q = z[0] - 40; q < z[1]; q += 30) { c.beginPath(); c.moveTo(q, 880); c.lineTo(q + 15, 880); c.lineTo(q + 49, 846); c.lineTo(q + 34, 846); c.closePath(); c.fill(); }
        c.fillStyle = vgrad(c, 846, 880, [[0, 'rgba(0,0,0,0)'], [1, 'rgba(0,0,0,.5)']]); c.fillRect(z[0], 846, 230, 34); c.restore();
      });
      c.restore(); c.beginPath(); c.moveTo(326, 846); c.lineTo(974, 846); c.lineTo(994, 880); c.lineTo(306, 880); c.closePath();
    }
    c.lineWidth = 2; c.strokeStyle = rgba(th.trim[1], 0.7); c.stroke();
    [[384, th.light2], [454, th.light], [846, th.light], [916, th.light2]].forEach(function (b) {
      c.save(); c.translate(b[0], 861); c.scale(1, 0.5);
      c.beginPath(); c.arc(0, 0, 25, 0, TAU); c.fillStyle = th.trim[2]; c.fill(); c.beginPath(); c.arc(0, -3, 23, 0, TAU); c.fillStyle = vgrad(c, -26, 20, [[0, th.trim[0]], [1, th.trim[1]]]); c.fill();
      g = c.createRadialGradient(-5, -14, 1, 0, -7, 19); g.addColorStop(0, '#ffffff'); g.addColorStop(0.35, b[1]); g.addColorStop(1, mix(b[1], '#000000', 0.55)); c.beginPath(); c.arc(0, -7, 18, 0, TAU); c.fillStyle = g; c.fill(); c.restore();
    });
    rrp(c, 470, 888, 360, 46, 22); c.fillStyle = vgrad(c, 888, 934, [[0, '#000000'], [1, mix(th.body[1], '#000000', 0.35)]]); c.fill(); bevel(c, th, 6, 888, 934);
    [[340, 912], [388, 912], [912, 912], [960, 912]].forEach(function (p) { rivet(c, th, p[0], p[1], 5); });

    // the sign
    signPath(c, 14); c.fillStyle = vgrad(c, 70, 264, [[0, th.body[0]], [0.5, th.body[1]], [1, th.body[2]]]); c.fill(); bevel(c, th, 9, 70, 264);
    signPath(c, -14); c.fillStyle = vgrad(c, 100, 240, [[0, '#0b0403'], [0.55, mix(th.light2, '#000000', 0.82)], [1, '#0b0403']]); c.fill(); c.lineWidth = 3; c.strokeStyle = rgba(th.trim[1], 0.9); c.stroke();
    c.save(); signPath(c, -14); c.clip();
    g = c.createRadialGradient(CX, 180, 10, CX, 180, 290); g.addColorStop(0, rgba(th.light, 0.42)); g.addColorStop(1, rgba(th.light, 0)); c.fillStyle = g; c.fillRect(330, 60, 640, 200);
    if (th.topper === 'star' || th.topper === 'crown') { c.strokeStyle = rgba(th.light, 0.1); c.lineWidth = 10; for (i = 0; i < 26; i++) { var a = Math.PI + i * Math.PI / 25; c.beginPath(); c.moveTo(CX, 250); c.lineTo(CX + Math.cos(a) * 420, 250 + Math.sin(a) * 420); c.stroke(); } }
    c.restore();
    if (FRONT[th.topper]) TOPPERS[th.topper](c, th);
    // its name, as large as fits
    var size = 78, max = 470;
    c.textAlign = 'center'; c.textBaseline = 'middle';
    do { c.font = '900 ' + size + 'px ' + th.fontTitle; if (c.measureText(title).width <= max) break; size -= 2; } while (size > 18);
    var ty = 180;
    c.lineJoin = 'round';
    if (th.cyber) {                                               // a picture tube that has seen better days: the colours come apart
      c.fillStyle = '#05060a'; c.fillText(title, CX + 5, ty + 6);
      c.globalCompositeOperation = 'lighter'; c.fillStyle = rgba(th.light, 0.9); c.fillText(title, CX - 5, ty - 1); c.fillStyle = rgba(th.light2, 0.95); c.fillText(title, CX + 5, ty + 2); c.globalCompositeOperation = 'source-over';
      c.fillStyle = vgrad(c, ty - size * 0.45, ty + size * 0.45, [[0, th.trim[0]], [0.5, th.trim[1]], [1, th.trim[1]]]); c.fillText(title, CX, ty);
      c.save(); signPath(c, -14); c.clip(); c.fillStyle = 'rgba(0,0,0,.24)'; for (i = 90; i < 250; i += 4) c.fillRect(340, i, 620, 1.5); c.restore();
    } else {
    c.strokeStyle = 'rgba(0,0,0,.85)'; c.lineWidth = size * 0.2; c.strokeText(title, CX, ty + size * 0.05);
    c.strokeStyle = th.light2; c.lineWidth = size * 0.1; c.strokeText(title, CX, ty);
    c.fillStyle = vgrad(c, ty - size * 0.45, ty + size * 0.45, [[0, '#ffffff'], [0.42, mix(th.light, '#ffffff', 0.45)], [0.5, th.light], [1, mix(th.light, th.light2, 0.5)]]); c.fillText(title, CX, ty);
    }

    if (th.tubes) {                                               // neon: glowing tubes along the body
      [-1, 1].forEach(function (s) {
        c.save(); c.translate(CX, 0); c.scale(s, 1); c.beginPath(); c.moveTo(300, 300); c.bezierCurveTo(312, 420, 306, 690, 330, 830);
        c.lineCap = 'round'; c.strokeStyle = rgba(th.light2, 0.22); c.lineWidth = 20; c.stroke(); c.strokeStyle = th.light2; c.lineWidth = 6; c.stroke(); c.strokeStyle = 'rgba(255,255,255,.9)'; c.lineWidth = 2; c.stroke(); c.restore();
      });
    }
    // the lever's housing
    rrp(c, 966, 552, 46, 112, 16); c.fillStyle = hgrad(c, 966, 1012, [[0, th.trim[2]], [0.35, th.trim[1]], [0.55, th.trim[0]], [1, th.trim[2]]]); c.fill(); c.lineWidth = 3; c.strokeStyle = 'rgba(0,0,0,.6)'; c.stroke();
    rrp(c, 986, 568, 14, 80, 7); c.fillStyle = '#080303'; c.fill();
    rivet(c, th, 976, 562, 3.4); rivet(c, th, 976, 654, 3.4);
  }

  // What lies over the reels: the drums' roundness, the glass
  function drawGlass(c, th) {
    var i;
    for (i = 0; i < 3; i++) {
      var x = RX + i * (CW + GAP);
      c.fillStyle = vgrad(c, RY, RY + RH, [[0, 'rgba(20,4,2,.88)'], [0.1, 'rgba(20,4,2,.5)'], [0.26, 'rgba(0,0,0,.08)'], [0.42, 'rgba(255,255,255,.08)'], [0.5, 'rgba(255,255,255,.1)'], [0.58, 'rgba(255,255,255,.05)'], [0.74, 'rgba(0,0,0,.08)'], [0.9, 'rgba(20,4,2,.5)'], [1, 'rgba(20,4,2,.88)']]);
      c.fillRect(x, RY, CW, RH);
      c.fillStyle = hgrad(c, x, x + CW, [[0, 'rgba(0,0,0,.34)'], [0.07, 'rgba(0,0,0,0)'], [0.93, 'rgba(0,0,0,0)'], [1, 'rgba(0,0,0,.34)']]); c.fillRect(x, RY, CW, RH);
      if (i) { c.fillStyle = hgrad(c, x - GAP, x, [[0, '#060202'], [0.5, th.trim[2]], [1, '#060202']]); c.fillRect(x - GAP, RY, GAP, RH); }
    }
    c.save(); c.beginPath(); c.rect(RX, RY, RW, RH); c.clip();
    c.fillStyle = 'rgba(255,255,255,.045)'; c.beginPath(); c.moveTo(RX + 40, RY); c.lineTo(RX + 190, RY); c.lineTo(RX + 20, RY + RH); c.lineTo(RX - 130, RY + RH); c.closePath(); c.fill();
    c.beginPath(); c.moveTo(RX + 220, RY); c.lineTo(RX + 250, RY); c.lineTo(RX + 80, RY + RH); c.lineTo(RX + 50, RY + RH); c.closePath(); c.fill();
    c.restore();
  }

  // the bulbs' places: round the sign, then down the body
  var BULBS = (function () {
    var out = [], i, t, n = 27;
    function bez(p, t) { var u = 1 - t; return [0, 1].map(function (k) { return u * u * u * p[0][k] + 3 * u * u * t * p[1][k] + 3 * u * t * t * p[2][k] + t * t * t * p[3][k]; }); }
    var segs = [[[362, 240], [361, 215], [358, 185], [360, 160]], [[360, 160], [360, 122], [392, 105], [430, 98]], [[430, 98], [540, 74], [760, 74], [870, 98]], [[870, 98], [908, 105], [940, 122], [940, 160]], [[940, 160], [942, 185], [939, 215], [938, 240]]];
    var pts = [], len = [0];
    segs.forEach(function (s) { for (var k = 0; k < 24; k++) pts.push(bez(s, k / 24)); });
    pts.push([938, 240]);
    for (i = 1; i < pts.length; i++) len.push(len[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
    for (i = 0; i < n; i++) {
      t = len[len.length - 1] * i / (n - 1); var k = 1; while (k < len.length - 1 && len[k] < t) k++;
      var f = (t - len[k - 1]) / Math.max(0.001, len[k] - len[k - 1]);
      out.push([pts[k - 1][0] + (pts[k][0] - pts[k - 1][0]) * f, pts[k - 1][1] + (pts[k][1] - pts[k - 1][1]) * f, 6.6, i, 0]);
    }
    for (i = 0; i < 11; i++) {
      var y = 310 + i * 46, w = 6 + Math.sin((y - 300) / 520 * Math.PI) * 3;
      out.push([341 - w * 0.1 - (i > 8 ? (i - 8) * 5 : 0), y, 5, i, 1]); out.push([959 + w * 0.1 + (i > 8 ? (i - 8) * 5 : 0), y, 5, i, 1]);
    }
    return out;
  })();

  // ------------------------------------------------------------------ pictures
  // How a picture sits in its place: whole, centred, then the streamer's zoom and shift. (A tall one - a figure on a
  // stick - would come out tiny: it may fill the width and lose its foot, never its head.)
  function frameOf(iw, ih, sym, w, h) {
    var pw = w - 14, ph = h - 10, s = Math.min(pw / iw, ph / ih), y = 0;
    if (ih > iw * 1.35) { var s2 = Math.min(pw / iw, s * 1.45); y = (ih * s2 - ph) / 2; s = s2; }
    var z = +sym.zoom || 1;
    s *= z; y *= z;
    return { x: w / 2 - iw * s / 2 + (+sym.dx || 0) * w, y: h / 2 - ih * s / 2 + y + (+sym.dy || 0) * h, w: iw * s, h: ih * s };
  }
  function drawFace(c, img, sym, x, y, w, h) {
    var iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
    if (!iw || !ih) return false;
    var f = frameOf(iw, ih, sym, w, h);
    c.save(); c.beginPath(); c.rect(x, y, w, h); c.clip();
    c.imageSmoothingEnabled = true; c.imageSmoothingQuality = 'high';
    c.drawImage(img, x + f.x, y + f.y, f.w, f.h); c.restore();
    return true;
  }

  // ------------------------------------------------------------------ the roll's timing
  // A reel: from `a` (starts) to `b` (stands still); it runs down F - 2 places. pos(t) = how far it has turned: at the
  // start places 2, 1, 0 are its top, middle and bottom picture, at the end F, F-1, F-2.
  var SMEAR = 1.7;                                                // how tall the fast part's smeared picture is (x a place)
  var SPEED = 21, T_UP = 0.34, T_DOWN = 0.5, T_SET = 0.2, OVER = 0.16;
  function planRoll(roll) {
    var D = (+roll.ms || 6500) / 1000, last = D - 0.35, gap = clamp((D - 2) / 4.4, 0.45, 1), reels = [], c;
    for (c = 0; c < 3; c++) {
      var a = 0.3 + c * 0.09, b = last - (2 - c) * gap, T = b - a - T_SET, run = T - T_UP / 2 - T_DOWN / 2;
      var F = Math.max(8, Math.round(2 + SPEED * run)), v = (F + OVER - 2) / run;
      reels.push({ a: a, b: b, T: T, F: F, v: v });
    }
    // two of a kind on a line of the first two reels: the last one is worth watching
    var hot = LINES.some(function (ln) { return roll.grid[ln[0][0]][0] === roll.grid[ln[1][0]][1]; });
    return { D: D, reels: reels, hot: hot, seed: roll.seed | 0, grid: roll.grid, key: roll.seed + '|' + roll.ms };
  }
  function reelAt(R, t) {                                         // [places turned, speed]
    t -= R.a;
    if (t <= 0) return [2, 0];
    if (t < T_UP) return [2 + R.v * t * t / (2 * T_UP), R.v * t / T_UP];
    var d1 = R.v * T_UP / 2, t2 = R.T - T_DOWN;
    if (t < t2) return [2 + d1 + R.v * (t - T_UP), R.v];
    if (t < R.T) { var q = t - t2; return [2 + d1 + R.v * (t2 - T_UP) + R.v * q - R.v * q * q / (2 * T_DOWN), R.v * (1 - q / T_DOWN)]; }
    if (t < R.T + T_SET) return [R.F + OVER * (1 - smooth(0, T_SET, t - R.T)), 0.6];
    return [R.F, 0];
  }

  // ------------------------------------------------------------------ sound (synthesised) and voices
  // One sound output for the page, opened before the first roll and asleep between rolls: opening one holds the browser up for
  // a third of a second, and that was the moment the lever goes down.
  var OUT = null, LOUD = 0;                                       // (LOUD: machines on screen that may make a noise)
  function output() {
    var AC = root.AudioContext || root.webkitAudioContext;
    if (!OUT && AC) {
      try {
        var c = new AC(), b = c.createBuffer(1, c.sampleRate, c.sampleRate), d = b.getChannelData(0), i;
        for (i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
        OUT = { ctx: c, noise: b };
      } catch (e) { OUT = null; }
    }
    return OUT;
  }
  function still() { if (OUT && !LOUD) { try { var p = OUT.ctx.suspend(); if (p && p.catch) p.catch(function () { }); } catch (e) { } } }
  function Sfx() { this.ctx = null; this.master = null; this.vol = 0.6; }
  Sfx.prototype.ac = function () {
    if (!this.ctx) {
      var o = output();
      if (!o) return null;
      this.ctx = o.ctx; this._noise = o.noise; this.master = this.ctx.createGain(); this.master.gain.value = this.vol; this.master.connect(this.ctx.destination);
      LOUD++;
    }
    if (this.ctx.state === 'suspended') { try { var p = this.ctx.resume(); if (p && p.catch) p.catch(function () { }); } catch (e) { } }
    return this.ctx;
  };
  Sfx.prototype.end = function () { if (!this.ctx) return; try { this.master.disconnect(); } catch (e) { } this.ctx = this.master = null; LOUD--; setTimeout(still, 50); };
  Sfx.prototype.setVolume = function (v) { this.vol = clamp(+v || 0, 0, 1); if (this.master) { try { this.master.gain.setTargetAtTime(this.vol, this.ctx.currentTime, 0.03); } catch (e) { } } };
  Sfx.prototype.noise = function (dur, type, f0, f1, q, gain, delay) {
    var c = this.ac(); if (!c) return;
    var t = c.currentTime + (delay || 0), s = c.createBufferSource(), f = c.createBiquadFilter(), g = c.createGain();
    s.buffer = this._noise; f.type = type; f.frequency.setValueAtTime(f0, t); if (f1) f.frequency.exponentialRampToValueAtTime(Math.max(20, f1), t + dur); f.Q.value = q || 1;
    g.gain.setValueAtTime(gain, t); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    s.connect(f); f.connect(g); g.connect(this.master); s.start(t, Math.random() * 0.5); s.stop(t + dur + 0.02);
  };
  Sfx.prototype.tone = function (freq, dur, gain, type, to, delay) {
    var c = this.ac(); if (!c) return;
    var t = c.currentTime + (delay || 0), o = c.createOscillator(), g = c.createGain();
    o.type = type || 'sine'; o.frequency.setValueAtTime(freq, t); if (to) o.frequency.exponentialRampToValueAtTime(Math.max(20, to), t + dur);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(gain, t + 0.006); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g); g.connect(this.master); o.start(t); o.stop(t + dur + 0.03);
  };
  Sfx.prototype.bell = function (f, dur, gain, delay) { this.tone(f, dur, gain, 'sine', 0, delay); this.tone(f * 2.76, dur * 0.45, gain * 0.35, 'sine', 0, delay); this.tone(f * 5.4, dur * 0.2, gain * 0.16, 'sine', 0, delay); };
  Sfx.prototype.play = function (name, a) {
    var i;
    switch (name) {
      case 'lever': this.noise(0.09, 'bandpass', 900, 300, 1.4, 0.5); this.tone(150, 0.16, 0.4, 'triangle', 70); for (i = 0; i < 5; i++) this.noise(0.025, 'bandpass', 2600, 0, 5, 0.22, 0.05 + i * 0.045); this.noise(0.12, 'lowpass', 700, 200, 1, 0.45, 0.3); break;
      case 'whirr':                                               // the ratchet: a tick per place, thinning out as reels stop
        for (i = 0; i < a.length; i++) this.noise(0.02, 'bandpass', 1500 + (i % 3) * 260, 0, 6, 0.1, a[i]);
        break;
      case 'stop': this.tone(120 - a * 8, 0.2, 0.62, 'triangle', 52); this.noise(0.07, 'lowpass', 1400, 300, 1, 0.5); this.bell(620 + a * 130, 0.22, 0.1); break;
      case 'hot': for (i = 0; i < 14; i++) this.tone(330 * Math.pow(2, i / 12), 0.1, 0.09, 'square', 0, a * i / 14); break;
      case 'win': [0, 4, 7, 12, 16, 19].forEach(function (n, k) { this.bell(523.25 * Math.pow(2, n / 12), 0.7, 0.2, k * 0.075); }, this); break;
      case 'big': for (i = 0; i < 4; i++) [0, 4, 7, 12].forEach(function (n, k) { this.bell(523.25 * Math.pow(2, (n + i * 2) / 12), 0.6, 0.2, i * 0.34 + k * 0.08); this.tone(261.6 * Math.pow(2, (n + i * 2) / 12), 0.3, 0.05, 'sawtooth', 0, i * 0.34 + k * 0.08); }, this); this.noise(1.6, 'highpass', 5000, 9000, 0.7, 0.12, 0.2); break;
      case 'coin': this.bell(1900 + Math.random() * 900, 0.16, 0.07); break;
      case 'lose': this.tone(233, 0.26, 0.16, 'triangle', 208); this.tone(185, 0.42, 0.16, 'triangle', 131, 0.24); break;
      case 'bet': this.bell(1320, 0.18, 0.12); this.noise(0.05, 'highpass', 4200, 0, 1, 0.12); break;
      case 'tick': this.tone(980, 0.05, 0.12, 'square'); break;
    }
  };

  // ------------------------------------------------------------------ css
  var CSS_DONE = false;
  function injectCss() {
    if (CSS_DONE || !doc()) return;
    CSS_DONE = true;
    var css = [
      '.slx{position:absolute;inset:0;font-family:var(--slx-font);color:var(--slx-ink);pointer-events:none}',
      '.slx,.slx *{box-sizing:border-box}',
      '.slx canvas.slx-c{position:absolute;left:0;top:0;width:100%;height:100%}',
      '.slx-col{position:absolute;top:252px;display:flex;flex-direction:column;gap:12px}',
      '.slx-left{left:8px;width:272px}.slx-right{right:8px;width:228px}',
      '.slx-box{background:var(--slx-panel);border:2px solid var(--slx-line);border-radius:16px;padding:11px 13px 12px;box-shadow:0 10px 30px rgba(0,0,0,.45),0 0 26px rgba(0,0,0,.35) inset}',
      '.slx.cut .slx-box{border-radius:3px;clip-path:polygon(0 0,calc(100% - 20px) 0,100% 20px,100% 100%,20px 100%,0 calc(100% - 20px));border-left-width:5px}.slx.cut .slx-pay,.slx.cut .slx-pay canvas{border-radius:2px}',
      '.slx-box h4{margin:0 0 8px;font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:var(--slx-light);display:flex;justify-content:space-between;gap:8px;align-items:baseline}',
      '.slx-box h4 small{font-size:11px;letter-spacing:.03em;color:var(--slx-dim);font-weight:600;text-transform:none}',
      '.slx-pays{display:grid;grid-template-columns:1fr;gap:4px}',
      '.slx-pays.two{grid-template-columns:1fr 1fr;gap:4px 6px}',
      '.slx-pay{display:flex;align-items:center;gap:8px;border-radius:9px;padding:2px 7px 2px 3px;background:rgba(255,255,255,.045);min-width:0}',
      '.slx-pay canvas{flex:none;width:46px;height:39px;border-radius:7px}',
      '.slx-pay u{text-decoration:none;flex:1;min-width:0;font-size:14px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}',
      '.slx-pay b{font-size:18px;font-weight:900;color:var(--slx-good);text-align:right;line-height:1.02;font-variant-numeric:tabular-nums;margin-left:auto}',
      '.slx-pay b small{display:block;font-size:10.5px;font-weight:600;color:var(--slx-dim);white-space:nowrap}',
      '.slx-pay.won{background:var(--slx-light);animation:slx-blink .5s ease-in-out infinite alternate}',
      '.slx-pay.won u,.slx-pay.won b,.slx-pay.won b small{color:#1a0705}',
      '@keyframes slx-blink{from{opacity:1}to{opacity:.72}}',
      '.slx-rtp{margin-top:8px;font-size:11.5px;color:var(--slx-dim);display:flex;justify-content:space-between}.slx-rtp b{color:var(--slx-ink)}',
      '.slx-rules p{margin:2px 0 4px;font-size:13.5px;line-height:1.36}.slx-rules em{font-style:normal;font-weight:900;color:var(--slx-good)}',
      '.slx-rules .cmd{margin-top:7px;font-size:16px;font-weight:900;color:var(--slx-good);overflow-wrap:anywhere}',
      '.slx-p{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:15px;padding:4px 0;border-top:1px solid rgba(255,255,255,.08)}',
      '.slx-p u{text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}',
      '.slx-p i{font-style:normal;font-weight:800;font-variant-numeric:tabular-nums;white-space:nowrap}',
      '.slx-p .pos{color:var(--slx-good)}.slx-p .neg{color:var(--slx-bad)}.slx-p .eq{color:var(--slx-dim)}',
      '.slx-more{color:var(--slx-dim);font-size:12.5px;padding-top:5px}',
      '.slx-hist{display:grid;grid-template-columns:repeat(5,1fr);gap:5px}',
      '.slx-h{position:relative;border-radius:8px;background:rgba(255,255,255,.05);height:46px;overflow:hidden;text-align:center;font-size:11px;font-weight:900;color:var(--slx-dim)}',
      '.slx-h canvas{position:absolute;left:0;top:0;width:100%;height:32px}.slx-h span{position:absolute;left:0;right:0;bottom:1px;color:var(--slx-good);text-shadow:0 1px 2px #000}',
      '.slx-h.no span{position:static;display:block;line-height:46px;font-size:18px;color:var(--slx-dim);opacity:.5}',
      '.slx-say{position:absolute;left:650px;width:max-content;max-width:470px;transform:translate(-50%,-50%);background:#fffdf6;color:#1b1010;border:4px solid #1b1010;border-radius:24px;padding:12px 22px 13px;font-weight:800;font-size:25px;line-height:1.2;text-align:center;box-shadow:0 10px 26px rgba(0,0,0,.5);z-index:3;animation:slx-pop .35s cubic-bezier(.2,.9,.3,1.4) both}',
      '.slx-say b{display:block;font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:#b3261e;margin-bottom:1px}',
      '.slx-say::after,.slx-say::before{content:"";position:absolute;left:50%;margin-left:-15px;border:15px solid transparent}',
      '.slx-say.down::before{top:100%;border-top-color:#1b1010;border-bottom:0;border-top-width:21px}.slx-say.down::after{top:100%;margin-top:-5px;border-top-color:#fffdf6;border-bottom:0;border-top-width:20px}',
      '.slx-say.up::before{bottom:100%;border-bottom-color:#1b1010;border-top:0;border-bottom-width:21px}.slx-say.up::after{bottom:100%;margin-bottom:-5px;border-bottom-color:#fffdf6;border-top:0;border-bottom-width:20px}',
      '@keyframes slx-pop{from{transform:translate(-50%,-50%) scale(.4);opacity:0}to{transform:translate(-50%,-50%) scale(1);opacity:1}}',
      '.slx-test{position:absolute;left:0;right:0;top:958px;text-align:center;font-size:12px;letter-spacing:.24em;color:var(--slx-bad);font-weight:900;text-shadow:0 1px 3px #000}'
    ].join('\n');
    var st = doc().createElement('style');
    st.setAttribute('data-hexgames', 'slots'); st.textContent = css; doc().head.appendChild(st);
  }

  // ------------------------------------------------------------------ instance
  function SL(container, config, opts) {
    injectCss();
    this.box = container;
    this.cfg = merge(DEFAULTS, config);
    this.soundOn = !opts || opts.sound !== false;
    this.sfx = this.soundOn ? new Sfx() : null;
    if (this.sfx) this.sfx.ac();                                  // (awake by the time the lever goes down)
    this.root = doc().createElement('div'); this.root.className = 'slx';
    this.canvas = doc().createElement('canvas'); this.canvas.className = 'slx-c'; this.ctx = this.canvas.getContext('2d'); this.root.appendChild(this.canvas);
    this.ui = doc().createElement('div'); this.root.appendChild(this.ui);
    this.ui.innerHTML = '<div class="slx-col slx-left"><div class="slx-box slx-pt"><h4>Pays <small></small></h4><div class="slx-pays"></div><div class="slx-rtp"></div></div><div class="slx-box slx-rules"></div></div>' +
      '<div class="slx-col slx-right"><div class="slx-box slx-pl"><h4><span></span><small></small></h4><div class="slx-pb"></div></div><div class="slx-box slx-hb"><h4>Last rolls</h4><div class="slx-hist"></div></div></div>' +
      '<div class="slx-say" style="display:none"></div><div class="slx-test"></div>';
    var q = this.ui.querySelector.bind(this.ui);
    this.el = { pt: q('.slx-pt'), pays: q('.slx-pays'), hit: q('.slx-pt h4 small'), rtp: q('.slx-rtp'), rules: q('.slx-rules'), pl: q('.slx-pl'), plt: q('.slx-pl h4 span'), pls: q('.slx-pl h4 small'), pb: q('.slx-pb'),
      hb: q('.slx-hb'), hist: q('.slx-hist'), say: q('.slx-say'), test: q('.slx-test') };
    container.appendChild(this.root);
    this.k = 0; this.st = null; this.at = now(); this.keys = {}; this.done = {}; this.plan = null;
    this.minis = [];                                              // small stills that wait for their picture
    this.tiles = {};                                              // picture + size + look -> canvas
    this.setConfig(this.cfg); this.resize();
    var self = this;
    this._loop = function (t) {                                   // (a frame that throws must not stop the loop; it is reported once)
      if (self.dead) return;
      try { self._frame(t); } catch (e) { if (!self._failed) { self._failed = true; try { console.error('[slots] frame failed:', e); } catch (x) { } } }
      self._raf = raf(self._loop);
    };
    this._raf = raf(this._loop);
  }
  var P = SL.prototype;

  P.setConfig = function (cfg) {
    this.cfg = merge(DEFAULTS, cfg);
    var th = this.th = themeOf(this.cfg), s = this.root.style;
    s.setProperty('--slx-font', th.font); s.setProperty('--slx-ink', th.ink); s.setProperty('--slx-dim', th.dim); s.setProperty('--slx-light', th.light); s.setProperty('--slx-panel', th.panel);
    s.setProperty('--slx-line', th.line); s.setProperty('--slx-good', th.good); s.setProperty('--slx-bad', th.bad);
    this.root.classList.toggle('cut', !!th.cyber);
    if (this.sfx) this.sfx.setVolume(this.cfg.sfx_volume);
    if (this.voice && this.voice.gain) this.voice.gain.gain.value = this._voiceVol();
    var look = [this.cfg.theme, this.cfg.color_body, this.cfg.color_trim, this.cfg.color_light, this.cfg.title].join('|');
    if (look !== this._look) { this._look = look; this._cab = this._glass = null; this.tiles = {}; }
    this.keys = {};
  };
  P.resize = function () {
    var r = this.box.getBoundingClientRect ? this.box.getBoundingClientRect() : { width: BASE_W };
    var w = r.width > 4 ? r.width : BASE_W;
    var k = clamp(Math.round(w * (root.devicePixelRatio || 1) / BASE_W * 50) / 50, 0.2, 2);     // (never above 2: more pixels than a stream can show)
    if (k === this.k) return;
    this.k = k; this.canvas.width = Math.round(BASE_W * k); this.canvas.height = Math.round(BASE_H * k);
    this._cab = this._glass = null; this.tiles = {}; this.keys = {};
  };
  P.setState = function (st) { this.st = st && typeof st === 'object' ? st : null; this.at = now(); };
  P.reset = function () { this.st = null; this.keys = {}; this.plan = null; this.done = {}; this.rollKey = null; this._hush(); };
  P.destroy = function () {
    this.dead = true; caf(this._raf); this._hush();
    if (this.root.parentNode) this.root.parentNode.removeChild(this.root);
    if (this.sfx) this.sfx.end();
  };
  P._snd = function (name, a) { if (this.sfx && this.cfg.sfx) { try { this.sfx.play(name, a); } catch (e) { } } };
  P._event = function (name, due, t) {                            // a one-shot effect when its time has come - never an old one on a late join
    if (this.done[name] || t < due) return false;
    this.done[name] = 1;
    return t - due < 0.4;
  };

  // ------------------------------------------------------------------ pictures -> tiles
  // Loaded, decoded and made small away from the drawing thread, and kept for the next roll: the overlay makes a new machine
  // every time it shows one, and the lever must not wait for twenty pictures. bad: it did not load (its first letter stands in)
  var PICS = {}, PIC_SIDE = 400;
  function quiet() { }
  function shrunk(im) {                                           // never more pixels than a place on the reels can show
    var w = im.naturalWidth || im.width, h = im.naturalHeight || im.height, k = PIC_SIDE / Math.max(w, h);
    if (root.ImageBitmap && im instanceof root.ImageBitmap) {
      if (k > 0.99) return im;
      return root.createImageBitmap(im, { resizeWidth: Math.max(1, Math.round(w * k)), resizeHeight: Math.max(1, Math.round(h * k)), resizeQuality: 'high' }).then(function (b) { im.close(); return b; });
    }
    if (!(k > 0)) return im;
    var c = canvas(w * k, h * k), g = c.getContext('2d'); g.imageSmoothingQuality = 'high'; g.drawImage(im, 0, 0, c.width, c.height);      // (a drawing, or a picture of another site)
    return c;
  }
  function viaImage(url) {
    return new Promise(function (yes, no) {
      var im = new root.Image();
      im.onload = function () { (im.decode ? im.decode().catch(quiet) : Promise.resolve()).then(function () { yes(im); }); };
      im.onerror = no; im.src = url;
    });
  }
  function fetched(url) {
    if (!root.fetch || !root.createImageBitmap || /\.svg([?#]|$)/i.test(url)) return viaImage(url);
    return root.fetch(url).then(function (r) { if (!r.ok) throw new Error(r.status); return r.blob(); }).then(function (b) { return root.createImageBitmap(b); }).catch(function () { return viaImage(url); });
  }
  function pic(url) {
    if (!url) return null;
    var p = PICS[url], t = now();
    if (!p) {
      var all = Object.keys(PICS);
      if (all.length > 90) all.forEach(function (u) { if (t - PICS[u].used > 120000) delete PICS[u]; });      // (pictures taken off the reels)
      p = PICS[url] = { img: null, bad: false, used: t, wait: false, at: 0 };
    }
    p.used = t;
    if (!p.img && !p.wait && (!p.bad || t - p.at > 15000)) {
      p.wait = true;
      fetched(url).then(shrunk).then(function (im) { p.img = im; p.bad = p.wait = false; }, function () { p.bad = true; p.wait = false; p.at = now(); });
    }
    return p.img;
  }
  function prepare(syms) { (syms || []).forEach(function (s) { pic(s.image); pic(s.talk); }); }
  P._pic = pic;
  // One picture as it lies on the reel. look: '' | 'talk' | 'blur'
  P._tile = function (sym, look) {
    var url = look === 'talk' && sym.talk ? sym.talk : sym.image, key = [sym.id, url, look, sym.zoom, sym.dx, sym.dy].join('|'), rec = this.tiles[key];
    if (rec && (rec.ok || !this._pic(url))) return rec.cv;
    var k = this.k, cv = canvas(CW * k, CH * k * (look === 'blur' ? SMEAR : 1)), c = cv.getContext('2d'), th = this.th, img = this._pic(url);
    if (!img && look === 'talk' && !(PICS[url] || {}).bad) return this._tile(sym, '');          // (still loading)
    if (look === 'blur') {                                        // a smear of the sharp tile: many faint copies up and down
      var src = this._tile(sym, ''), n = 28, i;
      for (i = 0; i < n; i++) { c.globalAlpha = 0.11; c.drawImage(src, 0, Math.round((i / (n - 1)) * CH * k * (SMEAR - 1))); }
    } else {
      c.scale(k, k);
      if (img) drawFace(c, img, sym, 0, 0, CW, CH);
      else if (!url || PICS[url].bad) {                      // no picture: its first letter on a medal
        c.beginPath(); c.arc(CW / 2, CH / 2, 58, 0, TAU); c.fillStyle = th.body[1]; c.fill(); c.lineWidth = 6; c.strokeStyle = th.trim[1]; c.stroke();
        c.fillStyle = th.trim[0]; c.textAlign = 'center'; c.textBaseline = 'middle'; c.font = '900 52px ' + th.font; c.fillText(String(sym.name || '?').charAt(0).toUpperCase(), CW / 2, CH / 2 + 3);
      }
    }
    this.tiles[key] = { cv: cv, ok: !url || !!img };
    return cv;
  };
  P._warm = function (syms) {                                     // everything ready before the reels turn, a little in every frame
    var i, j, n = 0, self = this;
    for (i = 0; i < syms.length; i++) {
      var s = syms[i], looks = s.talk ? ['', 'blur', 'talk'] : ['', 'blur'];
      this._pic(s.image); this._pic(s.talk);
      for (j = 0; j < looks.length && n < 2; j++) {
        var url = looks[j] === 'talk' ? s.talk : s.image, rec = this.tiles[[s.id, url, looks[j], s.zoom, s.dx, s.dy].join('|')];
        if ((!rec || !rec.ok) && (this._pic(url) || (!rec && (PICS[url] || {}).bad))) { this._tile(s, looks[j]); n++; }
      }
    }
    for (i = 0; i < 3 && this.minis.length; i++) {                // the small stills of the pay table and the last rolls
      var at = this.minis.findIndex(function (m) { return self._pic(m.sym.image) || !m.cv.isConnected; });
      if (at < 0) break;
      var m = this.minis.splice(at, 1)[0], g = m.cv.getContext('2d'), im = this._pic(m.sym.image);
      if (im) { g.scale(m.cv.width / CW, m.cv.height / CH); drawFace(g, im, m.sym, 0, 0, CW, CH); }
    }
  };

  // ------------------------------------------------------------------ the winner's voice
  P._voiceVol = function () { return clamp(+this.cfg.voice_volume >= 0 ? +this.cfg.voice_volume : 1, 0, 1); };
  P._hush = function () {
    var v = this.voice; this.voice = null;
    if (!v) return;
    v.dead = true;
    try { if (v.src) v.src.stop(); } catch (e) { }
    if (v.audio) { try { v.audio.pause(); } catch (e) { } }
  };
  P._startVoice = function (url) {
    this._hush();
    var self = this, v = this.voice = { url: url, at: now(), env: null, step: 0.04 }, c = this.sfx && this.sfx.ac();
    if (!c) return;
    function plain() {                                            // another site's sound: it can be played, not looked into
      if (v.dead) return;
      v.audio = new root.Audio(url); v.audio.volume = self._voiceVol(); v.at = now();
      var p = v.audio.play(); if (p && p.catch) p.catch(function () { });
    }
    fetch(url).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.arrayBuffer(); }).then(function (b) { return c.decodeAudioData(b); }).then(function (buf) {
      if (v.dead) return;
      var d = buf.getChannelData(0), n = Math.max(1, Math.floor(buf.sampleRate * v.step)), env = [], top = 0.0001, i, j, s;
      for (i = 0; i < d.length; i += n) { s = 0; for (j = i; j < i + n && j < d.length; j += 4) s += d[j] * d[j]; s = Math.sqrt(s / (n / 4)); env.push(s); if (s > top) top = s; }
      v.env = env.map(function (x) { return x / top; });
      v.src = c.createBufferSource(); v.src.buffer = buf; v.gain = c.createGain(); v.gain.gain.value = self._voiceVol(); v.src.connect(v.gain); v.gain.connect(c.destination);
      v.at = now(); v.src.start();
    }).catch(plain);
  };
  // 0..1: how far the winner's mouth is open, `s` seconds after it began
  P._mouth = function (say, s) {
    if (!say || s < 0) return 0;
    var v = this.voice;
    if (v && v.env) { var i = Math.floor((now() - v.at) / 1000 / v.step); return i < v.env.length ? clamp((v.env[i] - 0.12) * 2.4, 0, 1) : 0; }
    var len = +say.seconds || Math.max(1.2, String(say.text || '').length * 0.065);
    if (s > len) return 0;
    return clamp(Math.sin(s * 23) * 0.6 + Math.sin(s * 13.7 + 1) * 0.5 + 0.35, 0, 1) * (Math.sin(s * 3.1) > -0.85 ? 1 : 0);
  };

  // ------------------------------------------------------------------ the frame
  P._frame = function (t) {
    var st = this.st, g = st && st.game, idle = (st && st.idle) || {}, cfg = this.cfg, src = g || idle;
    var syms = Array.isArray(src.symbols) ? src.symbols : [], by = {}, i;
    for (i = 0; i < syms.length; i++) by[syms[i].id] = syms[i];
    this.syms = syms; this.by = by;
    this._warm(syms);
    var ph = g ? g.phase : 'idle', el = g ? ((+g.elapsed_ms || 0) + (t - this.at)) / 1000 : 0;
    var roll = g && g.roll && Array.isArray(g.roll.grid) && (ph === 'spinning' || ph === 'over') ? g.roll : null;
    var key = g ? g.id + (roll ? '/roll' : '/bets') : 'idle';
    if (key !== this.rollKey) {
      if (!(roll && this.rollKey === g.id + '/bets')) this._hush();
      this.rollKey = key; this.plan = null; this.done = {};
    }
    var since = -1;                                               // seconds since the lever
    if (roll) {
      if (!this.plan) this.plan = planRoll(roll);
      since = ph === 'spinning' ? Math.min(el, this.plan.D + 0.2) : this.plan.D + el;
    }
    var left = g && g.ends_in_ms != null ? Math.max(0, (+g.ends_in_ms || 0) - (t - this.at)) / 1000 : null;
    this._sounds(g, roll, ph, since, el, left);
    this._draw(t / 1000, g, idle, roll, ph, since, el, left);
    this._dom(g, idle, roll, ph, el);
  };

  P._sounds = function (g, roll, ph, since, el, left) {
    var pl = this.plan, i, n;
    if (g && ph === 'betting') {
      n = (g.players || []).reduce(function (a, p) { return a + p.bet; }, 0);
      if (this._bets != null && n > this._bets && this._betsOf === g.id) this._snd('bet');
      this._bets = n; this._betsOf = g.id;
      if (left != null && left <= 3.05 && left > 0.2 && this._event('tick' + Math.ceil(left), 0, 0)) this._snd('tick');
      return;
    }
    if (!roll || !pl) return;
    if (this._event('lever', 0.02, since)) {
      this._snd('lever');
      var ticks = [], t0 = pl.reels[0].a - since;
      for (var x = 0.15; x < pl.reels[2].b - pl.reels[0].a - 0.5; x += 0.058) ticks.push(Math.max(0, t0 + x));
      this._snd('whirr', ticks);
    }
    for (i = 0; i < 3; i++) if (this._event('stop' + i, pl.reels[i].b - T_SET, since)) this._snd('stop', i);
    if (pl.hot && this._event('hot', pl.reels[1].b, since)) this._snd('hot', pl.reels[2].b - pl.reels[1].b - 0.1);
    if (ph !== 'over') return;
    var last = g.last || {}, say = roll.say;
    if (this._event('result', 0.02, el)) this._snd(roll.win ? (last.big ? 'big' : 'win') : 'lose');
    if (roll.win) for (i = 0; i < 16; i++) if (this._event('coin' + i, 0.35 + i * 0.11, el)) this._snd('coin');
    if (say && say.url && say.by !== 'avatar') {
      var due = Math.max(roll.win && !say.at_ms ? 0.55 : 0, (+say.at_ms || 0) / 1000);
      if (!this.done['voice' + say.url] && el >= due) { this.done['voice' + say.url] = 1; if (el - due < 0.6 && this.sfx) this._startVoice(say.url); }
    }
  };

  P._draw = function (s, g, idle, roll, ph, since, el, left) {
    var c = this.ctx, k = this.k, th = this.th, pl = this.plan, i, won = ph === 'over' && roll && roll.win, last = (g && g.last) || {};
    c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (!this._cab) {
      this._cab = canvas(BASE_W * k, BASE_H * k); var a = this._cab.getContext('2d'); a.scale(k, k); drawCabinet(a, th, String(this.cfg.title || '').trim() || DEFAULTS.title);
      this._glass = canvas(RW * k, RH * k); a = this._glass.getContext('2d'); a.scale(k, k); a.translate(-RX, -RY); drawGlass(a, th);
    }
    // a reel that stops knocks the machine a little; a big win shakes it
    var sx = 0, sy = 0;
    if (pl && since > 0) for (i = 0; i < 3; i++) { var d = since - (pl.reels[i].b - T_SET); if (d > 0 && d < 0.3) sy += Math.sin(d * 60) * 2.6 * Math.exp(-d * 13); }
    if (won && last.big && el < 1.2) { sx += Math.sin(el * 71) * 4 * Math.exp(-el * 3); sy += Math.cos(el * 83) * 3 * Math.exp(-el * 3); }
    c.setTransform(k, 0, 0, k, sx * k, sy * k);
    c.drawImage(this._cab, 0, 0, BASE_W, BASE_H);
    if (th.cyber) this._glitch(c, s, won);
    this._reels(c, s, g, idle, roll, ph, since, el);
    if (won) this._winLines(c, roll, el);
    this._display(c, s, g, idle, roll, ph, since, el, left);
    this._lights(c, s, ph, el, won, last.big);
    if (th.fire) this._fire(c, s, ph, el, won);
    this._lever(c, since);
    if (won) this._coins(c, el, last.big);
  };

  P._glitch = function (c, s, won) {                              // now and then a few strips of the sign jump sideways
    var n = Math.floor(s / (won ? 0.9 : 3.7)), t = s - n * (won ? 0.9 : 3.7), k = this.k, step = Math.floor(t * 22), i;
    if (t > (won ? 0.3 : 0.24)) return;
    for (i = 0; i < 4; i++) {
      var y = 128 + hash(n * 3.1 + step * 7.7 + i) * 90, h = 5 + hash(n + step * 2.3 + i * 5) * 15, dx = (hash(n * 1.7 + step + i * 9) - 0.5) * 34;
      c.drawImage(this._cab, 400 * k, y * k, 500 * k, h * k, 400 + dx, y, 500, h);
    }
  };

  // ------------------------------------------------------------------ the reels
  P._cellSym = function (id, n) { return this.by[id] || this.syms[Math.floor(hash(n) * this.syms.length)] || null; };
  P._reels = function (c, s, g, idle, roll, ph, since, el) {
    var th = this.th, pl = this.plan, before = (g && g.before) || (this._shown || null) || idle.before || null, col, r, i;
    c.save(); c.beginPath(); c.rect(RX, RY, RW, RH); c.clip();
    if (ph === 'over') this._shown = roll && roll.grid;
    var won = ph === 'over' && roll.win, held = {}, say = roll && roll.say, mouth = 0;
    if (won) {
      roll.lines.forEach(function (l) { LINES[l].forEach(function (p) { held[p[0] * 3 + p[1]] = 1; }); });
      if (say) mouth = this._mouth(say, el - Math.max(0.55, (+say.at_ms || 0) / 1000));
    }
    for (col = 0; col < 3; col++) {
      var x = RX + col * (CW + GAP), pos = 2, v = 0, F = 2;
      c.fillStyle = vgrad(c, RY, RY + RH, [[0, th.paper[1]], [0.5, th.paper[0]], [1, th.paper[1]]]); c.fillRect(x, RY, CW, RH);
      if (pl && since >= 0) { var q = reelAt(pl.reels[col], since); pos = q[0]; v = q[1]; F = pl.reels[col].F; }
      var top = Math.floor(pos) + 1, blur = smooth(5, 13, v);
      for (i = top + 1; i >= top - 5; i--) {
        var y = RY + (pos - i) * CH;
        if (y > RY + RH + CH / 2 || y < RY - CH * 1.5) continue;
        var id = null;
        if (pl && i <= F && i > F - 3) { r = F - i; id = pl.grid[r][col]; }
        else if (i >= 0 && i <= 2) { r = 2 - i; id = before && before[r] ? before[r][col] : null; }
        else r = -1;
        var sym = this._cellSym(id, i * 7.13 + col * 131.7 + (pl && i > 2 ? pl.seed % 9973 : 17)), still = v < 1;
        if (!sym) continue;
        c.strokeStyle = 'rgba(90,40,10,' + 0.16 * (1 - blur) + ')'; c.lineWidth = 2; c.beginPath(); c.moveTo(x + 10, y); c.lineTo(x + CW - 10, y); c.stroke();
        var hot = won && r >= 0 && held[r * 3 + col] && i > F - 3;
        if (blur > 0.02) { c.globalAlpha = blur; c.drawImage(this._tile(sym, 'blur'), x, y - CH * (SMEAR - 1) / 2, CW, CH * SMEAR); }
        if (blur < 0.98) {
          c.globalAlpha = 1 - blur;
          var tile = '', sc = 1, dy = 0, rot = 0;
          if (hot) {
            var beat = Math.max(0, Math.sin(el * 7 - col * 0.7));
            sc = 1 + 0.07 * beat + 0.05 * backOut(el * 3);
            if (mouth > 0) { if (sym.talk) tile = mouth > 0.34 ? 'talk' : ''; dy = -mouth * 7; rot = Math.sin(el * 9 + col) * 0.035 * mouth; }
          } else if (won) c.globalAlpha *= 1 - 0.62 * smooth(0, 0.35, el);
          else if (ph === 'idle' && still && sym.talk) {          // between rolls somebody on the reels opens their mouth now and then
            var slot = Math.floor(s / 2.4), f = s / 2.4 - slot;
            if (Math.floor(hash(slot * 3.3) * 9) === r * 3 + col && f < 0.42) tile = Math.sin(f * 60) > 0 ? 'talk' : '';
          }
          if (hot) {
            c.globalAlpha = 0.5 + 0.35 * Math.sin(el * 7 - col * 0.7); c.fillStyle = rgba(th.light, 0.55); c.fillRect(x, y, CW, CH); c.globalAlpha = 1;
          }
          if (sc !== 1 || rot || dy) { c.save(); c.translate(x + CW / 2, y + CH / 2 + dy); c.rotate(rot); c.scale(sc, sc); c.drawImage(this._tile(sym, tile), -CW / 2, -CH / 2, CW, CH); c.restore(); }
          else c.drawImage(this._tile(sym, tile), x, y, CW, CH);
        }
        c.globalAlpha = 1;
      }
      // the last reel is worth watching: it burns
      if (pl && pl.hot && col === 2 && since > pl.reels[1].b && since < pl.reels[2].b) {
        var p = 0.5 + 0.5 * Math.sin(since * 26); c.fillStyle = rgba(th.light, 0.1 + 0.12 * p); c.fillRect(x, RY, CW, RH);
      }
      if (pl && since >= 0) { var ds = since - (pl.reels[col].b - T_SET); if (ds > 0 && ds < 0.25) { c.fillStyle = 'rgba(255,255,255,' + (0.35 * (1 - ds / 0.25)) + ')'; c.fillRect(x, RY, CW, RH); } }
    }
    c.drawImage(this._glass, RX, RY, RW, RH);
    c.restore();
    if (pl && pl.hot && since > pl.reels[1].b && since < pl.reels[2].b) {
      var hx = RX + 2 * (CW + GAP), pu = 0.5 + 0.5 * Math.sin(since * 26);
      c.strokeStyle = rgba(th.light, 0.55 + 0.4 * pu); c.lineWidth = 5; rrp(c, hx + 2, RY + 2, CW - 4, RH - 4, 8); c.stroke();
    }
  };

  P._winLines = function (c, roll, el) {
    var th = this.th, n = roll.lines.length;
    c.save(); c.lineCap = 'round'; c.lineJoin = 'round';
    roll.lines.forEach(function (l, i) {
      var p = LINES[l].map(function (q) { return [RX + q[1] * (CW + GAP) + CW / 2, RY + (q[0] + 0.5) * CH]; });
      var dx = (p[2][0] - p[0][0]) / 2, dy = (p[2][1] - p[0][1]) / 2, a = [p[0][0] - dx * 0.44, p[0][1] - dy * 0.44], b = [p[2][0] + dx * 0.44, p[2][1] + dy * 0.44];
      var t = easeOut((el - i * 0.16) / 0.4);
      if (t <= 0) return;
      var on = 0.72 + 0.28 * Math.sin(el * 9 - i * 1.7), ex = a[0] + (b[0] - a[0]) * t, ey = a[1] + (b[1] - a[1]) * t;
      // (thin, and under the pictures' middle: the faces stay readable)
      c.globalAlpha = on * (n > 3 ? 0.6 : 0.85);
      [[rgba(th.light2, 0.28), 20], [th.light, 7], ['#ffffff', 2.4]].forEach(function (q) { c.strokeStyle = q[0]; c.lineWidth = q[1]; c.beginPath(); c.moveTo(a[0], a[1]); c.lineTo(ex, ey); c.stroke(); });
      c.globalAlpha = 1;
      // the winners again, over the line
      LINES[l].forEach(function (q, j) { var x = RX + q[1] * (CW + GAP), y = RY + q[0] * CH; if (t > j / 3) { c.strokeStyle = th.light; c.globalAlpha = on; c.lineWidth = 5; rrp(c, x + 4, y + 4, CW - 8, CH - 8, 14); c.stroke(); c.globalAlpha = 1; } });
    });
    c.restore();
  };

  // ------------------------------------------------------------------ display, lights, lever, fire, coins
  P._display = function (c, s, g, idle, roll, ph, since, el, left) {
    var th = this.th, cfg = this.cfg, text = '', sub = null, last = (g && g.last) || {}, flash = false, color = th.light;
    if (!g) text = idle.problem ? 'OUT OF ORDER' : (cfg.commands_text ? String(cfg.commands_text) : 'PLACE YOUR BETS');
    else if (ph === 'betting') { text = (g.players || []).length ? 'PLACE YOUR BETS  ' + Math.ceil(left || 0) : 'PLACE YOUR BETS'; if (left != null && g.phase_ms) sub = clamp(left * 1000 / g.phase_ms, 0, 1); flash = left != null && left < 5; }
    else if (ph === 'spinning') text = since < 2.2 && g.puller ? '@' + g.puller + ' PULLS THE LEVER' : this.plan && this.plan.hot && since > this.plan.reels[1].b ? 'COME ON . . .' : 'GOOD LUCK';
    else if (roll && roll.win) {
      var nm = String(last.name || '').toUpperCase(), n = roll.lines.length;
      flash = true;
      text = last.big && Math.floor(el / 1.3) % 2 === 0 ? (n === 5 ? 'FULL BOARD' : 'BIG WIN') + '  ' + mult(roll.mult) : nm + ' PAYS ' + mult(roll.pays) + (n > 1 ? ' ON ' + n + ' LINES' : '');
    } else { text = g.next ? 'NO WIN - NEXT ROLL COMING' : 'NO WIN THIS TIME'; color = mix(th.light, '#000000', 0.25); }
    c.save(); rrp(c, LED.x, LED.y, LED.w, LED.h, 8); c.clip();
    if (sub != null) { c.fillStyle = rgba(th.light, 0.16); c.fillRect(LED.x, LED.y, LED.w * sub, LED.h); c.fillStyle = th.light; c.fillRect(LED.x, LED.y + LED.h - 4, LED.w * sub, 4); }
    c.textBaseline = 'middle'; c.textAlign = 'center'; c.font = '800 27px "Consolas","Cascadia Mono","Lucida Console",monospace';
    var w = c.measureText(text).width, x = LED.x + LED.w / 2;
    if (w > LED.w - 24) { if (w < LED.w * 1.45) { c.font = '800 ' + Math.floor(27 * (LED.w - 24) / w) + 'px "Consolas","Cascadia Mono","Lucida Console",monospace'; } else { c.textAlign = 'left'; x = LED.x + LED.w - ((s * 90) % (w + LED.w)); } }
    c.globalAlpha = flash ? 0.7 + 0.3 * Math.sin(s * 14) : 1;
    c.fillStyle = rgba(color, 0.28); c.fillText(text, x - 1.5, LED.y + LED.h / 2 + 1); c.fillText(text, x + 1.5, LED.y + LED.h / 2 + 1); c.fillStyle = color; c.fillText(text, x, LED.y + LED.h / 2 + 1); c.globalAlpha = 1;
    c.fillStyle = 'rgba(0,0,0,.22)'; for (var y = LED.y; y < LED.y + LED.h; y += 3) c.fillRect(LED.x, y, LED.w, 1);
    c.restore();
    // the coins on this roll / paid, on the ledge
    var amt = null, lab = '';
    if (g && ph === 'over' && roll && roll.win) { lab = 'PAID'; amt = Math.round((last.total_paid || 0) * easeOut((el - 0.3) / 1.4)); }
    else if (g && g.on_the_line) { lab = 'IN PLAY'; amt = g.on_the_line; }
    if (amt != null) {
      c.textAlign = 'center'; c.textBaseline = 'middle'; c.font = '800 21px ' + th.font; c.fillStyle = '#000'; c.globalAlpha = 0.55; c.fillText(lab + '  ' + fmt(amt), CX, 865); c.globalAlpha = 1; c.fillStyle = lab === 'PAID' ? th.good : th.ink; c.fillText(lab + '  ' + fmt(amt), CX, 863);
    }
  };

  P._lights = function (c, s, ph, el, won, big) {
    var th = this.th, i;
    for (i = 0; i < BULBS.length; i++) {
      var b = BULBS[i], on;
      if (FRONT[th.topper] && Math.abs(b[0] - CX) < 98 && b[1] < 120) continue;
      if (won) on = big ? (Math.floor(s * 16 + b[3]) % 2 ? 1 : 0.12) : (Math.floor(s * 9) % 2 === b[3] % 2 ? 1 : 0.12);
      else if (ph === 'spinning') on = 0.15 + 0.85 * Math.pow(Math.max(0, Math.cos((b[3] / 4.5 - s * 2.6) * TAU)), 2);
      else if (ph === 'over') on = 0.22;
      else if (ph === 'betting') on = Math.floor(s * 2.6) % 2 === b[3] % 2 ? 1 : 0.28;
      else on = 0.35 + 0.65 * Math.pow(Math.max(0, Math.cos((b[3] / 9 - s * 0.55) * TAU)), 3);
      var col = won && big && b[3] % 3 === 0 ? th.light2 : th.light, x = b[0], y = b[1], r = b[2];
      c.beginPath(); c.arc(x, y, r + 1.6, 0, TAU); c.fillStyle = 'rgba(0,0,0,.6)'; c.fill();
      c.beginPath(); c.arc(x, y, r, 0, TAU); c.fillStyle = mix(mix(col, '#1a0a04', 0.72), mix(col, '#ffffff', 0.55), on); c.fill();
      if (on > 0.3) { c.globalCompositeOperation = 'lighter'; glow(c, col, x, y, r * 4.2, 0.75 * on); c.globalCompositeOperation = 'source-over'; }
      c.beginPath(); c.arc(x - r * 0.3, y - r * 0.35, r * 0.26, 0, TAU); c.fillStyle = 'rgba(255,255,255,' + (0.35 + 0.5 * on) + ')'; c.fill();
    }
  };

  P._lever = function (c, since) {
    var th = this.th, f = 0;                                      // 0 up .. 1 down
    if (since >= 0) f = since < 0.3 ? smooth(0, 0.3, since) : 1 - backOut((since - 0.36) / 0.5) * (since > 0.36 ? 1 : 0);
    var a = f * 2.5, px = 993, py = 608, L = 206, kx = px + 34 + Math.sin(a) * 8, ky = py - Math.cos(a) * L, big = 1 + Math.sin(a) * 0.22;
    c.save(); c.lineCap = 'round';
    c.strokeStyle = 'rgba(0,0,0,.6)'; c.lineWidth = 19; c.beginPath(); c.moveTo(px, py); c.quadraticCurveTo(px + 30, py - Math.cos(a) * 34, kx, ky); c.stroke();
    c.strokeStyle = hgrad(c, px - 8, px + 42, [[0, th.trim[2]], [0.4, th.trim[0]], [0.6, th.trim[1]], [1, th.trim[2]]]); c.lineWidth = 13; c.stroke();
    c.beginPath(); c.arc(px, py, 14, 0, TAU); c.fillStyle = th.trim[1]; c.fill(); c.lineWidth = 3; c.strokeStyle = 'rgba(0,0,0,.6)'; c.stroke();
    c.translate(kx, ky); c.scale(big, big);
    var g, i;
    if (th.lever === 'skull') {
      c.beginPath(); c.moveTo(0, -31); c.bezierCurveTo(-27, -31, -34, -8, -28, 6); c.bezierCurveTo(-26, 13, -19, 15, -17, 20); c.lineTo(-16, 29); c.quadraticCurveTo(0, 36, 16, 29); c.lineTo(17, 20); c.bezierCurveTo(19, 15, 26, 13, 28, 6); c.bezierCurveTo(34, -8, 27, -31, 0, -31); c.closePath();
      g = c.createRadialGradient(-9, -15, 2, 0, 0, 38); g.addColorStop(0, '#fffdf0'); g.addColorStop(0.5, '#e3d0ab'); g.addColorStop(1, '#6e5230'); c.fillStyle = g; c.fill(); c.lineWidth = 3.5; c.strokeStyle = '#160505'; c.stroke();
      c.fillStyle = '#160505'; c.beginPath(); c.ellipse(-12, 0, 8.6, 9.6, 0.2, 0, TAU); c.ellipse(12, 0, 8.6, 9.6, -0.2, 0, TAU); c.fill(); c.beginPath(); c.moveTo(0, 8); c.lineTo(-4, 16); c.lineTo(4, 16); c.closePath(); c.fill();
      c.strokeStyle = '#160505'; c.lineWidth = 2.4; for (i = -1; i <= 1; i++) { c.beginPath(); c.moveTo(i * 8, 21); c.lineTo(i * 8, 30); c.stroke(); }
      c.globalCompositeOperation = 'lighter'; glow(c, th.light2, -12, 1, 13, 0.95); glow(c, th.light2, 12, 1, 13, 0.95); glow(c, '#ffe9a8', -12, 1, 5, 1); glow(c, '#ffe9a8', 12, 1, 5, 1); c.globalCompositeOperation = 'source-over';
    } else if (th.lever === 'gem') {
      c.beginPath(); for (i = 0; i < 6; i++) c.lineTo(Math.cos(i * Math.PI / 3 + Math.PI / 6) * 30, Math.sin(i * Math.PI / 3 + Math.PI / 6) * 30); c.closePath();
      g = c.createLinearGradient(-20, -28, 20, 28); g.addColorStop(0, '#ffffff'); g.addColorStop(0.35, th.light); g.addColorStop(1, mix(th.light2, '#000000', 0.35)); c.fillStyle = g; c.fill(); c.lineJoin = 'round'; c.lineWidth = 3.5; c.strokeStyle = 'rgba(0,0,0,.7)'; c.stroke();
      c.strokeStyle = 'rgba(255,255,255,.55)'; c.lineWidth = 1.6; for (i = 0; i < 6; i++) { c.beginPath(); c.moveTo(0, 0); c.lineTo(Math.cos(i * Math.PI / 3 + Math.PI / 6) * 28, Math.sin(i * Math.PI / 3 + Math.PI / 6) * 28); c.stroke(); }
    } else {
      g = c.createRadialGradient(-10, -12, 1, 0, 0, 31); g.addColorStop(0, '#ffffff'); g.addColorStop(0.22, '#ff8d84'); g.addColorStop(0.55, '#e0121f'); g.addColorStop(1, '#5e0109');
      c.beginPath(); c.arc(0, 0, 29, 0, TAU); c.fillStyle = g; c.fill(); c.lineWidth = 3; c.strokeStyle = 'rgba(0,0,0,.65)'; c.stroke();
    }
    c.restore();
  };

  P._fire = function (c, s, ph, el, won) {                        // embers round the machine, a flame on each shoulder
    var th = this.th, i, j, up = won ? 1.7 : ph === 'spinning' ? 1.25 : 1;
    c.globalCompositeOperation = 'lighter';
    for (j = 0; j < 2; j++) {
      var bx = j ? 962 : 338, by = 262;
      for (i = 0; i < 15; i++) {
        var p = (s * (1.15 + hash(i + j * 40) * 0.6) + hash(i * 3.7 + j)) % 1, h = p * 62 * up, w = (1 - p) * 13;
        glow(c, p < 0.3 ? '#fff0b0' : p < 0.6 ? th.light : th.light2, bx + Math.sin(s * 7 + i * 2.1) * w * 0.5 + (hash(i * 9.1) - 0.5) * w, by - h, (1 - p) * 17 + 3, 0.62 * (1 - p));
      }
    }
    for (i = 0; i < 26; i++) {
      var a = hash(i * 3.17), b = hash(i * 7.3 + 2), sp = 26 + b * 40, y = 960 - ((s * sp + a * 1200) % 1000), x = 300 + b * 700 + Math.sin(s * 0.9 + i) * 26;
      glow(c, i % 3 ? th.light : th.light2, x, y, 2 + a * 3.4, 0.6 * smooth(0, 200, y) * smooth(980, 860, y));
    }
    c.globalCompositeOperation = 'source-over';
  };

  P._coins = function (c, el, big) {                              // out of the tray in arcs; a pure function of the time
    var n = big ? 90 : 34, i, span = big ? 3.4 : 1.6;
    for (i = 0; i < n; i++) {
      var t = el - 0.3 - hash(i * 5.1) * span;
      if (t < 0 || t > 1.7) continue;
      var vx = (hash(i * 2.3) - 0.5) * (big ? 760 : 480), vy = -(big ? 330 + hash(i * 8.7) * 560 : 170 + hash(i * 8.7) * 200), x = CX + (hash(i * 4.4) - 0.5) * 260 + vx * t, y = 905 + vy * t + 560 * t * t;
      if (y > 1000) continue;
      var w = Math.cos(t * (9 + hash(i) * 8) + i), r = 11 + hash(i * 6.6) * 4;
      c.save(); c.translate(x, y); c.rotate(hash(i * 3.3) - 0.5); c.scale(Math.max(0.14, Math.abs(w)), 1); c.globalAlpha = 1 - smooth(1.3, 1.7, t);
      c.beginPath(); c.arc(0, 0, r, 0, TAU); c.fillStyle = w > 0 ? '#ffcf3f' : '#e09a16'; c.fill(); c.lineWidth = 2.4; c.strokeStyle = '#7a4a06'; c.stroke();
      c.beginPath(); c.arc(0, 0, r * 0.62, 0, TAU); c.strokeStyle = 'rgba(122,74,6,.7)'; c.lineWidth = 1.6; c.stroke(); c.beginPath(); c.arc(-r * 0.3, -r * 0.35, r * 0.24, 0, TAU); c.fillStyle = 'rgba(255,255,255,.75)'; c.fill();
      c.restore();
    }
  };

  // ------------------------------------------------------------------ the boxes beside the machine
  P._mini = function (sym, w, h) {                                // a small still for the pay table / the history
    var cv = canvas(w * 2, h * 2), c = cv.getContext('2d'), th = this.th, g = c.createRadialGradient(w, h, 2, w, h, w * 1.2);
    g.addColorStop(0, th.paper[0]); g.addColorStop(1, th.paper[1]); c.fillStyle = g; c.fillRect(0, 0, w * 2, h * 2);
    if (sym.image) this.minis.push({ cv: cv, sym: this.by[sym.id] && this.by[sym.id].image === sym.image ? this.by[sym.id] : sym });
    return cv;
  };
  P._set = function (name, key, fn) { if (this.keys[name] === key) return; this.keys[name] = key; fn.call(this); };

  P._dom = function (g, idle, roll, ph, el) {
    var cfg = this.cfg, E = this.el, src = g || idle, syms = this.syms, self = this, won = ph === 'over' && roll && roll.win ? roll.win : '';
    var cur = (g && g.currency) || idle.currency || cfg.currency;
    this._set('pays', [cfg.show_pays, cfg.theme, src.rtp_pct, JSON.stringify(syms.map(function (s) { return [s.id, s.image, s.odds, s.pays, s.zoom, s.dx, s.dy, s.name]; }))].join('|'), function () {
      E.pt.style.display = cfg.show_pays && syms.length ? '' : 'none';
      if (!cfg.show_pays) return;
      E.hit.textContent = '3 in a line';
      E.pays.className = 'slx-pays' + (syms.length > 8 ? ' two' : ''); E.pays.innerHTML = '';
      syms.slice().sort(function (a, b) { return b.pays - a.pays || b.odds - a.odds; }).forEach(function (s) {
        var d = doc().createElement('div'); d.className = 'slx-pay'; d._id = s.id; d.appendChild(self._mini(s, 46, 39));
        d.insertAdjacentHTML('beforeend', (syms.length > 8 ? '' : '<u>' + esc(s.name) + '</u>') + '<b>' + mult(s.pays) + '<small>1 in ' + (s.odds < 100 ? Math.round(s.odds * 10) / 10 : fmt(s.odds)) + '</small></b>'); E.pays.appendChild(d);
      });
      E.rtp.innerHTML = '<span>returns <b>' + (src.rtp_pct == null ? '—' : src.rtp_pct + '%') + '</b></span><span>wins <b>' + (src.hit_pct == null ? '—' : Math.round(src.hit_pct) + '%') + '</b> of rolls</span>';
    });
    for (var q = E.pays.firstChild; q; q = q.nextSibling) if (q.classList.contains('won') !== (q._id === won)) q.classList.toggle('won', q._id === won);
    var rules = cfg.show_rules && (ph === 'betting' || ph === 'idle');
    this._set('rules', [rules, cfg.commands_text, g && g.min_bet, g && g.max_bet, cur].join('|'), function () {
      E.rules.style.display = rules ? '' : 'none';
      if (!rules) return;
      var lim = g && g.min_bet ? '<p>' + fmt(g.min_bet) + (g.max_bet ? ' to ' + fmt(g.max_bet) : ' or more') + ' ' + esc(cur) + ' a roll</p>' : '';
      E.rules.innerHTML = '<h4>How to play</h4><p>Bet, and the reels roll for <em>everybody</em> who is in.</p><p><em>3 alike</em> in a row or diagonal pays. More lines, more money.</p>' + lim + (cfg.commands_text ? '<div class="cmd">' + esc(cfg.commands_text) + '</div>' : '');
    });
    // players: who is in, then what they got
    var over = ph === 'over' && g && g.last, list = over ? g.last.results || [] : (g && g.players) || [], nxt = g && g.next, max = clamp(+cfg.players_max || 8, 1, 20);
    this._set('players', [cfg.show_players, over ? 1 : 0, max, JSON.stringify(list.slice(0, max + 1)), list.length, nxt ? nxt.players.length + '/' + nxt.total : ''].join('|'), function () {
      E.pl.style.display = cfg.show_players && (g || !cfg.hide_when_idle) ? '' : 'none';
      E.plt.textContent = over ? (won ? 'Winners' : 'This roll') : 'In the roll'; E.pls.textContent = list.length ? list.length + (list.length === 1 ? ' player' : ' players') : '';
      E.pb.innerHTML = list.length ? list.slice(0, max).map(function (p) {
        return '<div class="slx-p"><u>' + esc(p.user) + '</u>' + (over ? '<i class="' + (p.net > 0 ? 'pos' : p.net < 0 ? 'neg' : 'eq') + '">' + signed(p.net) + '</i>' : '<i>' + fmt(p.bet) + '</i>') + '</div>';
      }).join('') + (list.length > max ? '<div class="slx-more">and ' + (list.length - max) + ' more</div>' : '') : '<div class="slx-more">Nobody yet - be the first</div>';
      if (nxt) E.pb.insertAdjacentHTML('beforeend', '<div class="slx-more">Next roll: ' + nxt.players.length + ' in, ' + fmt(nxt.total) + ' ' + esc(cur) + '</div>');
    });
    var rec = src.recent || [];
    this._set('hist', [cfg.show_history, cfg.theme, rec.map(function (r) { return r.id; }).join(',')].join('|'), function () {
      E.hb.style.display = cfg.show_history && rec.length ? '' : 'none'; E.hist.innerHTML = '';
      if (cfg.show_history) rec.slice(0, 10).forEach(function (r) {
        var d = doc().createElement('div'); d.className = 'slx-h' + (r.win ? '' : ' no');
        if (r.win) d.appendChild(self._mini(r.win, 40, 32));
        d.insertAdjacentHTML('beforeend', '<span>' + (r.win ? mult(r.mult) : '–') + '</span>'); E.hist.appendChild(d);
      });
    });
    // what the winner says: over the dimmed pictures, its tail on the one in the middle reel
    var say = won && cfg.show_say && roll.say && roll.say.text && el > 0.5 ? roll.say : null;
    this._set('say', say ? say.text + '|' + roll.lines.join() : '', function () {
      E.say.style.display = say ? '' : 'none';
      if (!say) return;
      var rows = roll.lines.map(function (l) { return LINES[l][1][0]; }), row = Math.min.apply(null, rows), full = roll.lines.length > 3, up = row === 0 && !full;
      E.say.className = 'slx-say ' + (up ? 'up' : 'down'); E.say.innerHTML = '<b>' + esc(say.name) + '</b>' + esc(say.text);
      E.say.style.top = (full ? 262 : up ? RY + CH * 1.42 : RY + CH * (row - 0.42)) + 'px';
      E.say.style.animation = 'none'; void E.say.offsetWidth; E.say.style.animation = '';
    });
    this._set('test', g && g.test ? '1' : '0', function () { E.test.textContent = g && g.test ? 'TEST ROLL' : ''; });
  };

  // A still of the machine in a theme, for choosing one: a canvas `w` pixels wide. faces: up to three [image, picture]
  function thumb(cfg, w, faces) {
    var th = themeOf(cfg), c0 = canvas(w, w * 1.18), c = c0.getContext('2d'), k = w / 830, i;
    c.scale(k, k); c.translate(-262, 6);
    drawCabinet(c, th, String(cfg.title || '').trim() || DEFAULTS.title);
    for (i = 0; i < 9; i++) {
      var x = RX + (i % 3) * (CW + GAP), y = RY + Math.floor(i / 3) * CH, f = faces && faces.length && faces[(i % 3 + 2 * Math.floor(i / 3)) % faces.length];
      if (i < 3) { c.fillStyle = vgrad(c, RY, RY + RH, [[0, th.paper[1]], [0.5, th.paper[0]], [1, th.paper[1]]]); c.fillRect(x, RY, CW, RH); }
      if (f) drawFace(c, f[0], f[1], x, y, CW, CH);
    }
    drawGlass(c, th);
    var me = { th: th }; P._lights.call(me, c, 0, 'still', 0, false, false); if (th.fire) P._fire.call(me, c, 3, '', 0, false); P._lever.call(me, c, -1);
    return c0;
  }

  var API = HG.slots = {
    BASE_W: BASE_W, BASE_H: BASE_H, THEMES: THEMES, DEFAULTS: DEFAULTS, APPEARANCE: APPEARANCE, LINES: LINES, CELL_W: CW, CELL_H: CH, drawFace: drawFace,
    planRoll: planRoll, reelAt: reelAt, thumb: thumb,
    create: function (container, config, opts) {
      var o = new SL(container, config, opts);
      return { setConfig: function (c) { o.setConfig(c); }, resize: function () { o.resize(); }, setState: function (s) { o.setState(s); }, reset: function () { o.reset(); }, destroy: function () { o.destroy(); }, _o: o };
    }
  };
  // A roll nobody sees, when the overlay opens: the first time a browser draws all this, the graphics card has to build its
  // programs for it, and that stops the picture for half a second. Better now than when the lever goes down for real.
  function rehearse(cfg, syms) {
    if (!syms || syms.length < 3 || !doc().body) return;
    var d = doc().createElement('div'), o, ids = syms.slice(0, 3).map(function (s) { return s.id; }), step = 0;
    d.style.cssText = 'position:fixed;left:-4000px;top:0;width:1105px;height:833px;pointer-events:none'; d.setAttribute('aria-hidden', 'true');
    doc().body.appendChild(d);
    function state(phase, at) {
      return { state: phase, visible: true, idle: {}, game: { id: 'rehearsal', phase: phase, phase_ms: 9000, ends_in_ms: 5000, elapsed_ms: at, puller: 'x', on_the_line: 1, symbols: syms, recent: [], players: [{ user: 'x', bet: 1 }],
        roll: phase === 'betting' ? null : { grid: [[ids[1], ids[2], ids[1]], [ids[0], ids[0], ids[0]], [ids[2], ids[1], ids[2]]], win: ids[0], lines: [0], pays: 2, mult: 2, ms: 6500, seed: 1, say: { symbol: ids[0], name: 'x', text: 'x', url: '', by: 'overlay', at_ms: 0 } },
        last: phase === 'over' ? { win: ids[0], name: 'x', lines: [0], mult: 2, big: true, total_bet: 1, total_paid: 2, results: [{ user: 'x', bet: 1, paid: 2, net: 1 }] } : null } };
    }
    try { o = new SL(d, cfg, { sound: false }); } catch (e) { d.remove(); return; }
    (function next() {
      var s = [['betting', 500], ['spinning', 200], ['spinning', 1500], ['spinning', 5200], ['over', 900]][step++];
      if (!s) { o.destroy(); d.remove(); return; }
      o.setState(state(s[0], s[1])); setTimeout(next, 350);
    })();
  }

  // the pictures on the reels now, before the first bet needs them
  if (root.document && root.fetch && /^http/.test((root.location || {}).protocol || '')) {
    root.fetch('/games/api/slots/table').then(function (r) { return r.json(); }).then(function (d) {
      var syms = (d.game || d.idle || {}).symbols;
      prepare(syms);
      if (!root.HexGamesOverlay) return;                          // (the overlay page only: the panel's mirror is small and silent)
      setTimeout(function () { output(); still(); }, 300);
      var mine = (root.HexGamesOverlay.slots || {}).slots;
      if (!d.game) setTimeout(function () { if (!(mine && mine.inst)) rehearse((mine && mine.eff) || {}, syms); }, 900);
    }).catch(quiet);
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = API;      // (the tests)
})(typeof window !== 'undefined' ? window : globalThis);
