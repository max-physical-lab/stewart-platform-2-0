import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The pose panel's reach from a hello (web/control/pose.js home): a reach whose axis lacks an extreme (a NaN end) keeps the last reach,
// so no slider span and no ranges box is built from NaN (the slider refuses a NaN span, and the ranges row refuses a NaN box). The ranges
// ask after it is the last finite reach's box; a complete reach that comes later moves the box.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: a ranges message is built from them

install();
const { posePanel } = await import('hwc/control/pose.js');

const ZERO = [0, 0, 0, 0, 0, 0];
const FULL = [[-10, -5, -5, -5, -5, -5], [10, 5, 5, 5, 5, 5]];
const WIDER = [[-9, -4, -4, -4, -4, -4], [9, 4, 4, 4, 4, 4]];
const PARTIAL = [[-7, -3, -3, -3, -3], [7, 3, 3, 3, 3]]; // the sixth axis's extremes are missing from the hello

test('a hello whose reach lacks an axis keeps the last reach: no throw, and the ranges box stays finite', () => {
  const asks = [];
  const p = posePanel({ reason: laneFor(),  home: ZERO, extent: FULL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  assert.doesNotThrow(() => p.home(ZERO, PARTIAL));
  p.redraw();
  assert.equal(asks.length, 1);
  assert.ok(asks[0].flat().every(Number.isFinite), 'the box is finite');
  assert.deepEqual(asks[0], [FULL[0], FULL[1]], 'the last reach is the box');
});

test('a complete reach after a partial one moves the box', () => {
  const asks = [];
  const p = posePanel({ reason: laneFor(),  home: ZERO, extent: FULL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  p.home(ZERO, PARTIAL);
  p.home(ZERO, WIDER);
  p.redraw();
  assert.deepEqual(asks.at(-1), [WIDER[0], WIDER[1]]);
});

// A partial or null reach at BOOT (the first hello, web/control/main.js) must not throw either: the panel starts on a zero-width track at home
// until a usable reach comes, and the ranges box stays finite (no NaN slider span).
const NULL_AXIS = [FULL[0], null];
const NAN_END = [[-10, -5, -5, -5, -5, NaN], FULL[1]];
test('a first hello with a partial, null-entry or NaN-end reach constructs without throwing', () => {
  for (const reach of [PARTIAL, NULL_AXIS, NAN_END, undefined]) {
    const asks = [];
    let p = null;
    assert.doesNotThrow(() => { p = posePanel({ reason: laneFor(),  home: ZERO, extent: reach, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) }); }, String(reach));
    p.redraw();
    assert.ok(asks.at(-1).flat().every(Number.isFinite), 'the box is finite');
  }
});

test('a usable reach after an unusable first one moves the box', () => {
  const asks = [];
  const p = posePanel({ reason: laneFor(),  home: ZERO, extent: PARTIAL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  p.home(ZERO, FULL);
  p.redraw();
  assert.deepEqual(asks.at(-1), [FULL[0], FULL[1]]);
});

test('a changed home with a usable reach moves the box; the same home with a partial one keeps the last reach', () => {
  const asks = [];
  const H2 = [1, 2, 3, 0, 0, 0];
  const p = posePanel({ reason: laneFor(),  home: ZERO, extent: FULL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  p.home(H2, WIDER);
  p.redraw();
  assert.deepEqual(asks.at(-1), [WIDER[0], WIDER[1]], 'a changed home with a complete reach takes the reach');
  p.home(H2, [FULL[0], null]);
  p.redraw();
  assert.deepEqual(asks.at(-1), [WIDER[0], WIDER[1]], 'a null-entry reach keeps the last one, no throw');
});

// Round 5 (review): a first hello with no usable reach puts the zero-width track at ITS home; a home that moves before a usable reach
// comes must rebuild that track from the new home (a span from the old one throws: its lo above its hi), and boot says there is no
// usable reach until one comes.
const H_ODD = [0.005, 0, 0, 0, 0, 0]; // a home whose offset to the old zero-width track rounds lo above hi
test('a home that moves before any usable reach rebuilds the zero-width track: no throw, the box stays finite', () => {
  const asks = [];
  const p = posePanel({ reason: laneFor(),  home: ZERO, extent: PARTIAL, host: () => new Promise(() => {}), onAsk: (pose, box) => asks.push(box) });
  assert.doesNotThrow(() => p.home(H_ODD, PARTIAL));
  assert.doesNotThrow(() => p.home([0.02, 0, 0, 0, 0, 0], undefined));
  p.redraw();
  assert.ok(asks.at(-1).flat().every(Number.isFinite), 'the box is finite');
  assert.deepEqual(asks.at(-1), [[0.02, 0, 0, 0, 0, 0], [0.02, 0, 0, 0, 0, 0]], 'the zero-width box sits at the new home');
});

test('boot without a usable reach says so on the panel, and a usable reach clears it', () => {
  const text = (p) => [...p.root.querySelectorAll("*")].map((n) => String(n.textContent ?? '')).join('|');
  const p = posePanel({ reason: laneFor(),  home: ZERO, extent: PARTIAL, host: () => new Promise(() => {}), onAsk: () => {} });
  assert.match(text(p), /Waiting for the machine/);
  p.home(ZERO, FULL);
  assert.doesNotMatch(text(p), /Waiting for the machine/, 'a usable reach clears the message');
});
