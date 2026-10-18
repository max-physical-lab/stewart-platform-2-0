// Bind rig.json bodies to meshes and drive them from the kinematics.
import { makePlatform } from './kin/platform.js';
import { poseState, rigidSets } from './kin/placement.js';
import { batchModel } from './batch.js';

export function attachRig(viewer, byId, rig) {
  const plat = makePlatform(rig);
  for (const m of byId.values()) m.matrixAutoUpdate = false; // parents are identity
  // a rigid set's alike parts drawn as one mesh, checked before every draw (batch.js)
  const batches = batchModel(viewer.THREE, byId, rigidSets(rig));
  viewer.addPass(batches.sync, true);
  viewer.warm(); // the model is complete: its shaders compile while the page loads on

  const place = (m, { R, t }) => {
    m.matrix.set(R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2],
      0, 0, 0, 1);
    m.matrixWorldNeedsUpdate = true;
  };

  // Put every mesh where `state` (placement.js) says.
  function applyState(state) {
    for (const [id, T] of state.place) {
      const m = byId.get(id);
      if (!m) throw new Error(`rig part missing from model: ${id}`);
      place(m, T);
    }
    viewer.moved(); // shadows follow
    viewer.render();
  }

  let last = null;
  function setPose(pose) {
    const r = plat.solve(pose);
    if (r.ok) applyState(poseState(rig, r));
    last = { pose: [...pose], ...r };
    return {
      ok: r.ok,
      crankDeg: r.crankDeg.map((x) => +x.toFixed(3)),
      failed: r.legs.flatMap((l, i) => (l.ok ? [] : [i])),
    };
  }

  return { setPose, applyState, platform: plat, last: () => last, batches };
}
