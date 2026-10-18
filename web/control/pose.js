// The Target window (a card on the desk; Stream and Move): six sliders —
// the pose relative to the frame's zero, [x,y,z mm, roll,pitch,yaw deg] as
// twin.setPose, each in its axis's hue (the Pose chart's) — set the target,
// drawn by the ghost (ghost.js); its reachability under them. Home puts it
// at the host's rest pose (hello.home). In Move its last row also holds the
// move's speed and Go (move.js: `tail`). Small: the values; collapsed: home
// or how many axes are off it. An unreachable pose leaves the target at the
// last reachable one. What the target does to the machine is the mode's
// business (main.js).
import { num } from './readout.js';
import { button, el, note, slider } from './ui.js';

// Slider spans (UI ranges, not geometry): wider than the assumed task space
// (±25 mm, tilt ±15°, yaw ±20°) so the reach boundary can be explored.
const AXES = [
  ['x', 'mm', 50], ['y', 'mm', 50], ['z', 'mm', 40],
  ['roll', '°', 30], ['pitch', '°', 30], ['yaw', '°', 40],
];
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const dot = (k) => el('i', { class: 'dot', style: `background: var(--pose-${AXES[k][0]}-ink)` });

// drive(pose) -> {ok, crankDeg, failed} puts the target somewhere;
// onPose(pose) while it changes (reachable only), onSettle(pose) once a slider settles;
// tail: nodes after Home on the last row (Move's speed and Go), after: under it (its lines).
export function posePanel(desk, { drive, onPose = () => {}, onSettle = () => {}, tail = [], after = [] }) {
  const pose = [0, 0, 0, 0, 0, 0];
  let good = [...pose], home = [0, 0, 0, 0, 0, 0]; // the last reachable target; the host's rest pose
  const reach = note(1);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const shown = AXES.map((a, k) => { const v = el('b', {}, '0.0'); vals.append(el('span', {}, el('em', {}, dot(k), a[0]), v)); return v; });

  function apply() {
    const out = drive(pose);
    if (out.ok) {
      good = [...pose];
      reach.set('');
      onPose([...good]);
    } else {
      reach.set(`unreachable: leg ${out.failed.join(', ')} · the target stays at the last reachable pose`, 'bad');
    }
    good.forEach((x, k) => put(shown[k], num(x, 1)));
    const off = good.filter((x, k) => Math.abs(x - home[k]) > 1e-9).length;
    put(mini, off ? `${off} ax${off > 1 ? 'es' : 'is'} off home` : 'home');
    return out;
  }

  const sliders = AXES.map(([name, unit, span], k) => {
    const s = slider({ label: name, unit, min: -span, max: span, step: unit === 'mm' ? 0.5 : 0.25,
      onInput: (x) => { pose[k] = x; apply(); },
      onChange: () => onSettle([...good]) });
    s.root.querySelector('label').prepend(dot(k));
    return s;
  });

  function set(p) {
    p.forEach((x, k) => { pose[k] = x; sliders[k].set(x); });
    const out = apply();
    onSettle([...good]);
    return out;
  }

  const hint = el('span', { class: 'end-hint', 'data-min': 'm' }, '');
  const w = desk.add({ id: 'target', kind: 'card', title: 'Target', sizes: ['s', 'm'], widths: { s: 240, m: 280 },
    end: [mini, hint],
    body: [vals, el('div', { class: 'axes', 'data-min': 'm' }, ...sliders.map((s) => s.root)), reach.root,
      el('div', { class: 'cells lastrow' }, button('Home', () => set(home)), ...tail), ...after] });
  return { root: w.root, window: w, set, apply, pose: () => [...good], hint: (text) => put(hint, text),
    home: (h) => { home = [...h]; apply(); } };
}
