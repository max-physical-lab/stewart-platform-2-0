// What the line brings reaches the page (start.js). First the readiness routing on the functions the page calls: readinessRouter
// (web/control/earlyready.js), adoptHello and newer (modebar.js), lockModes and the gate (web/control/gate/gate.js): Balance must unlock with
// no reload when the host's push came in the boot window, and a stale session's push must not replay. Then start.js itself, run on the real
// line and the real page.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test, { mock } from 'node:test';
import { importsOf } from './control_window_api.mjs'; // first: it installs the DOM the page's modules read at load
import { FIRST, makeApp, RIG } from './control_window_env.mjs';
import { FakeSocket, sockets } from './control_fakes.mjs';
import { readinessRouter } from '../web/control/earlyready.js';
import { adoptHello, lockModes, newer } from '../web/control/modebar.js';
import { createGate } from '../web/control/gate/gate.js';
import { rowOf } from '../web/control/verbmsg.js';
import { useVerbRows, VERB_ROWS } from './control_rows.mjs'; // the page's rows (a platform page: the mode row is on it)
useVerbRows();

const OFF = 'Enable first';
const helloOff = { readiness: { rev: 1, modes: { balance: { ok: false, missing: [{ code: 'power', why: OFF }] } } } };
const pushedOn = { rev: 2, modes: { balance: { ok: true, missing: [] } } };

// the page's panels as web/control/main.js drives them: its `ready` variable, set by hello (adoptHello) and by a push (newer)
function panels() {
  let ready = null;
  return {
    hello: (m) => { ready = adoptHello(m); },
    readiness: (r) => { ready = newer(ready, r); },
    lockOf: () => {
      let reason = null;
      const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: ready, row: rowOf }));
      lockModes({ lock: (fn) => { reason = fn; } }, gate.why);
      return reason('balance');
    },
  };
}

test('a push that comes in the boot window is applied once the panels exist: Balance unlocks with no reload', () => {
  const r = readinessRouter();
  const ui = panels();
  r.hello();
  r.push(pushedOn); // the power came on before the panels: kept
  ui.hello(helloOff);
  assert.equal(ui.lockOf(), OFF, 'hello alone is locked');
  r.built(ui);
  assert.equal(ui.lockOf(), null, 'the kept push unlocks it');
});

test('with the panels up a push goes straight to them', () => {
  const r = readinessRouter();
  const ui = panels();
  ui.hello(helloOff);
  r.built(ui);
  r.push(pushedOn);
  assert.equal(ui.lockOf(), null);
});

test('the newest of several boot-window pushes is the one applied; an older one never wins', () => {
  const r = readinessRouter();
  const ui = panels();
  r.hello();
  r.push({ rev: 3, modes: { balance: { ok: false, missing: [{ code: 'lease', why: 'lease' }] } } });
  r.push(pushedOn); // rev 2 after rev 3: older
  ui.hello(helloOff);
  r.built(ui);
  assert.equal(ui.lockOf(), 'Someone else has control');
});

test('a new session\'s hello drops the old session\'s kept push (a stale page never replays it)', () => {
  const r = readinessRouter();
  const ui = panels();
  r.hello();
  r.push(pushedOn); // session 1 pushed it, then the line dropped
  r.hello(); // session 2
  ui.hello(helloOff);
  r.built(ui);
  assert.equal(ui.lockOf(), OFF, 'the new hello alone decides');
});

test('after a reconnect a hello with a lower rev replaces the stale document (adoptHello; newer keeps the stale one)', () => {
  const stale = { rev: 9, modes: { balance: { ok: true, missing: [] } } };
  const ui = panels();
  ui.readiness(stale);
  assert.equal(ui.lockOf(), null);
  ui.hello(helloOff); // session 2 starts again at rev 1, power off
  assert.equal(ui.lockOf(), OFF);
  assert.equal(newer(stale, helloOff.readiness).rev, 9, 'the hazard: newer would keep rev 9, so the hello must adopt');
});

// start.js, run with the real page (page.js build) and the real line on a fake socket; only the 3D model, which needs WebGL, is handed in
async function starter(boot) {
  const src = readFileSync(new URL('../web/control/start.js', import.meta.url), 'utf8');
  const names = { ...(await importsOf(src)), boot };
  const text = src.slice(src.indexOf('export async function start(')).replace('export ', '');
  return new Function(...Object.keys(names), `${text}\nreturn start;`)(...Object.values(names));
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
    line().say(push(ready(9, 'lease'))); // the first session's
    redialled();
    line().say(hello(ready(1, 'power')));
    line().say(push(ready(2))); // the second session's, while the model still loads
    loaded(makeApp(RIG));
    await up;
    assert.equal(waits(BALANCE), null, 'the newest push of this session is applied: not its hello\'s word, nor the first session\'s');
    assert.equal(waits(PARK), null);

    line().say(push(ready(9, 'lease')));
    assert.equal(waits(BALANCE), 'Someone else has control', 'a push with the panels up');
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
