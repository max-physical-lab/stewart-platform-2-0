// Workspace-wide mechanics of the drive: what the 1:16 belt gearbox has to
// deliver and what it can, from the twin's dynamics (web/sim) and the fitted
// servo (assets/servo.json). -> design/out/mech.json
//
// Per workspace sample (zero + the evaluate.mjs rays at 0.5 and 1 of the
// built plate's reach along each, fullmodel.mjs reachPoses):
//   gravity crank torque g(q); per task axis u (SI units) the acceleration
//   limit a(u) = min_i (τ_lim − sgn(c_i)·g_i)/|c_i|, c = M·Jq·u, τ_lim = η·N·τ_m,
//   and the speed limit v(u) = min_i (ω_m/N)/|(Jq·u)_i|.
// Ratio sweep: the same with N varied (two equal stages, √N each; the
// mechanism part of M is fixed, the drive part scales as η²N²·J_motor-shaft
// + η·N·J_intermediate-shaft).
// Output bearings vs crank extension e: the rod force F (crank torque / lever
// arm, along the rod) acts at the lower joint L, e further out along A; the
// outer (35×47) and inner (15×24, on the motor pulley) bearings, span a,
// react its moment about the outer one: |R_in| = |m⟂|/a, R_out = −(F⟂ + R_in),
// m = (L − O) × F (so the axial part of F, at the crank radius, counts);
// F·A is the axial thrust. e is the total extension; the built rig carries
// rig.crank_extension of it (the rod forces are the built rig's); e = 0 is
// the reference without any spacer.
// Crank swing: crank angle range (deg from zero) over the samples;
// one motor encoder turn covers 360°/N of crank.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { DEG } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { matVec, solve } from '../web/sim/linalg.js';
import { makeDynamics, ReachBoundary } from '../web/sim/dynamics.js';
import { mechModel } from '../web/sim/params.js';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { directions, evaluate } from './evaluate.mjs';
import { MOTOR_RPM, reachPoses } from './fullmodel.mjs'; // smooth-motion limit; loaded curve unknown (E4)
import { loadScene } from './scene.mjs';
import { builtExtension } from './variant.mjs';

const AXES = ['x', 'y', 'z', 'roll', 'pitch', 'yaw'];
const SI = [1e-3, 1e-3, 1e-3, DEG, DEG, DEG];
const RPM = (2 * Math.PI) / 60;

function capability(s, N, mech, tauMotor) {
  const eta = Math.sqrt(mech.efficiency), gr = mech.groups;
  const D = eta ** 2 * N ** 2 * (mech.rotorInertia + gr.motor + gr.belt1) + eta * N * (gr.intermediate + gr.belt2);
  const M = s.Mmech.map((r, i) => r.map((x, j) => x + (i === j ? D : 0)));
  const tauLim = mech.efficiency * N * tauMotor, wLim = (MOTOR_RPM * RPM) / N;
  return AXES.map((_, k) => {
    const u = AXES.map((__, j) => (j === k ? 1 : 0));
    const qd = s.Jq.map((r) => r[k]), c = matVec(M, qd);
    const acc = Math.min(...c.map((ci, i) => (tauLim - Math.sign(ci) * s.g[i]) / Math.abs(ci)),
      ...c.map((ci, i) => (tauLim + Math.sign(ci) * s.g[i]) / Math.abs(ci))); // ± direction
    const vel = Math.min(...qd.map((x) => wLim / Math.abs(x)));
    return { acc, vel, u };
  });
}

