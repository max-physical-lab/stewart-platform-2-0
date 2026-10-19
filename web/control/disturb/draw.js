// The world's loads in the 3D scene, as the host's frames say (sim.disturb:
// host/disturb.py): an arrow at each acting force's point, its length by
// the force it applies now (each event's own `now`; arrowLength: sqrt to the
// slider's top), its head on the plate, turned with the load's sign; an
// arc about each acting couple's axis; an arrow under the base for the
// table's shaking; the weight standing on the plate; a ring that
// flashes out from a tap's point; and the slingshot's pull while aiming
// (preview). Plate-frame things move with the plate's true pose (sim.world).
// No input handling (sling.js has it).
import { plateEuler, plateToWorld } from '../../shared/kin/plate.js';
import { arrowLength } from './model.js';

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const PULSE = 450; // ms a tap's ring takes to fade
const TOPS = { force: 30, torque: 2, base: 15, ball: 0.5 }; // the arrows' scale (model.js sizeRange's tops)

export function makeLoads(v, rig) {
  const { THREE } = v, center = rig.platform.center;
  const root = new THREE.Group();
  root.name = 'disturb-loads';
  v.scene.add(root);
  const arrow = (color) => { const a = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), 50, color, 14, 8);
    a.renderOrder = 4; for (const m of [a.line.material, a.cone.material]) Object.assign(m, { depthTest: false, transparent: true });
    a.visible = false; root.add(a); return a; };
  const forces = [0, 1, 2, 3].map(() => arrow(0xff0000)), base = arrow(0x00aaff), preview = arrow(0xff0000), hit = arrow(0xff0000);
  for (const m of [preview.line.material, preview.cone.material]) m.opacity = 0.55;
  const arcGeo = new THREE.TorusGeometry(70, 2.2, 8, 64, 1.5 * Math.PI);
  const arcMat = new THREE.MeshBasicMaterial({ transparent: true, depthTest: false });
  const arc = new THREE.Group(), tip = new THREE.Mesh(new THREE.ConeGeometry(6, 16, 16), arcMat);
  tip.position.set(0, -70, 0);
  tip.rotation.z = -Math.PI / 2; // along the arc's end (+x at 270°), turning +
  arc.add(new THREE.Mesh(arcGeo, arcMat), tip);
  arc.visible = false;
  arc.renderOrder = 4;
  root.add(arc);
  const puckMat = new THREE.MeshStandardMaterial({ color: 0x8a9099, metalness: 0.8, roughness: 0.35 });
  const puck = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 40), puckMat);
  puck.visible = false;
  root.add(puck);
  const ringMat = new THREE.MeshBasicMaterial({ transparent: true, depthTest: false, side: THREE.DoubleSide });
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.8, 1, 48), ringMat);
  ring.visible = false;
  root.add(ring);
  let pose = [0, 0, 0, 0, 0, 0], top = 0, pulse = null, raf = 0, drawn = false;
  let seen = null; // the events of the last frame ("id@t0": ids restart with a rebuilt machine); null: none yet

  const paint = () => {
    const red = token('--red') || '#e5484d';
    for (const a of [...forces, preview, hit]) a.setColor(red);
    base.setColor(token('--sky') || '#4aa8e0');
    arcMat.color.set(token('--pose-yaw') || '#a77bf3');
    ringMat.color.set(red);
  };
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });

  const euler = () => plateEuler(THREE, pose);
  const onPlate = (p) => plateToWorld(THREE, center, pose, p); // a plate-frame point (mm) in the world
  const onTop = (xy) => onPlate([xy[0], xy[1], top]);
  function put(a, at, dir, len, pull = false) { // the head at `at` along dir (pull: the tail there, away from it)
    const d = new THREE.Vector3(...dir).normalize();
    a.position.copy(at).addScaledVector(d, pull ? 0 : -len);
    a.setDirection(d);
    a.setLength(len, Math.min(16, 0.35 * len), Math.min(9, 0.2 * len));
    a.visible = true;
  }

  const hitMats = [hit.line.material, hit.cone.material];
  function flash(at, J = 0, span = 40, down = true) { // J: the hit's impulse (N·s): its arrow, down onto the point, fades with the ring
    pulse = { at, t0: performance.now(), J, span };
    const n = new THREE.Vector3(0, 0, 1).applyEuler(euler());
    if (down) put(hit, at, [-n.x, -n.y, -n.z], 30 + 70 * Math.min(1, J / 2.5));
    cancelAnimationFrame(raf);
    const step = (t) => {
      const k = (t - pulse.t0) / PULSE;
      if (k >= 1) { ring.visible = false; hit.visible = false; pulse = null; v.render(); return; }
      for (const m of hitMats) m.opacity = 1 - k;
      ring.position.copy(pulse.at);
      ring.quaternion.setFromEuler(euler());
      ring.scale.setScalar(6 + pulse.span * k);
      ringMat.opacity = 1 - k;
      ring.visible = true;
      v.render();
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  }

  return {
    hello(plateTop) { top = plateTop ?? 0; seen = null; },
    onTop, // for sling.js: a plate point in the world
    // where an event acts (the pins' ✕ go there): the point on the plate, the ball, the plate's center, the floor under the base
    anchor(e, ball) {
      if (e.on === 'force') return onTop(e.at);
      if (e.on === 'ball') return ball ? new THREE.Vector3(...ball.pos) : onTop([0, 0]);
      return e.on === 'base' ? new THREE.Vector3(center[0], center[1], 0) : onTop([0, 0]);
    },
    plateNormal: () => new THREE.Vector3(0, 0, 1).applyEuler(euler()),
    // the frame: its sim.world (the plate's true pose) and sim.disturb
    frame(world, d, ball = null) { // ball: {pos, radius} | null, the frame's
      if (world) pose = world;
      for (const a of [...forces, base]) a.visible = false;
      if (!pulse) hit.visible = false;
      arc.visible = puck.visible = false;
      const keys = new Set((d?.events ?? []).map((e) => `${e.id}@${e.t0}`));
      let i = 0;
      for (const e of d?.events ?? []) {
        if (seen && !seen.has(`${e.id}@${e.t0}`) && e.shape === 'tap') { // new since the last frame: the impact
          flash(this.anchor(e, ball), e.size, e.on === 'base' ? 220 : e.on === 'torque' ? 90 : 40, e.on === 'force');
        }
        if (!e.live || e.now == null) continue;
        const sign = e.now < 0 ? -1 : 1, x = Math.abs(e.now); // its own load now, along its direction (host/disturb.py)
        if (e.on === 'force' && i < forces.length) {
          put(forces[i++], onTop(e.at), e.dir.map((c) => sign * c), arrowLength(x, TOPS.force), sign < 0); // a pull: from the point
        } else if (e.on === 'ball' && ball && i < forces.length) { // the world's finger on the ball: along its direction, head at the ball
          const r = new THREE.Vector3(...e.dir).multiplyScalar(-sign * ball.radius).add(new THREE.Vector3(...ball.pos));
          put(forces[i++], r, e.dir.map((c) => sign * c), arrowLength(x, TOPS.ball), sign < 0);
        } else if (e.on === 'base') {
          put(base, new THREE.Vector3(center[0], center[1], 0), e.dir.map((c) => sign * c), arrowLength(x, TOPS.base));
        } else if (e.on === 'torque') {
          const ax = new THREE.Vector3(...e.axis).applyEuler(euler()).multiplyScalar(sign); // a sine turns both ways
          arc.position.copy(onTop([0, 0]));
          arc.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), ax);
          arc.scale.setScalar(0.6 + 0.4 * Math.min(1, x / 0.2));
          arc.visible = true;
        }
      }
      seen = keys;
      if (d?.weight) {
        const { xy, radius, height } = d.weight;
        puck.position.copy(onPlate([xy[0], xy[1], top + height / 2]));
        puck.quaternion.setFromEuler(euler()).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI / 2));
        puck.scale.set(radius, height, radius);
        puck.visible = true;
      }
      const any = root.children.some((c) => c.visible && c !== ring && c !== preview && c !== hit);
      if (any || drawn) v.render(); // a frame with nothing to draw, after one with nothing: no render of its own
      drawn = any;
    },
    // the slingshot's pull: from Q toward P (world), `len` mm; null hides it
    preview(P, dir, len) {
      if (!P) preview.visible = false;
      else put(preview, P, dir, Math.max(len, 12));
      v.render();
    },
  };
}
