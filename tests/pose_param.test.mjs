// The agent page's ?pose= goes through web/shared/pose-param.js (hwc's numsFromParam): an empty field is a typo and throws,
// it is never read as 0 (Number('') is 0), which would move the plate to another pose.
import assert from 'node:assert/strict';
import test from 'node:test';
import { poseParam } from '../web/shared/pose-param.js';

test('?pose=1,,2,3,4,5 is rejected: an empty field is a typo, not 0', () => {
  assert.throws(() => poseParam('1,,2,3,4,5'), /pose must be numbers, got 1,,2,3,4,5/);
  assert.throws(() => poseParam('1,2,3,4,5,x'), /pose must be numbers, got 1,2,3,4,5,x/);
});

test('?pose= as six numbers; absent is the zero pose', () => {
  assert.deepEqual(poseParam('0,0,0,0,0,1.5'), [0, 0, 0, 0, 0, 1.5]);
  assert.deepEqual(poseParam(null), [0, 0, 0, 0, 0, 0]);
});
