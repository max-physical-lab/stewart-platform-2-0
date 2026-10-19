// What the hand gestures draw in the 3D view (gesture.js): the thing under the cursor lit in its own colour (the
// plate, its rim, the ball, the table), the hit's charge ring filling around the press, the arrow of a push (longer
// and thicker with the force), the curved arrow of a twist and the ripples of the floor while the table shakes.
// Nothing animates by itself: each call draws once (the gesture drives its own frames while a button is down; the
// ripples own a rAF only while the table is being shaken). The plate's pose comes from draw.js.
import { RIM_FRAC } from './gpick.js';
import { TARGETS } from './gtarget.js';

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const FALLBACK = { '--accent': '#c80', '--red': '#e5484d', '--pose-yaw': '#a77bf3', '--pose-roll': '#e8b23a', '--sky': '#4aa8e0' };
const colour = (name) => token(name) || FALLBACK[name] || '#c80';

// parts: the model's (the table is its frame/ parts); ball(): {pos, radius} | null; center: the platform's [x, y]
export function makeHud(v, loads, radius, { parts, ball, center }) {
  const { THREE } = v, up = new THREE.Vector3(0, 0, 1);
  const group = new THREE.Group();
  group.name = 'gesture-hud';
  v.scene.add(group);
  const mat = (opacity) => new THREE.MeshBasicMaterial({ transparent: true, opacity, depthTest: false, side: THREE.DoubleSide });
  const disc = new THREE.Mesh(new THREE.CircleGeometry(radius, 64), mat(0.18));
  const rim = new THREE.Mesh(new THREE.RingGeometry(radius - 4, radius, 96), mat(0.95));
  const band = new THREE.Mesh(new THREE.RingGeometry(RIM_FRAC * radius, radius, 96), mat(0.4)); // the twist's zone
  const orb = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16), mat(0.35));
  const ringM = new THREE.Mesh(new THREE.BufferGeometry(), mat(0.95));
  const shaft = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 16), mat(0.9));
  const head = new THREE.Mesh(new THREE.ConeGeometry(1, 1, 24), mat(0.9));
  const arrow = new THREE.Group();
  arrow.add(shaft, head);
  const arc = new THREE.Group(), arcM = new THREE.Mesh(new THREE.BufferGeometry(), mat(0.9)), tip = new THREE.Mesh(new THREE.ConeGeometry(7, 18, 16), mat(0.95));
  arc.add(arcM, tip);
  const ripples = [0, 1, 2].map(() => new THREE.Mesh(new THREE.RingGeometry(0.94, 1, 64), mat(0.5)));
  for (const o of [disc, rim, band, orb, ringM, arrow, shaft, head, arc, arcM, tip, ...ripples]) { o.visible = false; o.renderOrder = 5; }
  group.add(disc, rim, band, orb, ringM, arrow, arc, ...ripples);

  let lit = null, tint = [], rippling = 0, level = 0, raf = 0;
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
  const normal = () => loads.plateNormal();
  const aboveTop = (xy, lift = 0.6) => loads.onTop(xy).addScaledVector(normal(), lift);
  const face = (o) => o.quaternion.setFromUnitVectors(up, normal());
  const paint = () => {
    const c = colour(lit ? TARGETS[lit].color : '--accent');
    for (const m of [disc, rim, band, orb]) m.material.color.set(c);
    if (lit === 'table') { glow(false); glow(true, c); }
  };
  v.stage.watchTheme(() => { paint(); v.render(); });

  const api = {
    // the thing under the cursor lit in its colour: plate | rim | ball | table | null
    hover(k) {
      if (k === lit) return;
      lit = k;
      disc.visible = k === 'plate';
      rim.visible = k === 'plate' || k === 'rim';
      band.visible = k === 'rim';
      orb.visible = k === 'ball';
      if (k !== 'table') glow(false);
      if (k) paint();
      if (k === 'plate' || k === 'rim') for (const o of [disc, rim, band]) { o.position.copy(aboveTop([0, 0])); face(o); }
      if (k === 'ball' && ball()) { const b = ball(); orb.position.set(...b.pos); orb.scale.setScalar(b.radius * 1.2); }
      v.render();
    },
    // the hit's charge ring around the press (world `at`, surface normal n): a sweep (rad) filled, red when full; null hides
    ring(at, n, sweep, full, name = 'plate') {
      if (!at) { ringM.visible = false; v.render(); return; }
      ringM.geometry.dispose();
      ringM.geometry = new THREE.RingGeometry(12, 19, 48, 1, Math.PI / 2, -Math.max(0.02, sweep));
      ringM.material.color.set(full ? colour('--red') : colour(TARGETS[name].color));
      ringM.position.copy(at).addScaledVector(n, 1.2);
      ringM.quaternion.setFromUnitVectors(up, n);
      ringM.visible = true;
      v.render();
    },
    // the push's arrow: from the press P (world), along dir (unit, world), `len` mm long and `thick` mm wide; null hides
    arrow(P, dir, len, thick, name = 'plate') {
      if (!P) { arrow.visible = false; shaft.visible = head.visible = false; v.render(); return; }
      const d = new THREE.Vector3(...dir).normalize(), headLen = Math.min(18, 0.4 * len);
      arrow.position.copy(P);
      arrow.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d); // the meshes point up the group's y
      shaft.scale.set(thick / 2, len - headLen, thick / 2);
      shaft.position.set(0, (len - headLen) / 2, 0);
      head.scale.set(thick * 1.6, headLen, thick * 1.6);
      head.position.set(0, len - headLen / 2, 0);
      for (const m of [shaft, head]) m.material.color.set(colour(name === 'plate' ? '--red' : TARGETS[name].color));
      arrow.visible = shaft.visible = head.visible = true;
      v.render();
    },
    // the twist's curved arrow around the plate: from angle a0 (rad, plate frame), sweeping `sweep` (signed); null hides
    twist(a0, sweep) {
      if (sweep === null) { arc.visible = arcM.visible = tip.visible = false; v.render(); return; }
      const R = radius * 0.94, L = Math.min(1.9 * Math.PI, Math.max(0.25, Math.abs(sweep) * 1.3)), s = Math.sign(sweep) || 1;
      arcM.geometry.dispose();
      arcM.geometry = new THREE.TorusGeometry(R, 2.6, 8, 64, L);
      const a = s > 0 ? L : 0;
      tip.position.set(R * Math.cos(a), R * Math.sin(a), 0);
      tip.rotation.z = a + (s > 0 ? 0 : Math.PI);
      arc.position.copy(aboveTop([0, 0], 1.5));
      arc.quaternion.setFromUnitVectors(up, normal());
      arc.rotateZ(s > 0 ? a0 : a0 - L);
      for (const m of [arcM, tip]) m.material.color.set(colour('--pose-yaw'));
      arc.visible = arcM.visible = tip.visible = true;
      v.render();
    },
    // the floor's ripples out from the machine while the table shakes (level 0..1: how far they travel); false stops them
    ripple(on, lv = 0.5) {
      level = lv;
      if (!on) { cancelAnimationFrame(raf); raf = 0; rippling = 0; ripples.forEach((r) => { r.visible = false; }); v.render(); return; }
      if (rippling) return;
      rippling = performance.now();
      const step = (t) => {
        ripples.forEach((r, i) => {
          const k = ((t - rippling) / 1100 + i / 3) % 1;
          r.position.set(center[0], center[1], 0.5);
          r.scale.setScalar(40 + (120 + 260 * level) * k);
          r.material.opacity = (1 - k) * (0.25 + 0.5 * level);
          r.material.color.set(colour('--sky'));
          r.visible = true;
        });
        v.render();
        raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    },
    dispose() { glow(false); cancelAnimationFrame(raf); v.scene.remove(group); },
  };
  return api;
}
