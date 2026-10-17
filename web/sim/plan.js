// Host-side motion planning from the platform's own dynamics (dynamics.js)
// and the fitted servo (servo.json).
//
// planMove: point-to-point move as a straight line in pose space timed by the
// minimum-jerk profile u(τ) = 10τ³ − 15τ⁴ + 6τ⁵ (the smoothest rest-to-rest
// profile: zero velocity and acceleration at both ends, minimal ∫jerk²).
// Its duration is the shortest T keeping every motor, sampled along the path,
// within
//   speed:  ω = N·|q̇| ≤ RPM_MAX                                (∝ 1/T)
//   torque: |M q̈ + h + g|/(η·N·J0) + chatter(ω) ≤ TORQUE_SHARE·min(A_MAX, P_ACC/ω)
// in motor acceleration units (servo.js ceiling: the voltage limit P/ω at
// speed, the accelerating P everywhere), where M q̈ + h ∝ 1/T², g is fixed and
// chatter(ω) = KV·KP·ω/(2·rate): with F5 acc = 0 the servo reference steps by
// ω/rate every host tick and its cascade answers each step with that peak
// (servo.js; predicts sway's 80 mN·m peak at 641 RPM). Bounding |g + c/T²|
// by |g| + |c|/T² makes the torque bound a quadratic in 1/T (closed form) and
// the voltage bound, times ω ∝ 1/T, a cubic (bisection); gravity is ~5 % of
// the ceiling, so the bound costs little.
// One knob: speed s ∈ (0, 1] -> T = T_min / s.
//
// streamBudget: the same budget in joint space at the current pose, for the
// streaming setpoint filter (setpoint.js) to hold on the actual motion.
import { DEG } from '../kin/math.js';
import { ReachBoundary } from './dynamics.js';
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
const HOME = [0, 0, 0, 0, 0, 0];
const RPM = (2 * Math.PI) / 60;

export const minJerk = (tau) => { // [u, du/dτ, d²u/dτ²]
  const t = Math.min(Math.max(tau, 0), 1);
  return [t ** 3 * (10 - 15 * t + 6 * t * t), 30 * t * t * (1 - t) ** 2, 60 * t * (1 - t) * (1 - 2 * t)];
};

// The motor-side budget: crank torque -> motor acceleration, chatter per
// crank rad/s, the acceleration share, its voltage-limited share (rad²/s³:
// ceiling pMax/ω at motor speed ω) and the crank speed ceiling.
export function budget(mech, servo, rate) {
  const N = mech.ratio;
  return {
    perTorque: 1 / (mech.efficiency * N * mech.rotorInertia), // rad/s² per crank N·m
    chatter: (servo.kv * servo.kp * N) / (2 * rate), // rad/s² per crank rad/s
    aMax: TORQUE_SHARE * servo.amax, // rad/s²
    pMax: TORQUE_SHARE * servo.pacc, // rad²/s³
    ratio: N,
    wMax: (RPM_MAX * RPM) / N, // crank rad/s
  };
}

// Largest x ≥ 0 with a·x² + b·x ≤ c (a, b ≥ 0, c > 0).
const rootOf = (a, b, c) => (a > 0 ? (-b + Math.sqrt(b * b + 4 * a * c)) / (2 * a) : b > 0 ? c / b : Infinity);
// Largest x ≥ 0 with (a·x² + b·x + c)·k·x ≤ p (all ≥ 0; the left side rises with x).
function rootOf3(a, b, c, k, p) {
  const f = (x) => (a * x * x + b * x + c) * k * x - p;
  if (!(k > 0) || a + b + c === 0) return Infinity;
  let lo = 0, hi = 1;
  while (f(hi) < 0) hi *= 2;
  for (let i = 0; i < 60; i++) { const m = (lo + hi) / 2; if (f(m) < 0) lo = m; else hi = m; }
  return lo;
}

// Share of the drive ceiling used by acceleration need a (rad/s²) at crank speed w.
export const ceilingShare = (B, a, w) => a / Math.min(B.aMax, B.pMax / Math.max(B.ratio * w, 1e-9));

// from, to: poses [mm, deg]; P: a platform (kin/platform.js) of its own,
// dyn: makeDynamics(P, mech); rate: host F5 rate (Hz; the chatter depends
// on it). Throws if the straight path leaves the workspace.
export function planMove({ P, dyn, mech, servo, rate }, from, to, speed = 1) {
  if (!(speed > 0 && speed <= 1)) throw new Error(`speed ${speed}: need 0 < speed <= 1`);
  if (!(rate > 0)) throw new Error(`planMove needs the host rate, got ${rate}`);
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
    if (s1 === 0 && s2 === 0) continue; // the ends: at rest, gravity only (always within budget)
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
      // |c|·x² + chatter·|q̇₁|·x ≤ room, and (that + gravity)·N·|q̇₁|·x ≤ pMax; x = 1/T
      const c = B.perTorque * Math.abs(Mq[i] + h[i]), b = B.chatter * Math.abs(qd1[i]);
      const x = Math.min(rootOf(c, b, room), rootOf3(c, b, B.perTorque * Math.abs(g[i]), B.ratio * Math.abs(qd1[i]), B.pMax));
      bound(1 / x, 'torque', i, tau);
    }
  }
  const T = Tmin / speed;
  return { T, Tmin, binding, trajectory: (t) => at(minJerk(t / T)[0]) };
}

// streamBudget: the joint-space budget of the streaming filter (setpoint.js)
// at a pose: crank rate per pose rate J (rad/s per pose unit/s), motor
// acceleration per pose acceleration A = perTorque·M·J (rad/s² per pose
// unit/s²) and per leg the acceleration room (half the drive ceiling at W,
// less gravity), from at(pose); constant: the crank speed ceiling W (RPM
// ceiling, and half the drive ceiling at W for chatter: chatter·W ≤
// ½·min(aMax, pMax/(N·W))) and the chatter at W, C (rad/s²). The ceiling
// only falls with speed, so the budget at W holds at every slower speed.
// J and M are the pose's own: at x = −25 mm the home ones read the crank
// rates 1.28× and the inertial torque 1.39× low, and the drives saturate.
// P is the budget's own platform: at() follows the IK branch from the last
// pose it saw (home first); a pose at the edge of reach gives null.
export function streamBudget({ P, dyn, mech, servo, rate }) {
  if (!(rate > 0)) throw new Error(`streamBudget needs the host rate, got ${rate}`);
  const B = budget(mech, servo, rate);
  const W = Math.min(B.wMax, (0.5 * B.aMax) / B.chatter, Math.sqrt((0.5 * B.pMax) / (B.ratio * B.chatter)));
  const half = 0.5 * Math.min(B.aMax, B.pMax / (B.ratio * W));
  function at(pose) {
    if (!P.solve(pose).ok) return null;
    let m;
    try { m = dyn.model(pose); } catch (e) { if (e instanceof ReachBoundary) return null; throw e; }
    const { M, g, Jq } = m;
    const J = Jq.map((r) => r.map((x, k) => x * SI[k]));
    const A = J.map((_, i) => SI.map((__, k) => B.perTorque * M[i].reduce((s, Mij, j) => s + Mij * J[j][k], 0)));
    const room = g.map((gi, i) => {
      const r = half - B.perTorque * Math.abs(gi);
      if (!(r > 0)) throw new Error(`gravity alone exceeds the acceleration budget on leg ${i} at ${pose}`);
      return r;
    });
    return { J, A, room };
  }
  P.reset();
  if (!at(HOME)) throw new Error('streamBudget: home is out of reach');
  return { W, C: B.chatter * W, at };
}
