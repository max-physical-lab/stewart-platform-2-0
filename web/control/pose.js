// The Target window (a card on the desk; Stream and Move): six sliders set
// the target, [x,y,z mm, roll,pitch,yaw deg] from home (the host's rest pose,
// hello.home: 0 is home, as on the Pose chart), each in its axis's hue (the
// Pose chart's); drawn by the ghost (ghost.js); its reachability under them.
// The target itself is a pose as twin.setPose takes it (about pose 0): what
// drive, onPose, onSettle, set, adopt and pose() carry. Home puts it at home.
// In Move its last row also holds the move's speed and Go (move.js: `tail`).
// Small: the values; collapsed: home or how many axes are off it. A pose
// inside the dragged slider's fresh wall is the target at once (wall.js: sure
// to close); any other waits for the host's answer (the ghost asks
// /api/place: no IK in the browser). An unreachable pose leaves the target at
// the last one the host closed. Each slider
// keeps inside its wall (band.js): the host's ranges at the target, asked
// (onAsk) whenever the target settles — a slider released, Home, a target set
// elsewhere — and by main.js on connect and mode change; while one slider
// moves, the others' bands are for the old target (dimmed until the new ones
// come). What the target does to the machine is the mode's business (main.js).
import { SOFT, current } from './band.js';
import { inWall } from './wall.js';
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
// drive(pose, sure, trail) -> Promise({ok, failed, why} | null: overtaken) draws the target, the host's answer;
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
  let good = [...pose]; // the target: the last pose sure or closed
  let closed = { pose: [...pose], n: 0 }, at = 0, n = 0, open = 0; // the last pose the host closed; the numbers of
  // good, the latest pose and the latest awaiting its answer (0: none)
  let owed = { settle: false, ask: false }; // what waits for that answer (the target it settles on)
  let walls = null; // the last ranges reply taken: {pose (the target asked), lo, hi} (wall.js)
  const reach = note(1);
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const shown = AXES.map((a, k) => { const v = el('b', {}, '0.0'); vals.append(el('span', {}, el('em', {}, dot(k), a[0]), v)); return v; });

  function take(p, m, adopted) {
    good = p;
    at = m;
    reach.set('');
    onPose([...good], { adopted });
    readout();
  }
  // Sure (inside the dragged slider's fresh wall): the target now, the host's answer a check; else on its answer.
  function apply(adopted = false) {
    const p = [...pose], m = ++n, sure = !adopted && inWall(walls, p);
    if (sure) take(p, m, adopted);
    const was = open;
    open = sure ? 0 : m;
    if (was && !open) pay(); // what an earlier pose's answer owed: the target is decided now
    drive(p, sure, sure || adopted).then((r) => { // the host's own target: its legs may trail
      if (r) answered(p, m, r, adopted);
      if (open === m) { open = 0; pay(); }
    });
  }
  // onSettle and the walls (ask) at the target once it is decided: now, or when the latest pose's answer comes
  function owe(what) { owed[what] = true; if (!open) pay(); }
  function pay() {
    const o = owed;
    owed = { settle: false, ask: false };
    if (o.settle) onSettle([...good]);
    if (o.settle || o.ask) ask();
  }
  function answered(p, m, r, adopted) {
    if (r.error) { // no answer (timeout, network): nothing decided; a sure target stays
      if (m >= at) reach.set(`the host did not answer: ${r.error} · the target stays at the last reachable pose`, 'bad');
      return;
    }
    if (r.ok) {
      if (m > closed.n) closed = { pose: p, n: m };
      if (m > at) take(p, m, adopted);
      return;
    }
    if (m < at) return; // a newer target is in effect
    reach.set(`unreachable: ${r.why ?? `leg ${(r.failed ?? []).join(', ')}`} · the target stays at the last reachable pose`, 'bad');
    if (m !== at) return;
    const back = closed.pose, k = ++n; // the host refused a target taken as sure: back to the last it closed
    good = back;
    at = k;
    onPose([...good], { adopted });
    readout();
    drive(back, true);
    owe('settle');
  }
  function readout() { // the target from home: the values, and home or how many axes are off it
    good.forEach((x, k) => put(shown[k], num(x - home[k], 1)));
    const off = good.filter((x, k) => Math.abs(x - home[k]) > 1e-9).length;
    put(mini, off ? `${off} ax${off > 1 ? 'es' : 'is'} off home` : 'home');
  }

  let asked = null, adopting = 0; // the target the bands were last asked for; an adopted one's pending ask
  const track = (i) => AXES.map((a, k) => home[k] + ends(k)[i]);
  const ask = () => { clearTimeout(adopting); asked = [...good]; onAsk([...good], [track(0), track(1)]); };
  const sliders = AXES.map(([name, unit], k) => {
    const s = slider({ label: name, unit, min: ends(k)[0], max: ends(k)[1], step: unit === 'mm' ? 0.5 : 0.25,
      onInput: (x) => { pose[k] = home[k] + x; apply(); sliders.forEach((o, j) => o.stale(j !== k)); },
      onChange: () => owe('settle') });
    s.root.querySelector('label').prepend(dot(k));
    return s;
  });

  // the sliders show the target from home to 0.01 (an adopted pose carries float noise); pose keeps it exact
  const place = (p) => p.forEach((x, k) => { pose[k] = x; sliders[k].set(Math.round((x - home[k]) * 100) / 100 || 0); });
  function set(p) {
    place(p);
    apply();
    owe('settle');
  }
  // the target drawn anew (main.js: a slider mode entered): the sliders on it; a pose still awaiting its
  // answer no longer counts (its late answer is older than this), what it owed is paid at the target
  function redraw() {
    place(good);
    const p = [...good], m = ++n;
    at = m;
    if (open) { open = 0; pay(); }
    drive(p, true).then((r) => r && answered(p, m, r, false));
  }
  // the host's target (sync.js adopter): shown, drawn, not the user's to send
  function adopt(p) {
    if (p.every((x, k) => Math.abs(x - pose[k]) < 1e-9)) return;
    place(p);
    apply(true);
    clearTimeout(adopting); // its walls once it rests (another page's drag moves it every frame)
    adopting = setTimeout(() => owe('ask'), ADOPT_MS);
  }
  place(pose); // the sliders read 0: home
  readout();

  // the host's ranges reply: the bands, if it is for the target asked last (an older one is dropped)
  function ranges(r) {
    if (!asked || !current(r, asked)) return;
    walls = r.refused ? null : { pose: asked, lo: r.lo, hi: r.hi };
    if (r.refused) {
      sliders.forEach((s) => s.band(null));
      reach.set(`past the wall: ${r.refused} · the host stops short of this target`, 'bad');
      return;
    }
    const end = (x, why, k, past) => (why[k] ? x[k] - home[k] : past); // from home, as the slider; no stop: no wall
    sliders.forEach((s, k) => s.band({ lo: end(r.lo, r.why.lo, k, -Infinity), hi: end(r.hi, r.why.hi, k, Infinity) },
      SOFT[AXES[k][1]]));
  }

  const hint = el('span', { class: 'end-hint', 'data-min': 'm' }, '');
  const w = desk.add({ id: 'target', kind: 'card', title: 'Target', sizes: ['s', 'm'], widths: { s: 240, m: 280 },
    end: [mini, hint],
    body: [vals, el('div', { class: 'axes', 'data-min': 'm' }, ...sliders.map((s) => s.root)), reach.root,
      el('div', { class: 'cells lastrow' }, button('Home', () => set(home)), ...tail), ...after] });
  return { root: w.root, window: w, set, adopt, ask, ranges, redraw, pose: () => [...good], hint: (text) => put(hint, text),
    home(h, reach = extent) { // the same target, read from the new home (and the machine's reach)
      walls = null; // every (re)connect: the session, or its motion space, may be new: sure again once its walls come
      if (h.every((x, k) => x === home[k]) && reach.every((v, i) => v.every((x, k) => x === extent[i][k]))) return;
      home = [...h];
      extent = reach.map((v) => [...v]);
      sliders.forEach((s, k) => s.span(...ends(k)));
      place(pose);
      readout();
      ask(); // the bands are drawn from home: asked again
    } };
}
