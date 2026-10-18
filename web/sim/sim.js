// Motor-to-platform simulation: pose command -> IK -> F5 stream to six
// fitted SERVO42D models -> 1:16 belt drives -> rigid closed-chain dynamics
// of the whole platform -> FK -> where the platform actually is.
//
//   host loop (rate Hz):  setpoint pose -> crank targets (IK) -> F5(N·q*, speed, acc);
//                         sent at the first servo step at or after each 1/rate
//                         tick (exact mean rate, jitter < DT, as a real host)
//   servo (DT):           α_cmd from the fitted cascade (servo.js), torque J0·α_cmd
//   drive:                rigid belts, crank torque η·N·J0·α_cmd, rotor + pulleys
//                         reflected (params.js driveInertia)
//   mechanism (model period, 1 ms by default): M(q), g(q), h(q, q̇) at the
//                         current state (dynamics.js); a longer period is
//                         allowed (tests/sim.test.mjs bounds the difference)
//   disturbance:          external wrench w(t) on the platform (N, N·m about the
//                         pose's angle axes) -> crank torques Jxᵀ·w
//   integration (DT):     M q̈ = τ − g − h + Jxᵀ·w, semi-implicit Euler
//
// makeSim() is the stepper; simulate() runs a whole trajectory and logs it
// (design/sim.mjs: design variants; npm run sim is mech/sim.py now). The pages' simulated machine is the
// host's (host/, MuJoCo: the control page live, the agent page's ?sim= by
// host/simulate.py), not this one.
// The run starts at rest at `home` (a pose: motion_space.json's home, web/motion/home.js);
// motor angles are relative to it (the encoder zero is taken there, as the
// firmware does with 0x92 at enable).
import { compose, DEG, poseT } from '../kin/math.js';
import { inverse, matVec } from './linalg.js';
import { makeDynamics } from './dynamics.js';
import { ceiling, makeServo } from './servo.js';

const SI = [1e-3, 1e-3, 1e-3, DEG, DEG, DEG]; // pose unit -> m, rad

