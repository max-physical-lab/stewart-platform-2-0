// Part-level collision detection at any platform state (browser and node).
//
// Every pair of parts that can move relative to each other is tested on its
// meshes (three-mesh-bvh): triangle–triangle intersections give contact
// segments, closest points give clearance. Bodies linked by a joint touch by
// design (pins, bearings, spacers): between two ADJACENT bodies of a leg,
// contact inside the bearing zone of their joint (a short cylinder around its
// axis) is the designed interface; contact anywhere else — and any contact
// between non-adjacent bodies — is a collision, so joint-limit interference
// is caught too. Mounts are bolted to the plate (one rigid body), but mounts
// of different legs must not overlap: those pairs never change, so they are
// evaluated once.
//
// Two queries on the same pairs (pairs.js: which pairs, what decides them):
//   check(state)  the full report — every contact (segments, centroid) and
//                 every clearance under the margin: inspection, heat maps
//   probe(state)  the first violation or null — the motion space
//                 (web/motion/space.js): boolean tests that stop at the first
//                 hit, the last culprit first
// With joint tables (limits.js) the pairs one joint alone moves — adjacent
// bodies, and the partners if the tables have them — are decided by that
// joint's angle instead of the meshes.
import { Box3, Line3, Matrix4, Vector3 } from 'three';
import { MeshBVH } from 'three-mesh-bvh';
import { collisionMesh, hasArea } from './mesh.js';
import { classifier, decider, pairKind } from './pairs.js';
import { CLEAR } from '../motion/kinematic.js';

// mm around each joint axis: 608 bearing seat r 11.05 + margin; the U-joint
// yokes carry a bearing at each end, 48 mm either side of the joint center.
export const ZONE = { radial: 14, axial: 55 };
const MAX_SEGS = 400; // contact segments kept per pair (all are counted, and centered)

const setMat = (M, { R, t }) => M.set(
  R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);
