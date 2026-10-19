// The target pose as a translucent second machine: every part that moves
// with the platform (plate, mounts, legs; not the frame or the gearbox
// internals), one see-through material in the --stage-ghost token color, no
// shadows. The real model shows where the simulated platform is; the ghost
// shows where it is told to go. No IK here (CLAUDE.md rule 6): the legs are
// always the host's joints, the forward chain composed (kin/placement.js).
//   place(pose, joints): the host's target with its joints (frames'
//     host.targetJoints, a run's setpoint_joints): all of it at once.
//   setPose(pose, sure): the Target sliders' pose while dragged. The plate and
//     its bolted mounts at once (placement.js bolted: a function of the pose,
//     drawn in the next frame); the legs (crank … fork) when the host answers
//     (POST /api/place, host/place.py, walked from the last answer; paced by
//     pace.js: ≤ 30 Hz, the latest wins, an answer older than one drawn
//     dropped). Until then the legs stay at the last answer if the pose is
//     sure (pose.js: inside the dragged slider's fresh wall, so the host
//     will close it) or the host's own target (adopted): they trail the
//     plate by one answer; else they hide: a plate without legs is a pose
//     nobody has closed yet. A refused pose puts the plate back on the
//     target (the newest pose sure or closed: pose.js keeps it there), and
//     it stays there while later poses are unsure and unanswered (dragging
//     on past the reach does not flicker it); an answer that closes, or a
//     sure pose, moves it again. Resolves the host's
//     answer for this pose ({ok, joints, failed, why}), null if a later pose
//     or place() overtook it before it was answered.
// One mesh per rigid body (the plate, each leg's crank … mount: 37 draw calls
// instead of 145), since the parts of a body share one placement (checked
// when the ghost is built).
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { ask } from '../inspect.js';
import { bolted, chain, jointState } from '../kin/placement.js';
import { makePacer } from './pace.js';

