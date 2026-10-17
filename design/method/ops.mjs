// Variant operators: a design (operator parameters) -> its whole scene
// {geometries, catalog, rig, rest, plateRadius}. Applied in a fixed order,
// each edits the rig's joint frames and the parts' meshes consistently
// (design/method/legops.mjs); rest = part id -> rigid move of its mesh.
//   scale     k: crank, rod, base radius and plate radius × k (the joint
//             hardware — drives, U-joints, mounts — stays the same size)
//   crank     crank length (pivot -> lower U-joint), stretch       re-sweeps (built: Rc, R1)
//   rod       rod length (lower -> upper joint center), stretch    re-sweeps (built: R1, Rr)
//   e         total crank extension along A                        limits valid
//   gamma,rho base layout: crank-pivot pair half-angle (deg) and   limits valid
//             radius (mm), each leg rigidly about z; frame follows (rigid)
//   r, beta   plate layout (variant.mjs variant) and the smallest  limits valid
//             plate disk covering the mounts                       (plate only)
// "re-sweeps": the joints whose two bodies change their relative geometry
// (legops.mjs stretch: shape scene `resweep`) get their swept range again
// (design/method/worker.mjs, on the variant's own meshes); the rest of
// joint_limits.json carries over. A variant the operators cannot build
// (a stretch shorter than its span, e below the built) is infeasible. Base-layout variants must keep the
// static drives of different legs apart (built: the paired driver housings
// touch; at the built ρ, γ 18.75–21.00° keeps them clear).
import { CylinderGeometry, Line3, Matrix4 } from 'three';
import { MeshBVH } from 'three-mesh-bvh';
import { currentDesign, variant } from '../variant.mjs';
import { base, baseLayout, extension, ID, stretch } from './legops.mjs';

export const PARAMS = ['r', 'beta', 'e', 'gamma', 'rho', 'crank', 'rod', 'scale'];

// A parameter's value in a design key: 6 decimals (the lattice resolution),
// −0 as 0. spec.mjs designKey and evaluator.mjs keyDesign share it; here, so
// the cache fingerprint covers it.
export const keyValue = (v) => { const x = v.toFixed(6); return x === '-0.000000' ? '0.000000' : x; };

const len = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

// The built twin's value of every parameter.
export function builtParams(rig) {
  const { r, beta, e } = currentDesign(rig), b = baseLayout(rig), g = rig.legs[0];
  return { r, beta, e, gamma: b.gamma, rho: b.rho, crank: len(g.lower, g.pivot), rod: len(g.upper, g.lower), scale: 1 };
}

// Leg-shape key: the stretches a design applies, exact (null: the built legs);
// the evaluator's designs are their key's (keyDesign), so it follows the key.
export function shapeOf(design, built) {
  const k = design.scale ?? 1, d = { crank: k * (design.crank ?? built.crank) - built.crank, rod: k * (design.rod ?? built.rod) - built.rod };
  const which = Object.keys(d).filter((b) => Math.abs(d[b]) > 1e-6);
  for (const b of Object.keys(d)) if (!which.includes(b)) d[b] = 0; // a lattice value is the built one up to float noise
  return which.length ? { key: which.map((b) => `${b}${d[b]}`).join('/'), delta: d } : null;
}

const mat = (M) => new Matrix4().set(...M.R[0], M.t[0], ...M.R[1], M.t[1], ...M.R[2], M.t[2], 0, 0, 0, 1);
const flat = (Q) => new Matrix4().set(Q.R[0], Q.R[1], Q.R[2], Q.t[0], Q.R[3], Q.R[4], Q.R[5], Q.t[1], Q.R[6], Q.R[7], Q.R[8], Q.t[2], 0, 0, 0, 1);
const PLATE = 'platform/moving_plate', RIM = 3; // as variant.mjs plateFor

// variant.mjs plateFor with rest transforms (same arithmetic without them):
// the smallest disk covering the mounts plus the rim.
function plateDisk(s, rig) {
  const plate = s.catalog.parts.find((p) => p.name === PLATE), [lo, hi] = plate.bbox;
  let reach = 0;
  for (const g of rig.legs) {
    for (const id of g.bodies.mount) {
      const e = mat(g.mount).multiply(flat(s.rest.get(id) ?? ID)).elements, pos = s.geometries.get(id).attributes.position;
      for (let n = 0; n < pos.count; n++) {
        const x = pos.getX(n), y = pos.getY(n), z = pos.getZ(n);
        reach = Math.max(reach, Math.hypot(e[0] * x + e[4] * y + e[8] * z + e[12], e[1] * x + e[5] * y + e[9] * z + e[13]));
      }
    }
  }
  const R = reach + RIM;
  return { id: plate.id, radius: R, geo: new CylinderGeometry(R, R, hi[2] - lo[2], 128).rotateX(Math.PI / 2).translate(0, 0, (lo[2] + hi[2]) / 2) };
}