const mat = (T) => setMat(new Matrix4(), T);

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

  // Every pair that can collide, classified once: [i, k, kind, joint|-1,
  // partner], joint = the joint linking two adjacent bodies of one leg
  // (designed zone); partner = a non-adjacent pair one joint alone moves.
  const pairs = [];
  for (let i = 0; i < parts.length; i++) {
    for (let k = i + 1; k < parts.length; k++) {
      const A = parts[i], B = parts[k], kind = pairKind(A, B);
      if (!kind) continue;
      const by = decider(A, B, rig), joint = by?.adjacent ? by.joint : -1;
      const [lo, hi] = A.chain <= B.chain ? [A, B] : [B, A];
      // a part wholly inside the zone of that joint can only touch inside it
      if (joint >= 0 && (lo.zoneOf.has(joint) || hi.zoneOf.has(joint))) continue;
      pairs.push([i, k, kind, joint, Boolean(by && !by.adjacent)]);
    }
  }
  // Decided by the joint tables instead of the meshes? Partner ranges hold
  // for the clearance they were swept with only (at another margin the
  // meshes decide those pairs).
  const withPartners = (limits, margin) => Boolean(limits?.partners && limits.margin === margin);
  const tabled = (limits, joint, partner, partners) => Boolean(limits && (joint >= 0 || (partner && partners)));

  // One pair: {a,b,kind,count,segs,center} if colliding (with leg and
  // bearing, the chain index of their joint, for two adjacent bodies),
  // {a,b,kind,d,pa,pb} if closer than margin (not for self pairs), else null.
  // World coordinates.
  const inv = new Matrix4(), rel = new Matrix4(), line = new Line3();
  const s0 = new Vector3(), e0 = new Vector3();
  function pair(i, k, kind, joint, M, legM, margin) {
    const A = parts[i], B = parts[k];
    inv.copy(M[i]).invert();
    rel.multiplyMatrices(inv, M[k]);
    let count = 0;
    const segs = [], center = [0, 0, 0]; // center: of every segment, kept or not
    A.geometry.boundsTree.bvhcast(B.geometry.boundsTree, rel, {
      intersectsTriangles(t1, t2) {
        // coplanar or point/edge contact = touching, not penetrating
        if (!t1.intersectsTriangle(t2, line, true) || line.distance() < 1e-6) return false;
        s0.copy(line.start).applyMatrix4(M[i]);
        e0.copy(line.end).applyMatrix4(M[i]);
        if (joint >= 0 && inZone(s0, A.leg, joint, legM) && inZone(e0, A.leg, joint, legM)) return false;
        count++;
        center[0] += s0.x + e0.x; center[1] += s0.y + e0.y; center[2] += s0.z + e0.z;
        if (segs.length < MAX_SEGS) segs.push([s0.x, s0.y, s0.z, e0.x, e0.y, e0.z]);
        return false;
      },
    });
    if (count) {
      return { a: A.name, b: B.name, kind, count, segs, center: center.map((x) => x / (2 * count)),
        ...(joint >= 0 && { leg: A.leg, bearing: joint }) };
    }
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
    if (res.count) return { ...res, segs: res.segs.map((g) => [...at(g[0], g[1], g[2]), ...at(g[3], g[4], g[5])]), center: at(...res.center) };
    return { ...res, pa: at(...res.pa), pb: at(...res.pb) };
  }
  const rigid = new Map();

  const placed = (state, p) => {
    const T = state.place.get(p.id);
    if (!T) throw new Error(`no placement for ${p.name}`);
    return T;
  };

  // state: {place: Map id -> {R,t}, legT: [leg][chain-1] -> {R,t}, legQ?} (placement.js).
  // Options: margin (mm) for clearance reports; only(A, B, kind) to restrict
  // the pairs; limits (limits.js) replaces the pairs one joint alone moves by
  // a check of that joint's angle against its swept free range.
  // Returns {collisions:[{a,b,kind,count,segs,center[,leg,bearing]}|{kind:'joint',…}], near:[{a,b,kind,d,pa,pb}]
  // (closest first), minClearance}.
  function check(state, { margin = CLEAR, only = null, limits = null } = {}) {
    const partners = withPartners(limits, margin);
    const M = parts.map((p) => mat(placed(state, p)).multiply(p.F));
    const legM = state.legT.map((ts) => ts.map(mat));
    const box = parts.map((p, i) => new Box3().copy(p.geometry.boundingBox)
      .applyMatrix4(M[i]).expandByScalar(margin / 2));
    const collisions = [], near = [];
    for (const [i, k, kind, joint, partner] of pairs) {
      if (tabled(limits, joint, partner, partners) || (only && !only(parts[i], parts[k], kind))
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
    if (limits) collisions.push(...limits.violations(state.legQ, { partners }));
    near.sort((x, y) => x.d - y.d);
    const minClearance = collisions.length ? 0 : near.length ? near[0].d : Infinity;
    return { collisions, near, minClearance };
  }

  // Boolean narrow phase of one pair, by the rules of pair(): 'collision',
  // 'clearance' (closer than margin; not for self pairs) or null.
  const cpA = {}, cpB = {};
  function hit(i, k, kind, joint, M, legM, margin) {
    const A = parts[i], B = parts[k];
    inv.copy(M[i]).invert();
    rel.multiplyMatrices(inv, M[k]);
    if (kind !== 'self') { // a contact is distance 0: one query, stopped at the first point under the margin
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
  // found under the margin (a pair may penetrate elsewhere).
  const Mp = parts.map(() => new Matrix4()), boxes = parts.map(() => new Box3());
  const legMp = rig.legs.map(() => rig.bodies.map(() => new Matrix4()));
  let culprit = -1; // the pair that hit last: tried first (a bisection keeps hitting it)
  function probe(state, { margin = CLEAR, limits = null } = {}) {
    // closestPointToGeometry finds nothing at a 0 threshold: a contact is a distance under the margin
    if (!(margin > 0)) throw new Error(`probe margin ${margin}: want > 0`);
    const partners = withPartners(limits, margin);
    if (limits) {
      const [j] = limits.violations(state.legQ, { partners });
      if (j) return j;
    }
    const fixed = boltedHit(margin);
    if (fixed) return fixed;
    parts.forEach((p, i) => {
      setMat(Mp[i], placed(state, p)).multiply(p.F);
      boxes[i].copy(p.geometry.boundingBox).applyMatrix4(Mp[i]).expandByScalar(margin / 2);
    });
    state.legT.forEach((ts, leg) => ts.forEach((T, j) => setMat(legMp[leg][j], T)));
    const test = (n) => {
      const [i, k, kind, joint, partner] = pairs[n];
      if (kind === 'mount-mount' || tabled(limits, joint, partner, partners) || !boxes[i].intersectsBox(boxes[k])) return null;
      const type = hit(i, k, kind, joint, Mp, legMp, margin);
      return type && { type, kind, a: parts[i].name, b: parts[k].name };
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

  return { parts, pairs, check, probe };
}
