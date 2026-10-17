// Part-level collision detection at any platform state (browser and node).
//
// Every pair of parts that can move relative to each other is tested on its
// meshes (three-mesh-bvh): triangle–triangle intersections give contact
// segments, closest points give clearance. Bodies linked by a joint touch by
// design (pins, bearings, spacers): between two ADJACENT bodies of a leg,
// contact inside the bearing zone of their joint (a short cylinder around its
// axis) is the designed interface; contact anywhere else — and any contact
// between non-adjacent bodies — is a collision, so joint-limit interference
// is caught too. Mounts are bolted to
// the plate (one rigid body), but mounts of different legs must not overlap.
import { Box3, BufferGeometry, Float32BufferAttribute, Line3, Matrix4, Vector3 } from 'three';
import { MeshBVH } from 'three-mesh-bvh';

// mm around each joint axis: 608 bearing seat r 11.05 + margin; the U-joint
// yokes carry a bearing at each end, 48 mm either side of the joint center.
export const ZONE = { radial: 14, axial: 55 };
const MAX_SEGS = 400; // contact segments kept per pair (all are counted)

// Collision meshes. A BVH bounds facets with boxes aligned to the mesh axes,
// so two things make it slow, and both are fixed here without changing the
// surface: the same pairs collide and clearances agree to float32 precision
// (< 1e-5 mm). What follows the tessellation: contact segment counts, and the
// closest points pa/pb where they are not unique (parallel faces).
// - The mesh is expressed in the part's own frame (partFrame). In CAD
//   coordinates a tilted part's faces cut its boxes at an angle, so a face that
//   is parallel to another part's face, just beyond the margin, cannot be
//   pruned. Example: a fork 2.0 mm under the plate was 20 ms of a 37 ms check.
// - Facets longer than SPLIT mm that are tilted in that frame are halved at their
//   longest edge until they are not. Such a sliver's box is far larger than the
//   facet and overlaps every nearby node: the rod's 99 mm slivers against the
//   toothed output pulley were 92 % of a check.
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
const hasArea = (g) => facets(g).some((f) => normal(f).lengthSq() > 0);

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
function collisionMesh(g) {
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

const mat = ({ R, t }) => new Matrix4().set(
  R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);

// part id -> {leg, chain, group}. chain 0 = the leg's static drive, 1… =
// the rig's moving bodies (crank … mount); membership comes from the rig (the
// gearbox output, named under drive/, turns with the crank).
function classifier(rig) {
  const body = new Map();
  rig.legs.forEach((g, leg) => rig.bodies.forEach((b, k) => {
    for (const id of g.bodies[b]) body.set(id, { leg, chain: k + 1 });
  }));
  const last = rig.bodies.length;
  return (id, name) => {
    const m = body.get(id);
    if (m) return { ...m, group: m.chain === last ? 'platform' : `L${m.leg}B${m.chain}` };
    const drive = /^legs\/leg_(\d+)\/drive\//.exec(name);
    if (drive) return { leg: +drive[1], chain: 0, group: 'static' };
    if (name.startsWith('legs/')) throw new Error(`leg part outside the rig: ${name}`);
    return { leg: -1, chain: -1, group: name.startsWith('platform/') ? 'platform' : 'static' };
  };
}

function pairKind(a, b) {
  if (a.group === b.group) {
    return a.group === 'platform' && a.leg >= 0 && b.leg >= 0 && a.leg !== b.leg ? 'mount-mount' : null;
  }
  if (a.leg >= 0 && a.leg === b.leg) return 'self'; // incl. the leg's own drive
  if (a.group === 'static' && b.group === 'static') return null;
  const legA = a.chain >= 1, legB = b.chain >= 1;
  if (legA && legB) return 'leg-leg';
  if (!legA && !legB) return 'plate-frame';
  return (legA ? b : a).group === 'platform' ? 'leg-plate' : 'leg-frame';
}

// geometries: Map part id -> BufferGeometry in CAD coordinates (not changed
// afterwards: BVHs and collision meshes are cached on them). prepare: false =
// test the meshes as loaded, in CAD coordinates (slow; the reference).
// rest: optional Map part id -> {R, t}, a rigid move of that part's mesh
// before its placement (a design variant that moves parts without copying
// meshes: the cached BVHs stay valid).
export function makeCollider({ geometries, catalog, rig, zone = ZONE, prepare = true, rest = null }) {
  if (typeof prepare !== 'boolean') throw new Error(`prepare ${prepare}: want true or false`);
  const v = new Vector3(), c = new Vector3(), w = new Vector3();
  const classify = classifier(rig);
  // collide: false = parts enclosed by another that is tested (gearbox internals)
  const parts = catalog.parts.filter((e) => e.collide !== false).map((e) => {
    const source = geometries.get(e.id);
    if (!source) throw new Error(`no mesh for part ${e.id} (${e.name})`);
    // a mesh without area would sit outside every broad phase: never silently
    if (!hasArea(source)) throw new Error(`part ${e.id} (${e.name}): mesh has no facet with area`);
    const { geometry, F: F0 } = prepare ? collisionMesh(source) : { geometry: source, F: new Matrix4() };
    const moved = rest?.get(e.id), F = moved ? mat(moved).multiply(F0) : F0; // the cached frame is shared: never mutate it
    geometry.computeBoundingBox();
    if (!geometry.boundsTree) geometry.boundsTree = new MeshBVH(geometry);
    return { id: e.id, name: e.name, geometry, F, ...classify(e.id, e.name) }; // F: mesh -> CAD
  });
  const joints = rig.legs.map((g) => g.joints.map((j) => ({ p: new Vector3(...j.point),
    w: new Vector3(...j.dir) })));

  // A part lying wholly inside the zone of a joint fixed to its own body can
  // only touch the far side inside that zone: such pairs are skipped.
  // Joint j links chain j and j+1, so chain c carries joints c-1 and c.
  const inside = (p, j) => {
    const J = joints[p.leg]?.[j];
    if (!J) return false;
    const pos = p.geometry.attributes.position;
    for (let n = 0; n < pos.count; n++) {
      v.fromBufferAttribute(pos, n).applyMatrix4(p.F).sub(J.p);
      const along = v.dot(J.w);
      if (Math.abs(along) > zone.axial || v.addScaledVector(J.w, -along).length() > zone.radial) {
        return false;
      }
    }
    return true;
  };
  for (const p of parts) p.zoneOf = new Set([p.chain - 1, p.chain].filter((j) => inside(p, j)));

  // Contact point inside the bearing zone of joint j (linking chain j and
  // j+1)? Its axis moves with the distal body, legM[leg][j].
  function inZone(p, leg, j, legM) {
    const J = joints[leg][j], M = legM[leg][j];
    c.copy(J.p).applyMatrix4(M);
    w.copy(J.w).transformDirection(M);
    v.subVectors(p, c);
    const along = v.dot(w);
    return Math.abs(along) <= zone.axial && v.addScaledVector(w, -along).length() <= zone.radial;
  }

  // Every pair that can collide, classified once: [i, k, kind, joint|-1],
  // joint = the joint linking two adjacent bodies of one leg (designed zone).
  const pairs = [];
  for (let i = 0; i < parts.length; i++) {
    for (let k = i + 1; k < parts.length; k++) {
      const A = parts[i], B = parts[k], kind = pairKind(A, B);
      if (!kind) continue;
      const [lo, hi] = A.chain <= B.chain ? [A, B] : [B, A];
      const joint = kind === 'self' && hi.chain - lo.chain === 1 ? lo.chain : -1;
      // a part wholly inside the zone of that joint can only touch inside it
      if (joint >= 0 && (lo.zoneOf.has(joint) || hi.zoneOf.has(joint))) continue;
      pairs.push([i, k, kind, joint]);
    }
  }

  // One pair: {a,b,kind,count,segs} if colliding, {a,b,kind,d,pa,pb} if
  // closer than margin (not for self pairs), else null. World coordinates.
  const inv = new Matrix4(), rel = new Matrix4(), line = new Line3();
  const s0 = new Vector3(), e0 = new Vector3();
  function pair(i, k, kind, joint, M, legM, margin) {
    const A = parts[i], B = parts[k];
    inv.copy(M[i]).invert();
    rel.multiplyMatrices(inv, M[k]);
    let count = 0;
    const segs = [];
    A.geometry.boundsTree.bvhcast(B.geometry.boundsTree, rel, {
      intersectsTriangles(t1, t2) {
        // coplanar or point/edge contact = touching, not penetrating
        if (!t1.intersectsTriangle(t2, line, true) || line.distance() < 1e-6) return false;
        s0.copy(line.start).applyMatrix4(M[i]);
        e0.copy(line.end).applyMatrix4(M[i]);
        if (joint >= 0 && inZone(s0, A.leg, joint, legM) && inZone(e0, A.leg, joint, legM)) return false;
        count++;
        if (segs.length < MAX_SEGS) segs.push([s0.x, s0.y, s0.z, e0.x, e0.y, e0.z]);
        return false;
      },
    });
    if (count) return { a: A.name, b: B.name, kind, count, segs };
    if (kind === 'self') return null;
    const pa = {}, pb = {};
    // the threshold only prunes the search: the best hit may still exceed it
    if (!A.geometry.boundsTree.closestPointToGeometry(B.geometry, rel, pa, pb, 0, margin)
      || pa.distance >= margin) return null;
    return { a: A.name, b: B.name, kind, d: pa.distance,
      pa: pa.point.applyMatrix4(M[i]).toArray(), pb: pb.point.applyMatrix4(M[k]).toArray() }; // pb is in B's frame
  }

  // Re-place a cached result of a rigid pair by `move` (then -> now).
  function carry(res, move) {
    const at = (x, y, z) => new Vector3(x, y, z).applyMatrix4(move).toArray();
    if (res.count) return { ...res, segs: res.segs.map((g) => [...at(g[0], g[1], g[2]), ...at(g[3], g[4], g[5])]) };
    return { ...res, pa: at(...res.pa), pb: at(...res.pb) };
  }
  const rigid = new Map();

  // state: {place: Map id -> {R,t}, legT: [leg][chain-1] -> {R,t}, legQ?} (placement.js).
  // Options: margin (mm) for clearance reports; only(A, B, kind) to restrict
  // the pairs; limits (limits.js) replaces adjacent-body self pairs by a
  // check of the joint angle against its swept free range.
  // Returns {collisions:[{a,b,kind,count,segs}|{kind:'joint',…}], near:[{a,b,kind,d,pa,pb}], minClearance}.
  function check(state, { margin = 1.5, only = null, limits = null } = {}) {
    const M = parts.map((p) => {
      const T = state.place.get(p.id);
      if (!T) throw new Error(`no placement for ${p.name}`);
      return mat(T).multiply(p.F);
    });
    const legM = state.legT.map((ts) => ts.map(mat));
    const box = parts.map((p, i) => new Box3().copy(p.geometry.boundingBox)
      .applyMatrix4(M[i]).expandByScalar(margin / 2));
    const collisions = [], near = [];
    for (const [i, k, kind, joint] of pairs) {
      if ((limits && joint >= 0) || (only && !only(parts[i], parts[k], kind))
        || !box[i].intersectsBox(box[k])) continue;
      if (kind === 'mount-mount') { // fixed on the plate: evaluate once, carry along
        const key = `${i},${k},${margin}`, relNow = M[i].clone().invert().multiply(M[k]);
        const hit = rigid.get(key);
        if (!hit || hit.rel.elements.some((x, n) => Math.abs(x - relNow.elements[n]) > 1e-9)) {
          rigid.set(key, { res: pair(i, k, kind, joint, M, legM, margin), M0: M[i].clone(), rel: relNow });
        }
        const { res, M0 } = rigid.get(key);
        if (res) {
          const move = new Matrix4().multiplyMatrices(M[i], M0.clone().invert());
          (res.count ? collisions : near).push(carry(res, move));
        }
        continue;
      }
      const res = pair(i, k, kind, joint, M, legM, margin);
      if (res) (res.count ? collisions : near).push(res);
    }
    if (limits) collisions.push(...limits.violations(state.legQ));
    near.sort((x, y) => x.d - y.d);
    const minClearance = collisions.length ? 0 : near.length ? near[0].d : Infinity;
    return { collisions, near, minClearance };
  }

  return { parts, check };
}
