// Sweep every joint for its geometric range, and the partners of A and R3
// (collide/limits.js) at the motion space's clearance -> web/assets/joint_limits.json.
//   node design/limits.mjs        (run after `npm run build`; part of `npm run space`)
import { writeFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { legSignature, partnerSignature, sweepLimits, sweepPartners } from '../web/collide/limits.js';
import { CLEAR } from '../web/motion/kinematic.js';
import { loadScene } from './scene.mjs';

const scene = await loadScene();
const C = makeCollider(scene);
let t = Date.now();
const fmt = (e) => (e ? `${e.q.toFixed(2)}° (${e.a.split('/').slice(2).join('/')} × ${e.b.split('/').slice(2).join('/')})` : 'free');
const table = sweepLimits(C, scene.rig, (leg, r) =>
  console.log(`leg ${leg} ${r.joint.padEnd(2)}  min ${fmt(r.min)}  max ${fmt(r.max)}`));
console.log(`joints swept in ${((Date.now() - t) / 1000).toFixed(1)} s`);
t = Date.now();
const name = (n) => n.replace(/^legs\/leg_(\d+)\//, 'L$1 ');
const far = (e) => (e ? `${e.q.toFixed(2)}° (${name(e.a)} × ${name(e.b)})` : 'free');
const partners = sweepPartners(C, scene.rig, CLEAR, (leg, r) =>
  console.log(`leg ${leg} ${r.joint.padEnd(2)} partners  min ${far(r.min)}  max ${far(r.max)}`));
console.log(`partners swept in ${((Date.now() - t) / 1000).toFixed(1)} s`);
writeFileSync(new URL('../web/assets/joint_limits.json', import.meta.url), JSON.stringify({
  signature: legSignature(scene.rig), table,
  partners: { signature: partnerSignature(scene.rig, scene.catalog), margin: CLEAR, table: partners },
}, null, 1));
