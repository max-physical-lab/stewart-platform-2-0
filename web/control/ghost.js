// The target pose as a translucent second machine: clones of every part that
// moves with the platform (plate, mounts, legs; not the frame or the gearbox
// internals) sharing the real meshes' geometry, one see-through material in
// the --stage-ghost token color, no shadows, its own IK. The real model
// shows where the simulated platform is; the ghost shows where it is told to go.
import { makePlatform } from '../kin/platform.js';
import { poseState } from '../kin/placement.js';

const OPACITY = 0.28;
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function makeGhost(app) {
  const { v, rig, parts } = app, { THREE } = v;
  const ids = new Set([...rig.platform.ids, ...rig.legs.flatMap((g) => rig.bodies.flatMap((b) => g.bodies[b]))]);
  const material = new THREE.MeshStandardMaterial({ color: token('--stage-ghost') || '#9ccdf2',
    transparent: true, opacity: OPACITY, depthWrite: false, roughness: 0.4, metalness: 0 });
  const root = new THREE.Group();
  root.name = 'ghost';
  const byId = new Map();
  for (const id of ids) {
    const m = new THREE.Mesh(parts.byId.get(id).geometry, material);
    m.matrixAutoUpdate = false;
    m.renderOrder = 2; // after the opaque model
    byId.set(id, m);
    root.add(m);
  }
  v.scene.add(root);
  v.stage.watchTheme(() => { material.color.set(token('--stage-ghost') || '#9ccdf2'); v.render(); });
  const plat = makePlatform(rig);

  // Put the ghost at a pose; returns the IK result (unchanged if unreachable).
  function setPose(pose) {
    const r = plat.solve(pose);
    if (r.ok) {
      for (const [id, { R, t }] of poseState(rig, r).place) {
        const m = byId.get(id);
        if (!m) continue;
        m.matrix.set(R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);
        m.matrixWorldNeedsUpdate = true;
      }
    }
    v.render();
    return { ok: r.ok, crankDeg: r.crankDeg, failed: r.legs.flatMap((l, i) => (l.ok ? [] : [i])) };
  }

  const show = (on) => { root.visible = on; v.render(); };
  return { setPose, show, visible: () => root.visible };
}
