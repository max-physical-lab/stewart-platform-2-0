// Is a pose in the motion space, and how far can each axis move from it?
//   node design/reach.mjs x,y,z,roll,pitch,yaw [--kinematic] [--no-err]
// Walks from zero (pose 0) along the straight line (web/motion/space.js segment):
// where it stops and why; then from the pose it reached, each axis's
// feasible interval (slice; certified, or IK and tables only with
// --kinematic). The machine's space (the operational error ERR, web/motion/
// error.js), or the design's own geometry with --no-err. Prints the plain text and nothing else.
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { ERR } from '../web/motion/error.js';
import { stopText } from '../web/motion/kinematic.js';
import { makeSpace } from '../web/motion/space.js';
import { loadScene } from './scene.mjs';

const args = process.argv.slice(2), kinOnly = args.includes('--kinematic'), err = args.includes('--no-err') ? null : ERR;
const pose = (args.find((a) => !a.startsWith('--')) ?? '').split(',').map(Number);
if (pose.length !== 6 || !pose.every(Number.isFinite)) {
  console.error('usage: node design/reach.mjs x,y,z,roll,pitch,yaw [--kinematic] [--no-err]');
  process.exit(2);
}
const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const limits = makeLimits(file, scene.rig, { catalog: scene.catalog });
const space = makeSpace({ rig: scene.rig, collider: kinOnly ? null : makeCollider(scene), limits, err });
const P = space.platform(), f = (x) => x.toFixed(3);
const t = Date.now(), r = space.segment(P, pose);
console.log(r.stop ? `stopped at u = ${f(r.u)}: [${r.pose.map(f)}]\n  ${stopText(r.stop)}` : `reached [${r.pose.map(f)}]`);
console.log(`\naxis        min                                  max${kinOnly ? '   (kinematic only)' : ''}${err ? `   (error ${err.e} mm)` : ''}`);
for (const [k, name] of ['x mm', 'y mm', 'z mm', 'roll°', 'pitch°', 'yaw°'].entries()) {
  const end = (sign) => {
    let last = null;
    for (const y of space.slice(P, k, sign)) if ('value' in y) last = y;
    return last;
  };
  const [lo, hi] = [end(-1), end(1)];
  console.log(`${name.padEnd(7)} ${f(lo.value).padStart(9)}  ${stopText(lo.stop).slice(0, 26).padEnd(26)}  ${f(hi.value).padStart(9)}  ${stopText(hi.stop)}`);
}
console.log(`\n${((Date.now() - t) / 1000).toFixed(1)} s`);
