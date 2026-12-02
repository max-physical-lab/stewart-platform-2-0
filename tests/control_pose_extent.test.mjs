// The pose panel's reach from a hello (web/control/pose.js home): a reach whose axis lacks an extreme (a NaN end) keeps the last reach,
// so no slider span and no ranges box is built from NaN (the slider refuses a NaN span, and the ranges row refuses a NaN box). The ranges
// ask after it is the last finite reach's box; a complete reach that comes later moves the box.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: a ranges message is built from them

install();
const { posePanel } = await import('../web/control/pose.js');

const HOME = [0, 0, 0, 0, 0, 0];
const FULL = [[-10, -5, -5, -5, -5, -5], [10, 5, 5, 5, 5, 5]];
const WIDER = [[-9, -4, -4, -4, -4, -4], [9, 4, 4, 4, 4, 4]];
const PARTIAL = [[-7, -3, -3, -3, -3], [7, 3, 3, 3, 3]]; // the sixth axis's extremes are missing from the hello

test('a hello whose reach lacks an axis keeps the last reach: no throw, and the ranges box stays finite', () => {
  const asks = [];
  const p = posePanel({ home: HOME, extent: FULL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  assert.doesNotThrow(() => p.home(HOME, PARTIAL));
  p.redraw();
  assert.equal(asks.length, 1);
  assert.ok(asks[0].flat().every(Number.isFinite), 'the box is finite');
  assert.deepEqual(asks[0], [FULL[0], FULL[1]], 'the last reach is the box');
});

test('a complete reach after a partial one moves the box', () => {
  const asks = [];
  const p = posePanel({ home: HOME, extent: FULL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  p.home(HOME, PARTIAL);
  p.home(HOME, WIDER);
  p.redraw();
  assert.deepEqual(asks.at(-1), [WIDER[0], WIDER[1]]);
});
