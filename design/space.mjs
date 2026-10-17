// The motion space's extremes -> web/assets/motion_space.json (after
// `npm run limits`; part of `npm run space`). Each pose axis and each
// crank angle, both ways, is pushed as far as any pose reached continuously
// from home allows (design/space_worker.mjs, in parallel):
//   extents[axis]  {min, max, at: {min, max}, stop: {min, max}}  mm / deg
//                  the slider spans: every other coordinate free (the
//                  current slice — the other five held — lies inside)
//   crank[leg]     {min, max}  deg (web/kin q[0] = the MJCF A joint's qpos):
//                  every crank angle seen at an extreme, widened by
//                  CRANK_MARGIN — the MJCF ctrlrange (twin/constrain.py)
//   signature      spaceSignature (assembly, joint tables, clearance)
//   node design/space.mjs [--workers N]
import { readFileSync, writeFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { makePool } from './method/pool.mjs';
import { stopText, CLEAR } from '../web/motion/kinematic.js';
import { spaceSignature } from '../web/motion/space.js';

export const CRANK_MARGIN = 2; // deg beyond every crank angle found: a pattern search finds local optima
const AXES = ['x', 'y', 'z', 'roll', 'pitch', 'yaw'];
const asset = (f) => JSON.parse(readFileSync(new URL(`../web/assets/${f}`, import.meta.url)));
const rig = asset('rig.json'), catalog = asset('catalog.json'), limits = asset('joint_limits.json');
const arg = process.argv.indexOf('--workers');
const n = arg > 0 ? +process.argv[arg + 1] : Math.max(1, Math.min(6, cpus().length - 1));

const t0 = Date.now();
const pool = await makePool(n, new URL('./space_worker.mjs', import.meta.url));
const tasks = [];
for (const [kind, count] of [['axis', 6], ['crank', rig.legs.length]]) {
  for (let index = 0; index < count; index++) {
    for (const sign of [-1, 1]) tasks.push({ kind, index, sign });
  }
}
const fmt = (x) => x.toFixed(3);
const results = await Promise.all(tasks.map((objective) => pool.run({ objective }).then((r) => {
  const name = objective.kind === 'axis' ? AXES[objective.index] : `crank ${objective.index}`;
  console.log(`${(objective.sign > 0 ? '+' : '-')}${name}`.padEnd(10), fmt(r.value).padStart(9),
    `(kinematic ${fmt(r.passes.kinematic)}, scan ${fmt(r.passes.mesh)})`, stopText(r.stop), `${(r.ms / 1000).toFixed(1)} s`);
  return { objective, ...r };
})));
await pool.close();

const pick = (kind, index, sign) => results.find((r) => r.objective.kind === kind && r.objective.index === index && r.objective.sign === sign);
const extents = AXES.map((_, k) => {
  const [lo, hi] = [pick('axis', k, -1), pick('axis', k, 1)];
  return { min: +fmt(lo.value), max: +fmt(hi.value), at: { min: lo.pose.map((x) => +fmt(x)), max: hi.pose.map((x) => +fmt(x)) },
    stop: { min: stopText(lo.stop), max: stopText(hi.stop) } };
});
const crank = rig.legs.map((_, leg) => {
  const seen = results.map((r) => r.crankDeg[leg]);
  return { min: +fmt(Math.min(...seen) - CRANK_MARGIN), max: +fmt(Math.max(...seen) + CRANK_MARGIN) };
});
writeFileSync(new URL('../web/assets/motion_space.json', import.meta.url), JSON.stringify({
  signature: spaceSignature(rig, catalog, limits), margin: CLEAR, crankMargin: CRANK_MARGIN, extents, crank,
}, null, 1));
console.log(`motion space in ${((Date.now() - t0) / 1000).toFixed(0)} s (${n} workers, busy ${(pool.busyMs() / 1000).toFixed(0)} s)`);
