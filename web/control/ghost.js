// The target pose as a translucent second machine: every part that moves
// with the platform (plate, mounts, legs; not the frame or the gearbox
// internals), one see-through material in the --stage-ghost token color, no
// shadows. The real model shows where the simulated platform is; the ghost
// shows where it is told to go. A pure renderer: what to show is decided
// elsewhere, and there is no IK here (CLAUDE.md rule 6).
//   show({plate, legs}): the plate and its bolted mounts at a pose
//     (placement.js bolted: a function of the pose alone), the legs (crank …
//     fork) on the host's joints, or none (null). The Target sliders' ghost
//     (control/target.js decides what: the legs the host answered, or the
//     last that closed while a sure pose is being asked, or none).
//   place(pose, joints): the host's target with its joints (frames'
//     host.targetJoints, a run's setpoint_joints); the same again draws nothing.
// Options make another one (the shadow simulator's): its
// own color token, opacity, scene name (name, name-legs) and draw order; the
// defaults are the target ghost's. solid: opaque (the Both view's machine
// beside the real one, compare/twin.js); parent: the group it is drawn in
// (default the scene: a parent's placement moves the whole copy).
// One mesh per rigid body (the plate, each leg's crank … mount: 37 draw calls
// instead of 145), since the parts of a body share one placement (checked
// when the ghost is built).
import { token } from 'hwc/shared/tokens.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { simplifyGeometry } from 'hwc/shared/simplify.js';
import { bolted, chain, jointState } from '../shared/kin/placement.js';
import { JOINTS_PER_LEG, POSE_DOF } from './common.js';

const OPACITY = 0.28;
const COARSE = 0.012; // a faint copy needs no detail: each body's merged geometry simplified within this bound (of the body's extent)

export function makeGhost(app, { token: tok = '--stage-ghost', opacity = OPACITY, name = 'ghost', order = 2, solid = false, parent = null } = {}) {
  const { v, rig, parts } = app, { THREE } = v;
  const MOUNT = rig.bodies.length - 1; // the last chain body, bolted to the plate
  if (rig.bodies[MOUNT] !== 'mount') throw new Error(`ghost: the chain's last body is ${rig.bodies[MOUNT]}, not the mount`);
  const bodies = [{ ids: rig.platform.ids }, ...rig.legs.flatMap((g, i) => rig.bodies.map((b, k) => ({ ids: g.bodies[b], i, k })))];
  // the parts' geometry (CAD coordinates) merged: position, normal, index
  const merged = (ids) => {
    const g = mergeGeometries(ids.map((id) => {
      const src = parts.byId.get(id).geometry, out = new THREE.BufferGeometry();
      if (!src.index || !src.attributes.normal) throw new Error(`ghost: part ${id} has no index or normals`);
      out.setAttribute('position', src.attributes.position);
      out.setAttribute('normal', src.attributes.normal);
      return out.setIndex(src.index);
    }));
    if (!g) throw new Error(`ghost: parts ${ids} cannot be merged`);
    return v.simplifier ? simplifyGeometry(v.simplifier, THREE, g, { error: COARSE }) : g; // no library (offline): as built
  };
  // a body drawn as one mesh must move as one: every part on its first part's placement
  const { place: home } = jointState(rig, new Array(POSE_DOF).fill(0), rig.legs.map(() => new Array(JOINTS_PER_LEG).fill(0)));
  for (const { ids } of bodies) {
    const odd = ids.find((id) => home.get(id) !== home.get(ids[0]));
    if (odd !== undefined) throw new Error(`ghost: part ${odd} does not move with part ${ids[0]}`);
  }
  const material = new THREE.MeshStandardMaterial({ color: token(tok) || '#9ccdf2', roughness: 0.4, metalness: 0,
    ...(solid ? {} : { transparent: true, opacity, depthWrite: false }) });
  const root = new THREE.Group(), legs = new THREE.Group(); // legs: crank … fork, the host's joints
  root.name = name;
  legs.name = `${name}-legs`;
  root.add(legs);
  let plate = null;
  const mounts = [], links = []; // links[i][k]: leg i's chain body k < MOUNT
  for (const b of bodies) {
    const m = new THREE.Mesh(merged(b.ids), material);
    m.matrixAutoUpdate = false;
    m.renderOrder = order; // after the opaque model
    if (b.i === undefined) plate = m;
    else if (b.k === MOUNT) mounts[b.i] = m;
    else (links[b.i] ??= [])[b.k] = m;
    (b.i === undefined || b.k === MOUNT ? root : legs).add(m);
  }
  (parent ?? v.scene).add(root);
  v.stage.watchTheme(() => { material.color.set(token(tok) || '#9ccdf2'); v.render(); });

  const put = (m, { R, t }) => {
    m.matrix.set(R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);
    m.matrixWorldNeedsUpdate = true;
  };
  function drawPlate(pose) {
    const b = bolted(rig, pose);
    put(plate, b.plate);
    b.mounts.forEach((T, i) => put(mounts[i], T));
  }
  const drawLegs = (joints) => rig.legs.forEach((g, i) => chain(g, joints[i]).forEach((T, k) => {
    if (k < MOUNT) put(links[i][k], T);
  }));
  const same = (a, b) => !!a && b.length === a.length && b.every((x, k) => x === a[k]);

  function show({ plate, legs: joints }) {
    placed = null;
    drawPlate(plate);
    if (joints) drawLegs(joints);
    legs.visible = !!joints;
    v.render();
  }
  // The host's target with its joints (6×6 rad; null: it does not close, the
  // ghost stays). Every frame of a still target sends the same: nothing redrawn.
  let placed = null;
  function place(pose, joints) {
    if (!joints || (placed && same(placed.pose, pose) && joints.every((q, i) => same(placed.joints[i], q)))) return;
    show({ plate: pose, legs: joints });
    placed = { pose: [...pose], joints };
  }

  const visible = (on) => { root.visible = on; v.render(); };
  const alpha = (a) => { material.opacity = a; v.render(); }; // the ghost's opacity now (the shadow fades while it lags)
  return { show, place, visible, alpha, shown: () => root.visible };
}
