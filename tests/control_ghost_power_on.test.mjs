// The powered twin of control_ghost_power_off.test.mjs: built with the first hello's power on, the ghost is shown at the
// first paint (the console's Ghost toggle starts pressed), not only after a power change.
import assert from 'node:assert/strict';
import test from 'node:test';
import { buildPage } from './control_window_api.mjs';
import { FIRST } from './control_window_env.mjs';

test('built with the first hello power on, the ghost is shown', async () => {
  const { win } = await buildPage({ ...FIRST, power: 'on' });
  assert.equal(win.ghost.shown(), true);
});
