// The Target window (a card on the desk; Stream and Move): six sliders set
// the target, [x,y,z mm, roll,pitch,yaw deg] from home (the host's rest pose,
// hello.home: 0 is home, as on the Pose chart), each in its axis's hue (the
// Pose chart's); drawn by the ghost (ghost.js); its reachability under them.
// The target itself is a pose as twin.setPose takes it (about pose 0): what
// drive, onPose, onSettle, set, adopt and pose() carry. Home puts it at home.
// In Move its last row also holds the move's speed and Go (move.js: `tail`).
// Small: the values; collapsed: home or how many axes are off it. An
// unreachable pose leaves the target at the last reachable one. Each slider
// keeps inside its wall (band.js): the host's ranges at the target, asked
// (onAsk) whenever the target settles — a slider released, Home, a target set
// elsewhere — and by main.js on connect and mode change. A slider's band holds
// only while the other five axes are where it was computed (its interval is
// along its axis with them fixed): otherwise it is stale, dimmed and not
// clamped to (the host's walk stops at the wall) until the new ones come.
// What the target does to the machine is the mode's business (main.js).
import { SOFT, current } from './band.js';
import { num } from './readout.js';
import { button, el, note, slider } from './ui.js';

// The axes; each slider's track spans the machine's reach along it: the motion
// space's certified extremes (hello.space, motion_space.json extents), from home.
const AXES = [['x', 'mm'], ['y', 'mm'], ['z', 'mm'], ['roll', '°'], ['pitch', '°'], ['yaw', '°']];
const ADOPT_MS = 250; // an adopted target asks for its walls once it has rested this long
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const dot = (k) => el('i', { class: 'dot', style: `background: var(--pose-${AXES[k][0]}-ink)` });

// home: the host's rest pose (hello.home), where the target starts; extent: [lo, hi] (hello.space),
// the tracks' ends (absolute; shown from home, rounded inward to 0.01);
// drive(pose) -> {ok, crankDeg, failed} puts the target somewhere;
// onPose(pose, {adopted}) while it changes (reachable only; adopted: taken from the host, not the user's),
// onSettle(pose) once a slider settles; onAsk(pose, box): the host's ranges are wanted there, within
// box [lo, hi] (the tracks: no walk past them; answered by ranges(reply));
// tail: nodes after Home on the last row (Move's speed and Go), after: under it (its lines).
export function posePanel(desk, { home: start, extent: reach0, drive, onPose = () => {}, onSettle = () => {},
  onAsk = () => {}, tail = [], after = [] }) {
  let home = [...start]; // the host's rest pose
  let extent = reach0.map((v) => [...v]); // the machine's reach per axis [lo, hi], absolute
  const ends = (k) => [Math.ceil((extent[0][k] - home[k]) * 100) / 100, Math.floor((extent[1][k] - home[k]) * 100) / 100];
  const pose = [...home];
  let good = [...pose]; // the last reachable target
  let hosts = false; // the target is the host's (adopted: where it holds, maybe a rest Enable kept), not the user's
  const reach = note(1);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const shown = AXES.map((a, k) => { const v = el('b', {}, '0.0'); vals.append(el('span', {}, el('em', {}, dot(k), a[0]), v)); return v; });

  function apply(adopted = false) {
    const out = drive(pose);
    if (out.ok) {
      good = [...pose];
      hosts = adopted;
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

  let asked = null, askedHosts = false, adopting = 0; // the target the bands were last asked for (and whose); an adopted one's pending ask
  let banded = null; // the pose the bands shown were computed at
  // each slider's band, stale unless the other five axes are where it was computed
  const mark = () => sliders.forEach((s, j) => s.stale(!banded || pose.some((x, i) => i !== j && Math.abs(x - banded[i]) > 1e-9)));
  const track = (i) => AXES.map((a, k) => home[k] + ends(k)[i]);
  const ask = () => { clearTimeout(adopting); asked = [...good]; askedHosts = hosts; onAsk([...good], [track(0), track(1)]); };
  const sliders = AXES.map(([name, unit], k) => {
    const s = slider({ label: name, unit, min: ends(k)[0], max: ends(k)[1], step: unit === 'mm' ? 0.5 : 0.25,
      onInput: (x) => { pose[k] = home[k] + x; apply(); mark(); },
      onChange: () => { onSettle([...good]); ask(); } });
    s.root.querySelector('label').prepend(dot(k));
    return s;
  });

  // the sliders show the target from home to 0.01 (an adopted pose carries float noise); pose keeps it exact
  const place = (p) => { p.forEach((x, k) => { pose[k] = x; sliders[k].set(Math.round((x - home[k]) * 100) / 100 || 0); }); mark(); };
  function set(p) {
    place(p);
    const out = apply();
    onSettle([...good]);
    ask();
    return out;
  }
  // the host's target (sync.js adopter): shown, drawn, not the user's to send
  function adopt(p) {
    if (p.every((x, k) => Math.abs(x - pose[k]) < 1e-9)) return;
    place(p);
    apply(true);
    clearTimeout(adopting); // its walls once it rests (another page's drag moves it every frame)
    adopting = setTimeout(ask, ADOPT_MS);
  }
  place(pose); // the sliders read 0: home
  readout();

  // the host's ranges reply: the bands, if it is for the target asked last (an older one is dropped)
  function ranges(r) {
    if (!asked || !current(r, asked)) return;
    if (r.refused) {
      sliders.forEach((s) => s.band(null));
      reach.set(askedHosts ? `outside the motion space: the platform rests here (${r.refused}) · Go or Stream takes the way out`
        : `past the wall: ${r.refused} · the host stops short of this target`, 'bad');
      return;
    }
    const end = (x, why, k, past) => (why[k] ? x[k] - home[k] : past); // from home, as the slider; no stop: no wall
    sliders.forEach((s, k) => s.band({ lo: end(r.lo, r.why.lo, k, -Infinity), hi: end(r.hi, r.why.hi, k, Infinity) },
      SOFT[AXES[k][1]]));
    banded = [...asked];
    mark(); // a slider moved since it was asked: the others' bands are already old
  }

  const hint = el('span', { class: 'end-hint', 'data-min': 'm' }, '');
  const w = desk.add({ id: 'target', kind: 'card', title: 'Target', sizes: ['s', 'm'], widths: { s: 240, m: 280 },
    end: [mini, hint],
    body: [vals, el('div', { class: 'axes', 'data-min': 'm' }, ...sliders.map((s) => s.root)), reach.root,
      el('div', { class: 'cells lastrow' }, button('Home', () => set(home)), ...tail), ...after] });
  // a plate dragged in the view (drag.js): the user's target as the pointer moves, no walls asked until set()
  const follow = (p) => { place(p); return apply(); };
  return { root: w.root, window: w, set, follow, adopt, ask, ranges, pose: () => [...good], hint: (text) => put(hint, text),
    home(h, reach = extent) { // the same target, read from the new home (and the machine's reach)
      if (h.every((x, k) => x === home[k]) && reach.every((v, i) => v.every((x, k) => x === extent[i][k]))) return;
      home = [...h];
      extent = reach.map((v) => [...v]);
      sliders.forEach((s, k) => s.span(...ends(k)));
      place(pose);
      readout();
      ask(); // the bands are drawn from home: asked again
    } };
}
