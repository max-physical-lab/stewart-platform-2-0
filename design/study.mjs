// Top-plate design study over (r, β) — plate joint radius and pair half-angle
// — optionally with a crank extension e. Every design gets, on worker threads:
//   coverage    evaluate.mjs: rays through the task workspace, collisions,
//               joint ranges, reach (expensive: ~1 min per design)
//   full model  fullmodel.mjs: stiffness, acceleration, speed, gravity,
//               resolution with the geared SERVO42D drives (~0.2 s), worst
//               case over the task poses (`full`) and, with coverage, over
//               the poses the design actually reaches (`fullReach`: each
//               ray's samples scaled by min(s_ray, 1))
// -> design/out/<out>.json
//
//   node design/study.mjs --r 100:130:5 --beta 24:32:1 [--e 0] [--designs f.json]
//        [--workers n] [--out study] [--dirs 20] [--seed 11] [--refine 3]
//        [--coverage 1] [--full 1] [--home-only 0] [--reuse a.json,b.json]
// --reuse: take coverage (geometry only) from earlier runs of the same
// design (same rays: --dirs/--seed/--refine must match) instead of
// recomputing it — e.g. after a dynamics change. --home-only 1: coverage = the home pose only (one collision check; to
// bracket the smallest collision-free β fast). A range is `v` or `v0:v1:dv`; --designs (JSON [{r, beta, e?}]) replaces the
// grid. A design whose legs cannot close at home is reported `infeasible`;
// any failed (thrown) design makes the exit code non-zero, and nothing is
// written if every design failed.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { CylinderGeometry, Matrix4 } from 'three';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { directions, evaluate, HALF, reclassify } from './evaluate.mjs';
import { fullModel, taskPoses } from './fullmodel.mjs';
import { loadScene } from './scene.mjs';
import { currentDesign, extend, variant } from './variant.mjs';

const PLATE = 'platform/moving_plate';
const RIM = 3; // mm of plate beyond the outermost mount edge
const asset = (f) => JSON.parse(readFileSync(new URL(`../web/assets/${f}`, import.meta.url)));

// Plate disk for a design: radius covers every mount footprint + RIM.
export function plateFor(scene, rig) {
  const plate = scene.catalog.parts.find((e) => e.name === PLATE);
  const [lo, hi] = plate.bbox;
  let reach = 0;
  rig.legs.forEach((g) => {
    const M = new Matrix4().set(...g.mount.R[0], g.mount.t[0], ...g.mount.R[1], g.mount.t[1],
      ...g.mount.R[2], g.mount.t[2], 0, 0, 0, 1);
    for (const id of g.bodies.mount) {
      const pos = scene.geometries.get(id).attributes.position;
      for (let n = 0; n < pos.count; n++) {
        const x = pos.getX(n), y = pos.getY(n), z = pos.getZ(n), e = M.elements;
        reach = Math.max(reach, Math.hypot(e[0] * x + e[4] * y + e[8] * z + e[12],
          e[1] * x + e[5] * y + e[9] * z + e[13]));
      }
    }
  });
  const radius = reach + RIM, h = hi[2] - lo[2];
  const geo = new CylinderGeometry(radius, radius, h, 128).rotateX(Math.PI / 2)
    .translate(0, 0, (lo[2] + hi[2]) / 2);
  return { id: plate.id, radius, geo };
}

const COVERAGE = ['valid', 'faults', 'sMin', 'sMean', 'sigmaMinWorst', 'kappaWorst', 'home', 'rays'];
const designKey = (d) => [d.r, d.beta, d.e ?? 0].map((v) => (+v).toFixed(3)).join('/');

async function worker({ opts, reuse }) {
  const scene = await loadScene();
  const limits = makeLimits(asset('joint_limits.json'), scene.rig);
  const servo = asset('servo.json').params;
  const dirs = directions(opts.dirs, opts.seed), poses = taskPoses(dirs);
  const extended = new Map(); // e -> extended scene (mesh clones + BVHs are costly)
  function run(design) {
    if (!extended.has(design.e)) extended.set(design.e, extend(scene, scene.rig, design.e));
    const x = extended.get(design.e);
    const rig = variant(x.rig, design);
    if (!rig) return { design, infeasible: 'leg cannot close at home' };
    const plate = plateFor(x, rig);
    const geometries = new Map(x.geometries).set(plate.id, plate.geo);
    const t = Date.now(), out = { design, plateRadius: plate.radius };
    const prior = reuse?.[designKey(design)];
    if (prior) for (const k of COVERAGE) out[k] = prior[k];
    else if (opts.coverage) {
      Object.assign(out, evaluate(rig, makeCollider({ ...x, geometries, rig }), limits,
        opts.homeOnly ? [] : dirs, { refine: opts.refine }));
    }
    if (opts.full) {
      out.full = fullModel({ ...x, geometries }, rig, servo, poses);
      if (out.rays?.length) {
        const reach = [[0, 0, 0, 0, 0, 0], ...out.rays.flatMap((ray) => [0.5, 1].map((s) =>
          ray.dir.map((v, k) => v * s * Math.min(ray.s, 1) * HALF[k])))];
        out.fullReach = fullModel({ ...x, geometries }, rig, servo, reach);
      }
    }
    return { ...out, ms: Date.now() - t };
  }
  parentPort.on('message', (design) => {
    let out;
    try { out = run(design); } catch (e) { out = { design, error: `${e.name}: ${e.message}` }; }
    parentPort.postMessage(out);
  });
}

