/* Test helper (tests/test_avatar.py): things thrown at an avatar. Runs the real avatar_engine.js under node and prints JSON:
 *   knock   - a hit's push on the head through the model's own mappings: how far it goes, that it comes back, the flinch
 *   owned   - the same hit while an idle animation is moving the head: it shows on top of the animation, and nothing piles up
 *   throw   - a throw of three: each flies in from the left to the head, says `throw_hit` once, knocks, and is gone
 *   drop    - feathers and bricks let go above the avatar: each lands on the head and shoulders once, slides off and is gone
 *   node avatar_engine_throw.js <path to avatar_engine.js> */
'use strict';
const { load, bare, attach, rig, STD } = require('./avatar_engine_harness.js');

const file = process.argv[2];
const STILL = { blink: false, breath: false, sway: 0, gaze: 0, speech_motion: 0 };

function knock(mirrored) {
  const r = rig(file, STD, STILL);
  if (mirrored) { r.av.node.position = { x: 0, y: 0 }; r.av.node.scale = { x: -1, y: 1 }; r.av.node.rotation = 0; }
  for (let i = 0; i < 30; i++) r.step();
  const rest = { x: r.val('ParamAngleX'), eye: r.val('ParamEyeLOpen') };
  r.av._knock(1, 0, 1, true, r.env.clock);                    // something going right hits it
  let far = 0, back = 0, eye = 1;
  for (let i = 0; i < 150; i++) {
    r.step();
    const x = r.val('ParamAngleX');
    if (Math.abs(x) > Math.abs(far)) far = x;
    if (far > 0 ? x < back : x > back) back = x;
    eye = Math.min(eye, r.val('ParamEyeLOpen'));
  }
  return { rest, far, back, eye, end: r.val('ParamAngleX'), eyeEnd: r.val('ParamEyeLOpen'), left: r.av.knocks.length };
}

/* an idle animation holds ParamAngleX at 6 (Cubism's order: motion -> input layer -> save -> final layer -> load) */
function owned() {
  const { HA, env } = load(file);
  const av = bare(HA, STILL);
  const vals = new Float32Array(STD.params.map((p) => p.def)), saved = new Float32Array(vals);
  const cm = { getParameterValueByIndex: (i) => vals[i], setParameterValueByIndex: (i, v) => { vals[i] = v; },
               saveParameters() { saved.set(vals); }, loadParameters() { vals.set(saved); } };
  av.P = { ids: STD.params.map((p) => p.id), index: Object.create(null), min: STD.params.map((p) => p.min), max: STD.params.map((p) => p.max), def: STD.params.map((p) => p.def) };
  STD.params.forEach((p, i) => { av.P.index[p.id] = i; });
  av.Parts = { ids: [], index: Object.create(null) };
  av.model = { internalModel: { coreModel: cm, motionManager: { state: { currentGroup: 'Idle', currentIndex: 0, currentPriority: 1 }, stopAllMotions() {} } } };
  av.kind = 'live2d'; av.mset = { mappings: STD.mappings }; av.partCurves = []; av.restPartOpacity = null;
  av._compile();
  av._hookLoad(cm);
  const X = av.P.index.ParamAngleX;
  av.motionKey = 'Idle#0';
  av.own[X] = { w: 0, to: 1 };
  function frame(playing) {
    env.clock += 1 / 60;
    av._drive(1 / 60, env.clock);
    if (playing) cm.setParameterValueByIndex(X, 6);
    av._inputLayer(cm);
    cm.saveParameters();
    av._finalLayer(cm);
    const seen = vals[X];
    cm.loadParameters();
    return seen;
  }
  for (let i = 0; i < 60; i++) frame(true);
  const before = frame(true);
  av._knock(1, 0, 1, true, env.clock);
  let far = before, low = before;
  for (let i = 0; i < 150; i++) { const s = frame(true); far = Math.max(far, s); low = Math.min(low, s); }
  const after = frame(true);
  av._knock(1, 0, 3, true, env.clock);                        // a hard one, and the animation stops in the middle of it
  for (let i = 0; i < 4; i++) frame(true);
  let peak = 0;
  for (let i = 0; i < 200; i++) peak = Math.max(peak, Math.abs(frame(false)));
  return { before, far, low, after, peak, rest: frame(false) };
}

