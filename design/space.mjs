// The motion space's extremes -> web/assets/motion_space.json (after
// `npm run limits`; part of `npm run space`). Each pose axis and each
// crank angle, both ways, is climbed from home (design/space_worker.mjs,
// in parallel; web/motion/extent.js: a local optimum, so a lower bound):
//   extents[axis]  {min, max, at: {min, max}, by: {min, max}, stop: {min, max}}
//                  mm / deg, every other coordinate free: the farthest
//                  certified pose ANY task reached (by: which task; stop: what
//                  stopped that task), so one task stuck at a vertex (−z, where
//                  six R1 stops meet) does not hide another's farther pose
//   crank[leg]     {min, max}  deg (web/kin q[0] = the MJCF A joint's qpos):
//                  every crank angle seen at any task's certified pose,
//                  widened by CRANK_MARGIN — the MJCF ctrlrange (twin/constrain.py),
//                  a servo soft limit, never the feasibility test (the
//                  kinematic climbs' angles reach ±180°: no limit at all)
//   signature      spaceSignature (assembly, joint tables, clearance, error)
//   margin, err    the clearance and the operational error (web/motion/error.js ERR)
// The machine's space: every pose of the error ball around a pose must be feasible.
//   node design/space.mjs [--workers N]
import { readFileSync, writeFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { makePool } from './method/pool.mjs';
import { stopText, CLEAR } from '../web/motion/kinematic.js';
import { ERR } from '../web/motion/error.js';
import { spaceSignature } from '../web/motion/space.js';

// deg beyond every crank angle seen: the search's spread — one task's extreme
// on rotation-equivalent legs differed by up to 7° (+crank 0 69.4, +crank 4
// 76.4); a soft limit too tight would clamp feasible commands in MuJoCo
export const CRANK_MARGIN = 10;
const AXES = ['x', 'y', 'z', 'roll', 'pitch', 'yaw'];
const asset = (f) => JSON.parse(readFileSync(new URL(`../web/assets/${f}`, import.meta.url)));
const rig = asset('rig.json'), catalog = asset('catalog.json'), limits = asset('joint_limits.json');
const arg = process.argv.indexOf('--workers');
const n = arg > 0 ? Number(process.argv[arg + 1]) : Math.max(1, Math.min(6, cpus().length - 1));
if (!Number.isInteger(n) || n < 1) {
  console.error(`--workers ${process.argv[arg + 1]}: want a positive integer`);
  process.exit(2);
}

const t0 = Date.now();
const pool = await makePool(n, new URL('./space_worker.mjs', import.meta.url));
const tasks = [];
for (const [kind, count] of [['axis', 6], ['crank', rig.legs.length]]) {
  for (let index = 0; index < count; index++) {
    for (const sign of [-1, 1]) tasks.push({ kind, index, sign });
  }
}
const fmt = (x) => x.toFixed(3);
const label = ({ kind, index, sign }) => `${sign > 0 ? '+' : '-'}${kind === 'axis' ? AXES[index] : `crank ${index}`}`;
const results = await Promise.all(tasks.map((objective) => pool.run({ objective }).then((r) => {
  console.log(label(objective).padEnd(10), fmt(r.value).padStart(9),
    `(kinematic ${fmt(r.passes.kinematic)}, scan ${fmt(r.passes.mesh)})`, stopText(r.stop), `${(r.ms / 1000).toFixed(1)} s`);
  return { objective, ...r };
})));
await pool.close();

const extents = AXES.map((_, k) => {
  const by = (better) => results.reduce((a, r) => (better(r.pose[k], a.pose[k]) ? r : a));
  const [lo, hi] = [by((x, y) => x < y), by((x, y) => x > y)];
  return { min: +fmt(lo.pose[k]), max: +fmt(hi.pose[k]),
    at: { min: lo.pose.map((x) => +fmt(x)), max: hi.pose.map((x) => +fmt(x)) },
    by: { min: label(lo.objective), max: label(hi.objective) },
    stop: { min: stopText(lo.stop), max: stopText(hi.stop) } };
});
const crank = rig.legs.map((_, leg) => {
  const seen = results.map((r) => r.crankDeg[leg]);
  return { min: +fmt(Math.min(...seen) - CRANK_MARGIN), max: +fmt(Math.max(...seen) + CRANK_MARGIN) };
});
writeFileSync(new URL('../web/assets/motion_space.json', import.meta.url), JSON.stringify({
  signature: spaceSignature(rig, catalog, limits, CLEAR, ERR), margin: CLEAR, err: ERR, crankMargin: CRANK_MARGIN, extents, crank,
}, null, 1));
console.log(`motion space in ${((Date.now() - t0) / 1000).toFixed(0)} s (${n} workers, busy ${(pool.busyMs() / 1000).toFixed(0)} s)`);
