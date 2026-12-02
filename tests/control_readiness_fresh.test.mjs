// The page's Balance lock follows the host's readiness as it changes (web/control/modebar.js lockModes, web/control/gate/gate.js): a document
// hello carried with the power off is replaced by the pushed one once the power is on; an older document never wins.
// The host pushes a changed document (tests/test_readiness_push.py); this pins the page's side of that: the newer one is taken, at once.
import assert from 'node:assert/strict';
import test from 'node:test';
import { lockModes, newer } from '../web/control/modebar.js';
import { createGate } from '../web/control/gate/gate.js';
import { rowOf } from '../web/control/verbmsg.js';
import { useVerbRows } from './control_rows.mjs';

useVerbRows(); // the host's hello.verbs (the mode row): a row absent on this rig is hidden, not locked (gate.js, cb214cc3)

const OFF = 'the machine is off: Enable it first';
const helloReady = { rev: 1, modes: { balance: { ok: false, missing: [{ code: 'power', why: OFF }] } } };
const pushedOn = { rev: 2, modes: { balance: { ok: true, missing: [] } } };

// the pill's lock reason for `balance` after a page state (the page's gate: the facts, and the readiness read fresh); the bar keeps the last reason function lockModes gave it
function paint(ready, facts) {
  let reason = null;
  lockModes({ lock: (fn) => { reason = fn; } }, createGate(() => ({ ...facts, readiness: ready, row: rowOf })).why);
  return reason('balance');
}
const link = (off) => ({ up: true, paused: false, off, state: off ? 'off' : 'on', lead: null });

test('hello with the power off locks Balance with the host\'s words (the page\'s own gate is open)', () => {
  assert.equal(paint(helloReady, link(false)), OFF);
});

test('a pushed readiness after the power comes on unlocks Balance, with no reload', () => {
  let ready = newer(null, helloReady);
  ready = newer(ready, pushedOn); // the host's push: the document changed
  assert.equal(paint(ready, link(false)), null);
});

test('an older document never replaces a newer one; an equal revision (a repeat) is taken', () => {
  const ready = newer(newer(null, helloReady), pushedOn);
  assert.equal(newer(ready, helloReady).rev, 2);
  assert.equal(newer(ready, { ...pushedOn, modes: { balance: { ok: false, missing: [{ code: 'lease', why: 'x' }] } } }).modes.balance.ok, false);
});
