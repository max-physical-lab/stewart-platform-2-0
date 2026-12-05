import { laneFor } from './control_lane.mjs';
// The drivers of the golden table (control_golden_messages.mjs): each runs one control through its own module, with the link's real
// wire (web/control/link.js over a fake socket: the messages the host would receive are what the socket was sent). Keyed by row id; each returns the
// messages its trigger put on the wire. Imports come after install() (the page's modules read the DOM when they load).
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { mock } from 'node:test';
import { install, listeners } from './dom.mjs';
import { POSE } from './control_golden_messages.mjs';
import { confirmed } from './control_rows.mjs';
import { FakeSocket, sockets } from './control_fakes.mjs';

install();
globalThis.WebSocket = FakeSocket;
globalThis.location = { protocol: 'http:', host: 'golden' };
Object.defineProperty(document, 'hidden', { value: true, configurable: true }); // no playout: every message as it comes
globalThis.document.addEventListener ??= () => {};
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
mock.timers.enable({ apis: ['setTimeout', 'setInterval'] }); // the link's watchdog and the cards' timers: no real clock

const { makeLink } = await import('../web/control/link.js');
const { startMsg, moveMsg } = await import('../web/control/bench/legs.js');
const { askRanges, paused } = await import('../web/control/sync.js');
const { command } = await import('../web/control/catch/throwspec.js');
const { setVerbs } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const { makeLease } = await import('../web/control/lease.js');
const { powerCard } = await import('../web/control/power.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { movePanel } = await import('../web/control/move.js');
const { pauseControl } = await import('../web/control/pause.js');
const { compareWindow } = await import('../web/control/compare/window.js');
const { shadowTwin } = await import('../web/control/compare/shadow.js');
const { legsPanel } = await import('../web/control/panels/legs.js');
const { jobCard } = await import('../web/control/calibrate/job.js');
const { legsCard } = await import('../web/control/calibrate/legs.js');
const { historyCard } = await import('../web/control/calibrate/history.js');
const { visionCal } = await import('../web/control/calibrate/vision.js');
const { wiringCard } = await import('../web/control/calibrate/wiring.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
const { makeFeed } = await import('../web/control/chart/timechart.js');
const { disturbCard } = await import('../web/control/disturb/card.js');
const { makeConsole } = await import('../web/control/console.js');
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { attachWeight } = await import('../web/control/disturb/gweight.js');
const { makePins } = await import('../web/control/disturb/pins.js');
const { pitcherCard } = await import('../web/control/catch/pitcher.js');

// the host's hello.verbs rows (the calibrate tests' fixture: the bounds and defaults verbMsg checks and fills)
setVerbs(JSON.parse(readFileSync(fileURLToPath(new URL('./verb_rows.json', import.meta.url)), 'utf8')));
const REV = 7;
const STATUS = { rev: REV, legmap: [1, 2, 3, 4, 5, 6], zero: [0.1, 0.2, 0.3, 0.4, 0.5, 0.6], turns: [0, 0, 0, 0, 0, 0], current_ma: 800, trim_pending: null };

// a fresh line that is up: its wire is the socket's sent list (taken, then emptied, by wire())
// the walls' ask as web/control/main.js makes it (sync.js askRanges): a slider mode on a live link, with the ranges verb
const RANGES_ASK = { slider: true, up: true, hasRanges: true, pose: POSE, box: [[0, 1], [0, 1], [0, 1], [0, 0], [0, 0], [0, 0]], onRefused: () => {} };
function line() {
  const link = makeLink({});
  const sock = sockets.at(-1);
  sock.open();
  return { link, wire: () => sock.sent.splice(0) };
}
// a desk stub: a card's body is a section, kept as `last` so a driver can find its controls
function desk() {
  const d = { last: null, add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? []), ...(o.end ?? [])); d.last = root; return { root, show() {} }; } };
  return d;
}
const buttonNamed = (root, label) => [...root.querySelectorAll('button')].find((n) => n.textContent === label);
const byAria = (root, label) => root.querySelectorAll("*").find((n) => n.getAttribute?.('aria-label') === label);
function click(root, label) {
  const b = buttonNamed(root, label) ?? byAria(root, label);
  if (!b) throw new Error(`no control "${label}"`);
  b.dispatchEvent(new Event('click'));
}

