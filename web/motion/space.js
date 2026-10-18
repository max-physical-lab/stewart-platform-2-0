// The motion space: every pose the platform can take, reached continuously
// from zero (pose 0). One definition for every consumer — the design CLI, the pages
// (the agent page), and Python through design/space_server.mjs
// (twin/space.py: the host's gate, the MJCF limits):
//   feasible = the kinematic constraints (kinematic.js)
//            ∧ no part contact outside a joint's bearing zone
//            ∧ clearance ≥ margin between parts that do not touch by design
// checked cheap first: IK and joint tables (µs), then the meshes
// (collide/engine.js probe, ms). The platform P (kin/platform.js) carries the
// IK branch, so every query walks from P's pose.
//
// walk(P, to): from P's pose along the straight line, to the first
// violation. The kinematic root comes first (a march, then bisection: those
// constraints are smooth); the meshes then verify the stretch below it in
// steps where no part moves more than `step` mm between samples (its
// bounding sphere: |Δc| + ρ·angle; placements are taken to change
// monotonically over a step this short). At step = margin / 2 two parts close
// in by at most the margin per step: between two samples where they clear the
// margin they keep at least margin / 2 — no contact between parts held to the
// clearance can fall between samples (a gap under the margin can, down to
// margin / 2). Parts that only must not touch (one leg's own) would have to
// cross a wall thinner than 2·step. The first violation is bisected to TOL.
// slice(P, axis, sign): the connected feasible interval along one pose axis.
// Both are generators; one dropped before it finishes leaves P where it was.
// Dependency-free: the collider is passed in.
import { fnv, partnerSignature } from '../collide/limits.js';
import { add, mv3, norm, rotDist, sub } from '../kin/math.js';
import { poseState } from '../kin/placement.js';
import { makePlatform } from '../kin/platform.js';
import { CLEAR, kinematic } from './kinematic.js';

// What a motion space was computed for (motion_space.json): the assembly,
// the joint and partner tables (joint_limits.json), the clearance and the
// operational error (error.js; null: none, the design's own geometry), and by
// which program: SEARCH counts changes that make the same inputs give another
// motion_space.json (search, certification, home, envelope; 2: the extents
// search's reseeding; 3: the Python search, space/, which writes
// motion_space.json — space/space.py SEARCH, the same value; 4: every
// certified pose recorded, `certified`; 5: the error ball's bounds sound to
// first order over the whole ball — the probe's triangle trees, slabs vertex
// by vertex, every leg's reach residual; 6: second order and past — the
// ball's two-axis mixes, each leg's ratio, the singular stop; 7: the mesh
// test tries the fast certificates first, the two-joint clearance tables
// among them — space/clearance.py), so an older file is refused.
export const SEARCH = 7;
export const spaceSignature = (rig, catalog, limitsFile, margin = CLEAR, err = null) => fnv(JSON.stringify(
  [partnerSignature(rig, catalog), limitsFile.table, limitsFile.partners, margin, err, SEARCH]));

const KIN = [2, 2, 2, 1, 1, 1]; // mm, deg: kinematic march
export const TOL = [0.01, 0.01, 0.01, 0.005, 0.005, 0.005]; // mm, deg: boundary resolution
const BACKOFF = [0.01, 0.01, 0.01, 0.01, 0.01, 0.01]; // kept inside a reach / branch root (dynamics.js differences)
export const SCAN = 4; // mm: a slice's first mesh pass (finds what stops it; a thinner violation can slip through)

