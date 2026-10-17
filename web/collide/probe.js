// The collider's boolean side (engine.js builds it on the same parts and
// pairs): probe(state), the first violation or null — the motion space
// (web/motion/space.js), boolean tests that stop at the first hit, the last
// culprit first; under the operational error, drift.js's certificates — and
// distance(state, i, k, max), one pair's mesh distance.
import { Box3, Line3, Matrix4, Vector3 } from 'three';
import { CLEAR } from '../motion/kinematic.js';
import { makeDrift } from './drift.js';

export const setMat = (M, { R, t }) => M.set(
  R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);
export const mat = (T) => setMat(new Matrix4(), T);

// engine.js's parts, pairs, placement lookup, bearing-zone test and table rules.
export function makeProbe({ rig, parts, pairs, placed, inZone, withPartners, tabled }) {
  const inv = new Matrix4(), rel = new Matrix4(), line = new Line3();
  const s0 = new Vector3(), e0 = new Vector3(), cpA = {}, cpB = {};

  // Boolean narrow phase of one pair, by the rules of engine.js pair():
  // 'collision', 'clearance' (closer than margin; a self pair only if given
  // one) or null.
  function hit(i, k, kind, joint, M, legM, margin) {
    const A = parts[i], B = parts[k];
    inv.copy(M[i]).invert();
    rel.multiplyMatrices(inv, M[k]);
    if (margin > 0) { // a contact is distance 0: one query, stopped at the first point under the margin
      if (!A.geometry.boundsTree.closestPointToGeometry(B.geometry, rel, cpA, cpB, margin, margin)
        || !(cpA.distance < margin)) return null;
      return cpA.distance > 0 ? 'clearance' : 'collision';
    }
    let found = false;
    A.geometry.boundsTree.bvhcast(B.geometry.boundsTree, rel, {
      intersectsTriangles(t1, t2) {
        if (!t1.intersectsTriangle(t2, line, true) || line.distance() < 1e-6) return false;
        if (joint >= 0) {
          s0.copy(line.start).applyMatrix4(M[i]);
          e0.copy(line.end).applyMatrix4(M[i]);
          if (inZone(s0, A.leg, joint, legM) && inZone(e0, A.leg, joint, legM)) return false;
        }
        found = true;
        return true; // stop
      },
    });
    return found ? 'collision' : null;
  }

  // Parts i and k's mesh distance at a placement state, up to max (Infinity
  // beyond), and the direction from i's closest point to k's in i's CAD
  // frame (null at a contact or beyond max).
  const Ma = new Matrix4(), Mb = new Matrix4(), pw = new Vector3(), qw = new Vector3();
  function nearest(state, i, k, max) {
    const A = parts[i], B = parts[k], TA = placed(state, A);
    setMat(Ma, TA).multiply(A.F);
    setMat(Mb, placed(state, B)).multiply(B.F);
    rel.multiplyMatrices(inv.copy(Ma).invert(), Mb);
    const found = A.geometry.boundsTree.closestPointToGeometry(B.geometry, rel, cpA, cpB, 0, max);
    if (!found || !(cpA.distance <= max)) return { d: Infinity, axis: null };
    pw.copy(cpA.point).applyMatrix4(Ma);
    qw.copy(cpB.point).applyMatrix4(Mb).sub(pw);
    const n = qw.length(), R = TA.R;
    if (!(n > 1e-6)) return { d: cpA.distance, axis: null };
    qw.divideScalar(n); // world -> i's CAD frame: Rᵀ
    return { d: cpA.distance, axis: [R[0] * qw.x + R[3] * qw.y + R[6] * qw.z,
      R[1] * qw.x + R[4] * qw.y + R[7] * qw.z, R[2] * qw.x + R[5] * qw.y + R[8] * qw.z] };
  }
  const distance = (state, i, k, max) => nearest(state, i, k, max).d;

  // Exact distances seen per pair, with the two parts' relative placement
  // and an axis then (the closest points', or the convex hulls'): a pair
  // that has since moved (one part's bounding sphere in the other's frame)
  // less than its distance exceeds what it needs is clear without a mesh
  // query, and so is one whose slab along that axis (drift.js) still clears
  // it. A query looks REACH mm past the need, so a pair well apart stays
  // clear for that much motion.
  const REACH = 3, seen = new Map(), relNow = new Matrix4(), cNow = new Vector3(), cThen = new Vector3();
  for (const p of parts) if (!p.geometry.boundingSphere) p.geometry.computeBoundingSphere();
  function moved(m, M, i, k) {
    relNow.multiplyMatrices(inv.copy(M[i]).invert(), M[k]);
    const { center, radius } = parts[k].geometry.boundingSphere, a = relNow.elements, b = m.rel.elements;
    const tr = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[4] * b[4] + a[5] * b[5] + a[6] * b[6]
      + a[8] * b[8] + a[9] * b[9] + a[10] * b[10]; // trace(R_now · R_thenᵀ)
    const turned = Math.acos(Math.max(-1, Math.min(1, (tr - 1) / 2)));
    return cNow.copy(center).applyMatrix4(relNow).distanceTo(cThen.copy(center).applyMatrix4(m.rel)) + radius * turned;
  }
  const memoClear = (n, i, k, M, need) => { const m = seen.get(n); return Boolean(m) && m.d - moved(m, M, i, k) >= need; };
  function measure(state, n, i, k, M, need) { // the exact distance up to need + REACH, remembered
    const x = nearest(state, i, k, need + REACH);
    remember(n, i, k, M, Math.min(x.d, need + REACH), x.axis ?? seen.get(n)?.axis ?? null);
    return x;
  }
  function remember(n, i, k, M, d, axis) { // d: the distance here or a lower bound on it
    seen.set(n, { d, axis, rel: new Matrix4().multiplyMatrices(inv.copy(M[i]).invert(), M[k]) });
  }

  // Mount–mount pairs at their bolted placement (rig.legs[i].mount), once per
  // margin: the first violation or null.
  const bolted = new Map();
  function boltedHit(margin) {
    if (!bolted.has(margin)) {
      const M = parts.map((p) => (p.group === 'platform' && p.leg >= 0
        ? mat({ R: rig.legs[p.leg].mount.R.flat(), t: rig.legs[p.leg].mount.t }).multiply(p.F) : null));
      let first = null;
      for (const [i, k, kind, joint] of pairs) {
        if (kind !== 'mount-mount') continue;
        const type = hit(i, k, kind, joint, M, null, margin);
        if (type) { first = { type, kind, a: parts[i].name, b: parts[k].name }; break; }
      }
      bolted.set(margin, first);
    }
    return bolted.get(margin);
  }

  // The first violation at a pose state (placement.js poseState: the mounts
  // bolted to the plate, as the mount–mount pairs are decided), or null: a
  // joint past its table ({kind: 'joint', …} as limits.js reports it), else
  // {type, kind, a, b}. Same pairs and rules as check(), so the verdict is
  // check()'s; the type is a label only: 'collision' for a distance-0 hit (a
  // touch, which check() lists as near), 'clearance' for the first point
  // found under the margin (a pair may penetrate elsewhere). err ({dq, ext}:
  // motion/error.js slack's): the joint ranges shrink by dq; a mesh pair
  // must keep its clearance over the error ball (drift.js), cheapest
  // certificate first — its last distance less its motion since, its slab
  // along the last axis, the pieces' bound, the slab along the convex hulls'
  // own axis — then the meshes' distance with a slab along the closest
  // points, and only where that slab is loose the gap's own closure ({need}
  // in the stop: what it would take here).
  const Mp = parts.map(() => new Matrix4()), boxes = parts.map(() => new Box3());
  const legMp = rig.legs.map(() => rig.bodies.map(() => new Matrix4()));
  let culprit = -1; // the pair that hit last: tried first (a bisection keeps hitting it)
  const drift = makeDrift(rig, parts), LOOSE = 0.01; // mm: a slab this close to the distance is its closure
  function probe(state, { margin = CLEAR, limits = null, err = null } = {}) {
    if (err && !limits) throw new Error('probe: the operational error needs the joint tables (limits): adjacent bodies have no slack without them');
    // closestPointToGeometry finds nothing at a 0 threshold: a contact is a distance under the margin
    if (!(margin > 0)) throw new Error(`probe margin ${margin}: want > 0`);
    const partners = withPartners(limits, margin);
    if (limits) {
      const [j] = limits.violations(state.legQ, { partners, slack: err?.dq });
      if (j) return j;
    }
    const fixed = boltedHit(margin);
    if (fixed) return fixed;
    const D = err && drift(state, err.ext);
    parts.forEach((p, i) => {
      setMat(Mp[i], placed(state, p)).multiply(p.F);
      boxes[i].copy(p.geometry.boundingBox).applyMatrix4(Mp[i]).expandByScalar(margin / 2 + (D ? D.pad[i] : 0));
    });
    state.legT.forEach((ts, leg) => ts.forEach((T, j) => setMat(legMp[leg][j], T)));
    const test = (n) => {
      const [i, k, kind, joint, partner] = pairs[n];
      if (kind === 'mount-mount' || tabled(limits, joint, partner, partners) || !boxes[i].intersectsBox(boxes[k])) return null;
      const base = kind === 'self' ? 0 : margin;
      if (!err || joint >= 0) {
        const type = hit(i, k, kind, joint, Mp, legMp, base);
        return type && { type, kind, a: parts[i].name, b: parts[k].name };
      }
      const m = seen.get(n), far = m ? m.d - moved(m, Mp, i, k) : -Infinity, all = base + D.pad[i] + D.pad[k];
      if (far >= all) return null;
      let s = m?.axis && D.slab(i, k, m.axis);
      if (s && (s.gap >= all || s.gap - s.closure >= base)) return null;
      const more = D.bound(i, k, base);
      if (far >= base + more || (s && s.gap >= base + more)) return null;
      const a = D.separate(i, k), h = a && D.slab(i, k, a); // the hulls' own axis
      if (h && !(h.gap <= s?.gap)) {
        s = h;
        remember(n, i, k, Mp, Math.max(h.gap, far), a);
        if (s.gap >= base + more || s.gap - s.closure >= base) return null;
      }
      const x = measure(state, n, i, k, Mp, base + more);
      if (x.d >= base + more) return null;
      const out = (need) => ({ type: x.d > 0 ? 'clearance' : 'collision', kind, a: parts[i].name, b: parts[k].name, need });
      if (x.axis) {
        s = D.slab(i, k, x.axis);
        if (s.gap - s.closure >= base) return null;
        if (x.d - s.gap <= LOOSE) return out(base + s.closure + (x.d - s.gap));
      }
      if (x.d < base) return out(base); // short of the design's clearance already
      const need = base + (more > 0 ? D.closure(x.d, (st) => distance(st, i, k, base + more)) : 0);
      if (x.d >= need && (x.d > 0 || need > 0)) return null;
      return out(need);
    };
    if (culprit >= 0) {
      const first = test(culprit);
      if (first) return first;
    }
    for (let n = 0; n < pairs.length; n++) {
      if (n === culprit) continue;
      const found = test(n);
      if (found) { culprit = n; return found; }
    }
    return null;
  }

  // The memo (seen, culprit) is the collider's, shared by every platform on
  // it. Under the operational error its certificates are not equivalent to
  // the gap's own closure, so a pair near its need can pass after a nearby
  // walk and fail fresh (golf's balance tilt toward 211°: 11.94° fresh, 12.17°
  // right after 212°). The culprit order counts too: an early exit decides
  // which pairs wrote the memo. forget() clears both; with a fresh start
  // (space.js keeps a walk's start per platform) the next walk is its own.
  function forget() {
    seen.clear();
    culprit = -1;
  }

  return { probe, distance, forget };
}
