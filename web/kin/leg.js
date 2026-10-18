// (IK for the ghost's slider preview only: see platform.js.)
// One leg as a 6R serial chain in product-of-exponentials form.
// Joint axes come from rig.json in home (world) coordinates; body k moves by
// T_k(q) = screw(J1,q1)·…·screw(Jk,qk), so meshes (exported in home world
// coordinates) are placed by T_k directly.
//
// Inverse kinematics is closed-form (no iteration):
//   A          crank angle from the RUS distance equation,
//   Rc,R1      lower U-joint aims the rod at the upper center (Paden–Kahan 2),
//   Rr,R2,R3   upper gimbal matches the platform orientation (PK 2 + PK 1).
// Each subproblem has two branches. The crank's is kept by name (solveQ's
// `branch`, home's; the two meet only where the leg is fully stretched); the
// gimbals keep the one nearest the previous q, so motion is continuous. The
// gimbal locks only where the rod lines up with
// R3 (the plate normal once the mount is bolted on): far from it at home
// (rig.json legs[].check.home_Rr_vs_R3_deg).
import { add, apply, cross, dot, mul3, mv3, norm, rot, rotDist, scale,
  screw, sub, tr3, unit } from './math.js';
import { chain } from './placement.js';

// Closure tolerances. Rotation is looser: near a gimbal lock PK2's g² sits at
// float noise (~1e-11) and its square root leaves ~3e-6 rad of residual.
const POS_TOL_MM = 1e-6, ROT_TOL_RAD = 1e-5;
const wrap = (x) => Math.atan2(Math.sin(x), Math.cos(x));

// PK1: angle about unit w taking u to v (components ⟂ w).
function pk1(w, u, v) {
  const up = sub(u, scale(w, dot(w, u))), vp = sub(v, scale(w, dot(w, v)));
  return Math.atan2(dot(w, cross(up, vp)), dot(up, vp));
}

// PK2: all (a, b) with Rot(w1,a)·Rot(w2,b)·p = q, axes through the origin.
function pk2(w1, w2, p, q) {
  const c = dot(w1, w2), den = c * c - 1;
  const alpha = (c * dot(w2, p) - dot(w1, q)) / den;
  const beta = (c * dot(w1, q) - dot(w2, p)) / den;
  const n = cross(w1, w2);
  const g2 = (dot(p, p) - alpha * alpha - beta * beta - 2 * alpha * beta * c) / dot(n, n);
  if (g2 < -1e-9) return [];
  const g = Math.sqrt(Math.max(0, g2));
  return [g, -g].map((s) => {
    const z = [0, 1, 2].map((i) => alpha * w1[i] + beta * w2[i] + s * n[i]);
    return [pk1(w1, z, q), pk1(w2, p, z)];
  });
}

const nearest = (cands, prev) => cands.reduce((best, c) => {
  const d = c.reduce((s, x, i) => s + wrap(x - prev[i]) ** 2, 0);
  return d < best.d ? { c, d } : best;
}, { c: null, d: Infinity }).c;

export function makeLeg(spec) {
  const joints = spec.joints.map((j) => ({ name: j.name, p: j.point, w: unit(j.dir) }));
  const [A, Rc, R1, Rr, R2, R3] = joints;
  const { lower, upper } = spec;
  const d0 = unit(sub(upper, lower)); // rod direction at home
  // Derived here, not read from JSON: rounded file values would disagree
  // with the joint points and break exact closure.
  const rodLen = norm(sub(upper, lower));
  const pivot = add(A.p, scale(A.w, dot(sub(lower, A.p), A.w)));
  const r0 = sub(lower, pivot), c = norm(r0);
  const e1 = scale(r0, 1 / c), e2 = cross(A.w, e1);

  const forward = (q) => chain(spec, q); // the pages' forward chain (placement.js)

  // Crank angle θ: |U' - L(θ)| = rod length, L circling A (two branches).
  function crankAngles(Tt) {
    const u = sub(apply(Tt, upper), pivot);
    const a = dot(u, e1), b = dot(u, e2), h = Math.hypot(a, b);
    const k = (dot(u, u) + c * c - rodLen ** 2) / (2 * c);
    if (Math.abs(k) > h) return [];
    const base = Math.atan2(b, a), d = Math.acos(k / h);
    return [[wrap(base - d)], [wrap(base + d)]];
  }

  // The upper gimbal [Rr, R2, R3] taking the rod, set by low = [A, Rc, R1],
  // to the mount at Tt, nearest prev (a full q; PK2 has two); null if none.
  // Exact only where low closes the loop (solveQ); a simulated leg's own
  // low, closed within its softness, is placed as it is (space/kin.py
  // Legs.gimbal, for balance/contacts.py).
  function gimbal(low, Tt, prev) {
    const Trod = forward([...low, 0, 0, 0])[2];
    const G = mul3(tr3(Trod.R), Tt.R); // Rot(Rr)·Rot(R2)·Rot(R3) must equal G
    const up = nearest(pk2(Rr.w, R2.w, R3.w, mv3(G, R3.w)), prev.slice(3, 5));
    if (!up) return null;
    const H = mul3(tr3(mul3(rot(Rr.w, up[0]), rot(R2.w, up[1]))), G);
    const ref = Math.abs(dot(R3.w, [1, 0, 0])) < 0.9 ? [1, 0, 0] : [0, 1, 0];
    return [...up, pk1(R3.w, ref, mv3(H, ref))];
  }

  // Joint vector putting the mount body at Tt (relative to its CAD placement).
  // Returns a fresh q; on failure ok=false and q is a copy of prev.
  // branch: the crank branch to stay on (−1: base − d, +1: base + d; null:
  // the one nearest prev). The two meet only where the leg cannot reach any
  // farther, so a branch is kept by name: `flip` reports that the other one
  // is nearer prev — the step passed close to that singularity, and a
  // nearest-angle choice would have changed branch without a trace.
  function solveQ(Tt, prev, branch = null) {
    const fail = { q: [...prev], ok: false, posErr: Infinity, rotErr: Infinity };
    const cands = crankAngles(Tt);
    if (!cands.length) return fail;
    const near = nearest(cands, [prev[0]]);
    const th = branch ? cands[branch > 0 ? 1 : 0] : near;
    const gap = (c) => Math.abs(wrap(c[0] - prev[0]));
    const flip = gap(th) > gap(near) + 1e-12;
    const Tc = screw(A.p, A.w, th[0]);
    const aim = unit(sub(apply(Tt, upper), apply(Tc, lower)));
    const lo = nearest(pk2(Rc.w, R1.w, d0, mv3(tr3(Tc.R), aim)), prev.slice(1, 3));
    if (!lo) return fail;
    const up = gimbal([th[0], ...lo], Tt, prev);
    if (!up) return fail;
    const q = [th[0], ...lo, ...up];
    const Tm = forward(q)[5]; // closure: mount body vs platform
    const posErr = norm(sub(apply(Tm, upper), apply(Tt, upper)));
    const rotErr = rotDist(Tt.R, Tm.R);
    return { q, ok: posErr < POS_TOL_MM && rotErr < ROT_TOL_RAD, posErr, rotErr,
      branch: th === cands[1] ? 1 : -1, flip };
  }

  return { joints, forward, gimbal, solveQ };
}
