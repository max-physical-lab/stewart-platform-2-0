// Home (web/motion/home.js): the base with the widest tilt cone, and the one
// npm run space recorded (run `npm run assets` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeLimits } from '../web/collide/limits.js';
import { best, DIRECTIONS, tilt, TIE } from '../web/motion/home.js';
import { makeSpace } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const asset = (f) => JSON.parse(readFileSync(new URL(`../web/assets/${f}`, import.meta.url)));
const limits = makeLimits(asset('joint_limits.json'), scene.rig, { catalog: scene.catalog });
const kin = makeSpace({ rig: scene.rig, limits }); // IK and the tables: ms per cone
const run = (g) => { let r = g.next(); while (!r.done) r = g.next(); return r.value; };

test('the tilt cone at zero is the R1 stops; it widens with z0 up to reach', () => {
  const rows = [0, 15, 35, 50].map((z0) => run(tilt(kin, kin.platform(), z0)));
  const [zero, , mid, high] = rows;
  assert.ok(Math.abs(zero.cone - 10.3) < 0.1 && zero.worst.stop.joint === 'R1', JSON.stringify(zero.worst));
  assert.ok(mid.cone > 25 && mid.cone > zero.cone * 2.5, `${mid.cone}`);
  assert.equal(high.worst.stop.type, 'reach');
  assert.equal(zero.reach.length, DIRECTIONS);
  assert.ok(zero.reach.every((t) => t >= zero.cone));
  assert.equal(best(rows).z0, 35);
});

test('best: the widest cone, the largest area among cones within TIE of it', () => {
  const r = (z0, cone, area) => ({ z0, cone, area });
  assert.equal(best([r(0, 18, 9), r(1, 18 + TIE * 2, 1)]).z0, 1);
  assert.equal(best([r(0, 18, 9), r(1, 18 + TIE / 2, 1)]).z0, 0);
  assert.equal(best([{ z0: -5, stop: { type: 'joint' } }, r(0, 1, 1)]).z0, 0);
  assert.throws(() => best([{ z0: 0, stop: { type: 'reach' } }]), /no base/);
});

test('motion_space.json: home is (0, 0, z0) with the widest certified cone it measured', () => {
  const { home } = asset('motion_space.json');
  assert.ok(home, 'motion_space.json has no home: run `npm run space`');
  assert.deepEqual(home.pose.filter((_, k) => k !== 2), [0, 0, 0, 0, 0]);
  const bases = home.bases.filter((b) => !b.stop);
  assert.ok(bases.length >= 10 && bases.some((b) => b.z0 === home.pose[2]));
  assert.equal(best(bases).z0, home.pose[2]);
  // certified ⊆ kinematic: the meshes and the error only narrow the cone
  for (const b of bases.filter((_, i) => i % 3 === 0)) {
    assert.ok(b.cone <= run(tilt(kin, kin.platform(), b.z0)).cone + 1e-6, `z0 ${b.z0}`);
  }
});

test('tilt leaves P at its base, also when abandoned; an unreachable base says why', () => {
  const base = [0, 0, 30, 0, 0, 0];
  const P = kin.platform();
  run(tilt(kin, P, 30, { directions: 6 }));
  assert.deepEqual(P.last(), base);
  const Q = kin.platform(), g = tilt(kin, Q, 30); // kinematic: one yield per direction
  for (let n = 0; n < 5; n++) assert.equal(g.next().done, false);
  assert.notDeepEqual(Q.last(), base); // at direction 4's end
  g.return();
  assert.deepEqual(Q.last(), base);
  const far = run(tilt(kin, kin.platform(), 200));
  assert.equal(far.stop.type, 'reach');
  assert.equal(far.cone, undefined);
});
