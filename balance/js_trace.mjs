// A web/sim scenario on the built twin, as JSON, for balance/validate.py.
//   node balance/js_trace.mjs <scenario> <rate Hz> <log period s> [home x,y,z,roll,pitch,yaw]
// (balance/validate.py). home: the pose the plant starts at rest at (default
// 0,0,0,0,0,0: where balance/plant.py boots); the scenario runs as offsets
// from it. Settles 0.3 s at home first (simulate's default). Prints
// {targets: [[t, pose] per host tick, t from the start of the run],
//  log: [{t, pose}] (t from the end of the settle), dt}: the pose each host
// tick sent, scheduled as sim.js does (the first servo step at or after each
// 1/rate tick), so another plant can be fed the very same commands.
import { readFileSync } from 'node:fs';
import { makePlatform } from '../web/kin/platform.js';
import { mechModel } from '../web/sim/params.js';
import { SCENARIOS } from '../web/sim/scenarios.js';
import { simulate } from '../web/sim/sim.js';
import { loadScene } from '../design/scene.mjs';

const [name, rate, logEvery] = [process.argv[2], +process.argv[3], +process.argv[4]];
const home = (process.argv[5] ?? '0,0,0,0,0,0').split(',').map(Number);
const sc = SCENARIOS[name];
if (!sc || sc.disturb) throw new Error(`scenario ${name}: need one without a disturbance`);
const scene = await loadScene();
const { params: servo } = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url)));
const settle = 0.3;
const res = simulate({ P: makePlatform(scene.rig), mech: mechModel(scene, scene.rig), servo, rate, home,
  trajectory: sc.trajectory, duration: sc.duration, settle, logEvery });
const targets = [];
for (let s = 0, next = 0; s * servo.dt <= settle + sc.duration + 1e-12; s++) {
  const t = s * servo.dt;
  if (t >= next - 1e-12) {
    next += 1 / rate;
    targets.push([t, t - settle < 0 ? home : sc.trajectory(t - settle).map((x, k) => home[k] + x)]);
  }
}
console.log(JSON.stringify({ targets, log: res.log.map((r) => ({ t: r.t, pose: r.pose })), dt: servo.dt }));
