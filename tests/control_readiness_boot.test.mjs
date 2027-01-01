// What the line brings reaches the page (start.js), run on the real line and the real page: the readiness pushes of the boot window,
// a refusal, a lost line and its return. The routing functions alone: hw-console tests/control_readiness_boot.test.mjs.
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';
import './control_window_api.mjs'; // first: it installs the DOM the page's modules read at load
import { FIRST, makeApp, RIG } from './control_window_env.mjs';
import { FakeSocket, sockets } from './control_fakes.mjs';
import { useVerbRows, VERB_ROWS } from './control_rows.mjs'; // the page's rows (a platform page: the mode row is on it)
useVerbRows();

// start.js, run with the real page (page.js build) and the real line on a fake socket; only the 3D model, which needs WebGL, is handed in
async function starter(boot) {
  const { start } = await import('hwc/control/start.js');
  return (build) => start(build, { boot });
}
const ready = (rev, missing = null) => ({ rev, modes: { idle: { ok: true, missing: [] }, balance: { ok: !missing, missing: missing ? [{ code: missing }] : [] } } });
const hello = (readiness) => ({ ...FIRST, type: 'hello', you: 1, power: 'on', verbs: VERB_ROWS, readiness,
  modes: ['idle', 'balance'].map((name) => ({ name, label: name, summary: name, group: 'Auto' })) });
const push = (readiness) => ({ type: 'readiness', ...readiness });
// why the control waits (its title), or null while it takes a press
const waits = (sel) => {
  const b = document.body.querySelector(sel);
  assert.ok(b, `${sel} is on the page`);
  return b.getAttribute('aria-disabled') === 'true' ? b.title : null;
};
const PARK = '[data-verb="park"]', STOP = '[data-verb="power.stop"]', BALANCE = '[data-mode="balance"]';
const alerts = () => document.body.querySelectorAll('.machine [role="alert"]').map((n) => n.textContent);

test('start.js: the pushes of the boot window, a refusal, a lost line and its return all reach the page', async () => {
  const { build } = await import('../web/control/page.js');
  let loaded = (_app) => {};
  const start = await starter(() => new Promise((r) => { loaded = r; }));
  globalThis.WebSocket = FakeSocket;
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  try {
    const up = start(build);
    await new Promise(setImmediate); // (the kept hub is settled, then the line dials)
    const line = () => sockets.at(-1);
    const redialled = () => { line().onclose(); mock.timers.tick(1000); line().open(); };
    line().open();
    line().say(hello(ready(1, 'power')));
    line().say(push(ready(9, 'busy'))); // the first session's
    redialled();
    line().say(hello(ready(1, 'power')));
    line().say(push(ready(2))); // the second session's, while the model still loads
    loaded(makeApp(RIG));
    await up;
    assert.equal(waits(BALANCE), null, 'the newest push of this session is applied: not its hello\'s word, nor the first session\'s');
    assert.equal(waits(PARK), null);

    line().say(push(ready(9, 'busy')));
    assert.equal(waits(BALANCE), 'Still moving', 'a push with the panels up');
    line().say({ type: 'refused', re: 'park', action: null, message: 'the host\'s own words' });
    assert.ok(alerts().includes('Couldn\'t park'), `the refused press is said: ${JSON.stringify(alerts())}`);

    line().onclose();
    assert.ok(alerts().includes('Reconnecting…'), `the lost line is said: ${JSON.stringify(alerts())}`);
    assert.equal(waits(PARK), 'Not connected');
    assert.equal(waits(STOP), null, 'a stop is never locked');

    mock.timers.tick(1000);
    line().open();
    line().say(hello(ready(1)));
    assert.equal(waits(PARK), null, 'the line is back: the controls are, too');
    assert.equal(waits(BALANCE), null, 'the new session\'s word, though its revision is lower');
  } finally {
    mock.timers.reset();
  }
});
