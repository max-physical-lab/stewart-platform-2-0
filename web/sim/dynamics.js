// Rigid-body dynamics of the whole platform in crank coordinates q (rad,
// relative to the CAD angle), from the twin's own kinematics:
//
//   M(q) q̈ + h(q, q̇) = τ − g(q)
//
// M = Σ_bodies (m·J_vᵀJ_v + J_ωᵀ I_w J_ω) + diag(drive inertia), where J_v,
// J_ω map crank rates to each body's centroid velocity and angular velocity
// (cranks, yokes, rods, forks, mounts, plate + payload — every body moves as
// the closed chain dictates); g = ∂V/∂q from the same Jacobians. Body
// Jacobians come from central differences in pose space through the exact
// IK, then x = FK(q) via Newton.
// h = Coriolis/centrifugal torques. With pose x as coordinates, each body's
// bias acceleration (its acceleration at ẍ = 0) is the second derivative
// along the line x + ẋ·t, taken by a central second difference (2 extra IK
// evaluations); the same for the cranks (β_q). Then, from the virtual work
// of the bodies (Newton–Euler, incl. ω × Iω) and the drive inertia D on q:
//   h = Jxᵀ·h_x − Jxᵀ·M_x·Jx·β_q,   h_x = Σ m·J_vᵀ·β_v + J_ωᵀ·(I·β_ω + ω × I·ω)
import { compose, DEG, mul3, poseT, tr3 } from '../kin/math.js';
import { inverse, matMul, matVec, solve, transpose, zeros } from './linalg.js';
import { G } from './params.js';

const H = [1e-3, 1e-3, 1e-3, 1e-3, 1e-3, 1e-3]; // FD step, pose units (mm, deg)

// A pose the model samples (the pose itself or a finite-difference
// neighbor) where a leg cannot close: the pose is at the edge of reach.
export class ReachBoundary extends Error {
  constructor(message) { super(`reach boundary: ${message}`); this.name = 'ReachBoundary'; }
}
const SI = [1e-3, 1e-3, 1e-3, DEG, DEG, DEG]; // pose unit -> m, rad

