// The Both view (user 11-30: the real machine and the simulation side by side in one room, one console): the shadow simulator
// (host/shadow/, web/control/compare/shadow.js) drawn as a whole second machine standing beside the real one. Its fixed parts are the real
// model's own meshes copied (same geometry, same materials: no second load); its moving bodies a solid ghost (ghost.js) in the
// shadow's colour, placed by each frame's shadow block. It stands to the left of the real machine as the page first looks at it, one
// machine's width plus GAP away, and the view's centre and distance widen to hold both. A pure renderer: no IK (CLAUDE.md rule 6).
// The target ghost is the intent (user 11-30): one host, one target, so both machines show the same one: `intent` draws the page's
// target ghost again in the copy's place, every call mirrored (the same pose and joints, the same visibility).
import { makeGhost } from '../ghost.js';

export const GAP = 0.1; // of the machine's width, between the two (user 11-30: closer than 0.3)
export const WIDEN = 1.6; // the home view's distance, × (two machines and the gap in the same frame)

/** @param {object} app the page's app ({v, rig, parts}) -> {ghost, intent, offset: THREE.Vector3 (mm, where the copy stands from the real one)} */
export function twinBeside(app, { build = makeGhost } = {}) {
  const { v, rig, parts } = app, { THREE } = v;
  const moving = new Set([...rig.platform.ids, ...rig.legs.flatMap((g) => rig.bodies.flatMap((b) => g.bodies[b]))]);
  const group = new THREE.Group(), box = new THREE.Box3();
  group.name = 'simtwin';
  for (const [id, m] of parts.byId) {
    if (moving.has(id)) continue; // the ghost draws those, where the shadow says
    m.updateWorldMatrix(true, false);
    const c = new THREE.Mesh(m.geometry, m.material);
    c.matrixAutoUpdate = false;
    c.matrix.copy(m.matrixWorld);
    group.add(c);
    box.expandByObject(m);
  }
  // the camera's left, level (z up): the copy stands there, the real machine where it was
  const d = v.camera.position.clone().sub(v.target), right = new THREE.Vector3(-d.y, d.x, 0).normalize();
  const size = box.getSize(new THREE.Vector3()), width = Math.abs(size.x * right.x) + Math.abs(size.y * right.y);
  const offset = right.multiplyScalar(-width * (1 + GAP));
  group.position.copy(offset);
  v.scene.add(group);
  const ghost = build(app, { token: '--stage-simghost', solid: true, name: 'simtwin-body', order: 1, parent: group });
  ghost.visible(false); // until the shadow's first block
  /** the page's target ghost (ghost.js) -> the same calls on it and on a copy beside it: one intent, drawn on both machines */
  const intent = (own) => {
    const copy = build(app, { parent: group, name: 'simtwin-target' });
    const both = (k) => (...a) => { copy[k](...a); return own[k](...a); };
    return { show: both('show'), place: both('place'), visible: both('visible'), alpha: both('alpha'), shown: own.shown };
  };
  return { ghost, intent, offset };
}

/** Before the orbit is made (hwc hwc/web/operator/camera.js keeps its home from then): the view's centre between the two, farther back */
export function widenView(v, offset) {
  v.target.addScaledVector(offset, 0.5);
  v.homeView[2] *= WIDEN;
  v.view(v.homeView[0], v.homeView[1], v.homeView[2], v.target.toArray());
}
