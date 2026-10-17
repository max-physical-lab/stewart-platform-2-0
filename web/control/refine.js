// Refine the facets of several meshes near something (the heat map,
// heat.js) under one facet budget: every facet is cut until no edge is longer
// than `res`. The largest piece of all the meshes goes first, so when the
// budget runs out every mesh is left at the same resolution, rather than the
// first ones fine and the rest coarse. A piece is dropped as soon as keep()
// says nothing near it matters.
//
// Slivers (CAD strips run 0.5 × 99 mm) are cut across their length only.
// A flat cap (one long edge, the apex just off its middle) is bisected there
// into two tapering slivers; cutting it into four would keep it a cap, 4^k
// pieces. A tapering sliver (two long edges, one short) is the hard one with
// triangles alone: halving it leaves a half-size sliver and a trapezoid, whose
// two triangles taper again — three pieces per halving, 3^k in all. Here the
// trapezoid stays one piece, a band, halved along its length (2^k) until it is
// no longer than it is wide. Compact facets are cut into four.
import { Vector3 } from 'three';

// A max-heap of pieces by their longest edge.
class Heap {
  constructor() { this.a = []; }
  get size() { return this.a.length; }
  push(x) {
    const a = this.a;
    let i = a.push(x) - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (a[p].edge >= a[i].edge) break;
      [a[p], a[i]] = [a[i], a[p]];
      i = p;
    }
  }
  pop() {
    const a = this.a, top = a[0], last = a.pop();
    if (a.length) {
      a[0] = last;
      for (let i = 0; ;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < a.length && a[l].edge > a[m].edge) m = l;
        if (r < a.length && a[r].edge > a[m].edge) m = r;
        if (m === i) break;
        [a[m], a[i]] = [a[i], a[m]];
        i = m;
      }
    }
    return top;
  }
}

const mid = (a, b) => new Vector3().addVectors(a, b).multiplyScalar(0.5);
const longest = (a, b, c) => Math.max(a.distanceTo(b), b.distanceTo(c), c.distanceTo(a));
// A piece is a triangle [a, b, c] or a band [u0, v0, v1, u1] (same winding):
// ends u0u1 and v0v1, long sides u0v0 and u1v1; its triangles (u0, v0, v1), (u0, v1, u1).
const triangles = (p) => (p.length === 3 ? [p] : [[p[0], p[1], p[2]], [p[0], p[2], p[3]]]);

const FLAT = 0.25; // height / longest edge below which a facet is a sliver, not compact
const cross = new Vector3(), e1 = new Vector3();

// The pieces a piece is cut into.
function split(p, edge) {
  if (p.length === 4) {
    const [u0, v0, v1, u1] = p;
    // as short as it is wide: its triangles take over
    if (Math.max(u0.distanceTo(v0), u1.distanceTo(v1)) <= Math.max(u0.distanceTo(u1), v0.distanceTo(v1))) return triangles(p);
    const m0 = mid(u0, v0), m1 = mid(u1, v1);
    return [[u0, m0, m1, u1], [m0, v0, v1, m1]];
  }
  const [a, b, c] = p, edges = [a.distanceTo(b), b.distanceTo(c), c.distanceTo(a)], cut = edges.map((e) => e > edge / 2);
  const turn = (k) => [[a, b, c], [b, c, a], [c, a, b]][k]; // the k-th edge (ab, bc, ca) first
  const n = cut.filter(Boolean).length;
  if (n === 2) { // tapering (two long edges, apex x): a half-size copy at the apex and a band
    const [x, y, z] = turn((cut.indexOf(false) + 2) % 3), m1 = mid(x, y), m2 = mid(z, x);
    return [[x, m1, m2], [m1, y, z, m2]];
  }
  const height = cross.subVectors(b, a).cross(e1.subVectors(c, a)).length() / edge;
  if (n === 3 && height > FLAT * edge) { // compact: into four
    const ab = mid(a, b), bc = mid(b, c), ca = mid(c, a);
    return [[a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]];
  }
  // a flat cap: bisect the longest edge (n === 1 only if degenerate)
  const [x, y, z] = turn(edges.indexOf(edge)), m = mid(x, y);
  return [[x, m, z], [m, y, z]];
}

// jobs: [{facets: iterable of [a, b, c] (Vector3), keep(a, b, c, edge) -> bool}].
// A generator (it yields every `step` pieces, so the work can be spread over
// frames); returns per job its final facets, [[a, b, c], …]. At most `budget`
// facets in all, unless the meshes' own kept facets are more.
export function* refine(jobs, { res, budget, step = 64 }) {
  const heap = new Heap(), out = jobs.map(() => []);
  let n = 0, final = 0, pending = 0; // pending: facets in the heap
  const offer = (job, p) => {
    const tris = triangles(p), edges = tris.map((t) => longest(...t));
    if (!tris.some((t, k) => jobs[job].keep(...t, edges[k]))) return;
    heap.push({ job, p, edge: Math.max(...edges) });
    pending += tris.length;
  };
  for (let j = 0; j < jobs.length; j++) {
    for (const f of jobs[j].facets) {
      offer(j, f);
      if (++n % step === 0) yield;
    }
  }
  while (heap.size) {
    if (++n % step === 0) yield;
    const { job, p, edge } = heap.pop();
    pending -= p.length - 2;
    // a cut makes at most four facets: past the budget, what is left stays as it is
    if (edge <= res || final + pending + 4 > budget) {
      for (const t of triangles(p)) out[job].push(t);
      final += p.length - 2;
      continue;
    }
    for (const q of split(p, edge)) offer(job, q);
  }
  return out;
}