/* things that splat: no bounce - a mark on the head that follows it, stays `stay` seconds, and can be wiped */
async function splatted(av, env, added, events, loaded) {
  const things = { '~0': { id: '~0', ok: true, kind: 'image', url: '/t/tomato.png', splat: true },
                   '~1': { id: '~1', ok: true, kind: 'image', url: '/t/pie.png', splat: true, mark: '/throw/splats/pie.png' } };
  const run = (n) => { for (let i = 0; i < n; i++) { env.clock += 1 / 60; av._shotsTick(1 / 60, env.clock); av._marksTick(env.clock); } };
  const e0 = events.length, k0 = av.knocks.length, n0 = added.length;
  loaded.length = 0;
  av.knocks.length = 0;
  av.command({ cmd: 'throw', id: 's1', items: ['~0', '~1'], things, count: 3, interval: 0.05, seed: 11, from: 'left', sound: 'bonk', splat_sound: 'squish', stay: 4, force: 1 });
  await new Promise((r) => setTimeout(r, 5));
  run(120);
  const marks = av.marks.slice(), at = marks.map((m) => [Math.round(m.node.position.x), Math.round(m.node.position.y)]);
  av.model.getBounds = () => ({ x: 1200, y: 200, width: 200, height: 600 });     // the avatar moves: the head is at (1300, 332)
  run(2);
  const out = { hits: events.slice(e0).map((e) => [e.splat, e.sound]), knocks: av.knocks.length, shots: av.shots.length, marks: marks.length,
                drawn: marks.map((m) => m.node.children.length > 0), own: loaded.filter((u) => u === '/throw/splats/pie.png').length ? marks.filter((m) => !m.dg).length : -1,
                at, moved: marks.map((m) => [Math.round(m.node.position.x), Math.round(m.node.position.y)]) };
  run(240);                                                   // `stay` is over
  out.after = av.marks.length; out.gone = marks.every((m) => m.node.gone);
  av.model.getBounds = () => ({ x: 900, y: 200, width: 200, height: 600 });
  av.command({ cmd: 'throw', id: 's2', items: ['~0'], things, count: 2, interval: 0, seed: 4, stay: 60 });
  await new Promise((r) => setTimeout(r, 5));
  run(90);
  out.wiped = [av.marks.length];
  av.command({ cmd: 'throw', clear: 'marks' });
  out.wiped.push(av.marks.length);
  av.command({ cmd: 'throw', id: 's3', items: ['~0'], things, count: 2, interval: 0, seed: 4, stay: 60 });
  await new Promise((r) => setTimeout(r, 5));
  run(90);
  av.command({ cmd: 'throw', id: 's4', items: ['~0'], things, count: 1, seed: 4 });
  out.cleared = [av.shots.length];
  av.command({ cmd: 'throw', clear: 'all' });
  out.cleared.push(av.shots.length, av.marks.length);
  return out;
}

