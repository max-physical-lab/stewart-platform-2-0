// Where every part is: part id -> {R,t} from its CAD placement, plus each
// leg's chain-body transforms (crank … mount), drawn from a joint vector
// the host solved (frames, /api/place, recorded runs: host/report.py,
// host/place.py): the pages compose the forward chain (no IK in the browser,
// CLAUDE.md rule 6), and the plate with its bolted mounts from the pose alone.
// Gearbox pulleys (rig.legs[i].drive) turn about their own axes at gain ×
// the crank angle.
import { compose, poseT, screw, T_ID, unit } from './math.js';

const T = ({ R, t }) => ({ R: R.flat(), t });

function state(rig, plate, legT, legQ) {
  const place = new Map();
  for (const id of rig.frame) place.set(id, T_ID);
  for (const id of rig.platform.ids) place.set(id, plate);
  rig.legs.forEach((g, i) => rig.bodies.forEach((b, k) => {
    for (const id of g.bodies[b]) place.set(id, legT[i][k]);
  }));
  rig.legs.forEach((g, i) => g.drive?.groups.forEach(({ ids, point, dir, gain }) => {
    const Tg = screw(point, dir, gain * legQ[i][0]);
    for (const id of ids) place.set(id, Tg);
  }));
  return { place, legT, legQ };
}

// One leg as a 6R serial chain in product-of-exponentials form: body k
// (crank … mount) moves by T_k(q) = screw(J1,q1)·…·screw(Jk,qk), the joint
// axes rig.json's (home world coordinates), so meshes exported there are
// placed by T_k directly (space/kin.py Legs.forward).
export function chain(leg, q) {
  const out = [];
  let Tk = T_ID;
  leg.joints.forEach((j, k) => { Tk = compose(Tk, screw(j.point, unit(j.dir), q[k])); out.push(Tk); });
  return out;
}

// The plate at `pose` ([x,y,z mm, roll,pitch,yaw deg] about pose 0), every
// leg at its joint vector (joints: 6×6 rad, [leg][A, Rc, R1, Rr, R2, R3]):
// each body on its own chain, the mount too (where it meets the plate is the
// host's answer: a simulated machine's loops are as compliant as they are).
export const jointState = (rig, pose, joints) => state(rig,
  compose(poseT(pose, rig.platform.center), T(rig.platform.home)), rig.legs.map((g, i) => chain(g, joints[i])), joints);

// The parts that state() always places together (one transform each set:
// the frame, the plate, each leg body, each gearbox pulley group), as
// [{key, ids}]; a part in a leg body and a pulley group turns with the pulley.
export function rigidSets(rig) {
  const of = new Map();
  for (const id of rig.frame) of.set(id, 'frame');
  for (const id of rig.platform.ids) of.set(id, 'platform');
  rig.legs.forEach((g, i) => rig.bodies.forEach((b) => { for (const id of g.bodies[b]) of.set(id, `leg_${i}/${b}`); }));
  rig.legs.forEach((g, i) => g.drive?.groups.forEach(({ ids }, k) => { for (const id of ids) of.set(id, `leg_${i}/drive_${k}`); }));
  const sets = new Map();
  for (const [id, key] of of) { if (!sets.has(key)) sets.set(key, []); sets.get(key).push(id); }
  return [...sets].map(([key, ids]) => ({ key, ids }));
}

// The plate and its mounts at `pose`, no joints needed: the plate is
// poseT(pose)·home and mount i, bolted to it, poseT(pose)·M_i (rig.json
// legs[i].mount: from its CAD placement to pose 0), as space/platform.py
// Placement puts them at a solved pose (the control page's slider ghost draws
// these at once, the legs when the host answers: control/ghost.js).
export function bolted(rig, pose) {
  const Tp = poseT(pose, rig.platform.center);
  return { plate: compose(Tp, T(rig.platform.home)), mounts: rig.legs.map((g) => compose(Tp, T(g.mount))) };
}

// The CAD file as-is: every part where it was modeled (mounts unbolted).
export const cadState = (rig) => state(rig, T_ID, rig.legs.map(() => rig.bodies.map(() => T_ID)),
  rig.legs.map(() => rig.chain.map(() => 0)));
