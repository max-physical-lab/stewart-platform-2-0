// Leg operators on a design scene {geometries, catalog, rig, rest}: each one
// edits the rig's joint frames and the parts' meshes together. A part moved
// rigidly keeps its mesh (and cached BVH) and gets a rest transform (mesh ->
// CAD, design/method/ops.mjs); only a stretched part gets a new mesh. The
// mounts move with the chain in CAD and their bolted transform cancels the
// move, so a mount stays where the plate layout puts it (variant.mjs).
//   stretch(s, body, Δ)   crank (pivot -> lower joint) or rod (lower -> upper)
//                         longer by Δ: the stretched bodies are cut at the
//                         middle of their largest vertex-free span along the
//                         axis (the shaft or tube between its end fittings);
//                         what lies beyond moves Δ along the axis with the
//                         distal chain, faces across the cut lengthen. The
//                         scene's `resweep` lists the joints whose two bodies
//                         no longer keep their relative geometry.
//   extension(s, e)       the chain above A slides out along A (variant.mjs
//                         extend, here on rest transforms) with a study spacer
//   base(s, γ, ρ, ref)    each leg (drive + chain) rigidly about z: its crank
//                         pivot to pair half-angle γ (deg) and radius ρ (mm),
//                         its static drive with it; the shared frame (frame/…)
//                         follows the nearest leg by azimuth sector (the
//                         housing is redesigned with the layout)
import { BufferGeometry, CylinderGeometry, Float32BufferAttribute, Matrix4, Quaternion, Vector3 } from 'three';
import { add, apply, compose, DEG, I3, mv3, norm, scale, sub, tr3, unit } from '../../web/kin/math.js';

const T = ({ R, t }) => ({ R: R.flat(), t });
const nest = ({ R, t }) => ({ R: [R.slice(0, 3), R.slice(3, 6), R.slice(6, 9)], t });
const inv = ({ R, t }) => { const Rt = tr3(R); return { R: Rt, t: scale(mv3(Rt, t), -1) }; };
const rz = (a) => [Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a), 0, 0, 0, 1];
const wrap = (x) => Math.atan2(Math.sin(x), Math.cos(x));
const az = (p) => Math.atan2(p[1], p[0]);
export const ID = { R: I3, t: [0, 0, 0] };
// A variant the operators cannot build (a study treats it as infeasible).
export const infeasible = (msg) => Object.assign(new Error(msg), { infeasible: true });

const copy = (s) => ({ geometries: new Map(s.geometries), catalog: { ...s.catalog, parts: [...s.catalog.parts] },
  rig: { ...s.rig, legs: [...s.rig.legs] }, rest: new Map(s.rest), resweep: s.resweep ?? [] });
const moveRest = (s, id, G) => s.rest.set(id, compose(G, s.rest.get(id) ?? ID));
// A rigid move G of a leg's joint frames (points, axes) and drive pulleys;
// the mount's bolted transform M -> M·G⁻¹ (the mount moved by G in CAD).
function moveLeg(g, G, joints = () => true) {
  const p = (x) => apply(G, x), w = (x) => mv3(G.R, x);
  return { ...g,
    joints: g.joints.map((j, k) => (joints(k) ? { ...j, point: p(j.point), dir: w(j.dir) } : j)),
    mount: nest(compose(T(g.mount), inv(G))),
    ...(G.R === I3 ? {} : { drive: g.drive && { ...g.drive, groups: g.drive.groups.map((x) => ({ ...x, point: p(x.point), dir: w(x.dir) })) } }) };
}

const verts = (s, id) => {
  const pos = s.geometries.get(id).attributes.position, Q = s.rest.get(id) ?? ID, out = [];
  for (let n = 0; n < pos.count; n++) out.push(apply(Q, [pos.getX(n), pos.getY(n), pos.getZ(n)]));
  return out;
};

// Largest vertex-free span of the parts' vertices along axis a (from o),
// inside (lo, hi): its middle is where a stretch cuts. -> {cut, width}
export function cutOf(s, ids, o, a, lo, hi) {
  const u = ids.flatMap((id) => verts(s, id).map((v) => sub(v, o).reduce((acc, x, k) => acc + x * a[k], 0)))
    .filter((x) => x > lo && x < hi).sort((x, y) => x - y);
  let best = { cut: (lo + hi) / 2, width: -Infinity };
  [lo, ...u, hi].forEach((x, k, all) => {
    if (k && x - all[k - 1] > best.width) best = { cut: (x + all[k - 1]) / 2, width: x - all[k - 1] };
  });
  return best;
}

// One leg's stretch: body 'crank' (pivot -> lower) or 'rod' (lower -> upper).
const STRETCH = { crank: { from: 'pivot', to: 'lower', bodies: ['crank', 'crank_yoke'], first: 1 },
  rod: { from: 'lower', to: 'upper', bodies: ['rod'], first: 3 } };
