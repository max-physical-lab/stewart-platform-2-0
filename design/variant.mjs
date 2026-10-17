// Design variants. A top-plate design places each leg's upper gimbal center
// at radius r (mm) and angle φ_pair ± β (deg) on the plate, φ_pair = the CAD
// plate's pair azimuths (rig.platform.pairs, measured by the build); each
// mount keeps its orientation relative to its radial direction. Home is
// re-solved (level plate, every crank at its CAD angle).
import { CylinderGeometry, Matrix4, Quaternion, Vector3 } from 'three';
import { add, apply, compose, DEG, norm, sub } from '../web/kin/math.js';
const az = (p) => Math.atan2(p[1], p[0]);
const wrap = (x) => Math.atan2(Math.sin(x), Math.cos(x));
const T = ({ R, t }) => ({ R: R.flat(), t });
const rz = (a) => [Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a), 0, 0, 0, 1];
const nest = ({ R, t }) => ({ R: [R.slice(0, 3), R.slice(3, 6), R.slice(6, 9)], t });

const pairsOf = (rig) => {
  const pairs = rig.platform.pairs;
  if (!pairs) throw new Error('rig.json has no platform.pairs: run `npm run build`');
  return pairs;
};

// Largest pair half-angle (deg): half the smallest gap between the pair
// azimuths — beyond it a leg is nearer the next pair and the pairs overlap.
export function betaMax(rig) {
  const p = pairsOf(rig).map((x) => ((x % 360) + 360) % 360).sort((a, b) => a - b);
  return Math.min(...p.map((x, i) => (i ? x - p[i - 1] : x + 360 - p.at(-1)))) / 2;
}

// Per leg: its pair, side (±1) and home gimbal center.
function layout(rig) {
  const pairs = pairsOf(rig);
  const L = rig.legs.map((g) => {
    const U = apply(T(g.mount), g.upper);
    const pair = pairs.reduce((b, p) => (Math.abs(wrap(az(U) - p * DEG)) < Math.abs(wrap(az(U) - b * DEG)) ? p : b));
    return { U, pair, side: Math.sign(wrap(az(U) - pair * DEG)) };
  });
  for (const p of pairs) { // nearest-pair assignment holds while 0 < built β < betaMax
    const sides = L.filter((l) => l.pair === p).map((l) => l.side).sort();
    if (sides.join() !== '-1,1') throw new Error(`pair ${p}°: legs on sides ${sides} (built β not in (0, ${betaMax(rig)})°?)`);
  }
  return L;
}

// The built crank extension (mm), applied by the build (twin/extension.py).
export function builtExtension(rig) {
  if (!Number.isFinite(rig.crank_extension)) throw new Error('rig.json has no crank_extension: run `npm run build`');
  return rig.crank_extension;
}

// The built plate disk's radius (mm), measured by the build.
export function builtRadius(rig) {
  if (!Number.isFinite(rig.platform.radius)) throw new Error('rig.json has no platform.radius: run `npm run build`');
  return rig.platform.radius;
}

// The built rig's (r, β), checked to be the same for every leg, its crank
// extension e and its plate radius.
export function currentDesign(rig) {
  const d = layout(rig).map((l) => ({ r: Math.hypot(l.U[0], l.U[1]),
    beta: Math.abs(wrap(az(l.U) - l.pair * DEG)) / DEG }));
  if (d.some((x) => Math.abs(x.r - d[0].r) > 1e-6 || Math.abs(x.beta - d[0].beta) > 1e-6)) {
    throw new Error(`legs disagree on the plate design: ${JSON.stringify(d)}`);
  }
  return { ...d[0], e: builtExtension(rig), radius: builtRadius(rig) };
}

// Plate lift (from CAD height) closing the leg with its crank at the CAD angle.
function lift(g, M) {
  const v = sub(apply(M, g.upper), g.lower), L = norm(sub(g.upper, g.lower));
  const disc = v[2] ** 2 - (v[0] ** 2 + v[1] ** 2 + v[2] ** 2) + L * L;
  return disc < 0 ? null : -v[2] + Math.sqrt(disc);
}