async function thrown() {
  const loaded = [];
  class Sprite { constructor(t) { this.texture = t; this.anchor = { set() {} }; this.scale = { set() {} }; } destroy() {} }
  class Container {
    constructor() { this.children = []; this.position = { x: 0, y: 0, set(x, y) { this.x = x; this.y = y; } }; this.scale = { x: 1, y: 1, set() {} }; this.rotation = 0; }
    addChild(c) { this.children.push(c); } destroy() { this.gone = true; }
  }
  class Graphics {
    constructor() { this.ops = []; const self = this;
      for (const k of ['moveTo', 'quadraticCurveTo', 'closePath', 'fill', 'stroke', 'circle', 'ellipse', 'roundRect', 'clear']) this[k] = function () { self.ops.push(k); return self; }; }
    destroy() {}
  }
  const { HA, env } = load(file, { PIXI: { Sprite, Container, Graphics, Assets: { load: async (u) => { loaded.push(u); return { height: 64 }; } } } });
  const av = bare(HA, STILL);
  attach(av, STD);
  const events = [], added = [];
  av.stage.emit = (ev, data) => { if (ev === 'event') events.push(Object.assign({ at: env.clock }, data)); };
  av.stage.root = { addChild(n) { added.push(n); }, position: { x: 0, y: 0 } };
  av.stage.scale = 1;
  av.stage.items = { rock: { id: 'rock', ok: true, kind: 'image', url: '/rock.png' }, doll: { id: 'doll', ok: true, kind: 'live2d', url: '/d.model3.json' } };
  av.model.getBounds = () => ({ x: 900, y: 200, width: 200, height: 600 });      // the head: (1000, 332)
  const t0 = env.clock;
  av.command({ cmd: 'throw', id: 't1', items: ['rock', 'doll', 'gone'], count: 3, interval: 0.1, size: 0.4, force: 1, speed: 1,
               from: 'left', at: '', sound: 'bonk', seed: 5, flinch: true });
  const made = av.shots.length;
  await new Promise((r) => setTimeout(r, 5));                 // (the pictures "load")
  const hitAt = [], firstSeen = [];
  let knocks = 0;
  for (let i = 0; i < 300; i++) {
    env.clock += 1 / 60;
    const before = av.knocks.length;
    av._shotsTick(1 / 60, env.clock);
    if (av.knocks.length > before) { knocks += av.knocks.length - before; hitAt.push(added.map((n) => [Math.round(n.position.x), Math.round(n.position.y)])[knocks - 1]); }
    if (i === 3) firstSeen.push(added[0].visible, Math.round(added[0].position.x) < 0, added[1].visible);
  }
  av.command({ cmd: 'throw', id: 't2', items: ['doll'], count: 5, seed: 1 });   // nothing that can be thrown: nothing happens
  const left = av.shots.length, nodes = added.length, gone = added.every((n) => n.gone);
  loaded.length = 0;                                          // `things`: pictures by URL, not of the item library (the Throw plugin's)
  av.command({ cmd: 'throw', id: 't3', items: ['~0'], things: { '~0': { id: '~0', ok: true, kind: 'image', url: '/throw/objects/pie.png' } }, count: 2, seed: 3 });
  const byUrl = av.shots.length - left;
  await new Promise((r) => setTimeout(r, 5));
  av._clearShots();
  const mine = events.slice(), urls = loaded.slice(), dirs = av.knocks.map((k) => [+k.x.toFixed(2), k.y > 0]);
  const splat = await splatted(av, env, added, events, loaded);
  const e1 = events.length;                                   // a thing with a size and a hit sound of its own
  av.command({ cmd: 'throw', id: 'o1', items: ['~0', '~1'], count: 6, interval: 0, size: 0.4, seed: 9, sound: 'bonk',
               things: { '~0': { id: '~0', ok: true, kind: 'image', url: '/t/anvil.png', scale: 2, sound: 'clonk' },
                         '~1': { id: '~1', ok: true, kind: 'image', url: '/t/coin.png' } } });
  const own = { sizes: {}, sounds: {} };
  av.shots.forEach((s) => { own.sizes[s.item] = Math.round(s.h); });
  await new Promise((r) => setTimeout(r, 5));
  for (let i = 0; i < 120; i++) { env.clock += 1 / 60; av._shotsTick(1 / 60, env.clock); }
  events.slice(e1).forEach((e) => { own.sounds[e.item] = e.sound; });
  av._clearShots();
  return { splat, own, made, items: left, byUrl, urls, events: mine.map((e) => ({ event: e.event, n: e.n, id: e.id, item: e.item, sound: e.sound, after: +(e.at - t0).toFixed(2) })),
           knocks, dirs, hitAt, firstSeen, gone, nodes };
}

/* a drop: things are let go above the avatar over `seconds`, fall at their own pace, land on its head and shoulders (a
   convex shape made from its bounds), slide round it and fall past */
