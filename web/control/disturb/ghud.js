// What the hands draw (gesture.js): the thing under the cursor lit in its own colour (the plate, its rim, the ball, the
// table), the hit's charge ring around the press, the drag's arrow from the press to the cursor's projection (red at the
// cap), the curved arrow of a twist and the ripples of the floor while the table shakes — and the one line under the view
// (ghud's line: the live reading, the last result, a refusal, the idle tip). Geometry is built once and then only moved
// or drawn shorter; a twist's arc is rebuilt only when its sweep moves half a degree. Nothing animates by itself but the
// ripples. The plate's pose comes from draw.js; the colours are the tokens (TARGETS), never literals.
import { RIM_FRAC } from './gpick.js';
import { TARGETS } from './gtarget.js';

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const ARC_SHARE = 0.94; // the twist's arc radius, of the plate's radius (rig.json)
const RING = { inner: 12, outer: 19, seg: 48 }; // the charge ring, mm and segments
const TURN_STEP = 0.5 * Math.PI / 180; // a twist's arc is rebuilt only when its sweep moves this much (rad)
const TONES = ['live', 'ok', 'bad', 'tip'];
// the words a result reads in plain English: view.js and model.js say 'settled X s' and 'not settled'; the line says at rest
export const plainWords = (t) => t.replace(/not settled/g, 'not at rest').replace(/settled (\d+(?:\.\d+)?) s/g, 'at rest after $1 s')
  .replace(/ · /g, ', ');

