// Bind rig.json bodies to meshes and drive them from the kinematics.
import { makePlatform } from './kin/platform.js';

export function attachRig(viewer, rig) {
  const { THREE, parts } = viewer;
  const plat = makePlatform(rig);
  const meshes = (ids) => ids.map((id) => {
    const m = parts.get(id);
    if (!m) throw new Error(`rig part missing from model: ${id}`);
    m.matrixAutoUpdate = false; // we own the world placement
    return m;
  });
  const platformMeshes = meshes(rig.platform.ids);
  // Mounts ride with the platform; the remaining five bodies follow joints.
  const legBodies = rig.legs.map((g) =>
    rig.bodies.slice(0, 5).map((b) => meshes(g.bodies[b])));

  const m4 = new THREE.Matrix4();
  const toM4 = ({ R, t }) => m4.clone().set(
    R[0], R[1], R[2], t[0], R[3], R[4], R[5], t[1], R[6], R[7], R[8], t[2], 0, 0, 0, 1);
  const place = (ms, T) => {
    const M = toM4(T);
    for (const m of ms) { m.matrix.copy(M); m.matrixWorldNeedsUpdate = true; }
  };

  let last = null;
  function setPose(pose) {
    const r = plat.solve(pose);
    if (r.ok) {
      place(platformMeshes, r.Tp);
      r.legs.forEach((leg, i) => legBodies[i].forEach((ms, k) => place(ms, leg.bodies[k])));
      viewer.render();
    }
    last = { pose: [...pose], ...r };
    return {
      ok: r.ok,
      crankDeg: r.crankDeg.map((x) => +x.toFixed(3)),
      failed: r.legs.flatMap((l, i) => (l.ok ? [] : [i])),
    };
  }

  return { setPose, platform: plat, last: () => last };
}
