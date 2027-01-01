import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The drivers of the golden table (control_golden_messages.mjs): each runs one control through its own module, with the link's real
// wire (web/control/link.js over a fake socket: the messages the host would receive are what the socket was sent). Keyed by row id; each returns the
// messages its trigger put on the wire. Imports come after install() (the page's modules read the DOM when they load).
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { mock } from 'node:test';
import { install, listeners } from 'hwc/test-dom.mjs';
import { POSE } from './control_golden_messages.mjs';
import { confirmed, POWER_RIG } from './control_rows.mjs';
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

const { makeLink } = await import('hwc/control/link.js');
const { askRanges, paused } = await import('hwc/control/sync.js');
const { command } = await import('../web/control/catch/throwspec.js');
const { setVerbs } = await import('hwc/control/verbmsg.js');
const { cmd } = await import('hwc/control/proto/cmd.js');
const { makeLease } = await import('hwc/control/lease.js');
const { powerCard } = await import('hwc/control/power.js');
const { scriptCard } = await import('hwc/control/scriptcard.js');
const { movePanel } = await import('hwc/control/move.js');
const { pauseControl } = await import('hwc/control/pause.js');
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { pitcherCard } = await import('../web/control/catch/pitcher.js');

// the host's hello.verbs rows: the bounds and defaults that verbMsg checks and fills
setVerbs(JSON.parse(readFileSync(fileURLToPath(new URL('./verb_rows.json', import.meta.url)), 'utf8')));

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
  const l = makeLease({ who: 'playground', send: link.send, up: link.up, visible: () => true, clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  frame(l);
  return { wire, l };
}

// ---- power (power.js) ----
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable' };
// power: the machine's state and its extra power fields, the frame's host fields, and what may run (power_can: the host's codes)
function powerDriver(state, codes, act, power = {}, host = {}) {
  const { link, wire } = line();
  let t = 0;
  const c = powerCard(desk(), link.send, { ...POWER_RIG, clock: () => t, later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'motor' }] });
  c.frame({ host: { power: { ...P(state), ...power }, ...host }, power_can: codes });
  act(c.root, (ms) => { t += ms; });
  return wire();
}

// ---- disturb (disturb/*.js): the hands on the 3D view ----
const CAPS = { stream: { force: 10, torque: 1, ball: 10 }, hit: { force: 10, ball: 10 } };
const ev = (x, y, extra = {}) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false, ...extra });
function atTime(t, fn) { // performance.now is the gesture's clock: pinned to t (ms) while fn runs
  const real = performance.now;
  performance.now = () => t;
  try { return fn(); } finally { performance.now = real; }
}
// a hand of the Disturb tool (action: drag | rotate | hit; key: plate | ball, what is under the pointer): the press's claim (router), the
// hand's moves and release. rest: {at, ms} lets the page's timers run for ms just before move `at` (the release is move moves.length):
// the hand resting, the stream's beat. The ms are literals, not the beat's period: a beat-period mutant must change the beats the rest
// produces. The plate's xy is the event's own (clientX, clientY), so a rotate's angle is the pointer's; normal: the plate's (up).
function hand(action, moves, release, rest = null, { key = 'plate', normal = [0, 0, 1] } = {}) {
  const { link, wire } = line();
  let claimed = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use() {} };
  const hud = { ring() {}, arrow() {}, twist() {}, say() {}, clearSay() {}, hover() {} };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const pick = (e, balls = true) => (key === 'ball' && balls ? { key, P: P0, dir: [1, 0, 0] } : { key: 'plate', P: P0, xy: [0, 0] });
  const picker = { pick, flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }), plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => { const v = normal.slice(); return { negate() { for (let i = 0; i < 3; i++) v[i] = -v[i]; return this; }, toArray: () => v.slice() }; } };
  const state = { pct: 100, action };
  attachGesture(loads, hud, picker, router, { send: link.send, enabled: () => true, caps: () => CAPS, state: () => state, set() {}, ui() {} });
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


// ---- lease renewals (lease.js): a frame at each time (ms) while this page drives; the claims sent, in order ----
function renewals(hello, times) {
  const { link, wire } = line();
  let t = 0;
  const l = makeLease({ who: 'playground', send: link.send, up: link.up, visible: () => true, clock: () => t, every: () => 0 });
  l.hello({ you: 3, ...hello });
  for (const at of times) { t = at; l.frame({ lease: { holder: 3, who: null, ttl: 5 } }); }
  return wire();
}

