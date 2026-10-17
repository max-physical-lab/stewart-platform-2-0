// Joint limits from geometry. Each joint is swept alone (CAD state, the
// distal side rotated by q) and checked for contact outside its bearing zone
// between the two bodies it links: the free interval around the CAD angle is
// that joint's mechanical range, and the parts that close it are recorded.
// Adjacent bodies move relative to each other only through their joint, so
// at any pose the range check replaces their mesh test exactly (up to TOL).
//
// Partners (pairs.js) are the other pairs one joint alone moves: a crank
// against any static part (A), a fork against the plate or any mount (R3).
// They are swept in the bolted home assembly — the moving body turned about
// its joint, its anchor (the frame, or the plate with its mounts) at home —
// with the clearance margin, as the meshes would judge them; their ranges
// stand in for those pairs' mesh tests the same way.
import { compose, DEG, screw } from '../kin/math.js';
import { cadState, poseState } from '../kin/placement.js';
import { makePlatform } from '../kin/platform.js';
import { decider } from './pairs.js';

const STEP = 2, TOL = 0.05; // deg: coarse march, then bisection to TOL
const HOME = [0, 0, 0, 0, 0, 0];

// CAD state with joint j of `leg` turned by qDeg (the distal side moves).
export function sweptState(rig, leg, j, qDeg) {
  const st = cadState(rig);
  const J = rig.legs[leg].joints[j];
  const T = screw(J.point, J.dir, qDeg * DEG);
  for (let c = j + 1; c <= rig.bodies.length; c++) {
    st.legT[leg][c - 1] = T;
    for (const id of rig.legs[leg].bodies[rig.bodies[c - 1]]) st.place.set(id, T);
  }
  st.legQ[leg][j] = qDeg * DEG;
  return st;
}

// Walking from q0 toward q0 ± 180 (dir = ±1) in `step`, the last free angle
// before the first hit (hit(q) -> {a, b} or null): {q, a, b}, or null if none.
function march(hit, q0, dir, step = STEP) {
  let ok = 0;
  const n = Math.round(180 / step); // by index: a float sum can skip s = 180
  for (let i = 1; i <= n; i++) {
    const s = i === n ? 180 : i * step, h = hit(q0 + dir * s);
    if (!h) { ok = s; continue; }
    let lo = ok, hi = s, culprit = h;
    while (hi - lo > TOL) {
      const mid = (lo + hi) / 2, m = hit(q0 + dir * mid);
      if (m) { hi = mid; culprit = m; } else lo = mid;
    }
    return { q: q0 + dir * lo, a: culprit.a, b: culprit.b };
  }
  return null;
}

// First contact walking from 0 toward ±180 (dir = ±1): {q, a, b} or null.
function edge(C, rig, leg, j, dir) {
  const only = (A, B) => A.leg === leg && B.leg === leg
    && Math.min(A.chain, B.chain) === j && Math.max(A.chain, B.chain) === j + 1;
  const hit = (q) => C.check(sweptState(rig, leg, j, q), { only }).collisions[0] ?? null;
  if (hit(0)) throw new Error(`leg ${leg} joint ${rig.chain[j]} collides at its CAD angle`);
  return march(hit, 0, dir);
}

// -> table[leg][joint] = {joint, min: {q,a,b}|null, max: {q,a,b}|null} (deg).
// which(leg, j): sweep only those joints (the others are left undefined).
export function sweepLimits(C, rig, log = () => {}, which = () => true) {
  return rig.legs.map((_, leg) => rig.chain.map((name, j) => {
    if (!which(leg, j)) return undefined;
    const r = { joint: name, min: edge(C, rig, leg, j, -1), max: edge(C, rig, leg, j, +1) };
    log(leg, r);
    return r;
  }));
}

// The joints that have partners: A (the crank) and the last (the fork).
export const partnerJoints = (rig) => [0, rig.chain.length - 1];
// The chain body a partner joint turns: the crank (A) or the fork (the last).
export function partnerBody(rig, j) {
  const last = rig.chain.length - 1;
  if (j !== 0 && j !== last) throw new Error(`joint ${rig.chain[j]} has no partners`);
  return j === 0 ? 0 : last - 1;
}

// Home assembly with joint j of `leg` at qDeg (absolute, as web/kin's q):
// only the body that joint moves against its anchor is turned — the crank
// about A, or the fork about R3 relative to its bolted mount.
export function partnerState(rig, home, leg, j, qDeg) {
  const g = rig.legs[leg], J = g.joints[j], last = rig.chain.length - 1, body = partnerBody(rig, j);
  const mount = home.legT[leg][last], spin = screw(J.point, J.dir, (j === 0 ? 1 : -1) * qDeg * DEG);
  // T_k = S_1·…·S_k (product of exponentials): crank = S_A(q); fork = mount·S_R3(−q)
  const T = j === 0 ? spin : compose(mount, spin);
  const place = new Map(home.place), legT = home.legT.map((ts) => [...ts]);
  for (const id of g.bodies[rig.bodies[body]]) place.set(id, T);
  legT[leg][body] = T;
  const legQ = home.legQ.map((q) => [...q]);
  legQ[leg][j] = qDeg * DEG;
  return { place, legT, legQ };
}
// Farthest point of the collidable parts in `ids` from joint J's axis (mm).
function radius(C, ids, J) {
  const set = new Set(ids), w = J.dir, v = [0, 0, 0];
  let r = 0;
  for (const p of C.parts.filter((x) => set.has(x.id))) {
    const pos = p.geometry.attributes.position, e = p.F.elements;
    for (let n = 0; n < pos.count; n++) {
      const x = pos.getX(n), y = pos.getY(n), z = pos.getZ(n);
      for (let i = 0; i < 3; i++) v[i] = e[i] * x + e[4 + i] * y + e[8 + i] * z + e[12 + i] - J.point[i];
      const a = v[0] * w[0] + v[1] * w[1] + v[2] * w[2];
      r = Math.max(r, Math.hypot(v[0] - a * w[0], v[1] - a * w[1], v[2] - a * w[2]));
    }
  }
  return r;
}

