// What of the gate's page is this machine's: where plan.js routes a refusal, the Target's hint (status.js) and the recovery alarm
// (power/recovery.js). The gate itself is tested in hw-console.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert
useVerbRows();

install();
const { WHY } = await import('hwc/control/gate/gate.js');
const { PAUSED_DRAFT, targetHint } = await import('../web/control/status.js');
const { makeRefusals } = await import('hwc/control/refusals.js');
const { ownerIndex, routeIn } = await import('hwc/control/window/defineWindow.js');
const { WINDOWS } = await import('../web/control/plan.js');
const route = (re, action, widget) => routeIn(ownerIndex(WINDOWS), re, action, widget); // the page's routing (refusals.js makeRefusals, over WINDOWS)
const { powerCard } = await import('hwc/control/power.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const POWER = (state, o = {}) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, clearable: false, ...o });
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);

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

test('the Target says what its sliders do now', () => {
  assert.equal(targetHint('stream', null), 'Live');
  assert.equal(targetHint('move', null), 'Press Go to move');
  assert.equal(targetHint('stream', WHY.paused), WHY.paused);
  assert.equal(targetHint('move', WHY.paused), PAUSED_DRAFT, 'a Move draft applies on Resume');
  assert.equal(targetHint('move', WHY.off), 'Press Go to move', 'a draft is editable whatever the gate says');
  assert.equal(targetHint('stream', WHY.down), WHY.down);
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