export function stretch(s0, body, delta) {
  if (!delta) return s0;
  const S = STRETCH[body], s = copy(s0), names = new Map(s.catalog.parts.map((p) => [p.id, p.name]));
  const resweep = new Set(s.resweep);
  s.rig.legs = s.rig.legs.map((g, i) => {
    const status = new Map(); // part id -> 'moved' | 'stretched' (else fixed)
    const o = g[S.from], len = norm(sub(g[S.to], o)), a = unit(sub(g[S.to], o));
    const own = S.bodies.flatMap((b) => g.bodies[b]).filter((id) => !names.get(id).includes('/drive/'));
    const { cut, width } = cutOf(s, own, o, a, 0, len);
    if (delta <= -width) throw infeasible(`${body} ${delta} mm shorter: more than its stretchable span ${width.toFixed(1)} mm`);
    const d = scale(a, delta), G = { R: I3, t: d };
    const distal = s.rig.bodies.slice(s.rig.bodies.indexOf(S.bodies.at(-1)) + 1).flatMap((b) => g.bodies[b]);
    for (const id of distal) { moveRest(s, id, G); status.set(id, 'moved'); }
    for (const id of own) {
      const v = verts(s, id).map((x) => sub(x, o).reduce((acc, y, k) => acc + y * a[k], 0));
      if (v.every((x) => x < cut)) continue;
      if (v.every((x) => x > cut)) { moveRest(s, id, G); status.set(id, 'moved'); continue; }
      status.set(id, 'stretched');
      const Q = s.rest.get(id) ?? ID, dl = mv3(tr3(Q.R), d), src = s.geometries.get(id), pos = src.attributes.position;
      const geo = new BufferGeometry(), out = new Float32Array(pos.count * 3);
      for (let n = 0; n < pos.count; n++) {
        const up = v[n] > cut;
        out[3 * n] = pos.getX(n) + (up ? dl[0] : 0); out[3 * n + 1] = pos.getY(n) + (up ? dl[1] : 0); out[3 * n + 2] = pos.getZ(n) + (up ? dl[2] : 0);
      }
      geo.setAttribute('position', new Float32BufferAttribute(out, 3));
      if (src.index) geo.setIndex(src.index);
      s.geometries.set(id, geo);
    }
    // joint j links chain j (0: the static drive) and j + 1
    const state = (b) => {
      const st = g.bodies[b].map((id) => status.get(id) ?? 'fixed');
      return st.every((x) => x === st[0]) && st[0] !== 'stretched' ? st[0] ?? 'fixed' : 'mixed';
    };
    const states = ['fixed', ...s.rig.bodies.map(state)];
    states.slice(1).forEach((x, j) => { if (x !== states[j] || x === 'mixed') resweep.add(j); });
    const moved = moveLeg(g, G, (k) => k >= S.first);
    // the distal chain moves: the upper center always, the lower one with the crank
    const lower = body === 'crank' ? add(g.lower, d) : g.lower, upper = add(g.upper, d);
    return { ...moved, lower, upper, crank_len: norm(sub(lower, g.pivot)), rod_len: norm(sub(upper, lower)) };
  });
  s.resweep = [...resweep].sort((a, b) => a - b);
  return s;
}

// Crank extension to e (total, mm) on rest transforms: variant.mjs extend().
export function extension(s0, e) {
  const built = s0.rig.crank_extension, de = e - built;
  if (!Number.isFinite(e) || de < -1e-9) throw infeasible(`crank extension ${e} mm: below the built ${built} mm`);
  if (de < 1e-9) return s0;
  const s = copy(s0), names = new Map(s.catalog.parts.map((p) => [p.id, p.name])), hubR = s.rig.gearbox?.output_hub_r;
  if (!hubR) throw new Error('rig.json has no gearbox.output_hub_r: run `npm run build`');
  s.rig.legs = s.rig.legs.map((g, i) => {
    const w = g.joints[0].dir, d = scale(w, de), G = { R: I3, t: d };
    for (const b of s.rig.bodies) {
      for (const id of g.bodies[b]) if (!names.get(id).startsWith(`legs/leg_${i}/drive/`) && names.get(id) !== `legs/leg_${i}/crank/extension`) moveRest(s, id, G);
    }
    const hubId = s.catalog.parts.find((p) => p.name === `legs/leg_${i}/crank/hub`).id;
    const s0h = Math.min(...verts(s0, hubId).map((v) => sub(v, g.joints[0].point).reduce((acc, x, k) => acc + x * w[k], 0)));
    const mid = add(g.joints[0].point, scale(w, s0h + de / 2)), id = `ext-${i}`;
    const q = new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), new Vector3(...w));
    s.geometries.set(id, new CylinderGeometry(hubR, hubR, de, 64).applyMatrix4(new Matrix4().compose(new Vector3(...mid), q, new Vector3(1, 1, 1))));
    s.catalog.parts.push({ id, name: `legs/leg_${i}/crank/extension_study`, finish: 'matte' });
    const moved = moveLeg(g, G, (k) => k >= 1);
    return { ...moved, lower: add(g.lower, d), upper: add(g.upper, d), pivot: add(g.pivot, d),
      bodies: { ...g.bodies, crank: [...g.bodies.crank, id] } };
  });
  s.rig.crank_extension = e;
  return s;
}

