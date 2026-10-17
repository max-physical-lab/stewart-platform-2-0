// Ray evaluation by root finding (the `root` method of a fidelity level).
//
// Along a ray s ↦ pose(s) = s·d∘half, the IK-side constraints — reach, branch
// continuity, every joint inside its swept range (joint_limits.json) — need
// no meshes: their first violation is found by a fine march and bisection to
// 1e-6 in s at ~0.05 ms per IK solve (ikRoot). Joint margins are continuous
// (degrees to the nearer limit); reach and branch are where the closed-form
// IK stops existing or jumps.
//
// The meshes then only verify the stretch below that root: collision checks at
// s = verify, 2·verify, … (and 0.5, 1 for the stability samples) below the IK
// stop, one at the last IK-clear s, and one at the IK stop itself, whose
// violated side tells whether a mesh contact is there too (a plate-caused one
// is reported first, as in evaluate.mjs). A mesh violation found at a sample is bracketed by the last
// clear sample and bisected to STEP/2^refine, as the walk does. With
// verify = STEP the mesh samples are the walk's own, so every mesh stop is
// found in the same bracket; an IK stop gets its exact root instead of a
// bisection (refine mesh checks saved per IK-limited ray).
//
// ikRoot's s is also an upper bound of the ray's s at any fidelity, within
// TOL (a mesh sample can fall in (ik.s, ik.hi)): the IK constraints are a
// subset of all constraints.
//
// refined (in the result): whether s came out of a bisection, the only step
// that uses refine. An unrefined ray is the same at every refine (same
// samples, same checks); a refined one at a higher refine continues the same
// halvings, so its s there lies in [s, hi) — hi (in the result): the
// bisection's last violated s, <= s + STEP/2^refine (design/method/certify.mjs).
// One bisection is empty: a clear sample in (ik.s, ik.hi) above a violating
// ik.s gives s > hi, the same s at every refine.
import { DEG } from '../../web/kin/math.js';
import { jacobian, S_MAX, STEP, violation } from '../evaluate.mjs';

export { S_MAX, STEP };
const H = 0.02; // IK march step (s)
export const TOL = 1e-6; // IK root tolerance (s)

// Smallest margin (deg) of any limited joint to its swept range: < 0 = past it.
function jointMargin(table, legs) {
  let best = { m: Infinity };
  legs.forEach((l, leg) => l.q.forEach((x, j) => {
    const { joint, min, max } = table[leg][j], d = x / DEG;
    if (min && d - min.q < best.m) best = { m: d - min.q, leg, joint, lim: min };
    if (max && max.q - d < best.m) best = { m: max.q - d, leg, joint, lim: max };
  }));
  return best;
}

// IK state at s: null if every IK constraint holds, else the violation.
function ikViolation(P, table, at, s) {
  const r = P.solve(at(s));
  if (!r.ok) {
    const jump = r.legs.some((l) => l.jump);
    return { type: jump ? 'branch' : 'reach', cls: jump ? 'design' : 'range', legs: r.legs.flatMap((l, i) => (l.ok ? [] : [i])) };
  }
  const j = jointMargin(table, r.legs);
  return j.m < 0 ? { type: 'joint', cls: 'range', leg: j.leg, joint: j.joint, a: j.lim.a, b: j.lim.b } : null;
}

// First IK violation along the ray: {s: last clear s, hi: first violated s
// (s + TOL), stop} or {s: sMax, hi: null, stop: null}. Leaves P at s.
export function ikRoot(P, table, d, { half, sMax = S_MAX } = {}) {
  const at = (s) => d.map((v, i) => v * s * half[i]);
  P.reset();
  let lo = 0, hi = null, stop = null;
  for (let k = 1; lo < sMax - 1e-12; k++) {
    const s = Math.min(k * H, sMax), v = ikViolation(P, table, at, s);
    if (v) { hi = s; stop = v; break; }
    lo = s;
  }
  if (!stop) return { s: sMax, hi: null, stop: null };
  P.solve(at(lo)); // back to the clear side (a joint violation leaves P past it)
  while (hi - lo > TOL) {
    const mid = (lo + hi) / 2, v = ikViolation(P, table, at, mid);
    if (v) { hi = mid; stop = v; P.solve(at(lo)); } else lo = mid;
  }
  return { s: lo, hi, stop };
}

// Bisect a mesh violation in (lo, hi] (hi violated) to STEP/2^refine.
function bisect(P, C, rig, limits, at, lo, hi, stop, res, clear) {
  while (hi - lo > res * (1 + 1e-9)) {
    P.reset(); P.solve(at(lo));
    const mid = (lo + hi) / 2, v = violation(P, C, rig, limits, at(mid), clear);
    if (v) { hi = mid; stop = v; } else lo = mid;
  }
  return { s: lo, stop, hi };
}

// One ray, root method -> {dir, s, stop, stab, refined, hi} (evaluate.mjs
// walk's shape; hi only when refined).
export function rootRay(P, C, rig, limits, d, home, { refine = 3, half, clear, verify = STEP, sMax = S_MAX } = {}) {
  if (home) return { dir: d, s: 0, stop: home, stab: [], refined: false };
  const at = (s) => d.map((v, i) => v * s * half[i]), res = STEP / 2 ** refine;
  const ik = ikRoot(P, limits.table, d, { half, sMax });
  const below = (s) => (ik.hi ? s < ik.hi - 1e-9 : s <= sMax + 1e-9); // strictly below the IK stop, or up to sMax
  const samples = [];
  for (let k = 1; below(k * verify); k++) samples.push(+(k * verify).toFixed(12));
  for (const s of [0.5, 1, ...(ik.hi ? [] : [sMax])]) if (below(s) && !samples.some((x) => Math.abs(x - s) < 1e-9)) samples.push(s);
  samples.sort((a, b) => a - b);
  P.reset();
  let lo = 0;
  const stab = [];
  for (const s of samples) {
    const v = violation(P, C, rig, limits, at(s), clear);
    if (v) return { dir: d, ...bisect(P, C, rig, limits, at, lo, s, v, res, clear), stab, refined: true };
    lo = s;
    if (Math.abs(s - 0.5) < 1e-9 || Math.abs(s - 1) < 1e-9) stab.push(jacobian(P, at(s)));
  }
  if (!ik.hi) return { dir: d, s: lo, stop: null, stab, refined: false };
  // the meshes over the rest of the stretch: at the last IK-clear s (always
  // solvable; reach and branch stops have no pose beyond it)
  P.reset(); P.solve(at(lo));
  const v0 = violation(P, C, rig, limits, at(ik.s), clear);
  if (v0) return { dir: d, ...bisect(P, C, rig, limits, at, lo, ik.s, v0, res, clear), stab, refined: true };
  // at the IK stop (within TOL): a mesh contact there is reported first
  const v = violation(P, C, rig, limits, at(ik.hi), clear);
  return { dir: d, s: ik.s, stop: v && (v.type === 'collision' || v.type === 'clearance') ? v : v ?? ik.stop, stab, refined: false };
}
