import { laneFor } from './control_lane.mjs';
// The page's gate (web/control/gate/gate.js: the store, the reasons), the refusals' routing to the owning window (web/control/window/defineWindow.js route, refusals.js makeRefusals),
// and the controls the gate locks on happy-dom (power.js, move.js): one reason per control, Escape drops a pending Go,
// a refused pause or rate says so in the top bar and never lands on the Pitcher card, the out-of-reach format.
// (The gate's row-by-row table against the host's policy: control_gate_table.test.mjs.)
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them

install();
const { createGate, LEASED, WHY } = await import('../web/control/gate/gate.js');
const { PAUSED_DRAFT, has, outOfReach, status, targetHint } = await import('../web/control/status.js');
const { rowOf } = await import('../web/control/verbmsg.js');
const { noteOf } = await import('../web/control/verdict.js');
const { pauseControl } = await import('../web/control/pause.js');
const { makeRefusals, route } = await import('../web/control/refusals.js');
const { powerCard } = await import('../web/control/power.js');
const { movePanel } = await import('../web/control/move.js');

// the gate over a set of facts: why(key) asks the verb row (stream, move, sim.drop, stopScript, power.release …) as the page does
const gateOf = (f) => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf, ...f }));
const up = { up: true, paused: false, off: false, state: 'on', lead: null };
const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const POWER = (state, o = {}) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, clearable: false, ...o });
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
// a lock is aria-disabled (the kit's button stays focusable); the reason sits outside the button, so textContent is the label
const locked = (b) => b.getAttribute('aria-disabled') === 'true';

test('the gate: a move is open when linked, running, powered and nobody else drives; one reason each, the link first', () => {
  assert.equal(gateOf(up).why('move'), null);
  assert.equal(gateOf({ ...up, paused: true }).why('move'), WHY.paused);
  assert.equal(gateOf({ ...up, paused: true }).why('power.release'), null, 'Release: taken while paused');
  assert.equal(gateOf({ ...up, off: true, state: 'off' }).why('move'), WHY.off);
  assert.equal(gateOf({ ...up, off: true, state: 'off' }).why('sim.drop'), null, 'the Pitcher: its world runs without the drives');
  assert.equal(gateOf({ ...up, lead: '#7 agent' }).why('move'), LEASED('#7 agent'));
  assert.equal(gateOf({ ...up, lead: '#7 agent' }).why('move'), 'Another page drives (#7 agent): Take control');
  assert.equal(gateOf({ ...up, lead: '#7 agent' }).why('stopScript'), null, 'a free verb (a script\'s Stop) is every page\'s');
  assert.equal(gateOf({ ...up, up: false, paused: true }).why('move'), WHY.down, 'no link is the first reason');
  assert.equal(gateOf({ ...up, up: false, paused: true }).why('stopScript'), null, 'a stop is never locked (DV8): with no link it is refused where it is pressed');
});

test('has: whether this hub takes a verb (hello.verbs), not a kind flag', () => {
  const hello = { verbs: [{ type: 'sim', action: 'drop' }, { type: 'move', action: null }] };
  assert.ok(has(hello, 'sim', 'drop') && has(hello, 'move'));
  assert.equal(has(hello, 'sim', 'throw'), null);
  assert.equal(has({}, 'move'), null);
});

test('refusals: one route per type, and per sim action; a pause or a rate never lands on the Pitcher', () => {
  assert.equal(route('stream'), 'target');
  assert.equal(route('mode'), 'console');
  assert.equal(route('sim', 'pause'), 'console');
  assert.equal(route('sim', 'timescale'), 'console');
  assert.equal(route('sim', 'throw'), 'pitcher');
  assert.equal(route('sim', 'preview'), 'pitcher');
  for (const a of ['disturb', 'undisturb', 'stream']) assert.equal(route('sim', a), 'disturb');
  assert.equal(route('stopScript'), 'target');
  assert.equal(route('shadow'), 'compare');
  assert.equal(route('cal', 'status'), 'calibrate');
  assert.equal(route('calrun', 'zero.apply'), 'calibrate');
  assert.equal(route('calrun', undefined, 'cal-trim-0±'), 'calibrate');
  assert.equal(route('nowhere'), null);
  // a verb row's widget prefix routes first (the host answers the widget with the refusal); the type's table is the fallback
  assert.equal(route('power', 'reboot', 'power.reboot'), 'power');
  assert.equal(route('claim', undefined, 'lease.chip'), 'console');
  assert.equal(route('script', null, 'script.run'), 'target'); // a Run's widget: its type's owner
  assert.equal(route('script', 'pause', null), 'legs'); // a pause is the legs card's own (exact key)
  assert.equal(route('nowhere', undefined, 'move.go'), 'target');
  assert.equal(route('mode', undefined, 'bar.modes'), 'console');
  assert.equal(route('nowhere', undefined, 'cal-history'), 'calibrate'); // a widget prefix with no dot (the Calibrate controls)
});

