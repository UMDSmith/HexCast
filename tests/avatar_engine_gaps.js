/* Test helper (tests/test_avatar.py): items between a procedural avatar's layers. The real avatar_engine.js and
 * avatar_procedural.js against a pretend renderer that answers each `draw` with the frames given here; prints JSON with what
 * was asked of it and what is drawn, bottom to top:
 *   node avatar_engine_gaps.js <path to avatar_engine.js> */
'use strict';
const path = require('path');
const { load, bare } = require('./avatar_engine_harness.js');

class Node {
  constructor() { this.children = []; this.parent = null; this.zIndex = 0; this.visible = true; this.position = { set() {} };
    this.scale = { x: 1, y: 1, set(x, y) { this.x = x; this.y = y === undefined ? x : y; } }; this.anchor = { set() {} }; }
  addChild(...list) { list.forEach(c => { if (c.parent) c.parent.removeChild(c); c.parent = this; this.children.push(c); }); }
  addChildAt(c, i) { this.addChild(c); this.children.splice(i, 0, this.children.pop()); }
  removeChild(c) { this.children = this.children.filter(x => x !== c); c.parent = null; }
  destroy() { if (this.parent) this.parent.removeChild(this); this.destroyed = true; }
}
class Sprite extends Node { constructor(texture) { super(); this.texture = texture; } }
let open = 0;                                              // bitmaps nobody closed or put on screen
class ImageBitmap { constructor(name) { this.name = name; open++; } close() { open--; } }

function world(opts) {
  const sent = [], links = [];
  class MessageChannel { constructor() {
    this.port1 = { postMessage: (m) => sent.push(m), close() {}, onmessage: null }; this.port2 = {}; links.push(this); } }
  const element = (tag) => tag === 'canvas'
    ? { getContext: (kind) => kind !== 'bitmaprenderer' ? null : { transferFromImageBitmap(b) { this.canvas.shows = b.name; b.close(); } } }
    : { setAttribute() {}, style: {}, remove() {} };
  const document = { createElement(tag) {
    const el = element(tag), get = el.getContext;
    if (get) el.getContext = (kind) => Object.assign(get(kind), { canvas: el });
    return el;
  }, body: { appendChild() {} }, hasFocus: () => true };
  const { HA, env } = load(process.argv[2], {
    PIXI: { Container: Node, Sprite, Point: class {}, Texture: { from: (canvas) => ({ canvas, source: { update() {} } }) } },
    globals: { document, MessageChannel, ImageBitmap },
    files: [path.join(path.dirname(process.argv[2]), 'avatar_procedural.js')] });
  HA.Item.prototype._load = function () { this.sprite = { texture: { height: 100 }, scale: { set() {} } }; this.ready = true; };
  HA.Item.prototype._place = () => {};
  const av = bare(HA);
  av.frame = {};
  av.meta = { gaps: (opts && opts.gaps) || ['in_hand', 'under_outfit', 'behind_bangs'] };
  return { HA, env, av, sent, links };
}

/* what is drawn, bottom to top */
function drawn(av) {
  const out = [];
  (function walk(n) {
    if (!n.visible) return;
    if (n.hexItem) { out.push(n.hexItem); return; }
    if (n.texture) { out.push(n.texture.canvas.shows || '(blank)'); return; }
    const kids = n.sortableChildren ? n.children.slice().sort((a, b) => a.zIndex - b.zIndex) : n.children;
    kids.forEach(walk);
  })(av.node);
  return out.join(' < ');
}

async function mounted(opts) {
  const w = world(opts), { HA, av, links, sent } = w;
  const wait = HA.loadProcedural(av, 'm', { inputs: [] }, {});
  const port = links[0].port1;
  port.onmessage({ data: { type: 'ready', width: 400, height: 600 } });
  av.procedural = await wait;
  av.model = av.procedural.sprite;
  av.holder.addChildAt(av.model, 0);
  av.model.scale.set(1.8);
  w.item = (id, layer, gap) => {
    const it = new HA.Item(av, { id, layer, gap: gap || '', visible: true }, { kind: 'image' });
    it.node.hexItem = id; av.items.push(it); return it;
  };
  /* one frame: the avatar asks, the renderer answers with the pieces `under` ([gap, picture]) and the picture `top` */
  w.frame = (top, under) => {
    w.env.clock += 1 / 60;
    av.procedural.update(1 / 60);
    const asked = sent[sent.length - 1].gaps || null;
    const data = { type: 'frame', finished: null, bitmap: new ImageBitmap(top) };
    if (under) data.under = under.map(([gap, name]) => ({ gap, bitmap: new ImageBitmap(name) }));
    port.onmessage({ data });
    return asked;
  };
  w.port = port;
  return w;
}

