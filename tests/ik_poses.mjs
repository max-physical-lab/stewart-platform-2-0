// CLI for the Python tests: web/kin IK at given poses, as JSON on stdout.
//   node tests/ik_poses.mjs <rig.json> '[[x,y,z,r,p,y], …]' [walk]
// Each pose is solved from home (fresh platform), as a user would command it;
// with `walk`, one platform solves them in turn (the ghost's drag: tests/test_ik_parity.py).
// Transforms are {R: row-major 9, t} in mm: bodies[leg][k] = chain body k
// (crank … mount) relative to its CAD placement; Tp = the plate motion.
import { readFileSync } from 'node:fs';
import { makePlatform } from '../web/kin/platform.js';

const rig = JSON.parse(readFileSync(process.argv[2]));
const poses = JSON.parse(process.argv[3]);
const homeQ = makePlatform(rig).lastQ(); // a fresh platform sits on the home branch
const one = process.argv[4] === 'walk' ? makePlatform(rig) : null;
const solved = poses.map((pose) => {
  const r = (one ?? makePlatform(rig)).solve(pose);
  return { pose, ok: r.ok, legs: r.legs.map((l) => l.ok), crankDeg: r.crankDeg, Tp: r.Tp, plate: r.plate,
    q: r.legs.map((l) => l.q), bodies: r.legs.map((l) => l.bodies) };
});
console.log(JSON.stringify({ homeQ, solved }));
