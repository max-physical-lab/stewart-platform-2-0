// Target-pose card of the user's control page: six sliders (pose relative to
// home, the same [x,y,z mm, roll,pitch,yaw deg] as twin.setPose) that set the
// target — drawn by the ghost (ghost.js) — plus its reachability and per-leg
// crank / motor angles. An unreachable pose leaves the target at the last
// reachable one. What the target does to the real (simulated) machine is the
// mode's business (main.js).
import { num } from './readout.js';
import { button, buttons, el, foldable, note, slider, wide } from './ui.js';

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
  const reach = note(2);
  // a row per leg, as the Machine panel's cranks: two columns fit "-154.4" in a card
  const cells = () => app.rig.legs.map(() => el('td', {}, num(0, 1)));
  const crank = cells(), motor = cells();
  const table = el('table', { class: 'grid', style: '--label: 3ch' },
    el('tr', {}, el('th', {}, ''), el('th', {}, 'crank °'), ratio ? el('th', {}, 'motor rev') : null),
    ...app.rig.legs.map((_, i) => el('tr', {}, el('td', {}, `L${i}`), crank[i], ratio ? motor[i] : null)));

  function apply() {
    const out = drive(pose);
    if (out.ok) {
      good = [...pose];
      out.crankDeg.forEach((d, i) => {
        crank[i].textContent = num(d, 1);
        if (ratio) motor[i].textContent = num((d * ratio) / 360, 2);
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
  const root = foldable('card', ['Target pose', title], 'stewart.pose', wide(), ...sliders.map((s) => s.root),
    buttons(button('Home', () => set(home))), reach.root, table);
  return { root, set, apply, pose: () => [...good], hint: (text) => { title.textContent = text; },
    home: (h) => { home = [...h]; } };
}