async function dropped() {
  class Sprite { constructor(t) { this.texture = t; this.anchor = { set() {} }; this.scale = { set() {} }; } destroy() {} }
  class Container {
    constructor() { this.children = []; this.position = { x: 0, y: 0, set(x, y) { this.x = x; this.y = y; } }; this.scale = { x: 1, y: 1, set() {} }; this.rotation = 0; }
    addChild(c) { this.children.push(c); } destroy() { this.gone = true; }
  }
  const { HA, env } = load(file, { PIXI: { Sprite, Container, Graphics: Container, Assets: { load: async () => ({ height: 64 }) } } });
  const av = bare(HA, STILL);
  attach(av, STD);
  const events = [];
  av.stage.emit = (ev, data) => { if (ev === 'event') events.push(Object.assign({ at: env.clock }, data)); };
  av.stage.root = { addChild() {}, position: { x: 0, y: 0 } };
  av.stage.scale = 1;
  av.stage.items = {};
  av.model.getBounds = () => ({ x: 760, y: 300, width: 400, height: 780 });
  const things = { '~0': { id: '~0', ok: true, kind: 'image', url: '/t/feather.png', fall: 0.25 },
                   '~1': { id: '~1', ok: true, kind: 'image', url: '/t/brick.png', fall: 2.2 } };
  av.knocks.length = 0;
  av.command({ cmd: 'throw', id: 'd1', mode: 'drop', seconds: 0.5, items: ['~0', '~1'], things, count: 10, size: 0.3, force: 1, seed: 21, sound: 'bonk' });
  await new Promise((r) => setTimeout(r, 5));
  const shots = av.shots.slice(), poly = av._dropShape(env.clock);
  const born = {}, lands = {}, x0 = {}, xEnd = {};
  let deepest = -Infinity, inside = 0, frames = 0;
  for (let i = 0; i < 60 * 25 && av.shots.length; i++) {
    env.clock += 1 / 60; frames++;
    const before = events.length;
    av._shotsTick(1 / 60, env.clock);
    for (const s of shots) {
      if (s.state !== 'drop') continue;
      if (born[s.i] == null) { born[s.i] = s.tDrop; x0[s.i] = s.pos.x; }
      if (!s.dead) { const c = HA.touchOf(s.pos.x, s.pos.y, poly); deepest = Math.max(deepest, s.rr - c.d); if (c.d < 0) inside++; xEnd[s.i] = s.pos.x; }
    }
    for (const e of events.slice(before)) lands[e.n] = env.clock;
  }
  const by = { '~0': [], '~1': [] };
  shots.forEach((s) => { if (lands[s.i] != null) by[s.item].push(lands[s.i] - born[s.i]); });
  const mean = (a) => a.reduce((x, y) => x + y, 0) / (a.length || 1);
  const head = poly.reduce((m, p) => Math.min(m, p[1]), Infinity);
  return { made: shots.length, landed: Object.keys(lands).length, hits: events.map((e) => [e.event, e.item, e.sound, e.splat]),
           once: events.length === new Set(events.map((e) => e.n)).size, gone: av.shots.length === 0, seconds: +(frames / 60).toFixed(1),
           feather: +mean(by['~0']).toFixed(2), brick: +mean(by['~1']).toFixed(2), counts: [by['~0'].length, by['~1'].length],
           knocks: shots.filter((s) => lands[s.i] != null).length === av.knocks.length,
           nudge: { feather: Math.max(...av.knocks.filter((k, n) => events[n].item === '~0').map((k) => k.a)), brick: Math.max(...av.knocks.filter((k, n) => events[n].item === '~1').map((k) => k.a)) },
           flinch: av.knocks.some((k) => k.flinch), deepest: +deepest.toFixed(2), inside, headTop: Math.round(head),
           slid: shots.filter((s) => lands[s.i] != null).every((s) => Math.abs(xEnd[s.i] - 960) > 120) };
}

(async () => {
  console.log(JSON.stringify({ knock: knock(false), mirrored: knock(true), owned: owned(), throw: await thrown(), drop: await dropped() }));
})().catch((e) => { console.error(e); process.exit(1); });
