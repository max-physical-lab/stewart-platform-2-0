// Collision heat map at the target pose (control page): every part in a
// collision or in one of the report's near misses (its closest 12) is painted by its signed distance to the parts it
// meets (field.js) — deep red inside the other part, red at contact, orange,
// yellow, fading out by FADE mm — and the contact curves (where the surfaces
// cut each other) are drawn on top. An overlay of its own: static parts light
// up on the model, moving parts at the target pose, i.e. on the ghost; nothing
// of the model or the ghost is changed. A part hidden on the model (the Show
// card) hides its heat too (sync).
//
// CAD meshes have large facets (a flat face can be two triangles, a fillet
// strip 0.5 × 99 mm), so the color cannot live on their vertices: only facets
// that come within FADE of a partner are kept, refined to RES mm (refine.js:
// one budget for all parts, the same resolution everywhere when it binds) and
// colored per new vertex. Inside the other part the color holds to about FADE
// deep; deeper is not drawn.
import { makeField } from './field.js';
import { refine } from './refine.js';
import { ZONE } from '../collide/engine.js';

const FADE = 4; // mm: the heat fades out at this clearance (and as deep inside)
const STOPS = [[-1, '--heat-in'], [0, '--heat-hot'], [1.5, '--heat-warm'], [FADE, '--heat-cool']]; // [signed mm, token]
const RES = 1.25; // mm: facet edge the colors are sampled at
const COARSE = 8; // mm: facets longer than this are culled by their centroid
const BUDGET = 80000; // facets in the whole overlay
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
  const field = makeField(THREE, parts);
  let job = 0; // bumped by clear(): a running paint stops
  const group = new THREE.Group();
  group.name = 'heat';
  v.scene.add(group);
  const mat = ({ R, t }) => new THREE.Matrix4().set(
    R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);

  // signed mm -> [color (linear), alpha], from the tokens
  function ramp() {
    const stops = STOPS.map(([d, name]) => [d, new THREE.Color(token(name) || '#f00')]);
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

  // The legend, from the ramp itself: a CSS gradient (STOPS[0] to 0 mm over
  // the first INSIDE % of the bar, then 0 to FADE mm) and ticks [label, %].
  const INSIDE = 20; // % of the bar
  function scale() {
    const color = ramp(), at = (d) => (d <= 0 ? INSIDE * (d - STOPS[0][0]) / -STOPS[0][0] : INSIDE + (100 - INSIDE) * d / FADE);
    const css = [], rgb = {};
    for (let d = STOPS[0][0]; d <= FADE + 1e-9; d += 0.25) {
      const [c, a] = color(d);
      c.getRGB(rgb, THREE.SRGBColorSpace);
      css.push(`rgba(${[rgb.r, rgb.g, rgb.b].map((x) => Math.round(255 * x))},${a.toFixed(3)}) ${at(d).toFixed(1)}%`);
    }
    const ticks = [['inside', 0], ...Array.from({ length: FADE + 1 }, (_, d) => [d === FADE ? `${d} mm` : `${d}`, at(d)])];
    return { gradient: `linear-gradient(90deg, ${css.join(', ')})`, ticks };
  }

  // The facets of a part's render mesh, [a, b, c] in CAD coordinates.
  function* corners(id) {
    const g = parts.byId.get(id).geometry, pos = g.attributes.position, idx = g.index;
    const corner = (k) => new THREE.Vector3().fromBufferAttribute(pos, idx ? idx.getX(k) : k);
    for (let k = 0, n = idx ? idx.count : pos.count; k < n; k += 3) yield [corner(k), corner(k + 1), corner(k + 2)];
  }

  // Facets [[a, b, c]] -> a heat geometry colored at each vertex by at(p).d
  // (a generator, like refine: a vertex not sampled yet is a query).
  function* colored(facets, at, color) {
    const out = new Float32Array(9 * facets.length), col = new Float32Array(12 * facets.length);
    let i = 0, j = 0, n = 0;
    for (const f of facets) {
      if (++n % STEP === 0) yield;
      for (const p of f) {
        const [rgb, alpha] = color(at(p).d);
        out[i++] = p.x; out[i++] = p.y; out[i++] = p.z;
        col[j++] = rgb.r; col[j++] = rgb.g; col[j++] = rgb.b; col[j++] = alpha;
      }
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.BufferAttribute(out, 3));
    geom.setAttribute('color', new THREE.BufferAttribute(col, 4));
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

  // Heat follows the model's visibility: a part hidden there (and every
  // parent shown) hides its heat; a contact curve shows while either part does.
  const visible = (o) => { for (; o; o = o.parent) if (!o.visible) return false; return true; };
  const shown = (id) => visible(parts.byId.get(id));
  function sync() {
    for (const o of group.children) o.visible = o.userData.parts.some(shown);
    v.render();
  }

  function clear() {
    job++; // a paint in progress stops at its next slice
    const owned = new Set(group.children.flatMap((o) => [o.geometry, o.material]));
    for (const x of owned) x.dispose();
    group.clear();
    v.render();
  }

  // rep: collide/view.js report (with state, contacts and bearings) at the
  // target. Painting can take a few seconds on a pose full of collisions,
  // so it runs in slices of SLICE ms between frames (input, the live model
  // and the camera stay smooth): the contact curves appear at once, the heat
  // part by part once the refinement is done; the scene is redrawn only when
  // a slice added something. Resolves with {parts, facets, ms}, or null if
  // cleared (or shown again) before it finished; rejects if painting failed.
  function show(rep) {
    clear();
    const my = job, t0 = performance.now(), it = painting(rep);
    let drawn = 0;
    const redraw = () => { if (group.children.length !== drawn) { drawn = group.children.length; v.render(); } };
    return new Promise((done, fail) => {
      const slice = () => {
        if (my !== job) { done(null); return; }
        try {
          const until = performance.now() + SLICE;
          for (let r = it.next(); ; r = it.next()) {
            if (r.done) { redraw(); done({ ...r.value, ms: Math.round(performance.now() - t0) }); return; }
            if (performance.now() >= until) break;
          }
        } catch (e) { // what was painted stays (drawn); nothing more comes
          redraw();
          fail(e);
          return;
        }
        redraw();
        yieldTo(slice);
      };
      slice();
    });
  }

  function add(o, ids, order, M = null) {
    o.userData.parts = ids;
    o.visible = ids.some(shown);
    o.renderOrder = order;
    if (M) { o.matrixAutoUpdate = false; o.matrix.copy(M); }
    group.add(o);
  }

  function* painting(rep) {
    if (!rep.ok) return { parts: 0, facets: 0 };
    const line = new THREE.LineBasicMaterial({ color: token('--heat-line') || '#fff', depthTest: false, transparent: true });
    for (const c of rep.contacts) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(c.segs, 3));
      add(new THREE.LineSegments(g, line), [idOf.get(c.a), idOf.get(c.b)], 6);
    }
    const links = [...rep.collisions, ...rep.near].map((c) => ({ a: idOf.get(c.a), b: idOf.get(c.b),
      zone: c.bearing >= 0 ? zoneOf(rep.state, c.leg, c.bearing) : null }));
    const M = (id) => mat(rep.state.place.get(id));
    const partnersOf = new Map();
    for (const { a, b, zone } of links) {
      for (const [x, y] of [[a, b], [b, a]]) {
        const toWorld = M(x), rel = M(y).invert().multiply(toWorld);
        if (!partnersOf.has(x)) partnersOf.set(x, []);
        partnersOf.get(x).push({ bvh: field.tree(y), toWorld, rel, zone });
        yield; // building a partner's BVH the first time takes a while
      }
    }
    const ids = [...partnersOf.keys()], probes = ids.map((id) => field.probe(partnersOf.get(id), FADE, COARSE));
    const facets = yield* refine(ids.map((id, k) => ({ facets: corners(id), keep: probes[k].keep })), { res: RES, budget: BUDGET, step: STEP });
    const color = ramp();
    // Contact faces lie between the two parts, so the parts hide them: each heat
    // mesh is drawn twice, see-through (dimmer, through everything) and on the
    // visible surface (full strength, depth-tested).
    const surface = new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false,
      side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 });
    const xray = new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false,
      depthTest: false, side: THREE.DoubleSide, opacity: XRAY });
    let painted = 0;
    for (const [k, id] of ids.entries()) {
      if (!facets[k].length) continue;
      const geom = yield* colored(facets[k], probes[k].at, color);
      painted++;
      for (const [material, order] of [[xray, 5], [surface, 6]]) add(new THREE.Mesh(geom, material), [id], order, M(id)); // over the ghost
    }
    return { parts: painted, facets: facets.reduce((n, f) => n + f.length, 0) };
  }

  return { show, clear, sync, scale };
}
