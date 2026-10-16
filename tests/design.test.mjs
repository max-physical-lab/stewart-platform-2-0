// The chosen top-plate design, as built (run `npm run build` and
// `npm run limits` first): geometry matches cad/plate_design.json and the
// task workspace is collision-free with clearance.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { poseState } from '../web/kin/placement.js';
import { CLEAR, HALF } from '../design/evaluate.mjs';
import { loadScene } from '../design/scene.mjs';
import { currentDesign } from '../design/variant.mjs';

const design = JSON.parse(readFileSync(new URL('../cad/plate_design.json', import.meta.url)));
const scene = await loadScene();
const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))),
  scene.rig);
const C = makeCollider(scene);

test('built rig (plate.py -> bolting -> rig) realizes the design parameters', () => {
  const d = currentDesign(scene.rig);
  assert.ok(Math.abs(d.r - design.r) < 1e-6, `r ${d.r}`);
  assert.ok(Math.abs(d.beta - design.beta) < 1e-6, `beta ${d.beta}`);
  for (const g of scene.rig.legs) assert.ok(g.check.hole_fit_mm < 1e-3);
});

test('home and every task-workspace axis extreme: no collision, clearance >= CLEAR', () => {
  const P = makePlatform(scene.rig);
  const poses = [[0, 0, 0, 0, 0, 0]];
  for (let k = 0; k < 6; k++) for (const s of [1, -1]) poses.push(HALF.map((h, i) => (i === k ? s * h : 0)));
  for (const pose of poses) {
    P.reset();
    const r = P.solve(pose);
    assert.ok(r.ok, `unreachable ${pose}`);
    const rep = C.check(poseState(scene.rig, r), { margin: CLEAR, limits });
    assert.deepEqual(rep.collisions.map((c) => `${c.a} x ${c.b}`), [], `pose ${pose}`);
    assert.ok(rep.minClearance >= CLEAR, `pose ${pose}: ${rep.near[0]?.a} ~ ${rep.near[0]?.b} ${rep.minClearance}`);
  }
});