// -> rig with moved mounts, new home and center (null if a leg cannot close).
export function variant(rig, { r, beta }) {
  if (!(beta > 0 && beta < betaMax(rig))) throw new Error(`β ${beta}°: want 0 < β < ${betaMax(rig)}° (pairs would merge)`);
  if (!(r > 0)) throw new Error(`r ${r} mm: want > 0`);
  const L = layout(rig), h0 = rig.platform.home.t[2];
  const moved = rig.legs.map((g, i) => {
    const { U, pair, side } = L[i], a = (pair + side * beta) * DEG;
    const D = { R: rz(a - az(U)), t: [0, 0, 0] };
    const M = compose(D, { R: T(g.mount).R, t: sub(g.mount.t, [0, 0, h0]) }); // at CAD height
    const now = apply(M, g.upper);
    return { R: M.R, t: add(M.t, [r * Math.cos(a) - now[0], r * Math.sin(a) - now[1], 0]) };
  });
  const lifts = rig.legs.map((g, i) => lift(g, moved[i]));
  if (lifts.some((x) => x === null)) return null;
  if (Math.max(...lifts) - Math.min(...lifts) > 1e-6) throw new Error(`legs disagree on home: ${lifts}`);
  const h = lifts[0];
  const legs = rig.legs.map((g, i) => ({ ...g, mount: nest({ R: moved[i].R, t: add(moved[i].t, [0, 0, h]) }) }));
  const uppers = legs.map((g) => apply(T(g.mount), g.upper));
  const center = [0, 1, 2].map((k) => uppers.reduce((s, u) => s + u[k], 0) / uppers.length);
  return { ...rig, legs, platform: { ...rig.platform, home: { R: rig.platform.home.R, t: [0, 0, h] }, center } };
}

// Crank extension (a leg change: docs/mechanics.md §5): every leg's crank
// (and the chain above it) slides outward along its motor axis A, on a
// spacer (radius rig.gearbox.output_hub_r) from the crank hub's old face to
// its new one — the same operation as the build's twin/extension.py. The
// built extension stays: spacers (legs/leg_i/crank/extension) on the gearbox
// face, which the new one abuts, or a redesigned hub (rig.crank_hub) that
// carries it and moves out with the crank. e is the total extension; the built rig already carries
// rig.crank_extension of it (the result carries e). Extends a built scene
// only once (the study spacer `ext-i` is not a built part).
// The drive stays put, so the lower joints move; the mounts stay bolted where
// they were — the result does not close at home until variant() re-solves it.
// joint_limits.json stays valid: only A (unlimited) changes.
export function extend(scene, rig, e) {
  const built = builtExtension(rig), de = e - built;
  if (!Number.isFinite(e)) throw new Error(`crank extension ${e}: not a number`);
  if (de < -1e-9) throw new Error(`crank extension ${e} mm: below the built ${built} mm`);
  if (de < 1e-9) return { ...scene, rig };
  if (scene.catalog.parts.some((p) => p.id.startsWith('ext-'))) throw new Error('scene is already extended by a study');
  const hubR = rig.gearbox?.output_hub_r;
  if (!hubR) throw new Error('rig.json has no gearbox.output_hub_r: run `npm run build`');
  const name = new Map(scene.catalog.parts.map((p) => [p.id, p.name]));
  const named = (n) => {
    const p = scene.catalog.parts.find((x) => x.name === n);
    if (!p) throw new Error(`catalog has no part ${n}`);
    return p.id;
  };
  const geometries = new Map(scene.geometries), parts = [...scene.catalog.parts];
  const legs = rig.legs.map((g, i) => {
    const w = g.joints[0].dir, d = w.map((x) => x * de);
    for (const b of rig.bodies) {
      for (const id of g.bodies[b]) { // the gearbox output (drive/) and built spacers turn with the crank but stay put
        const n = name.get(id);
        if (!n.startsWith(`legs/leg_${i}/drive/`) && n !== `legs/leg_${i}/crank/extension`) {
          geometries.set(id, scene.geometries.get(id).clone().translate(...d));
        }
      }
    }
    // spacer: from the hub's gearbox-side face back to where it sat
    const hub = scene.geometries.get(named(`legs/leg_${i}/crank/hub`)).attributes.position;
    let s0 = Infinity;
    for (let n = 0; n < hub.count; n++) {
      s0 = Math.min(s0, [hub.getX(n), hub.getY(n), hub.getZ(n)]
        .reduce((s, x, k) => s + (x - g.joints[0].point[k]) * w[k], 0));
    }
    const mid = add(g.joints[0].point, w.map((x) => x * (s0 + de / 2)));
    const q = new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), new Vector3(...w));
    const id = `ext-${i}`;
    geometries.set(id, new CylinderGeometry(hubR, hubR, de, 64)
      .applyMatrix4(new Matrix4().compose(new Vector3(...mid), q, new Vector3(1, 1, 1))));
    parts.push({ id, name: `legs/leg_${i}/crank/extension_study`, finish: 'matte' }); // printed spacer
    const R = T(g.mount).R, Rd = [0, 1, 2].map((k) => R[3 * k] * d[0] + R[3 * k + 1] * d[1] + R[3 * k + 2] * d[2]);
    return {
      ...g,
      joints: g.joints.map((j, k) => (k ? { ...j, point: add(j.point, d) } : j)),
      lower: add(g.lower, d), upper: add(g.upper, d), pivot: add(g.pivot, d),
      mount: { R: g.mount.R, t: sub(g.mount.t, Rd) }, // bolted position unchanged
      bodies: { ...g.bodies, crank: [...g.bodies.crank, id] },
    };
  });
  return { geometries, catalog: { ...scene.catalog, parts }, rig: { ...rig, legs, crank_extension: e } };
}