export function makeDynamics(P, mech) {
  const n = P.legs.length;

  // Every body's world transform at a pose (null if a leg cannot close).
  function bodies(pose) {
    const Tp = poseT(pose, P.center), prev = P.lastQ(), br = P.branches(), out = [];
    for (let i = 0; i < n; i++) {
      const Tm = compose(Tp, P.mounts[i]), r = P.legs[i].solveQ(Tm, prev[i], br[i]);
      if (!r.ok) return null;
      out.push({ q: r.q, T: [...P.legs[i].forward(r.q).slice(0, 5), Tm] });
    }
    return { legs: out, plate: compose(Tp, P.home) };
  }

  // World centroid (m) and rotation of a body with props b under T.
  const place = (T, b) => ({ c: [0, 1, 2].map((k) => (T.R[3 * k] * b.c[0] + T.R[3 * k + 1] * b.c[1]
    + T.R[3 * k + 2] * b.c[2] + T.t[k]) * 1e-3), R: T.R });
  const all = (s) => {
    if (!s) throw new ReachBoundary('a leg cannot close at a sampled pose');
    return [...s.legs.flatMap((l, i) => l.T.map((T, k) => place(T, mech.legs[i][k]))), place(s.plate, mech.platform)];
  };
  const props = [...mech.legs.flat(), mech.platform];

  // Crank angles at a pose (IK only: the same numbers as bodies(pose), without
  // the body transforms), or null if a leg cannot close.
  function crankQ(pose) {
    const Tp = poseT(pose, P.center), prev = P.lastQ(), br = P.branches(), q = [];
    for (let i = 0; i < n; i++) {
      const r = P.legs[i].solveQ(compose(Tp, P.mounts[i]), prev[i], br[i]);
      if (!r.ok) return null;
      q.push(r.q[0]);
    }
    return q;
  }

  // dq/dx (6×6, SI pose units) from crank angles at pose ± H (central).
  const jacobianOf = (qa, qb, pose) => transpose(H.map((h, k) => {
    if (!qa[k] || !qb[k]) throw new ReachBoundary(`a leg cannot close next to pose ${pose}`);
    return qa[k].map((x, i) => (x - qb[k][i]) / (2 * h * SI[k]));
  }));
  const step = (pose, k, s) => { const a = [...pose]; a[k] += s; return a; };

  function crankJacobian(pose) {
    return jacobianOf(H.map((h, k) => crankQ(step(pose, k, h))), H.map((h, k) => crankQ(step(pose, k, -h))), pose);
  }

  // FK: pose with crank angles q, Newton from `guess`. With a Jacobian J
  // (dq/dx, e.g. the last model's Jq, valid near guess) it runs the chord
  // method: each iteration costs one IK instead of thirteen; if that does not
  // converge (or steps out of reach), full Newton restarts from the guess.
  function fk(q, guess, J = null) {
    let x;
    const newton = (Jac, iters) => {
      x = [...guess];
      for (let it = 0; it < iters; it++) {
        const s = crankQ(x);
        if (!s) {
          if (Jac) return false; // the chord stepped out: let Newton try
          throw new Error(`FK left the workspace at ${x}`);
        }
        const err = q.map((qi, i) => qi - s[i]);
        if (Math.max(...err.map(Math.abs)) < 1e-10) return true;
        const dx = solve(Jac ?? crankJacobian(x), err);
        x = x.map((v, k) => v + dx[k] / SI[k]);
      }
      return false;
    };
    if (J && newton(J, 12)) return x;
    if (newton(null, 8)) return x;
    throw new Error(`FK did not converge for q=${q}`);
  }

  // Velocity-product generalized force in pose coordinates (SI) and the
  // crank bias acceleration β_q, at pose rate xd (pose units/s).
  function bias(pose, xd, Jv, Jw, Iw) {
    const m = Math.max(...xd.map(Math.abs));
    if (!(m > 0)) return { hx: new Array(6).fill(0), bq: new Array(n).fill(0) };
    const dt = 0.05 / m; // a 0.05 mm/deg step along the motion
    const at = (s) => bodies(pose.map((x, k) => x + s * xd[k] * dt));
    const sp = at(1), s0 = bodies(pose), sm = at(-1);
    const [bp, b0, bm] = [sp, s0, sm].map(all);
    const bq = s0.legs.map((l, i) => (sp.legs[i].q[0] - 2 * l.q[0] + sm.legs[i].q[0]) / dt ** 2);
    const hx = new Array(6).fill(0);
    props.forEach((b, j) => {
      const bv = [0, 1, 2].map((d) => (bp[j].c[d] - 2 * b0[j].c[d] + bm[j].c[d]) / dt ** 2);
      const Rdd = bp[j].R.map((x, k) => (x - 2 * b0[j].R[k] + bm[j].R[k]) / dt ** 2);
      const Rd = bp[j].R.map((x, k) => (x - bm[j].R[k]) / (2 * dt));
      const vee = (A) => { const D = mul3(A, tr3(b0[j].R)); return [(D[7] - D[5]) / 2, (D[2] - D[6]) / 2, (D[3] - D[1]) / 2]; };
      const bw = vee(Rdd), w = vee(Rd), I = Iw[j];
      const Ix = (v) => [0, 1, 2].map((r) => I[3 * r] * v[0] + I[3 * r + 1] * v[1] + I[3 * r + 2] * v[2]);
      const Iwv = Ix(w), Ib = Ix(bw);
      const tq = [Ib[0] + w[1] * Iwv[2] - w[2] * Iwv[1], Ib[1] + w[2] * Iwv[0] - w[0] * Iwv[2],
        Ib[2] + w[0] * Iwv[1] - w[1] * Iwv[0]];
      for (let a = 0; a < 6; a++) {
        hx[a] += b.m * (Jv[j][a][0] * bv[0] + Jv[j][a][1] * bv[1] + Jv[j][a][2] * bv[2])
          + Jw[j][a][0] * tq[0] + Jw[j][a][1] * tq[1] + Jw[j][a][2] * tq[2];
      }
    });
    return { hx, bq };
  }

  // M(q), g(q) and, given crank rates qd (rad/s), h(q, q̇) at a pose
  // (crank coordinates, SI: kg·m², N·m).
  function model(pose, qd = null) {
    // one set of ±H evaluations gives both the crank Jacobian and the body Jacobians
    const rawP = H.map((h, k) => bodies(step(pose, k, h))), rawM = H.map((h, k) => bodies(step(pose, k, -h)));
    const cranks = (raw) => raw.map((b) => b && b.legs.map((l) => l.q[0]));
    const Jq = jacobianOf(cranks(rawP), cranks(rawM), pose), Jx = inverse(Jq); // ẋ = Jx q̇
    const plus = rawP.map(all), minus = rawM.map(all);
    const Mx = zeros(6), gx = new Array(6).fill(0), JV = [], JW = [], IW = [];
    props.forEach((b, j) => {
      const Iw = (R) => mul3(mul3(R, b.I.map((v) => v * 1e-6)), tr3(R)); // kg·m², world
      const Jv = H.map((h, k) => [0, 1, 2].map((d) => (plus[k][j].c[d] - minus[k][j].c[d]) / (2 * h * SI[k])));
      const Jw = H.map((h, k) => { // ω from (R⁺ R⁻ᵀ − I)/(2h): vee of the skew part
        const D = mul3(plus[k][j].R, tr3(minus[k][j].R)), s = 2 * h * SI[k];
        return [(D[7] - D[5]) / (2 * s), (D[2] - D[6]) / (2 * s), (D[3] - D[1]) / (2 * s)];
      });
      const I = Iw(plus[0][j].R);
      JV.push(Jv); JW.push(Jw); IW.push(I);
      for (let a = 0; a < 6; a++) {
        gx[a] += b.m * G * Jv[a][2];
        for (let c = 0; c < 6; c++) {
          const Iwc = [0, 1, 2].map((r) => I[3 * r] * Jw[c][0] + I[3 * r + 1] * Jw[c][1] + I[3 * r + 2] * Jw[c][2]);
          Mx[a][c] += b.m * (Jv[a][0] * Jv[c][0] + Jv[a][1] * Jv[c][1] + Jv[a][2] * Jv[c][2])
            + Jw[a][0] * Iwc[0] + Jw[a][1] * Iwc[1] + Jw[a][2] * Iwc[2];
        }
      }
    });
    const JxT = transpose(Jx), Mq = matMul(JxT, matMul(Mx, Jx)), M = Mq.map((r) => [...r]);
    for (let i = 0; i < n; i++) M[i][i] += mech.driveInertia;
    let h = new Array(n).fill(0);
    if (qd) {
      const { hx, bq } = bias(pose, matVec(Jx, qd).map((v, k) => v / SI[k]), JV, JW, IW);
      const mb = matVec(Mq, bq);
      h = matVec(JxT, hx).map((x, i) => x - mb[i]);
    }
    return { M, g: matVec(JxT, gx), h, Jq, Jx, Mx, gx };
  }

  // Gravitational potential (J) at a pose.
  const potential = (pose) => all(bodies(pose)).reduce((s, b, j) => s + props[j].m * G * b.c[2], 0);

  return { fk, model, crankJacobian, crankQ, bodies, potential };
}
