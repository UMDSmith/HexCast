/* Test helper (tests/test_avatar.py): hidden avatars let go of their model, and get it back when they are needed. Runs the real
 * avatar_engine.js under node with a stage of fake avatars (a model "loads" when the test says so) and prints what happened as JSON:
 *   node avatar_engine_park.js <path to avatar_engine.js>
 * Covers: who loads when the overlay opens (shown, kept ready, a parent a shown avatar hangs from - not a hidden one), the fade-in
 * held while the model loads, a motion asked for meanwhile, parking a minute after hiding, shared pictures (unloaded only when
 * nothing holds them), and a PNGtuber's state kept across parking and what it is told while parked. */
'use strict';
const { load } = require('./avatar_engine_harness.js');

const file = process.argv[2];
const unloaded = [];
class Point { constructor(x, y) { this.x = x; this.y = y; } }
class Node {                                   // a Pixi display object, enough of one
  constructor(texture) {
    this.texture = texture; this.children = []; this.visible = true; this.alpha = 1; this.zIndex = 0; this.rotation = 0;
    this.anchor = { set() {} }; this.pivot = { set() {} }; this.position = { x: 0, y: 0, set() {} }; this.scale = { x: 1, y: 1, set() {} };
  }
  addChild(c) { this.children.push(c); } addChildAt(c) { this.children.push(c); } removeChild() {} setFromMatrix() {}
  destroy() { this.destroyed = true; }
}
const Assets = {
  load: async (k) => ({ width: 200, height: 300, source: { uid: k, pixelWidth: 200, pixelHeight: 300 } }),
  unload: async (k) => { unloaded.push(k); },
};
const { HA, env } = load(file, { PIXI: { Assets, Container: Node, Sprite: Node, Point } });
HA.assets.grace = 5;                           // ms (10 s in a browser)
const wait = (ms) => new Promise((r) => setTimeout(r, ms || 0));

// a model "loads" when the test calls done(name): it holds one picture, `tex:<model>`
const pending = {}, started = [], motions = [];
HA.Avatar.prototype._loadNow = async function (mid) {
  const seq = ++this.loadSeq;
  started.push(this.name + ':' + mid);
  await new Promise((r) => { pending[this.name] = r; });
  if (seq !== this.loadSeq) return;
  const keys = ['tex:' + mid];
  keys.forEach(HA.assets.hold);
  this._disposeModel();
  this._keys = keys;
  this.model = { update() {}, destroy() { this.destroyed = true; },
                 motion: (g, i) => { motions.push(this.name + ':' + g); return Promise.resolve(false); } };
  this.modelId = mid;
};
async function done(name) { const r = pending[name]; delete pending[name]; if (r) r(); await wait(); await wait(); }

const stage = new HA.Stage({ mount: {}, role: 'obs' });
stage.app = { ticker: {} };
stage.root = new Node();
stage.models = { m1: { ok: true }, m2: { ok: true }, m3: { ok: true }, m4: { ok: true }, p1: { ok: true, type: 'png' } };
stage.items = {};
const cfg = (name, extra) => Object.assign({ name, model: 'm1', visible: true, keep_loaded: false, x: 50, y: 50, scale: 1, rotation: 0, flip: false,
                                             idle: {}, mouth: { lipsync: false }, items: [] }, extra || {});
let avatars = [cfg('shown'), cfg('hidden', { visible: false, model: 'm3' }), cfg('ready', { visible: false, keep_loaded: true }),
               cfg('parent', { visible: false, model: 'm2' }), cfg('child', { model: 'm4', attach: { to: 'parent', layer: 'front' } }),
               cfg('nowHidden', { model: 'm1' })];
stage.live = { nowHidden: { visible: false } };          // saved as shown, hidden for now by the API: not loaded either
const out = {};
const A = (n) => stage.avatars[n];
const frames = (n, secs) => { for (let i = 0; i < n; i++) { env.clock += secs; stage._residency(env.clock); for (const k in stage.avatars) A(k).update(secs, env.clock); } };

