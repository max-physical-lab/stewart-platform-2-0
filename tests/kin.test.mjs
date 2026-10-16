// Kinematics against the rig extracted from the real STEP (run `npm run build`
// first). Checks closure, joint coincidence and branch continuity.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { apply, norm, sub } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';

const rig = JSON.parse(readFileSync(new URL('../web/assets/rig.json', import.meta.url)));
const dist = (a, b) => norm(sub(a, b));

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
      // lower U-joint center: crank, crank_yoke and rod agree
      assert.ok(dist(apply(crank, g.lower), apply(rod, g.lower)) < 1e-3);
      assert.ok(dist(apply(yoke, g.lower), apply(rod, g.lower)) < 1e-3);
      // upper spherical center: rod, rod_yoke, fork, mount and platform agree
      const up = apply(r.Tp, g.upper);
      for (const T of [rod, rodYoke, fork, mount]) assert.ok(dist(apply(T, g.upper), up) < 1e-3);
      // mount body is rigidly on the platform (orientation included)
      const probe = [g.upper[0] + 50, g.upper[1], g.upper[2]];
      assert.ok(dist(apply(mount, probe), apply(r.Tp, probe)) < 1e-3);
    });
  }
});

test('sweep is continuous except the upper gimbal spin (Rr, R3)', () => {
  // Rr ∥ R3 at home is a true gimbal lock: crossing it spins the fork about
  // the rod, so q[3] and q[5] may jump (in opposite directions); every other
  // joint, including the actuated crank, must move smoothly.
  const P = makePlatform(rig);
  let prev = null;
  for (let t = -10; t <= 10; t += 0.05) {
    const r = P.solve([t, -t / 2, t / 3, t / 2, -t / 3, t / 2]);
    assert.ok(r.ok);
    const q = r.legs.map((l) => l.q);
    if (prev) q.forEach((qq, i) => [0, 1, 2, 4].forEach((k) => {
      const d = Math.abs(Math.atan2(Math.sin(qq[k] - prev[i][k]), Math.cos(qq[k] - prev[i][k])));
      assert.ok(d < 1 * Math.PI / 180, `leg ${i} joint ${k} jumped ${d}`);
    }));
    prev = q;
  }
});

test('pure heave: mirror-pair legs move by equal and opposite crank angles', () => {
  const r = makePlatform(rig).solve([0, 0, 15, 0, 0, 0]);
  const a = r.crankDeg.map(Math.abs);
  for (const x of a) assert.ok(Math.abs(x - a[0]) < 0.01); // CAD asymmetry ~1e-3°
  assert.ok(a[0] > 1);
});

test('unreachable pose fails without corrupting state', () => {
  const P = makePlatform(rig);
  const before = P.solve([0, 0, 5, 0, 0, 0]).crankDeg;
  assert.equal(P.solve([0, 0, 400, 0, 0, 0]).ok, false);
  assert.deepEqual(P.solve([0, 0, 5, 0, 0, 0]).crankDeg, before);
});
