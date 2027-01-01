import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The page's gate (web/control/gate/gate.js: the store, the reasons), the refusals' routing to the owning window (web/control/window/defineWindow.js route, refusals.js makeRefusals),
// and the controls the gate locks on happy-dom (power.js, move.js): one reason per control, Escape drops a pending Go,
// a refused pause or rate says so in the top bar and never lands on the Pitcher card, the out-of-reach format.
// (The gate's row-by-row table against the host's policy: control_gate_table.test.mjs.)
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them

install();
const { createGate, LEASED, WHY } = await import('hwc/control/gate/gate.js');
const { PAUSED_DRAFT, has, targetHint } = await import('../web/control/status.js');
const { rowOf, setVerbs } = await import('hwc/control/verbmsg.js');
const { noteOf, OUT_OF_REACH } = await import('../web/control/verdict.js');
const { pauseControl } = await import('hwc/control/pause.js');
const { makeRefusals } = await import('hwc/control/refusals.js');
const { ownerIndex, routeIn } = await import('hwc/control/window/defineWindow.js');
const { WINDOWS } = await import('../web/control/plan.js');
const route = (re, action, widget) => routeIn(ownerIndex(WINDOWS), re, action, widget); // the page's routing (refusals.js makeRefusals, over WINDOWS)
const { powerCard } = await import('hwc/control/power.js');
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
  assert.equal(gateOf({ ...up, lead: '#7 agent' }).why('move'), LEASED);
  assert.equal(gateOf({ ...up, lead: '#7 agent' }).why('move'), 'Someone else has control');
  assert.equal(gateOf({ ...up, lead: '#7 agent' }).why('stopScript'), null, 'a free verb (a script\'s Stop) is every page\'s');
  assert.equal(gateOf({ ...up, up: false, paused: true }).why('move'), WHY.down, 'no link is the first reason');
  assert.equal(gateOf({ ...up, up: false, paused: true }).why('stopScript'), null, 'a stop is never locked (DV8): with no link it is refused where it is pressed');
});

test('has: whether this hub takes a verb (hello.verbs), not a kind flag', () => {
  const hello = { verbs: [{ type: 'sim', action: 'drop' }, { type: 'move', action: null }] };
  setVerbs(hello.verbs); // the rows the hello brought (the verbs step sets them on the page)
  assert.ok(has('sim', 'drop') && has('move'));
  assert.equal(has('sim', 'throw'), null);
  setVerbs([]); // no rows yet: nothing can be built
  assert.equal(has('move'), null);
  useVerbRows();
});

test('refusals: one route per type, and per sim action; a pause or a rate never lands on the Pitcher', () => {
  assert.equal(route('stream'), 'target');
  assert.equal(route('mode'), 'console');
  assert.equal(route('sim', 'pause'), 'console');
  assert.equal(route('sim', 'timescale'), 'console');
  assert.equal(route('sim', 'throw'), 'pitcher');
  assert.equal(route('sim', 'preview'), 'pitcher');
  for (const a of ['disturb', 'stream']) assert.equal(route('sim', a), 'disturb');
  assert.equal(route('stopScript'), 'target');
  assert.equal(route('cal', 'status'), 'power');
  assert.equal(route('calrun', 'vision.apply'), 'power');
  assert.equal(route('calrun', undefined, 'cal-job-stop'), 'power');
  assert.equal(route('nowhere'), null);
  // a verb row's widget prefix routes first (the host answers the widget with the refusal); the type's table is the fallback
  assert.equal(route('power', 'reboot', 'power.stop'), 'power');
  assert.equal(route('claim', undefined, 'lease.chip'), 'console');
  assert.equal(route('script', null, 'script.run'), 'target'); // a Run's widget: its type's owner
  for (const action of ['pause', 'resume']) assert.equal(route('script', action, null), 'target');
  assert.equal(route('nowhere', undefined, 'move.go'), 'target');
  assert.equal(route('mode', undefined, 'bar.modes'), 'console');
  assert.equal(route('nowhere', undefined, 'cal-job-stop'), 'power'); // a widget prefix with no dot (the Calibrate controls)
});

