/* Test helper (tests/test_captions.py): runs the real script of catalog/captions/static/captions_overlay.html under
 * node, on a pretend page (the elements it uses, a socket the test speaks through, a clock moved by hand), and
 * reports what the captions box holds and which of its words are up, when.
 *   node captions_overlay_harness.js <captions_overlay.html>   (stdin: the settings, as the server sends them)
 * A pretend box is one line (50 px) per 20 letters of its text (with what is in it), so a long caption makes pages. */
'use strict';
const fs = require('fs'), vm = require('vm');
const html = fs.readFileSync(process.argv[2], 'utf8');
const code = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
const CFG = JSON.parse(fs.readFileSync(0, 'utf8'));

class ClassList {
  constructor() { this.s = new Set(); }
  add(c) { this.s.add(c); } remove(c) { this.s.delete(c); } contains(c) { return this.s.has(c); }
  toggle(c, on) { if (on === undefined) on = !this.s.has(c); if (on) this.s.add(c); else this.s.delete(c); return on; }
}
class El {
  constructor() { this.style = {}; this.classList = new ClassList(); this.textContent = ''; this.subs = {}; this.words = []; this.html = ''; }
  set innerHTML(h) {
    this.html = h;
    this.words = [...h.matchAll(/<span class="w( on)?">([^<]*)<\/span>/g)].map(m => {
      const w = new El(); w.classList.add('w'); if (m[1]) w.classList.add('on'); w.textContent = m[2]; return w;
    });
  }
  get innerHTML() { return this.html; }
  get offsetHeight() {
    const all = this.html + Object.values(this.subs).map(s => s.html).join('');
    return 50 * Math.max(1, Math.ceil(all.replace(/<[^>]*>/g, '').length / 20));
  }
  querySelector(sel) { return this.subs[sel] || (this.subs[sel] = new El()); }
  querySelectorAll(sel) { return sel === '.w' ? this.words.concat(...Object.values(this.subs).map(s => s.words)) : []; }
  appendChild() {}
}

function page(search) {
  let clock = 1.7e12, timers = [], seq = 0, sock = null;
  const els = {};
  const sb = {
    console, URLSearchParams, Promise,
    innerWidth: 1920, innerHeight: 1080, location: { search: search || '', protocol: 'http:', host: 't' },
    addEventListener() {}, getComputedStyle: () => ({ paddingTop: '0px' }), fetch: () => new Promise(() => {}),
    setTimeout(fn, ms) { timers.push({ id: ++seq, at: clock + Math.max(0, +ms || 0), fn }); return seq; },
    clearTimeout(id) { timers = timers.filter(t => t.id !== id); },
    setInterval() { return 0; },
    WebSocket: function () { sock = this; },
    document: { getElementById: id => els[id] || (els[id] = new El()), body: new El(), head: new El(), createElement: () => new El() },
    __now: () => clock,
  };
  sb.window = sb;
  vm.createContext(sb);
  vm.runInContext('Date.now = function(){ return __now(); };', sb);
  vm.runInContext(code, sb);
  return {
    send(m) { sock.onmessage({ data: JSON.stringify(m) }); },
    wait(s) {                                    // move the clock on, running the timers that fall due on the way
      const end = clock + s * 1000;
      for (;;) {
        timers.sort((a, b) => a.at - b.at || a.id - b.id);
        const t = timers[0];
        if (!t || t.at > end) break;
        timers.shift(); clock = t.at; t.fn();
      }
      clock = end;
    },
    html: () => els.cap.querySelector('.in').html,
    on: () => els.cap.querySelectorAll('.w').map(w => (w.classList.contains('on') ? 1 : 0)),
    text: () => els.cap.querySelectorAll('.w').map(w => w.textContent).join(' '),
    box: () => ({ css: els.cap.style.cssText, minHeight: els.cap.style.minHeight, gen: els.gen.textContent,
                  reach: els.reach.classList.contains('on') ? els.reach.style.cssText : '' }),
    classes: id => [...els[id].classList.s].sort(),
    gen: () => els.gen.textContent,
  };
}

function track(p, steps) {                       // [seconds to wait, ...] -> the words that are up after each
  return steps.map(s => { p.wait(s); return p.on(); });
}

const out = {};
const word = { ...CFG, cap_reveal: 'word' };

// one by one: "aa bbbb c" over 3 s; a word's moment = letters before it / the page's letters x the page's seconds
let p = page();
p.send({ type: 'config', config: word });
p.send({ type: 'caption', id: 'c1', text: 'aa bbbb c', speaker: 'Hex', color: '#ff0000', duration: 3, add: false });
out.word = { html: p.html(), at: track(p, [0, 0.99, 0.02, 0.5]) };            // t = 0, 0.99, 1.01, 1.51
p.send({ type: 'config', config: word });                                       // the settings change mid-page
out.word.redrawn = { html: p.html(), on: p.on() };
out.word.later = track(p, [1.1, 0.1]);                                          // t = 2.61, 2.71 (c is due at 2.667)

