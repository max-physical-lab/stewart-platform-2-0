// Host-side motion planning from the platform's own dynamics (dynamics.js)
// and the fitted servo (servo.json).
//
// planMove: point-to-point move as a straight line in pose space timed by the
// minimum-jerk profile u(τ) = 10τ³ − 15τ⁴ + 6τ⁵ (the smoothest rest-to-rest
// profile: zero velocity and acceleration at both ends, minimal ∫jerk²).
// Its duration is the shortest T keeping every motor, sampled along the path,
// within
//   speed:  ω = N·|q̇| ≤ RPM_MAX                                (∝ 1/T)
//   torque: |M q̈ + h + g|/(η·N·J0) + chatter(ω) ≤ TORQUE_SHARE·A_MAX
// in motor acceleration units, where M q̈ + h ∝ 1/T², g is fixed and
// chatter(ω) = KV·KP·ω/(2·rate): with F5 acc = 0 the servo reference steps by
// ω/rate every host tick and its cascade answers each step with that peak
// (servo.js; predicts sway's 80 mN·m peak at 641 RPM). Bounding |g + c/T²|
// by |g| + |c|/T² makes the torque bound a quadratic in 1/T: T_min is closed
// form (gravity is ~5 % of the ceiling, so the bound costs little).
// One knob: speed s ∈ (0, 1] -> T = T_min / s.
//
// axisLimits: per-axis pose speed and acceleration one axis may use at home
// under the same budget (for the streaming setpoint filter).
import { DEG } from '../kin/math.js';
import { matVec } from './linalg.js';

// Smooth-motion ceiling of the SERVO42D speed loop: limit cycles above it
// (docs/hardware/servo42d-model.md K8).
export const RPM_MAX = 1500;
// Share of the fitted acceleration ceiling a plan may use; the rest is the
// servo's feedback headroom (delays, leg-to-leg skew, model error).
export const TORQUE_SHARE = 0.8;
const SAMPLES = 61; // along τ ∈ [0, 1]
const DU = 1e-3; // path-parameter step for dq/du, d²q/du²
const SI = [1e-3, 1e-3, 1e-3, DEG, DEG, DEG]; // pose unit -> m, rad
const RPM = (2 * Math.PI) / 60;

export const minJerk = (tau) => { // [u, du/dτ, d²u/dτ²]
  const t = Math.min(Math.max(tau, 0), 1);
  return [t ** 3 * (10 - 15 * t + 6 * t * t), 30 * t * t * (1 - t) ** 2, 60 * t * (1 - t) * (1 - 2 * t)];
};

// The motor-side budget: crank torque -> motor acceleration, chatter per
// crank rad/s, the acceleration share and the crank speed ceiling.
export function budget(mech, servo, rate) {
  const N = mech.ratio;
  return {
    perTorque: 1 / (mech.efficiency * N * mech.rotorInertia), // rad/s² per crank N·m
    chatter: (servo.kv * servo.kp * N) / (2 * rate), // rad/s² per crank rad/s
    aMax: TORQUE_SHARE * servo.amax, // rad/s²
    wMax: (RPM_MAX * RPM) / N, // crank rad/s
  };
}

// Largest x ≥ 0 with a·x² + b·x ≤ c (a, b ≥ 0, c > 0).
const rootOf = (a, b, c) => (a > 0 ? (-b + Math.sqrt(b * b + 4 * a * c)) / (2 * a) : b > 0 ? c / b : Infinity);

// from, to: poses [mm, deg]; P: a platform (kin/platform.js) of its own,
// dyn: makeDynamics(P, mech); rate: host F5 rate (Hz). Throws if the straight
// path leaves the workspace.
export function planMove({ P, dyn, mech, servo, rate = 800 }, from, to, speed = 1) {
  if (!(speed > 0 && speed <= 1)) throw new Error(`speed ${speed}: need 0 < speed <= 1`);
  const d = to.map((x, k) => x - from[k]);
  const at = (u) => from.map((x, k) => x + u * d[k]);
  if (Math.max(...d.map(Math.abs)) < 1e-9) {
    return { T: 0, Tmin: 0, binding: null, trajectory: () => [...to] };
  }
  const B = budget(mech, servo, rate);
  P.reset();
  P.solve(from);
  let Tmin = 0, binding = null;
  const bound = (T, kind, leg, tau) => { if (T > Tmin) { Tmin = T; binding = { kind, leg, tau }; } };
  for (let j = 0; j < SAMPLES; j++) {
    const tau = j / (SAMPLES - 1), [u, s1, s2] = minJerk(tau), pose = at(u);
    if (!P.solve(pose).ok) throw new Error(`the straight path leaves the workspace at u = ${u.toFixed(3)}`);
    const q = (uu) => {
      const r = dyn.crankQ(at(uu));
      if (!r) throw new Error(`the straight path leaves the workspace near u = ${uu.toFixed(3)}`);
      return r;
    };
    const q0 = q(u), qp = q(u + DU), qm = q(u - DU);
    const qu = qp.map((x, i) => (x - qm[i]) / (2 * DU)); // dq/du
    const quu = qp.map((x, i) => (x - 2 * q0[i] + qm[i]) / DU ** 2);
    // at T = 1: q̇₁ = q_u·s1, q̈₁ = q_uu·s1² + q_u·s2; h is quadratic in q̇
    const qd1 = qu.map((x) => x * s1);
    const { M, g, h } = dyn.model(pose, qd1);
    const Mq = matVec(M, quu.map((x, i) => x * s1 * s1 + qu[i] * s2));
    for (let i = 0; i < qu.length; i++) {
      bound(Math.abs(qd1[i]) / B.wMax, 'speed', i, tau);
      const room = B.aMax - B.perTorque * Math.abs(g[i]);
      if (!(room > 0)) throw new Error(`gravity alone exceeds the torque share on leg ${i}`);
      // |c|·x² + chatter·|q̇₁|·x ≤ room, x = 1/T
      const x = rootOf(B.perTorque * Math.abs(Mq[i] + h[i]), B.chatter * Math.abs(qd1[i]), room);
      bound(1 / x, 'torque', i, tau);
    }
  }
  const T = Tmin / speed;
  return { T, Tmin, binding, trajectory: (t) => at(minJerk(t / T)[0]) };
}

// Per-axis [vMax, aMax] (pose units/s, /s²) at home for one axis moving
// alone: half the budget for speed (its chatter), half for acceleration;
// all scaled by `share` (several axes may move at once).
export function axisLimits({ P, dyn, mech, servo, rate = 800 }, share = 0.5) {
  P.reset();
  P.solve([0, 0, 0, 0, 0, 0]);
  const { M, g, Jq } = dyn.model([0, 0, 0, 0, 0, 0]);
  const B = budget(mech, servo, rate);
  return SI.map((si, k) => {
    const col = Jq.map((r) => r[k]); // crank rad/s per SI unit/s of axis k
    const tq = matVec(M, col); // crank torque per SI unit/s² of axis k
    const wMax = Math.min(B.wMax, (0.5 * B.aMax) / B.chatter);
    const v = wMax / Math.max(...col.map(Math.abs));
    const a = Math.min(...tq.map((x, i) => (0.5 * B.aMax - B.perTorque * Math.abs(g[i])) / (B.perTorque * Math.abs(x))));
    return [(share * v) / si, (share * a) / si];
  });
}
