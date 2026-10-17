// Collision heat map at the target pose (control page): every part in a
// collision or near miss is painted by its signed distance to the parts it
// meets — deep red inside the other part, red at contact, orange, yellow,
// fading out by FADE mm — and the contact curves (where the surfaces cut each
// other) are drawn on top. An overlay of its own: static parts light up on
// the model, moving parts at the target pose, i.e. on the ghost; nothing of
// the model or the ghost is changed.
//
// CAD meshes have large facets (a flat face can be two triangles), so the
// color cannot live on their vertices: only facets that come within FADE of a
// partner are kept, split until RES mm, and colored per new vertex.
// Inside the other part the color holds to FADE + COARSE deep; deeper is hidden.
import { MeshBVH } from 'three-mesh-bvh';
import { ZONE } from '../collide/engine.js';

const FADE = 4; // mm: the heat fades out at this clearance (and as deep inside)
const RES = 1.25; // mm: facet edge the colors are sampled at
const COARSE = 8; // mm: facets longer than this are culled by their centroid
const BUDGET = 80000; // facets in the whole overlay; past it facets stop splitting
const ALPHA = 0.95;
const XRAY = 0.55; // opacity of the heat seen through the parts
const STEP = 64; // facets visited between checks of the clock
const SLICE = 8; // ms of painting per slice
// the next macrotask, without setTimeout's 4 ms clamp
let channel = null;
const queue = [];
const yieldTo = (f) => {
  if (!channel) {
    channel = new MessageChannel();
    channel.port1.onmessage = () => queue.shift()?.();
  }
  queue.push(f);
  channel.port2.postMessage(0);
};
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function makeHeat(app) {
  const { v, catalog, parts, rig } = app, { THREE } = v;
  const idOf = new Map(catalog.parts.map((e) => [e.name, e.id]));
  const trees = new Map(); // part id -> MeshBVH on a copy of its render mesh (CAD coordinates)
  let job = 0; // bumped by clear(): a running paint stops
  const group = new THREE.Group();
  group.name = 'heat';
  v.scene.add(group);
  const mat = ({ R, t }) => new THREE.Matrix4().set(
    R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);

  function tree(id) {
    if (!trees.has(id)) {
      const src = parts.byId.get(id).geometry, g = new THREE.BufferGeometry();
      g.setAttribute('position', src.attributes.position);
      if (src.index) g.setIndex(src.index.clone()); // the BVH reorders its own copy
      trees.set(id, new MeshBVH(g));
    }
    return trees.get(id);
  }

  // Gradient stops [signed mm, color] from the tokens: inside, contact, warm, cool.
  function ramp() {
    const stops = [[-1, '--heat-in'], [0, '--heat-hot'], [1.5, '--heat-warm'], [FADE, '--heat-cool']]
      .map(([d, name]) => [d, new THREE.Color(token(name) || '#f00')]);
    const c = new THREE.Color();
    return (d) => {
      if (d <= stops[0][0]) return [stops[0][1], ALPHA];
      for (let k = 1; k < stops.length; k++) {
        if (d <= stops[k][0]) {
          const [d0, c0] = stops[k - 1], [d1, c1] = stops[k];
          c.copy(c0).lerp(c1, (d - d0) / (d1 - d0));
          return [c, d <= 0 ? ALPHA : ALPHA * (1 - d / FADE) ** 1.5];
        }
      }
      return [stops[stops.length - 1][1], 0];
    };
  }

  // Signed distance (mm, < 0 inside) from a point in A's frame to A's
  // partners; Infinity if farther than `reach` from every one (deeper inside
  // than that is hidden by the other part anyway).
  const pw = new THREE.Vector3(), pb = new THREE.Vector3(), hit = {}, tri = new THREE.Triangle(), n = new THREE.Vector3();
  function signed(p, partners, reach) {
    let best = Infinity;
    for (const q of partners) {
      pw.copy(p).applyMatrix4(q.toWorld);
      if (q.zone && q.zone(pw)) continue; // the joint's own bearing zone: contact by design
      pb.copy(p).applyMatrix4(q.rel);
      if (!q.bvh.closestPointToPoint(pb, hit, 0, reach)) continue;
      const pos = q.bvh.geometry.attributes.position, idx = q.bvh.geometry.index, f = 3 * hit.faceIndex;
      tri.setFromAttributeAndIndices(pos, idx.getX(f), idx.getX(f + 1), idx.getX(f + 2)).getNormal(n);
      const d = n.dot(pb.sub(hit.point)) < 0 ? -hit.distance : hit.distance;
      if (d < best) best = d;
    }
    return best;
  }

  // The heat mesh of one part: its facets near a partner, split and colored.
  // A generator: it yields every STEP facets visited, so a long paint can be
  // spread over frames (show); its return value is the geometry (or null).
  function* paint(id, partners, color, budget) {
    const g = parts.byId.get(id).geometry, pos = g.attributes.position, idx = g.index;
    const count = idx ? idx.count : pos.count, out = [], col = [];
    const corner = (k) => new THREE.Vector3().fromBufferAttribute(pos, idx ? idx.getX(k) : k);
    // distance at a vertex, once per vertex (neighbouring facets share them)
    const seen = new Map(), reach = FADE + COARSE;
    const at = (p) => {
      const key = `${p.x.toFixed(3)},${p.y.toFixed(3)},${p.z.toFixed(3)}`;
      if (!seen.has(key)) seen.set(key, signed(p, partners, reach));
      return seen.get(key);
    };
    const emit = (a, b, c) => {
      for (const p of [a, b, c]) {
        const [rgb, alpha] = color(at(p));
        out.push(p.x, p.y, p.z);
        col.push(rgb.r, rgb.g, rgb.b, alpha);
      }
    };
    const mid = (a, b) => new THREE.Vector3().addVectors(a, b).multiplyScalar(0.5);
    const stack = [];
    for (let k = count - 3; k >= 0; k -= 3) stack.push([corner(k), corner(k + 1), corner(k + 2), 0]);
    for (let n = 1; stack.length; n++) {
      if (n % STEP === 0) yield;
      const [a, b, c, depth] = stack.pop();
      const edge = Math.max(a.distanceTo(b), b.distanceTo(c), c.distanceTo(a));
      if (edge > COARSE) { // big facet: its centroid bounds the whole facet
        const m = new THREE.Vector3().add(a).add(b).add(c).divideScalar(3);
        const r = Math.max(m.distanceTo(a), m.distanceTo(b), m.distanceTo(c));
        if (Math.abs(signed(m, partners, FADE + r)) > FADE + r) continue;
      } else if (Math.min(Math.abs(at(a)), Math.abs(at(b)), Math.abs(at(c))) > FADE + edge) continue;
      if (budget.left - out.length / 9 <= 0 || depth > 12 || edge <= RES) { emit(a, b, c); continue; }
      const ab = mid(a, b), bc = mid(b, c), ca = mid(c, a);
      stack.push([ab, bc, ca, depth + 1], [ca, bc, c, depth + 1], [ab, b, bc, depth + 1], [a, ab, ca, depth + 1]);
    }
    budget.left -= out.length / 9;
    if (!out.length) return null;
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute(out, 3));
    geom.setAttribute('color', new THREE.Float32BufferAttribute(col, 4));
    return geom;
  }

  // The bearing zone of joint j of a leg at the target state (world point -> inside?).
  function zoneOf(state, leg, j) {
    const J = rig.legs[leg].joints[j], M = mat(state.legT[leg][j]);
    const c = new THREE.Vector3(...J.point).applyMatrix4(M), w = new THREE.Vector3(...J.dir).transformDirection(M);
    const d = new THREE.Vector3();
    return (p) => {
      d.subVectors(p, c);
      const along = d.dot(w);
      return Math.abs(along) <= ZONE.axial && d.addScaledVector(w, -along).length() <= ZONE.radial;
    };
  }

  function clear() {
    job++; // a paint in progress stops at its next slice
    const owned = new Set(group.children.flatMap((o) => [o.geometry, o.material]));
    for (const x of owned) x.dispose();
    group.clear();
    v.render();
  }

  // rep: collide/view.js report (with state and contacts) at the target.
  // Painting takes 0.1–5 s on a pose full of collisions, so it runs in
  // slices of SLICE ms between frames (input, the live model and the camera
  // stay smooth) and each part appears as soon as it is done; the contact
  // curves come first. Resolves with {parts, facets, ms}, or null if cleared
  // (or shown again) before it finished.
  function show(rep) {
    clear();
    const my = job, t0 = performance.now(), it = painting(rep);
    return new Promise((done) => {
      const slice = () => {
        if (my !== job) { done(null); return; }
        const until = performance.now() + SLICE;
        for (let r = it.next(); ; r = it.next()) {
          if (r.done) { v.render(); done({ ...r.value, ms: Math.round(performance.now() - t0) }); return; }
          if (performance.now() >= until) break;
        }
        v.render();
        yieldTo(slice);
      };
      slice();
    });
  }

  function* painting(rep) {
    if (!rep.ok) return { parts: 0, facets: 0 };
    if (rep.contacts.length) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(rep.contacts, 3));
      const lines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({
        color: token('--heat-line') || '#fff', depthTest: false, transparent: true }));
      lines.renderOrder = 6;
      group.add(lines);
    }
    const links = [...rep.collisions, ...rep.near].map((c) => ({ a: idOf.get(c.a), b: idOf.get(c.b),
      zone: c.kind === 'joint' ? zoneOf(rep.state, c.leg, rig.chain.indexOf(c.joint)) : null }));
    const M = (id) => mat(rep.state.place.get(id));
    const partnersOf = new Map();
    for (const { a, b, zone } of links) {
      for (const [x, y] of [[a, b], [b, a]]) {
        const bvh = tree(y), toWorld = M(x), rel = M(y).invert().multiply(toWorld);
        bvh.geometry.computeBoundingBox();
        if (!partnersOf.has(x)) partnersOf.set(x, []);
        partnersOf.get(x).push({ bvh, box: bvh.geometry.boundingBox, toWorld, rel, zone });
        yield; // building a partner's BVH the first time takes a while
      }
    }
    const color = ramp(), budget = { left: BUDGET };
    // Contact faces lie between the two parts, so the parts hide them: each heat
    // mesh is drawn twice, see-through (dimmer, through everything) and on the
    // visible surface (full strength, depth-tested).
    const surface = new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false,
      side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 });
    const xray = new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false,
      depthTest: false, side: THREE.DoubleSide, opacity: XRAY });
    let painted = 0, facets = 0;
    for (const [id, partners] of partnersOf) {
      const geom = yield* paint(id, partners, color, budget);
      if (!geom) continue;
      painted++;
      facets += geom.attributes.position.count / 3;
      for (const [material, order] of [[xray, 5], [surface, 6]]) { // over the ghost
        const m = new THREE.Mesh(geom, material);
        m.matrixAutoUpdate = false;
        m.matrix.copy(M(id));
        m.matrixWorldNeedsUpdate = true; // matrixAutoUpdate is off: the renderer would keep identity
        m.renderOrder = order;
        group.add(m);
      }
    }
    if (!painted) { surface.dispose(); xray.dispose(); }
    return { parts: painted, facets };
  }

  return { show, clear };
}
