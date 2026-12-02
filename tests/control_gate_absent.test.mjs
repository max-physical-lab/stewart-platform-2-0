// The gate with no verb row on this machine (gate.js STRICT_ROW / STOP_ROW): a control whose row is absent waits for what the host's
// most cautious row waits for (a lease, a pause), its power need is unknown so it locks; a stop is never locked, row or no row.
// The matrix: row (present | absent) x (paused | leased | free) x (stop | non-stop), each cell's expected words from the host's order.
import assert from 'node:assert/strict';
import test from 'node:test';

const { createGate, LEASED, WHY, STRICT_ROW } = await import('../web/control/gate/gate.js');
const UNKNOWN = 'No verb row for this control on this machine';

// the present row of a non-stop control: a lease of its own (not free), no pause, power any
const PRESENT = { type: 'drive', action: null, lease: 'mine', pausedOk: false, power: 'any', stop: false };
const STOP = { type: 'power', action: 'stop', lease: 'free', pausedOk: true, power: 'any', stop: true };
const gateWith = (row, facts) => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, ...facts, row: () => row }));

const CASES = [
  // [label, facts, expected reason for a present non-stop row, expected for an absent row]
  ['paused', { paused: true }, WHY.paused, WHY.paused],
  ['leased', { lead: '#7 agent' }, LEASED('#7 agent'), LEASED('#7 agent')],
  ['paused and leased', { paused: true, lead: '#7 agent' }, LEASED('#7 agent'), LEASED('#7 agent')], // the lease is refused first (admit_common)
  ['free', {}, null, UNKNOWN],
];

for (const [label, facts, presentWant, absentWant] of CASES) {
  test(`non-stop, row present, ${label}: ${presentWant ?? 'open'}`, () => {
    assert.equal(gateWith(PRESENT, facts).why('drive'), presentWant);
  });
  test(`non-stop, row absent, ${label}: ${absentWant ?? 'open'}`, () => {
    assert.equal(gateWith(null, facts).why('drive'), absentWant);
  });
}

test('stop, row present: never locked, paused, leased or not', () => {
  for (const facts of [{}, { paused: true }, { lead: '#7' }, { up: false }]) {
    assert.equal(gateWith(STOP, { up: true, ...facts }).why('power.stop'), null, JSON.stringify(facts));
  }
});

test('stop, row absent: still never locked (the stop keys: power.stop, calrun.job.stop, stopScript)', () => {
  for (const facts of [{}, { paused: true }, { lead: '#7' }]) {
    for (const key of ['power.stop', 'calrun.job.stop', 'stopScript']) {
      assert.equal(gateWith(null, facts).why(key), null, `${key} ${JSON.stringify(facts)}`);
    }
  }
  assert.equal(gateWith(null, {}).why({ type: 'power', action: 'stop' }), null, 'the object form');
});

test('the strictest row is a lease, a pause and an unknown power: an absent row never opens by default', () => {
  assert.notEqual(STRICT_ROW.lease, 'free');
  assert.equal(STRICT_ROW.pausedOk, false);
  assert.equal(STRICT_ROW.power, 'unknown');
  assert.equal(STRICT_ROW.stop, false);
});
