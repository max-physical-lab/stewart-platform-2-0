// Top-plate design study over (r, β) — plate joint radius and pair half-angle
// — optionally with a crank extension e. Every design gets, on worker threads:
//   coverage    evaluate.mjs: rays through the task workspace, collisions,
//               joint ranges, reach (the cost: ~5 s per design on 32 rays,
//               ~30 s single-threaded on 212 rays at refine 6)
//   full model  fullmodel.mjs: stiffness, acceleration, speed, gravity,
//               resolution with the geared SERVO42D drives (~1 s), worst
//               case over the task poses (`full`) and, with coverage, over
//               the poses the design actually reaches (`fullReach`: each
//               ray's samples scaled by min(s_ray, 1))
// -> design/out/<out>.json
//
//   node design/study.mjs --r 100:130:5 --beta 8:16:1 [--e 5:20:5] [--designs f.json]
//        [--workers n] [--out study] [--dirs 20] [--seed 11] [--refine 3]
//        [--coverage 1] [--full 1] [--home-only 0] [--reuse a.json,b.json] [--radius 140]
// --reuse: take coverage (geometry only) from earlier runs (.json/.jsonl) of the same
// design instead of recomputing it — e.g. after a dynamics change; only runs
// on the same rays (--dirs/--seed directions and --refine) are taken. --home-only 1: coverage = the home pose only (one collision check; to
// bracket the smallest collision-free β fast). A range is `v`, `v0:v1:dv` or `a,b,c`; --designs (JSON [{r, beta, e?, radius?}]) replaces the
// grid; e is the total crank extension, at least and by default the built one (rig.crank_extension).
// --radius (mm): every design's plate disk (a stock size) instead of the smallest
// one covering its mounts; the baseline is always the built plate (rig.platform.radius).
// A design whose legs cannot close at home is reported `infeasible`;
// any failed (thrown) design makes the exit code non-zero, and nothing is
// written if every design failed. Results also stream to design/out/<out>.jsonl
// as they arrive (an interrupted run keeps what it finished).
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { COVERAGE, directions, evaluate, reclassify } from './evaluate.mjs';
import { fullModel, reachPoses, taskPoses } from './fullmodel.mjs';
import { range } from './cli.mjs';
import { loadScene } from './scene.mjs';
import { currentDesign, designScene, extend } from './variant.mjs';

const asset = (f) => JSON.parse(readFileSync(new URL(`../web/assets/${f}`, import.meta.url)));

const designKey = (d) => {
  if (![d.r, d.beta, d.e].every(Number.isFinite)) throw new Error(`design without r, beta, e: ${JSON.stringify(d)}`);
  return [d.r, d.beta, d.e, ...(d.radius === undefined ? [] : [d.radius])].map((v) => v.toFixed(3)).join('/');
};

async function worker({ opts, reuse }) {
  const scene = await loadScene();
  const limits = makeLimits(asset('joint_limits.json'), scene.rig);
  const servo = asset('servo.json').params;
  const dirs = directions(opts.dirs, opts.seed), poses = taskPoses(dirs);
  const extended = new Map(); // e -> extended scene (mesh clones + BVHs are costly)
  function run(design) {
    if (!extended.has(design.e)) extended.set(design.e, extend(scene, scene.rig, design.e));
    const d = designScene(scene, design, extended.get(design.e));
    if (!d) return { design, infeasible: 'leg cannot close at home' };
    const { rig } = d;
    const t = Date.now(), out = { design, plateRadius: d.plateRadius };
    const prior = reuse?.[designKey(design)];
    if (prior) for (const k of COVERAGE) out[k] = prior[k];
    else if (opts.coverage) {
      Object.assign(out, evaluate(rig, makeCollider(d), limits,
        opts.homeOnly ? [] : dirs, { refine: opts.refine }), { refine: opts.refine });
    }
    if (opts.full) {
      out.full = fullModel(d, rig, servo, poses);
      if (out.rays?.length) out.fullReach = fullModel(d, rig, servo, reachPoses(out.rays));
    }
    return { ...out, ms: Date.now() - t };
  }
  parentPort.on('message', (design) => {
    let out;
    try { out = run(design); } catch (e) { out = { design, error: `${e.name}: ${e.message}` }; }
    parentPort.postMessage(out);
  });
}

