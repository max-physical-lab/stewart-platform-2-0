// The world's loads in the 3D scene, as the host's frames say (sim.disturb:
// host/disturb.py): an arrow at each acting force's point, its length by
// the force applied (arrowLength: sqrt to the slider's top), its head on the
// plate; an arc about each acting couple's axis; an arrow under the base
// for the table's shaking; the weight standing on the plate; a ring that
// flashes out from a tap's point; and the slingshot's pull while aiming
// (preview). Plate-frame things move with the plate's true pose (sim.world).
// No input handling (sling.js has it).
import { DEG } from '../../kin/math.js';
import { arrowLength } from './model.js';

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const PULSE = 450; // ms a tap's ring takes to fade
const TOPS = { force: 30, torque: 2, base: 15 }; // the arrows' scale (model.js sizeRange's tops)

export function makeLoads(v, rig) {
  const { THREE } = v, center = rig.platform.center;
  const root = new THREE.Group();
  root.name = 'disturb-loads';
  v.scene.add(root);
  const arrow = (color) => { const a = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), 50, color, 14, 8);
    a.renderOrder = 4; for (const m of [a.line.material, a.cone.material]) Object.assign(m, { depthTest: false, transparent: true });
    a.visible = false; root.add(a); return a; };
  const forces = [0, 1, 2, 3].map(() => arrow(0xff0000)), base = arrow(0x00aaff), preview = arrow(0xff0000);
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
  let pose = [0, 0, 0, 0, 0, 0], top = 0, pulse = null, seen = 0, raf = 0;

  const paint = () => {
    const red = token('--red') || '#e5484d';
    for (const a of [...forces, preview]) a.setColor(red);
    base.setColor(token('--sky') || '#4aa8e0');
    arcMat.color.set(token('--pose-yaw') || '#a77bf3');
    ringMat.color.set(red);
  };
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });

  const euler = () => new THREE.Euler(pose[3] * DEG, pose[4] * DEG, pose[5] * DEG, 'ZYX');
  // a plate-frame point (mm, z from the plate frame's origin) in the world
  const onPlate = (p) => new THREE.Vector3(...p).applyEuler(euler())
    .add(new THREE.Vector3(center[0] + pose[0], center[1] + pose[1], center[2] + pose[2]));
  const onTop = (xy) => onPlate([xy[0], xy[1], top]);
  function put(a, at, dir, len) { // the head at `at`, pointing along dir
    const d = new THREE.Vector3(...dir).normalize();
    a.position.copy(at).addScaledVector(d, -len);
    a.setDirection(d);
    a.setLength(len, Math.min(16, 0.35 * len), Math.min(9, 0.2 * len));
    a.visible = true;
  }

  function flash(at) {
    pulse = { at, t0: performance.now() };
    cancelAnimationFrame(raf);
    const step = (t) => {
      const k = (t - pulse.t0) / PULSE;
      if (k >= 1) { ring.visible = false; pulse = null; v.render(); return; }
      ring.position.copy(pulse.at);
      ring.quaternion.setFromEuler(euler());
      ring.scale.setScalar(6 + 40 * k);
      ringMat.opacity = 1 - k;
      ring.visible = true;
      v.render();
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  }

  return {
    hello(plateTop) { top = plateTop ?? 0; seen = 0; },
    onTop, // for sling.js: a plate point in the world
    plateNormal: () => new THREE.Vector3(0, 0, 1).applyEuler(euler()),
    // the frame: its sim.world (the plate's true pose) and sim.disturb
    frame(world, d) {
      if (world) pose = world;
      for (const a of [...forces, base]) a.visible = false;
      arc.visible = puck.visible = false;
      if (!d) { v.render(); return; }
      const F = d.applied.force, now = Math.hypot(...d.applied.now), M = d.applied.torque;
      let i = 0;
      for (const e of d.events) {
        if (e.id > seen && e.shape === 'tap' && e.on === 'force') flash(onTop(e.at));
        if (!e.live) continue;
        if (e.on === 'force' && i < forces.length) {
          const along = Math.abs(F[0] * e.dir[0] + F[1] * e.dir[1] + F[2] * e.dir[2]);
          put(forces[i++], onTop(e.at), e.dir, arrowLength(Math.max(along, e.shape === 'tap' ? now : 0), TOPS.force));
        } else if (e.on === 'base') {
          const a = d.applied.base, an = Math.hypot(...a);
          put(base, new THREE.Vector3(center[0], center[1], 0), an > 1e-9 ? a : e.dir, arrowLength(an, TOPS.base));
        } else if (e.on === 'torque') {
          const ax = new THREE.Vector3(...e.axis).applyEuler(euler());
          if (M[0] * ax.x + M[1] * ax.y + M[2] * ax.z < 0) ax.negate(); // turning the other way now (a sine)
          arc.position.copy(onTop([0, 0]));
          arc.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), ax);
          arc.scale.setScalar(0.6 + 0.4 * Math.min(1, Math.hypot(...M) / 0.2));
          arc.visible = true;
        }
      }
      seen = Math.max(seen, ...d.events.map((e) => e.id));
      if (d.weight) {
        const { xy, radius, height } = d.weight;
        puck.position.copy(onPlate([xy[0], xy[1], top + height / 2]));
        puck.quaternion.setFromEuler(euler()).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI / 2));
        puck.scale.set(radius, height, radius);
        puck.visible = true;
      }
      v.render();
    },
    // the slingshot's pull: from Q toward P (world), `len` mm; null hides it
    preview(P, dir, len) {
      if (!P) preview.visible = false;
      else put(preview, P, dir, Math.max(len, 12));
      v.render();
    },
  };
}
