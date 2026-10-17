// Pool worker: holds the built twin once and the last few design scenes
// (rig, collider, platform; design/method/ops.mjs), and runs tasks on them:
//   rays       {design, dirs, refine, half, clear, method, verify, pairs} ->
//              {home, rays}: each ray from home by the walk (evaluate.mjs) or
//              by root finding (rays.mjs); a violation at home stops every ray
//              at s = 0. pairs: check only those part pairs along the rays
//              ([a, b, kind], names without legs/leg_i/ or @leg_i: pairs.mjs
//              strip; the home check is full)
//   ik         {design, dirs, half} -> {rays: [{s, stop}]}: the IK-only stop
//              of each ray (rays.mjs ikRoot; an upper bound of its s within TOL)
//   worst      {design, seeds, half, clear, refine, verify, mesh} -> {worst}:
//              least-reach direction by pattern search from the seed rays
//              (sphere.mjs) on the IK-only s, or with mesh: on the root-method
//              s; the direction found is then walked with the meshes
//   home       {design, clear} -> {home}: the home pose only
//   stiffness  {design, poses, each} -> worst stiffT, stiffR (IK only); each:
//              per pose ({stiffT, stiffR} or null: fullmodel.mjs stiffnessEach)
//   full       {design, poses} -> fullModel (masses, servo; ~1 s)
//   limits     {design, leg} -> {row, joints}: that leg's joint_limits row
//              with the joints its stretch invalidates (legops.mjs resweep)
//              swept again on the variant's meshes (one task per leg)
// Every task but limits takes `limits` (that table) for a stretched design.
// A design that cannot be built answers {infeasible}.
import { readFileSync } from 'node:fs';
import { parentPort } from 'node:worker_threads';
import { makeCollider } from '../../web/collide/engine.js';
import { legSignature, makeLimits, sweepLimits } from '../../web/collide/limits.js';
import { makePlatform } from '../../web/kin/platform.js';
import { mechModel } from '../../web/sim/params.js';
import { jacobian, violation, walk } from '../evaluate.mjs';
import { crankStiffness, fullModel, stiffness, stiffnessEach } from '../fullmodel.mjs';
import { loadScene } from '../scene.mjs';
import { strip } from './pairs.mjs';
import { makeOps, materialize, PARAMS, shapeOf } from './ops.mjs';
import { ikRoot, rootRay } from './rays.mjs';
import { minimize } from './sphere.mjs';
import { designKey } from './spec.mjs';

const asset = (f) => JSON.parse(readFileSync(new URL(`../../web/assets/${f}`, import.meta.url)));
const scene = await loadScene();
const BUILT = asset('joint_limits.json').table;
makeLimits({ signature: asset('joint_limits.json').signature, table: BUILT }, scene.rig); // stale file -> throws
const servo = asset('servo.json').params;
const k = crankStiffness(mechModel(scene, scene.rig), servo);
const ops = makeOps(scene);
const KEEP = 12, designs = new Map(); // key -> {d, C, P, limits, home: {clear -> result}} (LRU)
const HOME = [0, 0, 0, 0, 0, 0];

function get(design, table) {
  const key = designKey(design), same = PARAMS.filter((k) => k in design).map((k) => `${k}=${design[k]}`).join('/'); // exact values
  if (designs.has(key)) {
    const x = designs.get(key);
    if (x.same !== same) throw new Error(`worker: ${same} and ${x.same} share a key (evaluator.mjs gives every task its key's design)`); // caught while the first is in the LRU
    designs.delete(key); designs.set(key, x); // most recent last
    return x;
  }
  const d = ops.build(design);
  const x = d.infeasible ? { ...d, same } : { d, C: null, P: makePlatform(d.rig), home: new Map(), same,
    limits: makeLimits({ signature: legSignature(d.rig), table: table ?? BUILT }, d.rig) };
  designs.set(key, x);
  if (designs.size > KEEP) designs.delete(designs.keys().next().value);
  return x;
}