test('a refusal goes to the window that owns it: the top bar for a pause or a rate or a mode, the Pitcher only for its own actions', () => {
  const got = [];
  const rec = (name) => (...a) => got.push([name, ...a]);
  const windows = new Map(Object.entries({ console: { refused: rec('console') }, pitcher: { refused: rec('pitcher') }, disturb: { refused: rec('disturb') } }));
  const r = makeRefusals({ windows, registry: WINDOWS, fallback: rec('now'), mode: () => 'move' });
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
  assert.equal(OUT_OF_REACH, 'Out of reach');
  assert.equal(targetHint('stream', null), 'Live');
  assert.equal(targetHint('move', null), 'Press Go to move');
  assert.equal(targetHint('stream', WHY.paused), WHY.paused);
  assert.equal(targetHint('move', WHY.paused), PAUSED_DRAFT, 'a Move draft applies on Resume');
  assert.equal(targetHint('move', WHY.off), 'Press Go to move', 'a draft is editable whatever the gate says');
  assert.equal(targetHint('stream', WHY.down), WHY.down);
});

test('a refused target says it in the one out-of-reach format, whatever leg the host names', () => {
  assert.equal(noteOf({ refused: true, failed: [2], why: null }), 'Out of reach');
  assert.equal(noteOf({ refused: true, failed: [1], why: 'leg 1 out of reach' }), 'Out of reach');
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

test('Resume (Enable while the motors still hold) waits with its reason while gated; Release stays (the host takes it while paused)', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { ...POWER_RIG, clock: () => 0, later: () => 0 });
  c.frame({ host: { power: POWER('stopped') }, power_can: { enable: null, release: null, stop: null, clear: 'not_clearable' } });
  c.gate(WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Resume')), true);
  assert.equal(byLabel(c.root, 'Resume').title, WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Release')), false);
  byLabel(c.root, 'Release').dispatchEvent(new Event('click'));
  byLabel(c.root, 'Sure?').dispatchEvent(new Event('click')); // two presses (power.js ARM_MS): the second one is labelled Sure?
  assert.deepEqual(sent.map(noAsk), [{ type: 'power', action: 'release' }]);
  c.gate(null);
  assert.equal(locked(byLabel(c.root, 'Resume')), false);
  assert.notEqual(byLabel(c.root, 'Resume').title, WHY.paused);
});

test('Go waits with its reason while gated; Escape drops a pending Go, which is then never sent', () => {
  const sent = [];
  let decided = false;
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (t, s) => sent.push([t, s]), getTarget: () => [0, 0, 0, 0, 0, 0],
    decided: () => decided });
  const go = p.tail[1];
  p.gate(WHY.paused);
  assert.equal(locked(go), true);
  assert.equal(go.title, WHY.paused);
  go.dispatchEvent(new Event('click'));
  assert.equal(sent.length, 0);
  p.gate(null);
  assert.equal(locked(go), false);
  go.dispatchEvent(new Event('click')); // the sliders' pose is not decided yet: Go waits for it
  p.escape();
  decided = true;
  p.decision();
  assert.equal(sent.length, 0, 'the Go Escape dropped is never sent');
});

// the Machine's recovery: a doubt about the legs' trusted angles is the alarm, and Calibrate is then the way out (web/control/power/recovery.js trouble);
// the page prints the legs it names, never the host's text. The alarm and the primary face go when the frame clears.
test('a turn in doubt: the lost leg is the alarm and Calibrate is the way out, until the frame clears', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { ...POWER_RIG, clock: () => 0, later: () => 0 });
  // held by reference: after the click the label reads Starting… until the host answers, so a label lookup would miss it
  const start = byLabel(c.root, 'Calibrate');
  const can = { enable: null, release: null, stop: null, clear: 'not_clearable' };
  c.frame({ host: { power: POWER('off') }, power_can: can });
  assert.equal(start.classList.contains('primary'), false, 'no doubt: Calibrate is not the way out');
  c.frame({ host: { power: POWER('off'), zeros: { unverified: true, legs: [3] } }, power_can: can });
  assert.ok(c.root.textContent.includes('Leg 3 position lost'), 'the alarm names the leg');
  assert.equal(start.classList.contains('primary'), true, 'the doubt makes Calibrate the way out');
  start.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'calrun', action: 'recalibrate' }]);
  c.frame({ host: { power: POWER('off') }, power_can: can });
  assert.ok(!c.root.textContent.includes('position lost'), 'the frame cleared: no alarm');
  assert.equal(start.classList.contains('primary'), false, 'the frame cleared: Calibrate is not the way out');
});
