// Run motor-to-platform simulations on the built twin and summarize them.
//   node design/sim.mjs [--design r,beta[,e[,radius]]] [scenario[:key=value,…] …]   (default: all scenarios)
//   --design: simulate a plate design variant instead of the built twin
//   keys: rate (host Hz), speed (F5 RPM), acc (F5 0–255); assumptions:
//   J0 (rotor inertia, g·cm²; the measured torque and power ceilings stay in N·m, W), fill (printed-part effective fill, 0–1),
//   skew (seed: per-leg command delay drawn over the drive's tick phase,
//   td − 0.09 … td + 0.90 ms, a bus pair's second 0.24 ms later: balance/drive.py BENCH_SERVE)
//   -> design/out/sim_<scenario>[_<key><value>…][_r<r>_b<beta>_e<e>[_R<radius>]].json: the design
//   simulated (r, beta, e, plate radius), its home + the simulate() result
// Every run starts at rest at motion_space.json's home (npm run space) and
// plays the scenario as offsets from it; a design variant at the same pose
// (its own motion space is not computed: same command, another mechanism).
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { makePlatform } from '../web/kin/platform.js';
import { ASSUMED, mechModel, PRINT } from '../web/sim/params.js';
import { SCENARIOS } from '../web/sim/scenarios.js';
import { simulate } from '../web/sim/sim.js';
import { loadScene } from './scene.mjs';
import { builtExtension, currentDesign, designScene } from './variant.mjs';

function summary(name, res, mech) {
  const L = res.log.filter((r) => r.t >= 0);
  const err = (r) => r.pose.map((x, k) => x - r.target[k]);
  const max = (f) => Math.max(...L.map(f));
  return {
    name,
    poseErrMax: [0, 1, 2, 3, 4, 5].map((k) => +max((r) => Math.abs(err(r)[k])).toFixed(3)),
    // worst error vector norms: translation (mm), rotation (deg)
    poseErrNormMax: [0, 3].map((k) => +max((r) => Math.hypot(...err(r).slice(k, k + 3))).toFixed(3)),
    poseErrNormEnd: [0, 3].map((k) => +Math.hypot(...err(L[L.length - 1]).slice(k, k + 3)).toFixed(4)),
    crankErrMaxDeg: +max((r) => Math.max(...r.q.map((x, i) => Math.abs(x - r.qTarget[i])))) * 180 / Math.PI,
    crankRateMax: +max((r) => Math.max(...r.qd.map(Math.abs))).toFixed(3),
    motorRpmMax: +(max((r) => Math.max(...r.qd.map(Math.abs))) * mech.ratio * 60 / (2 * Math.PI)).toFixed(0),
    motorTorqueMax: +res.stats.peakTorque.toFixed(4), // over every DT step
    driveLoadMax: +res.stats.peakLoad.toFixed(3), // peak |α_cmd|/ceiling(ω): 1 = saturated (torque or voltage limit)
    torqueRateRms: +res.stats.torqueRateRms.toFixed(1), // N·m/s: chatter at the host rate
    poseErrRms: [0, 1, 2, 3, 4, 5].map((k) => +Math.sqrt(L.reduce((s, r) => s + err(r)[k] ** 2, 0) / L.length).toFixed(4)),
    torqueLimit: +res.saturation.toFixed(4),
    gravityCrankMax: +max((r) => Math.max(...r.gravity.map(Math.abs))).toFixed(4),
  };
}

// Per-leg command delays, seeded: the fit's td is the bench's tick phase (an F5
// served 0.334 ms after its send); a leg's own phase puts its F5 on the wire
// (0.244 ms; the second of a bus pair waits one more) and then up to one
// 0.995 ms tick before it is served (balance/drive.py BENCH_SERVE, K7).
function legDelays(td, seed, n = 6) {
  let x = Math.max(1, Math.round(seed));
  const rnd = () => (x = (x * 16807) % 2147483647) / 2147483647;
  return Array.from({ length: n }, (_, i) => td - 0.334e-3 + 0.244e-3 * (1 + (i % 2)) + 0.995e-3 * rnd());
}

async function main() {
  const argv = process.argv.slice(2), at = argv.indexOf('--design');
  let scene = await loadScene(), label = '';
  if (at >= 0) {
    const [r, beta, e = builtExtension(scene.rig), radius] = (argv.splice(at, 2)[1] ?? '').split(',').map(Number);
    if (![r, beta, e].every(Number.isFinite) || !(radius === undefined || radius > 0)) throw new Error('--design r,beta[,e[,radius]]');
    const d = designScene(scene, { r, beta, e, radius });
    if (!d) throw new Error(`design r=${r} beta=${beta} e=${e}: a leg cannot close at home`);
    scene = d; label = `_r${r}_b${beta}_e${e}${radius === undefined ? '' : `_R${radius}`}`;
  }
  const design = currentDesign(scene.rig); // recorded with every result
  const { params: servo0, fixed } = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url)));
  const space = JSON.parse(readFileSync(new URL('../web/assets/motion_space.json', import.meta.url)));
  if (!space.home) throw new Error('motion_space.json has no home: run `npm run space`');
  const home = space.home.pose;
  const P = makePlatform(scene.rig);
  mkdirSync(new URL('./out/', import.meta.url), { recursive: true });
  const names = argv.length ? argv : Object.keys(SCENARIOS);
  for (const arg of names) {
    const [name, kv = ''] = arg.split(':'), sc = SCENARIOS[name];
    if (!sc) throw new Error(`unknown scenario ${name}: ${Object.keys(SCENARIOS)}`);
    const opts = Object.fromEntries(kv.split(',').filter(Boolean).map((x) => {
      const [k, v] = x.split('=');
      if (!['rate', 'speed', 'acc', 'J0', 'fill', 'skew'].includes(k) || !Number.isFinite(+v)) throw new Error(`bad option ${x}`);
      return [k, +v];
    }));
    const tag = [name, ...Object.entries(opts).map(([k, v]) => `${k}${v}`)].join('_') + label;
    const { J0, fill, skew, ...run } = opts;
    if (skew !== undefined) run.td = legDelays(servo0.td, skew);
    const mech = mechModel(scene, scene.rig, { ...ASSUMED,
      rotorInertia: J0 === undefined ? ASSUMED.rotorInertia : J0 * 1e-7,
      density: { ...ASSUMED.density, matte: fill === undefined ? ASSUMED.density.matte : PRINT.density * fill } });
    const t0 = Date.now();
    const j = mech.rotorInertia, servo = J0 === undefined ? servo0
      : { ...servo0, amax: fixed.tau_max / j, pacc: fixed.p_acc_W / j, pbrk: fixed.p_brk_W / j };
    const res = simulate({ P, mech, servo, home, ...sc, ...run });
    writeFileSync(new URL(`./out/sim_${tag}.json`, import.meta.url), JSON.stringify({ design, home, ...res }));
    console.log(JSON.stringify({ ...summary(tag, res, mech), ...(run.td ? { tdMs: run.td.map((v) => +(v * 1e3).toFixed(2)) } : {}), ms: Date.now() - t0 }));
  }
}

await main();
