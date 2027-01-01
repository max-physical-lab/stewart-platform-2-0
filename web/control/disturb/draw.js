// The world's loads in the 3D scene, as the host's frames say (sim.disturb: host/world/disturb.py): an arrow at each acting force's
// point, its length by the force it applies now (each event's own `now`; arrowLength: sqrt to the host's cap for its target,
// hello.sim.disturb.gesture), its head on the plate, turned with the load's sign; an arc about the plate's centre for a rotate; a ring
// and an arrow that flash out from a hit's point. An arrow is red only at its cap, else in its surface's colour (TARGETS). No input
// handling (gesture.js has it); the hands' own marks are ghud.js's.
import { policy } from 'hwc/control/policy.js';
import { timing } from '../timing.js';
import { token } from 'hwc/shared/tokens.js';
import { plateEuler, plateToWorld } from '../../shared/kin/plate.js';
import { arrowLength } from './model.js';

const PULSE = timing.disturb.pulseMs; // ms a hit's ring takes to fade
const ARC_SHARE = 0.9; // the rotate's arc radius, of the plate's radius (rig JSON)
const HIT_BASE = 0.3, HIT_FULL = 1; // a hit's arrow, of the plate's radius: at nothing, and at the full impulse
const SURFACE = { force: '--accent', ball: '--pose-roll', torque: '--pose-yaw' }; // the colour of each thing acted on