// collider: collide/engine.js (null: the kinematic side only); limits:
// collide/limits.js (its partner ranges count at the margin they were swept
// with; at another margin the meshes decide those pairs); err: error.js
// {e, rho} (the machine: error.js ERR, recorded in motion_space.json; null: design studies).
export function makeSpace({ rig, collider = null, limits = null, margin = CLEAR, step = margin / 2, err = null }) {
  if (err && !limits) throw new Error('makeSpace: the operational error needs the joint tables (limits)');
  const partners = Boolean(limits?.partners && limits.margin === margin);
  const probe = (k) => collider.probe(k.st, { margin, limits, err: k.dq && { dq: k.dq, ext: k.ext } });
  // every moving part's bounding sphere (CAD coordinates): center, radius
  const spheres = (collider?.parts ?? []).filter((p) => p.group !== 'static').map((p) => {
    const { min, max } = p.geometry.boundingBox, e = p.F.elements; // column-major
    const m = [(min.x + max.x) / 2, (min.y + max.y) / 2, (min.z + max.z) / 2];
    const c = [0, 1, 2].map((i) => e[i] * m[0] + e[4 + i] * m[1] + e[8 + i] * m[2] + e[12 + i]);
    return { id: p.id, c, r: Math.hypot(max.x - min.x, max.y - min.y, max.z - min.z) / 2 };
  });

  // Most any part moves from one placement state to another (mm, a bound).
  function moved(st0, st1) {
    let worst = 0;
    const turn = new Map(); // a body's parts share its transform
    for (const s of spheres) {
      const A = st0.place.get(s.id), B = st1.place.get(s.id);
      if (!turn.has(B)) turn.set(B, rotDist(B.R, A.R));
      const d = norm(sub(add(mv3(B.R, s.c), B.t), add(mv3(A.R, s.c), A.t))) + s.r * turn.get(B);
      if (d > worst) worst = d;
    }
    return worst;
  }

  // The last state of each platform the meshes cleared: a walk from there
  // skips probing its start again (a stream of small moves costs one probe each).
  const cleared = new WeakMap();
  const mark = (P) => cleared.set(P, P.save());
  const same = (a, b) => a.last.every((x, k) => x === b.last[k]) && a.qs.every((q, i) => q.every((x, j) => x === b.qs[i][j]));
  const known = (P) => cleared.has(P) && same(cleared.get(P), P.save());

  // P to `pose` if feasible -> {stop: null, st (placement.js state)}; else
  // {stop} and P stays. meshes: false = the kinematic side only.
  function check(P, pose, { meshes = true } = {}) {
    const saved = P.save(), { r, stop, dq, ext } = kinematic(P, pose, limits, { partners, err });
    if (stop) return { stop };
    const k = { stop: null, st: poseState(rig, r), r, dq, ext };
    if (meshes && collider) {
      const v = probe(k); // a mesh stop: the tables passed in kinematic()
      if (v) {
        P.restore(saved);
        return { stop: v };
      }
      mark(P);
    }
    return k;
  }

  // A generator (yields u after each mesh probe, for time slicing) ->
  // {pose, u, stop}: the last feasible pose on the line from P's pose to
  // `to` (u ∈ [0, 1] of the way) and what stops it there (null: reached).
  // P ends at that pose. step: the part step of the mesh pass.
  function* walk(P, to, opts = {}) {
    const start = P.save();
    let done = false;
    try {
      const out = yield* walkFrom(P, start, to, opts);
      done = true;
      return out;
    } finally {
      if (!done) P.restore(start);
    }
  }

  function* walkFrom(P, start, to, { step: dmax = step, meshes = true }) {
    if (to.length !== 6 || !to.every(Number.isFinite)) throw new Error(`walk to [${to}]: want 6 finite coordinates`);
    const from = P.last(), d = to.map((x, k) => x - from[k]);
    const at = (u) => from.map((x, k) => x + u * d[k]);
    const per = (lim) => Math.min(...d.map((x, k) => (Math.abs(x) > 1e-12 ? lim[k] / Math.abs(x) : Infinity)));
    const tolU = per(TOL);
    if (tolU === Infinity) return { pose: [...from], u: 1, stop: null };
    // 1. the kinematic root
    let lo = 0, hi = null, kstop = null, sLo = start;
    for (let u = Math.min(1, per(KIN)); ; u = Math.min(1, u + per(KIN))) {
      const { stop } = check(P, at(u), { meshes: false });
      if (stop) { hi = u; kstop = stop; break; }
      lo = u; sLo = P.save();
      if (u >= 1) break;
    }
    if (hi !== null) {
      while (hi - lo > tolU) {
        const mid = (lo + hi) / 2;
        P.restore(sLo);
        const { stop } = check(P, at(mid), { meshes: false });
        if (stop) { hi = mid; kstop = stop; } else { lo = mid; sLo = P.save(); }
      }
      if (kstop.type === 'reach' || kstop.type === 'branch') {
        const back = Math.max(0, lo - per(BACKOFF));
        P.restore(sLo); // a short step back from the last solved state
        if (back > 0 && check(P, at(back), { meshes: false }).stop) {
          throw new Error(`walk: ${at(back)} does not solve a backoff away from ${at(lo)}`);
        }
        lo = back; sLo = P.save();
      }
    }
    const end = lo;
    if (!meshes || !collider) {
      P.restore(end > 0 ? sLo : start);
      return { pose: at(end), u: end, stop: kstop };
    }
    P.restore(start);
    // 2. the meshes below it
    const first = known(P) ? { stop: null, st: poseState(rig, P.solve(from)) } : check(P, from);
    if (first.stop) return { pose: [...from], u: 0, stop: first.stop };
    let u = 0, st0 = first.st, s0 = P.save(), h = end;
    function* bisect(a, b, sA, stop) {
      while (b - a > tolU) {
        const mid = (a + b) / 2;
        P.restore(sA);
        const c = check(P, at(mid));
        yield mid;
        if (c.stop) { b = mid; stop = c.stop; } else { a = mid; sA = P.save(); }
      }
      P.restore(sA);
      mark(P);
      return { pose: at(a), u: a, stop };
    }
    while (u < end) {
      const u1 = Math.min(end, u + h), k = check(P, at(u1), { meshes: false });
      if (k.stop) { P.restore(s0); return yield* bisect(u, u1, s0, k.stop); } // between kinematic samples
      const m = moved(st0, k.st);
      if (m > dmax) {
        P.restore(s0);
        if (u1 - u > tolU) { h = (u1 - u) * Math.max(0.1, (0.9 * dmax) / m); continue; }
        mark(P); // a step under TOL moves a part more than `step`: the edge of a singularity
        return { pose: at(u), u, stop: { type: 'singular', moved: m } };
      }
      const v = probe(k);
      yield u1;
      if (v) { P.restore(s0); return yield* bisect(u, u1, s0, v); }
      h = (u1 - u) * Math.min(2, (0.9 * dmax) / Math.max(m, 1e-9));
      u = u1; st0 = k.st; s0 = P.save();
    }
    mark(P);
    return { pose: at(end), u: end, stop: kstop };
  }

  const run = (g) => { let r = g.next(); while (!r.done) r = g.next(); return r.value; };

  // A polyline from P's pose through `poses` (a planned move, a script),
  // walked segment by segment: {pose, index, u, stop} — the last feasible
  // pose, on segment `index` (to poses[index]) at u of its way. A generator
  // like walk; P ends at that pose.
  function* path(P, poses) {
    if (!poses.length) throw new Error('path: no poses');
    let last = { pose: P.last(), u: 0, stop: null }, index = 0;
    for (; index < poses.length; index++) {
      last = yield* walk(P, poses[index]);
      if (last.stop) break;
    }
    return { pose: last.pose, index: Math.min(index, poses.length - 1), u: last.u, stop: last.stop };
  }

  // The connected feasible interval along `axis` from P's pose toward sign
  // (±1), from `reach` away (farther while nothing stops it), in three
  // passes: kinematic, scan (SCAN mm part steps), certify (`step`). A
  // generator: yields {pass, value, stop} at the end of each pass (value: the
  // axis coordinate of the last feasible pose) and {pass, at} as the meshes
  // go. P is left where it was.
  function* slice(P, axis, sign, { reach = 50 } = {}) {
    const s0 = P.save(), from = P.last();
    try {
      const toward = (dist) => from.map((x, k) => (k === axis ? x + sign * dist : x));
      let kin = null;
      for (let dist = Math.max(reach, 1); ; dist *= 2) {
        kin = run(walk(P, toward(dist), { meshes: false }));
        P.restore(s0);
        if (kin.stop || dist > 1e4) break;
      }
      yield { pass: 'kinematic', value: kin.pose[axis], stop: kin.stop };
      if (!collider) return;
      let last = { value: kin.pose[axis], stop: kin.stop };
      for (const [pass, dmax] of [['scan', SCAN], ['certify', step]]) {
        const g = walk(P, kin.pose.map((x, k) => (k === axis ? last.value : x)), { step: dmax });
        let r = g.next();
        for (; !r.done; r = g.next()) yield { pass, at: from[axis] + r.value * (last.value - from[axis]) };
        P.restore(s0);
        last = { value: r.value.pose[axis], stop: r.value.stop ?? last.stop };
        yield { pass, ...last };
      }
    } finally {
      P.restore(s0);
    }
  }

  return { rig, collider, limits, margin, step, err, platform: () => makePlatform(rig), check, walk, path, slice, moved,
    segment: (P, to, opts) => run(walk(P, to, opts)), certify: (P, poses) => run(path(P, poses)) };
}
