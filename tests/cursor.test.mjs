// The steered target (web/motion/cursor.js) and the coupled ranges
// (web/motion/ranges.js), on an immediate scheduler (run `npm run assets` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { makeCursor } from '../web/motion/cursor.js';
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
const ALL = [0, 1, 2, 3, 4, 5].flatMap((axis) => [[axis, -1], [axis, 1]]);

test('the cursor stops where one walk from home stops, showing only feasible states on the way', async () => {
  const seen = [], cur = makeCursor(space, { onMove: (s) => seen.push(s), ...sched });
  const want = [0, -60, 0, 0, 0, 0], end = await cur.goto(want);
  const one = space.segment(space.platform(), want);
  assert.ok(end.stop && end.stop.type === one.stop.type, `${end.stop?.type} vs ${one.stop?.type}`);
  end.pose.forEach((x, k) => assert.ok(Math.abs(x - one.pose[k]) <= 2 * TOL[k], `${end.pose} vs ${one.pose}`));
  assert.ok(seen.length > 3 && seen.every(feasible));
  assert.ok(seen.slice(0, -1).every((s) => s.stop === null)); // only the last hop is held short
});

test('a new target takes over after the hop under way: the cursor ends there, feasible all the way', async () => {
  const B = [10, 5, 15, 2, -3, 5], seen = [];
  let before = null, second = null;
  const cur = makeCursor(space, { ...sched, onMove: (s) => {
    seen.push(s);
    if (!second) { before = s.pose[1]; second = cur.goto(B); } // at the end of the first hop
  } });
  const end = await cur.goto([0, -60, 0, 0, 0, 0]);
  assert.deepEqual(await second, end); // both settle together
  assert.equal(end.stop, null);
  end.pose.forEach((x, k) => assert.ok(Math.abs(x - B[k]) < 1e-9));
  assert.ok(seen.every(feasible));
  // from there on the line runs to B: y never goes below where the first hop ended
  assert.ok(before < 0 && seen.every((s) => s.pose[1] >= before - 1e-9), `${before}: ${seen.map((s) => s.pose[1].toFixed(2))}`);
});

test('mid-hop the cursor still reads as its last state; a walk that throws rejects and leaves it there', async () => {
  const cur = makeCursor(space, { budget: 0, yieldTo: (f) => setImmediate(f) }); // yield at every probe
  const done = cur.goto([0, -30, 0, 0, 0, 0]);
  let mid = 0;
  while (cur.busy()) {
    await new Promise((r) => setImmediate(r));
    const p = cur.platform().last(), s = cur.state().pose;
    assert.deepEqual(p, s);
    if (cur.busy()) mid++;
  }
  await done;
  assert.ok(mid > 3, `${mid} looks while walking`);

  let n = 0;
  const flaky = { ...space, walk: (P, to) => { if (++n === 2) throw new Error('boom'); return space.walk(P, to); } };
  const bad = makeCursor(flaky, sched);
  await assert.rejects(bad.goto([0, -30, 0, 0, 0, 0]), /boom/);
  assert.equal(n, 2);
  assert.deepEqual(bad.platform().last(), bad.state().pose);
  assert.ok(bad.state().pose[1] < 0 && feasible(bad.state()));
});

test('ranges: every kinematic end first, then the meshes in order; a cancel ends the run at once', async () => {
  const events = [];
  let cancelled = false, after = 0;
  const R = makeRanges(space, { ...sched, onProgress: () => { after += cancelled; }, onEnd: (e) => {
    after += cancelled;
    events.push(e);
    if (e.pass === 'certify') { cancelled = true; R.cancel(); }
  } });
  await R.update(space.platform(), [[1, -1], [1, 1]]);
  assert.equal(after, 0);
  const kin = events.filter((e) => e.pass === 'kinematic'), mesh = events.filter((e) => e.pass !== 'kinematic');
  assert.deepEqual(kin.map((e) => [e.axis, e.sign]), ALL);
  assert.deepEqual(mesh.map((e) => [e.axis, e.sign, e.pass]), [[1, -1, 'scan'], [1, -1, 'certify']]);
  let last = null;
  for (const y of space.slice(space.platform(), 1, -1)) if ('value' in y) last = y;
  assert.equal(mesh[1].value, last.value);
  assert.ok(mesh[1].value > -50 && mesh[1].value < -40 && /rod_yoke/.test(mesh[1].stop.a), JSON.stringify(mesh[1]));
});

test('ranges: an update from inside a callback ends the older run before its next event', async () => {
  const log = [];
  let second = null;
  const R = makeRanges(space, { ...sched, onEnd: (e) => {
    log.push(e);
    if (!second && log.length === 3) second = R.update(space.platform(), [[3, 1]]);
    else if (e.pass === 'scan') R.cancel();
  } });
  await R.update(space.platform(), [[1, -1]]);
  await second;
  const kin = log.slice(3).filter((e) => e.pass === 'kinematic'), mesh = log.filter((e) => e.pass !== 'kinematic');
  assert.deepEqual(kin.map((e) => [e.axis, e.sign]), ALL); // the newer run's, and nothing of the older
  assert.deepEqual(mesh.map((e) => [e.axis, e.sign, e.pass]), [[3, 1, 'scan']]);
});
