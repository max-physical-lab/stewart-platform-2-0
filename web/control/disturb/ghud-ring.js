// The hit's charge ring around the press: a flat ring on the surface at the press, its sweep filled as a share of the turn
// (drawRange: six indices a segment, so the sweep moves without a rebuild), red when full. Its colour is the target's (TARGETS).
import { token } from 'hwc/shared/tokens.js';
import { TARGETS } from './gtarget.js';
import { hide, mat, vecOf } from './ghud-base.js';

const RING = { inner: 12, outer: 19, seg: 48 }; // the charge ring, mm and segments

// THREE; v.render(); returns {objects, set(at, n, sweep, full, name), clear()}
export function makeRing(THREE, v) {
  const up = new THREE.Vector3(0, 0, 1);
  const geo = new THREE.RingGeometry(RING.inner, RING.outer, RING.seg, 1, Math.PI / 2, 2 * Math.PI); // once: drawRange shows the sweep
  const m = hide(new THREE.Mesh(geo, mat(THREE, 0.95)));
  return {
    objects: [m],
    // the ring at the press (world `at`, surface normal n): sweep (rad) filled, red when full; a null `at` hides it
    set(at, n, sweep, full, name = 'plate') {
      if (!at) {
        m.visible = false;
        v.render();
        return;
      }
      const frac = Math.min(1, Math.max(0.02, sweep / (2 * Math.PI)));
      geo.setDrawRange(0, 6 * Math.round(RING.seg * frac));
      m.material.color.set(token(full ? '--red' : TARGETS[name].color));
      m.position.copy(vecOf(THREE, at)).addScaledVector(vecOf(THREE, n), 1.2);
      m.quaternion.setFromUnitVectors(up, vecOf(THREE, n));
      m.visible = true;
      v.render();
    },
    clear() {
      this.set(null);
    },
  };
}
