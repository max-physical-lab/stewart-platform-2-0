// Sweep every joint for its geometric range -> web/assets/joint_limits.json.
//   node design/limits.mjs        (run after `npm run build`)
import { writeFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { legSignature, sweepLimits } from '../web/collide/limits.js';
import { loadScene } from './scene.mjs';

const scene = await loadScene();
const C = makeCollider(scene);
const t = Date.now();
const fmt = (e) => (e ? `${e.q.toFixed(2)}° (${e.a.split('/').slice(2).join('/')} × ${e.b.split('/').slice(2).join('/')})` : 'free');
const table = sweepLimits(C, scene.rig, (leg, r) =>
  console.log(`leg ${leg} ${r.joint.padEnd(2)}  min ${fmt(r.min)}  max ${fmt(r.max)}`));
writeFileSync(new URL('../web/assets/joint_limits.json', import.meta.url),
  JSON.stringify({ signature: legSignature(scene.rig), table }, null, 1));
console.log(`swept in ${((Date.now() - t) / 1000).toFixed(1)} s`);
