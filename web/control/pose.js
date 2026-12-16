// Size: 184 lines, over the 150 target (Phase 9 checked, kept whole): posePanel is one closure over the sliders, their bands and the target
// bridge (home, extent, good, hosts, owed); a split would pass that state between modules.
// Pose control's six-axis template (posecontrol.js; Stream and Move: one template, user 11-30): six sliders set
// the target, [x,y,z mm, roll,pitch,yaw deg] from home (the host's rest pose,
// hello.home: 0 is home, as on the Pose chart), each in its axis's hue (the
// Pose chart's); drawn by the ghost (ghost.js); its reachability under them.
// The target itself is a pose as twin.setPose takes it (about pose 0): what
// onPose, onSettle, set, adopt and pose() carry. Home puts it at home.
// In Move its last row also holds the move's speed and Go (move.js: `tail`).
// Small: the values; collapsed: home or how many axes are off it. Whether a
// pose is the target, and what the ghost shows, is target.js's to decide: a
// pose inside the dragged slider's fresh wall at once (wall.js: sure to
// close), any other on the host's answer (/api/place: no IK in the browser);
// an unreachable pose leaves the target at the last one the host closed. Each slider
// keeps inside its wall (band.js): the host's ranges at the target, asked
// (onAsk) whenever the target settles — a slider released, Home, a target set
// elsewhere — and by main.js on connect and mode change. A slider's band holds
// only while the other five axes are where it was computed (its interval is
// along its axis with them fixed): otherwise it is stale, dimmed and not
// clamped to (the host's walk stops at the wall) until the new ones come.
// What the target does to the machine is the mode's business (main.js).
import { setVar } from './style.js';
import { policy } from './policy.js';
import { SOFT, current } from './band.js';
import { makeTarget } from './target.js';
import { AXES, usableReach } from './poseaxes.js';
import { inWall } from './wall.js';
import { num } from 'hwc/ui/format.js';
import { outOfReach } from './status.js';
import { button, el, lockNode, put, retitle, slider } from './ui.js';
import { inlineNote, stateWord } from './notice/index.js';

const NO_REACH = 'the machine reports no usable reach: the sliders wait for it';
const dot = (k) => setVar(el('i', { class: 'dot' }), '--dot-ink', `var(--pose-${AXES[k][0]}-ink)`);

