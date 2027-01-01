import { WINDOWS } from '../web/control/plan.js';
// A command this page refuses before it is sent (web/control/proto/cmd.js run): the refusal has the host's shape ({re, action, code, message}; widget when its row has one),
// so refusals.js routes it to the card of the command's verb row, as it routes the host's own refusal (review: NIT b).
import assert from 'node:assert/strict';
import test from 'node:test';
import { cmd } from 'hwc/control/proto/cmd.js';
import { makeRefusals } from 'hwc/control/refusals.js';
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
  assert.equal('widget' in refused[0], false, 'the row names no widget');
  assert.equal(refused[0].message, 'Value out of range');
  // a value inside the bound is sent
  assert.equal(cmd.run((m) => sent.push(m), 'calrun', 'lens.record', { name: 'a', seconds: 60 }, (r) => refused.push(r)), true);
  assert.equal(sent.length, 1);
});

test('a command with no row on this machine is refused with its type, and its action when it has one', () => {
  const refused = [];
  cmd.run(() => assert.fail('must not send'), 'nosuch', 'act', {}, (r) => refused.push(r));
  assert.deepEqual(Object.keys(refused[0]).sort(), ['action', 'code', 'message', 're']);
  assert.equal(refused[0].re, 'nosuch');
  assert.equal(refused[0].action, 'act');
});

test('after makeRefusals, a refused command with no onRefused reaches the page fallback and is shown', () => {
  const alerts = [];
  makeRefusals({ registry: WINDOWS, windows: new Map(), fallback: (t) => alerts.push(t), mode: () => 'stream' });
  assert.equal(cmd.run(() => assert.fail('must not send'), 'nosuch', 'act', {}), false);
  assert.equal(alerts.length, 1, 'the refusal is shown, not dropped');
  assert.equal(alerts[0], 'Not available');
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

// B3: a refusal of a closed (or waiting) owner lands on Now as well: the owner still records it for when it reopens
test('a refusal of a window that is not shown (closed) reaches Now too; the owner records it; a shown owner alone takes it', () => {
  const got = [];
  const rec = (name) => (...a) => got.push([name, ...a]);
  const windows = new Map(Object.entries({ target: { refused: rec('target') } }));
  const shown = new Set();
  const r = makeRefusals({ windows, registry: WINDOWS, fallback: rec('now'), mode: () => 'move', shown: (id) => shown.has(id) });
  r.refused({ re: 'move', message: 'the host refused the Go: out of reach' });
  assert.deepEqual(got, [['target', 'the host refused the Go: out of reach', undefined, 'move'], ['now', 'the host refused the Go: out of reach']], 'closed: the owner records it, Now shows it');
  got.length = 0;
  shown.add('target');
  r.refused({ re: 'move', message: 'the host refused the Go: busy' });
  assert.deepEqual(got, [['target', 'the host refused the Go: busy', undefined, 'move']], 'shown: the owner alone');
});