// v: the viewer; loads: draw.js (plateNormal, onTop); radius: the plate's (mm); parts: the model's (app.parts);
// ball(): {pos, radius} | null; center: the platform's [x, y]
export function makeHud(v, loads, radius, { parts, ball, center }) {
  const { THREE } = v, up = new THREE.Vector3(0, 0, 1), Y = new THREE.Vector3(0, 1, 0);
  const group = new THREE.Group();
  group.name = 'gesture-hud';
  v.scene.add(group);
  const mat = (opacity) => new THREE.MeshBasicMaterial({ transparent: true, opacity, depthTest: false, side: THREE.DoubleSide });
  const disc = new THREE.Mesh(new THREE.CircleGeometry(radius, 64), mat(0.18));
  const rim = new THREE.Mesh(new THREE.RingGeometry(radius - 4, radius, 96), mat(0.95));
  const band = new THREE.Mesh(new THREE.RingGeometry(RIM_FRAC * radius, radius, 96), mat(0.4)); // the twist's zone
  const orb = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16), mat(0.35));
  const ringGeo = new THREE.RingGeometry(RING.inner, RING.outer, RING.seg, 1, Math.PI / 2, 2 * Math.PI); // once: drawRange shows the sweep
  const ringM = new THREE.Mesh(ringGeo, mat(0.95));
  const shaft = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 16), mat(0.9));
  const head = new THREE.Mesh(new THREE.ConeGeometry(1, 1, 24), mat(0.9));
  const arrow = new THREE.Group();
  arrow.add(shaft, head);
  const arc = new THREE.Group(), arcM = new THREE.Mesh(new THREE.BufferGeometry(), mat(0.9)), tip = new THREE.Mesh(new THREE.ConeGeometry(7, 18, 16), mat(0.95));
  arc.add(arcM, tip);
  const ripples = [0, 1, 2].map(() => new THREE.Mesh(new THREE.RingGeometry(0.94, 1, 64), mat(0.5)));
  for (const o of [disc, rim, band, orb, ringM, arrow, shaft, head, arc, arcM, tip, ...ripples]) { o.visible = false; o.renderOrder = 5; }
  group.add(disc, rim, band, orb, ringM, arrow, arc, ...ripples);
  let arcSweep = null; // the sweep the arc's geometry was built for (null: not built yet)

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
  const vec = (p) => (p.isVector3 ? p.clone() : new THREE.Vector3(...p));
  const paint = () => {
    const c = token(lit ? TARGETS[lit].color : '--accent');
    for (const m of [disc, rim, band, orb]) m.material.color.set(c);
    if (lit === 'table') { glow(false); glow(true, c); }
  };
  v.stage.watchTheme(() => { paint(); v.render(); });

  // the line under the view: the one place the hands say a word (a live reading, a result, a refusal, the idle tip)
  // a popover in the top layer (gestui.css): over the desk's windows, which the Time window would cover under the view
  const line = document.createElement('div');
  line.className = 'gest-line';
  line.setAttribute('popover', 'manual');
  const words = document.createElement('span');
  words.className = 'gest-words';
  const meter = document.createElement('span');
  meter.className = 'gest-meter';
  const fill = Object.assign(document.createElement('i'), { className: 'fill' });
  meter.append(fill, Object.assign(document.createElement('b'), { className: 'tick' }));
  line.append(words, meter);
  document.body.append(line);
  const lineOn = (on) => { if (on !== line.matches(':popover-open')) (on ? line.showPopover() : line.hidePopover()); };
  let idleWords = '';
  const put = (t) => { if (words.textContent !== t) words.textContent = t; };
  function show(text, tone, frac) {
    lineOn(true);
    line.dataset.tone = TONES.includes(tone) ? tone : '';
    put(text);
    meter.hidden = frac === undefined;
    if (frac !== undefined) fill.style.width = `${Math.round(100 * Math.min(1, Math.max(0, frac)))}%`;
  }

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
    // the hit's charge ring around the press (world `at`, surface normal n): sweep (rad) filled, red when full; null hides
    ring(at, n, sweep, full, name = 'plate') {
      if (!at) { ringM.visible = false; v.render(); return; }
      const frac = Math.min(1, Math.max(0.02, sweep / (2 * Math.PI)));
      ringGeo.setDrawRange(0, 6 * Math.round(RING.seg * frac)); // six indices a segment: the sweep, no rebuild
      ringM.material.color.set(token(full ? '--red' : TARGETS[name].color));
      ringM.position.copy(vec(at)).addScaledVector(vec(n), 1.2);
      ringM.quaternion.setFromUnitVectors(up, vec(n));
      ringM.visible = true;
      v.render();
    },
    // the drag's arrow: from the press P (world) to Q (world: the cursor's projection on the plate's plane), `thick` mm
    // wide; red at the cap; ghost: a dim arrow that only shows the direction; null (or Q at P) hides it
    arrow(P, Q, name = 'plate', { thick = 5, red = false, ghost = false } = {}) {
      const a = P && Q ? vec(P) : null, b = a && vec(Q), d = b && b.clone().sub(a), len = d?.length() ?? 0;
      if (!(len > 1e-6)) { arrow.visible = false; v.render(); return; }
      const dir = d.normalize(), headLen = Math.min(18, 0.4 * len);
      arrow.position.copy(a);
      arrow.quaternion.setFromUnitVectors(Y, dir); // the meshes point up the group's y
      shaft.scale.set(thick / 2, len - headLen, thick / 2);
      shaft.position.set(0, (len - headLen) / 2, 0);
      head.scale.set(thick * 1.6, headLen, thick * 1.6);
      head.position.set(0, len - headLen / 2, 0);
      for (const m of [shaft.material, head.material]) { m.color.set(token(red ? '--red' : TARGETS[name].color)); m.opacity = ghost ? 0.35 : 0.9; }
      arrow.visible = shaft.visible = head.visible = true;
      v.render();
    },
    // the twist's curved arrow around the plate: from angle a0 (rad, plate frame), sweeping `sweep` (signed); null hides.
    // The arc's geometry is rebuilt only when its sweep moves TURN_STEP; its position and turn always follow
    twist(a0, sweep) {
      if (sweep === null) { arc.visible = arcM.visible = tip.visible = false; arcSweep = null; v.render(); return; }
      const R = radius * ARC_SHARE, L = Math.min(1.9 * Math.PI, Math.max(0.25, Math.abs(sweep) * 1.3)), s = Math.sign(sweep) || 1;
      if (arcSweep === null || Math.abs(L - arcSweep) >= TURN_STEP) {
        arcM.geometry.dispose();
        arcM.geometry = new THREE.TorusGeometry(R, 2.6, 8, 64, L);
        arcSweep = L;
      }
      const a = s > 0 ? L : 0;
      tip.position.set(R * Math.cos(a), R * Math.sin(a), 0);
      tip.rotation.z = a + (s > 0 ? 0 : Math.PI);
      arc.position.copy(aboveTop([0, 0], 1.5));
      arc.quaternion.setFromUnitVectors(up, normal());
      arc.rotateZ(s > 0 ? a0 : a0 - L); // about the plate's normal, from its orientation
      for (const m of [arcM, tip]) m.material.color.set(token(TARGETS.rim.color));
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
          r.material.color.set(token(TARGETS.table.color));
          r.visible = true;
        });
        v.render();
        raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    },
    // the line: a live reading (tone 'live'), a result ('ok' | 'bad'), with the cap's meter when frac is given
    say: show,
    // the idle words the line shows when nothing else is said (the tip); '' hides the line when nothing is said
    idle(text) { idleWords = text; if (!line.dataset.say) { if (text) show(text, 'tip'); else lineOn(false); } },
    // a result or a refusal stays until the next press says otherwise
    result(text, tone) { line.dataset.say = '1'; show(plainWords(text), tone); },
    clearSay() { delete line.dataset.say; if (idleWords) show(idleWords, 'tip'); else lineOn(false); },
    dispose() { glow(false); cancelAnimationFrame(raf); v.scene.remove(group); line.remove(); },
  };
  return api;
}
