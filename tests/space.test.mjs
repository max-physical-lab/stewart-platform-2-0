// The motion space (web/motion) and the reductions it stands on (run
// `npm run assets` first): the probe decides exactly what check() reports,
// the partner tables replace their pairs' meshes, and a walk stops before
// the first violation without stepping over it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { BoxGeometry } from 'three';
import { makeCollider } from '../web/collide/engine.js';
import { decider } from '../web/collide/pairs.js';
import { makeLimits, partnerSignature, partnerState, sweepPartners } from '../web/collide/limits.js';
import { apply, compose, DEG, rotDist, screw } from '../web/kin/math.js';
import { poseState } from '../web/kin/placement.js';
import { makePlatform } from '../web/kin/platform.js';
import { CLEAR } from '../web/motion/kinematic.js';
import { makeSpace, TOL } from '../web/motion/space.js';
import { violation } from '../design/evaluate.mjs';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const C = makeCollider(scene);
const { rig, catalog } = scene;
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const joints = makeLimits(file, rig); // joint tables only: the partner pairs stay on the meshes
const limits = makeLimits(file, rig, { catalog });
const space = makeSpace({ rig, collider: C, limits });
const HOME = [0, 0, 0, 0, 0, 0];

// Deterministic poses over a box wider than the motion space (many violate).
function* poses(n, seed = 13) {
  let s = seed;
  const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647) * 2 - 1;
  for (let i = 0; i < n; i++) yield [60 * rnd(), 50 * rnd(), 20 + 40 * rnd(), 14 * rnd(), 14 * rnd(), 50 * rnd()];
}

// A static part added to the scene (a box, CAD coordinates).
function planted(center, size, name) {
  const g = new BoxGeometry(...size).translate(...center);
  const id = `planted-${name}`;
  return {
    geometries: new Map([...scene.geometries, [id, g]]),
    catalog: { ...catalog, parts: [...catalog.parts, { id, name: `frame/${name}`, volume: size[0] * size[1] * size[2] }] },
    rig: { ...rig, frame: [...rig.frame, id] },
  };
}

test('platform save/restore returns the tracked branch exactly', () => {
  const P = makePlatform(rig);
  const a = P.solve([8, -6, 12, 4, -3, 10]);
  const s = P.save();
  P.solve([-20, 15, 30, -6, 5, -25]);
  P.restore(s);
  assert.deepEqual(P.last(), [8, -6, 12, 4, -3, 10]);
  const b = P.solve([8, -6, 12, 4, -3, 10]);
  assert.deepEqual(b.legs.map((l) => l.q), a.legs.map((l) => l.q));
});

test('probe finds a violation exactly where check() reports one; space.check ≡ evaluate.violation', () => {
  const P = makePlatform(rig), Q = makePlatform(rig), S = makePlatform(rig);
  let n = 0, bad = 0;
  for (const pose of poses(200)) {
    P.reset();
    const r = P.solve(pose);
    if (!r.ok) continue;
    const st = poseState(rig, r);
    const rep = C.check(st, { margin: CLEAR, limits: joints });
    const p = C.probe(st, { margin: CLEAR, limits });
    const found = rep.collisions.length + rep.near.length > 0;
    assert.equal(Boolean(p), found, `${pose}: probe ${JSON.stringify(p)}`);
    if (p && p.kind !== 'joint') { // the culprit is one of the pairs check() names
      const pairs = [...rep.collisions, ...rep.near].map((c) => `${c.a} ${c.b}`);
      assert.ok(pairs.includes(`${p.a} ${p.b}`), `${pose}: ${p.a} × ${p.b} not in ${pairs}`);
    }
    if (n < 40) { // the design study's definition (meshes for the partner pairs)
      Q.reset();
      S.reset();
      assert.equal(Boolean(violation(Q, C, rig, joints, pose)), Boolean(space.check(S, pose).stop), `${pose}`);
    }
    n++;
    bad += found;
    if (n === 120) break;
  }
  assert.equal(n, 120);
  assert.ok(bad >= 25 && bad <= 95, `${bad} of ${n} violate: the sample must have both`);
});

