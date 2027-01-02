/*
 * Hexcast Games — Slot Machine panel tab                         slots_panel.js
 *
 * The Slot Machine tab of the Games panel (section#tab-slots). The panel itself (OBS card, live mirror,
 * controls, play as, players, history, ledger, settings, placement & look editor, API card) is
 * round_common.js, shared with the other bet-window games; this file is the game: its settings, wording,
 * sample roll for the editor - and the Pictures card: what is on the reels, in what order, what each
 * picture pays and says, uploads (made small right here in the browser) and pictures of the avatars of the
 * Avatars module.
 *
 * Plain browser script. games_panel.html loads it after round_common.js and the slots.js renderer
 * (window.HexGames.slots) when the Slot Machine is installed. It needs nothing of the other games.
 */
(function () {
  'use strict';

  var GP = window.GamesPage || {};
  var RC = GP.round;
  if (!RC) return;
  var esc = GP.esc, num = RC.num, clamp = RC.clamp, fmt = RC.fmt, signed = RC.signed, sum = RC.sum, roundState = RC.roundState;
  function toast(m, ms) { if (typeof GP.toast === 'function') GP.toast(m, ms); }
  function renderer() { return window.HexGames && window.HexGames.slots; }
  function mult(m) { m = +m || 0; return '×' + (m >= 100 ? String(Math.round(m)) : String(Math.round(m * 100) / 100)); }
  function pct(p) { p = +p || 0; return (p >= 10 ? p.toFixed(0) : p >= 1 ? p.toFixed(1) : p >= 0.1 ? p.toFixed(2) : p.toFixed(3)) + '%'; }
  function oneIn(o) { return o < 100 ? String(Math.round(o * 10) / 10) : fmt(o); }
  function el(html) { var d = document.createElement('div'); d.innerHTML = html; return d.firstChild; }
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }

  var SIDE = 384;                              // pictures are kept this big at most (slots.py IMAGE_SIDE): a place on the reels is ~170 px
  var DRAWN = '/plugins/games_slots/static/symbols/';        // the set the machine comes with
  var INFO = {};                               // the last GET /symbols (return, winning rolls): for the editor's sample

  // ======================================================================
  // pictures
  // ======================================================================
  var IMGS = {};
  function loadImg(src) {                      // an address or a file -> an <img> that is ready
    return new Promise(function (yes, no) {
      var blob = src instanceof Blob, url = blob ? URL.createObjectURL(src) : src, im = new Image();
      im.onload = function () { if (blob) setTimeout(function () { URL.revokeObjectURL(url); }, 10000); yes(im); };
      im.onerror = function () { if (blob) URL.revokeObjectURL(url); no(new Error('not a picture this browser can read')); };
      im.src = url;
    });
  }
  function shared(url) { return IMGS[url] || (IMGS[url] = loadImg(url).catch(function (e) { delete IMGS[url]; throw e; })); }
  var lane = Promise.resolve(), LANES = [lane, lane, lane, lane], turn = 0;
  function inTurn(job) { var i = turn++ % LANES.length, p = LANES[i].then(job); LANES[i] = p.catch(function () { }); return p; }
  function sizeOf(im) { return [im.naturalWidth || im.width || 512, im.naturalHeight || im.height || 512]; }

  // the part of a picture that is not empty: [x0, y0, x1, y1] in 0..1
  function inkBox(im) {
    var s = sizeOf(im), k = Math.min(1, 400 / Math.max(s[0], s[1])), w = Math.max(1, Math.round(s[0] * k)), h = Math.max(1, Math.round(s[1] * k));
    var c = document.createElement('canvas'); c.width = w; c.height = h;
    var g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(im, 0, 0, w, h);
    var d = g.getImageData(0, 0, w, h).data, x0 = w, y0 = h, x1 = -1, y1 = -1, x, y;
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) if (d[(y * w + x) * 4 + 3] > 14) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
    return x1 < 0 ? [0, 0, 1, 1] : [x0 / w, y0 / h, (x1 + 1) / w, (y1 + 1) / h];
  }
  function toBlob(c) {
    return new Promise(function (yes, no) { c.toBlob(function (b) { b ? yes(b) : no(new Error('the picture could not be made smaller')); }, 'image/webp', 0.9); });
  }
  // One or two pictures (mouth closed, mouth open) -> small ones, the empty border cut off. Two of the same size are
  // cut alike, so the face does not jump when the mouth moves. `tall`: at most this many times as high as wide (from the top).
  async function small(a, b, tall) {
    var sa = sizeOf(a), sb = b && sizeOf(b), same = b && sa[0] === sb[0] && sa[1] === sb[1], box = inkBox(a), bb = b && inkBox(b);
    if (same) box = bb = [Math.min(box[0], bb[0]), Math.min(box[1], bb[1]), Math.max(box[2], bb[2]), Math.max(box[3], bb[3])];
    async function one(im, s, q) {
      var x = q[0] * s[0], y = q[1] * s[1], w = (q[2] - q[0]) * s[0], h = (q[3] - q[1]) * s[1];
      if (tall && h > w * tall) h = w * tall;
      var k = Math.min(im.src && /svg/i.test(im.src) ? 9 : 1, SIDE / Math.max(w, h)), c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
      var g = c.getContext('2d'); g.imageSmoothingQuality = 'high'; g.drawImage(im, x, y, w, h, 0, 0, c.width, c.height);
      return toBlob(c);
    }
    return { image: await one(a, sa, box), talk: b ? await one(b, sb, bb) : null };
  }

  // A pile of files -> [{name, image: File, talk: File | null}]. PNGtuber frames (mouth open / closed, eyes open / closed)
  // that lie in one folder, or share a name, are one picture; anything else is a picture of its own.
  var FRAME = /(?:^|[^a-z])((?:eyes?|mouth)[ _-]*(?:open(?:ed)?|closed?|shut)|idle|talk(?:ing)?|speak(?:ing)?|silent|quiet|blink(?:ing)?)(?=[^a-z]|$)/i;
  function groupFiles(files) {
    var groups = {}, order = [];
    files.forEach(function (f) {
      var path = String(f.path2 || f.webkitRelativePath || f.name), parts = path.split('/'), file = parts.pop().replace(/\.[^.]+$/, ''), key = path, name = file;
      if (FRAME.test(file)) {
        var rest = file; while (FRAME.test(rest)) rest = rest.replace(FRAME, ' ');
        rest = rest.replace(/^[\s\d_.-]+/, '').replace(/[\s\d_.-]+$/, '');
        name = rest || parts[parts.length - 1] || 'Picture'; key = parts.join('/') + '|' + rest.toLowerCase();
      }
      if (!groups[key]) { groups[key] = { name: nice(name), files: [] }; order.push(key); }
      groups[key].files.push({ f: f, n: file.toLowerCase() });
    });
    var talks = order.some(function (k) { return groups[k].files.length > 1; });
    if (talks) order = order.filter(function (k) { return groups[k].files.length > 1 || !/[ _-]preview$/.test(groups[k].files[0].n); });     // ("Bert-preview.png" next to the folder Bert)
    return order.map(function (k) {
      var g = groups[k], best = function (test) {          // eyes open before eyes closed
        return g.files.filter(function (x) { return test(x.n); }).sort(function (a, b) { return shut(a.n) - shut(b.n); })[0];
      };
      var shut = function (n) { return /eyes?[ _-]*(closed?|shut)|blink/.test(n) ? 1 : 0; };
      var open = best(function (n) { return /mouth[ _-]*open|talk|speak/.test(n); }), closed = best(function (n) { return !/mouth[ _-]*open|talk|speak/.test(n); });
      return { name: g.name, image: (closed || open).f, talk: closed && open ? open.f : null };
    });
  }
  function nice(s) { return Array.from(String(s).replace(/[_\s]+/g, ' ').trim()).slice(0, 24).join('').trim() || 'Picture'; }

  async function filesOf(dt) {                 // dropped files and whole folders
    var out = [], entries = [].map.call(dt.items || [], function (i) { return i.webkitGetAsEntry && i.webkitGetAsEntry(); }).filter(Boolean);
    async function walk(e) {
      if (e.isFile) { var f = await new Promise(function (y, n) { e.file(y, n); }); f.path2 = e.fullPath.replace(/^\//, ''); out.push(f); return; }
      var rd = e.createReader(), list;
      do { list = await new Promise(function (y, n) { rd.readEntries(y, n); }); for (var i = 0; i < list.length; i++) await walk(list[i]); } while (list.length);
    }
    if (!entries.length) return [].slice.call(dt.files || []);
    for (var i = 0; i < entries.length; i++) await walk(entries[i]);
    return out;
  }
  function isPicture(f) { return /^image\//.test(f.type) || /\.(png|jpe?g|webp|gif|svg|avif|bmp)$/i.test(f.name); }
  function pickFiles(accept, folder) {
    return new Promise(function (yes) {
      var i = document.createElement('input'); i.type = 'file'; i.multiple = true; if (accept) i.accept = accept; if (folder) i.webkitdirectory = true;
      i.style.display = 'none'; document.body.appendChild(i);
      i.onchange = function () { yes([].slice.call(i.files)); i.remove(); };
      i.oncancel = function () { yes([]); i.remove(); };
      i.click();
    });
  }

  // ---- pictures of avatars ----
  // The Avatars overlay page, loaded once more in a corner nobody sees, with one avatar of our own making on it: each model in
  // turn stands still, opens its mouth, closes it, and is drawn into a picture. Nothing of the streamer's own avatars changes.
  function Studio() { this.frame = null; this.stage = null; }
  Studio.prototype.open = async function () {
    var f = this.frame = document.createElement('iframe');
    f.style.cssText = 'position:fixed;right:0;bottom:0;width:640px;height:360px;opacity:.01;pointer-events:none;border:0;z-index:-1'; f.tabIndex = -1; f.setAttribute('aria-hidden', 'true');
    f.src = '/avatar/overlay?audio=0&avatar=hexcast-slots-photo'; document.body.appendChild(f);
    for (var t = 0; t < 100; t++) {
      await wait(150);
      var w = f.contentWindow, s = w && w.HexAvatar && w.HexAvatar.stages && w.HexAvatar.stages[0];
      if (w && w.document.readyState === 'complete' && !w.PIXI) throw new Error('open the Avatars tab once first: it sets up what draws the avatars');
      if (s && s.app && s.app.renderer && Object.keys(s.models).length) {
        this.win = w; this.stage = s; this.set = s.setConfig.bind(s); s.setConfig = function () { };       // (what the server says about the real avatars is not for this page)
        return this;
      }
    }
    throw new Error('the avatar page did not start');
  };
  Studio.prototype.close = function () { if (this.frame) this.frame.remove(); this.frame = null; };
  Studio.prototype.shoot = async function (model) {
    var s = this.stage, name = 'hexcast-slots-photo', t, av;
    if (!s.models[model] || s.models[model].ok === false) throw new Error('that model does not load');
    this.set({ stage: { fps: 60 }, avatars: [] }, {});
    this.set({ stage: { fps: 60 }, avatars: [{ name: name, model: model, visible: true, overlay: s.overlayId || 'main', keep_loaded: true, x: 50, y: 50, scale: 1, rotation: 0, flip: false,
      idle: { blink: false, breath: false, sway: 0, gaze: 0, speech_motion: 0, physics: true, fps: 60, idle_motion: false }, mouth: { lipsync: true, source: 'speech', gain: 1, cutoff: 0.08, smoothing: 0, open: 1 },
      emotions: {}, items: [], colors: {}, attach: null, light: { enabled: false, lights: [] }, outline: { enabled: false }, backgrounds: [], background: '', throw: {} }] }, {});
    av = s.avatars[name];
    for (t = 0; !(av && av.model && !av.loading && (!av.procedural || av.procedural.frames > 3)); t++) {
      if (t > 300) throw new Error('it took too long to load');
      await wait(100);
    }
    var self = this, eyes = { EyeOpenLeft: 1, EyeOpenRight: 1 }, box = null;
    async function pose(open) {
      var v = Object.assign({}, eyes, { MouthOpen: open ? 1 : 0, VoiceA: open ? 1 : 0, VoiceVolume: open ? 1 : 0, VoiceVolumePlusMouthOpen: open ? 1 : 0, MouthSmile: 0.6 });
      av.command({ cmd: 'params', values: v, fade: 0 });
      await wait(open ? 450 : 1300);
      if (!box) { var b = av.node.getLocalBounds(); box = new self.win.PIXI.Rectangle(Math.floor(b.x), Math.floor(b.y), Math.ceil(b.width), Math.ceil(b.height)); }
      return s.app.renderer.extract.canvas({ target: av.node, frame: box, resolution: 1.5 });
    }
    var shut = await pose(false), open = await pose(true), k = shut.width / box.width;
    // head and shoulders: a place on the reels is small. The model's own points say where the head is, else its mouth does
    function pin(n) { var q = av.anchorPin(n), f = q && av.pinFrame(q); return f && isFinite(f.x) && isFinite(f.y) ? { x: (f.x - box.x) * k, y: (f.y - box.y) * k } : null; }
    var face = pin('face'), top = pin('head_top'), d = face && top ? face.y - top.y : 0;
    var h = d > shut.height * 0.01 ? { x: face.x, y0: top.y - d, y1: face.y + 2.3 * d } : byMouth(shut, open, await pose(false));
    return { shut: headOf(shut, h), open: headOf(open, h) };
  };
  // Where the photo with the mouth open differs from the ones before and after it is the mouth (what differs between those two
  // moves by itself: hair, wings, a glow); from the top of the head above it down to there is most of a head
  function byMouth(a, b, again) {
    var k = 320 / Math.max(a.width, a.height), w = Math.round(a.width * k), h = Math.round(a.height * k), xs = [], ys = [], ink = 0, i, x, y;
    var px = [a, b, again].map(function (c) { var t = document.createElement('canvas'); t.width = w; t.height = h; var g = t.getContext('2d'); g.drawImage(c, 0, 0, w, h); return g.getImageData(0, 0, w, h).data; });
    function differ(i, n) { return Math.abs(px[0][i * 4] - px[n][i * 4]) + Math.abs(px[0][i * 4 + 1] - px[n][i * 4 + 1]) + Math.abs(px[0][i * 4 + 2] - px[n][i * 4 + 2]); }
    for (i = 0; i < w * h; i++) {
      if (px[0][i * 4 + 3] > 40) ink++;
      if (differ(i, 1) > 70 && differ(i, 2) < 30) { xs.push(i % w); ys.push(Math.floor(i / w)); }
    }
    if (xs.length < 3 || xs.length > ink * 0.06) return null;             // (nothing moved, or everything did)
    function mid(l) { l.sort(function (p, q) { return p - q; }); return l[l.length >> 1]; }
    x = mid(xs); y = mid(ys);
    for (i = 0; i < y; i++) { var hit = 0; for (var j = Math.max(0, x - 5); j < Math.min(w, x + 6); j++) if (px[0][(i * w + j) * 4 + 3] > 40) hit++; if (hit > 5) break; }
    return y - i > 4 ? { x: x / k, y0: (i - (y - i) * 0.12) / k, y1: (y + (y - i) * 0.85) / k } : null;
  }
  function headOf(c, h) {
    var H = h ? h.y1 - h.y0 : 0, W = H * 1.25, x0 = h ? Math.max(0, h.x - W / 2) : 0, y0 = h ? Math.max(0, h.y0) : 0, x1 = h ? Math.min(c.width, h.x + W / 2) : 0, y1 = h ? Math.min(c.height, h.y1) : 0;
    if (x1 - x0 < 20 || y1 - y0 < 20) return c;
    var t = document.createElement('canvas'); t.width = Math.round(x1 - x0); t.height = Math.round(y1 - y0);
    t.getContext('2d').drawImage(c, x0, y0, x1 - x0, y1 - y0, 0, 0, t.width, t.height);
    return t;
  }

  // ======================================================================
  // the Pictures card
  // ======================================================================
  function picturesCard(id) {
    return '<div class="card sl-card" id="' + id('pcard') + '"><h2>Pictures <span class="pill" id="' + id('ppics') + '">—</span></h2>' +
      '<p class="hint">What is on the reels. <b>The top one comes up most and pays least, the bottom one is the jackpot</b>: drag to change the order. Click a picture to frame it, give it lines to say and a voice. ' +
      'Drop pictures or whole PNGtuber folders right here (<code>mouth open</code> / <code>mouth closed</code> files become one picture that talks). Everything is made small before it is stored, so the reels stay smooth.</p>' +
      '<div class="row" style="margin-top:0"><button class="act" id="' + id('padd') + '">＋ Add pictures</button>' +
      '<button class="sec" id="' + id('pfold') + '" title="A folder of pictures, or a folder of PNGtuber folders">＋ Add a folder</button>' +
      '<button class="sec" id="' + id('pava') + '" style="display:none" title="Your PNGtubers and the other models of the Avatars tab">＋ From my avatars</button>' +
      '<button class="sec" id="' + id('preset') + '" title="Cherries, bells, sevens: the set the machine came with. Your own pictures are removed.">Start over</button></div>' +
      '<div class="rp-out" id="' + id('pmsg') + '"></div>' +
      '<div class="sl-odds"><label class="sl-ck"><input type="checkbox" id="' + id('auto') + '"> Work out odds and payouts for me</label>' +
      '<label title="How many of all rolls pay something">Winning rolls <input type="range" id="' + id('ahit') + '" min="10" max="50" step="1"><b id="' + id('ahitv') + '"></b></label>' +
      '<label title="How much of all bets comes back to the players over time; the rest is the house edge">Return <input type="range" id="' + id('aret') + '" min="70" max="120" step="1"><b id="' + id('aretv') + '"></b></label></div>' +
      '<div class="sl-list" id="' + id('pon') + '"></div>' +
      '<div id="' + id('poffbox') + '"><h3>Not on the reels <span class="note">click one to put it on</span></h3><div class="sl-grid" id="' + id('poff') + '"></div></div></div>';
  }

  var CSS = [
    '.sl-card.drop{outline:2px dashed var(--amber);outline-offset:-6px}',
    '.sl-odds{display:flex;gap:8px 26px;flex-wrap:wrap;align-items:center;margin:12px 0 10px;font-size:13px;color:var(--dim)}',
    '.sl-odds label{display:flex;gap:8px;align-items:center;white-space:nowrap} .sl-odds input[type=checkbox]{width:auto;flex:none;margin:0} .sl-odds b{color:var(--ink);font:600 12px var(--mono);min-width:38px} .sl-ck{color:var(--ink);cursor:pointer}',
    '.sl-odds.own label:not(.sl-ck){opacity:.35;pointer-events:none}',
    '.sl-row{display:flex;align-items:center;gap:11px;padding:5px 8px;border:1px solid var(--line);border-radius:10px;margin-bottom:5px;background:rgba(255,255,255,.015)}',
    '.sl-row:hover{border-color:var(--border-hover)} .sl-row.drag{opacity:.35} .sl-row.over{box-shadow:0 -3px 0 var(--amber)} .sl-row.under{box-shadow:0 3px 0 var(--amber)}',
    '.sl-grip{cursor:grab;color:var(--dim);font-size:17px;padding:8px 2px;touch-action:none;user-select:none}',
    '.sl-row canvas,.sl-tile canvas{border-radius:7px;display:block;cursor:pointer;flex:none}',
    '.sl-nm{flex:1 1 150px;min-width:90px;cursor:pointer} .sl-nm b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .sl-nm small{color:var(--dim);font-size:11.5px}',
    '.sl-n{display:flex;align-items:center;gap:5px;font-size:12px;color:var(--dim);white-space:nowrap} .sl-n input{width:74px;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:7px;padding:6px 7px;font:13px var(--mono)}',
    '.sl-n b{color:var(--ink);font:600 13px var(--mono);min-width:44px;display:inline-block} .sl-pc{width:112px;font-size:11.5px;color:var(--dim);line-height:1.35} .sl-pc b{color:var(--ink)}',
    '.sl-b{display:flex;gap:4px} .sl-b button{background:#1c1c25;color:var(--ink);border:1px solid var(--line);border-radius:7px;width:31px;height:31px;cursor:pointer;font-size:13px;padding:0} .sl-b button:hover{border-color:var(--accent)}',
    '.sl-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(86px,1fr));gap:8px;max-height:420px;overflow:auto;padding:2px}',
    '.sl-tile{position:relative;border:1px solid var(--line);border-radius:9px;padding:5px;text-align:center;font-size:11.5px;cursor:pointer;overflow:hidden} .sl-tile:hover{border-color:var(--accent)}',
    '.sl-tile canvas{width:100%!important;height:auto!important} .sl-tile span{display:block;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .sl-tile.on{border-color:var(--good);box-shadow:0 0 0 1px var(--good)} .sl-tile.na{opacity:.45}',
    '.sl-tile button{position:absolute;right:3px;top:3px;width:24px;height:24px;border-radius:6px;border:1px solid var(--line);background:rgba(20,20,26,.85);color:var(--ink);cursor:pointer;font-size:12px;padding:0}',
    '.modal.sl-modal{max-width:880px} .sl-ed{display:grid;grid-template-columns:352px 1fr;gap:18px} .sl-ed canvas{width:352px;height:300px;border-radius:10px;cursor:grab;touch-action:none;display:block} .sl-ed canvas:active{cursor:grabbing}',
    '.sl-ed label.f{margin-bottom:10px} .sl-ed label.f input,.sl-ed label.f select,.sl-ed textarea{background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:7px;padding:8px;font-family:inherit;font-size:13px;line-height:1.4;width:100%;box-sizing:border-box;text-transform:none;letter-spacing:0;font-weight:400}',
    '.sl-ed input[type=range]{accent-color:var(--accent)} .sl-ed textarea{min-height:88px;resize:vertical} .sl-ed input:disabled{opacity:.5}',
    '.sl-ed .editor-row{margin-top:8px} .sl-btns{display:flex;gap:6px;flex-wrap:wrap;margin-top:9px} .modal .sl-btns button{padding:7px 10px}',
    '.sl-snd{display:flex;align-items:center;gap:7px;font-size:12.5px;padding:3px 0} .sl-snd span{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .modal .sl-snd button{padding:4px 9px}',
    '.sl-pick{max-height:min(60vh,620px);overflow:auto;padding-right:4px} .sl-pick .sl-grid{max-height:none;overflow:visible} .sl-sec{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:14px 0 8px;font-size:13px} .sl-sec:first-child{margin-top:2px} .sl-sec b{font-size:14px} .sl-sec .note{flex:1;min-width:120px;margin:0}',
    '.modal .sl-sec button{padding:7px 11px;font-size:12.5px} .sl-empty{grid-column:1/-1;color:var(--dim);font-size:12.5px;padding:6px 2px}',
    '.sl-look{margin-top:16px;border-top:1px solid var(--line);padding-top:13px} .sl-lh{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px} .sl-lh b{font-size:14px} .sl-lh .note{flex:1;min-width:160px;margin:0}',
    '.sl-themes{display:grid;grid-template-columns:repeat(auto-fill,minmax(128px,1fr));gap:9px} .sl-theme{background:#0c0c12;border:1px solid var(--line);border-radius:10px;padding:5px 5px 7px;cursor:pointer;color:var(--ink);font:600 12.5px inherit;font-family:inherit;text-align:center} .sl-theme:hover{border-color:var(--border-hover)}',
    '.sl-theme canvas{display:block;width:100%;height:auto;margin-bottom:5px} .sl-theme.on{border-color:var(--good);box-shadow:0 0 0 1px var(--good)}',
    '@media (max-width:820px){.sl-ed{grid-template-columns:1fr}.sl-pc{display:none}.sl-row{flex-wrap:wrap}}'
  ].join('\n');

  // A picture as the reels show it, on the reel's own paper
  function face(sym, w, h, talk) {
    var c = document.createElement('canvas'), dpr = Math.min(2, window.devicePixelRatio || 1);
    c.width = w * dpr; c.height = h * dpr; c.style.width = w + 'px'; c.style.height = h + 'px';
    paint(c, sym, talk);
    return c;
  }
  function paint(c, sym, talk) {
    var R = renderer(), url = (talk && sym.talk) || sym.image, th = R && (R.THEMES[(paint.theme && paint.theme()) || 'infernal'] || R.THEMES.infernal), tok = c._tok = {};
    function go(im) {
      if (c._tok !== tok) return;
      var g = c.getContext('2d'), W = c.width, H = c.height, q = g.createLinearGradient(0, 0, 0, H), p = th ? th.paper : ['#fff', '#ccc'];
      q.addColorStop(0, p[1]); q.addColorStop(0.5, p[0]); q.addColorStop(1, p[1]); g.fillStyle = q; g.fillRect(0, 0, W, H);
      if (im && R) R.drawFace(g, im, sym, 0, 0, W, H);
      else { g.fillStyle = 'rgba(0,0,0,.55)'; g.font = '800 ' + H * 0.4 + 'px sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText((sym.name || '?').charAt(0), W / 2, H / 2); }
    }
    if (sym.file) { inTurn(function () { return c.isConnected ? loadImg(sym.file).then(go) : null; }).catch(function () { go(null); }); return; }
    if (!url) { go(null); return; }
    shared(url).then(go, function () { go(null); });
  }

  var METHODS = {
    // ---- load / save ----
    loadPics: async function () {
      var r = await this.req('GET', this.api + '/symbols');
      if (r.ok && !this._pdirty && !this._pbusy) this.takePics(r.d);
    },
    takePics: function (d) { this.pics = INFO = d; this.renderPics(); this.renderLook(); if (this.ed) this.ed.refresh(); },
    on: function () { return this.pics.symbols.filter(function (s) { return s.on; }); },
    // every change is saved by itself, a moment later (`now`: at once) -> true when the server has it
    savePics: function (now) {
      var self = this;
      this._pdirty = true;
      clearTimeout(this._psT);
      this.$('ppics').textContent = 'saving…';
      if (!now) { this._psT = setTimeout(function () { self.savePics(true); }, 500); return Promise.resolve(true); }
      return (this._pq = (this._pq || Promise.resolve()).then(async function () {
        if (!self._pdirty) return true;
        self._pdirty = false; self._pbusy = true;
        var p = self.pics, on = self.on(), off = p.symbols.filter(function (s) { return !s.on; });
        var r = await self.req('POST', self.api + '/symbols', { symbols: on.concat(off), auto_odds: p.auto_odds, auto_hit: p.auto_hit, auto_return: p.auto_return });
        self._pbusy = false;
        if (r.ok) { if (!self._pdirty) self.takePics(r.d); return true; }
        toast(r.d.error || 'could not save the pictures', 4000);
        if (!self._pdirty) self.loadPics();
        return false;
      }));
    },
    say: function (text, bad) { var m = this.$('pmsg'); if (m) { m.textContent = text || ''; m.className = 'rp-out' + (bad ? ' err' : ''); } },

    // ---- the list ----
    renderPics: function () {
      var self = this, p = this.pics, on = this.on(), off = p.symbols.filter(function (s) { return !s.on; }), box = this.$('pon'), grid = this.$('poff');
      var pill = this.$('ppics');
      if (p.problem) { pill.textContent = p.problem; pill.className = 'pill off'; }
      else { pill.textContent = on.length + ' on the reels · ' + Math.round(p.hit_pct) + '% of rolls win · ' + p.rtp_pct + '% return'; pill.className = 'pill ' + (p.rtp_pct > 100 ? 'off' : 'on'); }
      this.$('auto').checked = p.auto_odds; this.host.querySelector('.sl-odds').classList.toggle('own', !p.auto_odds);
      if (document.activeElement !== this.$('ahit')) this.$('ahit').value = p.auto_hit;
      if (document.activeElement !== this.$('aret')) this.$('aret').value = p.auto_return;
      this.$('ahitv').textContent = Math.round(p.auto_hit) + '%'; this.$('aretv').textContent = Math.round(p.auto_return) + '%';
      if (box.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') {      // somebody types a number here: only the figures
        on.forEach(function (s) { var r = [].find.call(box.children, function (x) { return x.dataset.id === s.id; }); if (r) r.querySelector('.sl-pc').innerHTML = self.figures(s); });
      } else {
        box.innerHTML = '';
        on.forEach(function (s, i) { box.appendChild(self.row(s, i, on.length)); });
      }
      this.$('poffbox').style.display = off.length ? '' : 'none';
      grid.innerHTML = '';
      off.forEach(function (s) {
        var t = el('<div class="sl-tile" title="' + esc(s.name) + ': put it on the reels"><span>' + esc(s.name) + '</span><button title="Edit">✎</button></div>');
        t.insertBefore(face(s, 88, 75), t.firstChild);
        t.onclick = function () { self.switchOn(s); };
        t.querySelector('button').onclick = function (e) { e.stopPropagation(); self.openPic(s.id); };
        grid.appendChild(t);
      });
    },
    figures: function (s) { return '<b>' + pct(s.pct) + '</b> of rolls<br>gives back ' + pct(s.return_pct); },
    row: function (s, i, n) {
      var self = this, auto = this.pics.auto_odds, bits = [];
      if (s.talk) bits.push('talks');
      if (s.sounds.length) bits.push(plural(s.sounds.length, 'voice clip'));
      if (s.lines.length) bits.push(plural(s.lines.length, 'line'));
      if (s.avatar) bits.push('voiced by ' + s.avatar);
      var d = el('<div class="sl-row" data-id="' + esc(s.id) + '"><span class="sl-grip" title="Drag: further down is rarer and pays more">⠿</span>' +
        '<div class="sl-nm"><b>' + esc(s.name) + '</b><small>' + esc((i === n - 1 && auto ? 'jackpot' + (bits.length ? ' · ' : '') : '') + bits.join(' · ')) + '</small></div>' +
        (auto ? '<span class="sl-n">1 in <b>' + oneIn(s.odds) + '</b></span><span class="sl-n">pays <b>' + mult(s.pays) + '</b></span>'
          : '<span class="sl-n">1 in <input type="number" class="o" min="1.5" step="any" value="' + s.odds + '"></span><span class="sl-n">pays × <input type="number" class="p" min="1" step="any" value="' + s.pays + '"></span>') +
        '<span class="sl-pc">' + this.figures(s) + '</span>' +
        '<span class="sl-b"><button class="t" title="Test roll that this picture wins (no coins move)">▶</button><button class="e" title="Edit">✎</button><button class="x" title="Take it off the reels">✕</button></span></div>');
      d.insertBefore(face(s, 70, 60), d.children[1]);
      d.querySelector('canvas').onclick = d.querySelector('.sl-nm').onclick = d.querySelector('.e').onclick = function () { self.openPic(s.id); };
      d.querySelector('.t').onclick = function () { self.testPic(s); };
      d.querySelector('.x').onclick = function () { s.on = false; self.renderPics(); self.savePics(true); };
      ['o', 'p'].forEach(function (k) {
        var f = d.querySelector('input.' + k); if (!f) return;
        f.oninput = function () { var v = num(f.value, 0); if (v >= (k === 'o' ? 1.5 : 1)) { s[k === 'o' ? 'odds' : 'pays'] = v; self.savePics(); } };
        f.onblur = function () { setTimeout(function () { if (!self._pdirty && !self._pbusy) self.renderPics(); }, 50); };
      });
      this.wireDrag(d);
      return d;
    },
    wireDrag: function (d) {                       // by its grip, with the pointer (works with touch too)
      var self = this, box = this.$('pon'), grip = d.querySelector('.sl-grip'), at = null;
      function clear() { [].forEach.call(box.children, function (r) { r.classList.remove('over', 'under'); }); }
      grip.onpointerdown = function (e) { e.preventDefault(); grip.setPointerCapture(e.pointerId); d.classList.add('drag'); at = -1; };
      grip.onpointermove = function (e) {
        if (at === null) return;
        var rows = [].slice.call(box.children), y = e.clientY, i = 0;
        while (i < rows.length && y > rows[i].getBoundingClientRect().top + rows[i].offsetHeight / 2) i++;
        at = i; clear();
        if (rows[i]) rows[i].classList.add('over'); else if (rows.length) rows[rows.length - 1].classList.add('under');
      };
      grip.onpointerup = grip.onpointercancel = function (e) {
        if (at === null) return;
        var to = at; at = null; clear(); d.classList.remove('drag');
        if (to < 0 || e.type === 'pointercancel') return;
        var on = self.on(), from = on.findIndex(function (s) { return s.id === d.dataset.id; });
        if (to > from) to--;
        if (to === from) return;
        on.splice(to, 0, on.splice(from, 1)[0]);
        self.pics.symbols = on.concat(self.pics.symbols.filter(function (s) { return !s.on; }));
        self.renderPics(); self.savePics(true);
      };
    },
    // onto the reels: where its old odds put it
    place: function (s) {
      var all = this.pics.symbols, i;
      if (this.on().length >= this.pics.limits.on_max) return false;
      if (all.indexOf(s) >= 0) all.splice(all.indexOf(s), 1);
      s.on = true;
      for (i = 0; i < all.length && !(all[i].on && all[i].odds > s.odds); i++) if (!all[i].on) break;
      all.splice(i, 0, s);
      return true;
    },
    switchOn: function (s) {
      if (!this.place(s)) { toast('There are ' + this.pics.limits.on_max + ' pictures on the reels already: take one off first', 3500); return; }
      this.renderPics(); this.savePics(true);
    },
    testPic: async function (s) {
      if (!(await this.savePics(true))) return;
      if (!s.on) { toast('Put it on the reels first'); return; }
      this.act('/test', { symbol: s.id }, 'Test roll: ' + s.name + ' wins (no coins move)');
    },

    // ---- adding ----
    put: async function (blob, name) {
      var f = new FormData(), ext = { 'image/webp': '.webp', 'image/png': '.png', 'image/jpeg': '.jpg' }[blob.type];
      f.append('file', blob, blob.name || (name || 'picture') + (ext || '.png'));
      var r; try { r = await fetch(this.api + '/upload', { method: 'POST', body: f }); } catch (e) { throw new Error('Hexcast does not answer'); }
      var d = {}; try { d = await r.json(); } catch (e) { }
      if (!r.ok) throw new Error(d.error || 'HTTP ' + r.status);
      return d;
    },
    // jobs: [{name, make() -> {image: Blob, talk: Blob | null}, alone, picked}] - several at a time, then one save
    addAll: async function (jobs) {
      var self = this, i = 0, done = 0, bad = [], fresh = [], old = 0, room = this.pics.limits.max - this.pics.symbols.length;
      if (this._adding) { toast('Still adding the last ones'); return; }
      this._adding = true;
      async function one() {
        while (i < jobs.length) {
          var at = i++, j = jobs[at];
          try {
            var m = await j.make(), a = await self.put(m.image, j.name), b = m.talk ? await self.put(m.talk, j.name + '-talk') : null;
            fresh.push({ at: at, name: j.name, image: a.url, talk: b ? b.url : '' });
          } catch (e) { bad.push(j.name + ': ' + (e.message || e)); }
          self.say('Adding pictures… ' + (++done) + ' of ' + jobs.length);
        }
      }
      try { await Promise.all(jobs.length > 3 && !jobs.some(function (j) { return j.alone; }) ? [one(), one(), one(), one()] : [one()]); } finally { this._adding = false; }
      fresh.sort(function (a, b) { return a.at - b.at; });
      // the machine still shows only the drawn set and there are enough of your own: they take its place
      var on = this.on(), swap = fresh.length >= this.pics.limits.on_min && on.every(function (s) { return s.image.indexOf(DRAWN) === 0; });
      if (swap) on.forEach(function (s) { s.on = false; });
      var limit = swap && !jobs[0].picked ? 10 : this.pics.limits.on_max, put = 0, left = 0;
      function known(f) { return self.pics.symbols.find(function (s) { return s.name.toLowerCase() === f.name.toLowerCase() && s.image.indexOf(DRAWN) !== 0; }); }
      var many = !swap && fresh.filter(function (f) { return !known(f); }).length > limit - on.length;       // more than fit: the streamer picks
      fresh.forEach(function (f) {
        var have = known(f);
        if (have) { have.image = f.image; have.talk = f.talk; old++; return; }          // the same name again: its new pictures
        if (room-- <= 0) { left++; return; }
        var s = { id: '', name: f.name, on: false, image: f.image, talk: f.talk, odds: 50, pays: 5, zoom: 1, dx: 0, dy: 0, lines: [], sounds: [], clip: '', avatar: '' };
        if (!many && put < limit && self.place(s)) put++; else self.pics.symbols.push(s);
      });
      this.renderPics();
      if (fresh.length) await this.savePics(true);
      var msg = [];
      if (fresh.length - old - left > 0) msg.push('Added ' + plural(fresh.length - old - left, 'picture') + (swap ? ', the drawn set made room' : '') + (put < fresh.length - old - left ? (put ? ': ' + put + ' on the reels, the rest is' : ': they are') + ' below - click one to put it on' : '') + '.');
      if (old) msg.push('Updated ' + plural(old, 'picture') + ' you already had.');
      if (left) msg.push(left + ' did not fit (at most ' + this.pics.limits.max + ').');
      if (bad.length) msg.push('Not added - ' + bad.slice(0, 3).join('; ') + (bad.length > 3 ? ' and ' + (bad.length - 3) + ' more' : ''));
      this.say(msg.join(' '), !fresh.length);
    },
    addFiles: function (files) {
      var pics = files.filter(isPicture);
      if (!pics.length) { if (files.length) this.say('No pictures in there.', true); return; }
      return this.addAll(groupFiles(pics).map(function (g) {
        return { name: g.name, make: async function () { return small(await loadImg(g.image), g.talk ? await loadImg(g.talk) : null); } };
      }));
    },

    // ---- the look ----
    setLook: async function (patch, what) {
      var r = await this.req('POST', '/games/api/config', { slots: patch });
      if (!r.ok) { toast(r.d.error || 'that did not work'); return; }
      this.cfg = Object.assign({}, this.cfg, patch);
      if (this.applyMirror) this.applyMirror();
      this.renderLook();
      toast(what + ': saved');
    },
    renderLook: function () {
      var self = this, R = renderer(), box = this.$('themes'), cfg = this.cfg || {}, on = this.pics ? this.on() : [];
      if (!R || !R.thumb || !box) return;
      box.querySelectorAll('.sl-theme').forEach(function (b) { b.classList.toggle('on', b.dataset.t === cfg.theme); });
      this.$('own').style.display = cfg.color_body || cfg.color_trim || cfg.color_light ? '' : 'none';
      // your own rarest three, in every theme
      var show = on.slice(-3), key = JSON.stringify([cfg.title, show.map(function (s) { return [s.image, s.zoom, s.dx, s.dy]; })]);
      if (!this.pics || key === this._lookKey) return;
      this._lookKey = key;
      Promise.all(show.map(function (s) { return s.image ? shared(s.image).then(function (im) { return [im, s]; }, function () { return null; }) : null; })).then(function (f) {
        if (self._lookKey !== key) return;
        box.querySelectorAll('.sl-theme').forEach(function (b) { b.replaceChild(R.thumb({ theme: b.dataset.t, title: cfg.title }, 260, f.filter(Boolean)), b.firstChild); });
      });
    },

    // ---- pictures of the avatars ----
    // PNGtubers (the ones in the Avatars tab, and those of a folder on this computer) and the other models, which are photographed
    openAvatars: async function () {
      var self = this, r = await this.req('GET', this.api + '/avatars'), models = (r.ok && r.d.models) || [], n = 0;
      var items = models.map(function (x) { return { key: x.id, name: x.name, png: x.type === 'png', model: x }; });
      var m = modal('Pictures of my avatars', '<div class="sl-pick">' +
        '<div class="sl-sec"><b>PNGtubers</b><span class="note">their own pictures, mouth closed and open</span><button class="all" style="display:none">Pick all</button><button class="from" title="A folder with one folder per PNGtuber. Only the ones you pick are added, made small.">＋ From a folder…</button></div><div class="sl-grid png"></div>' +
        '<div class="sl-sec"><b>Live2D and other models</b><span class="note">photographed when you add them; nothing moves on stream</span></div><div class="sl-grid rest"></div></div>',
        '<div class="left"><span class="note"></span></div><div class="right"><button class="cancel">Cancel</button><button class="save" disabled>Add</button></div>', 'sl-modal');
      var go = m.q('.save'), all = m.q('.all'), limits = this.pics.limits;
      function picked() { return items.filter(function (x) { return x.want; }); }
      function count() {
        n = picked().length;
        var pngs = items.filter(function (x) { return x.png; });
        go.disabled = !n; go.textContent = n ? 'Add ' + n : 'Add';
        m.q('.left .note').textContent = n > limits.on_max ? limits.on_max + ' fit on the reels; the rest waits below the list.' : '';
        all.style.display = pngs.length > 1 ? '' : 'none'; all.textContent = pngs.every(function (x) { return x.want; }) ? 'Pick none' : 'Pick all';
      }
      function mark(x, on) { x.want = on; x.tile.classList.toggle('on', on); }
      function draw() {
        [['.png', true, 'None in the Avatars tab yet. Yours are in a folder? Press ＋ From a folder.'], ['.rest', false, 'No other models in the Avatars tab.']].forEach(function (g) {
          var grid = m.q(g[0]), mine = items.filter(function (x) { return x.png === g[1]; });
          grid.innerHTML = mine.length ? '' : '<div class="sl-empty">' + esc(g[2]) + '</div>';
          mine.forEach(function (x) {
            if (!x.tile) {
              x.tile = el('<div class="sl-tile" title="' + esc(x.name) + '"><span>' + esc(x.name) + '</span></div>');
              x.tile.onclick = function () { mark(x, !x.want); count(); };
            }
            grid.appendChild(x.tile);
            if (!x.face) { x.face = face({ name: x.name, image: x.model ? x.model.image : '', file: null }, 100, 85); x.tile.insertBefore(x.face, x.tile.firstChild); if (x.group) paint(x.face, { name: x.name, file: x.group.image }); }
          });
        });
        count();
      }
      function addFolder(groups) {
        groups.forEach(function (g) { items.push({ key: 'f' + items.length, name: g.name, png: true, group: g }); });
      }
      if (this._folder) addFolder(this._folder);                          // (chosen before, in this window)
      m.q('.from').onclick = async function () {
        var g = groupFiles((await pickFiles('', true)).filter(isPicture));
        if (!g.length) return;
        if (g.some(function (x) { return x.talk; })) g = g.filter(function (x) { return x.talk; });             // (loose pictures between the PNGtubers are not one)
        g.sort(function (a, b) { return a.name.localeCompare(b.name); });
        items = items.filter(function (x) { return !x.group; });
        self._folder = g; addFolder(g); draw();
      };
      all.onclick = function () { var p = items.filter(function (x) { return x.png; }), on = !p.every(function (x) { return x.want; }); p.forEach(function (x) { mark(x, on); }); count(); };
      draw();
      m.q('.cancel').onclick = m.close;
      go.onclick = async function () {
        var list = picked(), studio = null, why = '';
        function photo(x) { return x.model && (x.model.type !== 'png' || !x.model.image); }
        m.close();
        if (list.some(photo)) {
          self.say('Setting up the camera…');
          studio = new Studio();
          try { await studio.open(); } catch (e) { why = e.message; studio.close(); studio = null; }
        }
        try {
          await self.addAll(list.map(function (x) {
            return { name: nice(x.name), alone: photo(x), picked: true, make: async function () {
              var a = x.group || x.model;
              if (!photo(x)) return small(await loadImg(a.image), a.talk ? await loadImg(a.talk) : null);
              try {
                if (!studio) throw new Error(why);
                var p = await studio.shoot(a.id);
                return await small(p.shut, p.open, 1.3);
              } catch (e) {
                if (a.image) return small(await loadImg(a.image), null);         // (its icon is better than nothing)
                throw e;
              }
            } };
          }));
        } finally { if (studio) studio.close(); }
      };
    },

    // ---- one picture ----
    openPic: function (sid) {
      var self = this, s = this.pics.symbols.find(function (x) { return x.id === sid; });
      if (!s) return;
      function cur() { return self.pics.symbols.find(function (x) { return x.id === sid; }) || s; }       // (every save brings new objects)
      function set(o, now) { Object.assign(cur(), o); return self.savePics(now); }
      var own = !this.pics.auto_odds;
      var m = modal(s.name, '<div class="sl-ed"><div><canvas width="704" height="600"></canvas>' +
        '<div class="editor-row"><label>Zoom</label><input type="range" class="z" min="-1.1" max="1.5" step="0.01"><button class="pick fr" title="Whole and centred again">Reset</button></div>' +
        '<div class="note" style="margin-top:6px">Drag the picture to move it.</div>' +
        '<div class="sl-btns"><button class="pi">Change picture…</button><button class="ta"></button><button class="tx">Remove mouth-open picture</button></div></div>' +
        '<div><label class="f">Name <input class="nm"></label>' +
        '<div class="grid" style="grid-template-columns:1fr 1fr;gap:10px"><label class="f">Wins one roll in <input type="number" class="od" min="1.5" step="any"' + (own ? '' : ' disabled') + '></label>' +
        '<label class="f">Pays × the bet, per line <input type="number" class="pa" min="1" step="any"' + (own ? '' : ' disabled') + '></label></div>' +
        (own ? '' : '<div class="note" style="margin:-4px 0 10px">Set by its place in the list. Untick “Work out odds and payouts for me” to type your own.</div>') +
        '<label class="f" title="One of these is shown in a bubble">What it says when it wins (one per line) <textarea class="li" placeholder="{user} just won {win}!"></textarea></label>' +
        '<div class="note" style="margin:-6px 0 10px">{user} the biggest bettor · {win} what they get · {name} this picture</div>' +
        '<label class="f" style="margin-bottom:2px">Voice clips (one is played)</label><div class="so"></div><div class="sl-btns" style="margin:4px 0 12px"><button class="sa">＋ Add sounds</button></div>' +
        '<div class="grid" style="grid-template-columns:1fr 1fr;gap:10px"><label class="f">Soundboard clip <input class="cl" list="clip-list" placeholder="none"></label>' +
        '<label class="f" title="With the Avatars module: this avatar says the voice clip, mouth and all">Voice comes from <select class="av"><option value="">the slot machine</option></select></label></div></div></div>',
        '<div class="left"><button class="reset">Delete</button><button class="test">▶ Test roll: this one wins</button></div><div class="right"><button class="save">Done</button></div>', 'sl-modal');
      var q = m.q, cv = q('canvas'), z = q('.z'), mouth = false, player = null;
      function draw() { paint(cv, cur(), mouth); }
      function fill() {
        var c = cur();
        z.value = Math.log(c.zoom); q('.ta').textContent = c.talk ? 'Change mouth-open picture…' : '＋ Mouth-open picture…'; q('.tx').style.display = c.talk ? '' : 'none';
        q('.so').innerHTML = ''; c.sounds.forEach(function (x, i) {
          var d = el('<div class="sl-snd"><button>▶</button><span>' + esc(x.name || x.url.split('/').pop()) + (x.seconds ? ' · ' + x.seconds.toFixed(1) + ' s' : '') + '</span><button title="Remove">✕</button></div>');
          d.children[0].onclick = function () { if (player) player.pause(); player = new Audio(x.url); player.play().catch(function () { toast('That sound does not play here'); }); };
          d.children[2].onclick = function () { cur().sounds.splice(i, 1); self.savePics(true); fill(); };
          q('.so').appendChild(d);
        });
        draw();
      }
      q('.nm').value = s.name; q('.od').value = s.odds; q('.pa').value = s.pays; q('.li').value = s.lines.join('\n'); q('.cl').value = s.clip;
      fill();
      if (s.talk) m.timer = setInterval(function () { if (cur().talk) { mouth = !mouth; draw(); } else if (mouth) { mouth = false; draw(); } }, 420);      // it talks to you
      q('.nm').oninput = function () { var v = nice(this.value); if (this.value.trim()) { set({ name: v }); m.q('.title').textContent = v; } };
      q('.od').oninput = function () { var v = num(this.value, 0); if (v >= 1.5) set({ odds: v }); };
      q('.pa').oninput = function () { var v = num(this.value, 0); if (v >= 1) set({ pays: v }); };
      q('.li').oninput = function () { set({ lines: this.value.split('\n').map(function (t) { return t.trim(); }).filter(Boolean).slice(0, 12) }); };
      q('.cl').oninput = function () { set({ clip: this.value.trim() }); };
      z.oninput = function () { set({ zoom: Math.round(Math.exp(+z.value) * 1000) / 1000 }); draw(); };
      q('.fr').onclick = function () { set({ zoom: 1, dx: 0, dy: 0 }); fill(); };
      var from = null;
      cv.onpointerdown = function (e) { var c = cur(); from = [e.clientX, e.clientY, c.dx, c.dy]; cv.setPointerCapture(e.pointerId); };
      cv.onpointermove = function (e) {
        if (!from) return;
        var r = cv.getBoundingClientRect();
        set({ dx: clamp(from[2] + (e.clientX - from[0]) / r.width, -1.5, 1.5), dy: clamp(from[3] + (e.clientY - from[1]) / r.height, -1.5, 1.5) }); draw();
      };
      cv.onpointerup = cv.onpointercancel = function () { from = null; };
      cv.addEventListener('wheel', function (e) { e.preventDefault(); z.value = clamp(+z.value - e.deltaY * 0.0012, -1.1, 1.5); z.oninput(); }, { passive: false });
      async function swap(talk) {
        var f = (await pickFiles('image/*')).filter(isPicture), g;
        if (!f.length) return;
        try {
          g = f.length > 1 ? groupFiles(f)[0] : { image: f[0], talk: null };
          if (talk) {                                      // cut like the picture that is there cannot be told: this one is cut on its own
            var t = await small(await loadImg(g.talk || g.image), null); await set({ talk: (await self.put(t.image, cur().name + '-talk')).url }, true);
          } else {
            var a = await small(await loadImg(g.image), g.talk ? await loadImg(g.talk) : null), o = { image: (await self.put(a.image, cur().name)).url };
            if (a.talk) o.talk = (await self.put(a.talk, cur().name + '-talk')).url;
            await set(o, true);
          }
          fill();
        } catch (e) { toast(e.message || String(e), 4000); }
      }
      q('.pi').onclick = function () { swap(false); }; q('.ta').onclick = function () { swap(true); };
      q('.tx').onclick = function () { set({ talk: '' }, true); mouth = false; fill(); };
      q('.sa').onclick = async function () {
        var f = await pickFiles('audio/*,.mp3,.wav,.ogg,.opus,.m4a,.aac,.flac,.webm');
        for (var i = 0; i < f.length; i++) {
          if (cur().sounds.length >= 12) { toast('At most 12 clips for one picture'); break; }
          try { var d = await self.put(f[i]); if (d.kind !== 'sound') throw new Error('not a sound'); cur().sounds.push({ url: d.url, seconds: d.seconds, name: f[i].name.replace(/\.[^.]+$/, '') }); }
          catch (e) { toast(f[i].name + ': ' + (e.message || e), 4000); }
        }
        if (f.length) { await self.savePics(true); fill(); }
      };
      q('.test').onclick = async function () { await self.testPic(cur()); };
      q('.reset').onclick = async function () {
        if (!confirm('Delete ' + cur().name + ' from the machine?')) return;
        self.pics.symbols = self.pics.symbols.filter(function (x) { return x.id !== sid; });
        m.close(); self.renderPics(); self.savePics(true);
      };
      q('.save').onclick = m.close;
      m.onclose = function () { if (player) player.pause(); if (self._pdirty) self.savePics(true); };
      // who can say it
      this.req('GET', this.api + '/avatars').then(function (r) {
        var names = [], sel = q('.av');
        ((r.ok && r.d.models) || []).forEach(function (x) { x.avatars.forEach(function (a) { if (names.indexOf(a.name) < 0) names.push(a.name); }); });
        if (s.avatar && names.indexOf(s.avatar) < 0) names.push(s.avatar);
        names.forEach(function (n) { sel.appendChild(el('<option value="' + esc(n) + '">avatar ' + esc(n) + '</option>')); });
        sel.value = s.avatar; sel.onchange = function () { set({ avatar: sel.value }, true); };
      });
    }
  };

  function modal(title, body, actions, cls) {
    var ov = el('<div class="modal-overlay"><div class="modal ' + (cls || '') + '"><div class="modal-header"><span class="title">' + esc(title) + '</span><button class="close" title="Close">×</button></div>' + body +
      '<div class="modal-actions">' + actions + '</div></div></div>'), down = false, m;
    function key(e) { if (e.key === 'Escape') { e.preventDefault(); m.close(); } }
    m = { q: function (s) { return ov.querySelector(s); }, close: function () { if (!ov.parentNode) return; clearInterval(m.timer); document.removeEventListener('keydown', key); ov.remove(); if (m.onclose) m.onclose(); } };
    ov.addEventListener('pointerdown', function (e) { down = e.target === ov; });
    ov.addEventListener('click', function (e) { if (e.target === ov && down) m.close(); });
    document.addEventListener('keydown', key);
    m.q('.close').onclick = m.close;
    document.body.appendChild(ov);
    return m;
  }

  // ======================================================================
  // the editor's sample roll and demo
  // ======================================================================
  var SAMPLE = [['alice', 200], ['carol', 120], ['dave', 80], ['frank', 40], ['bob', 25], ['erin', 25]];
  function reels(c) { return (Array.isArray(c.symbols) ? c.symbols : []).filter(function (s) { return s.on !== false; }); }
  // nine pictures; `win` fills the middle row, no other line is complete
  function gridOf(ids, win) {
    var L = renderer().LINES, g, ok;
    do {
      g = [0, 1, 2].map(function (r) { return [0, 1, 2].map(function () { return win && r === 1 ? win : ids[Math.floor(Math.random() * ids.length)]; }); });
      ok = L.every(function (l, i) { return (win && i === 0) || !(g[l[0][0]][l[0][1]] === g[l[1][0]][l[1][1]] && g[l[1][0]][l[1][1]] === g[l[2][0]][l[2][1]]); });
    } while (!ok);
    return g;
  }
  function slSample(c, gid, ms) {
    var S = reels(c), cur = String(c.currency || 'coins'), ps = SAMPLE.map(function (p) { return { user: p[0], bet: p[1], max_win: 0 }; });
    var recent = [0, -1, 3, -1, -1, 1, 0].map(function (k, i) { var s = k < 0 ? null : S[Math.min(k, S.length - 1)] || null; return { id: 'r' + i, win: s, mult: s ? s.pays : 0 }; });
    var idle = { symbols: S, rtp_pct: INFO.rtp_pct, house_edge_pct: INFO.house_edge_pct, hit_pct: INFO.hit_pct, recent: recent, before: null, currency: cur, problem: null };
    return roundState({
      id: gid, test: false, phase: 'betting', ends_in_ms: ms, phase_ms: ms, elapsed_ms: 0, puller: 'alice', symbols: S, rtp_pct: INFO.rtp_pct, house_edge_pct: INFO.house_edge_pct, hit_pct: INFO.hit_pct,
      roll: null, players: ps, on_the_line: sum(ps, 'bet'), next: null, last: null, outcome: null, summary: null, recent: recent, before: null,
      currency: cur, min_bet: c.min_bet, max_bet: c.max_bet, commands_text: c.commands_text || ''
    }, idle);
  }
  // [{ms, state}]: the last seconds of the bet window -> the reels -> somebody wins
  function slPreview(c, gid) {
    var s0 = slSample(c, gid, 3000), g0 = s0.game, S = g0.symbols, ids = S.map(function (s) { return s.id; }), ms = Math.round(clamp(num(c.spin_seconds, 6.5), 4, 15) * 1000);
    if (ids.length < 3) return [];
    var w = S.filter(function (s) { return s.talk || (s.lines || []).length; }), win = (w.length ? w : S)[Math.floor(Math.random() * (w.length || S.length))];
    var line = (win.lines || [])[0] || win.name + ' pays!';
    var res = g0.players.map(function (p) { var paid = Math.floor(p.bet * win.pays); return { user: p.user, bet: p.bet, paid: paid, net: paid - p.bet }; });
    var last = { win: win.id, name: win.name, lines: [0], mult: win.pays, big: win.pays >= num(c.big_win, 15), results: res, total_bet: sum(res, 'bet'), total_paid: sum(res, 'paid') };
    var roll = { grid: gridOf(ids, win.id), win: win.id, lines: [0], pays: win.pays, mult: win.pays, seed: Math.floor(Math.random() * 1e9), ms: ms,
      say: { symbol: win.id, name: win.name, text: line.replace('{user}', '@alice').replace('{win}', fmt(200 * win.pays)).replace('{name}', win.name), url: '', seconds: 0, by: 'overlay', avatar: '', needs_voice: true, at_ms: 0 } };
    function step(phase, t, extra) {
      var g = Object.assign({}, g0, { phase: phase, ends_in_ms: t, phase_ms: t, elapsed_ms: 0 }, extra);
      return { ms: t, state: roundState(g, s0.idle) };
    }
    return [step('betting', 3000), step('spinning', ms, { roll: roll }), step('over', 6000, { roll: roll, players: [], last: last, outcome: 'win' })];
  }

  // ======================================================================
  // the game
  // ======================================================================
  RC.register({
    key: 'slots', title: 'Slot Machine', css: CSS,
    phases: { idle: 'idle', betting: 'bets open', spinning: 'reels turning', over: 'result' },
    themes: [['infernal', 'Infernal — black iron, gold and embers'], ['vegas', 'Vegas — red and chrome'], ['neon', 'Neon — violet tubes'], ['cyberpunk', 'Cyberpunk — black, yellow and a glitching sign'], ['royal', 'Royal — midnight blue and gold'], ['frost', 'Frost — ice and silver']],
    // the only keys a /preview's `overrides` may carry - and what the Edit-Mode editor edits (= slots.py APPEARANCE)
    appearance: ['x', 'y', 'scale', 'theme', 'color_body', 'color_trim', 'color_light', 'title', 'show_rules', 'show_players', 'players_max',
      'show_pays', 'show_history', 'show_say', 'sfx', 'sfx_volume'],
    look: { x: 50, y: 50, scale: 0.85, theme: 'infernal', color_body: '', color_trim: '', color_light: '', title: 'Hell Slots', show_rules: true, show_players: true,
      players_max: 8, show_pays: true, show_history: true, show_say: true, sfx: true, sfx_volume: 0.6 },
    colors: [['color_body', 'machine', 'The painted metal', function (t) { return t.body[1]; }], ['color_trim', 'trim', 'The bright metal round it', function (t) { return t.trim[1]; }],
      ['color_light', 'lights', 'Bulbs, display and headings', function (t) { return t.light; }]],
    base: [1300, 980],
    fieldMax: { pu: 40 },
    // [key, label, kind, extra, title]
    settings: [
      ['bet_seconds', 'From the first bet to the roll (s)', 'num', [0, 300], 'Everybody who bets in this time rides the same roll. 0 = the lever goes down with the first bet'],
      ['spin_seconds', 'The reels turn (s)', 'num', [4, 15]],
      ['result_seconds', 'A win stays up (s)', 'num', [3, 40], 'Longer while the winner\'s voice plays'],
      ['lose_seconds', 'No win stays up (s)', 'num', [2, 40]],
      ['min_bet', 'Min bet', 'int', [1, 1e9]],
      ['max_bet', 'Max bet per roll (0 = no max)', 'int', [0, 1e12], 'The most one player may have down on a roll, all their bets added together'],
      ['big_win', 'BIG WIN from × the bet', 'num', [1, 100000], 'From this payout on the machine goes wild'],
      ['currency', 'Currency', 'text', 24],
      ['commands_text', 'Commands line on the overlay', 'text', 120, 'Your bot\'s commands, e.g. !slots 100'],
      ['title', 'Name on the machine', 'text', 32],
      ['sfx_volume', 'Machine sounds volume', 'num', [0, 1]],
      ['voice_volume', 'Winner\'s voice volume', 'num', [0, 1]],
      ['sfx', 'Machine sounds', 'bool'],
      ['hide_when_idle', 'Hide between rolls', 'bool'],
      ['spin_clip', 'Soundboard clip: the lever', 'clip'],
      ['win_clip', 'Soundboard clip: a win', 'clip'],
      ['big_clip', 'Soundboard clip: a BIG WIN', 'clip'],
      ['lose_clip', 'Soundboard clip: no win', 'clip']
    ],
    reasons: { payout: 'payout' },
    textRows: { title: ['Title', 'The name on the machine\'s sign'] },
    hint: 'Live mirror of the overlay. Chat bets, the lever goes down once for everybody who is in, and <b>three alike in a row or diagonal</b> pay each bet × the picture\'s payout, for every line. Bets made while the reels turn are for the next roll. The odds are the ones in the list below: nothing else decides a roll, and nothing here can.',
    scene: 'machine', ledgerNote: '', doc: 'slots', demoWord: 'roll',

    // ---- markup ----
    controls: function (id) {
      return '<div class="row"><button class="act" id="' + id('start') + '" title="A bet does this by itself">Open the bets</button>' +
        '<button class="sec" id="' + id('test') + '" title="Made-up players, nothing in the ledger">Test roll</button>' +
        '<label class="f" style="flex-direction:row;align-items:center;text-transform:none">that <select id="' + id('tkind') + '"><option value="">rolls the real odds</option><option value="win">wins</option><option value="big">wins the jackpot</option><option value="none">wins nothing</option></select></label></div>';
    },
    play: function (id) {
      return '<div class="grid" style="grid-template-columns:1fr 1fr;gap:9px">' +
        '<label class="f">User <input id="' + id('pu') + '" placeholder="viewer" autocomplete="off"></label>' +
        '<label class="f">Amount <input type="number" id="' + id('pa') + '" min="1" step="1" placeholder="coins"></label></div>' +
        '<div class="row"><button class="act" id="' + id('bet') + '">Bet</button>' +
        '<button class="sec" id="' + id('back') + '" title="Before the reels turn">Take back</button>' +
        '<button class="sec" id="' + id('cash') + '" style="display:none" tabindex="-1" aria-hidden="true">Cash out</button></div>';     // (the shared tab wires one)
    },
    apiRows: function (a) {
      return [
        ['POST ' + a + '/bet', '{user, amount} — ledger debit. The first bet starts the machine; betting again adds; while the reels turn it is for the next roll'],
        ['POST ' + a + '/remove', '{user} — take the bet back before its roll (refund)'],
        ['POST ' + a + '/pull', 'roll now instead of waiting (ends the current phase; alias /next)'],
        ['POST ' + a + '/start', '{seconds} — open the bets without a bet'],
        ['POST ' + a + '/voice', 'the winner\'s voice, from your text-to-speech: multipart audio, raw audio, {url} or {audio_b64}, + {text}. From the start of the spin the STATE says who wins and what the bubble says (game.roll.say): send it while the reels turn'],
        ['GET ' + a + '/table', 'the STATE: phase, pictures and odds, players, the roll, who won what'],
        ['GET ' + a + '/user/{name}', 'one player + their session totals'],
        ['GET ' + a + '/ledger?since=0', 'this game\'s ledger events (tail it by seq and pay them)'],
        ['GET|POST ' + a + '/symbols', 'the pictures; POST /symbols/{id} changes some fields of one, e.g. {"on": false}'],
        ['POST ' + a + '/test', '{symbol, lines} — a roll for show, no coins; symbol picks who wins'],
        ['POST ' + a + '/stop', 'reels already turning count, open bets are refunded'],
        ['GET ' + a + '/history · /bets · /validate', 'the last rolls + stats · every payout, exact odds and the rules · dry-run a bet']
      ];
    },
    examples: function (h) {
      return ['curl "' + h + '/bet?user=alice&amount=100"', 'curl -X POST ' + h + '/pull', 'curl -X POST ' + h + '/voice -F audio=@elmo.mp3 -F text="Elmo loves you"',
        'curl "' + h + '/bets"', 'curl "' + h + '/ledger?since=0"'].join('\n');
    },
    extra: picturesCard,

    // ---- wiring ----
    startBody: function () { },
    wire: function (self, $$, who, pout) {
      paint.theme = function () { return self.cfg.theme; };
      // the look, where it can be found: the themes as pictures, and the placement editor without turning Edit Mode on first
      var look = el('<div class="sl-look"><div class="sl-lh"><b>Look</b><span class="note">A theme changes the machine at once, on stream too.</span>' +
        '<button class="sec" id="' + self.id('own') + '" style="display:none" title="You picked colors of your own: they are painted over every theme">Use the themes\' own colors</button></div><div class="sl-themes" id="' + self.id('themes') + '"></div></div>');
      $$('card').appendChild(look);
      var ed = $$('edit'); ed.classList.remove('edit-only'); ed.textContent = '✎ Position, size & colors'; look.querySelector('.sl-lh').appendChild(ed);
      self.def.themes.forEach(function (t) {
        var b = el('<button class="sl-theme" data-t="' + t[0] + '" title="' + esc(t[1]) + '"><canvas width="10" height="12"></canvas>' + esc(t[1].split(' — ')[0]) + '</button>');
        b.onclick = function () { self.setLook({ theme: t[0] }, t[1].split(' — ')[0]); };
        $$('themes').appendChild(b);
      });
      $$('own').onclick = function () { self.setLook({ color_body: '', color_trim: '', color_light: '' }, 'The themes\' own colors'); };
      $$('back').onclick = function () {
        self.act('/remove', { user: who() }, function (d) { var c = (d.credits || [])[0]; return c ? 'Took back ' + fmt(c.amount) : 'ok'; }, pout);
      };
      $$('start').onclick = function () { self.act('/start', {}, 'Bets are open'); };
      $$('test').onclick = function () {
        var k = $$('tkind').value, on = self.pics ? self.on() : [], s = k === 'win' ? on[Math.floor(Math.random() * on.length)] : k === 'big' ? on[on.length - 1] : null;
        self.act('/test', { symbol: s ? s.id : k === 'none' ? 'none' : '' }, 'Test roll — no coins move');
      };
      $$('padd').onclick = async function () { self.addFiles(await pickFiles('image/*')); };
      $$('pfold').onclick = async function () { self.addFiles(await pickFiles('', true)); };
      $$('pava').onclick = function () { self.openAvatars(); };
      $$('preset').onclick = async function () {
        if (!confirm('Back to the drawn pictures the machine came with? Your own pictures, their lines and voices are deleted.')) return;
        var r = await self.req('POST', self.api + '/symbols/reset');
        if (r.ok) { self.say(''); self.takePics(r.d); } else toast(r.d.error || 'that did not work');
      };
      $$('auto').onchange = function () { self.pics.auto_odds = this.checked; self.savePics(true); };
      $$('ahit').oninput = function () { self.pics.auto_hit = +this.value; $$('ahitv').textContent = this.value + '%'; self.savePics(); };
      $$('aret').oninput = function () { self.pics.auto_return = +this.value; $$('aretv').textContent = this.value + '%'; self.savePics(); };
      var card = $$('pcard'), over = 0;
      card.addEventListener('dragenter', function (e) { if (!e.dataTransfer || [].indexOf.call(e.dataTransfer.types, 'Files') < 0) return; e.preventDefault(); over++; card.classList.add('drop'); });
      card.addEventListener('dragleave', function () { if (over && !--over) card.classList.remove('drop'); });
      card.addEventListener('dragover', function (e) { if (over) e.preventDefault(); });
      card.addEventListener('drop', async function (e) { if (!over) return; e.preventDefault(); over = 0; card.classList.remove('drop'); self.addFiles(await filesOf(e.dataTransfer)); });
    },
    onConfig: function (tab) {                             // changed elsewhere (a bot, another window): read them again
      if (!tab.lbooted) return;
      tab.renderLook();
      clearTimeout(tab._pcT);
      tab._pcT = setTimeout(function () { if (!tab._pdirty && !tab._pbusy && !tab._adding) tab.loadPics(); }, 400);
    },
    onFirstTab: function (tab) {
      tab.loadPics();
      tab.req('GET', tab.api + '/avatars').then(function (r) { if (r.ok && r.d.available) tab.$('pava').style.display = ''; });
    },
    methods: METHODS,

    // ---- readouts ----
    sub: function (tab, g) {
      return (g.test ? 'TEST ROLL · ' : '') + (g.phase === 'over' && g.summary ? g.summary.text : g.puller ? g.puller + ' has the lever' : 'waiting for a bet');
    },
    facts: function (tab, g, cur) {
      var f = [['On this roll', fmt(g.on_the_line) + ' ' + esc(cur)], ['Return', g.rtp_pct + '% <span class="note">(house ' + g.house_edge_pct + '%)</span>'], ['Winning rolls', Math.round(g.hit_pct) + '%']];
      if (g.next) f.push(['Next roll', plural(g.next.players.length, 'player') + ', ' + fmt(g.next.total)]);
      return f;
    },
    idleFacts: function (idle) {
      return [['Pictures', (idle.symbols || []).length + (idle.problem ? ' <span class="note">(' + esc(idle.problem) + ')</span>' : '')], ['Return', idle.rtp_pct + '%'], ['Winning rolls', Math.round(idle.hit_pct) + '%']];
    },
    playerRows: function (ps) {
      return '<tr><th>User</th><th class="num">Bet</th><th class="num">Best case</th></tr>' +
        ps.map(function (p) { return '<tr><td>' + esc(p.user) + '</td><td class="num">' + fmt(p.bet) + '</td><td class="num">' + fmt(p.max_win) + '</td></tr>'; }).join('');
    },
    historyBits: function (s) {
      return [['Rolls', s.rolls], ['Wins', s.wins], ['Total bet', fmt(s.total_bet)], ['Paid', fmt(s.total_paid)], ['House net', signed(s.house_net)]];
    },

    // ---- the editor ----
    rulesExtra: function (P) {
      return '<label class="tog"><input type="checkbox" id="' + P + 'show_pays"> pay table</label>' +
        '<label class="tog"><input type="checkbox" id="' + P + 'show_history"> last rolls</label>' +
        '<label class="tog"><input type="checkbox" id="' + P + 'show_say"> speech bubble</label>';
    },
    extraChecks: ['show_pays', 'show_history', 'show_say'],
    sample: slSample, preview: slPreview, demoTiming: function () { return {}; }
  });
})();