// The built base layout: per leg its pair azimuth, side (±1); γ0, ρ0.
export function baseLayout(rig) {
  const p = rig.legs.map((g) => g.pivot), legs = p.map((x, i) => {
    const mate = p.reduce((b, y, j) => (j !== i && (b === null || Math.abs(wrap(az(y) - az(x))) < Math.abs(wrap(az(p[b]) - az(x)))) ? j : b), null);
    const pair = Math.atan2(Math.sin(az(x)) + Math.sin(az(p[mate])), Math.cos(az(x)) + Math.cos(az(p[mate])));
    return { pair, side: Math.sign(wrap(az(x) - pair)), gamma: Math.abs(wrap(az(x) - pair)) / DEG, rho: Math.hypot(x[0], x[1]) };
  });
  const [g0, r0] = [legs[0].gamma, legs[0].rho];
  if (legs.some((l) => Math.abs(l.gamma - g0) > 1e-6 || Math.abs(l.rho - r0) > 1e-6)) throw new Error('legs disagree on the base layout');
  return { legs, gamma: g0, rho: r0 };
}

// Rigid move of each leg: pivot from (γ0, ρ0) to (γ, ρ), about z. ref = baseLayout
// of the built rig (pivots before any study extension).
export function base(s0, gamma, rho, ref) {
  if (Math.abs(gamma - ref.gamma) < 1e-6 && Math.abs(rho - ref.rho) < 1e-6) return s0; // lattice resolution
  const s = copy(s0);
  const G = ref.legs.map((l) => {
    const a = l.pair + l.side * gamma * DEG, a0 = l.pair + l.side * ref.gamma * DEG;
    return compose({ R: I3, t: [Math.cos(a) * (rho - ref.rho), Math.sin(a) * (rho - ref.rho), 0] }, { R: rz(a - a0), t: [0, 0, 0] });
  });
  for (const p of s.catalog.parts) {
    const leg = /^legs\/leg_(\d+)\//.exec(p.name);
    if (leg) moveRest(s, p.id, G[+leg[1]]);
  }
  s.rig.legs = s.rig.legs.map((g, i) => ({ ...moveLeg(g, G[i]), lower: apply(G[i], g.lower), upper: apply(G[i], g.upper), pivot: apply(G[i], g.pivot) }));
  return frameFollows(s, G, ref);
}

// Frame parts split into per-leg sectors (bisectors between neighboring
// built pivots, by facet centroid); each sector moves with its leg. The split
// depends on the built layout only: cached per frame mesh (and its BVH).
const SECTORS = new WeakMap(); // source geometry -> Map(azimuths -> sector geometries)
function sectors(src, azs) {
  if (!SECTORS.has(src)) SECTORS.set(src, new Map());
  const memo = SECTORS.get(src), key = azs.join();
  if (memo.has(key)) return memo.get(key);
  const near = (x, y) => azs.reduce((b, a, i) => (Math.abs(wrap(Math.atan2(y, x) - a)) < Math.abs(wrap(Math.atan2(y, x) - azs[b])) ? i : b), 0);
  const pos = src.attributes.position, idx = src.index, n = idx ? idx.count : pos.count;
  const tri = azs.map(() => []);
  for (let t = 0; t < n; t += 3) {
    const k = [0, 1, 2].map((j) => (idx ? idx.getX(t + j) : t + j));
    const c = [0, 1].map((ax) => k.reduce((acc, m) => acc + pos.getComponent(m, ax), 0) / 3);
    tri[near(c[0], c[1])].push(...k.flatMap((m) => [pos.getX(m), pos.getY(m), pos.getZ(m)]));
  }
  const out = tri.map((xyz) => {
    if (!xyz.length) return null;
    const geo = new BufferGeometry();
    geo.setAttribute('position', new Float32BufferAttribute(xyz, 3));
    return geo;
  });
  memo.set(key, out);
  return out;
}

function frameFollows(s, G, ref) {
  const azs = ref.legs.map((l) => l.pair + l.side * ref.gamma * DEG), name = new Map(s.catalog.parts.map((p) => [p.id, p]));
  // a leg's static drive (legs/leg_i/drive/…) moved whole with its leg (base)
  const shared = s.rig.frame.filter((id) => !name.get(id).name.startsWith('legs/')), frame = new Set(shared);
  const ids = s.rig.frame.filter((id) => !frame.has(id));
  for (const id of shared) {
    const part = name.get(id);
    sectors(s.geometries.get(id), azs).forEach((geo, leg) => {
      if (!geo) return;
      const sid = `${id}@${leg}`;
      s.geometries.set(sid, geo);
      s.catalog.parts.push({ ...part, id: sid, name: `${part.name}@leg${leg}` });
      s.rest.set(sid, G[leg]);
      ids.push(sid);
    });
  }
  s.catalog.parts = s.catalog.parts.filter((p) => !frame.has(p.id));
  s.rig.frame = ids;
  return s;
}
