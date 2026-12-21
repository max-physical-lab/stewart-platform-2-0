// The ghost's first paint (web/control/page.js build, ghost.js): the store is seeded from the first hello's power and its
// subscribers fire only on a change, so build applies the seeded power once. A page opened with the machine off does not show
// the Ghost (its root is visible by default), though the console's Ghost toggle starts pressed. One build per process is the
// harness's limit (the window binder is a module singleton), so the powered case is control_ghost_power_on.test.mjs.
import assert from 'node:assert/strict';
import test from 'node:test';
import { buildPage } from './control_window_api.mjs';
import { FIRST } from './control_window_env.mjs';

test('built with the first hello power off, the ghost is not shown until the power comes on', async () => {
  const { win } = await buildPage({ ...FIRST, power: 'off' });
  assert.equal(win.ghost.shown(), false);
  win.store.setPower('on');
  assert.equal(win.ghost.shown(), true);
  win.store.setPower('off');
  assert.equal(win.ghost.shown(), false);
});
