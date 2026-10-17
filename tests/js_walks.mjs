// A sequence of walks on one platform of the machine's motion space, each
// {to, step?}: the result of each (for debugging space/ against the JS).
//   node tests/js_walks.mjs '<json [{to, step}, …]>'
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { ERR } from '../web/motion/error.js';
import { stopText } from '../web/motion/kinematic.js';
import { makeSpace } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const space = makeSpace({ rig: scene.rig, collider: makeCollider(scene), limits: makeLimits(file, scene.rig, { catalog: scene.catalog }), err: ERR });
const P = space.platform(), out = [];
for (const { to, step } of JSON.parse(process.argv[2])) {
  const r = space.segment(P, to, step ? { step } : {});
  out.push({ pose: r.pose, u: r.u, text: stopText(r.stop), stop: r.stop });
}
console.log(JSON.stringify(out));
