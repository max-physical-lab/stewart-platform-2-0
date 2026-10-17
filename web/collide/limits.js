// Joint limits from geometry. Each joint is swept alone (CAD state, the
// distal side rotated by q) and checked for contact outside its bearing zone
// between the two bodies it links: the free interval around the CAD angle is
// that joint's mechanical range, and the parts that close it are recorded.
// Adjacent bodies move relative to each other only through their joint, so
// at any pose the range check replaces their mesh test exactly (up to TOL).
import { DEG, screw } from '../kin/math.js';
import { cadState } from '../kin/placement.js';

const STEP = 2, TOL = 0.05; // deg: coarse march, then bisection to TOL

// CAD state with joint j of `leg` turned by qDeg (the distal side moves).
export function sweptState(rig, leg, j, qDeg) {
  const st = cadState(rig);
  const J = rig.legs[leg].joints[j];
  const T = screw(J.point, J.dir, qDeg * DEG);
  for (let c = j + 1; c <= rig.bodies.length; c++) {
    st.legT[leg][c - 1] = T;
    for (const id of rig.legs[leg].bodies[rig.bodies[c - 1]]) st.place.set(id, T);
  }
  st.legQ[leg][j] = qDeg * DEG;
  return st;
}

// First contact walking from 0 toward ±180 (dir = ±1): {q, a, b} or null.
function edge(C, rig, leg, j, dir) {
  const only = (A, B) => A.leg === leg && B.leg === leg
    && Math.min(A.chain, B.chain) === j && Math.max(A.chain, B.chain) === j + 1;
  const hit = (q) => C.check(sweptState(rig, leg, j, q), { only }).collisions[0] ?? null;
  if (hit(0)) throw new Error(`leg ${leg} joint ${rig.chain[j]} collides at its CAD angle`);
  let ok = 0;
  for (let q = STEP; q <= 180; q += STEP) {
    const h = hit(dir * q);
    if (!h) { ok = q; continue; }
    let lo = ok, hi = q, culprit = h;
    while (hi - lo > TOL) {
      const mid = (lo + hi) / 2, m = hit(dir * mid);
      if (m) { hi = mid; culprit = m; } else lo = mid;
    }
    return { q: dir * lo, a: culprit.a, b: culprit.b };
  }
  return null;
}

// -> table[leg][joint] = {joint, min: {q,a,b}|null, max: {q,a,b}|null} (deg).
// which(leg, j): sweep only those joints (the others are left undefined).
export function sweepLimits(C, rig, log = () => {}, which = () => true) {
  return rig.legs.map((_, leg) => rig.chain.map((name, j) => {
    if (!which(leg, j)) return undefined;
    const r = { joint: name, min: edge(C, rig, leg, j, -1), max: edge(C, rig, leg, j, +1) };
    log(leg, r);
    return r;
  }));
}

// Fingerprint of what the sweep depends on: each leg's joint axes and body
// membership (not the plate or mount placement), so a stale file is caught.
export function legSignature(rig) {
  const s = JSON.stringify(rig.legs.map((g) => [
    g.joints.map((j) => [...j.point, ...j.dir].map((x) => x.toFixed(6))),
    rig.bodies.map((b) => g.bodies[b])]));
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0;
  return h.toString(16);
}

// Range checker over joint_limits.json ({signature, table} from design/limits.mjs).
export function makeLimits({ signature, table }, rig) {
  if (signature !== legSignature(rig)) {
    throw new Error('joint_limits.json was swept for different leg geometry: run `npm run limits`');
  }
  function violations(legQ) {
    const out = [];
    legQ.forEach((q, leg) => q.forEach((x, j) => {
      const { joint, min, max } = table[leg][j], d = x / DEG;
      const lim = min && d < min.q ? min : max && d > max.q ? max : null;
      if (lim) out.push({ kind: 'joint', leg, joint, qDeg: d, limitDeg: lim.q, a: lim.a, b: lim.b });
    }));
    return out;
  }
  return { table, violations };
}
