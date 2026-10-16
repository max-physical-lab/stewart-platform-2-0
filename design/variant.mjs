// Design variants. A top-plate design places each leg's upper gimbal center
// at radius r (mm) and angle φ_pair ± β (deg) on the plate, pairs at 90°,
// 210°, 330°; each mount keeps its orientation relative to its radial
// direction. Home is re-solved (level plate, every crank at its CAD angle).
import { CylinderGeometry, Matrix4, Quaternion, Vector3 } from 'three';
import { add, apply, compose, norm, sub } from '../web/kin/math.js';

export const PAIRS = [90, 210, 330];
const DEG = Math.PI / 180;
const az = (p) => Math.atan2(p[1], p[0]);
const wrap = (x) => Math.atan2(Math.sin(x), Math.cos(x));
const T = ({ R, t }) => ({ R: R.flat(), t });
const rz = (a) => [Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a), 0, 0, 0, 1];
const nest = ({ R, t }) => ({ R: [R.slice(0, 3), R.slice(3, 6), R.slice(6, 9)], t });

// Per leg: its pair, side (±1) and home gimbal center.
function layout(rig) {
  return rig.legs.map((g) => {
    const U = apply(T(g.mount), g.upper);
    const pair = PAIRS.reduce((b, p) => (Math.abs(wrap(az(U) - p * DEG)) < Math.abs(wrap(az(U) - b * DEG)) ? p : b));
    return { U, pair, side: Math.sign(wrap(az(U) - pair * DEG)) };
  });
}

export function currentDesign(rig) {
  const L = layout(rig);
  return { r: Math.hypot(L[0].U[0], L[0].U[1]),
    beta: Math.abs(wrap(az(L[0].U) - L[0].pair * DEG)) / DEG };
}

// Plate lift (from CAD height) closing the leg with its crank at the CAD angle.
function lift(g, M) {
  const v = sub(apply(M, g.upper), g.lower), L = norm(sub(g.upper, g.lower));
  const disc = v[2] ** 2 - (v[0] ** 2 + v[1] ** 2 + v[2] ** 2) + L * L;
  return disc < 0 ? null : -v[2] + Math.sqrt(disc);
}

// -> rig with moved mounts, new home and center (null if a leg cannot close).
export function variant(rig, { r, beta }) {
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

// Crank extension: every leg's crank (and the chain above it) slides e mm
// outward along its motor axis A, on a spacer from the gearbox output face
// to the hub. The drive stays put, so the lower joints move (base-side
// motor azimuth/radius change); the mounts stay bolted where they were.
const SPACER_R = 17.5; // mm, output-pulley hub radius (full_gearbox Part 3)
const MOVED = ['crank', 'crank_yoke', 'rod', 'rod_yoke', 'fork', 'mount'];

export function extend(scene, rig, e) {
  if (!e) return { ...scene, rig };
  const name = new Map(scene.catalog.parts.map((p) => [p.id, p.name]));
  const named = (n) => scene.catalog.parts.find((p) => p.name === n).id;
  const geometries = new Map(scene.geometries), parts = [...scene.catalog.parts];
  const legs = rig.legs.map((g, i) => {
    const w = g.joints[0].dir, d = w.map((x) => x * e);
    for (const b of MOVED) {
      for (const id of g.bodies[b]) { // the gearbox output (drive/) turns with the crank but stays put
        if (!name.get(id).startsWith(`legs/leg_${i}/drive/`)) {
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
    const mid = add(g.joints[0].point, w.map((x) => x * (s0 + e / 2)));
    const q = new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), new Vector3(...w));
    const id = `ext-${i}`;
    geometries.set(id, new CylinderGeometry(SPACER_R, SPACER_R, e, 64)
      .applyMatrix4(new Matrix4().compose(new Vector3(...mid), q, new Vector3(1, 1, 1))));
    parts.push({ id, name: `legs/leg_${i}/crank/extension` });
    const R = T(g.mount).R, Rd = [0, 1, 2].map((k) => R[3 * k] * d[0] + R[3 * k + 1] * d[1] + R[3 * k + 2] * d[2]);
    return {
      ...g,
      joints: g.joints.map((j, k) => (k ? { ...j, point: add(j.point, d) } : j)),
      lower: add(g.lower, d), upper: add(g.upper, d), pivot: add(g.pivot, d),
      mount: { R: g.mount.R, t: sub(g.mount.t, Rd) }, // bolted position unchanged
      bodies: { ...g.bodies, crank: [...g.bodies.crank, id] },
    };
  });
  return { geometries, catalog: { ...scene.catalog, parts }, rig: { ...rig, legs } };
}
