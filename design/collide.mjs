// Collision report from the command line (part names, kinds, clearances).
//   node design/collide.mjs cad              the CAD file as modeled
//   node design/collide.mjs 0,0,0,0,0,0 …    poses relative to zero (pose 0)
import { makeCollider } from '../web/collide/engine.js';
import { makePlatform } from '../web/kin/platform.js';
import { cadState, poseState } from '../web/kin/placement.js';
import { loadScene } from './scene.mjs';

const scene = await loadScene();
let t = Date.now();
const C = makeCollider(scene);
console.log(`BVH ${Date.now() - t} ms`);
const P = makePlatform(scene.rig);
for (const arg of process.argv.slice(2)) {
  let state;
  if (arg === 'cad') state = cadState(scene.rig);
  else {
    const r = P.solve(arg.split(',').map(Number));
    if (!r.ok) { console.log(`${arg}: unreachable legs ${r.legs.flatMap((l, i) => (l.ok ? [] : [i]))}`); continue; }
    state = poseState(scene.rig, r);
  }
  t = Date.now();
  const rep = C.check(state);
  console.log(`\n== ${arg}  (${Date.now() - t} ms)  collisions ${rep.collisions.length}, min clearance ${rep.minClearance.toFixed(2)} mm`);
  for (const c of rep.collisions) console.log(`  X ${c.kind.padEnd(11)} ${c.a}  <->  ${c.b}  (${c.count} segs)`);
  for (const n of rep.near.slice(0, 8)) console.log(`  ~ ${n.kind.padEnd(11)} ${n.a}  <->  ${n.b}  ${n.d.toFixed(2)} mm`);
}
