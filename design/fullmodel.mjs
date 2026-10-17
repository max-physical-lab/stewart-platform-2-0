// Full-model figures of merit of a platform rig: what the six geared
// SERVO42D drives make of it, worst case over a set of task poses.
// Uses the twin's dynamics (web/sim: mesh mass properties, closed-chain M, g)
// and the fitted servo (web/assets/servo.json). Per pose, with Jq = dq/dx
// (crank rad per m | rad of pose), τ_lim the crank torque ceiling and
// ω_lim the crank speed ceiling:
//   stiffness   K = k·JqᵀJq (k = servo stiffness at the crank); the worst
//               force direction gives 1/σ_max of the compliance block C_tt
//               (N/mm) and C_rr (N·m/deg) of C = K⁻¹
//   accel       radius of the largest ball of accelerations the torque box
//               |M·Jq·a + g|ᵢ ≤ τ_lim admits, translation (rotation zero) and
//               rotation (translation zero): min_i (τ_lim − |g_i|)/|row_i|
//   speed       same for |Jq·v|ᵢ ≤ ω_lim
//   gravity     max |g_i| / τ_lim (static holding share)
//   resolution  worst platform step per encoder count of one motor
//   natural     lowest natural frequency of the platform on the servo
//               springs, √(k/λ_max(M))/2π (Hz): rises toward the servo's own
//               limit √(k/D)/2π as the drive inertia D dominates
//   inertia     load-to-drive inertia ratio λ_max(M − D)/D (servo sizing:
//               the lower, the closer the loop runs to its no-load tuning)
// Rotational figures are per ZYX Euler-angle rate (the pose coordinates), not
// per body angular velocity: exact at home, off by the non-orthogonal Euler
// map elsewhere (up to ~25 % at 15° pitch). Comparisons between designs on
// the same poses are unaffected.
import { DEG } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { inverse } from '../web/sim/linalg.js';
import { makeDynamics, ReachBoundary } from '../web/sim/dynamics.js';
import { mechModel } from '../web/sim/params.js';
import { directions, HALF } from './evaluate.mjs';

// smooth-motion motor speed: above ~1500 RPM the SERVO42D speed loop limit-
// cycles ±20–25 % (docs/hardware/servo42d-model.md K8); no-load ceiling 3000
export const MOTOR_RPM = 1500;
const COUNTS = 16384; // encoder counts per motor turn

// home + every ray at s = 0.5 and 1 (the task workspace evaluate.mjs walks)
export function taskPoses(dirs = directions()) {
  const poses = [[0, 0, 0, 0, 0, 0]];
  for (const d of dirs) for (const s of [0.5, 1]) poses.push(d.map((v, k) => v * s * HALF[k]));
  return poses;
}

// home + every ray at 0.5 and 1 of what the design reaches along it
// (min(s_ray, 1): evaluate.mjs rays, walked in the task box half) — the poses it can actually take
export const reachPoses = (rays, half = HALF) => [[0, 0, 0, 0, 0, 0], ...rays.flatMap((ray) => [0.5, 1].map((s) =>
  ray.dir.map((v, k) => v * s * Math.min(ray.s, 1) * half[k])))];

const rowNorm = (r, k0) => Math.hypot(r[k0], r[k0 + 1], r[k0 + 2]);

function maxEig(A) { // largest eigenvalue of a symmetric positive (semi)definite matrix
  let v = A.map((_, i) => 1 + 0.1 * i);
  const mul = (x) => A.map((row) => row.reduce((s, a, j) => s + a * x[j], 0));
  for (let it = 0; it < 300; it++) {
    const w = mul(v), n = Math.hypot(...w);
    v = w.map((x) => x / n);
  }
  return mul(v).reduce((s, x, i) => s + x * v[i], 0);
}

// Worst-direction translational (N/mm) and rotational (N·m/deg) stiffness
// of K = k·JqᵀJq: 1/σ_max of the compliance blocks of C = K⁻¹.
function stiffAt(Jq, k) {
  const JtJ = Jq[0].map((_, a) => Jq[0].map((__, b) => Jq.reduce((s, r) => s + r[a] * r[b], 0)));
  const C = inverse(JtJ.map((r) => r.map((x) => x * k)));
  const blk = (k0) => [0, 1, 2].map((a) => [0, 1, 2].map((b) => C[k0 + a][k0 + b]));
  return { stiffT: 1 / maxEig(blk(0)) * 1e-3, stiffR: 1 / maxEig(blk(3)) * DEG };
}

