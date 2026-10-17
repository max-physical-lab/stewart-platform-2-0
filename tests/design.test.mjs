// The chosen top-plate design, as built (run `npm run build` and
// `npm run limits` first): geometry matches cad/plate_design.json, and the
// plate causes no contact (or clearance < CLEAR) anywhere it reaches along
// the task axes — the reach itself ends at leg range limits (docs/mechanics.md §5).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { directions, evaluate } from '../design/evaluate.mjs';
import { loadScene } from '../design/scene.mjs';
import { betaMax, currentDesign, designScene, extend, plateFor } from '../design/variant.mjs';
import { fullModel } from '../design/fullmodel.mjs';
import { makeDynamics } from '../web/sim/dynamics.js';
import { mechModel } from '../web/sim/params.js';

const design = JSON.parse(readFileSync(new URL('../cad/plate_design.json', import.meta.url)));
const scene = await loadScene();
const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))),
  scene.rig);
const C = makeCollider(scene);

test('built rig (plate.py -> bolting -> rig) realizes the design parameters', () => {
  const d = currentDesign(scene.rig);
  assert.ok(Math.abs(d.r - design.r) < 1e-6, `r ${d.r}`);
  assert.ok(Math.abs(d.beta - design.beta) < 1e-6, `beta ${d.beta}`);
  assert.equal(d.e, design.e, 'crank extension');
  for (const g of scene.rig.legs) assert.ok(g.check.hole_fit_mm < 1e-3);
  assert.equal(d.radius, design.radius, 'built plate radius'); // a stock size: at least the mounts + rim
  assert.ok(design.radius >= plateFor(scene, scene.rig).radius - 1e-9, `plate radius ${design.radius}`);
  assert.throws(() => plateFor(scene, scene.rig, 130), /the mounts need/);
});

// variant.mjs extend() on the built twin: the chain moves on, the built
// spacers (or, with a redesigned hub, the hub's gearbox face) stay on the
// gearbox and the new spacer fills the rest (mesh positions are float32: 1e-4 mm).
test('a study extension beyond the built one stacks its spacer on the built spacer or hub face', () => {
  const e0 = currentDesign(scene.rig).e, de = 10, ext = extend(scene, scene.rig, e0 + de);
  assert.equal(ext.rig.crank_extension, e0 + de);
  const id = (n) => scene.catalog.parts.find((p) => p.name === n)?.id;
  scene.rig.legs.forEach((g, i) => {
    const { point, dir } = g.joints[0];
    const span = (geo) => {
      const pos = geo.attributes.position;
      let lo = Infinity, hi = -Infinity;
      for (let n = 0; n < pos.count; n++) {
        const s = [pos.getX(n), pos.getY(n), pos.getZ(n)].reduce((a, x, k) => a + (x - point[k]) * dir[k], 0);
        lo = Math.min(lo, s); hi = Math.max(hi, s);
      }
      return [lo, hi];
    };
    const hub0 = span(scene.geometries.get(id(`legs/leg_${i}/crank/hub`)))[0];
    const hub = span(ext.geometries.get(id(`legs/leg_${i}/crank/hub`)))[0];
    const fresh = span(ext.geometries.get(`ext-${i}`));
    assert.ok(Math.abs(hub - hub0 - de) < 1e-4, `leg ${i}: hub moved ${hub - hub0}`);
    assert.ok(Math.abs(fresh[0] - hub0) < 1e-4 && Math.abs(fresh[1] - hub) < 1e-4, `leg ${i}: new spacer ${fresh}`);
    if (scene.rig.crank_hub) assert.equal(id(`legs/leg_${i}/crank/extension`), undefined, 'the hub carries e');
    else if (e0 > 0) {
      const built = id(`legs/leg_${i}/crank/extension`);
      assert.equal(ext.geometries.get(built), scene.geometries.get(built), `leg ${i}: built spacer moved`);
      const b = span(scene.geometries.get(built));
      assert.ok(Math.abs(b[1] - hub0) < 1e-4 && Math.abs(b[1] - b[0] - e0) < 1e-4, `leg ${i}: built spacer ${b}`);
    }
  });
  assert.throws(() => extend(ext, ext.rig, e0 + 2 * de), /already extended/);
  assert.throws(() => extend(scene, scene.rig, e0 - 1), /below the built/);
});

test('plate designs keep each pair a pair: 0 < β < half the gap between pairs', () => {
  const cap = betaMax(scene.rig); // 60° for the CAD pairs 120° apart (rig.platform.pairs)
  assert.ok(cap > 0 && cap <= 180, `cap ${cap}`);
  for (const beta of [0, cap, cap + 1]) assert.throws(() => designScene(scene, { r: 120, beta }), /pairs would merge/);
  assert.ok(designScene(scene, { r: 120, beta: cap - 1 }));
});

test('no plate-caused contact at home or along any task axis up to its reach', () => {
  const res = evaluate(scene.rig, C, limits, directions(0));
  assert.equal(res.home.violation, null, JSON.stringify(res.home.violation));
  for (const r of res.rays) {
    assert.notEqual(r.stop?.cls, 'design', `axis ${r.dir} at s=${r.s}: ${JSON.stringify(r.stop)}`);
    assert.ok(r.s > 0.3, `axis ${r.dir}: reach ${r.s} of the task half-range`);
  }
});

// fullmodel.mjs: the acceleration capability is the exact radius of the
// ball inside the torque box |M·Jq·a + g| ≤ τ_lim — densely sampled
// directions can only find the same worst case, never a worse one.
test('full-model acceleration capability equals the sampled worst direction', () => {
  const servo = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url))).params;
  const pose = [5, -8, 10, 6, -4, 9];
  const fm = fullModel(scene, scene.rig, servo, [pose]);
  const mech = mechModel(scene, scene.rig), P = makePlatform(scene.rig);
  P.solve(pose);
  const { M, g, Jq } = makeDynamics(P, mech).model(pose);
  const MJ = M.map((r) => Jq[0].map((_, c) => r.reduce((s, x, j) => s + x * Jq[j][c], 0)));
  let worst = Infinity, x = 7;
  const rnd = () => ((x = (x * 16807) % 2147483647) / 2147483647) * 2 - 1;
  for (let n = 0; n < 40000; n++) {
    const u = [rnd(), rnd(), rnd()], m = Math.hypot(...u);
    if (m < 0.2 || m > 1) continue;
    const c = MJ.map((r) => (r[0] * u[0] + r[1] * u[1] + r[2] * u[2]) / m);
    worst = Math.min(worst, ...c.map((ci, i) => (fm.tauLim - Math.sign(ci) * g[i]) / Math.abs(ci)));
  }
  assert.ok(worst >= fm.accT * (1 - 1e-9), `sampled ${worst} below the analytic ${fm.accT}`);
  assert.ok(worst <= fm.accT * 1.02, `sampled ${worst} vs analytic ${fm.accT}`);
});
