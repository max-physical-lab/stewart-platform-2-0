// The readiness pushed while the page boots (web/control/start.js: the panels do not exist yet) is kept and handed to the panels once they
// are built, so Balance does not stay locked 'Enable it first' after the power came on. Uses the real modebar and status modules, as the
// page does (lockModes, newer, gateFrom, whyNot). Also: a new session's hello drops the old session's pushes, and after a reconnect a
// hello with a lower revision replaces the stale document (web/control/main.js: the hello assigns the document; `newer` is for pushes).
import assert from 'node:assert/strict';
import test from 'node:test';
import { earlyReadiness } from '../web/control/earlyready.js';
import { lockModes, newer } from '../web/control/modebar.js';
import { createGate } from '../web/control/gate/gate.js';
import { rowOf } from '../web/control/verbmsg.js';

const OFF = 'the machine is off: Enable it first';
const helloOff = { rev: 1, modes: { balance: { ok: false, missing: [{ code: 'power', why: OFF }] } } };
const pushedOn = { rev: 2, modes: { balance: { ok: true, missing: [] } } };
// what the bar shows for `balance` with this readiness: the page's gate (the link is up, power per the readiness), as main.js builds it
const gateOf = (readiness) => createGate(() => ({ up: true, paused: false, off: false, lead: null, readiness, row: rowOf }));
function paint(ready) {
  let reason = null;
  lockModes({ lock: (fn) => { reason = fn; } }, gateOf(ready).why);
  return reason('balance');
}

// the page's panels as main.js builds them: `ready` is main's variable; readiness() is main's `readiness` handler
function panels() {
  let ready = null;
  return {
    hello: (doc) => { ready = doc; }, // hello.readiness is the document
    readiness: (r) => { ready = newer(ready, r); },
    lock: () => paint(ready),
  };
}

test('a push that arrives before the panels exist is applied once they are built: Balance unlocks with no reload', () => {
  const early = earlyReadiness();
  early.hello(helloOff); // the boot window: hello, then the power comes on and the host pushes
  early.push(pushedOn);
  const ui = panels();
  ui.hello(helloOff);
  assert.equal(ui.lock(), OFF, 'the hello document alone is locked');
  early.flush(ui);
  assert.equal(ui.lock(), null, 'the buffered push unlocks it');
});

test('without the buffer the boot-window push is lost: Balance stays locked (the bug)', () => {
  const ui = panels();
  ui.hello(helloOff);
  // the push arrived while ui was null and nothing kept it
  assert.equal(ui.lock(), OFF);
});

test('the newest of several boot-window pushes is the one applied', () => {
  const early = earlyReadiness();
  early.hello(helloOff);
  early.push({ rev: 3, modes: { balance: { ok: false, missing: [{ code: 'lease', why: 'lease' }] } } });
  early.push(pushedOn); // rev 2 after rev 3 would be older: never wins
  const ui = panels();
  ui.hello(helloOff);
  early.flush(ui);
  assert.equal(ui.lock(), 'lease');
});

test('a new session\'s hello drops the old session\'s buffered push (a stale page never replays it)', () => {
  const early = earlyReadiness();
  early.hello(helloOff);
  early.push(pushedOn); // session 1 pushed it, then the line dropped
  early.hello({ rev: 1 }); // session 2's hello: the old push is not replayed
  const ui = panels();
  ui.hello(helloOff);
  early.flush(ui);
  assert.equal(ui.lock(), OFF, 'flush replays nothing: the new hello alone decides');
});

test('after a reconnect a hello with a lower rev replaces the stale document (the hello assigns; newer is for pushes)', () => {
  // the page held session 1's document at rev 9 (power on); session 2 is a new host with its revisions from 1 and power off
  const stale = { rev: 9, modes: { balance: { ok: true, missing: [] } } };
  const hello2 = { rev: 1, modes: { balance: { ok: false, missing: [{ code: 'power', why: OFF }] } } };
  let ready = stale; // the page's held document
  ready = hello2; // main.js's hello handler: `ready = m.readiness`, not newer(ready, hello)
  assert.equal(paint(ready), OFF);
  // the documented hazard: newer() would keep the stale rev-9 document, so the hello must assign
  assert.equal(newer(stale, hello2).rev, 9);
});
