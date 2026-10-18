// The dark instrument panels of the control page (.dock-right, .dock-bottom)
// and the status (what is happening: its elements go into the System
// panel, system.js), fed one sample per host frame (control/main.js).
// Read-only displays; amber = target / command, sky = actual
// (look/tokens.css).
//
// sample: { t, pose, setpoint, goal, q, qTarget, qd, load, ratio,
//           status: {text, say, detail, tone}, progress: null | {f, label} }
// pose / setpoint / goal are [mm, deg]: the encoders' pose (FK), the host's
// shaped setpoint, and the target (the ghost); q, qTarget, qd crank rad (the
// encoders, commanded), rad/s (the host's estimate from the reads; q, qd null
// before the first read); load per leg: peak |motor torque| of the drive's
// ceiling at the speed it ran (balance/servo.py ceiling), since the last
// sample — 1 = saturated; null where nobody can know it (a real drive has no
// such read: only the simulator reports it).
// limits (hello): rpmMax, the host's motor speed cap; torqueShare, the share
// of the ceiling its planner may use (the meters' tick).
import { stripChart } from './chart.js';
import { num } from './readout.js';
import { el, fold, shut } from './ui.js';

const AXES = ['x', 'y', 'z', 'roll', 'pitch', 'yaw'];
const LEGS = [0, 1, 2, 3, 4, 5];
const RPM = 60 / (2 * Math.PI);
const ALARM_MS = 8000;
const panel = (title, legend, ...children) =>
  el('section', { class: 'panel' }, el('h2', {}, title, legend && el('small', {}, legend)), ...children);
const section = (title, legend) => el('h3', {}, title, legend && el('small', {}, legend));
const swatch =(cls, text) => el('span', { class: cls }, `— ${text} `);
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const ang = (a, b) => Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k])));
// Write only what changed: at 60 Hz most readings repeat, and every DOM write
// costs a style and layout pass.
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const cls = (node, name) => { if (node.className !== name) node.className = name; };
// a text in a box of fixed lines (.keep*): what does not fit is clipped, so the title has it all
const told = (node, text) => { if (node.textContent !== text) node.textContent = node.title = text; };

// A labelled bar against a full scale, with a tick at `limit` (fraction).
function meter(label, klass, limit = null) {
  const fill = el('div', { class: `fill ${klass}` }), val = el('span', { class: 'val' }, '–');
  let width = '';
  const track = el('div', { class: 'track' }, fill, limit && el('div', { class: 'tick', style: `left:${100 * limit}%` }));
  return {
    root: el('div', { class: 'meter' }, el('span', { class: 'muted' }, label), track, val),
    set(f, text, alarm = false) {
      // compared with what was written: the style reads back normalized ('50.0%' -> '50%')
      const w = `${Math.min(100, Math.max(0, 100 * f)).toFixed(1)}%`;
      if (w !== width) fill.style.width = width = w;
      cls(fill, `fill ${klass}${alarm ? ' alarm' : ''}`);
      put(val, text);
    },
  };
}

// rows: [[label, cls]] × cols: header labels -> {root, set(r, values, rowDigits?)};
// digits per column unless rowDigits is given; label: the label column's
// width (ch). The columns are fixed (look/components.css): no value resizes one.
function grid(cols, rows, digits, label) {
  const cells = rows.map(() => cols.map(() => el('td', {}, '–')));
  const root = el('table', { class: 'grid', style: `--label: ${label}ch` },
    el('tr', {}, el('th', {}, ''), ...cols.map((c) => el('th', {}, c))),
    ...rows.map(([label, cls], r) => el('tr', { class: cls }, el('td', {}, label), ...cells[r])));
  return {
    root,
    set: (r, values, rowDigits = null) => values.forEach((v, c) => {
      const d = rowDigits ?? digits[c] ?? digits[0];
      put(cells[r][c], num(v, d));
    }),
  };
}