(async () => {
  stage.setConfig({ avatars, stage: {} });
  for (const k in stage.avatars) { const a = A(k); a._drive = a._colorTick = a._lightTick = () => {}; }
  out.opened = { started: started.slice().sort(), parked: Object.keys(stage.avatars).filter((k) => A(k).parked).sort() };
  for (const k of ['shown', 'ready', 'parent', 'child']) await done(k);
  out.loaded = Object.keys(stage.avatars).filter((k) => !!A(k).model).sort();

  // shown: it loads first, and fades in once its model is there; a motion asked for meanwhile plays then
  const h = A('hidden');
  h.command({ cmd: 'visible', visible: true, fade: 0.4 });
  h.command({ cmd: 'motion', group: 'Wave', index: 0 });
  frames(10, 0.1);
  out.whileLoading = { loading: !!h.loading, parked: h.parked, alpha: h.alpha.cur, started: started.includes('hidden:m3'), motions: motions.slice() };
  await done('hidden');
  out.afterLoad = { loading: !!h.loading, motions: motions.slice() };
  frames(30, 0.1);
  out.fadedIn = +h.alpha.cur.toFixed(3);

  // hidden: let go of a minute later; the picture goes only when nothing else holds it (`ready` shows the same model as `shown`)
  A('shown').command({ cmd: 'visible', visible: false, fade: 0.1 });
  h.command({ cmd: 'visible', visible: false, fade: 0.1 });
  const sModel = A('shown').model;
  frames(10, 0.1);                                    // faded out
  frames(1, 58);
  out.after59s = { shown: A('shown').parked, hidden: h.parked };
  frames(1, 3);
  out.after62s = { shown: A('shown').parked, hidden: h.parked, modelGone: sModel.destroyed === true, shownModel: A('shown').model };
  await wait(30);
  out.unloaded1 = unloaded.slice().sort();          // m3 only: m1 is still held by `ready`

  // a parent is let go of when nothing needed hangs from it any more
  avatars = avatars.map((a) => (a.name === 'child' ? cfg('child', { model: 'm4' }) : a));
  stage.setConfig({ avatars, stage: {} });
  frames(1, 0.1); frames(1, 61);
  out.parentParked = A('parent').parked;
  await wait(30);
  out.unloaded2 = unloaded.slice().sort();

  // keep ready switched off: it goes too, and with it the last hold on m1
  avatars = avatars.map((a) => (a.name === 'ready' ? cfg('ready', { visible: false }) : a));
  stage.setConfig({ avatars, stage: {} });
  frames(1, 0.1); frames(1, 61);
  await wait(30);
  out.unloaded3 = unloaded.slice().sort();

  // shown again: it loads again
  const before = started.length;
  A('shown').command({ cmd: 'visible', visible: true });
  frames(1, 0.1);
  out.reloads = started.slice(before);
  await done('shown');

  // the shared-picture rules on their own: held twice, let go of once - stays; let go of again - goes; held again in time - stays
  unloaded.length = 0;
  HA.assets.hold('k'); HA.assets.hold('k'); HA.assets.drop('k');
  await wait(30); out.heldOnce = unloaded.includes('k');
  HA.assets.drop('k'); HA.assets.hold('k');
  await wait(30); out.heldAgainInTime = unloaded.includes('k');
  HA.assets.drop('k');
  await wait(30); out.finallyGone = unloaded.includes('k');

  // a PNGtuber: what it is told while parked waits for its pictures; the state it had comes back after parking
  const spec = { style: 'simple', default_state: 'neutral', bounce: 0, beat: 0, gravity: 1000, threshold: 0.12, hold: 0.22, snap: 0.6, mouth: 'follow',
                 breathe: false, base: '/png/', states: { neutral: { idle: 'n.png' }, happy: { idle: 'h.png' }, angry: { idle: 'a.png' } },
                 expressions: { shrug: { idle: 's.png' } } };
  const png = new HA.Avatar(stage, cfg('png', { model: 'p1', visible: false }));
  png._drive = png._colorTick = png._lightTick = () => {};
  png.parked = true;
  png.command({ cmd: 'expression', states: { happy: 'on' } });
  png.command({ cmd: 'expression', states: { shrug: 'on' } });
  out.pngQueued = { queue: png._pngQueue.length, exprs: Object.keys(png.exprs) };
  png.parked = false;
  await png._loadPng(++png.loadSeq, 'p1', { states: [] }, spec);
  png._afterLoad();
  out.pngAfterLoad = { state: png.png.state, picture: png.png.expr, queue: png._pngQueue.length };
  png.command({ cmd: 'expression', states: { angry: 'on' } });
  png._park();
  out.pngParked = { parked: png.parked, png: png.png, keep: png._pngKeep && [png._pngKeep.state, png._pngKeep.expr] };
  png.parked = false;
  await png._loadPng(++png.loadSeq, 'p1', { states: [] }, spec);
  out.pngBack = { state: png.png.state, picture: png.png.expr };

  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
