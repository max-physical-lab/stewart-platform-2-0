// Distance from points of a part to the parts it meets (the heat map,
// heat.js). One MeshBVH per partner on a copy of its render mesh (CAD
// coordinates). The sign (< 0 inside the partner) comes from the
// angle-weighted pseudo-normal at the closest point (Bærentzen & Aanæs 2005):
// next to a sharp edge or corner the closest point lies on several faces, and
// the normal of any one of them can point the wrong way. A partner may carry a
// bearing zone (the joint two bodies share: contact by design); a point inside
// it has no signed distance to that partner.
import { MeshBVH } from 'three-mesh-bvh';

const TOUCH = 1e-3; // mm: faces this close to the closest point meet there

export function makeField(THREE, parts) {
  const trees = new Map(); // part id -> MeshBVH
  function tree(id) {
    if (!trees.has(id)) {
      const src = parts.byId.get(id).geometry, g = new THREE.BufferGeometry();
      g.setAttribute('position', src.attributes.position);
      if (src.index) g.setIndex(src.index.clone()); // the BVH reorders its own copy
      trees.set(id, new MeshBVH(g));
    }
    return trees.get(id);
  }

  const tri = new THREE.Triangle(), n = new THREE.Vector3(), bary = new THREE.Vector3();
  const cp = new THREE.Vector3(), e1 = new THREE.Vector3(), e2 = new THREE.Vector3();
  // Outward normal at x, a point on the mesh found on face f (the BVH's index).
  function normalAt(bvh, x, f, out) {
    const pos = bvh.geometry.attributes.position, idx = bvh.geometry.index;
    tri.setFromAttributeAndIndices(pos, idx.getX(3 * f), idx.getX(3 * f + 1), idx.getX(3 * f + 2));
    // inside the face, away from its edges: that face's normal
    const area2 = 2 * tri.getArea();
    tri.getBarycoord(x, bary);
    const toEdge = Math.min(bary.x * area2 / tri.b.distanceTo(tri.c),
      bary.y * area2 / tri.c.distanceTo(tri.a), bary.z * area2 / tri.a.distanceTo(tri.b));
    if (toEdge > TOUCH) return tri.getNormal(out);
    // on an edge or a corner: the faces meeting there, a corner by its angle
    out.set(0, 0, 0);
    bvh.shapecast({
      intersectsBounds: (box) => box.distanceToPoint(x) <= TOUCH,
      intersectsTriangle: (t) => {
        if (t.closestPointToPoint(x, cp).distanceTo(x) > TOUCH) return false;
        let w = Math.PI; // an edge: both faces alike
        for (const [v, p, q] of [[t.a, t.b, t.c], [t.b, t.c, t.a], [t.c, t.a, t.b]]) {
          if (v.distanceTo(x) <= TOUCH) { w = e1.subVectors(p, v).angleTo(e2.subVectors(q, v)); break; }
        }
        out.addScaledVector(t.getNormal(n), w); // a degenerate face adds nothing
        return false;
      },
    });
    return out;
  }

  // partners: [{bvh, rel (A's frame -> the partner's), toWorld (A's frame ->
  // world), zone: world point -> bool, or null}], at most 31 (a part meets 8
  // at most). Bit k of the mask: p lies in partner k's zone.
  const pw = new THREE.Vector3();
  function zones(p, partners) {
    if (partners.length > 31) throw new Error(`${partners.length} partners: the zone mask holds 31`);
    let mask = 0;
    for (let k = 0; k < partners.length; k++) {
      if (partners[k].zone?.(pw.copy(p).applyMatrix4(partners[k].toWorld))) mask |= 1 << k;
    }
    return mask;
  }

  // At p (A's frame): raw[k], the distance to partner k (Infinity, or anything
  // past `reach`, when farther); when `signed`, zone, the mask above, and d, the
  // signed distance to the nearest partner whose zone does not hold p.
  const pb = new THREE.Vector3(), hit = {}, normal = new THREE.Vector3();
  function sample(p, partners, reach, signed = true) {
    const zone = signed ? zones(p, partners) : 0, raw = new Array(partners.length);
    let d = Infinity;
    for (let k = 0; k < partners.length; k++) {
      const q = partners[k];
      pb.copy(p).applyMatrix4(q.rel);
      raw[k] = q.bvh.closestPointToPoint(pb, hit, 0, reach) ? hit.distance : Infinity;
      if (!signed || zone & (1 << k) || raw[k] === Infinity) continue;
      const s = normalAt(q.bvh, hit.point, hit.faceIndex, normal).dot(pb.sub(hit.point)) < 0 ? -raw[k] : raw[k];
      if (s < d) d = s;
    }
    return { raw, zone, d };
  }

  // One part's partners, probed: at(p), the sample at a vertex (cached:
  // neighbouring facets share their vertices); keep(a, b, c, edge), whether a
  // point of that facet can come within `fade` of a partner outside its zone.
  // raw[k] changes by at most `edge` across the facet (it is 1-Lipschitz and
  // every point of a facet lies within its longest edge of each corner); a
  // facet wholly inside a zone (it is convex: all three corners in it) gets
  // nothing from that partner. Facets longer than `coarse` are bounded from
  // their centroid instead: no vertex queries far from everything.
  function probe(partners, fade, coarse) {
    const seen = new Map(), reach = fade + coarse;
    const at = (p) => {
      const key = `${p.x.toFixed(3)},${p.y.toFixed(3)},${p.z.toFixed(3)}`;
      if (!seen.has(key)) seen.set(key, sample(p, partners, reach));
      return seen.get(key);
    };
    const near = (raw, inZone, slack) => raw.some((x, k) => !(inZone & (1 << k)) && x <= fade + slack);
    const m = new THREE.Vector3();
    function keep(a, b, c, edge) {
      if (edge > coarse) {
        m.copy(a).add(b).add(c).divideScalar(3);
        const r = Math.max(m.distanceTo(a), m.distanceTo(b), m.distanceTo(c));
        const inZone = zones(a, partners) & zones(b, partners) & zones(c, partners);
        return near(sample(m, partners, fade + r, false).raw, inZone, r);
      }
      const sa = at(a), sb = at(b), sc = at(c);
      return near(sa.raw.map((x, k) => Math.max(x, sb.raw[k], sc.raw[k])), sa.zone & sb.zone & sc.zone, edge);
    }
    return { at, keep };
  }

  return { tree, sample, probe };
}
