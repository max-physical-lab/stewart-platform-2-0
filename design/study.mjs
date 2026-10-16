// Design study over (r, β, e): top-plate radius and pair half-angle, crank
// extension along A. Every design is evaluated by evaluate.mjs on worker
// threads; results -> design/out/<out>.json.
//   node design/study.mjs r0:r1:dr beta0:beta1:dbeta [e0:e1:de] [workers] [out]   (e defaults to 0)
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { CylinderGeometry, Matrix4 } from 'three';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { evaluate } from './evaluate.mjs';
import { loadScene } from './scene.mjs';
import { currentDesign, extend, variant } from './variant.mjs';

const PLATE = 'platform/moving_plate';
const RIM = 3; // mm of plate beyond the outermost mount edge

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

async function worker() {
  const scene = await loadScene();
  const limits = makeLimits(JSON.parse(readFileSync(
    new URL('../web/assets/joint_limits.json', import.meta.url))), scene.rig);
  function run(design) {
    const x = extend(scene, scene.rig, design.e);
    const rig = variant(x.rig, design);
    if (!rig) return { design, error: 'leg cannot close at home' };
    const plate = plateFor(x, rig);
    const geometries = new Map(x.geometries).set(plate.id, plate.geo);
    const C = makeCollider({ ...x, geometries, rig });
    const t = Date.now();
    const res = evaluate(rig, C, limits);
    return { design, plateRadius: plate.radius, ms: Date.now() - t, ...res };
  }
  // a failing design is reported, not allowed to take the worker down
  parentPort.on('message', (design) => {
    let out;
    try { out = run(design); } catch (e) { out = { design, error: `${e.name}: ${e.message}` }; }
    parentPort.postMessage(out);
  });
}

async function main() {
  const range = (a) => { const [x0, x1, dx] = a.split(':').map(Number); const v = []; for (let x = x0; x <= x1 + 1e-9; x += dx) v.push(+x.toFixed(3)); return v; };
  const [rs, betas, es] = [2, 3, 4].map((k) => range(process.argv[k] ?? '0:0:1'));
  const n = Math.min(+(process.argv[5] ?? cpus().length - 1), rs.length * betas.length * es.length);
  const out = process.argv[6] ?? 'study';
  const base = currentDesign((await loadScene()).rig);
  const queue = [{ ...base, e: 0, baseline: true },
    ...es.flatMap((e) => rs.flatMap((r) => betas.map((beta) => ({ r, beta, e }))))];
  const results = [];
  const total = queue.length;
  await Promise.all(Array.from({ length: n }, () => new Promise((done) => {
    const w = new Worker(new URL(import.meta.url), { workerData: 'worker' });
    const next = () => (queue.length ? w.postMessage(queue.shift()) : (w.terminate(), done()));
    w.on('message', (res) => {
      results.push(res);
      const d = res.design;
      console.log(`[${results.length}/${total}] e=${d.e} r=${d.r.toFixed(1)} β=${d.beta.toFixed(1)} `
        + (res.error ?? `${res.valid ? 'VALID' : `faults ${res.faults}`} sMin ${res.sMin.toFixed(2)} sMean ${res.sMean.toFixed(2)} σmin ${res.sigmaMinWorst.toExponential(2)} κ ${res.kappaWorst.toFixed(1)} R ${res.plateRadius.toFixed(1)} (${res.ms} ms)`));
      next();
    });
    w.on('error', (e) => { console.error(e); done(); });
    next();
  })));
  mkdirSync(new URL('./out/', import.meta.url), { recursive: true });
  writeFileSync(new URL(`./out/${out}.json`, import.meta.url), JSON.stringify(results));
}

if (isMainThread) await main(); else if (workerData === 'worker') await worker();