const OPACITY = 0.28;
const TIMEOUT_MS = 5000; // a question (both its tries) the host has not answered by then is given up (the pacer goes on)
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function makeGhost(app) {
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
    return g;
  };
  // a body drawn as one mesh must move as one: every part on its first part's placement
  const { place: home } = jointState(rig, new Array(6).fill(0), rig.legs.map(() => new Array(6).fill(0)));
  for (const { ids } of bodies) {
    const odd = ids.find((id) => home.get(id) !== home.get(ids[0]));
    if (odd !== undefined) throw new Error(`ghost: part ${odd} does not move with part ${ids[0]}`);
  }
  const material = new THREE.MeshStandardMaterial({ color: token('--stage-ghost') || '#9ccdf2',
    transparent: true, opacity: OPACITY, depthWrite: false, roughness: 0.4, metalness: 0 });
  const root = new THREE.Group(), legs = new THREE.Group(); // legs: crank … fork, the host's joints
  root.name = 'ghost';
  legs.name = 'ghost-legs';
  root.add(legs);
  let plate = null;
  const mounts = [], links = []; // links[i][k]: leg i's chain body k < MOUNT
  for (const b of bodies) {
    const m = new THREE.Mesh(merged(b.ids), material);
    m.matrixAutoUpdate = false;
    m.renderOrder = 2; // after the opaque model
    if (b.i === undefined) plate = m;
    else if (b.k === MOUNT) mounts[b.i] = m;
    else (links[b.i] ??= [])[b.k] = m;
    (b.i === undefined || b.k === MOUNT ? root : legs).add(m);
  }
  v.scene.add(root);
  v.stage.watchTheme(() => { material.color.set(token('--stage-ghost') || '#9ccdf2'); v.render(); });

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

  // the slider poses: q = {n, pose, sure, trail, ok (the host's verdict, once answered), done(answer | null)}
  let latest = null, n = 0;
  let lastOk = null; // {pose, joints, n}: the newest answer that closes (the next question's `from`)
  let kept = null; // {pose, n}: the newest pose sure or closed: the target (pose.js good) the ghost goes back to
  let held = false; // the latest pose was refused: the ghost is back on kept until a pose is sure or closes
  const newer = (q, than) => !than || q.n > than.n;
  const settle = (q, a) => { q.ok ??= a ? a.ok : undefined; q.done(a); };
  // held: the legs are the target's if it has closed, trail it while it is asked again, else hide
  const legsShown = () => {
    legs.visible = !latest || (held ? !newer(kept, lastOk) || kept.ok === undefined : (latest.ok ?? latest.trail));
  };
  // From the last answer (its branch); if that way fails, from pose 0 (as rig.js and the host's report).
  async function question(q) {
    const from = lastOk && { pose: lastOk.pose, joints: lastOk.joints }, signal = AbortSignal.timeout(TIMEOUT_MS); // one deadline
    const first = await ask('place', from ? { pose: q.pose, from } : { pose: q.pose }, { signal });
    if (first.ok || !from) return first;
    const again = await ask('place', { pose: q.pose }, { signal });
    return again.ok ? again : first;
  }
  // The latest pose refused or unanswered: the plate back on the target (kept), held there. A target
  // taken as sure but never asked (the pacer replaced it) is asked once more for its legs (until then
  // they trail, as a sure pose's do).
  function back(q) {
    if (kept === q) kept = lastOk; // a sure pose the host refused after all: pose.js goes back to the last closed
    if (!kept) return;
    held = true;
    drawPlate(kept.pose);
    if (newer(kept, lastOk) && !kept.again) {
      kept.again = true;
      latest = kept;
      pacer.want(kept);
    }
  }
  const pacer = makePacer(question, (a, q) => {
    if (a.ok) {
      lastOk = { pose: q.pose, joints: a.joints, n: q.n };
      if (newer(q, kept)) kept = q;
      drawLegs(a.joints);
      if (held) drawPlate(q.pose); // a closed pose, whole
      if (q === latest) held = false;
    } else if (q === latest && !held) back(q); // refused: back on the target (pose.js keeps it)
    settle(q, a);
    legsShown();
    v.render();
  }, { onDrop: (q) => settle(q, null), onError: (e, q) => {
    console.warn(`ghost: /api/place: ${e.message}`);
    if (q !== latest) { settle(q, null); return; }
    if (!held) back(q === kept ? null : q); // no answer is no refusal: a sure target stays
    settle(q, { ok: false, failed: [], why: null, error: e.name === 'TimeoutError' ? 'no answer in time' : e.message });
    legsShown();
    v.render();
  } });

  // trail: the legs may trail the plate until the answer (a sure pose; or the host's own target, adopted)
  function setPose(pose, sure = false, trail = sure) {
    if (latest && same(latest.pose, pose) && (latest.sure || !sure)) return latest.answer; // the same pose again: nothing
    let done;
    const q = { n: ++n, pose: [...pose], sure, trail, answer: new Promise((r) => { done = r; }) };
    q.done = done;
    latest = q;
    if (sure) kept = q;
    if (trail) held = false;
    if (!held) drawPlate(q.pose); // held: further poses past the reach do not flicker it, their answers move it
    legsShown();
    v.render();
    pacer.want(q);
    return q.answer;
  }

  // The host's target with its joints (6×6 rad; null: it does not close, the
  // ghost stays). Every frame of a still target sends the same: nothing redrawn.
  function place(pose, joints) {
    if (!joints || (!latest && same(lastOk?.pose, pose) && joints.every((q, i) => same(lastOk.joints[i], q)))) return;
    pacer.drop(); // a slider answer still out is not drawn over it
    latest = null;
    held = false;
    lastOk = { pose: [...pose], joints, n: ++n };
    kept = lastOk;
    drawPlate(pose);
    drawLegs(joints);
    legsShown();
    v.render();
  }

  const show = (on) => { root.visible = on; v.render(); };
  return { setPose, place, show, visible: () => root.visible };
}