// rig: rig JSON (the plate's centre and radius)
export function makeLoads(v, rig) {
  const { THREE } = v, center = rig.platform.center, radius = rig.platform.radius;
  const root = new THREE.Group();
  root.name = 'disturb-loads';
  v.scene.add(root);
  const arrow = () => {
    const a = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), 50, undefined, 14, 8);
    a.renderOrder = 4;
    for (const m of [a.line.material, a.cone.material])
      Object.assign(m, { depthTest: false, transparent: true });
    a.visible = false;
    root.add(a);
    return a;
  };
  const force = arrow(), hit = arrow();
  const arcGeo = new THREE.TorusGeometry(radius * ARC_SHARE, 2.2, 8, 64, 1.5 * Math.PI);
  const arcMat = new THREE.MeshBasicMaterial({ transparent: true, depthTest: false });
  const arc = new THREE.Group(), tip = new THREE.Mesh(new THREE.ConeGeometry(6, 16, 16), arcMat);
  tip.position.set(0, -radius * ARC_SHARE, 0);
  tip.rotation.z = -Math.PI / 2; // along the arc's end (+x at 270°), turning +
  arc.add(new THREE.Mesh(arcGeo, arcMat), tip);
  arc.visible = false;
  arc.renderOrder = 4;
  root.add(arc);
  const ringMat = new THREE.MeshBasicMaterial({ transparent: true, depthTest: false, side: THREE.DoubleSide });
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.8, 1, 48), ringMat);
  ring.visible = false;
  root.add(ring);
  let pose = [0, 0, 0, 0, 0, 0], top = 0, pulse = null, raf = 0, drawn = false;
  let seen = null; // the events of the last frame ("id@t0": ids restart with a rebuilt machine); null: none yet

  const paint = () => {
    for (const a of [force, hit])
      a.setColor(token(SURFACE.force));
    ringMat.color.set(token('--red'));
    arcMat.color.set(token(SURFACE.torque));
  };
  paint();
  v.stage.watchTheme(() => {
    paint();
    v.render();
  });

  const euler = () => plateEuler(THREE, pose);
  const onTop = (xy) => plateToWorld(THREE, center, pose, [xy[0], xy[1], top]); // a plate-frame point (mm) on the plate's top, in the world
  // the arrow along dir, `len` mm long: its head at `at` (a push), or its tail there (pull: away from it)
  function put(a, at, dir, len, pull, color) {
    const d = new THREE.Vector3(...dir).normalize();
    a.position.copy(at).addScaledVector(d, pull ? 0 : -len);
    a.setDirection(d);
    a.setLength(len, Math.min(16, 0.35 * len), Math.min(9, 0.2 * len));
    a.setColor(color);
    a.visible = true;
  }
  // red only at the cap; else the colour of the thing acted on
  const hue = (x, lim, surface) => token(x >= lim ? '--red' : SURFACE[surface]);
  const limitOf = (e, caps) => (e.kind === 'hit' ? caps.hit : caps.stream)[e.on === 'ball' ? 'ball' : e.on];

  const hitMats = [hit.line.material, hit.cone.material];
  // J: the hit's impulse, its arrow (down onto the point; longer with the impulse against the cap `lim`) and the ring fades with it
  function flash(at, J, lim, onPlate) {
    pulse = { at, t0: performance.now() };
    const n = new THREE.Vector3(0, 0, 1).applyEuler(euler());
    const share = HIT_BASE + (HIT_FULL - HIT_BASE) * Math.min(1, J / lim);
    if (onPlate)
      put(hit, at, [-n.x, -n.y, -n.z], radius * share, false, token(SURFACE.force));
    cancelAnimationFrame(raf);
    const step = (t) => {
      const k = (t - pulse.t0) / PULSE;
      if (k >= 1) {
        ring.visible = false;
        hit.visible = false;
        pulse = null;
        v.render();
        return;
      }
      for (const m of hitMats)
        m.opacity = 1 - k;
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
    hello(plateTop) {
      top = plateTop ?? 0;
      seen = null;
    },
    onTop, // for gpick/ghud: a plate point in the world
    plateNormal: () => new THREE.Vector3(0, 0, 1).applyEuler(euler()),
    // the frame: its base.pose (the plate's true pose), sim.disturb, the ball and the caps (hello's, the ball's own from the frame)
    frame(world, d, ball, caps) { // ball: {pos, radius} | null
      if (world)
        pose = world;
      force.visible = arc.visible = false;
      if (!pulse)
        hit.visible = false;
      let shown = false;
      for (const e of d?.events ?? []) {
        if (seen && !seen.has(`${e.id}@${e.t0}`) && e.kind === 'hit')
          impact(e, ball, caps); // new since the last frame: the impact
        shown = drawEvent(e, ball, caps) || shown;
      }
      seen = new Set((d?.events ?? []).map((e) => `${e.id}@${e.t0}`));
      if (shown || drawn)
        v.render(); // a frame with nothing to draw, after one with nothing: no render of its own
      drawn = shown;
    },
  };
  // a hit's flash, at its point on the plate or on the ball
  function impact(e, ball, caps) {
    const at = e.on === 'ball' ? new THREE.Vector3(...(ball?.pos ?? [0, 0, 0])) : onTop(e.at);
    flash(at, e.size, limitOf(e, caps), e.on === 'force');
  }
  // one live event: its arrow or its arc; true when something is drawn
  function drawEvent(e, ball, caps) {
    if (!e.live || e.now == null)
      return false;
    const sign = e.now < 0 ? -1 : 1, x = Math.abs(e.now); // its own load now, along its direction (host/world/disturb.py)
    const lim = limitOf(e, caps);
    if (e.on === 'torque') {
      const ax = new THREE.Vector3(...e.axis).applyEuler(euler()).multiplyScalar(sign);
      arc.position.copy(onTop([0, 0]));
      arc.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), ax);
      arc.scale.setScalar(0.6 + 0.4 * Math.min(1, x / lim));
      return (arc.visible = true);
    }
    const dir = e.dir.map((c) => sign * c), len = arrowLength(x, lim);
    if (e.on === 'ball') { // the world's finger on the ball: along its direction, head at the ball
      if (!ball)
        return false;
      const r = new THREE.Vector3(...e.dir).multiplyScalar(-sign * ball.radius).add(new THREE.Vector3(...ball.pos));
      put(force, r, dir, len, sign < 0, hue(x, lim, 'ball'));
    } else
      put(force, onTop(e.at), dir, len, sign < 0, hue(x, lim, 'force'));
    return true;
  }
}
