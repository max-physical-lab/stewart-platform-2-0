// The operational error on the meshes (motion/error.js has the pose side:
// the ball, its twelve extremes, the joint slack): how close two parts can
// come over the error ball around a pose, cheapest certificate first.
//   pad[i]: part i's whole bounding sphere carried in the world (the broad
//     phase: a pair farther apart than base + pad[i] + pad[k] is clear);
//   bound(i, k, base): how far the pair can close in — the pieces of one
//     part (its BVH's boxes) near the other, carried by their placement
//     relative to it: a bound on any motion, sliding included, but blind to
//     direction (two clamps that move together get the whole lever of their
//     relative turn: 1.2–1.5 mm against a gap that closes 0.1–0.2);
//   slab(i, k, axis): the pair's gap along a direction fixed in part i — the
//     support of k's convex hull less i's, a lower bound on their distance at
//     any placement — here and at the extremes, and its first-order closure.
//     Along the axis of the closest points it is the distance itself wherever
//     each part's near side is its hull's (blocks facing each other), so its
//     closure is the gap's: microseconds where the meshes' distance takes
//     10–20 ms per query on two near-parallel 4k-triangle clamps;
//   closure(d0, dist): the gap's own closure from the meshes' distance at
//     the twelve extremes — the last resort, where the slab is loose.
// collide/probe.js applies them; parts are the collider's.
import { Vector3 } from 'three';
import { ConvexHull } from 'three/addons/math/ConvexHull.js';
import { add, apply, compose, dot, mul3, mv3, norm, sub, tr3 } from '../kin/math.js';
import { poseState } from '../kin/placement.js';
import { both, hull } from '../motion/error.js';

const inverse = ({ R, t }) => { const Rt = tr3(R); return { R: Rt, t: mv3(Rt, t).map((x) => -x) }; };

// Rotation vector (axis × angle, rad) of R.
function turn(R) {
  const v = [R[7] - R[5], R[2] - R[6], R[3] - R[1]], s = norm(v) / 2;
  const a = Math.atan2(s, (R[0] + R[4] + R[8] - 1) / 2);
  return s > 1e-12 ? v.map((x) => (x * a) / (2 * s)) : v.map((x) => x / 2);
}

// Largest singular value of the 3×3 matrix with columns c: √ of the largest
// eigenvalue of the Gram matrix (trigonometric solution of its cubic).
export function sigma(c) {
  const g = (i, j) => c[i][0] * c[j][0] + c[i][1] * c[j][1] + c[i][2] * c[j][2];
  const a = g(0, 0), b = g(1, 1), d = g(2, 2), x = g(0, 1), y = g(1, 2), z = g(0, 2);
  const p1 = x * x + y * y + z * z, q = (a + b + d) / 3;
  if (p1 < 1e-30) return Math.sqrt(Math.max(a, b, d));
  const p = Math.sqrt(((a - q) ** 2 + (b - q) ** 2 + (d - q) ** 2 + 2 * p1) / 6);
  const B = [(a - q) / p, x / p, z / p, x / p, (b - q) / p, y / p, z / p, y / p, (d - q) / p];
  const det = B[0] * (B[4] * B[8] - B[5] * B[7]) - B[1] * (B[3] * B[8] - B[5] * B[6]) + B[2] * (B[3] * B[7] - B[4] * B[6]);
  const phi = Math.acos(Math.max(-1, Math.min(1, det / 2))) / 3;
  return Math.sqrt(Math.max(0, q + 2 * p * Math.cos(phi)));
}

// A box [min xyz, max xyz] in mesh coordinates -> its bounding sphere in CAD (F: mesh -> CAD, rigid).
function sphere(b, m) {
  const c = [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2];
  return { c: [0, 1, 2].map((i) => m[i] * c[0] + m[4 + i] * c[1] + m[8 + i] * c[2] + m[12 + i]),
    r: Math.hypot(b[3] - b[0], b[4] - b[1], b[5] - b[2]) / 2 };
}