// ---- script loop (scriptcard.js): the run, then the frames: the host's elapsed of the run ----
/** a looped run that ended as `ended` says (the host's `ended`) */
function loopAfter(ended) {
  const { link, wire } = line();
  const c = scriptCard(link.send, undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  const box = c.root.querySelectorAll("*").find((n) => n.getAttribute?.('type') === 'checkbox');
  box.checked = true;
  box.dispatchEvent(new Event('change'));
  click(c.root, 'Run');
  c.frame(confirmed({ host: { script: { name: 'routine', elapsed: 3, T: 10 }, recording: { name: 'sway-1', kind: 'script', t: 3 } } })); // running
  c.ended({ name: 'sway-1', ended });
  return wire();
}

export const drivers = {
  'lease.renew-cadence': () => renewals({}, [0, 999, 1000, 1999, 2000]),
  'lease.renew-set': () => renewals({ leaseRenewS: 2 }, [0, 1999, 2000, 3999, 4000]),
  'script.loop-off-path': () => loopAfter('off its path by 3.2 mm, first 1.1 s in'),
  'script.loop-stopped': () => loopAfter('stopped'),
  'disturb.drag': () => hand('drag', [[1010, ev(30, 0)]], ev(30, 0)),
  'disturb.drag-beat': () => hand('drag', [[1010, ev(30, 0)]], ev(30, 0), { at: 1, ms: 600 }), // three beats of 200 ms
  'disturb.throttle': () => hand('drag', [[1010, ev(10, 0)], [1040, ev(20, 0), 5], [1045, ev(30, 0)], [1100, ev(40, 0)]], ev(40, 0)),
  'disturb.throttle-last': () => hand('drag', [[1010, ev(10, 0)], [1015, ev(20, 0)]], ev(20, 0)),
  'disturb.diag-drag': () => hand('drag', [[1010, ev(30, 30)]], ev(30, 30)),
  'disturb.ball.drag': () => hand('drag', [[1010, ev(30, 0)]], ev(30, 0), null, { key: 'ball' }),
  'disturb.rotate': () => hand('rotate', [[1010, ev(0, 30)]], ev(0, 30)),
  'disturb.rotate-back': () => hand('rotate', [[1010, ev(0, -30)]], ev(0, -30)),
  'disturb.hit': () => hand('hit', [], ev(0, 0)),
  'disturb.hit-tilt': () => hand('hit', [], ev(0, 0), null, { normal: [0.123456, 0, 0.992] }),
  'disturb.ball.hit': () => hand('hit', [], ev(0, 0), null, { key: 'ball' }),
  'pitcher.throw-speed-high': () => { const { link, wire } = line(); cmd.run(link.send, 'sim', 'throw', command({ aim: [0, 0], height: 1000, azimuth: 0, distance: 3000, by: 'speed', value: 9, arc: 'high', spin: 0 })); return wire(); },
  'pitcher.throw-spin': () => { const { link, wire } = line(); cmd.run(link.send, 'sim', 'throw', command({ aim: [0, 0], height: 1000, azimuth: 0, distance: 0, by: 'rest', value: 0, arc: 'low', spin: 1 })); return wire(); },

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
  'power.park': () => powerDriver('on', ON, (r) => click(r, 'Park')),
  'power.clear': () => powerDriver('fault', { ...ON, clear: null }, (r) => click(r, 'Clear')),
  'power.motor-on': () => powerDriver('fault', ON, (r) => click(r, 'Motor on'), { motor: 'off' }),
  'power.motor-off-arm': () => powerDriver('on', ON, (r) => click(r, 'Motor off'), { motor: 'on' }),
  'power.motor-off': () => powerDriver('on', ON, (r) => { const b = buttonNamed(r, 'Motor off'); b.dispatchEvent(new Event('click')); b.dispatchEvent(new Event('click')); }, { motor: 'on' }),
  'calrun.dismiss': () => powerDriver('stopped', ON, (r) => click(r, '×'), { held: 'rotation_alarm: x' }),
  'sim.reset': () => powerDriver('stopped', ON, (r) => click(r, 'Restart'), { held: 'turn_doubt: x' }, { recalibrate: null }),
  'calrun.recalibrate': () => powerDriver('off', { ...ON, enable: null }, (r) => click(r, 'Calibrate'), {}, { zeros: { unverified: true, legs: [3] } }),

  'script.run': () => {
    const { link, wire } = line();
    const c = scriptCard(link.send, undefined, laneFor());
    c.routines([{ name: 'sway', duration_us: 5e6 }]);
    click(c.root, 'Run');
    return wire();
  },
  'script.stop': () => {
    const { link, wire } = line();
    const c = scriptCard(link.send, undefined, laneFor());
    c.routines([{ name: 'sway', duration_us: 5e6 }]);
    click(c.root, 'Stop');
    return wire();
  },
  'script.loop': () => {
    const { link, wire } = line();
    const c = scriptCard(link.send, undefined, laneFor());
    c.routines([{ name: 'sway', duration_us: 5e6 }]);
    const box = c.root.querySelectorAll("*").find((n) => n.getAttribute?.('type') === 'checkbox');
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    click(c.root, 'Run');
    c.frame(confirmed({ host: { script: { name: 'routine', elapsed: 3, T: 10 }, recording: { name: 'sway-1', kind: 'script', t: 3 } } })); // running
    c.ended({ name: 'sway-1', ended: 'done' }); // it finished: the re-run
    return wire();
  },

  'move.go': () => {
    const { link, wire } = line();
    const m = movePanel({ reason: laneFor(),  running: link.up, go: (target, speed) => cmd.run(link.send, 'move', null, { target, speed }), getTarget: () => POSE, decided: () => true });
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



  'calrun.job-stop': () => powerDriver('on', ON, (r) => click(r, 'Stop'), {}, { recalibrate: { running: true, step: 'look' } }),
};