test('partner reduction: the swept placement is the pose placement of the moving body', () => {
  // the crank turns about A from the frame; the fork about R3 from its
  // bolted mount — whatever the pose, as partnerState places them
  const P = makePlatform(rig), home = poseState(rig, P.solve(HOME)), last = rig.chain.length - 1;
  const rel = (A, B) => compose({ R: [0, 3, 6, 1, 4, 7, 2, 5, 8].map((k) => A.R[k]),
    t: [0, 1, 2].map((i) => -(A.R[i] * A.t[0] + A.R[3 + i] * A.t[1] + A.R[6 + i] * A.t[2])) }, B);
  const same = (A, B) => rotDist(A.R, B.R) < 1e-9 && Math.hypot(...A.t.map((x, i) => x - B.t[i])) < 1e-9;
  let n = 0;
  for (const pose of poses(40, 5)) {
    P.reset();
    const r = P.solve(pose.map((x) => x / 3));
    if (!r.ok) continue;
    const st = poseState(rig, r);
    rig.legs.forEach((_, leg) => {
      const crank = partnerState(rig, home, leg, 0, st.legQ[leg][0] / DEG);
      assert.ok(same(crank.legT[leg][0], st.legT[leg][0]), `leg ${leg} crank`);
      const fork = partnerState(rig, home, leg, last, st.legQ[leg][last] / DEG);
      assert.ok(same(rel(fork.legT[leg][last], fork.legT[leg][last - 1]),
        rel(st.legT[leg][last], st.legT[leg][last - 1])), `leg ${leg} fork`);
    });
    n++;
  }
  assert.ok(n >= 30);
});

test('a part planted in the crank sweep closes its partner range where the meshes do', () => {
  // the crank's point farthest from A, where it is at q_A = 40°
  const A = rig.legs[0].joints[0], radial = (p) => {
    const v = p.map((x, k) => x - A.point[k]), along = v.reduce((s, x, k) => s + x * A.dir[k], 0);
    return Math.hypot(...v.map((x, k) => x - along * A.dir[k]));
  };
  let tip = null;
  const collides = new Set(catalog.parts.filter((e) => e.collide !== false).map((e) => e.id));
  for (const id of rig.legs[0].bodies.crank.filter((x) => collides.has(x))) {
    const pos = scene.geometries.get(id).attributes.position;
    for (let n = 0; n < pos.count; n++) {
      const p = [pos.getX(n), pos.getY(n), pos.getZ(n)];
      if (!tip || radial(p) > radial(tip)) tip = p;
    }
  }
  const at = apply(screw(A.point, A.dir, 40 * DEG), tip);
  const s = planted(at, [6, 6, 6], 'planted_box');
  const C2 = makeCollider(s);
  const [row] = sweepPartners(C2, s.rig, CLEAR, () => {}, (leg, j) => leg === 0 && j === 0)[0];
  assert.ok(row.max && row.max.q > 20 && row.max.q < 40, JSON.stringify(row.max));
  assert.ok([row.max.a, row.max.b].includes('frame/planted_box'));
  // the table, as makeLimits reads it, and the meshes agree on both sides of the edge
  const table = file.partners.table.map((r) => [...r]);
  table[0][0] = row;
  const L = makeLimits({ ...file, partners: { ...file.partners, signature: partnerSignature(rig, s.catalog), table } },
    rig, { catalog: s.catalog });
  const P = makePlatform(rig), home = poseState(s.rig, P.solve(HOME));
  const only = (X, Y) => { const d = decider(X, Y, rig); return Boolean(d && !d.adjacent && d.leg === 0 && d.joint === 0); };
  for (const [q, hit] of [[row.max.q - 0.1, false], [row.max.q + 0.1, true]]) {
    const st = partnerState(s.rig, home, 0, 0, q);
    const rep = C2.check(st, { margin: CLEAR, only });
    assert.equal(rep.collisions.length + rep.near.length > 0, hit, `mesh at ${q}`);
    assert.equal(L.violations(st.legQ).some((v) => v.partner), hit, `table at ${q}`);
  }
  // and the real table is refused for this assembly
  assert.throws(() => makeLimits(file, rig, { catalog: s.catalog }), /partners were swept for another assembly/);
});

