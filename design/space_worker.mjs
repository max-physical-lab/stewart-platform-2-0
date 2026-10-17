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
// An extreme: web/motion/extreme.js (three passes, a seed takes the kinematic climb's place).
import { readFileSync } from 'node:fs';
import { parentPort } from 'node:worker_threads';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { run } from '../web/motion/extent.js';
import { ERR } from '../web/motion/error.js';
import { explore, pathTo } from '../web/motion/explore.js';
import { extreme } from '../web/motion/extreme.js';
import { tilt } from '../web/motion/home.js';
import { makeSpace } from '../web/motion/space.js';
import { loadScene } from './scene.mjs';

const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const limits = makeLimits(file, scene.rig, { catalog: scene.catalog }); // stale -> throws
const space = makeSpace({ rig: scene.rig, collider: makeCollider(scene), limits, err: ERR });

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
      : 'explore' in task ? trees(task.explore) : extreme(space, task.objective, task.seed);
  } catch (e) { out = { error: `${e.name}: ${e.message}` }; }
  parentPort.postMessage({ id: task.id, ms: performance.now() - t, ...out });
});
parentPort.postMessage({ ready: true });
