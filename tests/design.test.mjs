// The chosen top-plate design, as built (run `npm run build` and
// `npm run limits` first): geometry matches cad/plate_design.json, and the
// plate causes no contact (or clearance < CLEAR) anywhere it reaches along
// the task axes — the reach itself ends at leg range limits (docs/mechanics.md §7).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { directions, evaluate } from '../design/evaluate.mjs';
import { loadScene } from '../design/scene.mjs';
import { currentDesign } from '../design/variant.mjs';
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
  assert.equal(d.e, design.e ?? 0, 'crank extension');
  for (const g of scene.rig.legs) assert.ok(g.check.hole_fit_mm < 1e-3);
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