// ---- lease (lease.js): the chip's renewal and its take ----
function leaseDriver(frame) {
  const { link, wire } = line();
  let t = 0;
  const l = makeLease({ send: link.send, up: link.up, visible: () => true, clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  frame(l);
  return { wire, l };
}

// ---- power (power.js) ----
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
function powerDriver(state, codes, act) {
  const { link, wire } = line();
  let t = 0;
  const c = powerCard(desk(), link.send, { clock: () => t, later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'reboot' }] });
  c.frame(P(state), codes);
  act(c.root, (ms) => { t += ms; });
  return wire();
}

// ---- crank-level legs bench (web/control/panels/legs.js) ----
function legsDriver(act) {
  const { link, wire } = line();
  const d = desk();
  const p = legsPanel(d, link.send);
  p.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 20 } });
  act(d.last);
  return wire();
}

// ---- calibrate (calibrate/*.js): every read and write is a cmd.run ----
const calibrateDriver = (make, act) => { const { link, wire } = line(); act(make(link.send)); return wire(); };

// ---- disturb (disturb/*.js): the hands on the 3D view, the weight, the ✕ chips and the card ----
const CAPS = { stream: { force: 10, torque: 1, ball: 10, base: 1 }, hit: { force: 10, torque: 1, ball: 10, base: 1 } };
const ev = (x, y, extra = {}) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false, ...extra });
function atTime(t, fn) { // performance.now is the gesture's clock: pinned to t (ms) while fn runs
  const real = performance.now;
  performance.now = () => t;
  try { return fn(); } finally { performance.now = real; }
}
// a hand on a target of the Disturb tool (key: plate | rim | ball | table): the press's claim (router), the hand's moves and release.
// rest: {at, ms} lets the page's timers run for ms just before move `at` (the release is move moves.length): the hand resting, the stream's
// beat. The ms are literals, not BEAT_MS: a beat-period mutant must change the beats the rest produces. The plate's xy is the event's
// own (clientX, clientY), so a rim drag's angle is the pointer's; normal: the plate's (up); dir: the dock's arrow; twist: the rim's sign.
function hand(kind, moves, release, rest = null, { key = 'plate', normal = [0, 0, 1], dir = 0, twist = 1 } = {}) {
  const { link, wire } = line();
  let claimed = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use() {} };
  const hud = { ring() {}, arrow() {}, twist() {}, ripple() {}, say() {}, clearSay() {}, result() {}, hover() {} };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const xy = key === 'plate' || key === 'rim' ? [0, 0] : undefined;
  const picker = { pick: () => ({ key, P: P0, xy }), flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }), plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => { const v = normal.slice(); return { negate() { for (let i = 0; i < 3; i++) v[i] = -v[i]; return this; }, toArray: () => v.slice() }; } };
  const state = { pct: 100, kind, lift: false, dir, twist };
  attachGesture({}, loads, hud, picker, router, { send: link.send, enabled: () => true, caps: () => CAPS, state: () => state, set() {}, windS: () => 2, ui() {} });
  atTime(1000, () => {
    const h = claimed.claim(ev(0, 0));
    moves.forEach(([t, e, ticks], i) => {
      if (rest?.at === i) mock.timers.tick(rest.ms);
      atTime(t, () => { h.move(e); if (ticks) mock.timers.tick(ticks); });
    });
    if (rest?.at === moves.length) mock.timers.tick(rest.ms);
    atTime(1000 + 25 * (moves.length + 1), () => h.up(release));
  });
  return wire();
}
// (a move may be [t, e, ticks]: the page's timers run ticks ms at that move's pinned time, after it)
// the wiggle of the hand on the plate's plane (2 Hz for 3 s, 25 ms a move), and on the rim's angle (the sweep follows it)
const sineMoves = () => Array.from({ length: 120 }, (_, i) => [1010 + 25 * i, ev(30 * Math.sin(2 * Math.PI * 2 * i * 0.025), 0)]);
const rimSineMoves = () => Array.from({ length: 120 }, (_, i) => { const a = 0.5 * Math.sin(2 * Math.PI * 2 * i * 0.025); return [1010 + 25 * i, ev(30 * Math.cos(a), 30 * Math.sin(a))]; });

