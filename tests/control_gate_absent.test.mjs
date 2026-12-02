// The gate with no verb row on this machine (gate.js): the control is not on this kind or rig, so its reason is WHY.absent whatever the
// facts (paused, leased or free): a control that is not here does not wait for a pause or a lease. A stop is never locked, row or no row.
// The matrix: row (present | absent) x (paused | leased | free) x (stop | non-stop).
import assert from 'node:assert/strict';
import test from 'node:test';

const { createGate, LEASED, WHY } = await import('../web/control/gate/gate.js');

// the present row of a non-stop control: a lease of its own (not free), no pause, power any
const PRESENT = { type: 'drive', action: null, lease: 'mine', pausedOk: false, power: 'any', stop: false };
const STOP = { type: 'power', action: 'stop', lease: 'free', pausedOk: true, power: 'any', stop: true };
const gateWith = (row, facts) => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, ...facts, row: () => row }));

const CASES = [
  // [label, facts, expected for a present non-stop row]
  ['paused', { paused: true }, WHY.paused],
  ['leased', { lead: '#7 agent' }, LEASED('#7 agent')],
  ['paused and leased', { paused: true, lead: '#7 agent' }, LEASED('#7 agent')],
  ['free', {}, null],
];

for (const [label, facts, presentWant] of CASES) {
  test(`non-stop, row present, ${label}: ${presentWant ?? 'open'}`, () => {
    assert.equal(gateWith(PRESENT, facts).why('drive'), presentWant);
  });
  test(`non-stop, row absent, ${label}: not here (WHY.absent)`, () => {
    assert.equal(gateWith(null, facts).why('drive'), WHY.absent);
  });
}

test('stop, row present: never locked, whatever the facts', () => {
  for (const [, facts] of CASES) assert.equal(gateWith(STOP, { ...facts, up: true }).why('power.stop'), null);
});

test('stop, row absent: never locked (the stop keys: power.stop, calrun.job.stop, stopScript)', () => {
  for (const [, facts] of CASES) {
    const g = gateWith(null, facts);
    for (const k of ['power.stop', 'calrun.job.stop', 'stopScript']) assert.equal(g.why(k), null, `${k} with ${JSON.stringify(facts)}`);
  }
});

test('the absent reason is the page\'s words, not the host\'s refusal', () => {
  assert.equal(WHY.absent, 'Not available on this rig');
});

test('a stop with no row, in either spelling: never locked (the object form is the same control as the string)', () => {
  for (const [, facts] of CASES) {
    const g = gateWith(null, facts);
    assert.equal(g.why({ type: 'power', action: 'stop' }), null, `object power.stop with ${JSON.stringify(facts)}`);
    assert.equal(g.why({ type: 'stopScript' }), null, `object stopScript with ${JSON.stringify(facts)}`);
    assert.equal(g.why({ type: 'calrun', action: 'job.stop' }), null, `object calrun.job.stop with ${JSON.stringify(facts)}`);
  }
});
