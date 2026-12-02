// Size: 164 lines, over the 150 target (kept whole): makeLoads is one closure over the scene's load objects (the arrows, the couple arcs and the tap rings), each drawn from the host's sim.disturb frame; a split would pass that scene state across modules.
// The world's loads in the 3D scene, as the host's frames say (sim.disturb: host/world/disturb.py): an arrow at each acting
// force's point, its length by the force it applies now (each event's own `now`; arrowLength: sqrt to the host's limit
// for its shape and target, hello.sim.disturb.limits), its head on the plate, turned with the load's sign; an arc about
// each acting couple's axis (its radius a fixed share of the plate's); an arrow under the base for the table's shaking;
// the weight standing on the plate; a ring that flashes out from a tap's point. An arrow is red only at its limit,
// else in its surface's colour (TARGETS). No input handling (gesture.js has it); the hands' own marks are ghud.js's.
import { policy } from '../policy.js';
import { token } from 'hwc/shared/tokens.js';
import { plateEuler, plateToWorld } from '../../shared/kin/plate.js';
import { arrowLength } from './model.js';

const PULSE = policy.disturb.pulseMs; // ms a tap's ring takes to fade
const ARC_SHARE = 0.9; // the couple's arc radius, of the plate's radius (rig JSON)
const HIT_BASE = 0.3, HIT_FULL = 1; // a tap's arrow, of the plate's radius: at nothing, and at the full impulse
const SURFACE = { force: '--accent', ball: '--pose-roll', base: '--sky', torque: '--pose-yaw' }; // the colour of each thing acted on

