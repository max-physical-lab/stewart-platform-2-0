// Bind rig.json bodies to meshes and draw them where the host says: a pose
// with its joint vector (frames, recorded runs), or a pose the host solves
// for (setPose: POST /api/place, host/place.py). No IK here (CLAUDE.md rule
// 6; the one left in the browser is the control page's slider preview,
// control/ghost.js): the forward chain is composed from the joints
// (kin/placement.js jointState).
import { jointState, rigidSets } from './kin/placement.js';
import { batchModel } from './batch.js';
import { ask } from './inspect.js';

const DEG = 180 / Math.PI;

export function attachRig(viewer, byId, rig) {
  for (const m of byId.values()) m.matrixAutoUpdate = false; // parents are identity
  // a rigid set's alike parts drawn as one mesh, checked before every draw (batch.js)
  const batches = batchModel(viewer.THREE, byId, rigidSets(rig));
  viewer.addPass(batches.sync, true);
  viewer.warm(); // the model is complete: its shaders compile while the page loads on

  const put = (m, { R, t }) => {
    m.matrix.set(R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2],
      0, 0, 0, 1);
    m.matrixWorldNeedsUpdate = true;
  };

  // Put every mesh where `state` (placement.js) says.
  function applyState(state) {
    for (const [id, T] of state.place) {
      const m = byId.get(id);
      if (!m) throw new Error(`rig part missing from model: ${id}`);
      put(m, T);
    }
    viewer.moved(); // shadows follow
    viewer.render();
  }

  // The machine at `pose` with its joints (6×6 rad, the host's): drawn as it is.
  let last = null, asked = 0; // last: {pose, joints} drawn, where the next setPose walks from
  function draw(pose, joints) {
    applyState(jointState(rig, pose, joints));
    last = { pose: [...pose], joints };
  }
  const place = (pose, joints) => { asked++; draw(pose, joints); }; // an answer still out is for another pose

  // Pose -> the host's IK from the last drawn (its branch: host/place.py
  // `from`; if the way from there fails, from pose 0, as the host's report
  // solves it), drawn if it closes. Resolves { ok, crankDeg, failed, why };
  // an answer overtaken by a later setPose or place is not drawn (stale: true).
  async function setPose(pose) {
    const my = ++asked, from = last;
    let r = await ask('place', from ? { pose, from } : { pose });
    if (!r.ok && from) r = await ask('place', { pose });
    const stale = my !== asked;
    if (r.ok && !stale) draw(pose, r.joints);
    const shown = r.ok || !from ? r.joints : from.joints; // unreachable: the cranks as drawn
    return { ok: r.ok, crankDeg: shown.map((q) => +(q[0] * DEG).toFixed(3)), failed: r.failed, why: r.why,
      ...(stale ? { stale } : {}) };
  }

  return { setPose, place, applyState, last: () => last, batches };
}