// A part's mesh covered by the boxes of its BVH nodes DEPTH levels down (or
// shallower leaves): ≤ 2^DEPTH small spheres, CAD coordinates.
const DEPTH = 4;
function pieces(p) {
  const out = [], bvh = p.geometry.boundsTree;
  for (let root = 0; root < bvh._roots.length; root++) {
    bvh.traverse((depth, leaf, box) => {
      if (leaf || depth === DEPTH) out.push(sphere(box, p.F.elements));
      return depth === DEPTH;
    }, root);
  }
  return out;
}

// A part's vertices in CAD coordinates -> its convex hull's, flat [x, y, z, …]
// (all of them where the hull does not reproduce their support).
function hullPoints(p) {
  const a = p.geometry.attributes.position, m = p.F.elements, all = [];
  for (let j = 0; j < a.count; j++) {
    const x = a.getX(j), y = a.getY(j), z = a.getZ(j);
    all.push(new Vector3(m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13],
      m[2] * x + m[6] * y + m[10] * z + m[14]));
  }
  const flat = (pts) => Float64Array.from(pts.flatMap((v) => [v.x, v.y, v.z]));
  const full = flat(all);
  try {
    const on = new Set();
    for (const f of new ConvexHull().setFromPoints(all).faces) {
      let e = f.edge;
      do { on.add(e.head().point); e = e.next; } while (e !== f.edge);
    }
    const h = flat([...on]);
    const ok = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [-1, 0, 0], [0, -1, 0], [0, 0, -1], [0.6, -0.48, 0.64]]
      .every((n) => Math.abs(support(h, n) - support(full, n)) < 1e-6);
    return ok ? h : full;
  } catch {
    return full; // degenerate (flat) parts
  }
}
function support(h, n) {
  let m = -Infinity;
  for (let j = 0; j < h.length; j += 3) {
    const v = n[0] * h[j] + n[1] * h[j + 1] + n[2] * h[j + 2];
    if (v > m) m = v;
  }
  return m;
}
function farthest(h, n) { // the hull point of largest n·x
  let m = -Infinity, at = 0;
  for (let j = 0; j < h.length; j += 3) {
    const v = n[0] * h[j] + n[1] * h[j + 1] + n[2] * h[j + 2];
    if (v > m) { m = v; at = j; }
  }
  return [h[at], h[at + 1], h[at + 2]];
}