// home: the host's rest pose (hello.home), where the target starts; extent: [lo, hi] (hello.space),
// the tracks' ends (absolute; shown from home, rounded inward to 0.01);
// host(body, signal) -> Promise(the host's /api/place answer); show({plate, legs}) draws the ghost
// (target.js: what to show); timing: {now, later} (tests);
// onPose(pose, {adopted}) while it changes (reachable only; adopted: the host's own, not the user's);
// stream(pose) -> sent: Stream's send (target.js decides when: streaming(on), retell()),
// onDecided() whenever the sliders' latest pose is decided (target.js: decided()); onSettle(pose) once a slider settles; onAsk(pose, box): the host's ranges are wanted there, within
// box [lo, hi] (the tracks: no walk past them; answered by ranges(reply));
// tail: nodes after Home on the last row (Move's speed and Go), after: under it (its lines).
export function posePanel({ home: start, extent: reach0, host, show = (..._a) => {}, timing = {}, onPose = (..._a) => {},
  stream = () => false, onDecided = () => {},
  onSettle = (..._a) => {}, onAsk = (..._a) => {}, tail = [], after = [],
  reason }) {
  if (typeof reason !== 'function')
    throw new TypeError('posePanel: reason is the window reason-slot lane (notice/index.js reasonSlot().lane(rank, { visible }))');
  let home = [...start]; // the host's rest pose
  // the machine's reach per axis [lo, hi], absolute; until a usable reach comes (a first hello without one): a zero-width track at home
  let extent = usableReach(reach0) ? reach0.map((v) => [...v]) : [[...start], [...start]];
  let unset = !usableReach(reach0); // no usable reach yet: the zero-width track is rebuilt from each new home, and boot says so
  const ends = (k) => [Math.ceil((extent[0][k] - home[k]) * 100) / 100, Math.floor((extent[1][k] - home[k]) * 100) / 100];
  const pose = [...home]; // the sliders' pose (absolute)
  let good = [...pose]; // the target (target.js decides it)
  let hosts = false; // the target is the host's (adopted: where it holds, maybe a rest Enable kept), not the user's
  let owed = { settle: false, ask: false }; // what waits for the latest pose's verdict (the target it settles on)
  let walls = null; // the last ranges reply taken: {pose (the target asked), lo, hi} (wall.js)
  const reachNote = inlineNote(1);
  if (unset)
    reachNote.set(NO_REACH, 'bad');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const vals = el('div', { class: 'vals', 'data-only': 's' });
  const shown = AXES.map((a, k) => {
    const v = el('b', {}, '0.0');
    vals.append(el('span', {}, el('em', {}, dot(k), a[0]), v));
    return v;
  });
  const target = makeTarget({ start: pose, place: host, onShow: show, onStream: stream, ...timing,
    onTarget: (g, { adopted, back }) => {
      good = g;
      hosts = adopted; // whose the target is (a revert: whose the pose it went back to was)
      onPose([...good], { adopted });
      readout();
      if (back)
        owe('settle');
    },
    onNote: (text) => reachNote.set(text, text ? 'bad' : undefined), onDecided: () => {
      pay();
      onDecided();
    } });

  // the sliders' pose to target.js: sure inside the dragged slider's fresh wall; adopted: the host's own target;
  // sent: the caller streamed it to the host itself -> {ok: the target now, pending: the host's answer decides}
  function apply(adopted = false, sent = false) {
    const p = [...pose];
    return target.input(p, { sure: !adopted && inWall(walls, p), adopted, sent });
  }
  // onSettle and the walls (ask) at the target once it is decided: now, or when the latest pose's answer comes
  function owe(what) {
    owed[what] = true;
    if (target.decided())
    pay();
  }
  function pay() {
    const o = owed;
    owed = { settle: false, ask: false };
    if (o.settle)
      onSettle([...good]);
    if (o.settle || o.ask)
      ask();
  }
  function readout() { // the target from home: the values, and home or how many axes are off it
    good.forEach((x, k) => put(shown[k], num(x - home[k], 1)));
    const off = good.filter((x, k) => Math.abs(x - home[k]) > 1e-9).length;
    put(mini, off ? `${off} ax${off > 1 ? 'es' : 'is'} off home` : 'home');
  }

  let asked = null, askedHosts = false, adopting = 0; // the target the bands were last asked for (and whose); an adopted one's pending ask
  // each slider's band, stale unless the other five axes are where it was computed (walls.pose)
  const mark = () => sliders.forEach((s, j) => s.stale(!walls || pose.some((x, i) => i !== j && Math.abs(x - walls.pose[i]) > 1e-9)));
  const track = (i) => AXES.map((a, k) => home[k] + ends(k)[i]);
  const ask = () => {
    policy.clear(adopting);
    asked = [...good];
    askedHosts = hosts;
    onAsk([...good], [track(0), track(1)]);
  };
  const sliders = AXES.map(([name, unit], k) => {
    const s = slider({ label: name, unit, min: ends(k)[0], max: ends(k)[1], step: unit === 'mm' ? 0.5 : 0.25,
      onInput: (x) => {
        pose[k] = home[k] + x;
        apply();
        mark();
      },
      onChange: () => owe('settle') });
    s.root.querySelector('label').prepend(dot(k));
    return s;
  });

  // the sliders show the target from home to 0.01 (an adopted pose carries float noise); pose keeps it exact
  const place = (p) => {
    p.forEach((x, k) => {
    pose[k] = x;
    sliders[k].set(Math.round((x - home[k]) * 100) / 100 || 0);
  });
    mark();
  };
  function set(p) {
    place(p);
    const r = apply();
    owe('settle');
    return r;
  }
  // a plate dragged in the view (drag.js): the target as the pointer moves, no walls asked until set(); sent: the
  // drag streamed it itself (the host has it; the page leads again from the user's next input) — false while
  // paused: the page leads, so a resume tells it (retell)
  const follow = (p, sent = true) => {
    place(p);
    return apply(false, sent);
  };
  // main.js: a slider mode entered: the sliders on the target, shown and asked anew, its walls asked;
  // left: nothing asked or shown (the host's target is the ghost)
  function redraw() {
    place(good);
    owed = { settle: false, ask: false };
    target.redraw();
    ask();
  }
  // the host's target (sync.js adopter): shown, drawn, not the user's to send
  function adopt(p) {
    if (p.every((x, k) => Math.abs(x - pose[k]) < 1e-9))
      return;
    place(p);
    apply(true);
    policy.clear(adopting); // its walls once it rests (another page's drag moves it every frame)
    adopting = policy.after(() => owe('ask'), policy.pose.adopt);
  }
  place(pose); // the sliders read 0: home
  readout();

  // the host's ranges reply: the bands, if it is for the target asked last (an older one is dropped)
  function ranges(r) {
    if (!asked || !current(r, asked))
      return;
    walls = r.refused ? null : { pose: asked, lo: r.lo, hi: r.hi };
    if (r.refused) {
      sliders.forEach((s) => s.band(null));
      reachNote.set(outOfReach(askedHosts ? `outside the motion space: the platform rests here (${r.refused}) · Go or Stream takes the way out`
        : `past the wall: ${r.refused} · the host stops short of this target`), 'bad');
      return;
    }
    const end = (x, why, k, past) => (why[k] ? x[k] - home[k] : past); // from home, as the slider; no stop: no wall
    sliders.forEach((s, k) => s.band({ lo: end(r.lo, r.why.lo, k, -Infinity), hi: end(r.hi, r.why.hi, k, Infinity) },
      SOFT[AXES[k][1]]));
    mark(); // a slider moved since it was asked: the others' bands are already old
  }

  const hint = el('span', { class: 'end-hint', 'data-min': 'm' }, '');
  const rest = button('Rest', () => set(home), { title: 'Rest: sets the target to the rest pose' }); // the rest pose as the target (in Stream: the machine goes there)
  const root = el('section', { class: 'joystick' }, vals,
    el('div', { class: 'axes', 'data-min': 'm', 'data-verb': 'stream', 'data-widget': 'target.sliders' }, ...sliders.map((s) => s.root)), reachNote.root,
    el('div', { class: 'cells lastrow' }, rest, ...tail), ...after);
  // the sliders and Rest are locked while a command would be refused (main.js: why); unlocked: null
  const lock = (why) => {
    for (const s of sliders)
      s.lock(why || null);
    lockNode(rest, why || null);
    reason(why || null); // the window's reason line says the top-most lock's words (notice/index.js reasonSlot)
  };
  return { root, end: [mini, hint], set, follow, adopt, lock, failed: (msg) => reachNote.set(msg, 'bad'), ask, ranges, redraw, idle: () => target.idle(), pose: () => [...good], decided: () => target.decided(), hint: (text) => stateWord(hint, text),
    streaming: (on) => {
      target.streaming(on);
      retitle(rest, on ? 'Rest: moves the machine to its rest pose (Stream: live)' : 'Rest: sets the target to the rest pose');
    },
    retell: () => target.retell(), leads: () => target.leads(),
    home(h, reach) { // the same target, read from the new home (and the machine's reach; none: the last one)
      walls = null; // every (re)connect: the session, or its motion space, may be new: sure again once its walls come
      target.forget(); // and its answers (asked anew when main.js sets the mode again: redraw)
      // a reach with a missing or non-finite extreme keeps the last one: a span needs finite ends (the slider refuses NaN, and so would the ranges box)
      const usable = usableReach(reach);
      if (h.every((x, k) => x === home[k]) && (!usable || reach.every((v, i) => v.every((x, k) => x === extent[i][k]))))
        return;
      home = [...h];
      if (usable) {
        extent = reach.map((v) => [...v]);
        if (unset) {
          unset = false;
          reachNote.set('');
        }
      } else if (unset)
        extent = [[...h], [...h]]; // still no reach: the zero-width track at the new home (a span from the old home throws)
      sliders.forEach((s, k) => s.span(...ends(k)));
      place(pose);
      readout(); // the bands (drawn from home) are asked again by the redraw that follows every hello
    } };
}