(async () => {
  const out = {};
  {                                                        // nobody is between: the renderer hears nothing new
    const w = await mounted();
    w.item('hat', 'front'); w.item('halo', 'back');
    w.frame('whole');
    out.plain = { packet: Object.keys(w.sent[0]).includes('gaps'), drawn: drawn(w.av), pictures: w.av.procedural.pictures.length };
  }
  {                                                        // in, out and in again
    const w = await mounted();
    w.item('hat', 'front');
    w.frame('whole');
    const plush = w.item('plush', 'between', 'under_outfit');
    out.waits = drawn(w.av);                               // the frame on screen was not cut yet
    const asked = w.frame('outfit+head', [['under_outfit', 'body']]);
    out.cut = { asked, drawn: drawn(w.av), size: w.av.procedural.pictures[1].sprite.scale.x };
    plush.setConfig(Object.assign({}, plush.cfg, { layer: 'front', gap: '' }));
    out.moved = { asked: w.frame('whole'), drawn: drawn(w.av), pictures: w.av.procedural.pictures.length };
    plush.setConfig(Object.assign({}, plush.cfg, { layer: 'between', gap: 'under_outfit', visible: false }));
    out.hiddenAsks = w.frame('whole');
  }
  {                                                        // two gaps in use, listed the other way round
    const w = await mounted();
    w.item('clip', 'between', 'behind_bangs'); w.item('plush', 'between', 'under_outfit'); w.item('mug', 'between', 'in_hand');
    out.three = { asked: w.frame('bangs', [['in_hand', 'palm'], ['under_outfit', 'body'], ['behind_bangs', 'outfit+face']]), drawn: drawn(w.av) };
    w.frame('bangs', [['in_hand', 'palm'], ['behind_bangs', 'body+outfit+face']]);      // this pose has no place under the outfit
    out.missing = drawn(w.av);
    w.frame('hand', [['behind_bangs', 'face'], ['under_outfit', 'bangs'], ['in_hand', 'palm']]);   // the arm comes to the front
    out.reordered = drawn(w.av);
    w.frame('top', [['in_hand', 'palm'], ['something_else', 'extra'], ['under_outfit', 'body'], ['behind_bangs', 'face']]);
    out.extra = drawn(w.av);                               // a piece for a gap nobody asked for is part of the art all the same
  }
  {                                                        // a renderer that knows nothing of gaps
    const w = await mounted();
    w.item('plush', 'between', 'under_outfit');
    w.frame('whole');
    out.ignored = drawn(w.av);
  }
  {                                                        // another model: no such gap; no model: nothing left behind
    const w = await mounted({ gaps: ['in_hand'] });
    w.item('plush', 'between', 'under_outfit');
    out.noGap = { asked: w.frame('whole'), drawn: drawn(w.av) };
    const u = await mounted();
    u.item('plush', 'between', 'under_outfit');
    u.frame('top', [['under_outfit', 'body']]);
    u.av._disposeModel();
    out.disposed = drawn(u.av);
    u.port.onmessage({ data: { type: 'frame', bitmap: new ImageBitmap('late'), under: [{ gap: 'under_outfit', bitmap: new ImageBitmap('late too') }] } });
  }
  {                                                        // picking in the preview: the item can be grabbed though the avatar covers it
    const w = await mounted(), st = Object.create(w.HA.Stage.prototype);
    st.order = ['tester']; st.avatars = { tester: w.av };
    st.pick = () => 'tester';
    const it = w.item('plush', 'between', 'under_outfit');
    it.sprite.getBounds = () => ({ x: 0, y: 0, width: 10, height: 10 });
    out.picked = !!st.pickItem(5, 5);
    it.setConfig(Object.assign({}, it.cfg, { layer: 'back', gap: '' }));
    out.pickedBack = !!st.pickItem(5, 5);
  }
  out.open = open;
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
