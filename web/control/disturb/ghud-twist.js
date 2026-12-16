// The twist's curved arrow around the plate: a torus arc at ARC_SHARE of the plate's radius from angle a0 (in the plate's frame),
// sweeping `sweep` (signed), with a cone at its tip. Its geometry is rebuilt only when the sweep moves by TURN_STEP (half a
// degree); its position and turn always follow.
import { token } from 'hwc/shared/tokens.js';
import { RAD_PER_DEG } from '../../shared/units.js';
import { TARGETS } from './gtarget.js';
import { hide, mat } from './ghud-base.js';

const ARC_SHARE = 0.94; // the twist's arc radius, of the plate's radius (rig JSON)
const TURN_STEP = 0.5 * RAD_PER_DEG; // a twist's arc is rebuilt only when its sweep moves this much (rad)

// THREE; loads (plateNormal, onTop); radius (mm); v.render(); returns {objects, set(a0, sweep), clear()}
export function makeTwist(THREE, loads, radius, v) {
  const up = new THREE.Vector3(0, 0, 1);
  const arc = new THREE.Group(), arcM = new THREE.Mesh(new THREE.BufferGeometry(), mat(THREE, 0.9)), tip = new THREE.Mesh(new THREE.ConeGeometry(7, 18, 16), mat(THREE, 0.95));
  arc.add(arcM, tip);
  hide(arc);
  hide(arcM);
  hide(tip);
  let arcSweep = null; // the sweep the arc's geometry was built for (null: not built yet)
  return {
    objects: [arc],
    set(a0, sweep) {
      const R = radius * ARC_SHARE, L = Math.min(1.9 * Math.PI, Math.max(0.25, Math.abs(sweep) * 1.3)), s = Math.sign(sweep) || 1;
      if (arcSweep === null || Math.abs(L - arcSweep) >= TURN_STEP) {
        arcM.geometry.dispose();
        arcM.geometry = new THREE.TorusGeometry(R, 2.6, 8, 64, L);
        arcSweep = L;
      }
      const a = s > 0 ? L : 0;
      tip.position.set(R * Math.cos(a), R * Math.sin(a), 0);
      tip.rotation.z = a + (s > 0 ? 0 : Math.PI);
      arc.position.copy(loads.onTop([0, 0]).addScaledVector(loads.plateNormal(), 1.5));
      arc.quaternion.setFromUnitVectors(up, loads.plateNormal());
      arc.rotateZ(s > 0 ? a0 : a0 - L); // about the plate's normal, from its orientation
      for (const m of [arcM, tip])
        m.material.color.set(token(TARGETS.spin.color));
      arc.visible = arcM.visible = tip.visible = true;
      v.render();
    },
    clear() {
      arc.visible = arcM.visible = tip.visible = false;
      arcSweep = null;
      v.render();
    },
  };
}
