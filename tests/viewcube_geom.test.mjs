// hwc/web/operator/viewcube-geom.js (the view cube's pure geometry, direct): the CSS matrices are homogeneous 4x4 (w = 1), the arrow keys
// name their steps, and a cell's name says its faces. tests/viewcube.test.mjs pins the views; this pins the seam's own shapes.
import assert from 'node:assert/strict';
import test from 'node:test';
import { EL_MAX, FACES, KEY_STEP, cellDir, cellName, cubeMatrix, faceMatrix, nextView, viewOf } from 'hwc/operator/viewcube-geom.js';

test('a pole click and the last keyboard step reach the same camera limit', () => {
  assert.equal(EL_MAX, 89.9);
  for (const [face, step] of [['top', 1], ['bottom', -1]]) {
    const center = cellDir(FACES.find(([name]) => name === face), 1, 1);
    const expected = [90, step * EL_MAX];
    assert.deepEqual(viewOf(center, 80), expected);
    assert.deepEqual(nextView(80, 45 * step, 0, step), expected);
  }
});

test('the CSS matrices are homogeneous: the last column is (0, 0, 0, 1), so a point keeps its w', () => {
  const m = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  for (const out of [cubeMatrix(m), faceMatrix(FACES[0], 30), faceMatrix(FACES[5], 0)]) {
    assert.equal(out.length, 16);
    assert.equal(out[15], 1);
    assert.deepEqual([out[3], out[7], out[11]], [0, 0, 0]);
  }
});

test('the arrow keys are the four unit steps: Left and Right turn in az, Up and Down go a ring', () => {
  assert.deepEqual(KEY_STEP.ArrowLeft, [-1, 0]);
  assert.deepEqual(KEY_STEP.ArrowRight, [1, 0]);
  assert.deepEqual(KEY_STEP.ArrowUp, [0, 1]);
  assert.deepEqual(KEY_STEP.ArrowDown, [0, -1]);
  assert.equal(Object.keys(KEY_STEP).length, 4);
});

test('a cell is named for the faces it leans to: the centre of a face is its name, an edge two, a corner three', () => {
  const front = FACES.find((f) => f[0] === 'front');
  assert.equal(cellName(front, 1, 1), 'front');
  assert.equal(cellName(front, 0, 1), 'front · left');
  assert.equal(cellName(front, 2, 2), 'front · right · bottom');
});
