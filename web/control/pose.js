// The Target window (a card on the desk; Stream and Move): six sliders set
// the target, [x,y,z mm, roll,pitch,yaw deg] from home (the host's rest pose,
// hello.home: 0 is home, as on the Pose chart), each in its axis's hue (the
// Pose chart's); drawn by the ghost (ghost.js); its reachability under them.
// The target itself is a pose as twin.setPose takes it (about pose 0): what
// drive, onPose, onSettle, set, adopt and pose() carry. Home puts it at home.
// In Move its last row also holds the move's speed and Go (move.js: `tail`).
// Small: the values; collapsed: home or how many axes are off it. An
// unreachable pose leaves the target at the last reachable one. What the
// target does to the machine is the mode's business (main.js).
import { num } from './readout.js';
import { button, el, note, slider } from './ui.js';

// Slider spans about home (UI ranges, not geometry): wider than the assumed
// task space (±25 mm, tilt ±15°, yaw ±20° about home) so the reach boundary
// can be explored.
const AXES = [
  ['x', 'mm', 50], ['y', 'mm', 50], ['z', 'mm', 40],
  ['roll', '°', 30], ['pitch', '°', 30], ['yaw', '°', 40],
];
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const dot = (k) => el('i', { class: 'dot', style: `background: var(--pose-${AXES[k][0]}-ink)` });

// home: the host's rest pose (hello.home), where the target starts;
// drive(pose) -> {ok, crankDeg, failed} puts the target somewhere;
// onPose(pose, {adopted}) while it changes (reachable only; adopted: taken from the host, not the user's),
// onSettle(pose) once a slider settles;
// tail: nodes after Home on the last row (Move's speed and Go), after: under it (its lines).
export function posePanel(desk, { home: start, drive, onPose = () => {}, onSettle = () => {}, tail = [], after = [] }) {
  let home = [...start]; // the host's rest pose
  const pose = [...home];
  let good = [...pose]; // the last reachable target
  const reach = note(1);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const shown = AXES.map((a, k) => { const v = el('b', {}, '0.0'); vals.append(el('span', {}, el('em', {}, dot(k), a[0]), v)); return v; });

  function apply(adopted = false) {
    const out = drive(pose);
    if (out.ok) {
      good = [...pose];
      reach.set('');
      onPose([...good], { adopted });
    } else {
      reach.set(`unreachable: leg ${out.failed.join(', ')} · the target stays at the last reachable pose`, 'bad');
    }
    readout();
    return out;
  }
  function readout() { // the target from home: the values, and home or how many axes are off it
    good.forEach((x, k) => put(shown[k], num(x - home[k], 1)));
    const off = good.filter((x, k) => Math.abs(x - home[k]) > 1e-9).length;
    put(mini, off ? `${off} ax${off > 1 ? 'es' : 'is'} off home` : 'home');
  }

  const sliders = AXES.map(([name, unit, span], k) => {
    const s = slider({ label: name, unit, min: -span, max: span, step: unit === 'mm' ? 0.5 : 0.25,
      onInput: (x) => { pose[k] = home[k] + x; apply(); },
      onChange: () => onSettle([...good]) });
    s.root.querySelector('label').prepend(dot(k));
    return s;
  });

  // the sliders show the target from home to 0.01 (an adopted pose carries float noise); pose keeps it exact
  const place = (p) => p.forEach((x, k) => { pose[k] = x; sliders[k].set(Math.round((x - home[k]) * 100) / 100 || 0); });
  function set(p) {
    place(p);
    const out = apply();
    onSettle([...good]);
    return out;
  }
  // the host's target (sync.js adopter): shown, drawn, not the user's to send
  function adopt(p) {
    if (p.every((x, k) => Math.abs(x - pose[k]) < 1e-9)) return;
    place(p);
    apply(true);
  }
  place(pose); // the sliders read 0: home
  readout();

  const hint = el('span', { class: 'end-hint', 'data-min': 'm' }, '');
  const w = desk.add({ id: 'target', kind: 'card', title: 'Target', sizes: ['s', 'm'], widths: { s: 240, m: 280 },
    end: [mini, hint],
    body: [vals, el('div', { class: 'axes', 'data-min': 'm' }, ...sliders.map((s) => s.root)), reach.root,
      el('div', { class: 'cells lastrow' }, button('Home', () => set(home)), ...tail), ...after] });
  return { root: w.root, window: w, set, adopt, pose: () => [...good], hint: (text) => put(hint, text),
    home(h) { // the same target, read from the new home
      if (h.every((x, k) => x === home[k])) return;
      home = [...h];
      place(pose);
      readout();
    } };
}
