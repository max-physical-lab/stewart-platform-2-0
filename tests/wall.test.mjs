// A slider pose sure to close without asking the host (web/control/wall.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { inWall } from '../web/control/wall.js';

const walls = { pose: [0, 0, 10, 0, 0, 0], lo: [-20, -15, -5, -8, -8, -30], hi: [25, 15, 40, 8, 8, 30] };

test('one axis off the target, inside its interval: sure; the target itself too', () => {
  assert.ok(inWall(walls, [0, 0, 10, 0, 0, 0]));
  assert.ok(inWall(walls, [24.99, 0, 10, 0, 0, 0]));
  assert.ok(inWall(walls, [0, 0, -5, 0, 0, 0]));
  assert.ok(inWall(walls, [0, 0, 10, 0, 0, 30]));
});

test('past the interval, two axes off, or no walls: not sure', () => {
  assert.ok(!inWall(walls, [25.01, 0, 10, 0, 0, 0]));
  assert.ok(!inWall(walls, [0, 0, 10, 0, -8.5, 0]));
  assert.ok(!inWall(walls, [1, 1, 10, 0, 0, 0])); // a second slider before its walls came: each in its interval, not covered
  assert.ok(!inWall(null, [0, 0, 10, 0, 0, 0]));
});
