// The operational error (web/motion/error.js, web/collide/drift.js): its
// first-order bounds hold on sampled poses of the ball, and the machine's
// space is the design's shrunk by them (run `npm run assets` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Matrix4, Vector3 } from 'three';
import { makeDrift, sigma } from '../web/collide/drift.js';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { DEG, eulerOf, mul3, mv3, norm, poseT, rot, rotDist, sub } from '../web/kin/math.js';
import { poseState } from '../web/kin/placement.js';
import { ERR, slack } from '../web/motion/error.js';
import { CLEAR } from '../web/motion/kinematic.js';
import { makeSpace, TOL } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const { rig } = scene;
const C = makeCollider(scene);
const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))), rig, { catalog: scene.catalog });
const design = makeSpace({ rig, collider: C, limits }), machine = makeSpace({ rig, collider: C, limits, err: ERR });
let s = 7;
const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647) * 2 - 1;
const unit = () => { const v = [rnd(), rnd(), rnd()]; return v.map((x) => x / norm(v)); };

// A pose of the error ball around `pose`: λ of it a translation, the rest a rotation about the center.
function inBall(pose) {
  const u = () => (rnd() + 1) / 2; // seeded, in [0, 1)
  const lam = u() < 0.3 ? Math.round(u()) : u(), d = unit(), w = unit();
  const R = mul3(rot(w, ((1 - lam) * ERR.e) / ERR.rho), poseT(pose, rig.platform.center).R);
  return [...pose.slice(0, 3).map((x, k) => x + lam * ERR.e * d[k]), ...eulerOf(R)];
}
const BASES = [[0, 0, 0, 0, 0, 0], [0, -15, 0, 0, 0, 0], [10, -5, 20, 3, -4, 8], [0, 0, 30, -12, 6, 0]];

test('σ is the largest singular value; the extremes are e and e/rho away', () => {
  assert.equal(sigma([[1.5, 0, 0], [0, 1.5, 0], [0, 0, 1.5]]), 1.5);
  assert.ok(Math.abs(sigma([[1, 0, 0], [1, 0, 0], [1, 0, 0]]) - Math.sqrt(3)) < 1e-12);
  const P = machine.platform();
  machine.segment(P, BASES[2]);
  const { ext } = slack(P, ERR), T0 = poseT(P.last(), rig.platform.center);
  ext.forEach((r, k) => {
    const c = (T) => mv3(T.R, [0, 0, 0]).map((x, i) => x + T.t[i] + mv3(T.R, rig.platform.center)[i]);
    const moved = norm(sub(c(r.Tp), c(T0))), turned = rotDist(r.Tp.R, T0.R);
    if (k % 6 < 3) assert.ok(Math.abs(moved - ERR.e) < 1e-9 && turned < 1e-12, `${k}: ${moved}, ${turned}`);
    else assert.ok(moved < 1e-9 && Math.abs(turned - ERR.e / ERR.rho) < 1e-12, `${k}: ${moved}, ${turned}`);
  });
});

test('joint slack bounds every joint over sampled poses of the ball (first order)', () => {
  for (const base of BASES) {
    const P = machine.platform();
    assert.equal(machine.segment(P, base, { meshes: false }).stop, null);
    const { dq } = slack(P, ERR), q0 = P.lastQ(), s0 = P.save();
    for (let n = 0; n < 200; n++) {
      P.restore(s0);
      const r = P.solve(inBall(base));
      assert.ok(r.ok);
      r.legs.forEach((l, i) => l.q.forEach((q, j) => {
        const d = Math.abs(Math.atan2(Math.sin(q - q0[i][j]), Math.cos(q - q0[i][j])));
        assert.ok(d <= dq[i][j] * 1.05 + 1e-4, `${base} leg ${i} joint ${j}: ${d / DEG}° > ${dq[i][j] / DEG}°`);
      }));
    }
  }
});