function range(text, name) {
  const v = String(text).split(':').map(Number);
  if (v.some((x) => !Number.isFinite(x)) || (v.length !== 1 && v.length !== 3)) throw new Error(`--${name} ${text}: want v or v0:v1:dv`);
  if (v.length === 1) return v;
  const [x0, x1, dx] = v;
  if (!(dx > 0) || x1 < x0) throw new Error(`--${name} ${text}: need dv > 0 and v1 >= v0`);
  const out = [];
  for (let x = x0; x <= x1 + 1e-9; x += dx) out.push(+x.toFixed(4));
  return out;
}

function parse(argv) {
  const a = { e: '0', workers: String(Math.max(1, cpus().length - 1)), out: 'study', dirs: '20', seed: '11',
    refine: '3', coverage: '1', full: '1', 'home-only': '0', reuse: '' };
  for (let i = 0; i < argv.length; i += 2) {
    const k = argv[i].replace(/^--/, '');
    if (!argv[i].startsWith('--') || argv[i + 1] === undefined || !(k in a || ['r', 'beta', 'designs'].includes(k))) {
      throw new Error(`bad argument ${argv[i]} (see the header of design/study.mjs)`);
    }
    a[k] = argv[i + 1];
  }
  const int = (k, min) => { const n = Number(a[k]); if (!Number.isInteger(n) || n < min) throw new Error(`--${k} ${a[k]}`); return n; };
  let designs;
  if (a.designs) designs = JSON.parse(readFileSync(a.designs)).map((d) => ({ e: 0, ...d }));
  else {
    if (!a.r || !a.beta) throw new Error('need --r and --beta (or --designs)');
    const [rs, bs, es] = [range(a.r, 'r'), range(a.beta, 'beta'), range(a.e, 'e')];
    if (es.some((e) => e < 0)) throw new Error('--e must be >= 0');
    designs = es.flatMap((e) => rs.flatMap((r) => bs.map((beta) => ({ r, beta, e }))));
  }
  const reuse = {}; // design key -> earlier result with full-ray coverage
  for (const f of a.reuse.split(',').filter(Boolean)) {
    for (const x of JSON.parse(readFileSync(f))) if (x.rays?.length) reuse[designKey(x.design)] = reclassify(x);
  }
  return { designs, out: a.out, workers: int('workers', 1), reuse: Object.keys(reuse).length ? reuse : null,
    opts: { dirs: int('dirs', 0), seed: int('seed', 1), refine: int('refine', 0),
      coverage: !!int('coverage', 0), full: !!int('full', 0), homeOnly: !!int('home-only', 0) } };
}

const fmt = (res) => {
  if (res.error || res.infeasible) return res.error ?? res.infeasible;
  const f = res.full, home = res.home?.violation, c = res.sMin === undefined ? '' : !res.rays.length
    ? `home ${home ? `${home.kind ?? home.type} ${home.a ?? ''} ${home.b ?? ''}` : 'clear'} `
    : `${res.valid ? 'VALID' : `faults ${res.faults}`} sMin ${res.sMin.toFixed(3)} σmin ${res.sigmaMinWorst.toExponential(2)} κ ${res.kappaWorst.toFixed(1)} `;
  return c + (f ? `K ${f.stiffT.toFixed(2)} N/mm ${f.stiffR.toFixed(2)} N·m/° a ${f.accT.toFixed(1)} m/s² ${f.accR.toFixed(0)} rad/s² ` : '')
    + `R ${res.plateRadius.toFixed(1)} (${res.ms} ms)`;
};

async function main() {
  const { designs, out, workers, opts, reuse } = parse(process.argv.slice(2));
  const queue = [{ ...currentDesign((await loadScene()).rig), e: 0, baseline: true }, ...designs];
  const total = queue.length, results = [];
  const report = (res) => {
    results.push(res);
    const d = res.design;
    console.log(`[${results.length}/${total}] e=${d.e} r=${d.r.toFixed(2)} β=${d.beta.toFixed(2)} ${fmt(res)}`);
  };
  await Promise.all(Array.from({ length: Math.min(workers, total) }, () => new Promise((done) => {
    const w = new Worker(new URL(import.meta.url), { workerData: { opts, reuse } });
    let current = null;
    const next = () => { current = queue.shift() ?? null; if (current) w.postMessage(current); else { w.terminate(); done(); } };
    w.on('message', (res) => { current = null; report(res); next(); });
    w.on('error', (e) => { // the worker is gone: its design is reported, the others carry on
      if (current) report({ design: current, error: `worker died: ${e.message}` });
      done();
    });
    next();
  })));
  for (const d of queue) report({ design: d, error: 'not run: every worker died' });
  const failed = results.filter((r) => r.error).length;
  if (failed) process.exitCode = 1;
  if (failed === results.length) { console.error('every design failed: nothing written'); return; }
  mkdirSync(new URL('./out/', import.meta.url), { recursive: true });
  writeFileSync(new URL(`./out/${out}.json`, import.meta.url), JSON.stringify(results));
  console.log(`${results.length - failed}/${results.length} designs -> design/out/${out}.json${failed ? ` (${failed} failed)` : ''}`);
}

if (isMainThread) await main(); else await worker(workerData);
