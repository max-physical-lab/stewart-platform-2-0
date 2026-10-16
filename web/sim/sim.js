// Motor-to-platform simulation: pose command -> IK -> F5 stream to six
// fitted SERVO42D models -> 1:16 belt drives -> rigid closed-chain dynamics
// of the whole platform -> FK -> where the platform actually is.
//
//   host loop (rate Hz):  target pose -> crank targets (IK) -> F5(N·q*, speed, acc);
//                         sent at the first servo step at or after each 1/rate
//                         tick (exact mean rate, jitter < DT, as a real host)
//   servo (DT):           α_cmd from the fitted cascade (servo.js), torque J0·α_cmd
//   drive:                rigid belts, crank torque η·N·J0·α_cmd, rotor + pulleys
//                         reflected (params.js driveInertia)
//   mechanism (1 ms):     M(q), g(q), h(q, q̇) at the current state (dynamics.js)
//   disturbance:          external wrench w(t) on the platform (N, N·m about the
//                         pose's angle axes) -> crank torques Jxᵀ·w
//   integration (DT):     M q̈ = τ − g − h + Jxᵀ·w, semi-implicit Euler
//
// Motor angles are relative to the home pose (the encoder zero is taken
// there, as the firmware does with 0x92 at enable).
import { compose, poseT } from '../kin/math.js';
import { inverse, matVec } from './linalg.js';
import { makeDynamics } from './dynamics.js';
import { makeServo } from './servo.js';

// td: per-leg command delays (s), e.g. measured 1.7–2.8 ms, default the fit's.
// disturb(t) -> wrench [Fx,Fy,Fz N, Mx,My,Mz N·m] or null, t = trajectory time.
export function simulate({ P, mech, servo, trajectory, duration, rate = 400, speed = 3000,
  acc = 0, settle = 0.3, logEvery = 1e-3, td = null, disturb = null }) {
  const dyn = makeDynamics(P, mech), n = P.legs.length, N = mech.ratio, dt = servo.dt;
  const every = (period, what) => { // a whole number of DT steps, or refuse
    const k = Math.round(period / dt);
    if (k < 1 || Math.abs(k * dt - period) > 1e-9 * period + 1e-12) {
      throw new Error(`${what} ${period} s is not a multiple of the servo step ${dt} s`);
    }
    return k;
  };
  const J0 = mech.rotorInertia, eta = mech.efficiency;
  P.reset();
  const home = P.solve([0, 0, 0, 0, 0, 0]);
  const q0 = home.legs.map((l) => l.q[0]); // crank angles at home
  const crankTarget = (pose) => {
    const Tp = poseT(pose, P.center), prev = P.lastQ();
    return P.legs.map((leg, i) => {
      const r = leg.solveQ(compose(Tp, P.mounts[i]), prev[i]);
      if (!r.ok) throw new Error(`target pose ${pose} unreachable (leg ${i})`);
      return r.q[0];
    });
  };
  const servos = q0.map((_, i) => makeServo(td ? { ...servo, td: td[i] } : servo, 0));
  let q = [...q0], qd = new Array(n).fill(0), pose = [0, 0, 0, 0, 0, 0];
  let { M, g, h, Jx } = dyn.model(pose, qd), Minv = inverse(M);
  let wrench = null; // the wrench applied now (sampled with the model, every 1 ms)
  const external = (tt) => { // crank torques of the disturbance at the current Jx
    wrench = disturb && tt >= 0 ? disturb(tt) : null;
    return wrench ? Jx[0].map((_, i) => wrench.reduce((s, wk, k) => s + Jx[k][i] * wk, 0)) : new Array(n).fill(0);
  };
  let ext = external(-1);
  const log = [], steps = Math.round((settle + duration) / dt);
  if (!(rate > 0 && rate <= 1 / dt)) throw new Error(`host rate ${rate} Hz: need 0 < rate <= ${1 / dt}`);
  let nextHost = 0;
  const modelEvery = every(1e-3, 'model period');
  const logStep = every(logEvery, 'log period');
  let target = [0, 0, 0, 0, 0, 0], qT = [...q0], alpha = new Array(n).fill(0);
  // torque statistics over every DT step (log samples alone alias with the
  // host rate): envelope per log interval, global peak, RMS of dτ/dt
  let lo = new Array(n).fill(Infinity), hi = new Array(n).fill(-Infinity);
  let peak = 0, rough = 0, roughN = 0, prev = null;
  for (let s = 0; s <= steps; s++) {
    const t = s * dt, tt = t - settle; // trajectory time (negative while settling)
    if (t >= nextHost - 1e-12) {
      nextHost += 1 / rate;
      target = tt < 0 ? [0, 0, 0, 0, 0, 0] : trajectory(tt);
      qT = crankTarget(target);
      qT.forEach((x, i) => servos[i].command(t, N * (x - q0[i]), speed, acc));
    }
    for (let i = 0; i < n; i++) alpha[i] = servos[i].step(t, N * (q[i] - q0[i]), N * qd[i]);
    for (let i = 0; i < n; i++) {
      const tm = J0 * alpha[i];
      lo[i] = Math.min(lo[i], tm); hi[i] = Math.max(hi[i], tm);
      if (tt >= 0) {
        peak = Math.max(peak, Math.abs(tm));
        if (prev) { rough += ((tm - prev[i]) / dt) ** 2; roughN++; }
      }
    }
    prev = alpha.map((a) => J0 * a);
    const tau = alpha.map((a, i) => eta * N * J0 * a - g[i] - h[i] + ext[i]);
    const qdd = matVec(Minv, tau);
    for (let i = 0; i < n; i++) { qd[i] += qdd[i] * dt; q[i] += qd[i] * dt; }
    if (s % modelEvery === 0) {
      pose = dyn.fk(q, pose);
      P.solve(pose); // keep IK branches with the real configuration
      ({ M, g, h, Jx } = dyn.model(pose, qd));
      ext = external(tt);
      Minv = inverse(M);
    }
    if (s % logStep === 0) {
      log.push({ t: tt, target: [...target], pose: [...pose], q: q.map((x, i) => x - q0[i]),
        qTarget: qT.map((x, i) => x - q0[i]), qd: [...qd], motorTorque: alpha.map((a) => J0 * a),
        torqueRange: lo.map((x, i) => [x, hi[i]]), gravity: [...g], velocityTorque: [...h],
        ...(disturb ? { wrench } : {}) });
      lo = lo.map(() => Infinity); hi = hi.map(() => -Infinity);
    }
  }
  return { log, ratio: N, q0, saturation: J0 * servo.amax,
    stats: { peakTorque: peak, torqueRateRms: Math.sqrt(rough / Math.max(1, roughN)) } };
}
