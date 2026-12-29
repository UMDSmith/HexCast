/* Test helper (tests/test_avatar.py): how often the engine updates an avatar that has an update rate of its own, on a 144 Hz
 * screen with the stage capped at 60. Prints JSON {rate: {hz, time}} (time: the seconds its steps add up to, per second):
 *   node avatar_engine_rate.js <path to avatar_engine.js> */
'use strict';
const { load, bare } = require('./avatar_engine_harness.js');

function rate(fps) {
  const { HA, env } = load(process.argv[2]), av = bare(HA, { fps }), secs = 10;
  let n = 0, time = 0, due = 0, last = 0;
  av.model = {}; av.alpha.cur = av.alpha.to = 1;
  av._drive = (step) => { n++; time += step; };
  av._colorTick = av._lightTick = av._tickTransform = () => {};
  av.procedural = { update() {} };
  for (let i = 1; i <= 144 * secs; i++) {                  // PIXI's ticker: two or three screen frames apart, 60 a second
    const t = i / 144;
    if (t + 1e-9 < due) continue;
    due = Math.max(due + 1 / 60, t - 1 / 60);
    env.clock += t - last;
    av.update(t - last, env.clock);
    last = t;
  }
  return { hz: n / secs, time: time / secs };
}
console.log(JSON.stringify({ 20: rate(20), 30: rate(30), 60: rate(60) }));