// Feasible all along [from, stop] in fine steps, infeasible just past it.
function certify(S, from, res, n) {
  const P = makePlatform(rig);
  if (from.some((x) => x)) assert.equal(S.check(P, from).stop, null);
  for (let i = 1; i <= n; i++) {
    const pose = from.map((x, k) => x + (i / n) * (res.pose[k] - x));
    assert.equal(S.check(P, pose).stop, null, `infeasible at ${pose}`);
  }
  const d = res.pose.map((x, k) => x - from[k]), len = Math.hypot(...d);
  const past = res.pose.map((x, k) => x + (d[k] / len) * 2 * Math.max(...TOL));
  assert.notEqual(S.check(P, past).stop, null, `feasible past the stop at ${past}`);
}

test('segment stops at a mesh boundary (−y: the rod_yoke clamps) with no violation before it', () => {
  const P = makePlatform(rig), res = space.segment(P, [0, -60, 0, 0, 0, 0]);
  assert.ok(res.stop && /rod_yoke/.test(res.stop.a + res.stop.b), JSON.stringify(res.stop));
  assert.ok(res.pose[1] < -40 && res.pose[1] > -50, `${res.pose}`);
  assert.deepEqual(P.last(), res.pose); // P is left at the last feasible pose
  certify(space, HOME, res, 180);
});

test('segment does not step over a thin wall in the plate\'s way', () => {
  const st = poseState(rig, makePlatform(rig).solve(HOME));
  const id = rig.platform.ids[0], g = scene.geometries.get(id);
  g.computeBoundingBox();
  const { min, max } = g.boundingBox, T = st.place.get(id);
  const corners = [0, 1, 2, 3, 4, 5, 6, 7].map((m) => apply(T, [m & 1 ? max.x : min.x, m & 2 ? max.y : min.y, m & 4 ? max.z : min.z]));
  const hi = (k) => Math.max(...corners.map((p) => p[k])), lo = (k) => Math.min(...corners.map((p) => p[k]));
  // 0.2 mm thick, 10 mm beyond the plate's +x edge, as tall as the plate
  const s = planted([hi(0) + 10.1, (hi(1) + lo(1)) / 2, (hi(2) + lo(2)) / 2], [0.2, hi(1) - lo(1), hi(2) - lo(2)], 'planted_wall');
  const S = makeSpace({ rig: s.rig, collider: makeCollider(s), limits: joints });
  const P = makePlatform(rig), res = S.segment(P, [40, 0, 0, 0, 0, 0]);
  assert.ok(res.stop && [res.stop.a, res.stop.b].includes('frame/planted_wall'), JSON.stringify(res.stop));
  assert.ok(res.pose[0] > 7 && res.pose[0] < 10, `${res.pose}`);
  certify(S, HOME, res, 100);
});

test('slice: kinematic ⊇ scan ⊇ certify, and certify is where a segment stops', () => {
  const P = makePlatform(rig), ends = {};
  for (const y of space.slice(P, 3, +1)) if ('value' in y) ends[y.pass] = y;
  assert.deepEqual(P.last(), HOME);
  assert.ok(ends.kinematic.value >= ends.scan.value && ends.scan.value >= ends.certify.value);
  assert.ok(ends.certify.value > 15 && ends.certify.value < 20, JSON.stringify(ends));
  const seg = space.segment(makePlatform(rig), [0, 0, 0, ends.kinematic.value + 1, 0, 0]);
  assert.ok(Math.abs(seg.pose[3] - ends.certify.value) <= 2 * TOL[3], `${seg.pose[3]} vs ${ends.certify.value}`);
  assert.equal(ends.certify.stop.type, seg.stop.type);
});