// rig: rig JSON (the plate's centre and radius); limits: hello.sim.disturb.limits (per shape, then target)
export function makeLoads(v, rig, limits = {}) {
  const { THREE } = v, center = rig.platform.center, radius = rig.platform.radius;
  const root = new THREE.Group();
  root.name = 'disturb-loads';
  v.scene.add(root);
  const arrow = () => { const a = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), 50, undefined, 14, 8);
    a.renderOrder = 4; for (const m of [a.line.material, a.cone.material]) Object.assign(m, { depthTest: false, transparent: true });
    a.visible = false; root.add(a); return a; };
  const forces = [0, 1, 2, 3].map(arrow), base = arrow(), preview = arrow(), hit = arrow();
  const arcGeo = new THREE.TorusGeometry(radius * ARC_SHARE, 2.2, 8, 64, 1.5 * Math.PI);
  const arcMat = new THREE.MeshBasicMaterial({ transparent: true, depthTest: false });
  const arc = new THREE.Group(), tip = new THREE.Mesh(new THREE.ConeGeometry(6, 16, 16), arcMat);
  tip.position.set(0, -radius * ARC_SHARE, 0);
  tip.rotation.z = -Math.PI / 2; // along the arc's end (+x at 270°), turning +
  arc.add(new THREE.Mesh(arcGeo, arcMat), tip);
  arc.visible = false;
  arc.renderOrder = 4;
  root.add(arc);
  const puckMat = new THREE.MeshStandardMaterial({ metalness: 0.8, roughness: 0.35 });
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
    for (const a of [...forces, base, preview, hit]) a.setColor(token(SURFACE.force));
    ringMat.color.set(token('--red'));
    arcMat.color.set(token(SURFACE.torque));
    puckMat.color.set(token('--ink-muted')); // the weight: a metal in the panel's muted ink
  };
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });

  const euler = () => plateEuler(THREE, pose);
  const onPlate = (p) => plateToWorld(THREE, center, pose, p); // a plate-frame point (mm) in the world
  const onTop = (xy) => onPlate([xy[0], xy[1], top]);
  // the arrow along dir, `len` mm long: its head at `at` (a push), or its tail there (pull: away from it)
  function put(a, at, dir, len, pull, color) {
    const d = new THREE.Vector3(...dir).normalize();
    a.position.copy(at).addScaledVector(d, pull ? 0 : -len);
    a.setDirection(d);
    a.setLength(len, Math.min(16, 0.35 * len), Math.min(9, 0.2 * len));
    a.setColor(color);
    a.visible = true;
  }
  // red only at the limit; else the colour of the thing acted on
  const hue = (x, lim, surface) => token(x >= lim ? '--red' : SURFACE[surface]);
  const limitOf = (e, on) => limits[e.shape]?.[on === 'ball' ? 'force' : on] ?? 1;

  const hitMats = [hit.line.material, hit.cone.material];
  // J: the hit's impulse, its arrow (down onto the point; longer with the impulse against the host's tap limit `top`)
  // and the ring fades with it
  function flash(at, J = 0, span = 40, down = true, top = 1) {
    pulse = { at, t0: performance.now(), J, span };
    const n = new THREE.Vector3(0, 0, 1).applyEuler(euler());
    const share = HIT_BASE + (HIT_FULL - HIT_BASE) * Math.min(1, J / top);
    if (down) put(hit, at, [-n.x, -n.y, -n.z], radius * share, false, token(SURFACE.force));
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
    hello(plateTop, lim) { top = plateTop ?? 0; limits = lim ?? limits; seen = null; },
    onTop, // for gpick/ghud: a plate point in the world
    // where an event acts (the pins' ✕ go there): the point on the plate, the ball, the plate's centre, the floor under the base
    anchor(e, ball) {
      if (e.on === 'force') return onTop(e.at);
      if (e.on === 'ball') return ball ? new THREE.Vector3(...ball.pos) : onTop([0, 0]);
      return e.on === 'base' ? new THREE.Vector3(center[0], center[1], 0) : onTop([0, 0]);
    },
    plateNormal: () => new THREE.Vector3(0, 0, 1).applyEuler(euler()),
    // the frame: its base.pose (the plate's true pose) and sim.disturb
    frame(world, d, ball = null) { // ball: {pos, radius} | null, the frame's
      if (world) pose = world;
      hideLoads();
      const events = d?.events ?? [];
      const keys = new Set(events.map((e) => `${e.id}@${e.t0}`));
      let i = 0;
      for (const e of events) {
        if (seen && !seen.has(`${e.id}@${e.t0}`) && e.shape === 'tap') { // new since the last frame: the impact
          flash(this.anchor(e, ball), e.size, e.on === 'base' ? 220 : e.on === 'torque' ? 90 : 40, e.on === 'force', limitOf(e, e.on));
        }
        i = drawEvent(e, ball, i);
      }
      seen = keys;
      if (d?.weight) drawWeight(d.weight);
      const any = root.children.some((c) => c.visible && c !== ring && c !== preview && c !== hit);
      if (any || drawn) v.render(); // a frame with nothing to draw, after one with nothing: no render of its own
      drawn = any;
    },
  };
  function hideLoads() {
    for (const a of [...forces, base]) a.visible = false;
    if (!pulse) hit.visible = false;
    arc.visible = puck.visible = false;
  }
  // one live event: its arrow, its arc or the base's arrow; returns the next free force arrow (i)
  function drawEvent(e, ball, i) {
    if (!e.live || e.now == null) return i;
    const sign = e.now < 0 ? -1 : 1, x = Math.abs(e.now); // its own load now, along its direction (host/world/disturb.py)
    const dir = (e.dir ?? []).map((c) => sign * c), lim = limitOf(e, e.on), len = arrowLength(x, lim); // a couple has no dir
    if (e.on === 'force' && i < forces.length) {
      put(forces[i], onTop(e.at), dir, len, sign < 0, hue(x, lim, 'force'));
      return i + 1;
    }
    if (e.on === 'ball' && ball && i < forces.length) { // the world's finger on the ball: along its direction, head at the ball
      const r = new THREE.Vector3(...e.dir).multiplyScalar(-sign * ball.radius).add(new THREE.Vector3(...ball.pos));
      put(forces[i], r, dir, len, sign < 0, hue(x, lim, 'ball'));
      return i + 1;
    }
    if (e.on === 'base') {
      put(base, new THREE.Vector3(center[0], center[1], 0), dir, len, false, hue(x, lim, 'base'));
    } else if (e.on === 'torque') {
      const ax = new THREE.Vector3(...e.axis).applyEuler(euler()).multiplyScalar(sign); // a sine turns both ways
      arc.position.copy(onTop([0, 0]));
      arc.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), ax);
      arc.scale.setScalar(0.6 + 0.4 * Math.min(1, x / limitOf(e, 'torque')));
      arc.visible = true;
    }
    return i;
  }
  // the weight standing on the plate: a cylinder of its radius and height, its axis along the plate's normal
  function drawWeight({ xy, radius: r, height }) {
    puck.position.copy(onPlate([xy[0], xy[1], top + height / 2]));
    puck.quaternion.setFromEuler(euler()).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI / 2));
    puck.scale.set(r, height, r);
    puck.visible = true;
  }
}
