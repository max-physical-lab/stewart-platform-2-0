// The Target window with an axis of no reach (its extent one value, so its track is zero-width: min === max): the window builds,
// re-homes and re-spans on the same ends without a throw, and the axis's slider keeps its value.
import assert from 'node:assert/strict';
import test from 'node:test';
import { EXTENT, HOME, panel } from './control_pose_fixture.mjs';

const FLAT = EXTENT.map((v) => [...v]);
FLAT[0][3] = FLAT[1][3] = HOME[3]; // roll: no reach, so its track is [0, 0] from home
const ROLL = 3;

test('a zero-width axis builds without a throw and shows its value', () => {
  const { p, ranges } = panel(undefined, FLAT);
  assert.equal(ranges[ROLL].getAttribute('min'), ranges[ROLL].getAttribute('max'));
  assert.equal(p.pose()[ROLL], HOME[ROLL]);
});

test('re-homing with a flat and with an open reach keeps the zero-width axis without a throw', () => {
  const { p, ranges } = panel(undefined, FLAT);
  assert.doesNotThrow(() => p.home(HOME, FLAT));
  assert.doesNotThrow(() => p.home(HOME, EXTENT));
  assert.notEqual(ranges[ROLL].getAttribute('max'), ranges[ROLL].getAttribute('min'), 'the track opens again with its reach');
  assert.doesNotThrow(() => p.home(HOME, FLAT));
  assert.equal(ranges[ROLL].getAttribute('min'), ranges[ROLL].getAttribute('max'));
});
