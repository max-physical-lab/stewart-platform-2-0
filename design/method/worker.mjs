// Pool worker: holds the built twin once and the last few design scenes
// (rig, collider, platform), and runs evaluation tasks on them:
//   rays       {design, dirs, refine, half, clear} -> {home, rays}: each ray
//              walked from home (evaluate.mjs walk); a violation at home
//              stops every ray at s = 0
//   home       {design, clear} -> {home}: the home pose only
//   stiffness  {design, poses} -> worst stiffT, stiffR (IK only)
//   full       {design, poses} -> fullModel (masses, servo; ~1 s)
// A design whose legs cannot close at home answers {infeasible}.
import { readFileSync } from 'node:fs';
import { parentPort } from 'node:worker_threads';
import { makeCollider } from '../../web/collide/engine.js';
import { makeLimits } from '../../web/collide/limits.js';
import { makePlatform } from '../../web/kin/platform.js';
import { mechModel } from '../../web/sim/params.js';
import { jacobian, violation, walk } from '../evaluate.mjs';
import { crankStiffness, fullModel, stiffness } from '../fullmodel.mjs';
import { loadScene } from '../scene.mjs';
import { makeOps } from './ops.mjs';
import { designKey } from './spec.mjs';

const asset = (f) => JSON.parse(readFileSync(new URL(`../../web/assets/${f}`, import.meta.url)));
const scene = await loadScene();
const limits = makeLimits(asset('joint_limits.json'), scene.rig);
const servo = asset('servo.json').params;
const k = crankStiffness(mechModel(scene, scene.rig), servo);
const build = makeOps(scene);
const KEEP = 6, designs = new Map(); // key -> {d, C, P, home: {clear -> result}} (LRU)
const HOME = [0, 0, 0, 0, 0, 0];

function get(design) {
  const key = designKey(design);
  if (designs.has(key)) {
    const x = designs.get(key);
    designs.delete(key); designs.set(key, x); // most recent last
    return x;
  }
  const d = build(design);
  const x = d ? { d, C: null, P: makePlatform(d.rig), home: new Map() } : null;
  designs.set(key, x);
  if (designs.size > KEEP) designs.delete(designs.keys().next().value);
  return x;
}

function home(x, clear) {
  if (!x.home.has(clear)) {
    x.C ??= makeCollider(x.d);
    x.P.reset();
    x.home.set(clear, { violation: violation(x.P, x.C, x.d.rig, limits, HOME, clear), ...jacobian(x.P, HOME) });
  }
  return x.home.get(clear);
}

function run(task) {
  const x = get(task.design);
  if (!x) return { infeasible: 'leg cannot close at home' };
  const { d, P } = x;
  if (task.kind === 'home') return { home: home(x, task.clear), plateRadius: d.plateRadius };
  if (task.kind === 'rays') {
    const h = home(x, task.clear);
    const rays = task.dirs.map((dir) => walk(P, x.C, d.rig, limits, dir, h.violation,
      { refine: task.refine, half: task.half, clear: task.clear }));
    return { home: h, rays, plateRadius: d.plateRadius };
  }
  if (task.kind === 'stiffness') return { stiffness: stiffness(d.rig, task.poses, k) };
  if (task.kind === 'full') return { full: fullModel(d, d.rig, servo, task.poses) };
  throw new Error(`unknown task kind ${task.kind}`);
}

parentPort.on('message', (task) => {
  const t = performance.now();
  let out;
  try { out = run(task); } catch (e) { out = { error: `${e.name}: ${e.message}` }; }
  parentPort.postMessage({ id: task.id, ms: performance.now() - t, ...out });
});
parentPort.postMessage({ ready: true });
