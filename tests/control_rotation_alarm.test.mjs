// A hold that refuses every motion, on the page (#1830): the Machine window says it, the word is never "ready" and the commands that move the
// plate wait with its reason. The rotation alarm has an × that dismisses it; no other hold has. A stopped machine whose motors still hold the
// plate says so, and never reads as off.
import { ON, P, byLabel, card, liveFrame } from './control_power_card.mjs';
import assert from 'node:assert/strict';
import test from 'node:test';

const { createGate, reasonOf } = await import('hwc/control/gate/gate.js');
const { heldWords, setWords } = await import('hwc/control/hostwords.js');
const { errorWords, plainRefusal } = await import('hwc/control/plain.js');
const { makeView } = await import('hwc/control/power/view.js');
const { NO_MACHINE, rowOf: boardRowOf } = await import('../web/control/gate/boardstate.js');
const { powerView } = makeView(boardRowOf, NO_MACHINE); // this machine's board words (gate/boardstate.js)
const { holdOf } = await import('../web/control/power/recovery.js');
const { status } = await import('../web/control/status.js');
const { rowOf } = await import('hwc/control/verbmsg.js');

const TURNED = 'rotation_alarm: the plate IMU\'s rotation disagrees by 5.02 deg: a crank slipped';
const DOUBT = 'turn_doubt: guard trip (leg 3): calibrate';
const held = (why, state = 'stopped') => liveFrame({ ...P(state), held: why }, { ...ON, enable: null });
const alarm = (c) => c.root.querySelector('.machine-alarm').textContent;
const cross = (c) => c.root.querySelector('.dismiss');

for (const state of ['stopped', 'on'])
  test(`the rotation alarm is said while ${state}, and one press of × dismisses it`, () => {
    const { c, sent } = card();
    c.frame(held(TURNED, state));
    assert.equal(alarm(c), 'Machine turned, or a leg slipped');
    assert.ok(!c.root.textContent.includes('5.02'), 'none of the host\'s text');
    assert.equal(cross(c).hidden, false);
    assert.equal(cross(c).getAttribute('aria-label'), 'Clear this warning');
    cross(c).dispatchEvent(new Event('click'));
    assert.deepEqual(sent, [{ type: 'calrun', action: 'dismiss' }]);
    c.frame(held(null, state));
    assert.equal(alarm(c), '');
    assert.equal(cross(c).hidden, true);
  });

test('any other hold names Calibrate and has no ×', () => {
  const { c } = card();
  c.frame(held(DOUBT, 'on'));
  assert.equal(alarm(c), 'Position not confirmed');
  assert.equal(cross(c).hidden, true);
  assert.ok(byLabel(c.root, 'Calibrate').classList.contains('primary'));
});

test('a lost leg position outranks the rotation alarm: it cannot be waved off', () => {
  const { c } = card();
  const f = held(TURNED);
  f.host.zeros = { unverified: true, legs: [2] };
  c.frame(f);
  assert.equal(alarm(c), 'Leg 2 position lost');
  assert.equal(cross(c).hidden, true);
});

test('a safety stop outranks the rotation alarm: the × comes back when it is cleared', () => {
  const { c } = card();
  c.frame(held(TURNED, 'fault'));
  assert.equal(alarm(c), 'Safety stop');
  assert.equal(cross(c).hidden, true);
  c.frame(held(TURNED));
  assert.equal(cross(c).hidden, false);
});

test('the × goes with the line', () => {
  const { c } = card();
  c.frame(held(TURNED));
  c.forget();
  assert.equal(cross(c).hidden, true);
});

test('stopped with the motors holding is said, and the way on is Resume; off is off', () => {
  assert.equal(powerView(P('stopped')).text, 'stopped, motors on');
  assert.equal(powerView(P('fault')).text, 'safety stop, motors on');
  const off = ['off', 'off', 'off', 'off', 'off', 'off'];
  assert.equal(powerView({ ...P('stopped'), drives: off }).text, 'stopped');
  assert.equal(powerView({ ...P('off'), drives: off }).text, 'off');
  const { c } = card();
  c.frame(held(null, 'stopped'));
  assert.ok(byLabel(c.root, 'Resume') && !byLabel(c.root, 'Enable'));
  c.frame(liveFrame({ ...P('off'), drives: off }, { ...ON, enable: null }));
  assert.ok(byLabel(c.root, 'Enable') && !byLabel(c.root, 'Resume'));
});

test('an enabled machine with a hold is holding, not ready, in every mode', () => {
  for (const mode of ['move', 'stream', 'script', 'balance']) {
    const f = held(TURNED, 'on');
    assert.equal(status({ ...f, host: { ...f.host, pose: [0, 0, 0, 0, 0, 0] } }, { mode, target: [0, 0], settle: 3 }).text, 'holding', mode);
  }
});

const facts = (over = {}) => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, playback: null, calibrating: false, held: null, heldModes: ['balance'], row: rowOf, ...over });
test('the hold locks what moves the plate, with its own words, and leaves the ways out open', () => {
  setWords({ powerWords: { rotation_alarm: 'Clear the warning first' } });
  const words = heldWords(holdOf(held(TURNED)));
  assert.equal(words, 'Clear the warning first');
  const f = facts({ held: words });
  for (const type of ['stream', 'move', 'park', 'script'])
    assert.equal(reasonOf(f, rowOf(type, null)), words, type);
  assert.equal(createGate(() => f).why('mode:balance'), words);
  for (const [type, action] of [['mode', null], ['calrun', 'dismiss'], ['calrun', 'recalibrate'], ['power', 'release'], ['power', 'enable'], ['power', 'stop']])
    assert.equal(reasonOf(f, rowOf(type, action)), null, `${type}.${action}`);
  assert.equal(reasonOf(facts(), rowOf('move', null)), null);
  assert.equal(heldWords(holdOf(held(null))), null);
});

test('a motion the host ended says the machine stopped and holds, not that something went wrong', () => {
  assert.equal(errorWords({ hold: true }), 'Stopped, motors on');
  assert.equal(errorWords({ hold: false }), 'Stopped', 'the machine lost its power: the motors hold nothing');
  assert.equal(errorWords({}), 'Something went wrong');
  assert.equal(plainRefusal({ re: 'calrun', action: 'dismiss', message: 'a leg\'s position was lost' }).message, 'Calibrate instead');
});