// Do the static drive parts (motor, gearbox housing) of different legs
// intersect (base layouts)? The collider never tests static pairs; the turning
// gearbox output is a leg body and is tested at home like any other. Contact
// as the collider counts it (web/collide/engine.js): facets that cut each
// other along a segment. Point contact does not count, nor does the built
// pairs' driver housing tangency (0.00 mm); coplanar faces can (an edge of one
// lying in the other cuts a segment).
const bvh = new WeakMap(), line = new Line3();
const crosses = (A, B, rel) => {
  let hit = false;
  A.bvhcast(B, rel, { intersectsTriangles(t1, t2) {
    hit = t1.intersectsTriangle(t2, line, true) && line.distance() >= 1e-6;
    return hit;
  } });
  return hit;
};
function drivesOverlap(s, rig) {
  const moving = new Set(rig.legs.flatMap((g) => rig.bodies.flatMap((b) => g.bodies[b])));
  const parts = s.catalog.parts.filter((p) => !moving.has(p.id) && p.collide !== false).map((p) => {
    const leg = /^legs\/leg_(\d+)\/drive\//.exec(p.name);
    if (!leg) return null;
    const geo = s.geometries.get(p.id), M = flat(s.rest.get(p.id) ?? ID);
    if (!geo.boundingBox) geo.computeBoundingBox();
    if (!bvh.has(geo)) bvh.set(geo, new MeshBVH(geo));
    return { leg: +leg[1], geo, M, box: geo.boundingBox.clone().applyMatrix4(M) };
  }).filter(Boolean);
  for (let i = 0; i < parts.length; i++) {
    for (let j = i + 1; j < parts.length; j++) {
      const A = parts[i], B = parts[j];
      if (A.leg === B.leg || !A.box.intersectsBox(B.box)) continue;
      if (crosses(bvh.get(A.geo), bvh.get(B.geo), A.M.clone().invert().multiply(B.M))) return true;
    }
  }
  return false;
}

// -> {shape(design) -> leg-shape scene (before base and plate layout),
//     build(design) -> design scene | {infeasible}}. Shapes are cached.
export function makeOps(scene) {
  const built = builtParams(scene.rig), ref = baseLayout(scene.rig), shapes = new Map();
  const s0 = { ...scene, rest: new Map() };
  function shape(design) {
    const sh = shapeOf(design, built), key = `${sh?.key ?? 'built'}|e${design.e ?? built.e}`;
    if (!shapes.has(key)) {
      try {
        let s = s0;
        if (sh) s = stretch(stretch(s, 'crank', sh.delta.crank), 'rod', sh.delta.rod);
        shapes.set(key, extension(s, design.e ?? built.e));
      } catch (e) {
        if (!e.infeasible) throw e;
        shapes.set(key, { infeasible: e.message });
      }
    }
    return shapes.get(key);
  }
  function build(design) {
    const p = { ...built, ...design }, k = p.scale, legs = shape(p);
    if (legs.infeasible) return legs;
    const s = base(legs, p.gamma, k * p.rho, ref);
    if (s !== legs && drivesOverlap(s, s.rig)) return { infeasible: 'drives of two legs intersect' };
    let rig;
    try { rig = variant(s.rig, { r: k * p.r, beta: p.beta }); } catch (e) {
      // the legs are symmetric: a disagreement is float noise of a near-singular closure
      if (/legs disagree on home/.test(e.message)) return { infeasible: 'near-singular closure at home' };
      throw e;
    }
    if (!rig) return { infeasible: 'leg cannot close at home' };
    const plate = plateDisk(s, rig);
    return { geometries: new Map(s.geometries).set(plate.id, plate.geo), catalog: s.catalog, rest: s.rest,
      rig: { ...rig, platform: { ...rig.platform, radius: plate.radius } }, plateRadius: plate.radius };
  }
  return { built, shape, build };
}

// Geometries with every rest transform applied (mass properties, viewers).
export function materialize(s) {
  const geometries = new Map(s.geometries);
  for (const [id, Q] of s.rest) geometries.set(id, s.geometries.get(id).clone().applyMatrix4(flat(Q)));
  return geometries;
}