// the ✕ chips of loads that stay (the held sine), and the weight (a press's drop on the plate)
function chips() {
  const { link, wire } = line();
  const canvas = document.createElement('canvas');
  const wrap = document.createElement('div');
  wrap.append(canvas);
  const proto = Object.getPrototypeOf(canvas);
  proto.getBoundingClientRect ??= () => ({ left: 0, top: 0, width: 1, height: 1 });
  globalThis.window ??= { addEventListener() {}, removeEventListener() {} };
  class V3 { copy() { return this; } project() { return this; } }
  const pins = makePins({ THREE: { Vector3: V3 }, renderer: { domElement: canvas }, camera: {} }, { anchor: () => ({}), onTop: () => ({}) }, link.send, null);
  pins.hello({ stays: ['sine'] });
  pins.frame({ events: [{ live: true, shape: 'sine', id: 7, t0: 1, say: 'SINE 1 Hz' }] }, null);
  click(wrap, '✕ SINE 1 Hz');
  return wire();
}

// ---- pitcher (web/control/catch/pitcher.js): the sim's actions go through link.sim, as the page wires them ----
const LAUNCH = { range: {}, height: null, distance: null, spin: null, aimFraction: 0.5, envelopes: { verified: { label: 'Verified', r_mm: 40 } } };
function pitcher(world, act) {
  const { link, wire } = line();
  const d = desk();
  const card = pitcherCard(d, (action, extra) => cmd.run(link.send, 'sim', action, extra), 60, {});
  card.configure(world);
  act(d.last, (ms) => mock.timers.tick(ms));
  return wire();
}
const WORLD = { balls: ['ball', 'pingpong'], kind: 'ball', launch: null, hand: { flick: 500, pushS: 0.4 }, drop: null };

// ---- bench builders (web/control/bench/legs.js) on the link's wire: the variants the card cannot reach (a gate, a traj, one leg or a list) ----
const TRAJ = [[0, 0, 0, 0, 0, 0], [1, 1, 1, 1, 1, 1], [2, 2, 2, 2, 2, 2]];
const LIMITS = { thetaDeg: [-60, 60], peakMaxDegS: 20 };
const bench = (msg) => { const { link, wire } = line(); link.send(msg); return wire(); };

// ---- lease renewals (lease.js): a frame at each time (ms) while this page drives; the claims sent, in order ----
function renewals(hello, times) {
  const { link, wire } = line();
  let t = 0;
  const l = makeLease({ send: link.send, up: link.up, visible: () => true, clock: () => t, every: () => 0 });
  l.hello({ you: 3, ...hello });
  for (const at of times) { t = at; l.frame({ lease: { holder: 3, who: null, ttl: 5 } }); }
  return wire();
}

// ---- script loop (scriptcard.js): the run, then the frames: the host's elapsed of the run ----
function loopAt(elapsed) {
  const { link, wire } = line();
  const c = scriptCard(link.send, undefined, laneFor());
  c.configure({ sway: 'sway' });
  const box = c.root.querySelectorAll("*").find((n) => n.getAttribute?.('type') === 'checkbox');
  box.checked = true;
  box.dispatchEvent(new Event('change'));
  click(c.root, 'Run');
  c.frame(confirmed({ host: { script: { name: 'sway', elapsed: 3, T: 10 } } })); // running
  c.frame(confirmed({ host: { script: { name: 'sway', elapsed, T: 10 } } }));
  return wire();
}

