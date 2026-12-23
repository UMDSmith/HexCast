/* The layout editor: every overlay piece on one big 1920x1080 picture, lined up with a grid, snapping and align buttons.

     HexLayoutEditor.open({show: ['captions', 'twitch'], scene: '', onClose: fn})

   It draws the pieces of every running plugin that ships static/scene_layout.js (an adapter in window.HexLayout[id],
   see docs/obs_link.md, "Joining the scene layout") and saves through that plugin's own API, as a piece is let go.
   Nothing here needs OBS Link; with it there is a row of scene tabs, and the scene's picture can be put behind.
   Inside, everything is in stage pixels (1920x1080); the adapters speak percent. */
(function () {
  'use strict';
  if (window.HexLayoutEditor) return;
  const W = 1920, H = 1080, SX = 19.2, SY = 10.8;
  const KNOWN = ['captions', 'twitch', 'chips', 'ticker', 'pictures', 'net_dive', 'countdown', 'giveaways', 'music', 'clips'];
  const COLORS = ['#ffd23f', '#a970ff', '#3ddc84', '#4ea1ff', '#ff6b6b', '#22d3ee', '#f472b6', '#a3e635', '#fb923c', '#94a3b8'];
  const NAMES = { captions: 'Captions', twitch: 'Twitch' };
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ls = (k, v) => { try { if (v === undefined) return localStorage.getItem('hexcast.layout.' + k); localStorage.setItem('hexcast.layout.' + k, v); } catch (e) { return null; } };
  const json = async u => (await fetch(u, { cache: 'no-store' })).json();

  /* ---- the sums, apart from the page (tests/test_layout_editor.py runs them) ---- */
  // the lines of a box something can line up with, across (axis x) or down (y): its two edges, its middle, and where its words start
  function lines(b, axis) {
    const p = axis === 'x' ? b.x : b.y, s = axis === 'x' ? b.w : b.h, out = [[p, 'edge']];
    if (s) out.push([p + s / 2, 'mid'], [p + s, 'edge']);
    if (s && axis === 'x' && b.text) out.push([p + b.text, 'text'], [p + s - b.text, 'text']);
    return out;
  }
  /* How far to nudge the moving lines so that one of them meets a line of the others: {d, at} or null. Like meets like
     (an edge an edge, a middle a middle, words words); a screen line ('any') takes edges and middles. */
  function snapTo(moving, targets, reach) {
    let best = null;
    for (const [m, mk] of moving) for (const [t, tk] of targets) {
      if (tk === 'any' ? mk === 'text' : tk !== mk) continue;
      const d = t - m, cost = Math.abs(d) + (mk === 'edge' ? 0 : 0.5);        // (a tie: the edge wins)
      if (Math.abs(d) <= reach && (!best || cost < best.cost)) best = { d, at: t, cost };
    }
    return best;
  }
  // the line a piece keeps on the grid: the side it grows from
  const gridLine = (b, axis) => { const a = axis === 'x' ? b.ax : b.ay; return (axis === 'x' ? b.x : b.y) + (a === 1 ? (axis === 'x' ? b.w : b.h) : 0); };
  function align(how, boxes) {        // boxes[0] is the one the others line up with; one box on its own: with the screen
    const one = boxes.length === 1, r = one ? { x: 0, y: 0, w: W, h: H } : boxes[0];
    return boxes.map((b, i) => {
      const n = { ...b };
      if (!one && i === 0) return n;
      if (how === 'left') n.x = r.x; else if (how === 'center') n.x = r.x + (r.w - b.w) / 2; else if (how === 'right') n.x = r.x + r.w - b.w;
      else if (how === 'top') n.y = r.y; else if (how === 'middle') n.y = r.y + (r.h - b.h) / 2; else if (how === 'bottom') n.y = r.y + r.h - b.h;
      else if (how === 'width' && !one && canW(b)) { const e = b.ax === 1 ? b.x + b.w : 0; n.w = clamp(r.w, b.min_w || 40, b.max_w || W); if (b.ax === 1) n.x = e - n.w; else if (b.ax === 0.5) n.x = b.x + (b.w - n.w) / 2; }
      else if (how === 'height' && !one && canH(b)) n.h = r.h;
      return n;
    });
  }
  function spread(axis, boxes) {      // the same gap between all of them; the outer two stay
    const p = axis === 'x' ? 'x' : 'y', s = axis === 'x' ? 'w' : 'h', o = boxes.map((b, i) => [b, i]).sort((a, b) => a[0][p] - b[0][p]);
    const first = o[0][0], last = o[o.length - 1][0], gap = (last[p] + last[s] - first[p] - o.reduce((n, x) => n + x[0][s], 0)) / (o.length - 1);
    const out = boxes.map(b => ({ ...b })); let at = first[p];
    o.forEach(([b, i]) => { out[i][p] = at; at += b[s] + gap; });
    return out;
  }
  const canW = b => b.kind !== 'point' && b.resize !== false && b.resize !== 'y', canH = b => b.kind !== 'point' && b.resize !== false && b.resize !== 'x';

  const CSS = `
  #hle{position:fixed;inset:0;z-index:9000;background:#0a0a0e;color:#e8e8ef;display:flex;flex-direction:column;font:14px/1.4 'Segoe UI',system-ui,sans-serif}
  #hle *{box-sizing:border-box}
  #hle .bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px 12px;background:#131319;border-bottom:1px solid #232330}
  #hle .sep{width:1px;height:24px;background:#2c2c3a}
  #hle button,#hle select,#hle input[type=number]{background:#1c1c25;color:#e8e8ef;border:1px solid #2c2c3a;border-radius:7px;padding:6px 10px;font:600 12px 'Segoe UI',system-ui,sans-serif;width:auto;margin:0}
  #hle button{cursor:pointer}#hle button:hover:not(:disabled){border-color:#ff3b30}#hle button:disabled{opacity:.35;cursor:default}
  #hle button.on{background:#ff3b30;border-color:#ff3b30;color:#fff}
  #hle button.ic{padding:5px 7px;line-height:0}
  #hle label{display:flex;gap:6px;align-items:center;font-size:13px;white-space:nowrap;color:#e8e8ef;text-transform:none;letter-spacing:0;font-weight:400}
  #hle input[type=checkbox]{width:auto;margin:0}
  #hle .mid{flex:1;display:flex;min-height:0}
  #hle .view{flex:1;overflow:auto;position:relative;min-width:0;background:#050507}
  #hle .pad{position:relative;display:grid;place-items:center;min-width:100%;min-height:100%;width:max-content;padding:22px}
  #hle .st{position:relative;background:#14141b;outline:1px solid #35354a;touch-action:none;user-select:none}
  #hle .st.light{background:#c9c9d4}
  #hle .st img.shot{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
  #hle .st iframe{position:absolute;left:0;top:0;width:1920px;height:1080px;border:0;background:transparent;pointer-events:none;transform-origin:0 0;color-scheme:normal}
  #hle canvas{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
  #hle .pc{position:absolute;outline:1.5px solid var(--c);cursor:move}
  #hle .pc.bg{outline-style:dashed;opacity:.75}
  #hle .pc.dim{opacity:.45;outline-style:dotted}
  #hle .pc.sel{outline-width:2.5px;background:color-mix(in srgb,var(--c) 13%,transparent);opacity:1}
  #hle .pc.key{outline-color:#fff;box-shadow:0 0 0 4px var(--c)}
  #hle .pc.pt{width:18px!important;height:18px!important;margin:-9px 0 0 -9px;border-radius:50%;background:var(--c);outline:2px solid #fff}
  #hle .pc .tg{position:absolute;left:-1px;top:-17px;font:700 11px/1.3 'Segoe UI',system-ui,sans-serif;background:var(--c);color:#0a0a0e;padding:1px 5px;white-space:nowrap;pointer-events:none}
  #hle .pc.in .tg{top:0}#hle .pc.bg .tg{top:auto;bottom:-17px}#hle .pc.pt .tg{left:22px;top:0}
  #hle .pc .an{position:absolute;width:10px;height:10px;margin:-5px 0 0 -5px;border-radius:50%;background:var(--c);border:1.5px solid #0a0a0e;pointer-events:none}
  #hle .h{position:absolute;width:12px;height:12px;margin:-6px 0 0 -6px;background:#fff;border:1px solid #111;border-radius:3px;display:none}
  #hle .pc.sel .h{display:block}
  #hle .gd{position:absolute;background:#ff2bd6;pointer-events:none;z-index:9999}
  #hle .sd,#hle .bar{user-select:none}
  #hle .sd{width:290px;overflow:auto;border-left:1px solid #232330;background:#101016;padding:10px 12px}
  #hle .sd h4{margin:12px 0 6px;font:700 11px 'Segoe UI',system-ui,sans-serif;letter-spacing:.12em;text-transform:uppercase;color:#8a8a9c}#hle .sd h4:first-child{margin-top:0}
  #hle .pl{display:flex;gap:7px;align-items:center;margin-top:9px;font-weight:700}#hle .pl i{width:11px;height:11px;border-radius:3px;background:var(--c)}
  #hle .it{padding:4px 8px 4px 24px;border-radius:6px;cursor:pointer;font-size:13px}#hle .it:hover{background:#1b1b26}#hle .it.sel{background:#2a2a3a;color:#fff}#hle .it.out{opacity:.5}
  #hle .xy{display:grid;grid-template-columns:auto 1fr auto 1fr;gap:6px;align-items:center}#hle .xy input{width:100%}
  #hle .fd{display:flex;gap:8px;align-items:center;margin-top:7px;font-size:13px}#hle .fd select{flex:1;min-width:0}
  #hle .mu{color:#8a8a9c;font-size:12px}
  #hle .say{color:#8a8a9c;font-size:12px;margin-left:auto}#hle .say.bad{color:#ffb020}
  #hle .hexobs-tabs{margin:0}`;
  const icon = d => `<svg width="18" height="18" viewBox="0 0 18 18" fill="currentColor">${d}</svg>`;
  const ICONS = {
    left: ['Left edges', '<rect x="1" y="1" width="1.6" height="16"/><rect x="4" y="4" width="12" height="4"/><rect x="4" y="10" width="7" height="4"/>'],
    center: ['Middles, left to right', '<rect x="8.2" y="1" width="1.6" height="16"/><rect x="3" y="4" width="12" height="4"/><rect x="5.5" y="10" width="7" height="4"/>'],
    right: ['Right edges', '<rect x="15.4" y="1" width="1.6" height="16"/><rect x="2" y="4" width="12" height="4"/><rect x="7" y="10" width="7" height="4"/>'],
    top: ['Top edges', '<rect x="1" y="1" width="16" height="1.6"/><rect x="4" y="4" width="4" height="12"/><rect x="10" y="4" width="4" height="7"/>'],
    middle: ['Middles, up and down', '<rect x="1" y="8.2" width="16" height="1.6"/><rect x="4" y="3" width="4" height="12"/><rect x="10" y="5.5" width="4" height="7"/>'],
    bottom: ['Bottom edges', '<rect x="1" y="15.4" width="16" height="1.6"/><rect x="4" y="2" width="4" height="12"/><rect x="10" y="7" width="4" height="7"/>'],
  };

  let S = null;                        // the open editor
  const key = it => it.p.id + '/' + it.id;
  const byKey = k => S.items.find(it => key(it) === k);
  const say = (t, bad) => { if (S) { S.$('.say').textContent = t || ''; S.$('.say').classList.toggle('bad', !!bad); } };
  const toPct = b => { const r = v => Math.round(v * 1000) / 1000; return { x: r(b.x / SX), y: r(b.y / SY), w: r((b.w || 0) / SX), h: r((b.h || 0) / SY) }; };
  const geo = it => ({ x: it.x, y: it.y, w: it.w, h: it.h });
  const same = (a, b) => ['x', 'y', 'w', 'h'].every(k => Math.abs(a[k] - b[k]) < 0.05);

  function script(src) { return new Promise(ok => { const s = document.createElement('script'); s.src = src; s.onload = () => ok(true); s.onerror = () => ok(false); document.head.appendChild(s); }); }
  async function plugins() {
    let run = [];
    try { run = ((await json('/api/plugins/nav')).items || []).filter(i => i.state === 'running'); } catch (e) {}
    let found = [];
    if (run.some(i => i.id === 'obs_link')) { try { found = (await json('/obs-link/api/layouts')).layouts || []; } catch (e) {} }     // (knows add-ons too)
    KNOWN.forEach(id => { const r = run.find(i => i.id === id); if (r && !found.some(f => f.id === id)) found.push({ id, name: r.label || NAMES[id] || id, src: '/plugins/' + id + '/static/scene_layout.js' }); });
    await Promise.all(found.map(f => (window.HexLayout || {})[f.id] ? 1 : script(f.src)));
    const rank = id => { const i = KNOWN.indexOf(id); return i < 0 ? 99 : i; };
    return found.filter(f => (window.HexLayout || {})[f.id]).sort((a, b) => rank(a.id) - rank(b.id))
      .map((f, i) => ({ id: f.id, name: f.name || f.id, ad: window.HexLayout[f.id], color: COLORS[i % COLORS.length], wins: [], frames: [], items: [] }));
  }

  /* ---- loading ---- */
  async function load(p) {
    const scene = S.scene, me = S;
    let d;
    try { d = await p.ad.load(scene); } catch (e) { d = { items: [] }; p.failed = true; }
    if (S !== me || scene !== S.scene || S.drag) return;
    p.items = (d.items || []).filter(it => it.kind === 'box' || it.kind === 'point').map(it => ({ ...it, p, x: it.x * SX, y: it.y * SY, w: (it.w || 0) * SX, h: (it.h || 0) * SY,
      min_w: (it.min_w || 3) * SX, max_w: (it.max_w || 100) * SX, text: (it.text || 0) * SX }));
    S.items = S.plugins.flatMap(q => q.items);
  }
  async function reload(ps, again) {
    const me = S;
    await Promise.all((ps || S.plugins).map(load));
    if (S !== me || S.drag) return;
    draw();
    // a preview that is told its settings (it has no socket of its own) is told when they changed
    (ps || S.plugins).forEach(p => {
      const sig = JSON.stringify(p.items.map(i => [i.id, i.x, i.y, i.w, i.h, i.hidden, (i.fields || []).map(f => f.value)]));
      if (p.sig !== sig && p.ad.sync && p.wins.length) try { p.ad.sync(p.wins, S.scene); } catch (e) {}
      p.sig = sig;
    });
    // a preview hears of the change over its own socket, a moment later: its parts are measured again then
    if (again) setTimeout(() => { if (S === me && !S.drag && !typing()) reload(ps); }, 450);
  }
  const typing = () => { const a = document.activeElement; return !!(a && S && S.el.contains(a) && (a.tagName === 'SELECT' || a.type === 'number')); };

  /* The real overlays behind the boxes, each page in a frame. */
  function frames(p) {
    p.frames.forEach(f => f.remove()); p.frames = []; p.wins = [];
    if (!p.ad.preview || !S.shown.has(p.id)) return;
    const me = S, scene = S.scene, urls = p.ad.preview(scene); let left = urls.length;
    urls.forEach((u, i) => {
      const f = document.createElement('iframe'); f.tabIndex = -1; f.title = p.name; f.src = u;
      f.onload = () => {
        p.wins[i] = f.contentWindow;
        if (--left) return;
        setTimeout(async () => {                 // (the page has its settings by then)
          if (S !== me || scene !== S.scene || !p.frames.includes(f)) return;
          await load(p); if (S !== me) return;
          if (p.ad.ready) p.ad.ready(p.wins, scene);
          reload([p], true);
        }, 350);
      };
      S.st.insertBefore(f, S.$('canvas')); p.frames.push(f);
    });
    size();
  }
  function live(it) {                            // a piece on its way, in the picture, before it is saved
    if (!it.p.ad.draw || !it.p.wins.length || it.p.waiting) return;
    it.p.waiting = true; const p = it.p, me = S;
    requestAnimationFrame(() => {
      p.waiting = false; if (S !== me) return;
      p.items.filter(x => x.moved).forEach(x => { try { p.ad.draw(p.wins, S.scene, x.id, toPct(x)); } catch (e) {} });
    });
  }

  /* ---- drawing ---- */
  const visible = it => S.shown.has(it.p.id) && !S.off.has(key(it));
  function size() {
    const v = S.$('.view'), fit = Math.max(0.1, Math.min((v.clientWidth - 46) / W, (v.clientHeight - 46) / H));
    S.k = S.zoom ? S.zoom : fit;
    S.st.style.width = W * S.k + 'px'; S.st.style.height = H * S.k + 'px';
    S.st.querySelectorAll('iframe').forEach(f => { f.style.transform = 'scale(' + S.k + ')'; });
    grid(); draw();
  }
  function grid() {
    const c = S.$('canvas'), dpr = devicePixelRatio || 1, w = Math.min(8000, Math.round(W * S.k * dpr)), h = Math.round(w * H / W);
    c.width = w; c.height = h;
    const x = c.getContext('2d'), k = w / W, light = S.back === 'light';
    if (S.grid) for (let axis = 0; axis < 2; axis++) for (let v = S.grid, n = 1; v < (axis ? H : W); v += S.grid, n++) {
      if (S.grid * S.k < 5 && n % 5) continue;                // too fine to see at this zoom: every fifth line
      x.fillStyle = light ? 'rgba(0,0,0,' + (n % 5 ? .1 : .25) + ')' : 'rgba(255,255,255,' + (n % 5 ? .07 : .17) + ')';
      if (axis) x.fillRect(0, Math.round(v * k), w, 1); else x.fillRect(Math.round(v * k), 0, 1, h);
    }
    x.fillStyle = light ? 'rgba(200,0,120,.45)' : 'rgba(255,43,214,.35)';
    x.fillRect(Math.round(w / 2), 0, 1, h); x.fillRect(0, Math.round(h / 2), w, 1);
  }
  function put(it) {
    if (!it.el) return;
    Object.assign(it.el.style, { left: it.x * S.k + 'px', top: it.y * S.k + 'px', width: it.w * S.k + 'px', height: it.h * S.k + 'px' });
    it.el.classList.toggle('in', it.y * S.k < 18);                 // (at the very top its name goes inside)
    if (it.angle) it.el.style.transform = 'rotate(' + it.angle + 'deg)';
  }
  const HANDLES = { nw: [0, 0, 'nwse'], n: [.5, 0, 'ns'], ne: [1, 0, 'nesw'], e: [1, .5, 'ew'], se: [1, 1, 'nwse'], s: [.5, 1, 'ns'], sw: [0, 1, 'nesw'], w: [0, .5, 'ew'] };
  function draw() {
    const box = S.$('.pcs'); box.textContent = '';
    S.sel = S.sel.filter(k => { const it = byKey(k); return it && visible(it); });
    // big pieces below small ones, picked ones on top
    S.items.filter(visible).sort((a, b) => (S.sel.includes(key(a)) - S.sel.includes(key(b))) || (b.w * b.h - a.w * a.h)).forEach(it => {
      const el = it.el = document.createElement('div'), i = S.sel.indexOf(key(it));
      el.className = 'pc' + (it.kind === 'point' ? ' pt' : '') + (it.tied ? ' bg' : '') + (it.hidden ? ' dim' : '') + (i >= 0 ? ' sel' : '') + (i === 0 && S.sel.length > 1 ? ' key' : '');
      el.style.setProperty('--c', it.p.color); el.dataset.k = key(it);
      el.innerHTML = '<span class="tg">' + esc(it.label) + (it.hidden ? ' (hidden)' : '') + '</span>'
        + (it.ax != null && it.kind === 'box' ? '<i class="an" style="left:' + it.ax * 100 + '%;top:' + it.ay * 100 + '%"></i>' : '')
        + Object.entries(HANDLES).filter(([n]) => (!/[we]/.test(n) || canW(it)) && (!/[ns]/.test(n) || canH(it)))
          .map(([n, h]) => '<i class="h" data-h="' + n + '" style="left:' + h[0] * 100 + '%;top:' + h[1] * 100 + '%;cursor:' + h[2] + '-resize"></i>').join('');
      put(it); box.appendChild(el);
    });
    side();
  }
  function side() {
    if (typing()) return;
    const sel = S.sel.map(byKey), it = sel[0], n = sel.length;
    S.el.querySelectorAll('[data-al]').forEach(b => { b.disabled = !n || (/width|height/.test(b.dataset.al) && n < 2) || (/spread/.test(b.dataset.al) && n < 3); });
    S.$('[data-a=undo]').disabled = !S.undo.length;
    let h = '';
    if (!n) h = '<h4>Pick a piece</h4><p class="mu">Drag a piece to move it: it catches on the edges and middles of the others. Hold <b>Shift</b> and click to pick more than one, then use the align buttons at the top. Arrow keys move by 1 pixel (Shift: 10). Hold <b>Alt</b> while dragging to turn snapping off. Ctrl+Z takes back.</p>';
    else if (n > 1) h = '<h4>' + n + ' pieces</h4><p class="mu">They line up with <b>' + esc(it.label) + '</b> (the white one, picked first).</p>';
    else {
      const num = (k, t, on) => '<span class="mu">' + t + '</span><input type="number" step="1" data-n="' + k + '" value="' + Math.round(it[k] * 10) / 10 + '"' + (on ? '' : ' disabled') + '>';
      h = '<h4>' + esc(it.p.name + ': ' + it.label) + '</h4><div class="xy">' + num('x', 'Left', 1) + num('y', 'Top', 1) + (it.kind === 'box' ? num('w', 'Width', canW(it)) + num('h', 'Height', canH(it)) : '') + '</div>'
        + (it.fields || []).filter(f => f.options).map((f, i) => '<label class="fd"><span>' + esc(f.label) + '</span><select data-f="' + i + '">' + f.options.map(o => '<option value="' + esc(o[0]) + '"' + (o[0] === f.value ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('') + '</select></label>').join('')
        + (it.canHide && it.p.ad.hide ? '<label class="fd"><input type="checkbox" data-hide' + (it.hidden ? ' checked' : '') + '> Hide' + (S.scene ? ' in this scene' : '') + '</label>' : '')
        + (it.note ? '<p class="mu">' + esc(it.note) + '</p>' : '');
    }
    h += '<h4>Pieces</h4>' + S.plugins.map(p => '<label class="pl" style="--c:' + p.color + '"><input type="checkbox" data-p="' + p.id + '"' + (S.shown.has(p.id) ? ' checked' : '') + '><i></i>' + esc(p.name) + '</label>'
      + (S.shown.has(p.id) ? p.items.map(x => '<div class="it' + (S.sel.includes(key(x)) ? ' sel' : '') + (S.off.has(key(x)) ? ' out' : '') + '" data-i="' + esc(key(x)) + '"><input type="checkbox" title="Show it in this picture" data-v="' + esc(key(x)) + '"' + (S.off.has(key(x)) ? '' : ' checked') + '> ' + esc(x.label) + '</div>').join('') || '<div class="it mu">Nothing to place right now.</div>' : '')).join('');
    S.$('.sd').innerHTML = h;
  }
  function guides(list) {
    const g = S.$('.gds'); g.textContent = '';
    list.forEach(([axis, at]) => { const d = document.createElement('div'); d.className = 'gd';
      d.style.cssText = axis === 'x' ? 'left:' + (at * S.k - .5) + 'px;top:0;width:1px;height:100%' : 'top:' + (at * S.k - .5) + 'px;left:0;height:1px;width:100%'; g.appendChild(d); });
  }

  /* ---- saving. changes: [{it, before, after}] in stage px ---- */
  async function save(changes, undoing) {
    changes = changes.filter(c => !same(c.before, c.after));
    changes.forEach(c => Object.assign(c.it, c.after));
    if (!changes.length) { draw(); return; }
    changes.forEach(c => { const p = c.it.p; if (p.ad.draw && p.wins.length) try { p.ad.draw(p.wins, S.scene, c.it.id, toPct(c.after)); } catch (e) {} });
    if (!undoing) { S.undo.push(changes.map(c => ({ k: key(c.it), before: c.before, after: c.after }))); if (S.undo.length > 60) S.undo.shift(); }
    draw();
    const me = S, scene = S.scene; let bad = '';
    S.saving++;
    // one at a time, in order: two changes of one plugin must not overtake each other
    me.queue = me.queue.then(async () => {
      for (const c of changes) {
        try { const d = await c.it.p.ad.move(scene, c.it.id, toPct(c.after)); if (d && (d.ok === false || d.error)) bad = d.error || d.detail || 'the plugin refused it'; }
        catch (e) { bad = c.it.p.name + ' did not answer'; }
      }
    });
    await me.queue;
    me.saving--;
    if (S !== me) return;
    say(bad ? 'Not saved: ' + bad : undoing ? 'Taken back' : 'Saved: ' + changes.map(c => c.it.label).join(', ') + (scene ? ' in ' + scene : ''), !!bad);
    if (!S.saving) reload([...new Set(changes.map(c => c.it.p))], true);
  }
  // the pieces that go along: a chat's background with its chat
  const tiedTo = its => S.along ? S.items.filter(x => x.tied && !its.includes(x) && its.some(i => i.p === x.p && i.id === x.tied)) : [];
  function commit(its, boxes) {
    const ch = its.map((it, i) => ({ it, before: geo(it), after: geo(boxes[i]) }));
    tiedTo(its).forEach(t => { const c = ch.find(c => c.it.p === t.p && c.it.id === t.tied); ch.push({ it: t, before: geo(t), after: follow(t, geo(t), c.before, c.after) }); });
    return save(ch);
  }
  function follow(t, g, a, b) {
    const n = { ...g, x: g.x + b.x - a.x, y: g.y + b.y - a.y };
    if (canW(t)) n.w = Math.max(60, g.w + b.w - a.w);
    if (canH(t)) n.h = Math.max(40, g.h + b.h - a.h);
    n.x = clamp(n.x, 0, Math.max(0, W - n.w)); n.y = clamp(n.y, 0, Math.max(0, H - n.h));
    return n;
  }
  async function undo() {
    const u = S.undo.pop(); if (!u) return;
    await save(u.map(c => ({ it: byKey(c.k), before: c.after, after: c.before })).filter(c => c.it), true);
  }
  function nudge(dx, dy) {
    const its = S.sel.map(byKey); if (!its.length) return;
    commit(its, its.map(it => ({ ...it, x: it.x + clampMove(it, dx, 'x'), y: it.y + clampMove(it, dy, 'y') })));
  }
  function clampMove(it, d, axis) {
    const p = axis === 'x' ? it.x : it.y, s = axis === 'x' ? it.w : it.h, full = axis === 'x' ? W : H;
    // a piece that may hang over the edge keeps the point it grows from on the screen
    if (it.free) { const a = (axis === 'x' ? it.ax : it.ay) ?? 0.5; return clamp(p + d, -s * a, full - s * a) - p; }
    return clamp(p + d, Math.min(0, full - s), Math.max(0, full - s)) - p;
  }

  /* ---- the mouse ---- */
  function down(e) {
    if (e.button) return;
    const pc = e.target.closest('.pc');
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    if (!pc) { S.sel = []; draw(); return; }
    e.preventDefault();
    const k = pc.dataset.k, h = e.target.dataset.h;
    if (e.shiftKey && !h) { S.sel = S.sel.includes(k) ? S.sel.filter(x => x !== k) : S.sel.concat(k); draw(); return; }
    if (!S.sel.includes(k)) { S.sel = [k]; draw(); }
    const main = byKey(k), its = h ? [main] : S.sel.map(byKey), all = its.concat(tiedTo(its));
    S.st.setPointerCapture(e.pointerId);
    S.drag = { x: e.clientX, y: e.clientY, h, main, its, all, from: new Map(all.map(i => [i, geo(i)])), moved: false };
  }
  function targets(axis) {
    const full = axis === 'x' ? W : H, out = [];
    if (S.snap) { out.push([0, 'any'], [full / 2, 'mid'], [full, 'any']); S.items.filter(i => visible(i) && !S.drag.all.includes(i)).forEach(i => out.push(...lines(i, axis))); }
    return out;
  }
  function move(e) {
    const g = S.drag; if (!g) return;
    let dx = (e.clientX - g.x) / S.k, dy = (e.clientY - g.y) / S.k;
    if (!g.moved && Math.abs(e.clientX - g.x) + Math.abs(e.clientY - g.y) < 3) return;
    g.moved = true;
    const free = e.altKey, reach = 7 / S.k, m = g.main, b0 = { ...m, ...g.from.get(m) }, marks = [];
    if (e.shiftKey && !g.h) { if (Math.abs(dx) > Math.abs(dy)) dy = 0; else dx = 0; }       // straight across, or straight down
    // `val`: where the line being placed is, `mv`: the lines that can catch
    const catchIt = (axis, mv, val) => {
      const s = free ? null : snapTo(mv, targets(axis), reach);
      if (s) { marks.push([axis, s.at]); return s.d; }
      if (!free && S.gsnap && S.grid) return Math.round(val / S.grid) * S.grid - val;
      return Math.round(val) - val;
    };
    if (!g.h) {
      const b = { ...b0, x: b0.x + dx, y: b0.y + dy };
      if (dx || !e.shiftKey) dx += catchIt('x', lines(b, 'x'), gridLine(b, 'x'));
      if (dy || !e.shiftKey) dy += catchIt('y', lines(b, 'y'), gridLine(b, 'y'));
      g.its.forEach(i => { const o = { ...i, ...g.from.get(i) }; dx = clampMove(o, dx, 'x'); dy = clampMove(o, dy, 'y'); });
      g.its.forEach(i => { const o = g.from.get(i); i.x = o.x + dx; i.y = o.y + dy; });
    } else {
      let l = b0.x, r = b0.x + b0.w, t = b0.y, b = b0.y + b0.h;
      const edge = (axis, v) => v + catchIt(axis, [[v, 'edge']], v);
      if (g.h.includes('w')) l = clamp(edge('x', l + dx), Math.max(m.free ? -W : 0, r - m.max_w), r - m.min_w);
      if (g.h.includes('e')) r = clamp(edge('x', r + dx), l + m.min_w, Math.min(m.free ? 2 * W : W, l + m.max_w));
      if (g.h.includes('n')) t = clamp(edge('y', t + dy), 0, b - 30);
      if (g.h.includes('s')) b = clamp(edge('y', b + dy), t + 30, H);
      Object.assign(m, { x: l, y: t, w: r - l, h: b - t });
    }
    g.all.forEach(i => { if (!g.its.includes(i)) { const c = g.its.find(x => x.p === i.p && x.id === i.tied); Object.assign(i, follow(i, g.from.get(i), g.from.get(c), geo(c))); } });
    g.all.forEach(i => { i.moved = true; put(i); live(i); });
    guides(marks);
    say(m.label + ': left ' + Math.round(m.x) + ', top ' + Math.round(m.y) + (m.kind === 'box' ? ', ' + Math.round(m.w) + ' × ' + Math.round(m.h) : ''));
  }
  function up() {
    const g = S.drag; if (!g) return;
    S.drag = null; guides([]);
    if (!g.moved) return;
    const ch = g.all.map(it => ({ it, before: g.from.get(it), after: geo(it) }));
    g.all.forEach(i => { i.moved = false; });
    save(ch);
  }

  /* ---- the buttons ---- */
  function click(e) {
    const al = e.target.closest('[data-al]'), a = e.target.closest('[data-a]'), it = e.target.closest('[data-i]');
    if (al && !al.disabled) {
      const its = S.sel.map(byKey), how = al.dataset.al;
      commit(its, how === 'spreadx' ? spread('x', its) : how === 'spready' ? spread('y', its) : align(how, its));
    } else if (a) {
      const w = a.dataset.a;
      if (w === 'close') close();
      else if (w === 'undo') undo();
      else if (w === 'full') { if (document.fullscreenElement) document.exitFullscreen(); else if (S.el.requestFullscreen) S.el.requestFullscreen().catch(() => {}); }
      else if (w === 'shot') shot();
    } else if (it && !e.target.matches('input')) {
      const k = it.dataset.i;
      S.off.delete(k);
      S.sel = e.shiftKey ? (S.sel.includes(k) ? S.sel.filter(x => x !== k) : S.sel.concat(k)) : [k]; draw();
    }
  }
  async function change(e) {
    const t = e.target, d = t.dataset, it = S.sel.length ? byKey(S.sel[0]) : null;
    const done = () => { if (t.blur) t.blur(); };
    if (d.o === 'grid') { S.grid = +t.value; ls('grid', S.grid); done(); grid(); }
    else if (d.o === 'back') { S.back = t.value; ls('back', S.back); done(); backdrop(); }
    else if (d.o === 'zoom') { S.zoom = +t.value; done(); size(); }
    else if (d.o) { S[d.o] = t.checked; ls(d.o, t.checked ? 1 : 0); }
    else if (d.p) { if (t.checked) S.shown.add(d.p); else S.shown.delete(d.p); ls('shown', [...S.shown].join(',')); done(); frames(S.plugins.find(p => p.id === d.p)); draw(); }
    else if (d.v) { if (t.checked) S.off.delete(d.v); else S.off.add(d.v); draw(); }
    else if (d.n && it) {
      const v = parseFloat(t.value); done(); if (isNaN(v)) { draw(); return; }
      const b = geo(it);
      if (d.n === 'w') { const w = clamp(v, it.min_w, it.max_w), a = it.ax || 0; b.x += (b.w - w) * a; b.w = w; }
      else if (d.n === 'h') b.h = clamp(v, 30, H);
      else b[d.n] = it[d.n] + clampMove(it, v - it[d.n], d.n);
      commit([it], [b]);
    }
    else if (d.f != null && it) { const f = it.fields.filter(f => f.options)[+d.f], v = t.value; done(); await other(it, () => it.p.ad.set(S.scene, it.id, f.key, v), it.label + ': ' + f.label.toLowerCase()); }
    else if ('hide' in d && it) { const on = t.checked; done(); await other(it, () => it.p.ad.hide(S.scene, it.id, on), it.label); }
  }
  async function other(it, fn, what) {             // a setting that is not a place
    const me = S; let bad = '';
    try { const d = await fn(); if (d && (d.ok === false || (d.error && !d.config))) bad = d.error || 'the plugin refused it'; } catch (e) { bad = it.p.name + ' did not answer'; }
    if (S !== me) return;
    say(bad ? 'Not saved: ' + bad : 'Saved: ' + what, !!bad);
    await load(it.p); if (S !== me) return;
    if (it.p.ad.ready && it.p.wins.length) it.p.ad.ready(it.p.wins, S.scene);
    reload([it.p], true);
  }
  function keys(e) {
    if (!S) return;
    const t = e.target, field = t && (t.type === 'number' || t.tagName === 'SELECT');
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); if (S.drag) return; if (S.sel.length) { S.sel = []; if (field) t.blur(); draw(); } else close(); return; }
    if (field) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); undo(); return; }
    const by = e.shiftKey ? 10 : 1, d = { ArrowLeft: [-by, 0], ArrowRight: [by, 0], ArrowUp: [0, -by], ArrowDown: [0, by] }[e.key];
    if (d && S.sel.length) { e.preventDefault(); nudge(d[0], d[1]); }
  }
  function wheel(e) {                              // ctrl + wheel: zoom around the mouse
    if (!e.ctrlKey) return;
    e.preventDefault();
    const v = S.$('.view'), r0 = S.st.getBoundingClientRect(), fx = (e.clientX - r0.left) / r0.width, fy = (e.clientY - r0.top) / r0.height;
    S.zoom = clamp(S.k * (e.deltaY < 0 ? 1.2 : 1 / 1.2), 0.2, 4); size();
    const r = S.st.getBoundingClientRect(); v.scrollLeft += r.left + fx * r.width - e.clientX; v.scrollTop += r.top + fy * r.height - e.clientY;
    S.$('[data-o=zoom]').value = '';
  }
  function backdrop() { S.st.classList.toggle('light', S.back === 'light'); S.$('[data-a=shot]').hidden = S.back !== 'scene'; shot(); grid(); }
  async function shot() {
    const img = S.$('img.shot'), me = S; img.hidden = true;
    if (S.back !== 'scene' || !window.HexObs) return;
    let sc = S.scene;
    if (!sc) { try { sc = ((await HexObs.status()) || {}).scene || ''; } catch (e) {} }
    if (S !== me || !sc) { say('OBS is not connected, so there is no picture of the scene', true); return; }
    img.onload = () => { img.hidden = false; }; img.onerror = () => { say('OBS gave no picture of ' + sc, true); };
    img.src = HexObs.shotUrl(sc, 1920);
  }

  function close() {
    if (!S) return;
    const s = S;
    S = null;
    clearInterval(s.timer); s.ro.disconnect(); if (s.tabs && s.tabs.stop) s.tabs.stop();
    removeEventListener('keydown', keys, true);
    document.documentElement.style.overflow = s.overflow;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    s.plugins.forEach(p => { if (p.ad.ready && p.id === 'captions') p.ad.ready([], ''); });
    s.el.remove();
    s.queue.then(() => { if (s.opts.onClose) s.opts.onClose(); });       // (after the last change is saved)
  }
  async function open(opts) {
    if (S) return;
    opts = opts || {};
    if (!document.getElementById('hle-css')) { const c = document.createElement('style'); c.id = 'hle-css'; c.textContent = CSS; document.head.appendChild(c); }
    const el = document.createElement('div'); el.id = 'hle'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', 'Layout editor');
    const g = ls('grid'), opt = (v, t, cur) => '<option value="' + v + '"' + (String(v) === String(cur) ? ' selected' : '') + '>' + t + '</option>';
    const flag = (k, d) => { const v = ls(k); return v == null ? d : v === '1'; };
    const back = ls('back') === 'light' ? 'light' : ls('back') === 'scene' && window.HexObs ? 'scene' : 'dark';
    S = { el, opts, $: q => el.querySelector(q), scene: '', plugins: [], items: [], sel: [], undo: [], off: new Set(), shown: new Set(), zoom: 0, k: 1, saving: 0, queue: Promise.resolve(), drag: null,
          grid: g == null ? 20 : +g, snap: flag('snap', true), gsnap: flag('gsnap', true), along: flag('along', true), back, overflow: document.documentElement.style.overflow };
    const chk = (k, t, tip) => '<label title="' + tip + '"><input type="checkbox" data-o="' + k + '"' + (S[k] ? ' checked' : '') + '> ' + t + '</label>';
    el.innerHTML = '<div class="bar"><b>Layout</b><span class="tabs"></span><span class="sep"></span>'
      + Object.entries(ICONS).map(([k, v]) => '<button class="ic" data-al="' + k + '" title="Line up: ' + v[0] + '" aria-label="Line up: ' + v[0] + '">' + icon(v[1]) + '</button>').join('')
      + '<button data-al="width" title="As wide as the first one picked">Same width</button><button data-al="height" title="As tall as the first one picked">Same height</button>'
      + '<button data-al="spreadx" title="The same gap between them, across">Even gaps ↔</button><button data-al="spready" title="The same gap between them, down">Even gaps ↕</button>'
      + '<span class="sep"></span><button data-a="undo" title="Ctrl+Z">Undo</button><span style="flex:1"></span><button data-a="full">Whole monitor</button><button data-a="close" class="on">Done</button></div>'
      + '<div class="bar"><label>Grid <select data-o="grid">' + [[0, 'off'], [5, '5 px'], [10, '10 px'], [20, '20 px'], [30, '30 px'], [40, '40 px'], [60, '60 px'], [120, '120 px']].map(o => opt(o[0], o[1], S.grid)).join('') + '</select></label>'
      + chk('gsnap', 'Snap to the grid', 'The side a piece grows from sits on a grid line') + chk('snap', 'Snap to the other pieces', 'Edges, middles and the words catch on those of the other pieces and of the screen') + chk('along', 'Backgrounds go along', 'Moving the chat or the alerts takes their background box with them')
      + '<span class="sep"></span><label>Zoom <select data-o="zoom"><option value="" hidden>other</option>' + [[0, 'fit'], [1, '100%'], [1.5, '150%'], [2, '200%'], [3, '300%']].map(o => opt(o[0], o[1], 0)).join('') + '</select></label>'
      + '<label>Behind it <select data-o="back">' + opt('dark', 'dark', back) + opt('light', 'light', back) + (window.HexObs ? opt('scene', 'the scene from OBS', back) : '') + '</select></label><button data-a="shot" hidden>New picture</button><span class="say">Loading…</span></div>'
      + '<div class="mid"><div class="view"><div class="pad"><div class="st"><img class="shot" alt="" hidden><canvas></canvas><div class="pcs"></div><div class="gds"></div></div></div></div><div class="sd"></div></div>';
    document.body.appendChild(el); document.documentElement.style.overflow = 'hidden';
    S.st = S.$('.st');
    const me = S;
    S.st.addEventListener('pointerdown', down); S.st.addEventListener('pointermove', move); S.st.addEventListener('pointerup', up); S.st.addEventListener('pointercancel', up);
    el.addEventListener('click', click); el.addEventListener('change', change);
    S.$('.view').addEventListener('wheel', wheel, { passive: false });
    addEventListener('keydown', keys, true);
    S.ro = new ResizeObserver(() => { if (S === me) size(); }); S.ro.observe(S.$('.view'));
    S.timer = setInterval(() => { if (S === me && !S.drag && !S.saving && !document.hidden && !typing()) reload(); }, 5000);     // (changed on a tab, or by a bot)
    size(); backdrop();
    const ps = await plugins(); if (S !== me) return;
    S.plugins = ps;
    // the ones the tab asked for, and what was ticked last time
    const kept = (ls('shown') || '').split(',').filter(Boolean), want = (opts.show || []).concat(kept);
    ps.forEach(p => { if (!want.length || want.includes(p.id)) S.shown.add(p.id); });
    if (opts.pick) S.sel = [].concat(opts.pick);
    if (window.HexObs) {
      const t = S.tabs = HexObs.sceneTabs(S.$('.tabs'), { label: 'For', scene: opts.scene || '', onPick: sc => { if (S !== me || S.scene === sc) return; S.scene = sc; S.undo = []; S.plugins.forEach(p => { p.items = []; }); S.items = []; enter(); if (S.back === 'scene') shot(); } });
      S.scene = t.scene();                         // (an OBS Link before 1.3 starts at All scenes)
    }
    await enter();
    if (S === me) say(ps.length ? 'Saved as you let go' : 'No running plugin has pieces to place', !ps.length);
  }
  async function enter() { const me = S; await Promise.all(S.plugins.map(load)); if (S !== me) return; draw(); S.plugins.forEach(frames); }

  window.HexLayoutEditor = { open, close, _: { lines, snapTo, align, spread, gridLine, follow, state: () => S } };
  dispatchEvent(new Event('hexlayouteditor-ready'));
})();