test('a refusal goes to the window that owns it: the top bar for a pause or a rate or a mode, the Pitcher only for its own actions', () => {
  const got = [];
  const rec = (name) => (...a) => got.push([name, ...a]);
  const windows = new Map(Object.entries({ console: { refused: rec('console') }, pitcher: { refused: rec('pitcher') }, disturb: { refused: rec('disturb') } }));
  const r = makeRefusals({ windows, fallback: rec('now'), mode: () => 'move' });
  r.refused({ re: 'sim', action: 'pause', message: 'the simulation is paused: Resume first' });
  assert.deepEqual(got, [['console', 'the simulation is paused: Resume first', 'pause', 'sim']]);
  got.length = 0;
  r.refused({ re: 'sim', action: 'timescale', message: 'past what this computer runs' });
  assert.deepEqual(got, [['console', 'past what this computer runs', 'timescale', 'sim']]);
  got.length = 0;
  r.refused({ re: 'sim', action: 'throw', message: 'no ball' });
  assert.deepEqual(got, [['pitcher', 'no ball', 'throw', 'sim']]);
  got.length = 0;
  r.refused({ re: 'mode', message: 'the host holds Balance' });
  assert.deepEqual(got, [['console', 'the host holds Balance', undefined, 'mode']]); // the console follows the host's mode (its frame) and says it on the Now panel
});

test('out of reach is one format; the Target says what its sliders do now', () => {
  assert.equal(outOfReach('leg 2'), 'out of reach: leg 2');
  assert.equal(targetHint('stream', null), 'Stream: live');
  assert.equal(targetHint('move', null), 'draft: Go to send');
  assert.equal(targetHint('stream', WHY.paused), WHY.paused);
  assert.equal(targetHint('move', WHY.paused), PAUSED_DRAFT, 'a Move draft applies on Resume');
  assert.equal(targetHint('move', WHY.off), 'draft: Go to send', 'a draft is editable whatever the gate says');
  assert.equal(targetHint('stream', WHY.down), WHY.down);
});

test('a refused target says it in the one out-of-reach format, the held target after it', () => {
  assert.equal(noteOf({ refused: true, failed: [2], why: null }), 'out of reach: leg 2 · the target stays at the last reachable pose');
  assert.equal(noteOf({ refused: true, failed: [1], why: 'leg 1 out of reach' }, false), 'out of reach: leg 1 out of reach');
  assert.equal(noteOf({ ok: true }), '');
});

test('P pauses or resumes only where the Pause button is shown (a sim) and the link is up', () => {
  const keys = [], sent = [];
  document.addEventListener = (type, fn) => { if (type === 'keydown') keys.push(fn); };
  document.body.replaceChildren();
  const press = (key) => keys.forEach((fn) => fn({ key, target: document.createElement('div'), preventDefault() {} }));
  let up = true;
  const pc = pauseControl((on) => sent.push(on), { up: () => up });
  press('p');
  assert.deepEqual(sent, [], 'no sim (hello): no button, no P');
  pc.hello({ paused: false, t: 0 });
  up = false;
  press('p');
  assert.deepEqual(sent, [], 'the link is down: nothing sent');
  up = true;
  press('P');
  assert.deepEqual(sent, [true]);
});

test('the no-ball line names the Pitcher\'s Place, not a Drop', () => {
  const f = { host: { mode: 'balance', power: { state: 'on', drives: [] } }, rt: 1, sim: { ball: null, behind: false } };
  const s = status(f, { mode: 'balance', target: [0, 0], settle: 5 });
  assert.equal(s.text, 'no ball');
  assert.match(s.say, /Place/);
  assert.doesNotMatch(s.say, /Drop/);
});