function home(x, clear) {
  if (!x.home.has(clear)) {
    x.C ??= makeCollider(x.d);
    x.P.reset();
    x.home.set(clear, { violation: violation(x.P, x.C, x.d.rig, x.limits, HOME, clear), ...jacobian(x.P, HOME) });
  }
  return x.home.get(clear);
}

// Sub-collider of the deciding part pairs (proxy level), per design.
function sub(x, pairs) {
  const key = JSON.stringify(pairs);
  x.sub ??= new Map();
  if (!x.sub.has(key)) {
    const names = new Set(pairs.flatMap(([a, b]) => [a, b]));
    const want = new Set(pairs.flatMap(([a, b, kind]) => [`${a}|${b}|${kind}`, `${b}|${a}|${kind}`]));
    const C = makeCollider({ ...x.d, catalog: { ...x.d.catalog, parts: x.d.catalog.parts.filter((p) => names.has(strip(p.name))) } });
    const only = (A, B, kind) => want.has(`${strip(A.name)}|${strip(B.name)}|${kind}`);
    x.sub.set(key, { check: (state, o = {}) => C.check(state, { ...o, only }) }); // no probe: it would test every pair
  }
  return x.sub.get(key);
}

// A sweep tests one leg's adjacent bodies only: its collider holds that leg's parts.
function sweep(design, leg) {
  const s = ops.shape({ ...ops.built, ...design }), joints = s.resweep ?? [];
  if (s.infeasible) return { row: BUILT[leg], joints: [] }; // never used: the design is infeasible
  const own = { ...s, catalog: { ...s.catalog, parts: s.catalog.parts.filter((p) => p.name.startsWith(`legs/leg_${leg}/`)) } };
  const swept = sweepLimits(makeCollider(own), s.rig, () => {}, (l, j) => l === leg && joints.includes(j));
  return { row: BUILT[leg].map((x, j) => swept[leg][j] ?? x), joints };
}

function run(task) {
  if (task.kind === 'limits') return sweep(task.design, task.leg);
  if (Boolean(task.limits) !== Boolean(shapeOf(task.design, ops.built))) throw new Error('a stretched design needs its swept limits (and only it)');
  const x = get(task.design, task.limits);
  if (x.infeasible) return { infeasible: x.infeasible };
  const { d, P, limits } = x;
  if (task.kind === 'home') return { home: home(x, task.clear), plateRadius: d.plateRadius };
  const opts = { refine: task.refine, half: task.half, clear: task.clear, verify: task.verify };
  if (task.kind === 'rays') {
    const h = home(x, task.clear), ray = task.method === 'root' ? rootRay : walk, C = task.pairs ? sub(x, task.pairs) : x.C;
    return { home: h, rays: task.dirs.map((dir) => ray(P, C, d.rig, limits, dir, h.violation, opts)), plateRadius: d.plateRadius };
  }
  if (task.kind === 'worst') {
    const h = home(x, task.clear);
    const f = task.mesh ? (dir) => rootRay(P, x.C, d.rig, limits, dir, h.violation, opts).s
      : (dir) => ikRoot(P, limits.table, dir, { half: task.half }).s;
    const w = minimize(f, task.seeds, task.mesh ? { budget: 150 } : {});
    const m = rootRay(P, x.C, d.rig, limits, w.dir, h.violation, opts);
    return { worst: { ...w, mesh: { s: m.s, stop: m.stop } } };
  }
  if (task.kind === 'ik') return { rays: task.dirs.map((dir) => ikRoot(P, limits.table, dir, { half: task.half })) };
  if (task.kind === 'stiffness') return { stiffness: (task.each ? stiffnessEach : stiffness)(d.rig, task.poses, k) };
  if (task.kind === 'full') return { full: fullModel({ ...d, geometries: materialize(d) }, d.rig, servo, task.poses) };
  throw new Error(`unknown task kind ${task.kind}`);
}

parentPort.on('message', (task) => {
  const t = performance.now();
  let out;
  try { out = run(task); } catch (e) { out = { error: `${e.name}: ${e.message}` }; }
  parentPort.postMessage({ id: task.id, ms: performance.now() - t, ...out });
});
parentPort.postMessage({ ready: true });
