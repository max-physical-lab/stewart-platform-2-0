// The target pose as a ghost (hwc/control/ghost.js): every part that moves with the platform (plate, mounts, legs; not the frame or
// the gearbox internals). What to show is decided elsewhere, and there is no IK here (CLAUDE.md rule 6).
//   show({plate, legs}): the plate and its bolted mounts at a pose
//     (placement.js bolted: a function of the pose alone), the legs (crank …
//     fork) on the host's joints, or none (null). The Target sliders' ghost
//     (hwc/web/control/target.js decides what: the legs the host answered, or the
//     last that closed while a sure pose is being asked, or none).
//   place(pose, joints): the host's target with its joints (frames'
//     host.targetJoints, a run's setpoint_joints); the same again draws nothing.
// Options make another one (the replay page's comparison run, web/replay/main.js): its
// own color token, scene name (name, name-legs) and draw order; the defaults are the target ghost's.
// One mesh per rigid body (the plate, each leg's crank … mount: 37 draw calls
// instead of 145), since the parts of a body share one placement (checked
// when the ghost is built).
import { ghostBodies } from 'hwc/control/ghost.js';
import { bolted, chain, jointState } from '../shared/kin/placement.js';
import { JOINTS_PER_LEG, POSE_DOF } from './common.js';

export function makeGhost(app, options) {
  const { v, rig, parts } = app;
  const MOUNT = rig.bodies.length - 1; // the last chain body, bolted to the plate
  if (rig.bodies[MOUNT] !== 'mount')
    throw new Error(`ghost: the chain's last body is ${rig.bodies[MOUNT]}, not the mount`);
  const bodies = [{ ids: rig.platform.ids }, ...rig.legs.flatMap((g, i) => rig.bodies.map((b, k) =>
    ({ ids: g.bodies[b], group: k < MOUNT ? 'legs' : undefined, i, k })))]; // legs: crank … fork, the host's joints
  // a body drawn as one mesh must move as one: every part on its first part's placement
  const { place: home } = jointState(rig, new Array(POSE_DOF).fill(0), rig.legs.map(() => new Array(JOINTS_PER_LEG).fill(0)));
  for (const { ids } of bodies) {
    const odd = ids.find((id) => home.get(id) !== home.get(ids[0]));
    if (odd !== undefined)
      throw new Error(`ghost: part ${odd} does not move with part ${ids[0]}`);
  }
  const ghost = ghostBodies(v, parts, bodies, options);
  const mesh = (i, k) => 1 + i * rig.bodies.length + k; // the index in bodies of leg i's chain body k

  function drawPlate(pose) {
    const b = bolted(rig, pose);
    ghost.put(0, b.plate);
    b.mounts.forEach((T, i) => ghost.put(mesh(i, MOUNT), T));
  }
  const drawLegs = (joints) => rig.legs.forEach((g, i) => chain(g, joints[i]).forEach((T, k) => {
    if (k < MOUNT)
      ghost.put(mesh(i, k), T);
  }));
  const same = (a, b) => !!a && b.length === a.length && b.every((x, k) => x === a[k]);

  function show({ plate, legs: joints }) {
    placed = null;
    drawPlate(plate);
    if (joints)
      drawLegs(joints);
    ghost.groups.legs.visible = !!joints;
    v.render();
  }
  // The host's target with its joints (6×6 rad; null: it does not close, the
  // ghost stays). Every frame of a still target sends the same: nothing redrawn.
  let placed = null;
  function place(pose, joints) {
    if (!joints || (placed && same(placed.pose, pose) && joints.every((q, i) => same(placed.joints[i], q))))
      return;
    show({ plate: pose, legs: joints });
    placed = { pose: [...pose], joints };
  }

  return { show, place, visible: ghost.visible, shown: ghost.shown };
}
