// A web/sim scenario on the built twin, as JSON, for balance/validate.py.
//   node balance/js_trace.mjs <scenario> <rate Hz> <log period s> <home x,y,z,roll,pitch,yaw>
// home: the plant's (balance/plant.py: motion_space.json's). The run starts
// at rest at zero, where the plant boots, as the machine does: it settles
// 0.3 s (simulate's default), moves to home along a min-jerk line in
// APPROACH s, holds it HOLD s, then runs the scenario as offsets from home.
// Prints {targets: [[t, pose] per host tick, t from the start of the run],
//  log: [{t, pose}] (t from the end of the settle), dt, home, settle, start
// (the scenario's start on the log's clock)}: the pose each host tick sent,
// scheduled as sim.js does (the first servo step at or after each 1/rate
// tick), so another plant can be fed the very same commands.
import { readFileSync } from 'node:fs';
import { makePlatform } from '../web/kin/platform.js';
import { mechModel } from '../web/sim/params.js';
import { SCENARIOS } from '../web/sim/scenarios.js';
import { simulate } from '../web/sim/sim.js';
import { loadScene } from '../design/scene.mjs';

const ZERO = [0, 0, 0, 0, 0, 0];
const APPROACH = 0.5, HOLD = 0.5, start = APPROACH + HOLD; // s

const [name, rate, logEvery] = [process.argv[2], +process.argv[3], +process.argv[4]];
const fields = (process.argv[5] ?? '').split(','), home = fields.map(Number);
if (fields.length !== 6 || fields.some((f) => !f.trim()) || !home.every(Number.isFinite)) {
  throw new Error(`home ${process.argv[5]}: want x,y,z,roll,pitch,yaw`);
}
const sc = SCENARIOS[name];
if (!sc || sc.disturb) throw new Error(`scenario ${name}: need one without a disturbance`);
const minJerk = (u) => (u >= 1 ? 1 : u * u * u * (10 - 15 * u + 6 * u * u));
const run = (t) => (t < start ? home.map((x) => x * minJerk(t / APPROACH))
  : sc.trajectory(t - start).map((x, k) => home[k] + x)); // about zero
const scene = await loadScene();
const { params: servo } = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url)));
const settle = 0.3;
const res = simulate({ P: makePlatform(scene.rig), mech: mechModel(scene, scene.rig), servo, rate, home: ZERO,
  trajectory: run, duration: start + sc.duration, settle, logEvery });
const targets = [];
for (let s = 0, next = 0; s * servo.dt <= settle + start + sc.duration + 1e-12; s++) {
  const t = s * servo.dt;
  if (t >= next - 1e-12) {
    next += 1 / rate;
    targets.push([t, t - settle < 0 ? ZERO : run(t - settle)]);
  }
}
console.log(JSON.stringify({ targets, log: res.log.map((r) => ({ t: r.t, pose: r.pose })), dt: servo.dt, home, settle, start }));
