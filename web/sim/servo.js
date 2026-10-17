// SERVO42D position mode (F5) on the motor shaft — the model fitted by
// mech/servo_fit.py (params in assets/servo.json; equations there). Units:
// rad, rad/s, s. The step returns the no-load acceleration command α_cmd;
// the motor torque is J0·α_cmd, applied by the caller to the loaded shaft.
//
// F5 frame semantics: speed (RPM) caps the speed reference, acc = 0 jumps
// the reference to the target, acc > 0 runs a time-optimal trapezoid at
// p.acc × 20000/(256 − acc) RPM/s (MKS formula, scale fitted) re-planned
// every step. The drive's torque falls with speed (voltage limit): |α_cmd| ≤
// min(A_MAX, P/|ω|) with P = pacc while α_cmd·ω > 0 (accelerating), pbrk when
// braking (α-units: rad²/s³ = W/J0).
const RPM = (2 * Math.PI) / 60;
const clip = (x, lim) => Math.min(Math.max(x, -lim), lim);

// Acceleration ceiling (rad/s²) at shaft speed ω for a command of sign a.
export const ceiling = (p, a, omega) =>
  Math.min(p.amax, (a * omega > 0 ? p.pacc : p.pbrk) / Math.max(Math.abs(omega), 1e-6));

export const f5Slew = (acc) => (acc === 0 ? Infinity : (20000 / (256 - acc)) * RPM);

export function makeServo(p, theta0 = 0) {
  const queue = []; // pending F5 commands until their delay has elapsed
  let target = theta0, v = Infinity, slew = Infinity, r = theta0, rd = 0;

  // F5 at time t: target (rad, motor shaft), speed (RPM), acc (0–255).
  function command(t, targetRad, speedRpm, acc) {
    queue.push({ t: t + p.td, target: targetRad, v: speedRpm * RPM, slew: f5Slew(acc) * p.acc });
  }

  // One DT step at time t from shaft state (θ, ω) -> α_cmd.
  function step(t, theta, omega) {
    while (queue.length && queue[0].t <= t) ({ target, v, slew } = queue.shift());
    if (slew === Infinity) {
      r = target; rd = 0;
    } else {
      const e = target - r, vdes = Math.sign(e) * Math.min(v, Math.sqrt(2 * slew * Math.abs(e)));
      rd += clip(vdes - rd, slew * p.dt);
      r += rd * p.dt;
    }
    const w = clip(p.kp * (r - theta) + p.ff * rd, v);
    const a = p.kv * (w - omega);
    return clip(a, ceiling(p, a, omega));
  }

  return { command, step, reference: () => ({ r, rd }) };
}
