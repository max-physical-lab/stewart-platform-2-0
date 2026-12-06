// One assertive announcement per outcome (the page's safety rule): an E-stop or Script Stop that is not sent, refused, lapsed or dropped
// is said once, by its sticky cue (stopcue.js); a Run, Enable, Release, Clear, Reboot, Move or mode refusal is said once, by its owner's
// line. The count is over the windows a page shows (the card, the Power window's cue area, Now, the console), via tests/control_assertive.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { mustSayOnce, assertiveIn } from './control_assertive.mjs';

useVerbRows();
install();
const { powerCard, ARM_MS } = await import('../web/control/power.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { reasonSlot } = await import('../web/control/notice/index.js');
const { createGate } = await import('../web/control/gate/gate.js');
const { rowOf } = await import('../web/control/verbmsg.js');
const { inflight } = await import('../web/control/proto/inflight.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const { stopCues } = await import('../web/control/stopcue.js');
const { makeRefusals, consoleRefusal } = await import('../web/control/refusals.js');
const { policy } = await import('../web/control/policy.js');
const { legsPanel } = await import('../web/control/panels/legs.js');
const { route } = await import('../web/control/window/defineWindow.js');
const { startCmd, moveCmd, pauseCmd } = await import('../web/control/bench/legs.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root, show() {}, body: root }; } };
const HELLO = { powerWords: { already_on: 'the drives are on' }, verbs: [{ type: 'power', action: 'reboot' }] };
const P = { state: 'off', drives: ['off', 'off'], fault: null };
const CAN = { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: { legs: [2] } }; // host/safety/powerrules.py: a null is allowed
const byLabelIn = (root, label) => [...root.querySelectorAll('button')].find((b) => b.textContent === label);
const byLabel = (root, label) => [...root.querySelectorAll('button')].find((b) => b.textContent === label);

// the injected clock of the in-flight store (a timer fires when the clock passes it); restored by the caller
function fakeClock() {
  let t = 1e6;
  const timers = [];
  return {
    now: () => t,
    after: (ms, fn) => { const x = { at: t + ms, fn, live: true }; timers.push(x); return () => { x.live = false; }; },
    advance(ms) { t += ms; for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); } },
  };
}

// a page's rig: the Power card, the script card, Now and the console, routed as the page routes them (refusals.js makeRefusals over the
// registry's owners); `sendOk` is what the link answers (false: down, the message is not sent)
function rig({ sendOk = true, up = true, state = 'off' } = {}) {
  stopCues.reset();
  const clk = fakeClock();
  const restore = inflight.useClock(clk);
  const sent = [];
  const send = (m) => { sent.push(m); return sendOk; };
  const gate = createGate(() => ({ up, paused: false, off: state !== 'on', state, lead: null, readiness: null, row: rowOf }));
  const power = powerCard(desk, send, { clock: () => clk.now(), later: () => 0, gate });
  power.hello(HELLO); power.frame({ ...P, state }, CAN);
  const script = scriptCard(send, gate, reasonSlot().lane(2, { visible: () => true }));
  script.routines([{ name: 'sway', duration_us: 5e6 }]); // the saved routines: Run has one to run
  const legs = legsPanel(desk, send, gate);
  const now = document.createElement('section');
  const consoleRoot = document.createElement('section');
  const consoleSay = document.createElement('p'), consoleAlert = document.createElement('p');
  consoleAlert.setAttribute('role', 'alert'); consoleRoot.append(consoleSay, consoleAlert);
  const nowAlert = document.createElement('p'); nowAlert.setAttribute('role', 'alert'); now.append(nowAlert);
  const refusals = makeRefusals({
    windows: new Map([
      ['power', { refused: (t) => power.failed(t) }],
      ['target', { refused: (t) => script.failed(t) }],
      ['legs', { refused: (t) => legs.refused(t) }],
      ['console', { refused: consoleRefusal({ say: (t) => { consoleSay.textContent = t; }, alert: (t) => { consoleAlert.textContent = t; }, pauseFailed: () => {} }) }],
    ]),
    fallback: (t) => { nowAlert.textContent = t; },
    mode: () => 'idle',
  });
  const roots = [power.root, script.root, legs.card.root, now, consoleRoot];
  // the host's refusal of the last message sent: as the link delivers it (its type, action, widget, ask)
  const hostRefuses = (message, extra = {}) => {
    const m = sent[sent.length - 1];
    refusals.refused({ re: m.type, ...(m.action != null ? { action: m.action } : {}), widget: rowOf(m.type, m.action ?? null)?.widget, message, ask: m.ask, ...extra });
  };
  return { clk, sent, send, power, script, legs, roots, refusals, hostRefuses, done: () => restore() };
}

// the stop kinds: the card that presses it, its button, its in-flight key, and its announced name
const STOPS = [
  { key: 'power.stop', kind: 'E-stop', press: (r) => byLabel(r.power.root, 'E-stop') },
  { key: 'stopScript', kind: 'Script Stop', press: (r) => byLabel(r.script.root, 'Stop') },
];
const OUTCOMES = {
  'not sent': { sendOk: false, want: (k) => `${k}: not sent`, }, // handled by the rig's down send
};

for (const s of STOPS) {
  test(`${s.kind}: not sent (link down) is said once, by its cue`, () => {
    const r = rig({ sendOk: false });
    try { s.press(r).dispatchEvent(new Event('click')); mustSayOnce(`${s.kind} not sent`, r.roots, `${s.kind} not sent: link down`); } finally { r.done(); }
  });
  test(`${s.kind}: a host refusal is said once, by its cue`, () => {
    const r = rig();
    try { s.press(r).dispatchEvent(new Event('click')); r.hostRefuses('the host is busy'); mustSayOnce(`${s.kind} refused`, r.roots, `${s.kind} refused: the host is busy`); } finally { r.done(); }
  });
  test(`${s.kind}: a lapsed wait is said once, by its cue`, () => {
    const r = rig();
    try { s.press(r).dispatchEvent(new Event('click')); r.clk.advance(policy.inflight.ask + 1); mustSayOnce(`${s.kind} timeout`, r.roots, `${s.kind}: sent — no answer from the host`); } finally { r.done(); }
  });
  test(`${s.kind}: a dropped ask is said once, by its cue`, () => {
    const r = rig();
    try { s.press(r).dispatchEvent(new Event('click')); inflight.drop(s.key, 'the page dropped it'); mustSayOnce(`${s.kind} dropped`, r.roots, `${s.kind} not sent: the page dropped it`); } finally { r.done(); }
  });
}

// the other verb classes: a refusal (the link down, or the host's) is said once, by its owner's line
const OTHERS = [
  { name: 'Enable', state: 'off', press: (r) => byLabel(r.power.root, 'Enable') },
  { name: 'Clear', press: (r) => byLabel(r.power.root, 'Clear') },
  { name: 'Release', state: 'on', press: (r) => { const b = byLabel(r.power.root, 'Release'); b.dispatchEvent(new Event('click')); r.clk.advance(ARM_MS / 2); return b; } },
  { name: 'Reboot L2', press: (r) => byLabel(r.power.root, 'Reboot L2') },
  { name: 'Run', state: 'on', press: (r) => byLabel(r.script.root, 'Run') },
];
for (const o of OTHERS) {
  test(`${o.name}: not sent (link down) is said once`, () => {
    const r = rig({ sendOk: false, state: o.state });
    try { o.press(r).dispatchEvent(new Event('click')); mustSayOnce(`${o.name} not sent`, r.roots); } finally { r.done(); }
  });
  test(`${o.name}: a host refusal is said once`, () => {
    const r = rig({ state: o.state });
    try { o.press(r).dispatchEvent(new Event('click')); r.hostRefuses('refused by the host'); mustSayOnce(`${o.name} refused`, r.roots, 'refused by the host'); } finally { r.done(); }
  });
}

test('Move and mode: a refusal is said once (a move and a mode are sent by the page, not by a card button)', () => {
  const r = rig();
  try {
    cmd.run(r.send, 'move', null, { target: [0, 0, 0, 0, 0, 0] }, (x) => r.refusals.refused(x));
    r.hostRefuses('the target is out of reach');
    mustSayOnce('Move refused', r.roots, 'the target is out of reach');
    const r2 = rig({ sendOk: false });
    cmd.run(r2.send, 'mode', null, { mode: 'move' }, (x) => r2.refusals.refused(x));
    mustSayOnce('mode not sent', r2.roots);
    r2.done();
  } finally { r.done(); }
});

// a non-Stop refusal never creates a stop cue (the mutant that makes every refusal a cue is red here)
test('a non-Stop refusal never creates a stop cue: a host refusal of Enable, Run, Move and a mode leave the cue list empty', () => {
  const r = rig();
  try {
    byLabel(r.power.root, 'Enable').dispatchEvent(new Event('click')); r.hostRefuses('the drives are on');
    byLabel(r.script.root, 'Run').dispatchEvent(new Event('click')); r.hostRefuses('no script');
    cmd.run(r.send, 'move', null, { target: [0, 0, 0, 0, 0, 0] }, (x) => r.refusals.refused(x)); r.hostRefuses('out of reach');
    cmd.run(r.send, 'mode', null, { mode: 'move' }, (x) => r.refusals.refused(x)); r.hostRefuses('mode refused');
    assert.deepEqual(stopCues.list(), [], 'no Stop was asked: no cue');
  } finally { r.done(); }
});

// the assertive helper itself: an empty alert is no announcement; a polite line is none
test('the count: an empty alert and a polite line are not announcements', () => {
  const root = document.createElement('section');
  const alert = document.createElement('p'); alert.setAttribute('role', 'alert');
  const polite = document.createElement('p'); polite.setAttribute('role', 'status'); polite.textContent = 'ok';
  root.append(alert, polite);
  assert.deepEqual(assertiveIn(root), []);
  alert.textContent = 'x';
  assert.deepEqual(assertiveIn(root), ['x']);
});

// the legs card's keys route by the registry: its pause and resume are its own (exact keys); a run and a move-all share their types with Pose
// control (script) and Move (move), which show their refusals (a shared type is not the legs card's to answer: documented, tested)
test('the legs card: every command it sends routes to a window on the desk; pause and resume route to the legs card itself', () => {
  const lim = { thetaDeg: [-60, 60], peakMaxDegS: 10 };
  const sent = [pauseCmd(false), pauseCmd(true), startCmd({ mode: 'arrive', to: 40, peak: 7 }), moveCmd('all', 40, 0.5, lim)].map(([t, a]) => [t, a]);
  const routes = Object.fromEntries(sent.map(([t, a]) => [t + '.' + a, route(t, a, null)]));
  assert.deepEqual(routes, { 'script.pause': 'legs', 'script.resume': 'legs', 'script.null': 'target', 'move.null': 'target' });
});

test('a host refusal of pause on the legs card is said once, on the legs card (not on Now)', () => {
  const r = rig({ state: 'on' });
  try {
    byLabelIn(r.legs.card.root, 'pause').dispatchEvent(new Event('click'));
    r.hostRefuses('nothing to pause');
    mustSayOnce('legs pause refused', r.roots, 'nothing to pause');
    assert.deepEqual(assertiveIn(r.legs.card.root), ['nothing to pause'], 'the legs card says it (its own line)');
  } finally { r.done(); }
});
