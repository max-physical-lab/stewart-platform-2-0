// design/method variant operators on the built twin (run `npm run assets`
// first): the built parameters rebuild the twin, the plate and extension
// operators match variant.mjs exactly, stretches lengthen only the stretched
// body and close at home, base layouts move each leg rigidly.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makePlatform } from '../web/kin/platform.js';
import { apply, dot, norm, sub, unit } from '../web/kin/math.js';
import { baseLayout, ID } from '../design/method/legops.mjs';
import { makeOps, materialize, shapeOf } from '../design/method/ops.mjs';
import { loadScene } from '../design/scene.mjs';
import { designScene, plateFor } from '../design/variant.mjs';

const scene = await loadScene(), ops = makeOps(scene), B = ops.built;
const close = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b}`);
const near = (u, v, tol, what) => u.forEach((x, k) => close(x, v[k], tol, `${what}[${k}]`));
const positions = (g) => g.attributes.position.array;

test('the built parameters rebuild the built twin (plate disk: the smallest)', () => {
  const d = ops.build(B);
  assert.equal(d.rest.size, 0, 'nothing moved');
  d.rig.legs.forEach((g, i) => {
    const g0 = scene.rig.legs[i];
    g.joints.forEach((j, k) => { near(j.point, g0.joints[k].point, 1e-9, `leg ${i} joint ${k}`); near(j.dir, g0.joints[k].dir, 1e-12, `leg ${i} axis ${k}`); });
    near(g.mount.t, g0.mount.t, 1e-6, `leg ${i} mount`);
  });
  close(d.plateRadius, plateFor(scene, scene.rig).radius, 1e-9, 'plate radius');
});

test('plate and extension operators match variant.mjs designScene exactly', () => {
  const p = { r: 110, beta: 9.6, e: B.e + 5 }, d = ops.build({ ...B, ...p }), ref = designScene(scene, p);
  const geo = materialize(d);
  for (const [id, g] of ref.geometries) {
    const a = positions(geo.get(id)), b = positions(g);
    assert.equal(a.length, b.length, id);
    for (let n = 0; n < a.length; n++) if (Math.abs(a[n] - b[n]) > 1e-4) assert.fail(`${id} vertex ${n / 3 | 0}: ${a[n]} vs ${b[n]}`);
  }
  d.rig.legs.forEach((g, i) => {
    g.joints.forEach((j, k) => near(j.point, ref.rig.legs[i].joints[k].point, 1e-9, `leg ${i} joint ${k}`));
    near(g.mount.t, ref.rig.legs[i].mount.t, 1e-9, `leg ${i} mount`);
  });
  close(d.plateRadius, ref.plateRadius, 1e-4, 'plate radius (float32 meshes)');
  near(d.rig.platform.home.t, ref.rig.platform.home.t, 1e-9, 'home');
});

test('stretches lengthen only their body, move the distal chain rigidly and close at home', () => {
  // re-swept: the joints whose two bodies change relative geometry (A Rc R1 Rr R2 R3)
  const RESWEPT = { rod: [2, 3], crank: [1, 2] }; // the crank stretch lengthens the crank_yoke clamps only
  for (const [body, delta, from, to] of [['rod', 10, 'lower', 'upper'], ['rod', -10, 'lower', 'upper'], ['crank', 5, 'pivot', 'lower']]) {
    const p = { ...B, [body]: B[body] + delta }, d = ops.build(p);
    assert.ok(shapeOf(p, B));
    assert.deepEqual(ops.shape(p).resweep, RESWEPT[body], `${body} re-sweeps`);
    makePlatform(d.rig); // throws unless every leg closes at home
    d.rig.legs.forEach((g, i) => {
      const g0 = scene.rig.legs[i], a = unit(sub(g0[to], g0[from]));
      close(norm(sub(g[to], g[from])), B[body] + delta, 1e-6, `${body} leg ${i}`);
      close(norm(sub(g.lower, g.pivot)) - norm(sub(g0.lower, g0.pivot)), body === 'crank' ? delta : 0, 1e-6, `crank of leg ${i}`);
      for (const id of g.bodies.mount) near(d.rest.get(id).t, a.map((x) => x * delta), 1e-9, `${id} moves with the chain`);
    });
  }
  assert.equal(shapeOf({ ...B, rod: B.rod + 1e-7 }, B), null, 'below 1e-6 mm: the built legs');
  // scaled legs: two stretches the same to 6 decimals (1 ulp, 1.4e-14, apart) are two shapes
  const s1 = shapeOf({ ...B, scale: 0.96, crank: 71.4, rod: 170 }, B), s2 = shapeOf({ ...B, scale: 1.02, crank: 67.2, rod: 160 }, B);
  assert.equal(s1.delta.crank.toFixed(6), s2.delta.crank.toFixed(6));
  assert.notEqual(s1.key, s2.key, 'the shape key is exact');
  assert.match(ops.build({ ...B, crank: B.crank - 20 }).infeasible, /stretchable span/);
  assert.match(ops.build({ ...B, e: B.e - 1 }).infeasible, /below the built/);
  assert.deepEqual(ops.shape({ ...B, rod: B.rod + 10, crank: B.crank + 5 }).resweep, [1, 2, 3]);
  // a lattice value that is the built one up to float noise stretches nothing
  assert.deepEqual(ops.shape({ ...B, crank: B.crank + 2, rod: B.rod + 1e-7 }).resweep, RESWEPT.crank);
});

test('base layouts move each leg rigidly to (γ, ρ); overlapping drives are infeasible', () => {
  const p = { ...B, rho: B.rho + 10 }, d = ops.build(p), lay = baseLayout(d.rig);
  close(lay.gamma, B.gamma, 1e-9, 'γ');
  close(lay.rho, B.rho + 10, 1e-9, 'ρ');
  makePlatform(d.rig);
  // each leg's joints and drive parts move by one rigid transform: the leg's
  // own geometry (and so its joint limits) is unchanged
  d.rig.legs.forEach((g, i) => {
    const g0 = scene.rig.legs[i], G = d.rest.get(g0.bodies.crank[0]) ?? ID;
    g.joints.forEach((j, k) => { near(j.point, apply(G, g0.joints[k].point), 1e-9, `leg ${i} joint ${k}`); assert.ok(dot(j.dir, apply({ ...G, t: [0, 0, 0] }, g0.joints[k].dir)) > 1 - 1e-12); });
    for (const b of scene.rig.bodies) for (const id of g0.bodies[b]) near(d.rest.get(id).t, G.t, 1e-9, id);
  });
  assert.match(ops.build({ ...B, gamma: 8 }).infeasible, /drives/);
  // the built pairs' driver housings touch: touching is not contact, crossing
  // is. At the built ρ they stay tangent down to γ 18.8°, where an any-overlap
  // test already reported contact; at 18.7° the motor blocks cross.
  assert.equal(ops.build({ ...B, rho: B.rho + 10 }).infeasible, undefined);
  assert.equal(ops.build({ ...B, gamma: 18.8 }).infeasible, undefined);
  assert.match(ops.build({ ...B, gamma: 18.7 }).infeasible, /drives/);
});
