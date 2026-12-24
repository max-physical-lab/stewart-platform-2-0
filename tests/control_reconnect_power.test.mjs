// A line that comes back before its hub says hello (#1943): the page knows nothing of the machine yet, so its gate opens on no power word of the
// session that ended, and a press is not left waiting in a hub that is still building. The page is its own build().
import assert from 'node:assert/strict';
import test from 'node:test';
import { buildPage } from './control_window_api.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { FIRST } from './control_window_env.mjs';

test('after down and up, nothing that needs the machine on is open until the new hello says its power', async () => {
  const on = { ...FIRST, power: 'on', verbs: VERB_ROWS };
  const { win, api } = await buildPage(on);
  api.hello(on);
  api.linkUp();
  assert.equal(win.gate.why('move'), null, 'the machine is on: Go is open');
  api.down('Reconnecting…');
  api.linkUp(); // the socket opens; the new hub's hello comes seconds later
  for (const key of ['move', 'script', 'stream'])
    assert.notEqual(win.gate.why(key), null, `${key} waits for the hello`);
  assert.equal(win.gate.why('power.stop'), null, 'a stop is never locked');
  assert.equal(win.ghost.shown(), false, 'no target is drawn over a machine not known to be on');
  api.hello(on);
  assert.equal(win.gate.why('move'), null, 'the new session says on');
});
