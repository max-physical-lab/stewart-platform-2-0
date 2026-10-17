// Pool worker for design/space.mjs (method/pool.mjs): one extreme of the
// motion space, or one candidate home, per task.
//   {objective: {kind: 'axis' | 'crank', index, sign}, seed?} ->
//   {value, pose, crankDeg, stop, path, passes: {kinematic, mesh, certified}}
//     seed: a path from zero (a symmetric image of another task's, symmetry.js)
//     to climb from instead of the kinematic climb's; path: the certified path
//     from zero to pose
//   {explore: {n, seed}} -> {nodes: [{pose, crankDeg, path}]}: a random tree of n walks from
//     zero (scan step), its best node for each objective, with the path from zero
//   {home: z0} -> web/motion/home.js tilt's {z0, cone, area, reach, worst} or {z0, stop}
// Three passes (web/motion/extent.js): the kinematic climb (IK and tables);
// with the meshes at the scan step, its path walked again and the climb
// continued from wherever that stops; then the whole path walked at the
// certify step, so the extreme is reached without stepping over a contact.
// A seed takes the kinematic climb's place.
import { readFileSync } from 'node:fs';
import { parentPort } from 'node:worker_threads';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { axisObjective, climb, crankObjective, follow, run } from '../web/motion/extent.js';
import { ERR } from '../web/motion/error.js';
import { explore, pathTo } from '../web/motion/explore.js';
import { tilt } from '../web/motion/home.js';
import { makeSpace, SCAN } from '../web/motion/space.js';
import { loadScene } from './scene.mjs';

const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const limits = makeLimits(file, scene.rig, { catalog: scene.catalog }); // stale -> throws
const space = makeSpace({ rig: scene.rig, collider: makeCollider(scene), limits, err: ERR });

function extreme({ kind, index, sign }, seed) {
  const obj = kind === 'axis' ? axisObjective(index, sign) : crankObjective(index, sign);
  const P = space.platform();
  const kin = seed ? { path: seed, value: NaN, stop: null } : run(climb(space, P, obj, { meshes: false }));
  P.reset();
  const scan = { step: SCAN };
  const f = run(follow(space, P, kin.path, scan));
  let path = [...kin.path.slice(0, f.reached + 1), f.pose], mesh = kin;
  if (f.reached < kin.path.length - 1 || f.stop) { // the meshes cut the kinematic optimum off
    mesh = run(climb(space, P, obj, scan));
    path = [...path, ...mesh.path.slice(1)];
  }
  P.reset();
  let c = run(follow(space, P, path)); // at the space's certify step
  let certified = path;
  if (c.stop || c.reached < path.length - 1) { // the scan stepped over something: climb on at the certify step
    const fine = run(climb(space, P, obj, { h0: 5 }));
    certified = [...path.slice(0, c.reached + 1), c.pose, ...fine.path.slice(1)];
    c = { stop: fine.stop ?? c.stop };
  }
  const value = obj.value(P);
  return {
    value: sign * value, pose: P.last(), crankDeg: P.lastQ().map((q) => q[0] * 180 / Math.PI), path: certified,
    stop: c.stop ?? mesh.stop,
    passes: { kinematic: sign * kin.value, mesh: sign * mesh.value, certified: sign * value },
  };
}

// The explorer's best nodes for each objective, with their paths from zero.
function trees(opts) {
  const { nodes, best } = explore(space, opts);
  return { nodes: best.map((k) => ({ pose: nodes[k].pose, crankDeg: nodes[k].crankDeg, path: pathTo(nodes, k) })) };
}

parentPort.on('message', (task) => {
  const t = performance.now();
  let out;
  try {
    out = 'home' in task ? run(tilt(space, space.platform(), task.home))
      : 'explore' in task ? trees(task.explore) : extreme(task.objective, task.seed);
  } catch (e) { out = { error: `${e.name}: ${e.message}` }; }
  parentPort.postMessage({ id: task.id, ms: performance.now() - t, ...out });
});
parentPort.postMessage({ ready: true });
