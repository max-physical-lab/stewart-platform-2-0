// Pose section of the user's control panel: six sliders (pose relative to
// home, the same [x,y,z mm, roll,pitch,yaw deg] as twin.setPose) driving the
// closed-form IK live, a reachability line and the per-leg crank / motor
// angles. An unreachable pose leaves the model at the last reachable one.
import { button, buttons, el, heading, note, slider } from './ui.js';

// Slider spans (UI ranges, not geometry): wider than the assumed task space
// (±25 mm, tilt ±15°, yaw ±20°) so the reach boundary can be explored.
const AXES = [
  ['x', 'mm', 50], ['y', 'mm', 50], ['z', 'mm', 40],
  ['roll', '°', 30], ['pitch', '°', 30], ['yaw', '°', 40],
];

// onPose(pose, out) while it changes; onSettle(pose) once a slider settles.
export function posePanel(app, { onPose, onSettle }) {
  const ratio = app.rig.gearbox?.ratio ?? null;
  const pose = [0, 0, 0, 0, 0, 0];
  const reach = note();
  const cells = (cls) => app.rig.legs.map(() => el('td', { class: cls }, '0.0'));
  const crank = cells(), motor = cells();
  const table = el('table', { class: 'legs' },
    el('tr', {}, el('th', {}, 'leg'), ...app.rig.legs.map((_, i) => el('th', {}, String(i)))),
    el('tr', {}, el('td', {}, 'crank°'), ...crank),
    ratio ? el('tr', {}, el('td', {}, 'motor rev'), ...motor) : null);

  function apply() {
    const out = app.kin.setPose(pose);
    if (out.ok) {
      out.crankDeg.forEach((d, i) => {
        crank[i].textContent = d.toFixed(1);
        if (ratio) motor[i].textContent = ((d * ratio) / 360).toFixed(2);
      });
      reach.set('IK reachable (collisions: see Collision)', 'ok');
    } else {
      reach.set(`unreachable: leg ${out.failed.join(', ')} — showing the last reachable pose`, 'bad');
    }
    onPose(pose, out);
    return out;
  }

  const sliders = AXES.map(([name, unit, span], k) => slider({
    label: name, unit, min: -span, max: span, step: unit === 'mm' ? 0.5 : 0.25,
    onInput: (x) => { pose[k] = x; apply(); },
    onChange: () => onSettle(pose),
  }));

  function set(p) {
    p.forEach((x, k) => { pose[k] = x; sliders[k].set(x); });
    const out = apply();
    onSettle(pose);
    return out;
  }

  const root = el('section', {}, heading('Pose (relative to home)'),
    ...sliders.map((s) => s.root),
    buttons(button('Home', () => set([0, 0, 0, 0, 0, 0]))),
    reach.root, table);
  return { root, set, apply, pose: () => [...pose] };
}
