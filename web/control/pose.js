// Target-pose card of the user's control page: six sliders (pose relative to
// home, the same [x,y,z mm, roll,pitch,yaw deg] as twin.setPose) that set the
// target — drawn by the ghost (ghost.js) — plus its reachability and per-leg
// crank / motor angles. An unreachable pose leaves the target at the last
// reachable one. What the target does to the real (simulated) machine is the
// mode's business (main.js).
import { button, buttons, card, el, note, slider } from './ui.js';

// Slider spans (UI ranges, not geometry): wider than the assumed task space
// (±25 mm, tilt ±15°, yaw ±20°) so the reach boundary can be explored.
const AXES = [
  ['x', 'mm', 50], ['y', 'mm', 50], ['z', 'mm', 40],
  ['roll', '°', 30], ['pitch', '°', 30], ['yaw', '°', 40],
];

// drive(pose) -> {ok, crankDeg, failed} puts the target somewhere;
// onPose(pose) while it changes (reachable only), onSettle(pose) once a slider settles.
export function posePanel(app, { drive, onPose = () => {}, onSettle = () => {} }) {
  const ratio = app.rig.gearbox?.ratio ?? null;
  const pose = [0, 0, 0, 0, 0, 0];
  let good = [...pose]; // the last reachable target
  const reach = note();
  const cells = () => app.rig.legs.map(() => el('td', {}, '0.0'));
  const crank = cells(), motor = cells();
  const table = el('table', { class: 'grid' },
    el('tr', {}, el('th', {}, 'leg'), ...app.rig.legs.map((_, i) => el('th', {}, String(i)))),
    el('tr', {}, el('td', {}, 'crank°'), ...crank),
    ratio ? el('tr', {}, el('td', {}, 'motor rev'), ...motor) : null);

  function apply() {
    const out = drive(pose);
    if (out.ok) {
      good = [...pose];
      out.crankDeg.forEach((d, i) => {
        crank[i].textContent = d.toFixed(1);
        if (ratio) motor[i].textContent = ((d * ratio) / 360).toFixed(2);
      });
      reach.set('IK reachable', 'ok');
      onPose([...good]);
    } else {
      reach.set(`unreachable: leg ${out.failed.join(', ')} — target stays at the last reachable pose`, 'bad');
    }
    return out;
  }

  const sliders = AXES.map(([name, unit, span], k) => slider({
    label: name, unit, min: -span, max: span, step: unit === 'mm' ? 0.5 : 0.25,
    onInput: (x) => { pose[k] = x; apply(); },
    onChange: () => onSettle([...good]),
  }));

  function set(p) {
    p.forEach((x, k) => { pose[k] = x; sliders[k].set(x); });
    const out = apply();
    onSettle([...good]);
    return out;
  }

  const title = el('small', {}, '');
  let home = [0, 0, 0, 0, 0, 0]; // the host's (hello.home: the rest pose), pose 0 until it says
  const root = card('Target pose', ...sliders.map((s) => s.root),
    buttons(button('Home', () => set(home))), reach.root, table);
  root.firstChild.append(title);
  return { root, set, apply, pose: () => [...good], hint: (text) => { title.textContent = text; },
    home: (h) => { home = [...h]; } };
}
