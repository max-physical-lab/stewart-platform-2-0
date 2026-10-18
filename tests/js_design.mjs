// The JS design variants for tests/test_design_parity.py: each case's rig,
// a summary of every placed part's mesh and, with poses, the collision
// verdicts there.
//   node tests/js_design.mjs '<cases json>'
// case: {mode: 'variant' | 'ops', design, poses?}. variant = design/variant.mjs
// designScene (design {r, beta, e?, radius?}); ops = design/method/ops.mjs
// build ({...built, ...design}). Joint tables are used where the legs match
// joint_limits.json (else the meshes decide every pair).
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { legSignature, makeLimits } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { poseState } from '../web/kin/placement.js';
import { CLEAR } from '../web/motion/kinematic.js';
import { makeOps, materialize } from '../design/method/ops.mjs';
import { loadScene } from '../design/scene.mjs';
import { designScene } from '../design/variant.mjs';

const table = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const scene = await loadScene(), ops = makeOps(scene);

// per part: vertex count, facet count, coordinate sum, bbox, four vertices
function summary(geometries, catalog) {
  const out = {};
  for (const p of catalog.parts) {
    const g = geometries.get(p.id), a = g.attributes.position.array, n = a.length / 3;
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity], sum = [0, 0, 0];
    for (let i = 0; i < n; i++) {
      for (let k = 0; k < 3; k++) {
        const x = a[3 * i + k];
        sum[k] += x; lo[k] = Math.min(lo[k], x); hi[k] = Math.max(hi[k], x);
      }
    }
    const at = [0, n / 3 | 0, 2 * n / 3 | 0, n - 1].map((i) => [a[3 * i], a[3 * i + 1], a[3 * i + 2]]);
    out[p.id] = { name: p.name, n, facets: g.index ? g.index.count / 3 : n / 3, sum, lo, hi, at };
  }
  return out;
}

function verdicts(d, poses) {
  const C = makeCollider(d), P = makePlatform(d.rig);
  const limits = table.signature === legSignature(d.rig) ? makeLimits(table, d.rig) : null;
  return poses.map((pose) => {
    P.reset();
    const r = P.solve(pose);
    if (!r.ok) return { ok: false };
    const rep = C.check(poseState(d.rig, r), { margin: CLEAR, limits });
    return { ok: true, limits: !!limits,
      collisions: rep.collisions.map((c) => (c.kind === 'joint' ? { kind: 'joint', leg: c.leg, joint: c.joint, a: c.a, b: c.b }
        : { kind: c.kind, a: c.a, b: c.b, count: c.count })),
      near: rep.near.map((n) => ({ kind: n.kind, a: n.a, b: n.b, d: n.d })) };
  });
}

const out = [];
for (const c of JSON.parse(process.argv[2])) {
  const d = c.mode === 'variant' ? designScene(scene, c.design) : ops.build({ ...ops.built, ...c.design });
  if (!d || d.infeasible) { out.push({ infeasible: d?.infeasible ?? 'leg cannot close at home' }); continue; }
  const geometries = d.rest ? materialize(d) : d.geometries;
  out.push({ rig: d.rig, plateRadius: d.plateRadius, resweep: c.mode === 'ops' ? ops.shape({ ...ops.built, ...c.design }).resweep ?? [] : [],
    parts: summary(geometries, d.catalog), verdicts: c.poses ? verdicts(d, c.poses) : null });
}
process.stdout.write(JSON.stringify({ built: ops.built, cases: out }));
