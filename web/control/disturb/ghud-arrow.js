// The drag's arrow: a shaft and a head from the press P to the cursor's projection Q on the plate's plane (world), `thick` mm wide,
// red at the cap, a dim ghost when it only shows a direction. Its colour is the target's (TARGETS).
import { token } from 'hwc/shared/tokens.js';
import { TARGETS } from './gtarget.js';
import { hide, mat, vecOf } from './ghud-base.js';

// THREE; v.render(); returns {objects, set(P, Q, name, opts), clear()}
export function makeArrow(THREE, v) {
  const Y = new THREE.Vector3(0, 1, 0);
  const shaft = hide(new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 16), mat(THREE, 0.9)));
  const head = hide(new THREE.Mesh(new THREE.ConeGeometry(1, 1, 24), mat(THREE, 0.9)));
  const arrow = new THREE.Group();
  arrow.add(shaft, head);
  hide(arrow);
  return {
    objects: [arrow],
    // from P to Q (world), `thick` mm wide; red at the cap; ghost: a dim arrow that only shows the direction; null (or Q at P) hides it
    set(P, Q, name = 'plate', { thick = 5, red = false, ghost = false } = {}) {
      const a = P && Q ? vecOf(THREE, P) : null, b = a && vecOf(THREE, Q), d = b && b.clone().sub(a), len = d?.length() ?? 0;
      if (!(len > 1e-6)) {
        arrow.visible = false;
        v.render();
        return;
      }
      const dir = d.normalize(), headLen = Math.min(18, 0.4 * len);
      arrow.position.copy(a);
      arrow.quaternion.setFromUnitVectors(Y, dir); // the meshes point up the group's y
      shaft.scale.set(thick / 2, len - headLen, thick / 2);
      shaft.position.set(0, (len - headLen) / 2, 0);
      head.scale.set(thick * 1.6, headLen, thick * 1.6);
      head.position.set(0, len - headLen / 2, 0);
      for (const m of [shaft.material, head.material]) {
        m.color.set(token(red ? '--red' : TARGETS[name].color));
        m.opacity = ghost ? 0.35 : 0.9;
      }
      arrow.visible = shaft.visible = head.visible = true;
      v.render();
    },
    clear() {
      this.set(null, null);
    },
  };
}
