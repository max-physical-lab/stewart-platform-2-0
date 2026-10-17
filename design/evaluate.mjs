// Evaluate one platform rig: how far it moves from home in every direction
// before a constraint stops it, which constraint that is, and how stable
// (well-conditioned) it is inside the task workspace.
//
// Pose space is normalized by HALF: s = 1 along a direction is the task
// workspace edge (±25 mm, ±15° tilt, ±20° yaw). Along each ray the platform
// walks from home (branch continuity) and stops at the first of: a leg out
// of reach / IK branch jump, a joint past its swept range, a part collision,
// or clearance below CLEAR. Only the top plate is being designed, so each
// stop is classed: 'design' = the plate layout's fault (legs hitting each
// other, anything touching the plate or a mount — where the mounts sit is the
// plate design — or a singular branch jump); 'range' = a motion-range limit
// of the fixed leg/drive design (one leg's own parts below its mount, joint
// ranges, leg vs frame, reach). A crank extension e (variant.mjs extend) is a
// leg change: what it causes is classed like any other leg limit. Stability is the Jacobian of crank angles w.r.t.
// pose (rotations scaled by L): σ_min = worst-direction stiffness factor
// (platform stiffness = k_motor·σ²), κ = σ_max/σ_min (isotropy).
import { compose, DEG, poseT } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { poseState } from '../web/kin/placement.js';
import { CLEAR } from '../web/motion/kinematic.js'; // the motion space's clearance: one constant

export { CLEAR };
export const HALF = [25, 25, 25, 15, 15, 20];
// A study result's coverage fields: evaluate()'s output + the bisection depth it ran with.
export const COVERAGE = ['valid', 'faults', 'sMin', 'sMean', 'sigmaMinWorst', 'kappaWorst', 'home', 'rays', 'refine'];
const L = 100; // mm, characteristic length for rotations
export const S_MAX = 1.5, STEP = 0.1; // walk; then `refine` bisections: s resolution STEP/2^refine

// 12 axis directions + 20 seeded random combined ones (unit, normalized space).
export function directions(n = 20, seed = 11) {
  const out = [];
  for (let k = 0; k < 6; k++) for (const s of [1, -1]) out.push([0, 1, 2, 3, 4, 5].map((i) => (i === k ? s : 0)));
  let x = seed;
  const rnd = () => ((x = (x * 16807) % 2147483647) / 2147483647) * 2 - 1;
  while (out.length < 12 + n) {
    const d = [0, 1, 2, 3, 4, 5].map(rnd), m = Math.hypot(...d);
    if (m > 0.3) out.push(d.map((v) => v / m));
  }
  return out;
}

function svd6(J) { // singular values of a 6x6 via eigenvalues of JᵀJ (Jacobi)
  const A = [0, 1, 2, 3, 4, 5].map((i) => [0, 1, 2, 3, 4, 5].map((j) =>
    J.reduce((s, row) => s + row[i] * row[j], 0)));
  for (let sweep = 0; sweep < 60; sweep++) {
    for (let p = 0; p < 5; p++) for (let q = p + 1; q < 6; q++) {
      if (Math.abs(A[p][q]) < 1e-15) continue;
      const th = 0.5 * Math.atan2(2 * A[p][q], A[q][q] - A[p][p]), c = Math.cos(th), s = Math.sin(th);
      for (let k = 0; k < 6; k++) {
        const a = A[k][p], b = A[k][q];
        A[k][p] = c * a - s * b; A[k][q] = s * a + c * b;
      }
      for (let k = 0; k < 6; k++) {
        const a = A[p][k], b = A[q][k];
        A[p][k] = c * a - s * b; A[q][k] = s * a + c * b;
      }
    }
  }
  return A.map((r, i) => Math.sqrt(Math.max(0, r[i]))).sort((a, b) => a - b);
}

export function jacobian(P, pose) {
  const qs = P.lastQ(), br = P.branches(), h = 1e-3;
  const crank = (p) => P.legs.map((leg, i) => {
    const r = leg.solveQ(compose(poseT(p, P.center), P.mounts[i]), qs[i], br[i]);
    if (!r.ok) throw new Error(`jacobian probe unreachable at ${p}`);
    return r.q[0];
  });
  const cols = [0, 1, 2, 3, 4, 5].map((k) => {
    const step = k < 3 ? h : h / L / DEG, plus = [...pose], minus = [...pose];
    plus[k] += step; minus[k] -= step;
    const a = crank(plus), b = crank(minus);
    return a.map((x, i) => (x - b[i]) / (2 * h));
  });
  const J = cols[0].map((_, i) => cols.map((c) => c[i]));
  const sv = svd6(J);
  return { sigmaMin: sv[0], kappa: sv[5] / sv[0] };
}

