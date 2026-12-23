/* OBS Link - what every Hexcast tab gets while OBS Link runs (loaded by nav.js on any page with the top bar).

   1. "Add to OBS": a button next to each OBS address on the page (the standard .url row). It makes the Browser
      source in OBS and puts it in the scenes you pick. Nothing in the other plugins is needed for it.
   2. HexObs.sceneTabs(): a row of scene tabs for a tab that keeps a place per scene (Captions, Chips, Ticker).

   A page waits for it like this:
     function withObs(fn){ window.HexObs ? fn(HexObs) : addEventListener('hexobs-ready', function(){ fn(HexObs); }, {once:true}); }
*/
(function () {
  if (window.HexObs) return;
  var API = '/obs-link/api';

  function j(url, body) {
    return fetch(url, body === undefined ? { cache: 'no-store' }
        : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) { return r.json(); });
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  var css = document.createElement('style');
  css.textContent =
    '.hexobs-pop{position:absolute;z-index:90;min-width:280px;max-width:380px;background:var(--hb-panel,#131319);color:var(--hb-ink,#e8e8ef);' +
      'border:1px solid var(--hb-line-hi,#35354a);border-radius:12px;padding:14px;box-shadow:0 14px 40px rgba(0,0,0,.6);' +
      "font:14px/1.45 'Segoe UI',system-ui,-apple-system,sans-serif;text-align:left}" +
    '.hexobs-pop h3{margin:0 0 2px;font-size:12px;letter-spacing:.12em;text-transform:uppercase}' +
    '.hexobs-pop .n{color:var(--hb-dim,#8a8a9c);font-size:12px;margin:0 0 10px;word-break:break-all}' +
    '.hexobs-pop .sc{display:flex;align-items:center;gap:8px;padding:5px 0;border-top:1px solid var(--hb-line,#232330)}' +
    '.hexobs-pop .sc span.nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' +
    '.hexobs-pop .live{color:var(--hb-good,#3ddc84);font:700 10px var(--hb-mono,monospace);letter-spacing:.08em;text-transform:uppercase}' +
    '.hexobs-pop .has{color:var(--hb-good,#3ddc84);font-size:12px;white-space:nowrap}' +
    '.hexobs-pop button{background:#1c1c25;color:var(--hb-ink,#e8e8ef);border:1px solid var(--hb-line,#232330);border-radius:8px;' +
      'padding:5px 10px;font:600 12px inherit;cursor:pointer;white-space:nowrap}' +
    '.hexobs-pop button:hover{border-color:var(--hb-accent,#ff3b30)}' +
    '.hexobs-pop button.all{background:var(--hb-accent,#ff3b30);border-color:var(--hb-accent,#ff3b30);color:#fff;margin-top:10px;width:100%;padding:8px}' +
    '.hexobs-pop button:disabled{opacity:.45;cursor:default}' +
    '.hexobs-pop .msg{font-size:12px;color:var(--hb-dim,#8a8a9c);margin-top:8px}' +
    '.hexobs-pop .msg.bad{color:var(--hb-warn,#ffb020)}' +
    '.hexobs-pop a{color:var(--hb-ink,#e8e8ef)}' +
    '.hexobs-tabs{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:0 0 10px}' +
    '.hexobs-tabs .lbl{font:600 12px inherit;letter-spacing:.06em;text-transform:uppercase;color:var(--hb-dim,#8a8a9c);margin-right:4px}' +
    '.hexobs-tabs button{background:#1c1c25;color:var(--hb-ink,#e8e8ef);border:1px solid var(--hb-line,#232330);border-radius:9px;' +
      'padding:6px 11px;font:600 12px inherit;cursor:pointer}' +
    '.hexobs-tabs button:hover{border-color:var(--hb-accent,#ff3b30)}' +
    '.hexobs-tabs button.cur{background:var(--hb-accent,#ff3b30);border-color:var(--hb-accent,#ff3b30);color:#fff}' +
    '.hexobs-tabs button .live{color:var(--hb-good,#3ddc84);margin-left:6px}' +
    '.hexobs-tabs button.cur .live{color:#fff}' +
    '.hexobs-tabs button .own{opacity:.6;font-size:11px;margin-left:6px}';
  document.head.appendChild(css);

  /* ---- a name for the source, from its address: /chips/overlay -> "Hexcast chips" ---- */
  function sourceName(url) {
    var u;
    try { u = new URL(url, location.href); } catch (e) { return 'Hexcast'; }
    var parts = u.pathname.split('/').filter(function (s) { return s && s !== 'overlay'; });
    u.searchParams.forEach(function (v, k) { if (v && k !== 'preview') parts.push(v); });
    if (!parts.length) parts = ['soundboard'];
    return ('Hexcast ' + parts.join(' ').replace(/[_-]+/g, ' ')).slice(0, 80);
  }
  function isSource(url) {
    try { var u = new URL(url, location.href); return /^https?:$/.test(u.protocol) && /(^|\/)overlay(\/|$)/.test(u.pathname); }
    catch (e) { return false; }
  }

  /* ---- the popover ---- */
  var pop = null;
  function closePop() { if (pop) { pop.remove(); pop = null; document.removeEventListener('mousedown', outside, true); } }
  function outside(e) { if (pop && !pop.contains(e.target) && !(e.target.closest && e.target.closest('.hexobs-add'))) closePop(); }

  function openPop(anchor, url, name) {
    closePop();
    url = new URL(url, location.href).href;
    name = name || sourceName(url);
    pop = el('div', 'hexobs-pop');
    pop.appendChild(el('h3', '', 'Add to OBS'));
    pop.appendChild(el('p', 'n', 'Browser source "' + name + '"'));
    var list = el('div'), msg = el('div', 'msg', 'Asking OBS…');
    pop.appendChild(list); pop.appendChild(msg);
    document.body.appendChild(pop);
    var r = anchor.getBoundingClientRect();
    pop.style.top = (r.bottom + scrollY + 6) + 'px';
    pop.style.left = Math.max(8, Math.min(r.right + scrollX - pop.offsetWidth, scrollX + innerWidth - pop.offsetWidth - 8)) + 'px';
    document.addEventListener('mousedown', outside, true);

    function say(text, bad) { msg.textContent = text || ''; msg.className = 'msg' + (bad ? ' bad' : ''); }
    function add(scenes, btn) {
      if (btn) btn.disabled = true;
      say('Adding…');
      j(API + '/source', { name: name, url: url, scenes: scenes }).then(function (res) {
        if (!res.ok) { say(res.error || 'OBS did not do it.', true); if (btn) btn.disabled = false; return; }
        var n = (res.added || []).length;
        draw(n ? 'Added to ' + res.added.join(', ') + '.' : 'It was there already.');
      }).catch(function () { say('Hexcast did not answer.', true); });
    }
    function draw(note) {
      j(API + '/source?name=' + encodeURIComponent(name)).then(function (s) {
        if (!pop) return;
        list.textContent = '';
        if (!s.ok) {
          say('', false);
          msg.className = 'msg bad';
          msg.textContent = (s.error || 'OBS is not connected.') + ' ';
          var a = el('a', '', 'Open OBS Link'); a.href = '/obs-link'; msg.appendChild(a);
          return;
        }
        var missing = 0;
        s.scenes.forEach(function (sc) {
          var row = el('div', 'sc');
          row.appendChild(el('span', 'nm', sc.name));
          if (sc.live) row.appendChild(el('span', 'live', 'live'));
          if (sc.has) row.appendChild(el('span', 'has', '✓ in this scene'));
          else { missing++; var b = el('button', '', 'Add'); b.onclick = function () { add([sc.name], b); }; row.appendChild(b); }
          list.appendChild(row);
        });
        if (missing > 1) { var all = el('button', 'all', 'Add to every scene'); all.onclick = function () { add('all', all); }; list.appendChild(all); }
        say(note || (missing ? 'It goes on top of the scene, 1920×1080, and keeps running when hidden.' : 'It is in every scene.'));
      }).catch(function () { say('Hexcast did not answer.', true); });
    }
    draw();
  }

  /* ---- a button next to every OBS address ---- */
  function urlOf(row) {
    var a = row.querySelector('a[href]');
    if (a) return a.href;
    var c = row.querySelector('code');
    return c ? c.textContent.trim() : '';
  }
  function decorate() {
    var rows = document.querySelectorAll('.url:not([data-hexobs])');
    for (var i = 0; i < rows.length; i++) {
      (function (row) {
        if (!row.querySelector('a, code')) return;
        if (row.hasAttribute('data-no-obs')) { row.setAttribute('data-hexobs', '0'); return; }
        var url = urlOf(row);
        if (!url) return;                                  // filled in later: looked at again when the page changes
        row.setAttribute('data-hexobs', '1');
        if (!isSource(url)) return;
        var copy = row.querySelector('button');
        var b = el('button', (copy ? copy.className.replace(/\bdanger\b/g, '') : '') + ' hexobs-add', 'Add to OBS');
        b.type = 'button';
        b.title = 'Make this Browser source in OBS and pick the scenes it goes in';
        b.onclick = function (e) { e.preventDefault(); e.stopPropagation(); var u = urlOf(row); if (isSource(u)) openPop(b, u, row.getAttribute('data-obs-name')); };
        if (copy && copy.nextSibling) row.insertBefore(b, copy.nextSibling); else row.appendChild(b);
      })(rows[i]);
    }
    var extra = document.querySelectorAll('[data-obs-source]:not([data-hexobs])');   // any other element that names an address
    for (var k = 0; k < extra.length; k++) {
      (function (node) {
        node.setAttribute('data-hexobs', '1');
        node.addEventListener('click', function (e) { e.preventDefault(); openPop(node, node.getAttribute('data-obs-source'), node.getAttribute('data-obs-name')); });
      })(extra[k]);
    }
  }
  var pending = null;
  function later() { if (!pending) pending = setTimeout(function () { pending = null; decorate(); }, 150); }
  new MutationObserver(later).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  decorate();

  /* ---- scene tabs, for a tab that keeps a place per scene ----
     HexObs.sceneTabs(container, { onPick(scene), has(scene) -> true when the scene has a place of its own })
     scene is '' for "All scenes". Nothing is drawn while OBS cannot be reached. Returns { scene(), redraw() }. */
  function sceneTabs(box, opt) {
    opt = opt || {};
    var cur = opt.scene || '', scenes = [], live = '', sig = '';
    box.classList.add('hexobs-tabs');
    function draw() {
      box.textContent = '';
      box.style.display = scenes.length ? '' : 'none';
      if (!scenes.length) return;
      box.appendChild(el('span', 'lbl', opt.label || 'Placing for'));
      [''].concat(scenes).forEach(function (sc) {
        var b = el('button', sc === cur ? 'cur' : '', sc || (opt.allLabel || 'All scenes'));
        b.type = 'button';
        if (sc && opt.has && !opt.has(sc)) b.appendChild(el('span', 'own', '(same as all)'));
        if (sc && sc === live) b.appendChild(el('span', 'live', '● live'));
        b.onclick = function () { cur = sc; draw(); if (opt.onPick) opt.onPick(sc); };
        box.appendChild(b);
      });
    }
    function poll() {
      j(API + '/scenes').then(function (s) {
        var list = s.ok ? (s.scenes || []) : [], now = s.current || '';
        var next = JSON.stringify([list, now]);
        if (next === sig) return;
        sig = next; scenes = list; live = now;
        if (cur && scenes.indexOf(cur) < 0) { cur = ''; if (opt.onPick) opt.onPick(''); }
        draw();
      }).catch(function () {});
    }
    poll();
    var t = setInterval(poll, 4000);
    return { scene: function () { return cur; }, redraw: draw, stop: function () { clearInterval(t); } };
  }

  window.HexObs = {
    sourceName: sourceName,
    add: openPop,
    sceneTabs: sceneTabs,
    shotUrl: function (scene, width) { return API + '/screenshot.jpg?scene=' + encodeURIComponent(scene || '') + '&width=' + (width || 960) + '&t=' + Date.now(); },
    status: function () { return j(API + '/status'); },
  };
  try { window.dispatchEvent(new Event('hexobs-ready')); } catch (e) {}
})();
