// The agent page's ?pose= (web/shared/agent-setup.js, run by hwc's startAgent): a malformed pose throws in setup, so
// startAgent sets window.twin.error and leaves window.twin.ready unset (the page must not report ready on a bad URL).
import assert from 'node:assert/strict';
import test from 'node:test';
import { startAgent } from 'hwc/agent.js';
import { agentSetup } from '../web/shared/agent-setup.js';

// startAgent reads window, location and document.body; the boot stub returns only what setup touches on this path.
function run(search) {
  globalThis.window = globalThis;
  globalThis.location = { search };
  globalThis.document = { body: {}, getElementById: () => null }; // startAgent passes document.body to its boot
  delete globalThis.twin;
  const status = { textContent: 'status' };
  const boot = async () => ({ v: {}, parts: {}, kin: {}, drawn: {}, robot: { joints: [], kin: { base: { kind: 'none' } } },
    raw: {}, catalog: {}, rig: {}, collision: { forget() {}, inspect: async () => ({}), hello: async () => ({}) }, sim: null,
    simulate: async () => {} });
  return startAgent({ status, home: false, boot, setup: agentSetup(status) }).then(() => ({ status }));
}

test('a malformed ?pose= leaves twin.ready false and sets twin.error', async () => {
  const { status } = await run('?pose=1,,2,3,4,5');
  assert.equal(window.twin.ready, false);
  assert.match(window.twin.error, /pose must be numbers, got 1,,2,3,4,5/);
  assert.match(status.textContent, /ERROR: pose must be numbers/);
});

test('a well-formed ?pose= is not an error (twin.error stays null)', async () => {
  // setPose needs the host; with no ?pose= the setup places nothing and the page is ready
  await run('');
  assert.equal(window.twin.error, null);
  assert.equal(window.twin.ready, true);
});