// Mesh distance of parts i and k at a placement state (up to `max` mm;
// Infinity beyond), and the unit vector from i's closest point to k's in
// i's CAD frame.
const placed = (st, p) => { const T = st.place.get(p.id); if (!T) throw new Error(`no placement for ${p.name}`); return T; };
function closest(st, i, k, max) {
  const M = (p) => { const { R, t } = placed(st, p);
    return new Matrix4().set(R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1).multiply(p.F); };
  const A = C.parts[i], B = C.parts[k], MA = M(A), MB = M(B), rel = MA.clone().invert().multiply(MB), a = {}, b = {};
  if (!A.geometry.boundsTree.closestPointToGeometry(B.geometry, rel, a, b, 0, max)) return { d: Infinity };
  const w = new Vector3().copy(b.point).applyMatrix4(MB).sub(new Vector3().copy(a.point).applyMatrix4(MA)).normalize();
  const { R } = placed(st, A);
  return { d: a.distance, axis: [0, 1, 2].map((c) => R[c] * w.x + R[3 + c] * w.y + R[6 + c] * w.z) };
}
const distance = (st, i, k, max) => closest(st, i, k, max).d;
// the mesh pairs no joint's table decides
const meshPairs = C.pairs.filter(([, , kind, joint, partner]) => kind !== 'mount-mount' && joint < 0 && !partner);

test('two parts close in over the ball by at most their bound (first order, on the meshes)', () => {
  const drift = makeDrift(rig, C.parts);
  let checked = 0, tight = 0, below = 0;
  for (const base of BASES) {
    const P = machine.platform();
    machine.segment(P, base, { meshes: false });
    const st = poseState(rig, P.solve(P.last())), { ext } = slack(P, ERR), { bound, pad } = drift(st, ext);
    // mesh pairs (not a joint's table) within 8 mm here: the ones the bound decides
    const near = meshPairs.map(([i, k]) => [i, k, distance(st, i, k, 8)]).filter(([, , d]) => d < 8);
    assert.ok(near.length >= 5, `${base}: ${near.length} near pairs`);
    const s0 = P.save();
    for (let n = 0; n < 12; n++) {
      P.restore(s0);
      const st1 = poseState(rig, P.solve(inBall(base)));
      for (const [i, k, d0] of near) {
        const closed = d0 - distance(st1, i, k, d0 + 10), b = bound(i, k, d0); // the gap d0 kept to within b
        assert.ok(closed <= b * 1.05 + 1e-3, `${C.parts[i].name} × ${C.parts[k].name} at ${base}: closed ${closed} > ${b}`);
        assert.ok(b <= pad[i] + pad[k] + 1e-9);
        below += b < pad[i] + pad[k] - 0.1;
        tight = Math.max(tight, closed / b);
        checked++;
      }
    }
  }
  // safe, and tighter than both whole parts carried in the world; blind to
  // direction, so loose (the slab below does the near pairs' work)
  assert.ok(below > checked / 4, `${below} of ${checked} below the pads`);
  console.log(`# closed at most ${tight.toFixed(2)} of the bound over ${checked} checks`);
});

test('the slab along the closest points bounds the distance at every extreme; its closure is the gap\'s', () => {
  const drift = makeDrift(rig, C.parts);
  let pairs = 0, tightPairs = 0, ratio = 0;
  for (const base of BASES) {
    const P = machine.platform();
    machine.segment(P, base, { meshes: false });
    const st = poseState(rig, P.solve(P.last())), { ext } = slack(P, ERR), D = drift(st, ext);
    const at = ext.map((r) => poseState(rig, r)), s0 = P.save();
    for (const [i, k] of meshPairs) {
      const x = closest(st, i, k, 8);
      if (!(x.d < 8) || !x.axis) continue;
      const { gap, closure } = D.slab(i, k, x.axis);
      pairs++;
      assert.ok(gap <= x.d + 1e-6, `${C.parts[i].name} × ${C.parts[k].name}: slab ${gap} > distance ${x.d}`);
      // a fixed axis: at each extreme the distance is at least the slab there, ≥ gap − closure
      for (const s of at) assert.ok(distance(s, i, k, 20) >= gap - closure - 1e-6);
      if (x.d - gap > 0.01) continue; // a loose slab: the probe takes the meshes' closure instead
      tightPairs++;
      for (let n = 0; n < 12; n++) {
        P.restore(s0);
        const closed = x.d - distance(poseState(rig, P.solve(inBall(base))), i, k, x.d + 10);
        assert.ok(closed <= closure * 1.05 + 1e-3, `${C.parts[i].name} × ${C.parts[k].name}: closed ${closed} > ${closure}`);
        if (closure > 0.02) ratio = Math.max(ratio, closed / closure);
      }
    }
  }
  assert.ok(tightPairs > pairs / 2, `${tightPairs} of ${pairs} near pairs have a slab as close as their distance`);
  assert.ok(ratio > 0.4, `the slab's closure is the gap's: sampled poses close at most ${ratio} of it`);
  console.log(`# ${tightPairs}/${pairs} slabs tight; sampled poses close up to ${ratio.toFixed(2)} of their closure`);
});

