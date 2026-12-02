// The lit target (what the cursor is over): the plate's disc and its rim, the rim's twist band, the ball's orb, and the table's
// frame meshes glowing; each in its target's colour (TARGETS, the tokens). The plate's marks lie on the plate's top (loads.onTop).
import { token } from 'hwc/shared/tokens.js';
import { RIM_FRAC } from './gpick.js';
import { TARGETS } from './gtarget.js';
import { hide, mat } from './ghud-base.js';

// v: the viewer (v.render: a change of the lit target repaints it); THREE; loads (draw.js: plateNormal, onTop); radius (mm); parts
// (app.parts: the table's frame); ball() ({pos, radius} | null)
export function makeTargets(v, loads, radius, { parts, ball }) {
  const { THREE } = v;
  const up = new THREE.Vector3(0, 0, 1);
  const disc = hide(new THREE.Mesh(new THREE.CircleGeometry(radius, 64), mat(THREE, 0.18)));
  const rim = hide(new THREE.Mesh(new THREE.RingGeometry(radius - 4, radius, 96), mat(THREE, 0.95)));
  const band = hide(new THREE.Mesh(new THREE.RingGeometry(RIM_FRAC * radius, radius, 96), mat(THREE, 0.4))); // the twist's zone
  const orb = hide(new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16), mat(THREE, 0.35)));
  const plate = [disc, rim, band];
  const normal = () => loads.plateNormal();
  const aboveTop = (xy, lift = 0.6) => loads.onTop(xy).addScaledVector(normal(), lift);
  let lit = null, tint = [];

  const frame = () => { // the table's meshes
    const out = [];
    parts.root.traverse((o) => { if (o.isMesh && o.userData.name?.startsWith('frame/') && o.material?.emissive) out.push(o); });
    return out;
  };
  function glow(on, c) { // the table's own parts lit (and put back)
    if (!on) { for (const [m, e, i] of tint) { m.material.emissive.copy(e); m.material.emissiveIntensity = i; } tint = []; return; }
    if (tint.length) return;
    tint = frame().map((m) => [m, m.material.emissive.clone(), m.material.emissiveIntensity]);
    for (const [m] of tint) { m.material.emissive.set(c); m.material.emissiveIntensity = 0.35; }
  }
  const paint = () => {
    const c = token(lit ? TARGETS[lit].color : '--accent');
    for (const m of [disc, rim, band, orb]) m.material.color.set(c);
    if (lit === 'table') { glow(false); glow(true, c); }
  };

  return {
    objects: [disc, rim, band, orb],
    paint,
    // the thing under the cursor lit: plate | rim | ball | table | null (the plate's marks are placed on its top)
    hover(k) {
      if (k === lit) return;
      lit = k;
      disc.visible = k === 'plate';
      rim.visible = k === 'plate' || k === 'rim';
      band.visible = k === 'rim';
      orb.visible = k === 'ball';
      if (k !== 'table') glow(false);
      if (k) paint();
      if (k === 'plate' || k === 'rim') for (const o of plate) { o.position.copy(aboveTop([0, 0])); o.quaternion.setFromUnitVectors(up, normal()); }
      if (k === 'ball' && ball()) { const b = ball(); orb.position.set(...b.pos); orb.scale.setScalar(b.radius * 1.2); }
      v.render();
    },
    dispose() { glow(false); },
  };
}
