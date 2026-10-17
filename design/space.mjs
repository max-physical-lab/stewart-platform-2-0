// The motion space's extremes -> web/assets/motion_space.json (after
// `npm run limits`; part of `npm run space`). Each pose axis and each
// crank angle, both ways, is climbed from zero, pose 0 (design/space_worker.mjs,
// in parallel; web/motion/extent.js: a local optimum, so a lower bound):
// Beyond the climbs, symmetric images and random trees seed them again (reseed below).
//   extents[axis]  {min, max, at: {min, max}, by: {min, max}, stop: {min, max}}
//                  mm / deg, every other coordinate free: the farthest
//                  certified pose ANY task reached (by: which task; stop: what
//                  stopped that task), so one task stuck at a vertex (−z, where
//                  six R1 stops meet) does not hide another's farther pose
//   crank[leg]     {min, max}  deg (web/kin q[0] = the MJCF A joint's qpos):
//                  every crank angle seen at a certified pose or an explorer's
//                  node, and at their images under the machine's symmetries
//                  (symmetry.js: equivalent legs get one range), widened by
//                  CRANK_MARGIN — the MJCF ctrlrange (twin/constrain.py), a
//                  servo soft limit that must never be tighter than a feasible
//                  command, never the feasibility test (a lower bound plus a
//                  margin: joint A has no partner range, so no cheap upper one)
//   home           {pose, cone, area, worst: {phi, stop}, bases: [{z0, cone, area} | {z0, stop}]}:
//                  web/motion/home.js — (0, 0, z0) with the widest certified
//                  tilt cone (area the tie-break), z0 on a 5 mm grid, then ±1.25,
//                  ±2.5 mm around the best
//   signature      spaceSignature (assembly, joint tables, clearance, error)
//   margin, err    the clearance and the operational error (web/motion/error.js ERR)
// The machine's space: every pose of the error ball around a pose must be feasible.
//   node design/space.mjs [--workers N]
import { readFileSync, writeFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { makePool } from './method/pool.mjs';
import { stopText, CLEAR } from '../web/motion/kinematic.js';
import { ERR } from '../web/motion/error.js';
import { best } from '../web/motion/home.js';
import { spaceSignature } from '../web/motion/space.js';
import { crankAt, symmetries } from '../web/motion/symmetry.js';

// deg beyond every crank angle seen: the search's spread — after the symmetric
// reseeding the extremes of equivalent legs still differ by up to 22° (even legs'
// max: +crank 0 73.3, 2 74.0, 4 64.2, and mirrored 1, 3, 5 −74.5, −72.4, −51.9);
// the union over the symmetries removes that, 10° is for what no run has seen;
// a soft limit too tight would clamp feasible commands in MuJoCo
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

// A climb is a local optimum, and the machine's walls (a clearance that
// bulges across a slide) stop one leg's task where its symmetric image got
// past (legs 0→2→4 rotate into each other, 0↔1 mirror: symmetry.js). Each
// objective is started again, up to ROUNDS times, from the images of every
// certified result and every explorer node that reach farther for it (the
// best SEEDS), by walking the image's path (a seed), until none does.
const SEEDS = 1, ROUNDS = 2, EPS = 2; // an image must beat the result by this much (mm, deg)
const EXPLORERS = 6, EXPLORE_N = 400; // random trees (space_worker.mjs explore) whose best nodes are seeds too
const G = symmetries(rig);
const worth = (o, r) => (o.kind === 'axis' ? o.sign * r.pose[o.index] : o.sign * r.crankDeg[o.index]);
const image = (g, r) => ({ pose: g.pose(r.pose), crankDeg: r.crankDeg.map((_, i) => crankAt(g, r.crankDeg, i)), path: r.path.map(g.pose) });
async function reseed(results, nodes) {
  const pool_ = [...results, ...nodes], tried = new Set();
  for (let round = 1; round <= ROUNDS; round++) {
    const jobs = results.flatMap((best_, n) => {
      const o = best_.objective;
      return pool_.flatMap((r, m) => G.map((g) => ({ r, m, g, im: image(g, r) })))
        .filter(({ m, g, im }) => !tried.has(`${n}:${m}:${g.name}`) && worth(o, im) > worth(o, best_) + EPS)
        .sort((a, b) => worth(o, b.im) - worth(o, a.im)).slice(0, SEEDS)
        .map(({ r, m, g, im }) => { tried.add(`${n}:${m}:${g.name}`); return { n, o, r, g, im }; });
    });
    if (!jobs.length) break;
    const found = await Promise.all(jobs.map(({ n, o, r, g, im }) => pool.run({ objective: o, seed: im.path }).then((x) => {
      console.log(`round ${round} ${label(o).padEnd(9)} from ${label(r.objective)} via ${g.name}:`.padEnd(46),
        fmt(o.sign * worth(o, results[n])).padStart(9), '->', fmt(o.sign * worth(o, x)).padStart(9), stopText(x.stop), `${(x.ms / 1000).toFixed(1)} s`);
      return { n, x: { objective: o, ...x } };
    })));
    for (const { n, x } of found) {
      pool_.push(x);
      if (worth(x.objective, x) > worth(x.objective, results[n])) results[n] = x;
    }
  }
  return results.concat(pool_.slice(results.length + nodes.length)); // every certified result: the extents take the farthest pose of any
}

const t0 = Date.now();
const pool = await makePool(n, new URL('./space_worker.mjs', import.meta.url));
const tasks = [];
for (const [kind, count] of [['axis', 6], ['crank', rig.legs.length]]) {
  for (let index = 0; index < count; index++) {
    for (const sign of [-1, 1]) tasks.push({ kind, index, sign });
  }
}
tasks.sort((a, b) => (b.kind === 'axis' && b.index === 5) - (a.kind === 'axis' && a.index === 5)); // yaw takes 4–19 min, the rest 1–3: first, so it overlaps the others
const fmt = (x) => x.toFixed(3);
const label = ({ kind, index, sign }) => kind === 'explore' ? 'explore' : `${sign > 0 ? '+' : '-'}${kind === 'axis' ? AXES[index] : `crank ${index}`}`;
const base = (z0) => pool.run({ home: z0 }).then((r) => {
  console.log(`home z0 ${String(z0).padStart(5)}`, r.stop ? `unreachable: ${stopText(r.stop)}`
    : `cone ${r.cone.toFixed(2)}° (φ ${r.worst.phi}°: ${stopText(r.worst.stop)}), area ${r.area.toFixed(0)} deg²`, `${(r.ms / 1000).toFixed(1)} s`);
  return r;
});
const refined = (coarse) => { // around the best coarse base, while the extents still run
  const z1 = best(coarse).z0;
  return Promise.all([-2.5, -1.25, 1.25, 2.5].map((d) => z1 + d).filter((z) => z >= 0).map(base))
    .then((fine) => [...coarse, ...fine].sort((a, b) => a.z0 - b.z0));
};
const [first, bases, trees] = await Promise.all([
  Promise.all(tasks.map((objective) => pool.run({ objective }).then((r) => {
    console.log(label(objective).padEnd(10), fmt(r.value).padStart(9),
      `(kinematic ${fmt(r.passes.kinematic)}, scan ${fmt(r.passes.mesh)})`, stopText(r.stop), `${(r.ms / 1000).toFixed(1)} s`);
    return { objective, ...r };
  }))),
  Promise.all(Array.from({ length: 13 }, (_, i) => base(5 * i))).then(refined),
  Promise.all(Array.from({ length: EXPLORERS }, (_, i) => pool.run({ explore: { n: EXPLORE_N, seed: i + 1 } }))),
]);
const nodes = trees.flatMap((t) => t.nodes.map((x) => ({ objective: { kind: 'explore' }, ...x })));
const results = await reseed(first, nodes);
await pool.close();
const h = best(bases);
const home = { pose: [0, 0, h.z0, 0, 0, 0], cone: +fmt(h.cone), area: +h.area.toFixed(1),
  worst: { phi: h.worst.phi, stop: stopText(h.worst.stop) },
  bases: bases.map((r) => (r.stop ? { z0: r.z0, stop: stopText(r.stop) } : { z0: r.z0, cone: +fmt(r.cone), area: +r.area.toFixed(1) })) };
console.log(`home z0 ${h.z0} mm: cone ${h.cone.toFixed(2)}°, area ${h.area.toFixed(0)} deg²`);

const extents = AXES.map((_, k) => {
  const by = (better) => results.reduce((a, r) => (better(r.pose[k], a.pose[k]) ? r : a));
  const [lo, hi] = [by((x, y) => x < y), by((x, y) => x > y)];
  return { min: +fmt(lo.pose[k]), max: +fmt(hi.pose[k]),
    at: { min: lo.pose.map((x) => +fmt(x)), max: hi.pose.map((x) => +fmt(x)) },
    by: { min: label(lo.objective), max: label(hi.objective) },
    stop: { min: stopText(lo.stop), max: stopText(hi.stop) } };
});
// every crank angle seen at a certified pose or an explorer's node, and at the
// images of those under the machine's symmetries (legs permuted, mirror reversed)
const crank = rig.legs.map((_, leg) => {
  const seen = [...results, ...nodes].flatMap((r) => G.map((g) => crankAt(g, r.crankDeg, leg)));
  return { min: +fmt(Math.min(...seen) - CRANK_MARGIN), max: +fmt(Math.max(...seen) + CRANK_MARGIN) };
});
writeFileSync(new URL('../web/assets/motion_space.json', import.meta.url), JSON.stringify({
  signature: spaceSignature(rig, catalog, limits, CLEAR, ERR), margin: CLEAR, err: ERR, crankMargin: CRANK_MARGIN, extents, crank, home,
}, null, 1));
console.log(`motion space in ${((Date.now() - t0) / 1000).toFixed(0)} s (${n} workers, busy ${(pool.busyMs() / 1000).toFixed(0)} s)`);
