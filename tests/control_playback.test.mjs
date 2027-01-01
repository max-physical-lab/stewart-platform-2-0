// The windows of this machine's plan that stay on the desk while a recording plays (the playback itself: hw-console tests/control_playback.test.mjs).
import assert from 'node:assert/strict';
import test from 'node:test';

const { WINDOWS, WINDOW_IDS } = await import('../web/control/plan.js');

test('while a recording plays the page is its own: only the windows that draw it stay', () => {
  assert.deepEqual(WINDOW_IDS.filter((id) => WINDOWS[id].layout?.recorded), ['tracking', 'time']);
});