const PLATE = 'platform/moving_plate';
const RIM = 3; // mm of plate beyond the outermost mount edge

// Plate disk for a design: radius covers every mount footprint + RIM, or the
// given radius (a stock size), which must cover them too.
export function plateFor(scene, rig, radius) {
  const plate = scene.catalog.parts.find((e) => e.name === PLATE);
  const [lo, hi] = plate.bbox;
  let reach = 0;
  rig.legs.forEach((g) => {
    const M = new Matrix4().set(...g.mount.R[0], g.mount.t[0], ...g.mount.R[1], g.mount.t[1],
      ...g.mount.R[2], g.mount.t[2], 0, 0, 0, 1);
    for (const id of g.bodies.mount) {
      const pos = scene.geometries.get(id).attributes.position;
      for (let n = 0; n < pos.count; n++) {
        const x = pos.getX(n), y = pos.getY(n), z = pos.getZ(n), e = M.elements;
        reach = Math.max(reach, Math.hypot(e[0] * x + e[4] * y + e[8] * z + e[12],
          e[1] * x + e[5] * y + e[9] * z + e[13]));
      }
    }
  });
  if (radius !== undefined && !(radius >= reach + RIM - 1e-9)) {
    throw new Error(`plate radius ${radius} mm: the mounts need ${(reach + RIM).toFixed(3)} (footprint + ${RIM} mm rim)`);
  }
  const R = radius ?? reach + RIM, h = hi[2] - lo[2];
  const geo = new CylinderGeometry(R, R, h, 128).rotateX(Math.PI / 2)
    .translate(0, 0, (lo[2] + hi[2]) / 2);
  return { id: plate.id, radius: R, geo };
}

// A design's whole scene: crank extension, plate layout, plate disk.
// -> {geometries, catalog, rig, plateRadius}, or null if a leg cannot close
// at home. `extended` = extend(scene, scene.rig, e), when cached; e defaults
// to the built extension, radius to the smallest disk (plateFor).
export function designScene(scene, { r, beta, e = builtExtension(scene.rig), radius },
  extended = extend(scene, scene.rig, e)) {
  const rig = variant(extended.rig, { r, beta });
  if (!rig) return null;
  const plate = plateFor(extended, rig, radius);
  return { geometries: new Map(extended.geometries).set(plate.id, plate.geo), catalog: extended.catalog,
    rig: { ...rig, platform: { ...rig.platform, radius: plate.radius } }, plateRadius: plate.radius };
}
