// Kinematics against the rig extracted from the real STEP (run `npm run build`
// first). Checks closure, joint coincidence, branch continuity and failure
// handling.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { apply, compose, mv3, norm, sub } from '../web/kin/math.js';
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

test('home: level plate with every crank at its CAD angle', () => {
  const r = makePlatform(rig).solve([0, 0, 0, 0, 0, 0]);
  assert.ok(r.ok);
  for (const c of r.crankDeg) assert.ok(Math.abs(c) < 1e-6);
  assert.deepEqual(r.plate.t, rig.platform.home.t);
});

test('closure: joint centers coincide and mounts stay bolted to the plate', () => {
  const P = makePlatform(rig);
  for (const pose of poses(40)) {
    const r = P.solve(pose);
    assert.ok(r.ok, `unsolved ${pose}`);
    r.legs.forEach((leg, i) => {
      const g = rig.legs[i];
      const [crank, yoke, rod, rodYoke, fork, mount] = leg.bodies;
      for (const T of [crank, yoke]) assert.ok(dist(apply(T, g.lower), apply(rod, g.lower)) < 1e-6);
      const up = apply(r.mounts[i], g.upper);
      for (const T of [rod, rodYoke, fork, mount]) assert.ok(dist(apply(T, g.upper), up) < 1e-6);
      // mount body = bolted pose (orientation included) ...
      const probe = [g.upper[0] + 50, g.upper[1], g.upper[2]];
      assert.ok(dist(apply(mount, probe), apply(r.mounts[i], probe)) < 1e-3);
      // ... whose bearing axis R3 is the plate normal
      const n = mv3(r.mounts[i].R, g.joints[5].dir), z = mv3(r.plate.R, [0, 0, 1]);
      assert.ok(dist(n, z) < 1e-9);
    });
  }
});

// Sweep a path: no IK branch flip on any joint. Rates rise smoothly near the
// reach boundary (~1.2°/step at the ends here), a flip jumps tens of degrees.
const FLIP_DEG = 5;
function sweep(path, steps) {
  const P = makePlatform(rig);
  let prev = null;
  for (let k = 0; k <= steps; k++) {
    const r = P.solve(path(-1 + (2 * k) / steps));
    assert.ok(r.ok, `unsolved at step ${k}: ${path(-1 + (2 * k) / steps)}`);
    const q = r.legs.map((l) => l.q);
    if (prev) q.forEach((qq, i) => qq.forEach((x, j) => {
      const d = wrapAbs(x - prev[i][j]);
      assert.ok(d < FLIP_DEG * Math.PI / 180, `leg ${i} joint ${j} jumped ${d} rad at step ${k}`);
    }));
    prev = q;
  }
}

test('wide sweep is continuous (no gimbal lock once mounts are bolted)', () => {
  // ends far outside the task workspace (normalized radius ~1.7), inside the
  // built plate's kinematic reach
  sweep((t) => [22 * t, -18 * t, 18 * t, 9 * t, -7 * t, 13 * t], 1000);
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
  const r = P.solve([120, 0, 0, 0, 0, 0]); // the built plate: leg 2 out of reach
  assert.equal(r.ok, false);
  assert.deepEqual(r.legs.map((l) => l.ok), [true, true, false, true, true, true]);
  assert.deepEqual(r.crankDeg, before);
  assert.deepEqual(P.solve([0, 0, 5, 0, 0, 0]).crankDeg, before);
});

test('a failure partway through subdivision rolls back and names the failed legs', () => {
  // Search (seeded) for a target that closes when solved from home but not on
  // the way from `start`: the walk must fail mid-path and leave no trace.
  let x = 3;
  const rnd = (a) => ((x = (x * 16807) % 2147483647) / 2147483647 * 2 - 1) * a;
  const pose = (k) => [rnd(40 * k), rnd(40 * k), rnd(45 * k), rnd(15 * k), rnd(15 * k), rnd(45 * k)];
  for (let n = 0; n < 400; n++) {
    const start = pose(1), target = pose(1.2);
    const P = makePlatform(rig), Q = makePlatform(rig);
    const before = P.solve(start);
    if (!before.ok || !Q.solve(target).ok) continue;
    const r = P.solve(target);
    if (r.ok) continue;
    assert.ok(r.legs.some((l) => !l.ok), 'ok=false must name at least one failed leg');
    assert.deepEqual(r.crankDeg, before.crankDeg);
    assert.deepEqual(P.last(), start);
    return;
  }
  assert.fail('no mid-path failure found in 400 seeded trials');
});

test('a leg keeps its crank branch by name; the other one nearer is a flip', () => {
  const P = makePlatform(rig), r = P.solve([10, -5, 12, 3, -2, 6]);
  const leg = P.legs[2], Tt = compose(r.Tp, P.mounts[2]);
  const mine = leg.solveQ(Tt, r.legs[2].q, null), other = leg.solveQ(Tt, r.legs[2].q, -mine.branch);
  assert.ok(mine.ok && other.ok && !mine.flip && other.flip);
  assert.ok(wrapAbs(mine.q[0] - other.q[0]) > 1e-3);
  // from the other branch's angle, the named branch still answers, as a flip
  const back = leg.solveQ(Tt, other.q, mine.branch);
  assert.ok(back.flip && wrapAbs(back.q[0] - mine.q[0]) < 1e-12);
  // the platform tracks each leg's home branch, by name, for good
  assert.equal(P.branches()[2], mine.branch);
  assert.ok(P.branches().every((b) => b === 1 || b === -1), `${P.branches()}`);
});