// home: the pose the run starts at rest at (required: no default pose).
// td: per-leg command delays (s), e.g. measured 1.7–2.8 ms, default the fit's.
// setpoint(t) -> pose the host streams at its tick t (s); disturb(t) ->
// wrench [Fx,Fy,Fz N, Mx,My,Mz N·m] or null; torque peak/roughness counted
// from t >= statsFrom.
export function makeSim({ P, mech, servo, rate = 400, speed = 3000, acc = 0, td = null,
  disturb = null, home, setpoint = () => home, modelPeriod = 1e-3, statsFrom = 0 }) {
  if (!(home?.length === 6 && home.every(Number.isFinite))) throw new Error(`home ${home}: want a pose of 6 numbers`);
  const dyn = makeDynamics(P, mech), n = P.legs.length, N = mech.ratio, dt = servo.dt;
  const every = (period, what) => { // a whole number of DT steps, or refuse
    const k = Math.round(period / dt);
    if (k < 1 || Math.abs(k * dt - period) > 1e-9 * period + 1e-12) {
      throw new Error(`${what} ${period} s is not a multiple of the servo step ${dt} s`);
    }
    return k;
  };
  if (!(rate > 0 && rate <= 1 / dt)) throw new Error(`host rate ${rate} Hz: need 0 < rate <= ${1 / dt}`);
  const J0 = mech.rotorInertia, eta = mech.efficiency, modelEvery = every(modelPeriod, 'model period');
  P.reset();
  const start = P.solve(home);
  if (!start.ok) throw new Error(`home ${home} unreachable (legs ${start.legs.flatMap((l, i) => (l.ok ? [] : [i]))})`);
  const q0 = start.legs.map((l) => l.q[0]); // crank angles at home
  const crankTarget = (pose) => {
    const Tp = poseT(pose, P.center), prev = P.lastQ(), br = P.branches();
    return P.legs.map((leg, i) => {
      const r = leg.solveQ(compose(Tp, P.mounts[i]), prev[i], br[i]);
      if (!r.ok) throw new Error(`target pose ${pose} unreachable (leg ${i})`);
      return r.q[0];
    });
  };
  const servos = q0.map((_, i) => makeServo(td ? { ...servo, td: td[i] } : servo, 0));
  const q = [...q0], qd = new Array(n).fill(0);
  let pose = [...home];
  let { M, g, h, Jx, Jq } = dyn.model(pose, qd), Minv = inverse(M);
  let wrench = null; // the wrench applied now (sampled with the model)
  const external = (t) => { // crank torques of the disturbance at the current Jx
    wrench = disturb ? disturb(t) : null;
    return wrench ? Jx[0].map((_, i) => wrench.reduce((s, wk, k) => s + Jx[k][i] * wk, 0)) : new Array(n).fill(0);
  };
  let ext = new Array(n).fill(0);
  let nextHost = 0, s = 0, lastModel = 0;
  // FK of the current cranks, from the last model's pose extrapolated over
  // `span` s with its chord Jacobian (~1e-10 rad of crank angle, the FK tolerance)
  const fkAhead = (span) => {
    const xd = matVec(Jx, qd);
    return dyn.fk(q, pose.map((x, k) => x + (xd[k] / SI[k]) * span), Jq);
  };
  let target = [...home], qT = [...q0];
  const alpha = new Array(n).fill(0);
  // torque statistics over every DT step (samples alone alias with the host
  // rate): envelope since the last take, global peak, RMS of dτ/dt
  let lo = new Array(n).fill(Infinity), hi = new Array(n).fill(-Infinity);
  // load: |α_cmd| / ceiling(ω) — 1 = the drive saturated (torque or voltage
  // limit); per-leg peak since the last take (ld), global peak (load)
  let ld = new Array(n).fill(0);
  let peak = 0, load = 0, rough = 0, roughN = 0, prev = null;

  // One servo step at t = s·DT.
  function step() {
    const t = s * dt;
    if (t >= nextHost - 1e-12) {
      nextHost += 1 / rate;
      target = setpoint(t);
      qT = crankTarget(target);
      qT.forEach((x, i) => servos[i].command(t, N * (x - q0[i]), speed, acc));
    }
    for (let i = 0; i < n; i++) alpha[i] = servos[i].step(t, N * (q[i] - q0[i]), N * qd[i]);
    for (let i = 0; i < n; i++) {
      const tm = J0 * alpha[i], li = Math.abs(alpha[i]) / ceiling(servo, alpha[i], N * qd[i]);
      lo[i] = Math.min(lo[i], tm); hi[i] = Math.max(hi[i], tm); ld[i] = Math.max(ld[i], li);
      if (t >= statsFrom) {
        peak = Math.max(peak, Math.abs(tm));
        load = Math.max(load, li);
        if (prev) { rough += ((tm - prev[i]) / dt) ** 2; roughN++; }
      }
    }
    prev = alpha.map((a) => J0 * a);
    const tau = alpha.map((a, i) => eta * N * J0 * a - g[i] - h[i] + ext[i]);
    const qdd = matVec(Minv, tau);
    for (let i = 0; i < n; i++) { qd[i] += qdd[i] * dt; q[i] += qd[i] * dt; }
    if (s % modelEvery === 0) {
      pose = fkAhead(modelEvery * dt);
      lastModel = s;
      P.solve(pose); // keep IK branches with the real configuration
      ({ M, g, h, Jx, Jq } = dyn.model(pose, qd));
      ext = external(t);
      Minv = inverse(M);
    }
    s++;
  }

  // Run until the clock reaches tEnd (s).
  function advance(tEnd) { while (s * dt <= tEnd + 1e-12) step(); }

  // The state after the last step; motor angles relative to home.
  // Between model updates the pose is solved afresh, so it is never stale.
  const state = () => ({ t: (s - 1) * dt, target: [...target],
    pose: lastModel === s - 1 ? [...pose] : fkAhead((s - 1 - lastModel) * dt),
    q: q.map((x, i) => x - q0[i]), qTarget: qT.map((x, i) => x - q0[i]), qd: [...qd],
    motorTorque: alpha.map((a) => J0 * a), gravity: [...g], velocityTorque: [...h], wrench });
  // Per leg since the previous call: [min, max] motor torque (range) and the
  // peak drive load (load; 1 = saturated at the speed it ran).
  function takeEnvelope() {
    const out = { range: lo.map((x, i) => [x, hi[i]]), load: ld };
    lo = lo.map(() => Infinity); hi = hi.map(() => -Infinity); ld = new Array(n).fill(0);
    return out;
  }

  return { step, advance, state, takeEnvelope, steps: () => s, dt, ratio: N, q0,
    saturation: J0 * servo.amax,
    stats: () => ({ peakTorque: peak, peakLoad: load, torqueRateRms: Math.sqrt(rough / Math.max(1, roughN)) }) };
}

// A whole run: settle at home, then follow home + trajectory(t) (an offset,
// web/sim/scenarios.js) for `duration`;
// log every logEvery (t relative to the trajectory start).
export function simulate({ trajectory, duration, home, settle = 0.3, logEvery = 1e-3, disturb = null, ...opts }) {
  const sim = makeSim({ ...opts, home, statsFrom: settle,
    setpoint: (t) => (t - settle < 0 ? [...home] : trajectory(t - settle).map((x, k) => home[k] + x)),
    disturb: disturb && ((t) => (t - settle >= 0 ? disturb(t - settle) : null)) });
  const k = Math.round(logEvery / sim.dt);
  if (k < 1 || Math.abs(k * sim.dt - logEvery) > 1e-9 * logEvery + 1e-12) {
    throw new Error(`log period ${logEvery} s is not a multiple of the servo step ${sim.dt} s`);
  }
  const log = [], steps = Math.round((settle + duration) / sim.dt);
  for (let s = 0; s <= steps; s++) {
    sim.step();
    if (s % k === 0) {
      const st = sim.state(), env = sim.takeEnvelope();
      log.push({ t: st.t - settle, target: st.target, pose: st.pose, q: st.q, qTarget: st.qTarget,
        qd: st.qd, motorTorque: st.motorTorque, torqueRange: env.range, load: env.load, gravity: st.gravity,
        velocityTorque: st.velocityTorque, ...(disturb ? { wrench: st.wrench } : {}) });
    }
  }
  return { log, ratio: sim.ratio, q0: sim.q0, saturation: sim.saturation, stats: sim.stats() };
}