// -> partners[leg][joint] = {joint, center, min, max} (deg, absolute; the
// sweep spans center ± 180, center = the home angle) for the joints that
// have partners, else null; margin: the clearance the meshes require. The
// march steps so that no point of the turning body moves more than the
// margin: a contact cannot fall between two samples.
// which(leg, j): sweep only those joints (the others are left undefined).
export function sweepPartners(C, rig, margin, log = () => {}, which = () => true) {
  const r = makePlatform(rig).solve(HOME);
  if (!r.ok) throw new Error('home pose does not close every leg');
  const home = poseState(rig, r), joints = partnerJoints(rig);
  return rig.legs.map((_, leg) => rig.chain.map((name, j) => {
    if (!joints.includes(j)) return null;
    if (!which(leg, j)) return undefined;
    const only = (A, B) => {
      const d = decider(A, B, rig);
      return Boolean(d && !d.adjacent && d.leg === leg && d.joint === j);
    };
    const hit = (q) => {
      const rep = C.check(partnerState(rig, home, leg, j, q), { margin, only });
      return rep.collisions[0] ?? rep.near[0] ?? null;
    };
    const q0 = home.legQ[leg][j] / DEG;
    if (hit(q0)) throw new Error(`leg ${leg} ${name} partners are closer than ${margin} mm at home`);
    const body = rig.legs[leg].bodies[rig.bodies[partnerBody(rig, j)]];
    const step = 180 / Math.ceil(180 / Math.min(STEP, (margin / radius(C, body, rig.legs[leg].joints[j])) / DEG));
    const out = { joint: name, center: q0, min: march(hit, q0, -1, step), max: march(hit, q0, +1, step) };
    log(leg, out);
    return out;
  }));
}

export const fnv = (s) => {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0;
  return h.toString(16);
};
const fixed = (a) => a.map((x) => x.toFixed(6));

// Fingerprint of what the sweep depends on: each leg's joint axes and body
// membership (not the plate or mount placement), so a stale file is caught.
export function legSignature(rig) {
  return fnv(JSON.stringify(rig.legs.map((g) => [
    g.joints.map((j) => fixed([...j.point, ...j.dir])),
    rig.bodies.map((b) => g.bodies[b])])));
}

// The partner sweep also depends on the plate (its parts, home and center),
// the mounts' bolted placement and every collidable part: its id, name (the
// name classifies it), volume, centroid and bounding box, so a part that is
// reshaped, moved or renamed is caught.
export function partnerSignature(rig, catalog) {
  const shapes = catalog.parts.filter((e) => e.collide !== false).map((e) => [e.id, e.name,
    e.volume.toFixed(3), fixed(e.centroid), fixed(e.bbox.flat())]);
  return fnv(JSON.stringify([legSignature(rig), rig.platform.ids, fixed(rig.platform.center),
    fixed([...rig.platform.home.R.flat(), ...rig.platform.home.t]),
    rig.legs.map((g) => fixed([...g.mount.R.flat(), ...g.mount.t])), shapes]));
}

// Range checker over joint_limits.json ({signature, table, partners?} from
// design/limits.mjs). The partner ranges are used only with the catalog to
// verify them against (a design variant moves the plate or the frame: it
// passes none, and those pairs stay on the meshes), and only at the margin
// they were swept with: violations(legQ, {partners: false}) leaves them out.
export function makeLimits({ signature, table, partners = null }, rig, { catalog = null } = {}) {
  if (signature !== legSignature(rig)) {
    throw new Error('joint_limits.json was swept for different leg geometry: run `npm run space` (it sweeps the limits first)');
  }
  let extra = null;
  if (catalog && partners) {
    if (partners.signature !== partnerSignature(rig, catalog)) {
      throw new Error('joint_limits.json partners were swept for another assembly: run `npm run space` (it sweeps the limits first)');
    }
    extra = partners.table;
  }
  // d (deg) into the row's sweep span, center ± 180 (joint rows: the CAD angle 0), s deg inside its ends
  const past = (row, x, s) => {
    const c = row?.center ?? 0, d = c + ((((x - c + 180) % 360) + 360) % 360) - 180;
    return row?.min && d < row.min.q + s ? row.min : row?.max && d > row.max.q - s ? row.max : null;
  };
  // slack: [leg][joint] rad each range shrinks by (motion/error.js), or null
  function violations(legQ, { partners: withPartners = true, slack = null } = {}) {
    const out = [];
    legQ.forEach((q, leg) => q.forEach((x, j) => {
      const d = x / DEG, s = slack ? slack[leg][j] / DEG : 0, { joint } = table[leg][j];
      const lim = past(table[leg][j], d, s);
      if (lim) out.push({ kind: 'joint', leg, joint, qDeg: d, limitDeg: lim.q, slackDeg: s, a: lim.a, b: lim.b });
      const far = withPartners && extra && past(extra[leg][j], d, s);
      if (far) out.push({ kind: 'joint', partner: true, leg, joint, qDeg: d, limitDeg: far.q, slackDeg: s, a: far.a, b: far.b });
    }));
    return out;
  }
  return { table, partners: Boolean(extra), margin: extra ? partners.margin : null, violations };
}
