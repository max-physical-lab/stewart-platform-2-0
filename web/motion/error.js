// The operational error: the machine's true pose differs from the command
// (tracking, homing residual, backlash) by up to e of part motion,
// |Δc| + rho·angle (mm; c the plate's rotation center). A pose belongs to the
// motion space only if every pose of that ball is feasible with the design
// clearance (CLEAR), to first order. The ball is the hull of a translation
// ≤ e and a rotation ≤ e/rho, so a quantity linear in the pose error changes
// over it by at most the larger of its Euclidean sums over the translation
// and the rotation axes, read at the twelve extremes (the pose moved ±e
// along x, y, z, turned ±e/rho about x, y, z; each solved on the platform's
// branch). Here the pose side — the extremes, and how far each joint turns
// over them (slack: the joint and partner ranges shrink by it); the meshes'
// side (how close two parts come) is collide/drift.js.
// Dependency-free (kin/math.js), like kinematic.js.
import { DEG, eulerOf, mul3, poseT, rot } from '../kin/math.js';

// The default: tracking measured in the sim (0.9–1.5 mm at a 12° balance
// tilt). On the machine: tracking + the residual homing guarantees, measured.
export const ERR = Object.freeze({ e: 1.5, rho: 150 });

const AX = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
const wrap = (x) => Math.atan2(Math.sin(x), Math.cos(x));
// the larger of the two halves' Euclidean sums of six per-axis magnitudes
export const hull = (d) => Math.max(Math.hypot(d[0], d[1], d[2]), Math.hypot(d[3], d[4], d[5]));
// per axis the larger of the + and − extremes' magnitudes (f: 12 values, + then −)
export const both = (f) => [0, 1, 2, 3, 4, 5].map((k) => Math.max(Math.abs(f[k]), Math.abs(f[k + 6])));

// The twelve extremes of the ball around `pose`: + then − (rotations about
// the world axes through the rotation center).
export function extremes(pose, center, { e, rho }) {
  const R = poseT(pose, center).R, out = [];
  for (const s of [1, -1]) {
    for (let k = 0; k < 3; k++) out.push(pose.map((x, i) => (i === k ? x + s * e : x)));
    for (let k = 0; k < 3; k++) {
      const a = eulerOf(mul3(rot(AX[k], (s * e) / rho), R));
      out.push([...pose.slice(0, 3), ...a.map((x, i) => pose[3 + i] + wrap((x - pose[3 + i]) * DEG) / DEG)]);
    }
  }
  return out;
}

// P at a solved pose -> {dq: [leg][joint] rad, ext: the twelve extremes' IK
// reports}, or {stop} if one does not solve on P's branch (reach / branch,
// `within` the error). P is left as it was.
export function slack(P, err) {
  const s0 = P.save(), q0 = P.lastQ(), ext = [];
  try {
    for (const p of extremes(P.last(), P.center, err)) {
      P.restore(s0);
      const r = P.solve(p);
      if (!r.ok) {
        const legs = r.legs.flatMap((l, i) => (l.ok ? [] : [i]));
        return { stop: { type: r.legs.some((l) => l.jump) ? 'branch' : 'reach', legs, within: err.e } };
      }
      ext.push(r);
    }
  } finally {
    P.restore(s0);
  }
  return { ext, dq: q0.map((q, i) => q.map((x, j) => hull(both(ext.map((r) => wrap(r.legs[i].q[j] - x)))))) };
}
