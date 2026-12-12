// Where every part is, for this machine: part id -> {R,t} at a pose and a joint vector the host solved (frames,
// /api/place, recorded runs: host/served/realframe.py, host/rules/place.py). The pages compose the forward chain (no IK in the
// browser, CLAUDE.md rule 6) with hwc's tree FK (hwc/web/shared/kin/fk.js) over rig JSON read as a robot by hwc's v1
// adapter (hwc/web/shared/kin/rigv1.js): the plate (the base, euler6 about rig.platform.center), each leg a chain of 6 bodies,
// gearbox pulleys (rig.legs[i].drive) turning at gain × the crank. What is Stewart's stays here: the plate with its
// bolted mounts from the pose alone (`bolted`), and one leg's chain (`chain`, the slider ghost's).
import { compose, poseT, screw, T_ID, unit } from 'hwc/shared/kin/math.js';
import { placeParts, rigidSets as setsOf } from 'hwc/shared/kin/fk.js';
import { fromRigV1 } from 'hwc/shared/kin/rigv1.js';

/** @param {{ R: number[][], t: number[] }} p */
const T = ({ R, t }) => ({ R: R.flat(), t });

// One leg as a 6R serial chain in product-of-exponentials form: body k
// (crank … mount) moves by T_k(q) = screw(J1,q1)·…·screw(Jk,qk), the joint
// axes rig JSON's (home world coordinates), so meshes exported there are
// placed by T_k directly (space/legkin.py Legs.forward).
/**
 * @param {{ joints: { point: number[], dir: number[] }[] }} leg
 * @param {number[]} q
 */
export function chain(leg, q) {
  /** @type {Array<ReturnType<typeof compose>>} */
  const out = [];
  let Tk = T_ID;
  leg.joints.forEach((j, k) => { Tk = compose(Tk, screw(j.point, unit(j.dir), q[k])); out.push(Tk); });
  return out;
}

// The plate at `pose` ([x,y,z mm, roll,pitch,yaw deg] about pose 0), every
// leg at its joint vector (joints: 6×6 rad, [leg][A, Rc, R1, Rr, R2, R3]):
// each body on its own chain, the mount too (where it meets the plate is the
// host's answer: a simulated machine's loops are as compliant as they are).
// Returns hwc's placement: { place: Map(id -> {R, t}), bodies, delta }.
/** @param {any} rig @param {number[]} pose @param {number[][]} joints */
export const jointState = (rig, pose, joints) => placeParts(fromRigV1(rig), joints.flat(), { pose });

// The parts that jointState always places together (one transform each set), as [{key, ids}].
/** @param {any} rig */
export const rigidSets = (rig) => setsOf(fromRigV1(rig));

// The plate and its mounts at `pose`, no joints needed: the plate is
// poseT(pose)·home and mount i, bolted to it, poseT(pose)·M_i (rig JSON
// legs[i].mount: from its CAD placement to pose 0), as space/tracked_platform.py
// Placement puts them at a solved pose (the control page's slider ghost draws
// these at once, the legs when the host answers: web/control/ghost.js).
/** @param {any} rig @param {number[]} pose */
export function bolted(rig, pose) {
  const Tp = poseT(pose, rig.platform.center);
  return { plate: compose(Tp, T(rig.platform.zero_placement ?? rig.platform.home)), mounts: rig.legs.map((/** @type {any} */ g) => compose(Tp, T(g.mount))) };
}
