// The control page's reading of an hwc/1 frame and hello (web/control/frameq.js, plan.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { byLeg } from '../web/control/frameq.js';
import { modeNames } from '../web/control/plan.js';

test('the flat joint vector is the legs\' rows, in order', () => {
  const q = Array.from({ length: 36 }, (_, i) => i);
  const legs = byLeg(q, 6);
  assert.equal(legs.length, 6);
  assert.deepEqual(legs[0], [0, 1, 2, 3, 4, 5]);
  assert.deepEqual(legs[5], [30, 31, 32, 33, 34, 35]);
  assert.deepEqual(byLeg(q, 3)[1], q.slice(12, 24)); // the rows are as long as the vector says, not a fixed six
});

test('a vector that is not a whole number per leg is an error that says so', () => {
  assert.throws(() => byLeg([1, 2, 3, 4, 5], 2), /frame\.q has 5 entries/);
});

test('the modes are the hello\'s registry, in its order', () => {
  const hello = { modes: [{ name: 'idle', label: 'Idle' }, { name: 'balance', label: 'Balance' }] };
  assert.deepEqual(modeNames(hello), ['idle', 'balance']);
});