test('the machine space is the design space shrunk by the error: clearance and joint stops come earlier', () => {
  const y = design.segment(design.platform(), [0, -60, 0, 0, 0, 0]), ym = machine.segment(machine.platform(), [0, -60, 0, 0, 0, 0]);
  // the clamps' gap closes ~0.06 mm per mm of −y; the error's share is ~0.08 mm: ~1.5 mm earlier
  assert.ok(ym.pose[1] > y.pose[1] + 0.5, `${ym.pose[1]} vs ${y.pose[1]}`);
  assert.ok(ym.stop.need > CLEAR && /rod_yoke/.test(ym.stop.a), JSON.stringify(ym.stop));
  assert.equal(design.check(design.platform(), ym.pose).stop, null); // inside the design space
  const z = machine.segment(machine.platform(), [0, 0, -30, 0, 0, 0]);
  assert.ok(z.stop.type === 'joint' && z.stop.slackDeg > 0.5 && /R1/.test(z.stop.joint), JSON.stringify(z.stop));
  const zd = design.segment(design.platform(), [0, 0, -30, 0, 0, 0]);
  assert.ok(z.pose[2] > zd.pose[2] + 1, `${z.pose[2]} vs ${zd.pose[2]}`);
});

test('a pose the machine space admits has every extreme of its ball in the design space', () => {
  // along −y up to the machine's boundary: the poses the probe clears with
  // its bound, its distance memo or the gap's own closure
  const ym = machine.segment(machine.platform(), [0, -60, 0, 0, 0, 0]).pose[1];
  const fresh = makeCollider(scene); // its own memo: the verdict must not depend on what was seen before
  const alone = makeSpace({ rig, collider: fresh, limits, err: ERR });
  for (const y of [0, -10, -20, -30, -38, ym + 0.5, ym + 0.05]) {
    const P = machine.platform(), pose = [0, y, 0, 0, 0, 0];
    machine.segment(P, pose);
    assert.equal(machine.check(P, pose).stop, null, `${y}`);
    assert.equal(alone.check(alone.platform(), pose).stop, null, `${y}, without the memo`);
    const { ext } = slack(P, ERR);
    for (const r of ext) assert.equal(C.probe(poseState(rig, r), { margin: CLEAR, limits }), null, `${y}: an extreme`);
  }
  assert.ok(alone.check(alone.platform(), [0, ym - 0.5, 0, 0, 0, 0]).stop, 'past it: refused without the memo too');
});

test('a path walks its polyline segment by segment and stops where one of them does', () => {
  const route = [[0, 0, 20, 0, 0, 0], [10, 0, 20, 5, 0, 0], [10, -60, 20, 5, 0, 0], [0, 0, 0, 0, 0, 0]];
  const P = machine.platform(), r = machine.certify(P, route);
  assert.equal(r.index, 2);
  const Q = machine.platform();
  for (const p of route.slice(0, 2)) assert.equal(machine.segment(Q, p).stop, null);
  const seg = machine.segment(Q, route[2]);
  assert.equal(r.stop.type, seg.stop.type);
  assert.ok(Math.abs(r.u - seg.u) < 1e-12);
  r.pose.forEach((x, k) => assert.ok(Math.abs(x - seg.pose[k]) <= TOL[k]));
  assert.deepEqual(P.last(), r.pose);
  const ok = machine.certify(machine.platform(), route.slice(0, 2));
  assert.equal(ok.stop, null);
  assert.equal(ok.index, 1);
});
