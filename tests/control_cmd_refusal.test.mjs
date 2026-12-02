// A command this page refuses before it is sent (proto/cmd.js run): the refusal has the host's shape ({re, action, widget, message}),
// so refusals.js routes it to the card of the command's verb row, as it routes the host's own refusal (review: NIT b).
import assert from 'node:assert/strict';
import test from 'node:test';
import { cmd } from '../web/control/proto/cmd.js';
import { makeRefusals } from '../web/control/refusals.js';
import { useVerbRows } from './control_rows.mjs';
useVerbRows();

test('a bounded value refused on the page reaches onRefused with the host-shaped refusal, and nothing is sent', () => {
  const sent = [], refused = [];
  // calrun lens.record: seconds is bounded [1, 600] in its row; 0 is refused here, not sent
  const bad = cmd.run((m) => sent.push(m), 'calrun', 'lens.record', { name: 'a', seconds: 0 }, (r) => refused.push(r));
  assert.equal(bad, false);
  assert.equal(sent.length, 0);
  assert.equal(refused.length, 1);
  assert.equal(refused[0].re, 'calrun');
  assert.equal(refused[0].action, 'lens.record');
  assert.equal(refused[0].widget, 'cal-lens-record');
  assert.match(refused[0].message, /seconds/);
  // a value inside the bound is sent
  assert.equal(cmd.run((m) => sent.push(m), 'calrun', 'lens.record', { name: 'a', seconds: 60 }, (r) => refused.push(r)), true);
  assert.equal(sent.length, 1);
});

test('a command with no row on this machine is refused with its type, and its action when it has one', () => {
  const refused = [];
  cmd.run(() => assert.fail('must not send'), 'nosuch', 'act', {}, (r) => refused.push(r));
  assert.deepEqual(Object.keys(refused[0]).sort(), ['action', 'message', 're']);
  assert.equal(refused[0].re, 'nosuch');
  assert.equal(refused[0].action, 'act');
});

test('after makeRefusals, a refused command with no onRefused reaches the page path and shows on the Now panel', () => {
  const alerts = [];
  const nothing = {};
  makeRefusals({ now: { alert: (t) => alerts.push(t) }, pose: nothing, move: nothing, script: nothing, catcher: nothing, power: nothing,
    disturbs: nothing, modeAsked: nothing, bar: nothing, pause: nothing, mode: () => 'stream' });
  assert.equal(cmd.run(() => assert.fail('must not send'), 'nosuch', 'act', {}), false);
  assert.equal(alerts.length, 1, 'the refusal is shown, not dropped');
  assert.match(alerts[0], /not on this machine/);
});

test('with no sink installed, a refused command with no onRefused throws (no silent drop)', () => {
  cmd.setRefusalSink(null);
  assert.throws(() => cmd.run(() => {}, 'nosuch'), RangeError);
});

// a send that answers false (the link is down: nothing queued) is a refusal too: the call's onRefused hears it with the host's shape, the
// command is not left asking (inflight.js), and nothing is reported as sent
test('a send that answers false is refused to onRefused and is not left asking', () => {
  const refused = [];
  const down = () => false;
  assert.equal(cmd.run(down, 'calrun', 'lens.record', { name: 'a', seconds: 60 }, (r) => refused.push(r)), false);
  assert.equal(refused.length, 1);
  assert.equal(refused[0].re, 'calrun');
  assert.equal(refused[0].message, cmd.NOT_CONNECTED);
  // the same command, once the link is up, is sent (it was not left waiting for an answer that never came)
  const sent = [];
  assert.equal(cmd.run((m) => sent.push(m) && true, 'calrun', 'lens.record', { name: 'a', seconds: 60 }, (r) => refused.push(r)), true);
  assert.equal(sent.length, 1);
  assert.equal(refused.length, 1);
});