const DESIGN_KINDS = new Set(['leg-leg', 'leg-plate', 'mount-mount', 'plate-frame']);
const onPlate = (name) => name.startsWith('platform/') || /^legs\/leg_\d+\/mount\//.test(name);
const cls = ({ kind, a, b }) => (kind !== 'joint' && (DESIGN_KINDS.has(kind) || onPlate(a) || onPlate(b)) ? 'design' : 'range');

// First violated constraint at pose (null if fine); design faults first.
export function violation(P, C, rig, limits, pose, clear = CLEAR) {
  const r = P.solve(pose);
  if (!r.ok) {
    const bad = r.legs.flatMap((l, i) => (l.ok ? [] : [i]));
    const jump = r.legs.some((l) => l.jump);
    return { type: jump ? 'branch' : 'reach', cls: jump ? 'design' : 'range', legs: bad };
  }
  const rep = C.check(poseState(rig, r), { margin: clear, limits });
  const hits = [...rep.collisions].sort((x, y) => (cls(y) === 'design') - (cls(x) === 'design'));
  const near = rep.near.filter((n) => n.d < clear).sort((x, y) => (cls(y) === 'design') - (cls(x) === 'design'));
  const c = hits[0], n = near[0];
  if (c && (cls(c) === 'design' || !n || cls(n) !== 'design')) {
    return c.kind === 'joint'
      ? { type: 'joint', cls: 'range', leg: c.leg, joint: c.joint, a: c.a, b: c.b }
      : { type: 'collision', cls: cls(c), kind: c.kind, a: c.a, b: c.b };
  }
  if (n) return { type: 'clearance', cls: cls(n), kind: n.kind, a: n.a, b: n.b, d: n.d };
  return null;
}

// Re-derive stop classes, validity and fault count of a stored result with
// the current rule (results computed before a rule change stay usable).
// Only the stored stop of each ray is reclassified: where the old rule picked
// a range stop and a design stop sat at the same pose, the design stop is
// lost, so a reused result can undercount faults — final picks are re-run.
export function reclassify(res) {
  const fix = (st) => (st && (st.type === 'collision' || st.type === 'clearance') ? { ...st, cls: cls(st) } : st);
  const home = res.home && { ...res.home, violation: fix(res.home.violation) };
  const rays = res.rays.map((r) => ({ ...r, stop: fix(r.stop) }));
  const faults = rays.filter((r) => r.stop?.cls === 'design').length;
  return { ...res, home, rays, faults, valid: !home?.violation && faults === 0 };
}

// One ray from home (home = the home violation, null if clear): walk out in
// STEP until the first violation, then `refine` bisections; the stop is the
// violation at the last violated sample. Stability at s = 0.5 and 1.
export function walk(P, C, rig, limits, d, home, { refine = 3, half = HALF, clear = CLEAR } = {}) {
  P.reset();
  const at = (s) => d.map((v, i) => v * s * half[i]);
  let ok = 0, stop = home;
  const stab = [];
  if (!home) {
    for (let s = STEP; s <= S_MAX + 1e-9; s += STEP) {
      const v = violation(P, C, rig, limits, at(s), clear);
      if (v) { stop = v; break; }
      ok = s;
      if (Math.abs(s - 0.5) < 1e-9 || Math.abs(s - 1) < 1e-9) stab.push(jacobian(P, at(s)));
    }
    if (stop) {
      let lo = ok, hi = ok + STEP;
      for (let k = 0; k < refine; k++) {
        P.reset(); P.solve(at(lo));
        const mid = (lo + hi) / 2, v = violation(P, C, rig, limits, at(mid), clear);
        if (v) { hi = mid; stop = v; } else lo = mid;
      }
      ok = lo;
    }
  }
  return { dir: d, s: ok, stop, stab };
}

export function evaluate(rig, C, limits, dirs = directions(), { refine = 3 } = {}) {
  const P = makePlatform(rig);
  const home = violation(P, C, rig, limits, [0, 0, 0, 0, 0, 0]);
  const homeJ = jacobian(P, [0, 0, 0, 0, 0, 0]);
  const rays = dirs.map((d) => walk(P, C, rig, limits, d, home, { refine }));
  const stab = [homeJ, ...rays.flatMap((r) => r.stab)];
  const faults = rays.filter((r) => r.stop?.cls === 'design');
  return {
    // no plate-caused stop in any direction (null: home only, no verdict)
    valid: rays.length ? !home && faults.length === 0 : null,
    faults: faults.length,
    sMin: rays.length ? Math.min(...rays.map((r) => r.s)) : null,
    sMean: rays.length ? rays.reduce((a, r) => a + r.s, 0) / rays.length : null,
    sigmaMinWorst: Math.min(...stab.map((x) => x.sigmaMin)),
    kappaWorst: Math.max(...stab.map((x) => x.kappa)),
    home: { violation: home, ...homeJ },
    rays,
  };
}