async function main() {
  const scene = await loadScene();
  const servo = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url))).params;
  const mech = mechModel(scene, scene.rig);
  const P = makePlatform(scene.rig), dyn = makeDynamics(P, mech), rig = scene.rig;
  const tauMotor = mech.rotorInertia * servo.amax; // drive's torque ceiling as fitted
  const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))), rig);
  const cov = evaluate(rig, makeCollider(scene), limits, directions()); // ~5 s
  const poses = reachPoses(cov.rays);
  const samples = [], q0 = P.solve([0, 0, 0, 0, 0, 0]).legs.map((l) => l.q[0]);
  let skipped = 0;
  for (const pose of poses) {
    P.reset();
    if (!P.solve(pose).ok) { skipped++; continue; }
    let model;
    try { model = dyn.model(pose); } catch (e) { // finite differences cross the reach edge
      if (!(e instanceof ReachBoundary)) throw e;
      skipped++; continue;
    }
    const { M, g, Jq } = model;
    const Mmech = M.map((r, i) => r.map((x, j) => x - (i === j ? mech.driveInertia : 0)));
    // rod forces: crank torque = F·arm, arm = ((L − pivot) × u_rod)·A
    const st = P.solve(pose);
    const arms = rig.legs.map((leg, i) => {
      const A = leg.joints[0].dir, T = st.legs[i].bodies[0];
      const L = matVec([T.R.slice(0, 3), T.R.slice(3, 6), T.R.slice(6, 9)], leg.lower).map((x, k) => x + T.t[k]);
      const U = matVec([st.mounts[i].R.slice(0, 3), st.mounts[i].R.slice(3, 6), st.mounts[i].R.slice(6, 9)], leg.upper)
        .map((x, k) => x + st.mounts[i].t[k]);
      const u = U.map((x, k) => x - L[k]), n = Math.hypot(...u), r = L.map((x, k) => x - leg.pivot[k]);
      const cr = [r[1] * u[2] - r[2] * u[1], r[2] * u[0] - r[0] * u[2], r[0] * u[1] - r[1] * u[0]];
      const along = (u[0] * A[0] + u[1] * A[1] + u[2] * A[2]) / n;
      return { arm: (cr[0] * A[0] + cr[1] * A[1] + cr[2] * A[2]) / n * 1e-3, // m
        u: u.map((x) => x / n), L, along };
    });
    samples.push({ pose, M, Mmech, g, Jq, arms, crank: st.legs.map((l, i) => (l.q[0] - q0[i]) / DEG) });
  }
  const worst = (f) => AXES.map((_, k) => Math.min(...samples.map((s) => f(s)[k])));
  const at = (N, tau = tauMotor) => worst((s) => capability(s, N, mech, tau).map((c) => c.acc));
  const vAt = (N) => worst((s) => capability(s, N, mech, tauMotor).map((c) => c.vel));
  const N0 = mech.ratio, Ns = [];
  for (let N = 4; N <= 40; N += 1) Ns.push(N);
  const gMax = Math.max(...samples.flatMap((s) => s.g.map(Math.abs)));
  const zero = samples[0], dMech = zero.Mmech.map((r, i) => r[i]);
  const [st1, st2] = rig.gearbox.stages;
  const rp = (st, z) => (z * st.pitch_mm * 1e-3) / (2 * Math.PI); // pitch radius, m
  const counts = 16384 * N0, dq = (2 * Math.PI) / counts;
  const Jx = zero.Jq.map((_, j) => solve(zero.Jq, zero.Jq.map((__, i) => (i === j ? 1 : 0))));
  const res = {
    assumptions: { rotorInertia: mech.rotorInertia, efficiency: mech.efficiency, motorRpm: MOTOR_RPM,
      tauMotor, note: 'tauMotor = J0·A_MAX = measured low-speed ceiling; above ~400 RPM the drive gives P_ACC/ω (servo.json pacc), not modelled here' },
    masses: { platform: mech.platform.m, legBodies: mech.legs[0].map((b) => b.m) },
    inertia: { driveAtCrank: mech.driveInertia, rotorAtCrank: N0 ** 2 * mech.rotorInertia,
      mechanismDiagZero: dMech, groups: mech.groups },
    optimalRatio: Math.sqrt(Math.max(...dMech) / (mech.rotorInertia + mech.groups.motor)),
    gravity: { crankMax: gMax, motorMax: gMax / (N0 * mech.efficiency),
      motorShareOfLimit: gMax / (N0 * mech.efficiency) / tauMotor },
    belt: { stage2AtLimitN: (mech.efficiency * N0 * tauMotor) / rp(st2, st2.z_driven),
      stage1AtLimitN: (Math.sqrt(mech.efficiency) * tauMotor) / rp(st1, st1.z_drive),
      stage2GravityN: gMax / rp(st2, st2.z_driven) },
    crankSwingDeg: [Math.min(...samples.flatMap((s) => s.crank)), Math.max(...samples.flatMap((s) => s.crank))],
    crankPerMotorTurnDeg: 360 / N0,
    capability: { axes: AXES, accWorst: at(N0), velWorst: vAt(N0), units: 'm/s², rad/s; m/s, rad/s' },
    sweep: Ns.map((N) => ({ N, acc: at(N), vel: vAt(N) })),
    servoStiffness: { motorNmPerRad: servo.kp * servo.kv * mech.rotorInertia,
      crankNmPerRad: servo.kp * servo.kv * mech.rotorInertia * N0 ** 2 * mech.efficiency },
    resolution: { countsPerCrankRev: counts,
      platformPerCount: AXES.map((_, k) => Math.max(...Jx.map((col) => Math.abs(col[k]))) * dq / SI[k]) },
    rodForce: { gravityMaxN: Math.max(...samples.flatMap((s) => s.g.map((gi, i) => Math.abs(gi / s.arms[i].arm)))),
      limitMaxN: Math.max(...samples.flatMap((s) => s.arms.map((a) => mech.efficiency * N0 * tauMotor / Math.abs(a.arm)))),
      armMinMm: Math.min(...samples.flatMap((s) => s.arms.map((a) => Math.abs(a.arm) * 1e3))) },
    bearings: [0, 5, 10, 20, 30, 40].map((e) => {
      const per = (force) => rig.legs.flatMap((leg, i) => samples.map((s) => {
        const [inner, outer] = leg.drive.supports, A = leg.joints[0].dir, a = outer.s - inner.s;
        const extra = e - builtExtension(rig); // the crank moved out from where it is built
        const O = leg.joints[0].point.map((x, k) => x + (outer.s - extra) * A[k]);
        const F = s.arms[i].u.map((x) => x * force(s, i)), r = s.arms[i].L.map((x, k) => (x - O[k]) * 1e-3);
        const m = [r[1] * F[2] - r[2] * F[1], r[2] * F[0] - r[0] * F[2], r[0] * F[1] - r[1] * F[0]];
        const dot = (v) => v[0] * A[0] + v[1] * A[1] + v[2] * A[2];
        const mp = m.map((x, k) => x - dot(m) * A[k]), Fp = F.map((x, k) => x - dot(F) * A[k]);
        const Rin = [mp[1] * A[2] - mp[2] * A[1], mp[2] * A[0] - mp[0] * A[2], mp[0] * A[1] - mp[1] * A[0]]
          .map((x) => x / (a * 1e-3));
        return { inner: Math.hypot(...Rin), outer: Math.hypot(...Fp.map((x, k) => x + Rin[k])), axial: Math.abs(dot(F)) };
      }));
      const worst = (rows) => ({ outerN: Math.max(...rows.map((r) => r.outer)),
        innerN: Math.max(...rows.map((r) => r.inner)), axialN: Math.max(...rows.map((r) => r.axial)) });
      return { e, spanMm: rig.legs[0].drive.supports[1].s - rig.legs[0].drive.supports[0].s,
        gravity: worst(per((s, i) => Math.abs(s.g[i] / s.arms[i].arm))),
        torqueLimit: worst(per((s, i) => mech.efficiency * N0 * tauMotor / Math.abs(s.arms[i].arm))) };
    }),
    coverage: { valid: cov.valid, sMin: cov.sMin, sMean: cov.sMean }, samples: samples.length, skipped,
  };
  if (process.argv.includes('--stdout')) { // the parity test's (tests/test_mech_mech.py): nothing written
    console.log(JSON.stringify(res));
    return;
  }
  mkdirSync(new URL('./out/', import.meta.url), { recursive: true });
  writeFileSync(new URL('./out/mech.json', import.meta.url), JSON.stringify(res, null, 1));
  const { sweep, ...brief } = res;
  console.log(JSON.stringify(brief, null, 1));
}

await main();
