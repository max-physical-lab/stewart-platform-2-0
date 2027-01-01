import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// Platform pose and speed inputs on the kit.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
const { movePanel } = await import('hwc/control/move.js');
const { posePanel } = await import('hwc/control/pose.js');

test('the move speed is the kit slider: a 5 % grid from 5 to 100, its readout a percentage that follows the drag', () => {
  const p = movePanel({ reason: laneFor(),  running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {} });
  const range = p.tail[0].querySelector('input'), out = p.tail[0].querySelector('output');
  assert.equal(range.getAttribute('step'), '5');
  assert.equal(range.getAttribute('min'), '5');
  assert.equal(range.getAttribute('max'), '100');
  assert.equal(out.textContent, '60 %');
  range.value = '75';
  range.dispatchEvent(new Event('input'));
  assert.equal(out.textContent, '75 %');
});


test('Rest and the six sliders are locked with the reason as their title; unlocked, their own titles come back', () => {
  const p = posePanel({ reason: laneFor(),  home: [0, 0, 0, 0, 0, 0], extent: [[-10, -5, -5, -5, -5, -5], [10, 5, 5, 5, 5, 5]], host: () => new Promise(() => {}) });
  const rest = p.root.querySelectorAll('button')[0];
  const range = p.root.querySelectorAll('input')[0];
  const own = rest.getAttribute('title');
  p.lock('Power is off');
  assert.equal(rest.getAttribute('aria-disabled'), 'true');
  assert.equal(rest.getAttribute('title'), 'Power is off', 'the lock\'s reason is the title');
  assert.equal(range.disabled, true);
  assert.equal(range.getAttribute('title'), 'Power is off');
  p.lock(null);
  assert.equal(rest.getAttribute('aria-disabled'), null);
  assert.equal(rest.getAttribute('title'), own, 'unlocked: the own title is back');
  assert.ok(!range.disabled);
});

// Rest while locked: the title is the lock's reason; a streaming change in that lock keeps the reason, and unlocking shows the
// streaming-aware title (the own title the streaming change set), not the one from before it
test('Rest: toggling streaming while locked keeps the lock reason as the title; unlocked, the streaming-aware title shows', () => {
  const p = posePanel({ reason: laneFor(),  home: [0, 0, 0, 0, 0, 0], extent: [[-10, -5, -5, -5, -5, -5], [10, 5, 5, 5, 5, 5]], host: () => new Promise(() => {}) });
  const rest = p.root.querySelectorAll('button')[0];
  const idle = 'Set the target to home', live = 'Go home';
  assert.equal(rest.getAttribute('title'), idle);
  p.lock('Power is off');
  assert.equal(rest.getAttribute('title'), 'Power is off');
  p.streaming(true);
  assert.equal(rest.getAttribute('title'), 'Power is off', 'locked: the reason stays the title while streaming changes');
  assert.equal(rest.getAttribute('aria-disabled'), 'true');
  p.lock(null);
  assert.equal(rest.getAttribute('aria-disabled'), null);
  assert.equal(rest.getAttribute('title'), live, 'unlocked: the streaming-aware title');
  p.streaming(false);
  assert.equal(rest.getAttribute('title'), idle);
});
