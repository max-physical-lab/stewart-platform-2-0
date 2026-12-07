// The hand gestures' arithmetic (web/control/disturb/gmodel.js, gtarget.js): a drag's magnitude on the plate's radius, a hit's impulse
// linear in its charge, the levels and their directions, and the commands they send (host/world/kinds.py's fields).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { CHARGE_S, MOUSE_PX, TOUCH_PX, charge, endMsg, impulseOf, magnitude, moveThreshold, ring, streamMsg } from '../web/control/disturb/gmodel.js';
import { TARGETS, TWIST_RAD, hitMsg, levelOf, startMsg, twistOf } from '../web/control/disturb/gtarget.js';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

test('a drag’s magnitude: its length over the plate’s radius on the screen, held to the cap', () => {
  assert.equal(magnitude(30, 60), 0.5);
  assert.equal(magnitude(300, 60), 1);
  assert.equal(magnitude(30, 0), 0); // no radius on the screen (the plate off it): nothing
  assert.equal(moveThreshold('mouse'), MOUSE_PX);
  assert.equal(moveThreshold('touch'), TOUCH_PX);
  assert.ok(TOUCH_PX > MOUSE_PX);
});

test('a hit: the impulse is linear in the charge, to the cap at CHARGE_S, never zero', () => {
  assert.equal(charge(0), 0);
  assert.equal(charge(CHARGE_S * 1000), 1);
  assert.equal(charge(10 * CHARGE_S * 1000), 1);
  assert.equal(impulseOf(0, 2.5), 0.025); // a hundredth of the cap: a light tap is still felt
  assert.equal(impulseOf(CHARGE_S * 500, 2.5), 1.25); // half the hold, half the cap (linear, not quadratic)
  assert.equal(impulseOf(5000, 2.5), 2.5);
  assert.equal(impulseOf(CHARGE_S * 250, 4) * 2, impulseOf(CHARGE_S * 500, 4));
  assert.deepEqual([ring(0).full, ring(CHARGE_S * 1000).full], [false, true]);
  assert.ok(Math.abs(ring(CHARGE_S * 500).sweep - Math.PI) < 1e-12);
});

test('the stream and its end are the host verb, rounded for the wire', () => {
  assert.deepEqual(streamMsg([1.23456, 0, -0.5]), { type: 'sim', action: 'stream', vec: [1.2346, 0, -0.5] });
  assert.deepEqual(endMsg(), { type: 'sim', action: 'stream', end: true });
});

test('each action is a host command: a drag or a rotate starts a stream, a hit is one impulse', () => {
  assert.deepEqual(startMsg('drag', TARGETS.plate, [1.04, 2]), { type: 'sim', action: 'disturb', kind: 'drag', point: [1, 2] });
  assert.deepEqual(startMsg('drag', TARGETS.ball, [0, 0]), { type: 'sim', action: 'disturb', kind: 'drag', target: 'ball' });
  assert.deepEqual(startMsg('rotate', TARGETS.spin, [90, 0]), { type: 'sim', action: 'disturb', kind: 'rotate' });
  assert.deepEqual(hitMsg(TARGETS.plate, [90, -30], 0.2, [0, 0, -1]), { type: 'sim', action: 'disturb', kind: 'hit', target: 'plate',
    size: 0.2, point: [90, -30], dir: [0, 0, -1] });
  assert.deepEqual(hitMsg(TARGETS.ball, [0, 0], 0.01, [0.6, 0.8, 0]), { type: 'sim', action: 'disturb', kind: 'hit', target: 'ball',
    size: 0.01, dir: [0.6, 0.8, 0] });
  assert.deepEqual(hitMsg(TARGETS.plate, [0, 0], 1, [-0.123456, 0, -0.992]).dir, [-0.1235, 0, -0.992], 'the direction at 4 decimals');
});

test('a drag: its direction is the hand’s, its level the magnitude times the cap, saturated at the cap', () => {
  const L = levelOf([0.6, 0.8], 30, 60, 8); // half the plate's radius: half the cap
  assert.deepEqual(L.dir, [0.6, 0.8, 0]);
  assert.equal(L.level, 4);
  assert.equal(L.frac, 0.5);
  assert.ok(Math.abs(Math.hypot(...L.vec) - 4) < 1e-9);
  assert.equal(levelOf([0.6, 0.8], 600, 60, 8).level, 8); // past the radius: the cap, not more
  assert.equal(levelOf([0.6, 0.8], 2, 60, 8), null); // too short to have a direction
  assert.equal(levelOf(null, 30, 60, 8), null); // no horizontal part: nothing
});

test('a rotate: the angle swept about the centre, signed, a quarter turn the full cap', () => {
  assert.deepEqual(twistOf(-TWIST_RAD / 2, 3).vec, [0, 0, -1.5]);
  assert.equal(twistOf(5, 3).level, 3);
  assert.equal(twistOf(0.01, 3), null);
});
