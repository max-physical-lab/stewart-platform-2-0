// The notice forms after the split (web/control/notice/: one file per form, role.js the one role writer): the reason line bound to a
// gate skips an absent reason (the words of a control this rig lacks are not a reason to show), and the bound line repaints on each
// gate change. The role writer is the one place a live region's role is set (role.js); the forms reach it through web/control/notice/index.js only.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { WHY } from '../web/control/gate/gate.js';
import { bindReason } from '../web/control/notice/index.js';

test('a bound reason line shows the first reason that holds, and skips a key that is absent on this rig', () => {
  const shown = [];
  const line = { set: (w) => shown.push(w) };
  let listener = null;
  const gate = { why: (k) => (k === 'a' ? WHY.absent : k === 'b' ? WHY.paused : null), on: (fn) => { listener = fn; return () => {}; } };
  bindReason(line, gate, ['a', 'b']);
  assert.deepEqual(shown, [WHY.paused], 'the absent key is no line: the next key\'s reason is shown');
  listener();
  assert.equal(shown.length, 2, 'a gate change repaints the line');
});

test('a line with no reason among its keys shows none (null), and a key the gate does not hold shows none', () => {
  const shown = [];
  const gate = { why: () => null, on: () => () => {} };
  bindReason({ set: (w) => shown.push(w) }, gate, ['x']);
  assert.deepEqual(shown, [null]);
});
