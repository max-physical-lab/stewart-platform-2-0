// This machine's crank chart: odd legs, whose limits are mirrored, are drawn in their own sense (web/shared/crank.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { crankSense } from '../web/shared/crank.js';

test('cranks: odd legs (limits mirrored) drawn in their own sense, one pair of bands', () => {
  const lim = [{ min: -141.075, max: 84.505 }, { min: -84.505, max: 141.075 }];
  const c = crankSense([...lim, ...lim, ...lim]);
  assert.deepEqual(c.sign, [1, -1, 1, -1, 1, -1]);
  assert.deepEqual([c.lo, c.hi], [-141.075, 84.505]);
  assert.deepEqual(crankSense([{ min: -30, max: 60 }, { min: -60.0001, max: 30 }]).sign, [1, -1]); // rounding: still mirrored
});
