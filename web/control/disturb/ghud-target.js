// The lit target (what the cursor is over, or what the action grabs): the plate's disc and its rim, or the ball's orb; each in its
// target's colour (TARGETS, the tokens). The plate's marks lie on the plate's top (loads.onTop).
import { token } from 'hwc/shared/tokens.js';
import { TARGETS } from './gtarget.js';
import { hide, mat } from './ghud-base.js';

// v: the viewer (v.render: a change of the lit target repaints it); THREE; loads (draw.js: plateNormal, onTop); radius (mm);
// ball() ({pos, radius} | null)
export function makeTargets(v, loads, radius, { ball }) {
  const { THREE } = v;
  const up = new THREE.Vector3(0, 0, 1);
  const disc = hide(new THREE.Mesh(new THREE.CircleGeometry(radius, 64), mat(THREE, 0.18)));
  const rim = hide(new THREE.Mesh(new THREE.RingGeometry(radius - 4, radius, 96), mat(THREE, 0.95)));
  const orb = hide(new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16), mat(THREE, 0.35)));
  const normal = () => loads.plateNormal();
  let lit = null;

  const paint = () => {
    const c = token(lit ? TARGETS[lit].color : '--accent');
    for (const m of [disc, rim, orb])
      m.material.color.set(c);
  };

  return {
    objects: [disc, rim, orb],
    paint,
    // the thing lit: plate | spin | ball | null (the plate's marks are placed on its top)
    hover(k) {
      if (k === lit)
        return;
      lit = k;
      disc.visible = rim.visible = k === 'plate' || k === 'spin';
      orb.visible = k === 'ball';
      if (k)
        paint();
      if (disc.visible)
        for (const o of [disc, rim]) {
        o.position.copy(loads.onTop([0, 0]).addScaledVector(normal(), 0.6));
        o.quaternion.setFromUnitVectors(up, normal());
      }
      if (k === 'ball' && ball()) {
        const b = ball();
        orb.position.set(...b.pos);
        orb.scale.setScalar(b.radius * 1.2);
      }
      v.render();
    },
  };
}
