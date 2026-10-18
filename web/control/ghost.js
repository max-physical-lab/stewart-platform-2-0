// The target pose as a translucent second machine: every part that moves
// with the platform (plate, mounts, legs; not the frame or the gearbox
// internals), one see-through material in the --stage-ghost token color, no
// shadows. The real model shows where the simulated platform is; the ghost
// shows where it is told to go: the host's target drawn from the joints the
// host sends (place: frames' host.targetJoints, a run's setpoint_joints), and
// while the user drags the Target sliders a preview by its own closed-form IK
// (setPose: web/kin, pinned to the host's space/ik.py by tests/test_ik_parity.py),
// the one IK left in the browser. Asked of the host instead (web/control/
// ghostlat.js, felix over WiFi), a drag's ghost lagged p50 26–43 ms, p90 71–139 ms,
// spikes to 1.3–3.9 s: past the 50 ms a dragged preview may lag
// (docs/architecture.md). One mesh per rigid body (the plate,
// each leg's crank … mount: 37 draw calls instead of 145), since the parts of
// a body share one placement (placement.js; checked when the ghost is built).
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { makePlatform } from '../kin/platform.js';
import { jointState, poseState } from '../kin/placement.js';

const OPACITY = 0.28;
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function makeGhost(app) {
  const { v, rig, parts } = app, { THREE } = v;
  const bodies = [rig.platform.ids, ...rig.legs.flatMap((g) => rig.bodies.map((b) => g.bodies[b]))];
  let plat = null; // the slider preview's IK, built when first asked (the replay page only places)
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
  for (const ids of bodies) {
    const odd = ids.find((id) => home.get(id) !== home.get(ids[0]));
    if (odd !== undefined) throw new Error(`ghost: part ${odd} does not move with part ${ids[0]}`);
  }
  const material = new THREE.MeshStandardMaterial({ color: token('--stage-ghost') || '#9ccdf2',
    transparent: true, opacity: OPACITY, depthWrite: false, roughness: 0.4, metalness: 0 });
  const root = new THREE.Group();
  root.name = 'ghost';
  const meshes = bodies.map((ids) => {
    const m = new THREE.Mesh(merged(ids), material);
    m.matrixAutoUpdate = false;
    m.renderOrder = 2; // after the opaque model
    m.userData.first = ids[0]; // its placement is the body's
    root.add(m);
    return m;
  });
  v.scene.add(root);
  v.stage.watchTheme(() => { material.color.set(token('--stage-ghost') || '#9ccdf2'); v.render(); });

  function draw({ place }) {
    for (const m of meshes) {
      const { R, t } = place.get(m.userData.first);
      m.matrix.set(R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);
      m.matrixWorldNeedsUpdate = true;
    }
  }
  const same = (a, b) => a && b.length === a.length && b.every((x, k) => x === a[k]);

  // The slider preview: the ghost at a pose by its own IK; returns the IK
  // result (unchanged if unreachable). The same pose again changes nothing.
  let last = null, out = null, held = null; // held: the joints place() last drew
  function setPose(pose) {
    if (held === null && same(last, pose)) return out;
    last = [...pose];
    held = null;
    plat ??= makePlatform(rig);
    let r = plat.solve(pose);
    if (!r.ok) { // the way from the last preview may be what fails (place() drew the host's since): from pose 0
      const kept = plat.save();
      plat.reset();
      const again = plat.solve(pose);
      if (again.ok) r = again; else plat.restore(kept); // none: as it was, the first answer's why
    }
    if (r.ok) draw(poseState(rig, r));
    v.render();
    out = { ok: r.ok, crankDeg: r.crankDeg, failed: r.legs.flatMap((l, i) => (l.ok ? [] : [i])) };
    return out;
  }

  // The host's target with its joints (6×6 rad; null: it does not close, the
  // ghost stays). Every frame of a still target sends the same: nothing redrawn.
  function place(pose, joints) {
    if (!joints || (held && same(last, pose) && joints.every((q, i) => same(held[i], q)))) return;
    last = [...pose];
    held = joints;
    draw(jointState(rig, pose, joints));
    v.render();
  }

  const show = (on) => { root.visible = on; v.render(); };
  return { setPose, place, show, visible: () => root.visible };
}