// the speech ends early: what is left of the words comes up at once
p = page();
p.send({ type: 'config', config: word });
p.send({ type: 'caption', id: 'c2', text: 'one two three four', speaker: '', color: '', duration: 4, add: false });
out.ended = { before: track(p, [0.5]) };
p.send({ type: 'caption_end', id: 'c2', cut: false });
out.ended.after = p.on();

// two pages (one line each): each page's words are timed from when that page went up
p = page();
p.send({ type: 'config', config: { ...word, cap_lines: 1 } });
p.send({ type: 'caption', id: 'c3', text: 'aaaa bbbb cccc dddd eeee ffff', speaker: '', color: '', duration: 3, add: false });
out.pages = { first: p.text(), at: track(p, [0, 0.5, 0.05, 1.5]) };            // t = 0, 0.5, 0.55, 2.05 (page 2 up at 2)
out.pages.second = p.text();
out.pages.later = track(p, [0.5, 0.06]);                                       // t = 2.55, 2.61 (ffff due at 2 + 0.556)

// all lines together (the old way, and what a setting it does not know means)
for (const [key, reveal] of [['page', 'page'], ['unknown', undefined]]) {
  p = page();
  p.send({ type: 'config', config: { ...CFG, cap_reveal: reveal } });
  p.send({ type: 'caption', id: 'c4', text: 'aa bbbb c', speaker: 'Hex', color: '#00ff00', duration: 3, add: false });
  out[key] = p.html();
}
p = page();                                                                     // a color that is not one is not used
p.send({ type: 'config', config: CFG });
p.send({ type: 'caption', id: 'c5', text: 'hi', speaker: '', color: 'red;background:url(x)', duration: 1, add: false });
out.badColor = p.html();

// the tab's preview: the sample caption is said by the tab's name
for (const [key, name] of [['sample', 'Hex'], ['sampleNone', '']]) {
  p = page('?preview=1');
  p.send({ type: 'config', config: { ...CFG, cap_sample_speaker: name } });
  out[key] = p.html();
}
// the captions box: always this wide, always this tall, the point of it on its spot, the space inside
const box = { ...CFG, cap_fixed_w: true, cap_fixed_h: true, cap_anchor_x: 'left', cap_anchor_y: 'top', cap_valign: 'bottom',
              cap_pad_x: 30, cap_pad_y: 9, cap_width: 900, cap_lines: 3 };
p = page();
p.send({ type: 'config', config: box });
p.send({ type: 'caption', id: 'c6', text: 'hi', speaker: '', color: '', duration: 1, add: false });
out.box = { fixed: p.box() };
p.send({ type: 'config', config: CFG });
out.box.fit = p.box();
p.send({ type: 'config', config: { ...box, cap_anchor_x: 'sideways', cap_anchor_y: 1, cap_valign: '' } });
out.box.odd = p.box();
p = page('?preview=1&pick=cap');                                                 // the tab, placing the captions
p.send({ type: 'config', config: box });
out.box.preview = p.box();
p = page('?preview=1&pick=now');
p.send({ type: 'config', config: box });
out.box.previewOther = p.box();
// 1.5, the options of the Twitch chat: a style of box, an entrance and an exit, a shadow, capitals
const look = { ...CFG, cap_bg_style: 'gradient', cap_bg_color2: '#00ff00', cap_bg_angle: 90, cap_bg_shadow: 10, cap_anim: 'zoom',
               cap_anim_time: 0.6, cap_out: 'up', cap_out_time: 0.4, cap_shadow: true, cap_shadow_x: 1, cap_shadow_y: 2,
               cap_shadow_blur: 3, cap_shadow_color: '#112233', cap_shadow_opacity: 0.5, cap_transform: 'capitalize',
               cap_spk_transform: 'lowercase', cap_spk_spacing: 0.2,
               now_bg_style: 'slice', now_bg_image: '/media/overlays/frame.png', now_bg_pad: 10,
               q_bg_style: 'slice', q_bg_image: '', q_out: 'none' };
p = page();
p.send({ type: 'config', config: look });
out.look = { gen: p.gen(), hidden: p.classes('cap') };
p.send({ type: 'caption', id: 'c7', text: 'hi', speaker: 'Hex', color: '', duration: 1, add: false });
out.look.up = p.classes('cap');
p.send({ type: 'caption_end', id: 'c7', cut: true });
out.look.going = p.classes('cap');
p.send({ type: 'caption', id: 'c8', text: 'again', speaker: '', color: '', duration: 1, add: false });
out.look.again = p.classes('cap');
out.look.now = p.classes('now'); out.look.queue = p.classes('queue');
p.send({ type: 'config', config: { ...look, cap_bg_style: 'bogus', cap_anim: 'none' } });
out.look.bogus = p.classes('cap');
console.log(JSON.stringify(out));
