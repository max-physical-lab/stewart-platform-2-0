// This machine's axes are millimetres and degrees (web/control/poseaxes.js): a move that ended short says both. The busy ends are
// tested in hw-console.
import '../web/control/poseaxes.js';
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const { movePanel } = await import('hwc/control/move.js');
const { reasonSlot } = await import('hwc/control/notice/index.js');

test('a Go that ended short says the distance in mm and the turn in degrees', () => {
  const told = [];
  const p = movePanel({ reason: reasonSlot().lane(0, { visible: () => true }), running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0],
    tell: (text, tone) => told.push([text, tone]) });
  p.planned({ T: 1, job: 'boot-7' });
  p.record({ job: 'boot-7', status: 'ended', outcome: 'short', target: [0, 0, 0, 0, 0, 0], evidence: [{ pose: [3, 0, 0, 0, 0, 1] }] });
  assert.deepEqual(told.at(-1), ['Last move did not arrive: 3.0 mm, 1.0° off', 'bad']);
});