export function makeDash(right, bottom, { rpmMax, torqueShare }) {
  // ---- status ----
  // fixed lines (look/components.css): the word, three of say (the System panel is narrow), two
  // of detail, one each of clock and alarm; placed by the page (system.js)
  const word = el('div', { class: 'big' }, 'idle'), say = el('div', { class: 'say keep3' }, '');
  const detail = el('div', { class: 'muted keep2' }, '');
  const clock = el('div', { class: 'muted line' }, ''), alarm = el('div', { class: 'alarm keep2' }, '');
  const status = { word, say, alarm, detail, clock };

  // ---- tracking: how far the machine is behind its command and its target ----
  const track = stripChart({ series: [{ color: '--amber' }, { color: '--sky' }], floor: 0.05, unit: 'mm' });
  const trackNow = el('div', { class: 'muted keep2' }, '');
  const tracking = [section('Tracking', el('span', {}, swatch('hot', 'to target'), swatch('cool', 'lag'))), track.root, trackNow];

  // ---- drives: per-leg load of the speed-dependent ceiling (tick: the
  // planner's share); the chart adds the fastest motor against the smooth-speed limit ----
  const torque = LEGS.map((i) => meter(`τ L${i}`, '', torqueShare));
  const load = stripChart({ series: [{ color: '--amber' }, { color: '--sky' }], height: 84, floor: 1, unit: '%' });
  const drives = [section('Drives', el('span', {}, swatch('hot', 'load max'), swatch('cool', `ω max of ${rpmMax}`))),
    ...torque.map((m) => m.root), load.root];

  // ---- per-leg crank table: joint-space tracking ----
  const cranks = grid(['crank °', 'error °', 'motor RPM'], LEGS.map((i) => [`L${i}`, '']), [2, 3, 0], 3);

  // one panel, folded to its title on demand
  const toggle = el('button', { class: 'btn', title: 'collapse / expand' });
  const body = el('div', { class: 'fold' }, el('div', {}, ...tracking, ...drives, section('Cranks'), cranks.root));
  const machine = el('section', { class: 'panel' }, el('h2', {}, 'Machine', toggle), body);
  fold(toggle, 'stewart.machine', true, (on) => shut(body, !on));
  right.append(machine);

  // ---- bottom: pose strip and timeline ----
  const pose = grid(AXES, [['target', 'hot'], ['command', ''], ['actual', 'cool'], ['lag', 'muted']], [2], 8);
  const timeline = meter('time', '');
  const strip = panel('Pose', 'mm · deg', pose.root, timeline.root);
  bottom.append(strip);

  function update(s) {
    put(word, s.status.text);
    cls(word, `big ${s.status.tone ?? ''}`);
    told(say, s.status.say ?? '');
    told(detail, s.status.detail ?? '');
    put(clock, `t ${num(s.t, 2)} s`);

    const toGoal = dist(s.pose, s.goal), lag = dist(s.pose, s.setpoint);
    track.push(s.t, [toGoal, lag]);
    put(trackNow, `to target ${num(toGoal, 2, 6)} mm ${num(ang(s.pose, s.goal), 2, 5)}°`
      + `\nlag       ${num(lag, 3, 6)} mm ${num(ang(s.pose, s.setpoint), 3, 5)}°`);

    const rpm = s.qd ? s.qd.map((w) => Math.abs(w) * s.ratio * RPM) : null;
    const deg = 180 / Math.PI;
    LEGS.forEach((i) => {
      if (s.load) torque[i].set(s.load[i], `${num(100 * s.load[i], 0)} %`, s.load[i] > 0.95);
      else torque[i].set(0, '–');
      if (s.q && s.qTarget && rpm) cranks.set(i, [s.q[i] * deg, (s.q[i] - s.qTarget[i]) * deg, rpm[i]]);
    });
    if (rpm) load.push(s.t, [s.load ? 100 * Math.max(...s.load) : NaN, (100 * Math.max(...rpm)) / rpmMax]);

    pose.set(0, s.goal);
    pose.set(1, s.setpoint);
    pose.set(2, s.pose);
    pose.set(3, s.pose.map((x, k) => x - s.setpoint[k]), 3);
    // its row stays reserved when idle: the strip keeps one height (the view is centered on it, camera.js)
    const vis = s.progress ? '' : 'hidden';
    if (timeline.root.style.visibility !== vis) timeline.root.style.visibility = vis;
    if (s.progress) timeline.set(s.progress.f, s.progress.label);
  }

  // A new mode or run: the charts start empty.
  function reset(text = 'idle') {
    track.reset();
    load.reset();
    word.textContent = text;
    word.className = 'big';
    say.textContent = detail.textContent = clock.textContent = trackNow.textContent = say.title = detail.title = '';
    timeline.root.style.visibility = 'hidden';
  }

  reset();
  // a message (an error, a refused command): shown for a while (sticky: until the next one)
  // sticky: stays until the next alert (a session that stopped)
  let alarmTimer = 0, stuck = false;
  function alert(text, sticky = false) {
    told(alarm, text); // two lines kept: a longer one whole on hover
    stuck = sticky;
    clearTimeout(alarmTimer);
    if (!sticky) alarmTimer = setTimeout(() => told(alarm, ''), ALARM_MS);
  }
  return { update, reset, alert, sticky: () => stuck, status };
}