function parse(argv) {
  const a = { e: '', workers: String(Math.max(1, cpus().length - 1)), out: 'study', dirs: '20', seed: '11',
    refine: '3', coverage: '1', full: '1', 'home-only': '0', reuse: '', radius: '' };
  for (let i = 0; i < argv.length; i += 2) {
    const k = argv[i].replace(/^--/, '');
    if (!argv[i].startsWith('--') || argv[i + 1] === undefined || !(k in a || ['r', 'beta', 'designs'].includes(k))) {
      throw new Error(`bad argument ${argv[i]} (see the header of design/study.mjs)`);
    }
    a[k] = argv[i + 1];
  }
  const int = (k, min) => { const n = Number(a[k]); if (!Number.isInteger(n) || n < min) throw new Error(`--${k} ${a[k]}`); return n; };
  let designs;
  if (a.designs) designs = JSON.parse(readFileSync(a.designs)).map((d) => ({ e: null, ...d }));
  else {
    if (!a.r || !a.beta) throw new Error('need --r and --beta (or --designs)');
    const [rs, bs, es] = [range(a.r, 'r'), range(a.beta, 'beta'), a.e ? range(a.e, 'e') : [null]];
    designs = es.flatMap((e) => rs.flatMap((r) => bs.map((beta) => ({ r, beta, e }))));
  }
  if (a.radius) {
    const radius = Number(a.radius);
    if (!(radius > 0)) throw new Error(`--radius ${a.radius}`);
    designs = designs.map((d) => ({ ...d, radius }));
  }
  const opts = { dirs: int('dirs', 0), seed: int('seed', 1), refine: int('refine', 0),
    coverage: !!int('coverage', 0), full: !!int('full', 0), homeOnly: !!int('home-only', 0) };
  const dirs = directions(opts.dirs, opts.seed);
  const same = (x) => (x.refine ?? 3) === opts.refine && x.rays.length === dirs.length // runs before `refine` was stored used 3
    && x.rays.every((r, i) => r.dir.every((v, k) => Math.abs(v - dirs[i][k]) < 1e-12));
  const reuse = {}; // design key -> earlier result with full-ray coverage on the same rays
  let other = 0;
  for (const f of a.reuse.split(',').filter(Boolean)) {
    const text = readFileSync(f, 'utf8');
    const all = f.endsWith('.jsonl') ? text.split('\n').filter(Boolean).map((l) => JSON.parse(l)) : JSON.parse(text);
    for (const x of all) if (x.rays?.length) { if (same(x)) reuse[designKey(x.design)] = reclassify(x); else other++; }
  }
  if (other) console.log(`--reuse: ${other} results on other rays not reused`);
  return { designs, out: a.out, workers: int('workers', 1), reuse: Object.keys(reuse).length ? reuse : null, opts };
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
  const built = currentDesign((await loadScene()).rig); // e null -> the built extension
  const low = designs.filter((d) => d.e !== null && !(d.e >= built.e));
  if (low.length) throw new Error(`e is the total extension, >= the built ${built.e} mm: ${JSON.stringify(low.slice(0, 3))}`);
  const queue = [{ ...built, baseline: true }, ...designs.map((d) => ({ ...d, e: d.e ?? built.e }))];
  const total = queue.length, results = [];
  mkdirSync(new URL('./out/', import.meta.url), { recursive: true });
  const stream = new URL(`./out/${out}.jsonl`, import.meta.url);
  writeFileSync(stream, '');
  const report = (res) => {
    results.push(res);
    appendFileSync(stream, `${JSON.stringify(res)}\n`);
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
  writeFileSync(new URL(`./out/${out}.json`, import.meta.url), JSON.stringify(results));
  console.log(`${results.length - failed}/${results.length} designs -> design/out/${out}.json${failed ? ` (${failed} failed)` : ''}`);
}

if (isMainThread) await main(); else await worker(workerData);
