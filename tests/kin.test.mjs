// Kinematics against the rig extracted from the real STEP (run `npm run build`
// first). Checks closure, joint coincidence, branch continuity and failure
// handling.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { apply, norm, sub } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';

const rig = JSON.parse(readFileSync(new URL('../web/assets/rig.json', import.meta.url)));
const dist = (a, b) => norm(sub(a, b));
const wrapAbs = (x) => Math.abs(Math.atan2(Math.sin(x), Math.cos(x)));

// Deterministic pseudo-random poses inside a modest workspace.
function* poses(n, seed = 7) {
  let s = seed;
  const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647) * 2 - 1;
  for (let i = 0; i < n; i++) {
    yield [10 * rnd(), 10 * rnd(), 10 * rnd(), 6 * rnd(), 6 * rnd(), 8 * rnd()];
  }
}

test('home pose is the CAD pose: all joints zero', () => {
  const r = makePlatform(rig).solve([0, 0, 0, 0, 0, 0]);
  assert.ok(r.ok);
  for (const leg of r.legs) for (const q of leg.q) assert.ok(Math.abs(q) < 1e-9);
});

test('closure: every joint center coincides on both adjacent bodies', () => {
  const P = makePlatform(rig);
  for (const pose of poses(40)) {
    const r = P.solve(pose);
    assert.ok(r.ok, `unsolved ${pose}`);
    r.legs.forEach((leg, i) => {
      const g = rig.legs[i];
      const [crank, yoke, rod, rodYoke, fork, mount] = leg.bodies;
      for (const T of [crank, yoke]) assert.ok(dist(apply(T, g.lower), apply(rod, g.lower)) < 1e-6);
      const up = apply(r.Tp, g.upper);
      for (const T of [rod, rodYoke, fork, mount]) assert.ok(dist(apply(T, g.upper), up) < 1e-6);
      // mount body is rigidly on the platform (orientation included)
      const probe = [g.upper[0] + 50, g.upper[1], g.upper[2]];
      assert.ok(dist(apply(mount, probe), apply(r.Tp, probe)) < 1e-3);
    });
  }
});

// Sweep a path; all joints but the gimbal spin pair (Rr, R3) stay smooth.
function sweep(path, steps) {
  const P = makePlatform(rig);
  let prev = null;
  for (let k = 0; k <= steps; k++) {
    const r = P.solve(path(-1 + (2 * k) / steps));
    assert.ok(r.ok, `unsolved at step ${k}: ${path(-1 + (2 * k) / steps)}`);
    const q = r.legs.map((l) => l.q);
    if (prev) q.forEach((qq, i) => [0, 1, 2, 4].forEach((j) => {
      const d = wrapAbs(qq[j] - prev[i][j]);
      assert.ok(d < Math.PI / 180, `leg ${i} joint ${j} jumped ${d} rad at step ${k}`);
    }));
    prev = q;
  }
}

test('sweep near the gimbal lock is continuous', () => {
  sweep((t) => [10 * t, -5 * t, 3 * t, 5 * t, -3 * t, 5 * t], 400);
});

test('sweep exactly through a gimbal-lock pose stays solvable', () => {
  // Leg 0's Rr ∥ R3 exactly at roll -0.08°, pitch -0.13° (numeric search).
  sweep((t) => [0, 0, 0.3 * t, -0.08, -0.13, 0], 200);
});

test('pure heave: mirror-pair legs turn equal and opposite', () => {
  const r = makePlatform(rig).solve([0, 0, 15, 0, 0, 0]);
  const [a, b, c, d, e, f] = r.crankDeg;
  for (const x of r.crankDeg) assert.ok(Math.abs(Math.abs(x) - Math.abs(a)) < 0.01);
  // legs are mirror pairs (0,1) (2,3) (4,5): opposite signs within a pair
  assert.ok(a * b < 0 && c * d < 0 && e * f < 0 && Math.abs(a) > 1);
});

test('partial failure keeps every leg on the previous state', () => {
  const P = makePlatform(rig);
  const before = P.solve([0, 0, 5, 0, 0, 0]).crankDeg;
  const r = P.solve([150, 0, 0, 0, 0, 0]); // legs 2 and 5 out of reach
  assert.equal(r.ok, false);
  assert.ok(r.legs.some((l) => l.ok), 'pose should fail only some legs');
  assert.deepEqual(r.crankDeg, before);
  assert.deepEqual(P.solve([0, 0, 5, 0, 0, 0]).crankDeg, before);
});