test('Enable waits with its reason while gated; Release stays (the host takes it while paused)', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => 0, later: () => 0 });
  c.frame(POWER('stopped'), { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' });
  c.gate(WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Enable')), true);
  assert.equal(byLabel(c.root, 'Enable').title, WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Release')), false);
  byLabel(c.root, 'Release').dispatchEvent(new Event('click'));
  byLabel(c.root, 'Confirm release').dispatchEvent(new Event('click')); // two presses (power.js ARM_MS)
  assert.deepEqual(sent.map(noAsk), [{ type: 'power', action: 'release' }]);
  c.gate(null);
  assert.equal(locked(byLabel(c.root, 'Enable')), false);
  assert.notEqual(byLabel(c.root, 'Enable').title, WHY.paused);
});

test('Go waits with its reason while gated; Escape drops a pending Go, which is then never sent', () => {
  const sent = [], checks = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (t, s) => sent.push([t, s]), getTarget: () => [0, 0, 0, 0, 0, 0],
    check: () => checks.push(1) });
  const go = p.tail[1];
  p.gate(WHY.paused);
  assert.equal(locked(go), true);
  assert.equal(go.title, WHY.paused);
  go.dispatchEvent(new Event('click'));
  assert.equal(sent.length, 0);
  assert.equal(checks.length, 0);
  p.gate(null);
  assert.equal(locked(go), false);
  go.dispatchEvent(new Event('click')); // no verdict: the check first
  assert.equal(checks.length, 1);
  p.escape();
  p.verdict('clear');
  assert.equal(sent.length, 0, 'the Go Escape dropped is never sent');
});

// the Reboot row (web/control/power/reboot.js): each leg's button is the gate's to lock, and keeps its node while the host's legs stay the same
// (its focus and its busy wait)
test('Reboot: each leg is locked by the gate and keeps its button while the legs stay', () => {
  const c = powerCard(desk, () => {}, { clock: () => 0, later: () => 0 });
  c.hello({ verbs: [{ type: 'power', action: 'reboot' }] });
  c.frame(POWER('off'), { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: { legs: [1, 2] } });
  const b1 = byLabel(c.root, 'Reboot L1');
  assert.ok(b1, 'the leg button is there');
  assert.equal(locked(b1), false, 'open: no reason');
  c.gate(WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Reboot L1')), true, 'the gate locks the leg button');
  c.gate(null);
  c.frame(POWER('stopped'), { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: { legs: [1, 2] } });
  assert.equal(byLabel(c.root, 'Reboot L1'), b1, 'the same legs: the same button node');
});

// the landing confirmation (web/control/power/landing.js): shown while the frame holds Enable for a whole turn in doubt (power_can.enable
// turn_doubt, #389), with the host's words (host.power.held); its first press arms, a second within ARM_MS sends calrun zero.apply from
// the landing; the frame that no longer holds hides it. A refusal's text never shows it, and neither does a journal hold (cal_pending)
test('the landing confirmation follows the frame: shown on turn_doubt with the hold, two presses send it, hidden once the hold lifts', () => {
  const sent = [];
  let now = 0;
  const body = [];
  const d = { add: (o) => { body.push(...(o.body ?? [])); const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
  const c = powerCard(d, (m) => sent.push(m), { clock: () => now, later: () => 0 });
  c.frame(POWER('off'), { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' });
  const row = body.find((n) => n.classList?.contains('landing'));
  assert.equal(row.hidden, true, 'hidden until the host asks');
  c.failed('enable: turn_doubt: no last_q — confirm landing');
  assert.equal(row.hidden, true, 'a refusal is not the frame: still hidden');
  const HELD = 'turn_doubt: continuity leg 3 k=+1 Δ=22.4°';
  const can = { enable: 'turn_doubt', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
  c.frame({ ...POWER('off'), held: 'cal_pending: rezero 7 outcome unknown' }, { ...can, enable: 'cal_pending' });
  assert.equal(row.hidden, true, 'a journal hold: no re-zero clears it, so no landing');
  c.frame({ ...POWER('off'), held: HELD }, can);
  assert.equal(row.hidden, false, 'shown while a whole turn is in doubt');
  assert.ok(row.textContent.includes('continuity leg 3 k=+1'), 'with the host\'s words: which leg, how far');
  assert.ok(!row.textContent.includes('turn_doubt'), 'without the code prefix');
  byLabel(row, 'Confirm landing').dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [], 'the first press arms, sends nothing');
  now = 100;
  byLabel(row, 'Yes: it stands as drawn').dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'calrun', action: 'zero.apply', source: 'landing', legs: 'all' }]);
  assert.equal(row.hidden, false, 'sent: the row waits for the frame');
  c.frame(POWER('off'), { ...can, enable: null });
  assert.equal(row.hidden, true, 'the hold lifted: hidden');
});