// ---- disturb's Apply (web/control/disturb/card.js, model.js): the preset as the card edits it, sent as one command ----
const APPLY_KINDS = {
  kinds: { hit: { shape: 'tap', on: 'force', ms: 5, at: [0, 0, 0], size: 2 }, sine: { shape: 'sine', on: 'force', f: 2, T: 20, at: [0, 0, 0], dir: [1, 0, 0], size: 3 },
    wind: { shape: 'wind', on: 'force', mean: 0, lo: 0.5, hi: 5, T: 10, at: [0, 0, 0], dir: [1, 0, 0], size: 3 } },
  limits: { tap: { force: 10 }, sine: { force: 10 }, wind: { force: 10 } }, massMax: 1, dock: { presets: { hit: 'hit', sine: 'sine', wind: 'wind' } },
};
function applyCard(kind, edit) {
  const { link, wire } = line();
  const d = desk();
  const c = disturbCard(d, link.send);
  c.configure(APPLY_KINDS, null);
  c.show(kind, 100);
  if (edit) edit(d.last);
  click(d.last, 'Apply');
  return wire();
}
// the field of a preset's slider, by its label (the number box beside the range), set as a person would (its input event)
function setField(root, label, value) {
  const field = [...root.querySelectorAll("*")].find((n) => n.getAttribute?.('aria-label') === `${label} value`); // the box beside the slider's range
  if (!field) throw new Error(`no field "${label}"`);
  field.value = value;
  field.dispatchEvent(new Event('input'));
}

