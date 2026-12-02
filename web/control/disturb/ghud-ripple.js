// The floor's ripples out from the machine while the table shakes: three rings on the table's floor (z 0.5) that travel with the
// level (0..1) and fade; a frame loop (requestAnimationFrame) runs them until they are stopped. Their colour is the table's (TARGETS).
import { token } from 'hwc/shared/tokens.js';
import { TARGETS } from './gtarget.js';
import { hide } from './ghud-base.js';

// THREE; center: the platform's [x, y]; v.render(); returns {objects, start(level), stop()}
export function makeRipples(THREE, center, v) {
  const ripples = [0, 1, 2].map(() => hide(new THREE.Mesh(new THREE.RingGeometry(0.94, 1, 64), new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.5, depthTest: false, side: THREE.DoubleSide }))));
  let raf = 0, rippling = 0, level = 0;
  return {
    objects: ripples,
    // start: the ripples run from now at level lv (their travel and opacity); a run in progress only takes the new level
    start(lv = 0.5) {
      level = lv;
      if (rippling) return;
      rippling = performance.now();
      const step = (t) => {
        ripples.forEach((r, i) => {
          const k = ((t - rippling) / 1100 + i / 3) % 1;
          r.position.set(center[0], center[1], 0.5);
          r.scale.setScalar(40 + (120 + 260 * level) * k);
          r.material.opacity = (1 - k) * (0.25 + 0.5 * level);
          r.material.color.set(token(TARGETS.table.color));
          r.visible = true;
        });
        v.render();
        raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    },
    // stops the frame loop (the ripples stay as they were)
    cancel() { cancelAnimationFrame(raf); raf = 0; rippling = 0; },
    // stops them and hides them
    stop() {
      this.cancel();
      ripples.forEach((r) => { r.visible = false; });
      v.render();
    },
  };
}