// Per-pose figures; units: N/mm, N·m/deg, m/s², rad/s², m/s, rad/s, µm, deg.
function atPose(dyn, pose, k, tauLim, wLim, dq, D) {
  const { M, g, Jq } = dyn.model(pose);
  const MJ = M.map((r) => Jq[0].map((_, c) => r.reduce((s, x, j) => s + x * Jq[j][c], 0)));
  const ball = (rows, k0, lim) => Math.min(...rows.map((r, i) => (lim(i)) / rowNorm(r, k0)));
  const Jx = inverse(Jq); // column i: platform motion per crank radian of leg i
  const step = (k0, unit) => Math.max(...[0, 1, 2, 3, 4, 5].map((i) =>
    Math.hypot(Jx[k0][i], Jx[k0 + 1][i], Jx[k0 + 2][i]))) * dq * unit;
  return {
    ...stiffAt(Jq, k),
    accT: ball(MJ, 0, (i) => tauLim - Math.abs(g[i])),
    accR: ball(MJ, 3, (i) => tauLim - Math.abs(g[i])),
    velT: ball(Jq, 0, () => wLim),
    velR: ball(Jq, 3, () => wLim),
    gravity: Math.max(...g.map(Math.abs)) / tauLim,
    resT: step(0, 1e6), resR: step(3, 1 / DEG),
    natural: Math.sqrt(k / maxEig(M)) / (2 * Math.PI),
    inertia: maxEig(M.map((r, i) => r.map((x, j) => x - (i === j ? D : 0)))) / D,
  };
}

const WORSE = { gravity: Math.max, resT: Math.max, resR: Math.max, inertia: Math.max }; // others: min is worst

// Crank-side servo stiffness (N·m/rad) of a mech model (web/sim/params.js).
export const crankStiffness = (mech, servo) => servo.kp * servo.kv * mech.rotorInertia * mech.ratio ** 2 * mech.efficiency;

// Stiffness alone (IK only, no masses) at each pose: fullModel's stiffT and
// stiffR (same Jacobian, same arithmetic) at a fraction of the cost; null
// where the pose does not solve or its Jacobian probes cross the reach edge
// (ReachBoundary). Each pose is solved from home (P.reset), so
// a pose's value does not depend on the other poses of the set.
export function stiffnessEach(rig, poses, k) {
  const P = makePlatform(rig), dyn = makeDynamics(P, { legs: [], platform: null });
  return poses.map((pose) => {
    P.reset();
    if (!P.solve(pose).ok) return null;
    try { return stiffAt(dyn.crankJacobian(pose), k); } catch (e) { if (e instanceof ReachBoundary) return null; throw e; }
  });
}

// Worst over the poses (the min of stiffnessEach: a subset's min is >= it).
export function stiffness(rig, poses, k) {
  const each = stiffnessEach(rig, poses, k).filter(Boolean);
  return each.length ? { stiffT: Math.min(...each.map((s) => s.stiffT)), stiffR: Math.min(...each.map((s) => s.stiffR)),
    poses: each.length, of: poses.length } : null;
}

// Worst case over the reachable poses. scene: {geometries, catalog} matching
// rig (variant plate included); servo: assets/servo.json params.
export function fullModel(scene, rig, servo, poses = taskPoses()) {
  const mech = mechModel(scene, rig);
  const P = makePlatform(rig), dyn = makeDynamics(P, mech), N = mech.ratio;
  const tauMotor = mech.rotorInertia * servo.amax; // measured low-speed torque ceiling (servo.json fixed.tau_max)
  const k = crankStiffness(mech, servo); // N·m/rad at the crank
  const tauLim = mech.efficiency * N * tauMotor, wLim = (MOTOR_RPM * 2 * Math.PI) / 60 / N;
  const rows = [];
  let home = null;
  for (const pose of poses) {
    P.reset();
    if (!P.solve(pose).ok) continue;
    try {
      rows.push(atPose(dyn, pose, k, tauLim, wLim, (2 * Math.PI) / (COUNTS * N), mech.driveInertia));
      if (pose.every((v) => v === 0)) home = rows.at(-1);
    } catch (e) { if (!(e instanceof ReachBoundary)) throw e; } // differences cross the reach edge
  }
  if (!rows.length) return null;
  const worst = Object.fromEntries(Object.keys(rows[0]).map((key) =>
    [key, (WORSE[key] ?? Math.min)(...rows.map((r) => r[key]))]));
  return { ...worst, home, poses: rows.length, of: poses.length,
    plateMass: mech.platform.m, crankStiffness: k, tauLim,
    servoLimitHz: Math.sqrt(k / mech.driveInertia) / (2 * Math.PI) };
}
