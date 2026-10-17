// Collision meshes (engine.js). A BVH bounds facets with boxes aligned to
// the mesh axes, so two things make it slow, and both are fixed here without
// changing the surface: the same pairs collide and clearances agree to
// float32 precision (< 1e-5 mm). What follows the tessellation: contact segment counts, and the
// closest points pa/pb where they are not unique (parallel faces).
// - The mesh is expressed in the part's own frame (partFrame). In CAD
//   coordinates a tilted part's faces cut its boxes at an angle, so a face that
//   is parallel to another part's face, just beyond the margin, cannot be
//   pruned. Example: a fork 2.0 mm under the plate was 20 ms of a 37 ms check.
// - Facets longer than SPLIT mm that are tilted in that frame are halved at their
//   longest edge until they are not. Such a sliver's box is far larger than the
//   facet and overlaps every nearby node: the rod's 99 mm slivers against the
//   toothed output pulley were 92 % of a check.
import { BufferGeometry, Float32BufferAttribute, Matrix4, Vector3 } from 'three';

export const SPLIT = 20;
const AXIAL = 0.9999; // |n·axis| above which a facet counts as normal to that axis

const facets = (g) => {
  const pos = g.attributes.position, idx = g.index, n = idx ? idx.count : pos.count, out = [];
  for (let t = 0; t < n; t += 3) {
    out.push([0, 1, 2].map((j) => new Vector3().fromBufferAttribute(pos, idx ? idx.getX(t + j) : t + j)));
  }
  return out;
};
const normal = ([a, b, c]) => new Vector3().subVectors(b, a).cross(new Vector3().subVectors(c, a));
export const hasArea = (g) => facets(g).some((f) => normal(f).lengthSq() > 0);

// Eigenvectors (columns) of a symmetric 3x3 matrix, by Jacobi rotations, to a
// tolerance relative to its trace (repeated roots leave any basis of their space).
function eigenvectors(A) {
  const a = A.map((r) => [...r]), V = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const tol = 1e-12 * (Math.abs(a[0][0]) + Math.abs(a[1][1]) + Math.abs(a[2][2]));
  const off = [[0, 1], [0, 2], [1, 2]];
  for (let sweep = 0; sweep < 50 && off.some(([p, q]) => Math.abs(a[p][q]) > tol); sweep++) {
    for (const [p, q] of off) {
      if (Math.abs(a[p][q]) <= tol) continue;
      const th = 0.5 * Math.atan2(2 * a[p][q], a[q][q] - a[p][p]), c = Math.cos(th), sn = Math.sin(th);
      for (const M of [a, V]) {
        for (let k = 0; k < 3; k++) {
          const x = M[k][p], y = M[k][q];
          M[k][p] = c * x - sn * y; M[k][q] = sn * x + c * y;
        }
      }
      for (let k = 0; k < 3; k++) {
        const x = a[p][k], y = a[q][k];
        a[p][k] = c * x - sn * y; a[q][k] = sn * x + c * y;
      }
    }
  }
  return [0, 1, 2].map((j) => new Vector3(V[0][j], V[1][j], V[2][j]));
}

// Rigid frame of a part (local -> CAD), origin at its box center. Any rigid
// frame is correct; the choice only sets the speed. Candidates: the axes of the
// area-weighted scatter of facet normals Σ A·n·nᵀ (sign-free; a box's face
// normals, a cylinder's axis) and the CAD axes; the one with the least total
// facet box volume wins. That volume is an empirical proxy, not the BVH's cost:
// against frames aligned to each part's largest planar face (f5dc709) this is
// faster on study ray poses (8.0 vs 11.0 ms) but slower on the joint-limit
// sweep (12.5 vs 9.5 s), and it does not rank those two frames correctly.
export function partFrame(g) {
  const fs = facets(g), S = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
  for (const f of fs) {
    const m = normal(f), area = m.length() / 2;
    if (!(area > 0)) continue;
    const n = m.normalize().toArray();
    for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) S[i][j] += area * n[i] * n[j];
  }
  if (S.every((r) => r.every((x) => x === 0))) throw new Error('mesh has no facet with area');
  const [x, y] = eigenvectors(S);
  const cost = (axes) => fs.reduce((sum, f) => sum + axes.reduce((v, ax) => {
    const d = f.map((p) => p.dot(ax));
    return v * (Math.max(...d) - Math.min(...d) + 0.01); // + 0.01 mm: flat facets still rank by area
  }, 1), 0);
  const axes = [[x, y, new Vector3().crossVectors(x, y)],
    [new Vector3(1, 0, 0), new Vector3(0, 1, 0), new Vector3(0, 0, 1)]]
    .reduce((p, q) => (cost(q) < cost(p) ? q : p));
  g.computeBoundingBox();
  return new Matrix4().makeBasis(...axes).setPosition(g.boundingBox.getCenter(new Vector3()));
}

const meshes = new WeakMap(); // source geometry -> {geometry, F}

// The collision mesh of a source geometry and its frame F (local -> CAD).
// Cached per source object, so a geometry must not change once collided.
export function collisionMesh(g) {
  if (meshes.has(g)) return meshes.get(g);
  const F = partFrame(g), inv = F.clone().invert(), out = [];
  const axial = (f) => {
    const m = normal(f), len = m.length();
    return len > 0 && Math.max(Math.abs(m.x), Math.abs(m.y), Math.abs(m.z)) > AXIAL * len;
  };
  for (const f of facets(g)) {
    const stack = [f.map((p) => p.applyMatrix4(inv))];
    while (stack.length) {
      const t = stack.pop(), [a, b, c] = t, e = [a.distanceTo(b), b.distanceTo(c), c.distanceTo(a)];
      const m = Math.max(...e);
      if (m <= SPLIT || axial(t)) { for (const p of t) out.push(p.x, p.y, p.z); continue; }
      const [p, q, r] = [[a, b, c], [b, c, a], [c, a, b]][e.indexOf(m)];
      const mid = new Vector3().addVectors(p, q).multiplyScalar(0.5);
      stack.push([p, mid, r], [mid, q, r]);
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute(out, 3));
  meshes.set(g, { geometry, F });
  return meshes.get(g);
}
