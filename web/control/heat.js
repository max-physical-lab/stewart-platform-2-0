// Collision heat map at the target pose (control page): every part in a
// collision or in one of the report's near misses (its closest 12) is painted
// by its signed distance to the parts it meets — deep red inside the other
// part, red at contact, orange, yellow, fading out by the host's fade (mm) — and the
// contact curves (where the surfaces cut each other) are drawn on top. The
// field is the host's (POST /api/heat: space/heat.py refines the facets near a
// partner and measures each vertex, in Python); this module only colors and
// draws it. An overlay of its own: static parts light up on the model, moving
// parts at the target pose, i.e. on the ghost; nothing of the model or the
// ghost is changed. A part hidden on the model (the Show card) hides its heat
// too (sync).
import { token } from 'hwc/shared/tokens.js';
import { ask } from '../shared/inspect.js';
import { visible } from './ray.js';
import { num } from 'hwc/ui/format.js';

/** The colour stops [signed mm, token]. The clearance and the fade stops are the host's (the answer's heat: clear, fade), not the page's.
 * @param {number} clear @param {number} fade @returns {[number, string][]} */
export const heatStops = (clear, fade) => [[-1, '--heat-in'], [0, '--heat-hot'], [clear, '--heat-warm'], [fade, '--heat-cool']];
const ALPHA = 0.95;
const XRAY = 0.55; // opacity of the heat seen through the parts
// base64 of little-endian float32 (space/heat.py) -> Float32Array
const floats = (b64) => new Float32Array(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer);

export function makeHeat(app) {
  const { v, catalog, parts } = app, { THREE } = v;
  const idOf = new Map(catalog.parts.map((e) => [e.name, e.id]));
  let job = 0; // bumped by clear(): an answer still on its way is dropped
  const group = new THREE.Group();
  group.name = 'heat';
  v.scene.add(group);
  const mat = ({ R, t }) => new THREE.Matrix4().set(
    R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);

  // signed mm -> [color (linear), alpha], from the tokens
  function ramp(clear, fade) {
    const stops = heatStops(clear, fade).map(([d, name]) => [d, new THREE.Color(token(name))]);
    const c = new THREE.Color();
    return (d) => {
      if (d <= stops[0][0])
        return [stops[0][1], ALPHA];
      for (let k = 1; k < stops.length; k++) {
        if (d <= stops[k][0]) {
          const [d0, c0] = stops[k - 1], [d1, c1] = stops[k];
          c.copy(c0).lerp(c1, (d - d0) / (d1 - d0));
          return [c, d <= 0 ? ALPHA : ALPHA * (1 - d / fade) ** 1.5];
        }
      }
      return [stops[stops.length - 1][1], 0];
    };
  }

  // The legend, from the ramp itself: a CSS gradient (the innermost stop to 0 mm over
  // the first INSIDE % of the bar, then 0 to the fade mm) and ticks [label, %].
  const INSIDE = 20; // % of the bar
  function scale(clear, fade) {
    const color = ramp(clear, fade), first = heatStops(clear, fade)[0][0];
    const at = (d) => (d <= 0 ? INSIDE * (d - first) / -first : INSIDE + (100 - INSIDE) * d / fade);
    const css = [], rgb = {};
    for (let d = first; d <= fade + 1e-9; d += 0.25) {
      const [c, a] = color(d);
      c.getRGB(rgb, THREE.SRGBColorSpace);
      css.push(`rgba(${[rgb.r, rgb.g, rgb.b].map((x) => Math.round(255 * x))},${num(a, 3)}) ${num(at(d), 1)}%`);
    }
    /** @type {[string, number][]} */
    const ticks = [['inside', 0], ...Array.from({ length: fade + 1 }, (_, d) => /** @type {[string, number]} */ ([d === fade ? `${d} mm` : `${d}`, at(d)]))];
    return { gradient: `linear-gradient(90deg, ${css.join(', ')})`, ticks };
  }

  // Vertices (a part's frame, float32) colored by their signed distances d.
  function colored(pos, d, color) {
    const col = new Float32Array(4 * d.length);
    for (let i = 0; i < d.length; i++) {
      const [rgb, alpha] = color(d[i]);
      col.set([rgb.r, rgb.g, rgb.b, alpha], 4 * i);
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    geom.setAttribute('color', new THREE.BufferAttribute(col, 4));
    return geom;
  }

  // Heat follows the model's visibility: a part hidden there (and every
  // parent shown) hides its heat; a contact curve shows while either part does.
  const shown = (id) => visible(parts.byId.get(id));
  function sync() {
    for (const o of group.children)
      o.visible = o.userData.parts.some(shown);
    v.render();
  }

  function clear() {
    job++; // a paint in progress stops at its next slice
    const owned = new Set(group.children.flatMap((o) => [o.geometry, o.material]));
    for (const x of owned)
      x.dispose();
    group.clear();
    v.render();
  }

  // The heat at the target pose: asked of the host (a few seconds on a pose
  // full of collisions; the page stays live meanwhile). Resolves with
  // {parts, facets, ms, scale} (scale: the legend, from the answer's clearance), or null if cleared (or shown again) before the answer
  // came; rejects if the host could not answer.
  async function show(pose) {
    clear();
    const my = job, rep = await ask('heat', { pose });
    if (my !== job)
      return null;
    if (!rep.ok)
      return { parts: 0, facets: 0, ms: 0 };
    if (!Number.isFinite(rep.heat.fade) || rep.heat.fade <= 0)
      throw new Error('the host\'s heat has no fade distance');
    if (!Number.isFinite(rep.heat.clear))
      throw new Error('the host\'s heat has no clearance stop');
    const line = new THREE.LineBasicMaterial({ color: token('--heat-line'), depthTest: false, transparent: true });
    for (const c of rep.contacts) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(c.segs, 3));
      add(new THREE.LineSegments(g, line), [idOf.get(c.a), idOf.get(c.b)], 6);
    }
    const color = ramp(rep.heat.clear, rep.heat.fade);
    // Contact faces lie between the two parts, so the parts hide them: each heat
    // mesh is drawn twice, see-through (dimmer, through everything) and on the
    // visible surface (full strength, depth-tested).
    const surface = new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false,
      side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 });
    const xray = new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false,
      depthTest: false, side: THREE.DoubleSide, opacity: XRAY });
    for (const p of rep.heat.parts) {
      const geom = colored(floats(p.pos), floats(p.d), color), M = mat(rep.place[p.id]);
      for (const [material, order] of [[xray, 5], [surface, 6]])
        add(new THREE.Mesh(geom, material), [p.id], order, M); // over the ghost
    }
    v.render();
    return { parts: rep.heat.parts.length, facets: rep.heat.facets, ms: rep.heat.ms, scale: scale(rep.heat.clear, rep.heat.fade) };
  }

  function add(o, ids, order, M = null) {
    o.userData.parts = ids;
    o.visible = ids.some(shown);
    o.renderOrder = order;
    if (M) {
      o.matrixAutoUpdate = false;
      o.matrix.copy(M);
    }
    group.add(o);
  }

  return { show, clear, sync };
}
