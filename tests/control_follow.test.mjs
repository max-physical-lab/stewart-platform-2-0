// Stream's follow knob (web/control/follow.js) on happy-dom: built from the stream row's bounds and default when the hello brings them,
// its omega on every stream message the page builds, and a change tells the host again.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { VERB_ROWS, useVerbRows } from './control_rows.mjs';
import { cmd } from '../web/control/proto/cmd.js';
import { setVerbs } from '../web/control/verbmsg.js';

install();
const { followPanel } = await import('../web/control/follow.js');
const omegaRow = VERB_ROWS.find((v) => v.type === 'stream' && v.action == null);

test('before the hello there is no knob and no omega: the row default fills the message', () => {
  setVerbs([]);
  const f = followPanel({ changed: () => {} });
  f.hello(); // no rows yet: nothing built
  assert.equal(f.tail[0].children.length, 0);
  assert.deepEqual(f.arg(), {});
  useVerbRows();
  const m = cmd.build('stream', null, { target: [0, 0, 0, 0, 0, 0], ...f.arg() });
  assert.equal(m.omega, omegaRow.defaults.omega);
});

test('the hello builds the knob on the row\'s range at its default, and its value rides on the stream message', () => {
  useVerbRows();
  const f = followPanel({ changed: () => {} });
  f.hello();
  const range = f.tail[0].querySelector('input[type=range]');
  assert.ok(range, 'a range on the last row');
  assert.deepEqual(f.arg(), { omega: omegaRow.defaults.omega });
  assert.deepEqual(omegaRow.bounds.omega, [1, 400]); // host/rules/streamband.py: OMEGA_MIN, H_MAX·HOST_HZ
  const m = cmd.build('stream', null, { target: [0, 0, 0, 0, 0, 0], ...f.arg() });
  assert.equal(m.omega, 400); // host/rules/streamband.py OMEGA
});

test('Stream shows it, other modes hide it; letting it go at a new value calls changed', () => {
  useVerbRows();
  let told = 0;
  const f = followPanel({ changed: () => { told += 1; } });
  f.hello();
  const box = f.tail[0];
  assert.equal(box.hidden, true);
  f.show(true);
  assert.equal(box.hidden, false);
  f.show(false);
  assert.equal(box.hidden, true);
  const range = box.querySelector('input[type=range]');
  range.value = range.min; // the end of the log track away from the default
  range.dispatchEvent(new Event('input'));
  range.dispatchEvent(new Event('change'));
  assert.equal(told, 1);
  assert.equal(f.arg().omega, 1);
});