// parts: the collider's ({id, geometry (with its boundsTree), F}). ->
// drift(st, ext) -> {pad, bound, slab, closure}: st the pose's placement.js
// state, ext error.js slack's twelve extremes (IK reports).
export function makeDrift(rig, parts) {
  const whole = parts.map((p) => { const { min, max } = p.geometry.boundingBox;
    return sphere([min.x, min.y, min.z, max.x, max.y, max.z], p.F.elements); });
  const subs = parts.map(pieces), hulls = new Map();
  const hullOf = (i) => { if (!hulls.has(i)) hulls.set(i, hullPoints(parts[i])); return hulls.get(i); };
  const pad = new Float64Array(parts.length), rels = new Map();
  let at = null; // per extreme (index 0: the pose itself): placement.js states
  const T = (s, i) => {
    const t = s.place.get(parts[i].id);
    if (!t) throw new Error(`drift: no placement for ${parts[i].name}`);
    return t;
  };
  // k's placement in i's frame, per state of `at`
  const relOf = (i, k) => {
    const key = i * parts.length + k;
    if (!rels.has(key)) rels.set(key, at.map((s) => compose(inverse(T(s, i)), T(s, k))));
    return rels.get(key);
  };

  // Carried from placement A0 to the extremes' (As, + then −), a sphere's
  // points move by its center's v and its turn w × (offset ≤ r), linear in
  // the pose error: over one half of the hull at most σ(V) + r·σ(W) (σ: the
  // largest singular value of the three per-axis columns, each the larger
  // of the + and − sides). spin: σ(W) of both halves.
  const side = (f) => [0, 1, 2, 3, 4, 5].map((k) => (norm(f[k]) >= norm(f[k + 6]) ? f[k] : f[k + 6].map((x) => -x)));
  const spin = (A0, As) => {
    const w = side(As.map((A) => turn(mul3(A.R, tr3(A0.R)))));
    return [sigma(w.slice(0, 3)), sigma(w.slice(3))];
  };
  function carry(A0, As, s, sw) {
    const c0 = apply(A0, s.c), v = side(As.map((A) => sub(apply(A, s.c), c0)));
    return Math.max(sigma(v.slice(0, 3)) + s.r * sw[0], sigma(v.slice(3)) + s.r * sw[1]);
  }

  function drift(st, ext) {
    at = [st, ...ext.map((r) => poseState(rig, r))];
    rels.clear();
    parts.forEach((_, i) => {
      const A0 = T(st, i), As = at.slice(1).map((s) => T(s, i));
      pad[i] = carry(A0, As, whole[i], spin(A0, As));
    });
    return { pad, bound, slab, separate, closure };
  }

  // Part k held in i's frame (rel: k's placement in i's, per state): how
  // far k's pieces near i close in. A piece t moving δ_t can matter only
  // if its sphere comes within base + δ_t of one of i's; the pair is clear
  // over the ball if the meshes clear base + the largest such δ_t.
  function within(i, k, rel, base) {
    const sw = spin(rel[0], rel.slice(1));
    let most = 0;
    for (const t of subs[k]) {
      const d = carry(rel[0], rel.slice(1), t, sw);
      if (d <= most) continue;
      const x = apply(rel[0], t.c);
      if (subs[i].some((s) => norm(sub(x, s.c)) - s.r - t.r < base + d)) most = d;
    }
    return most;
  }

  // How far parts i and k can close in over the ball (mm), given the
  // distance they need here (base): k held in i's frame, i in k's, or both
  // carried in the world's whole, whichever is least.
  function bound(i, k, base = 0) {
    const rel = relOf(i, k);
    return Math.min(pad[i] + pad[k], within(i, k, rel, base), within(k, i, rel.map(inverse), base));
  }

  // Parts i and k's gap along `axis` (a unit vector fixed in i's CAD frame,
  // from i toward k) -> {gap, closure}: here, and its first-order closure
  // over the ball; gap ≤ their distance (at every placement: a fixed axis).
  function slab(i, k, axis) {
    const hi = support(hullOf(i), axis), hk = hullOf(k);
    const g = relOf(i, k).map(({ R, t }) => {
      const m = mv3(tr3(R), axis); // the axis in k's frame
      return axis[0] * t[0] + axis[1] * t[1] + axis[2] * t[2] - support(hk, [-m[0], -m[1], -m[2]]) - hi;
    });
    return { gap: g[0], closure: hull(both(g.slice(1).map((x) => Math.max(0, g[0] - x)))) };
  }

  // An axis for slab(i, k) without the meshes: the direction from i's
  // convex hull to k's here, by Gilbert's algorithm (the point of their
  // Minkowski difference nearest the origin, from support points only;
  // GILBERT steps at most) — null where the hulls overlap. Any axis gives a
  // lower bound; the hulls' closest direction gives their distance.
  const GILBERT = 40;
  function separate(i, k) {
    const hi = hullOf(i), hk = hullOf(k), { R, t } = relOf(i, k)[0], Rt = tr3(R);
    const minus = (d) => { // the difference's support point toward −d: k's lowest along d less i's highest
      const b = farthest(hk, mv3(Rt, d).map((x) => -x));
      return sub(add(mv3(R, b), t), farthest(hi, d));
    };
    let v = sub(add(mv3(R, [hk[0], hk[1], hk[2]]), t), [hi[0], hi[1], hi[2]]);
    for (let n = 0; n < GILBERT; n++) {
      const w = minus(v), vv = dot(v, v);
      if (vv - dot(v, w) <= 1e-9 * vv) break; // nothing nearer along v: v is the nearest point
      const d = sub(w, v); // v moves to the point of segment v–w nearest the origin
      v = add(v, d.map((x) => x * Math.max(0, Math.min(1, -dot(v, d) / dot(d, d)))));
      if (dot(v, v) < 1e-18) return null;
    }
    const n = norm(v);
    return n < 1e-9 ? null : v.map((x) => x / n); // touching hulls: no axis
  }

  // The gap's own first-order closure (mm): d0 the pair's distance here,
  // dist(state) its distance at another placement state (Infinity past the
  // query's reach, which must be ≥ d0).
  function closure(d0, dist) {
    return hull(both(at.slice(1).map((s) => Math.max(0, d0 - dist(s)))));
  }
  return drift;
}
