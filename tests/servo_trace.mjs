// CLI for the Python tests: web/sim/servo.js driving a pure inertia, as JSON.
//   node tests/servo_trace.mjs <servo.json> '[[t, target rad, speed RPM, acc], …]' <duration s> <load>
// The shaft carries `load` × J0 (θ̈ = α_cmd / load). Prints {alpha: [α_cmd per DT step]}.
import { readFileSync } from 'node:fs';
import { makeServo } from '../web/sim/servo.js';

const { params: p } = JSON.parse(readFileSync(process.argv[2]));
const cmds = JSON.parse(process.argv[3]), T = +process.argv[4], load = +process.argv[5];
const servo = makeServo(p, 0), alpha = [];
let theta = 0, omega = 0, next = 0;
for (let k = 0; k * p.dt <= T + 1e-12; k++) {
  const t = k * p.dt;
  while (next < cmds.length && cmds[next][0] <= t + 1e-12) servo.command(t, ...cmds[next++].slice(1));
  const a = servo.step(t, theta, omega);
  alpha.push(a);
  omega += (a / load) * p.dt;
  theta += omega * p.dt;
}
console.log(JSON.stringify({ alpha }));
