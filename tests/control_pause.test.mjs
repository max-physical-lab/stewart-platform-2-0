// The Pause button's state (web/control/pause.js): what the host says, and what this page asked
// that the host has not shown yet.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { VIEW, state } from '../web/control/pause.js';

test('pause state: the host\'s, until a request of this page shows', () => {
  assert.equal(state(false, null), 'running');
  assert.equal(state(true, null), 'paused');
  assert.equal(state(false, true), 'pausing'); // frames sent before the host took it
  assert.equal(state(true, true), 'paused');
  assert.equal(state(true, false), 'resuming');
  assert.equal(state(false, false), 'running');
});

test('pause view: the badge (with Resume) exactly while paused or resuming', () => {
  for (const [s, v] of Object.entries(VIEW)) assert.equal(v.badge, s === 'paused' || s === 'resuming', s);
  assert.equal(VIEW.paused.label, 'Resume');
  assert.equal(VIEW.running.label, 'Pause');
});
