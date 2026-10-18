// The JS walks every task's certified path of the Python motion space
// (design/out/space_tasks.json, space/pipeline.py) at its certify step, each
// from zero: where it ends and what stopped it (space/parity.py), with the
// signature of the space it walked.
//   node tests/js_certify.mjs [tasks.json] > out.json
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { ERR } from '../web/motion/error.js';
import { CLEAR, stopText } from '../web/motion/kinematic.js';
import { makeSpace, spaceSignature } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const tasks = JSON.parse(readFileSync(process.argv[2] ?? new URL('../design/out/space_tasks.json', import.meta.url)));
const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const space = makeSpace({ rig: scene.rig, collider: makeCollider(scene), limits: makeLimits(file, scene.rig, { catalog: scene.catalog }), err: ERR });
const out = [];
for (const t of tasks.tasks) {
  const P = space.platform(), t0 = performance.now();
  let stop = null, raw = null, reached = t.path.length - 1;
  for (let i = 1; i < t.path.length; i++) {
    const r = space.segment(P, t.path[i]);
    if (r.stop || r.u < 1) { stop = stopText(r.stop); raw = r.stop; reached = i - 1; break; }
  }
  out.push({ task: t.task, reached, of: t.path.length - 1, stop, raw, pose: P.last(), ms: performance.now() - t0 });
  console.error(t.task, reached, '/', t.path.length - 1, stop ?? 'free');
}
console.log(JSON.stringify({ signature: spaceSignature(scene.rig, scene.catalog, file, CLEAR, ERR), walks: out }));