export const drivers = {
  'legs.arrive-gate': () => bench(startMsg({ mode: 'arrive', to: 40, peak: 7, gate: 5 })),
  'legs.roundtrip-gate': () => bench(startMsg({ mode: 'roundtrip', to: 40, peak: 7, gate: 5 })),
  'legs.gate-zero': () => bench(startMsg({ mode: 'roundtrip', to: 40, peak: 7, gate: 0 })),
  'legs.traj': () => bench(startMsg({ mode: 'traj', traj: TRAJ, dt: 0.1, peak: 7 })),
  'legs.traj-gate': () => bench(startMsg({ mode: 'traj', traj: TRAJ, dt: 0.1, peak: 7, gate: 3 })),
  'legs.move-one': () => bench(moveMsg(2, 40, 0.35, LIMITS)),
  'legs.move-list': () => bench(moveMsg([1, 3], 40, 0.35, LIMITS)),
  'lease.renew-cadence': () => renewals({}, [0, 999, 1000, 1999, 2000]),
  'lease.renew-set': () => renewals({ leaseRenewS: 2 }, [0, 1999, 2000, 3999, 4000]),
  'script.loop-boundary': () => loopAt(10.5),
  'script.loop-early': () => loopAt(10.45),
  'shadow.hello-on': () => calibrateDriver((send) => shadowTwin({}, desk(), { send, feed: makeFeed(), win: () => ({ configure() {}, frame() {} }),
    build: () => ({ visible() {} }), twin: { ghost: { visible() {} } } }), (s) => s.hello({ shadow: { on: true } })),
  'shadow.press-no-frame': () => { const { link, wire } = line(); const d = desk(); compareWindow(d, { send: link.send, feed: makeFeed() }); click(d.last, 'shadow off'); return wire(); },
  'disturb.throttle': () => hand('hit', [[1010, ev(10, 0)], [1040, ev(20, 0), 5], [1045, ev(30, 0)], [1100, ev(40, 0)]], ev(40, 0)),
  'disturb.throttle-last': () => hand('hit', [[1010, ev(10, 0)], [1015, ev(20, 0)]], ev(20, 0)),
  'pitcher.throw-speed-high': () => { const { link, wire } = line(); cmd.run(link.send, 'sim', 'throw', command({ aim: [0, 0], height: 1000, azimuth: 0, distance: 3000, by: 'speed', value: 9, arc: 'high', spin: 0 })); return wire(); },
  'pitcher.throw-spin': () => { const { link, wire } = line(); cmd.run(link.send, 'sim', 'throw', command({ aim: [0, 0], height: 1000, azimuth: 0, distance: 0, by: 'rest', value: 0, arc: 'low', spin: 1 })); return wire(); },
  'disturb.apply-equal': () => applyCard('hit', (r) => setField(r, 'for', 5)),
  'disturb.apply-tap': () => applyCard('hit', (r) => setField(r, 'for', 3)),
  'disturb.apply-sine': () => applyCard('sine'),
  'disturb.apply-sine-equal': () => applyCard('sine', (r) => setField(r, 'freq', 2)),
  'disturb.apply-wind': () => applyCard('wind'),
  'disturb.off': () => {
    const { link, wire } = line();
    const card = disturbCard(desk(), link.send);
    card.configure({ kinds: {}, limits: {}, massMax: 1, dock: { presets: {} } }, null);
    // End loads is the console's (its one control of sim.undisturb): the console's press runs the card's stop
    const bar = makeConsole({ onGhost() {}, onRate() {}, onEndLoads: () => card.stopAll(), feed: { span: () => 1, setSpan() {}, onSpan() {} },
      onReset() {}, show: [], pause: document.createElement('button') });
    bar.configure({ kMax: 4, disturb: {} }, 'sim');
    bar.loads(true);
    click(bar.root, 'End loads');
    return wire();
  },
  'disturb.add': () => {
    const { link, wire } = line();
    const d = desk();
    const c = disturbCard(d, link.send);
    c.configure({ kinds: { hit: { shape: 'tap', on: 'force', ms: 5, at: [0, 0, 0], size: 2 } }, limits: { tap: { force: 10 } }, massMax: 1, dock: { presets: { hit: 'hit' } } }, null);
    c.show('hit', 100);
    click(d.last, 'Apply');
    return wire();
  },
  'disturb.pin': chips,
  'disturb.weight': () => {
    const { link, wire } = line();
    const icon = document.createElement('div'); // the drop lands off the 0.1 grid: the page rounds it
    const ptr = { pointerId: 1, isPrimary: true, button: 0, target: { closest: () => null }, clientX: 0, clientY: 0, preventDefault() {} };
    attachWeight(icon, { plateXY: () => ({ xy: [10.26, 20.04] }) }, 100, { hover() {} }, { host: document.createElement('div'), enabled: () => true, send: link.send });
    listeners(icon, 'pointerdown').forEach((f) => f(ptr));
    listeners(icon, 'pointerup').forEach((f) => f(ptr));
    return wire();
  },
  'disturb.tap': () => hand('hit', [], ev(0, 0)),
  'disturb.drag': () => hand('hit', [[1010, ev(30, 0)]], ev(30, 0)),
  'disturb.hold': () => hand('hit', [[1010, ev(30, 0)]], ev(30, 0, { shiftKey: true }), { at: 1, ms: 600 }), // three beats of 200 ms
  'disturb.sweep': () => hand('sine', Array.from({ length: 160 }, (_, i) => { const ph = i < 80 ? 2 * Math.PI * 2 * i * 0.025 : 2 * Math.PI * 2 * 80 * 0.025 + 2 * Math.PI * 3.2 * (i - 80) * 0.025; return [1010 + 25 * i, ev(30 * Math.sin(ph), 0)]; }), ev(0, 0)),
  'disturb.wind': () => hand('wind', [[1010, ev(30, 0)]], ev(30, 0)),
  'disturb.sine': () => hand('sine', Array.from({ length: 120 }, (_, i) => [1010 + 25 * i, ev(30 * Math.sin(2 * Math.PI * 2 * i * 0.025), 0)]), ev(0, 0), { at: 10, ms: 400 }),
  // the targets the UI offers: the rim (a torque, its sign the drag's), the ball and the table (no point; the dock's arrow)
  'disturb.rim.tap': () => hand('hit', [], ev(0, 0), null, { key: 'rim' }),
  'disturb.rim.twist-back': () => hand('hit', [], ev(0, 0), null, { key: 'rim', twist: -1 }),
  'disturb.rim.drag': () => hand('hit', [[1010, ev(0, 30)]], ev(0, 30), null, { key: 'rim' }),
  'disturb.rim.hold': () => hand('hold', [[1010, ev(0, 30)]], ev(0, 30), null, { key: 'rim' }),
  'disturb.rim.sine': () => hand('sine', rimSineMoves(), ev(0, 0), null, { key: 'rim' }),
  'disturb.rim.wind': () => hand('wind', [[1010, ev(0, 30)]], ev(0, 30), null, { key: 'rim' }),
  'disturb.rim.wind-back': () => hand('wind', [[1010, ev(0, -30)]], ev(0, -30), null, { key: 'rim' }),
  'disturb.ball.tap': () => hand('hit', [], ev(0, 0), null, { key: 'ball' }),
  'disturb.ball.tap-dir': () => hand('hit', [], ev(0, 0), null, { key: 'ball', dir: 1 }),
  'disturb.ball.drag': () => hand('hit', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'ball' }),
  'disturb.ball.hold': () => hand('hold', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'ball' }),
  'disturb.ball.sine': () => hand('sine', sineMoves(), ev(0, 0), { at: 10, ms: 400 }, { key: 'ball' }),
  'disturb.ball.wind': () => hand('wind', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'ball' }),
  'disturb.table.tap': () => hand('hit', [], ev(0, 0), null, { key: 'table' }),
  'disturb.table.drag': () => hand('hit', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'table' }),
  'disturb.table.hold': () => hand('hold', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'table' }),
  'disturb.table.sine': () => hand('sine', sineMoves(), ev(0, 0), { at: 10, ms: 400 }, { key: 'table' }),
  'disturb.table.wind': () => hand('wind', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'table' }),
  // rounding: a 45-degree drag (its direction has more than 3 decimals), a tilted plate's normal
  'disturb.diag-drag': () => hand('hit', [[1010, ev(30, 30)]], ev(30, 30)),
  'disturb.diag-hold': () => hand('hold', [[1010, ev(30, 30)]], ev(30, 30)),
  'disturb.tilt-tap': () => hand('hit', [], ev(0, 0), null, { normal: [0.123456, 0, 0.992] }),

  'pitcher.kind': () => pitcher(WORLD, (root) => {
    const sel = [...root.querySelectorAll('select')].find((s) => s.children.some((o) => o.value === 'pingpong'));
    sel.value = 'pingpong';
    sel.dispatchEvent(new Event('change'));
  }),
  'pitcher.remove': () => pitcher(WORLD, (root) => click(root, 'Take the ball away')),
  'pitcher.flick': () => pitcher(WORLD, (root) => click(root, 'Flick')),
  'pitcher.push': () => pitcher(WORLD, (root) => click(root, 'Push')),
  'pitcher.place': () => pitcher(WORLD, (root) => click(root, 'Place')),
  'pitcher.throw': () => pitcher(WORLD, (root) => click(root, 'Throw')),
  'pitcher.preview': () => pitcher(WORLD, (root, tick) => {
    tick(1000); // the hello's preview goes out first
    const sel = [...root.querySelectorAll('select')].find((s) => s.children.some((o) => o.value === 'speed'));
    sel.value = 'speed'; // the by select: a speed shot is sent with its speed
    sel.dispatchEvent(new Event('change'));
    tick(1000);
  }),
  'pitcher.roll-verified': () => pitcher({ ...WORLD, launch: LAUNCH, drop: { r_mm: 40 } }, (root) => {
    [...root.querySelectorAll('select')].find((s) => s.children.some((o) => o.value === 'verified')).value = 'verified';
    click(root, '🎲');
  }),

  'lease.renew': () => leaseDriver((l) => l.frame({ lease: { holder: 3, who: null, ttl: 5 } })).wire(),
  'lease.take-live': () => {
    const { wire, l } = leaseDriver((x) => x.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } }));
    const take = l.root.querySelector('button');
    take.dispatchEvent(new Event('click'));
    take.dispatchEvent(new Event('click'));
    return wire();
  },
  'lease.claim-lapsed': () => {
    const { wire, l } = leaseDriver((x) => x.frame({ lease: { holder: 7, who: 'bench', ttl: 0 } }));
    l.root.querySelector('button').dispatchEvent(new Event('click'));
    return wire();
  },

  'power.enable': () => powerDriver('off', { ...ON, enable: null }, (r) => click(r, 'Enable')),
  'power.release-arm': () => powerDriver('on', ON, (r) => click(r, 'Release')),
  'power.release': () => powerDriver('on', ON, (r) => { const b = buttonNamed(r, 'Release'); b.dispatchEvent(new Event('click')); b.dispatchEvent(new Event('click')); }),
  'power.stop': () => powerDriver('on', ON, (r) => click(r, 'E-stop')),
  'power.clear': () => powerDriver('fault', { ...ON, clear: null }, (r) => click(r, 'Clear')),
  'power.reboot': () => powerDriver('fault', { ...ON, reboot: { legs: [2, 4] } }, (r) => click(r, 'Reboot L4')),
  'power.landing': () => powerDriver('off', { ...ON, enable: 'turn_doubt' }, (r) => { const b = buttonNamed(r, 'Confirm landing'); b.dispatchEvent(new Event('click')); b.dispatchEvent(new Event('click')); }),

  'script.run': () => {
    const { link, wire } = line();
    const c = scriptCard(link.send, undefined, laneFor());
    c.configure({ sway: 'sway' });
    click(c.root, 'Run');
    return wire();
  },
  'script.stop': () => {
    const { link, wire } = line();
    const c = scriptCard(link.send, undefined, laneFor());
    c.configure({ sway: 'sway' });
    click(c.root, 'Stop');
    return wire();
  },
  'script.loop': () => {
    const { link, wire } = line();
    const c = scriptCard(link.send, undefined, laneFor());
    c.configure({ sway: 'sway' });
    const box = c.root.querySelectorAll("*").find((n) => n.getAttribute?.('type') === 'checkbox');
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    click(c.root, 'Run');
    c.frame(confirmed({ host: { script: { name: 'sway', elapsed: 3, T: 10 } } })); // running
    c.frame(confirmed({ host: { script: { name: 'sway', elapsed: 10.6, T: 10 } } })); // ended past T + LOOP_REST: the re-run
    return wire();
  },

  'move.go': () => {
    const { link, wire } = line();
    const m = movePanel({ reason: laneFor(),  running: link.up, go: (target, speed) => cmd.run(link.send, 'move', null, { target, speed }), getTarget: () => POSE, check: () => {}, decided: () => true });
    m.verdict('clear');
    m.tail[1].dispatchEvent(new Event('click'));
    return wire();
  },

  // web/control/main.js is one closure (the 3D app): these replay its call; web/control/main.js must still contain the pinned call (the table's `pin`)
  stream: () => { const { link, wire } = line(); cmd.run(link.send, 'stream', null, { target: POSE }); return wire(); },
  ranges: () => { const { link, wire } = line(); askRanges({ ...RANGES_ASK, isPaused: false, wanted: paused(), send: link.send }); return wire(); },
  'ranges.paused': () => { const { link, wire } = line(); askRanges({ ...RANGES_ASK, isPaused: true, wanted: paused(), send: link.send }); return wire(); },
  mode: () => { const { link, wire } = line(); cmd.run(link.send, 'mode', null, { mode: 'stream' }); return wire(); },
  'mode.balance': () => { const { link, wire } = line(); cmd.run(link.send, 'mode', null, { mode: 'balance' }); return wire(); },
  'sim.timescale': () => { const { link, wire } = line(); cmd.run(link.send, 'sim', 'timescale', { k: 2 }); return wire(); },

  'sim.pause': () => {
    const { link, wire } = line();
    const p = pauseControl((on) => cmd.run(link.send, 'sim', 'pause', { on }), { up: link.up });
    p.hello({ sim: {} });
    p.button.dispatchEvent(new Event('click'));
    return wire();
  },
  'sim.resume': () => {
    const { link, wire } = line();
    const p = pauseControl((on) => cmd.run(link.send, 'sim', 'pause', { on }), { up: link.up });
    p.hello({ sim: {} });
    p.button.dispatchEvent(new Event('click')); // the pause: asked
    p.frame(confirmed({ paused: true, sim: { paused: true } })); // the host says paused: the badge's Resume is the press
    wire();
    buttonNamed(p.badge, 'Resume').dispatchEvent(new Event('click'));
    return wire();
  },

  'shadow.on-button': () => { const { link, wire } = line(); const d = desk(); compareWindow(d, { send: link.send, feed: makeFeed() }).frame({ shadow: { state: 'off' } }); click(d.last, 'shadow on'); return wire(); },
  'shadow.off-button': () => { const { link, wire } = line(); const d = desk(); compareWindow(d, { send: link.send, feed: makeFeed() }).frame({ shadow: { state: 'run' } }); click(d.last, 'shadow off'); return wire(); },
  'shadow.on-hello': () => calibrateDriver((send) => shadowTwin({}, desk(), { send, feed: makeFeed(), win: () => ({ configure() {}, frame() {} }),
    build: () => ({ visible() {} }), twin: { ghost: { visible() {} } } }), (s) => s.hello({ shadow: { on: false } })),

  'legs.arrive': () => legsDriver((r) => click(r, 'arrive')),
  'legs.roundtrip': () => legsDriver((r) => click(r, 'roundtrip')),
  'legs.move-all': () => legsDriver((r) => click(r, 'move all')),
  'legs.pause': () => legsDriver((r) => click(r, 'pause')),
  'legs.resume': () => legsDriver((r) => click(r, 'resume')),

  'cal.fit': () => calibrateDriver((send) => { const j = jobCard({ send }); j.update(null); return j.root; }, (r) => click(r, 'Fit')),
  'calrun.job-stop': () => calibrateDriver((send) => { const j = jobCard({ send }); j.update({ jid: 'lens-1', state: 'running', stage: 'recording', fraction: 0.4, log: [] }); return j.root; }, (r) => click(r, 'Stop job')),
  'cal.lens-record': () => calibrateDriver((send) => { const j = jobCard({ send }); j.update(null); return j.root; }, (r) => {
    r.querySelectorAll("*").find((n) => n.getAttribute?.('placeholder') === 'lens name').value = 'bench';
    click(r, 'Record lens');
  }),
  'cal.status': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => click(r, 'Reload')),
  'cal.current': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => click(r, 'Set')),
  'cal.zero-all': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => click(r, 'Zero all legs')),
  'cal.trim-down': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => click(r, 'leg 2 trim −0.1°')),
  'cal.trim-up': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => click(r, 'leg 2 trim +0.1°')),
  'cal.history': () => calibrateDriver((send) => historyCard({ send, rev: () => REV }).root, (r) => click(r, 'Reload')),
  'cal.diff': () => calibrateDriver((send) => { const h = historyCard({ send, rev: () => REV }); h.set([{ rev: 4, keys: [] }, { rev: 5, keys: [] }]); return h.root; }, (r) => click(r, 'rev 5')),
  'cal.restore': () => calibrateDriver((send) => { const h = historyCard({ send, rev: () => REV }); h.set([{ rev: 5, keys: [] }]); return h.root; }, (r) => { click(r, 'Restore'); click(r, 'Confirm'); }),
  'cal.wiring': () => calibrateDriver((send) => wiringCard({ send }).root, (r) => click(r, 'Check wiring')),
  'cal.vision-live': () => calibrateDriver((send) => visionCal({ send }).root, (r) => click(r, 'Live')),
  'cal.vision-follow': () => calibrateDriver((send) => visionCal({ send }).root, (r) => click(r, 'Follow')),
  'cal.vision-measure': () => calibrateDriver((send) => visionCal({ send }).root, (r) => click(r, 'Measure')),
  'cal.vision-apply': () => calibrateDriver((send) => visionCal({ send }).root, (r) => click(r, 'Calibrate')),
  'cal.vision-tau': () => calibrateDriver((send) => visionCal({ send }).root, (r) => click(r, 'Measure τ')),
  'cal.current-blank': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => {
    const box = r.querySelectorAll("*").find((n) => n.getAttribute?.('type') === 'number' || n.className.includes('num') && n.tagName === 'INPUT');
    box.value = '';
    box.dispatchEvent(new Event('input'));
    click(r, 'Set');
  }),
  'cal.panel-poll': () => { const { link, wire } = line(); const p = calibratePanel(desk(), { send: link.send }); p.hello({ verbs: [] }); p.active(true); return wire(); },
  'cal.current-change': () => calibrateDriver((send) => { const c = legsCard({ send, rev: () => REV }); c.update(STATUS); return c.root; }, (r) => {
    const box = r.querySelectorAll("*").find((n) => n.getAttribute?.('type') === 'number' || n.className.includes('num') && n.tagName === 'INPUT');
    box.value = '';
    box.dispatchEvent(new Event('input')); // blank: the change will be read
    box.dispatchEvent(new Event('change'));
  }),
  'cal.vision-read': () => calibrateDriver((send) => visionCal({ send }), (v) => v.read()),
  'cal.vision-read-since': () => calibrateDriver((send) => { const v = visionCal({ send }); v.update({ rows: [{ at: 1000.5, ok: false, why: 'board not detected' }] }); return v; }, (v) => v.read()),
};
