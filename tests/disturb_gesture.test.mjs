// The hand gestures' arithmetic (web/control/disturb/gmodel.js): push force by drag length, hit impulse by hold time,
// the commands they send (host/primitive.py's fields) and the words for them.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { CHARGE_S, PULL_MM, charge, copyText, endMsg, hitMsg, impulseOf, pushMsg, pushOf, ring, sayHit, sayPush, streamMsg }
  from '../web/control/disturb/gmodel.js';

test('a push: along the horizontal drag, linear in its length up to the full pull, then capped', () => {
  const p = pushOf([0, 0, 40], [PULL_MM / 2, 0, 90], 60); // the height of the pointer's ray is not a push
  assert.deepEqual(p.dir, [1, 0, 0]);
  assert.equal(p.force, 30);
  assert.equal(pushOf([0, 0, 0], [0, -10 * PULL_MM, 0], 60).force, 60);
  assert.equal(pushOf([0, 0, 0], [3, 0, 0], 60), null); // too short to have a direction
  const d = pushOf([10, 10, 0], [10 + 30, 10 + 40, 0], 60);
  assert.ok(Math.abs(Math.hypot(...d.dir) - 1) < 1e-12 && d.length === 50);
});

test('a hit: the impulse grows with the hold, quadratically, to the cap at CHARGE_S, never zero', () => {
  assert.equal(charge(0), 0);
  assert.equal(charge(CHARGE_S * 1000), 1);
  assert.equal(charge(10 * CHARGE_S * 1000), 1);
  assert.equal(impulseOf(0, 2.5), 0.025);
  assert.equal(impulseOf(CHARGE_S * 500, 2.5), 0.625); // half the hold: a quarter of the cap
  assert.equal(impulseOf(5000, 2.5), 2.5);
  assert.deepEqual([ring(0).full, ring(CHARGE_S * 1000).full], [false, true]);
  assert.ok(Math.abs(ring(CHARGE_S * 500).sweep - Math.PI) < 1e-12);
});

test('the commands are the host primitive, rounded for the wire', () => {
  assert.deepEqual(hitMsg([30.04, -11.96], [0, 0, -1], 0.04), { type: 'sim', action: 'disturb', target: 'plate',
    kind: 'force', profile: 'impulse', size: 0.04, point: [30, -12], dir: [0, 0, -1] });
  assert.deepEqual(pushMsg([1, 2]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream',
    point: [1, 2], dir: [1, 0, 0] });
  assert.deepEqual(streamMsg([1.23456, 0, 0]), { type: 'sim', action: 'stream', vec: [1.2346, 0, 0] });
  assert.deepEqual(endMsg(), { type: 'sim', action: 'stream', end: true });
});

test('the words: the same ones the host says (host/primitive.py phrase)', () => {
  assert.equal(sayPush(3.2), '≈ Drag 3.2 N');
  assert.equal(sayHit(0.04), '≈ Tap 0.04 N·s');
  assert.equal(JSON.parse(copyText({ kind: 'tap', size: 0.04 })).action, 'disturb');
});
