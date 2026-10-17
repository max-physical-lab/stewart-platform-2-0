// The steered target (web/motion/cursor.js) and the coupled ranges
// (web/motion/ranges.js), on an immediate scheduler (run `npm run assets` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { HOP, makeCursor } from '../web/motion/cursor.js';
import { CLEAR } from '../web/motion/kinematic.js';
import { makeRanges } from '../web/motion/ranges.js';
import { makeSpace, TOL } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const C = makeCollider(scene);
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const limits = makeLimits(file, scene.rig, { catalog: scene.catalog });
const space = makeSpace({ rig: scene.rig, collider: C, limits });
let clock = 0;
const sched = { yieldTo: (f) => f(), now: () => (clock += 1) }; // every look at the clock "takes" 1 ms
const feasible = (s) => C.probe(s.st, { margin: CLEAR, limits }) === null;

test('the cursor stops where one walk from home stops, showing only feasible states on the way', async () => {
  const seen = [], cur = makeCursor(space, { onMove: (s) => seen.push(s), ...sched });
  const want = [0, -60, 0, 0, 0, 0], end = await cur.goto(want);
  const one = space.segment(space.platform(), want);
  assert.ok(end.stop && end.stop.type === one.stop.type, `${end.stop?.type} vs ${one.stop?.type}`);
  end.pose.forEach((x, k) => assert.ok(Math.abs(x - one.pose[k]) <= 2 * TOL[k], `${end.pose} vs ${one.pose}`));
  assert.ok(seen.length > 3 && seen.every(feasible));
  assert.ok(seen.slice(0, -1).every((s) => s.stop === null)); // only the last hop is held short
});

test('a new target takes over mid-walk: the cursor ends there, feasible all the way', async () => {
  const seen = [], cur = makeCursor(space, { onMove: (s) => seen.push(s), ...sched });
  const first = cur.goto([0, -60, 0, 0, 0, 0]);
  const before = cur.state().pose[1]; // the last finished hop when the new target arrives
  const end = await cur.goto([10, 5, 15, 2, -3, 5]);
  assert.deepEqual(await first, end); // both settle together
  assert.equal(end.stop, null);
  end.pose.forEach((x, k) => assert.ok(Math.abs(x - [10, 5, 15, 2, -3, 5][k]) < 1e-9));
  assert.ok(seen.every(feasible));
  // the hop under way finishes, then the new target rules: one hop past `before` at most
  assert.ok(before < 0 && seen.every((s) => s.pose[1] >= before - HOP[1] - 1e-9), `${before}: ${seen.map((s) => s.pose[1].toFixed(2))}`);
});

test('ranges: every kinematic end first, then certified ends equal to slice, until cancelled', async () => {
  const events = [];
  const R = makeRanges(space, { ...sched, onEnd: (e) => {
    events.push(e);
    if (e.pass === 'certify') R.cancel();
  } });
  await R.update(space.platform(), [[1, -1]]);
  const kin = events.filter((e) => e.pass === 'kinematic'), cert = events.filter((e) => e.pass === 'certify');
  assert.equal(kin.length, 12);
  assert.equal(cert.length, 1);
  assert.ok(events.indexOf(cert[0]) > events.indexOf(kin[11]));
  let last = null;
  for (const y of space.slice(space.platform(), 1, -1)) if ('value' in y) last = y;
  assert.equal(cert[0].value, last.value);
  assert.ok(cert[0].value > -50 && cert[0].value < -40 && /rod_yoke/.test(cert[0].stop.a), JSON.stringify(cert[0]));
});
