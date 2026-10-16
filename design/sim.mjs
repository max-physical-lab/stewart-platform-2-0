// Run motor-to-platform simulations on the built twin and summarize them.
//   node design/sim.mjs [scenario[:key=value,…] …]   (default: all scenarios)
//   keys: rate (host Hz), speed (F5 RPM), acc (F5 0–255); assumptions:
//   J0 (rotor inertia, g·cm²), fill (printed-part effective fill, 0–1)
//   -> design/out/sim_<scenario>[_<key><value>…].json
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { makePlatform } from '../web/kin/platform.js';
import { ASSUMED, mechModel, PRINT } from '../web/sim/params.js';
import { SCENARIOS } from '../web/sim/scenarios.js';
import { simulate } from '../web/sim/sim.js';
import { loadScene } from './scene.mjs';

function summary(name, res, mech) {
  const L = res.log.filter((r) => r.t >= 0);
  const err = (r) => r.pose.map((x, k) => x - r.target[k]);
  const max = (f) => Math.max(...L.map(f));
  return {
    name,
    poseErrMax: [0, 1, 2, 3, 4, 5].map((k) => +max((r) => Math.abs(err(r)[k])).toFixed(3)),
    // worst error vector norms: translation (mm), rotation (deg)
    poseErrNormMax: [0, 3].map((k) => +max((r) => Math.hypot(...err(r).slice(k, k + 3))).toFixed(3)),
    crankErrMaxDeg: +max((r) => Math.max(...r.q.map((x, i) => Math.abs(x - r.qTarget[i])))) * 180 / Math.PI,
    crankRateMax: +max((r) => Math.max(...r.qd.map(Math.abs))).toFixed(3),
    motorRpmMax: +(max((r) => Math.max(...r.qd.map(Math.abs))) * mech.ratio * 60 / (2 * Math.PI)).toFixed(0),
    motorTorqueMax: +res.stats.peakTorque.toFixed(4), // over every DT step
    torqueRateRms: +res.stats.torqueRateRms.toFixed(1), // N·m/s: chatter at the host rate
    poseErrRms: [0, 1, 2, 3, 4, 5].map((k) => +Math.sqrt(L.reduce((s, r) => s + err(r)[k] ** 2, 0) / L.length).toFixed(4)),
    torqueLimit: +res.saturation.toFixed(4),
    gravityCrankMax: +max((r) => Math.max(...r.gravity.map(Math.abs))).toFixed(4),
  };
}

async function main() {
  const scene = await loadScene();
  const servo = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url))).params;
  const P = makePlatform(scene.rig);
  mkdirSync(new URL('./out/', import.meta.url), { recursive: true });
  const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(SCENARIOS);
  for (const arg of names) {
    const [name, kv = ''] = arg.split(':'), sc = SCENARIOS[name];
    if (!sc) throw new Error(`unknown scenario ${name}: ${Object.keys(SCENARIOS)}`);
    const opts = Object.fromEntries(kv.split(',').filter(Boolean).map((x) => {
      const [k, v] = x.split('=');
      if (!['rate', 'speed', 'acc', 'J0', 'fill'].includes(k) || !Number.isFinite(+v)) throw new Error(`bad option ${x}`);
      return [k, +v];
    }));
    const tag = [name, ...Object.entries(opts).map(([k, v]) => `${k}${v}`)].join('_');
    const { J0, fill, ...run } = opts;
    const mech = mechModel(scene, scene.rig, { ...ASSUMED,
      rotorInertia: J0 === undefined ? ASSUMED.rotorInertia : J0 * 1e-7,
      density: { ...ASSUMED.density, matte: fill === undefined ? ASSUMED.density.matte : PRINT.density * fill } });
    const t0 = Date.now();
    const res = simulate({ P, mech, servo, ...sc, ...run });
    writeFileSync(new URL(`./out/sim_${tag}.json`, import.meta.url), JSON.stringify(res));
    console.log(JSON.stringify({ ...summary(tag, res, mech), ms: Date.now() - t0 }));
  }
}

await main();
