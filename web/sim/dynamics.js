// Rigid-body dynamics of the whole platform in crank coordinates q (rad,
// relative to the CAD angle), from the twin's own kinematics:
//
//   M(q) q̈ = τ − g(q)          (velocity-product terms neglected: see below)
//
// M = Σ_bodies (m·J_vᵀJ_v + J_ωᵀ I_w J_ω) + diag(drive inertia), where J_v,
// J_ω map crank rates to each body's centroid velocity and angular velocity
// (cranks, yokes, rods, forks, mounts, plate + payload — every body moves as
// the closed chain dictates); g = ∂V/∂q from the same Jacobians. Body
// Jacobians come from central differences in pose space through the exact
// IK, then x = FK(q) via Newton. Coriolis/centrifugal terms are dropped: at
// the platform's speeds (crank ≲ 2 rad/s) they are < 1 % of gravity.
import { compose, DEG, mul3, poseT, tr3 } from '../kin/math.js';
import { inverse, matMul, matVec, solve, transpose, zeros } from './linalg.js';
import { G } from './params.js';

const H = [1e-3, 1e-3, 1e-3, 1e-3, 1e-3, 1e-3]; // FD step, pose units (mm, deg)
const SI = [1e-3, 1e-3, 1e-3, DEG, DEG, DEG]; // pose unit -> m, rad

export function makeDynamics(P, mech) {
  const n = P.legs.length;

  // Every body's world transform at a pose (null if a leg cannot close).
  function bodies(pose) {
    const Tp = poseT(pose, P.center), prev = P.lastQ(), out = [];
    for (let i = 0; i < n; i++) {
      const Tm = compose(Tp, P.mounts[i]), r = P.legs[i].solveQ(Tm, prev[i]);
      if (!r.ok) return null;
      out.push({ q: r.q, T: [...P.legs[i].forward(r.q).slice(0, 5), Tm] });
    }
    return { legs: out, plate: compose(Tp, P.home) };
  }

  // World centroid (m) and rotation of a body with props b under T.
  const place = (T, b) => ({ c: [0, 1, 2].map((k) => (T.R[3 * k] * b.c[0] + T.R[3 * k + 1] * b.c[1]
    + T.R[3 * k + 2] * b.c[2] + T.t[k]) * 1e-3), R: T.R });
  const all = (s) => [...s.legs.flatMap((l, i) => l.T.map((T, k) => place(T, mech.legs[i][k]))),
    place(s.plate, mech.platform)];
  const props = [...mech.legs.flat(), mech.platform];

  // Crank angles at a pose and dq/dx (6×6, SI pose units).
  function crankJacobian(pose) {
    const cols = H.map((h, k) => {
      const a = [...pose], b = [...pose];
      a[k] += h; b[k] -= h;
      const qa = bodies(a), qb = bodies(b);
      if (!qa || !qb) throw new Error(`pose ${pose} at the reach boundary`);
      return qa.legs.map((l, i) => (l.q[0] - qb.legs[i].q[0]) / (2 * h * SI[k]));
    });
    return transpose(cols);
  }

  // FK: pose with crank angles q (Newton from `guess`).
  function fk(q, guess) {
    let x = [...guess];
    for (let it = 0; it < 8; it++) {
      const s = bodies(x);
      if (!s) throw new Error(`FK left the workspace at ${x}`);
      const err = q.map((qi, i) => qi - s.legs[i].q[0]);
      if (Math.max(...err.map(Math.abs)) < 1e-10) return x;
      const dx = solve(crankJacobian(x), err);
      x = x.map((v, k) => v + dx[k] / SI[k]);
    }
    throw new Error(`FK did not converge for q=${q}`);
  }

  // M(q) and g(q) at a pose (crank coordinates, SI: kg·m², N·m).
  function model(pose) {
    const Jq = crankJacobian(pose), Jx = inverse(Jq); // ẋ = Jx q̇
    const plus = H.map((h, k) => { const a = [...pose]; a[k] += h; return all(bodies(a)); });
    const minus = H.map((h, k) => { const a = [...pose]; a[k] -= h; return all(bodies(a)); });
    const Mx = zeros(6), gx = new Array(6).fill(0);
    props.forEach((b, j) => {
      const Iw = (R) => mul3(mul3(R, b.I.map((v) => v * 1e-6)), tr3(R)); // kg·m², world
      const Jv = H.map((h, k) => [0, 1, 2].map((d) => (plus[k][j].c[d] - minus[k][j].c[d]) / (2 * h * SI[k])));
      const Jw = H.map((h, k) => { // ω from (R⁺ R⁻ᵀ − I)/(2h): vee of the skew part
        const D = mul3(plus[k][j].R, tr3(minus[k][j].R)), s = 2 * h * SI[k];
        return [(D[7] - D[5]) / (2 * s), (D[2] - D[6]) / (2 * s), (D[3] - D[1]) / (2 * s)];
      });
      const I = Iw(plus[0][j].R);
      for (let a = 0; a < 6; a++) {
        gx[a] += b.m * G * Jv[a][2];
        for (let c = 0; c < 6; c++) {
          const Iwc = [0, 1, 2].map((r) => I[3 * r] * Jw[c][0] + I[3 * r + 1] * Jw[c][1] + I[3 * r + 2] * Jw[c][2]);
          Mx[a][c] += b.m * (Jv[a][0] * Jv[c][0] + Jv[a][1] * Jv[c][1] + Jv[a][2] * Jv[c][2])
            + Jw[a][0] * Iwc[0] + Jw[a][1] * Iwc[1] + Jw[a][2] * Iwc[2];
        }
      }
    });
    const M = matMul(transpose(Jx), matMul(Mx, Jx));
    for (let i = 0; i < n; i++) M[i][i] += mech.driveInertia;
    return { M, g: matVec(transpose(Jx), gx), Jq, Mx, gx };
  }

  // Gravitational potential (J) at a pose.
  const potential = (pose) => all(bodies(pose)).reduce((s, b, j) => s + props[j].m * G * b.c[2], 0);

  return { fk, model, crankJacobian, bodies, potential };
}
