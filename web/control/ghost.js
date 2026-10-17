// The target pose as a translucent second machine: every part that moves
// with the platform (plate, mounts, legs; not the frame or the gearbox
// internals), one see-through material in the --stage-ghost token color, no
// shadows, its own IK. The real model shows where the simulated platform is;
// the ghost shows where it is told to go. One mesh per rigid body (the plate,
// each leg's crank … mount: 37 draw calls instead of 145), since the parts of
// a body always share one placement (placement.js).
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { makePlatform } from '../kin/platform.js';
import { poseState } from '../kin/placement.js';

const OPACITY = 0.28;
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function makeGhost(app) {
  const { v, rig, parts } = app, { THREE } = v;
  const bodies = [rig.platform.ids, ...rig.legs.flatMap((g) => rig.bodies.map((b) => g.bodies[b]))];
  // the parts' geometry (CAD coordinates) merged: position and normal only
  const merged = (ids) => mergeGeometries(ids.map((id) => {
    const src = parts.byId.get(id).geometry, g = new THREE.BufferGeometry();
    g.setAttribute('position', src.attributes.position);
    if (src.attributes.normal) g.setAttribute('normal', src.attributes.normal);
    else g.computeVertexNormals();
    g.setIndex(src.index ?? [...Array(src.attributes.position.count).keys()]);
    return g;
  }));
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
  const plat = makePlatform(rig);

  // Put the ghost at a pose; returns the IK result (unchanged if unreachable).
  function setPose(pose) {
    const r = plat.solve(pose);
    if (r.ok) {
      const { place } = poseState(rig, r);
      for (const m of meshes) {
        const { R, t } = place.get(m.userData.first);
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
