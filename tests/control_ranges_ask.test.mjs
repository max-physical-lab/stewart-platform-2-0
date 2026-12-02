// The walls' ask (sync.js askRanges, web/control/main.js onAsk): sent only in a slider mode on a live link where the host has the ranges verb; a
// paused session is not sent to: the ask is marked and goes on Resume (paused().take), once.
import assert from 'node:assert/strict';
import test from 'node:test';
import { VERB_ROWS } from './control_rows.mjs';
import { askRanges, paused } from '../web/control/sync.js';
import { setVerbs } from '../web/control/verbmsg.js';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)

const POSE = [1, 2, 3, 0, 0, 0], BOX = [[0, 1], [0, 1], [0, 1], [0, 0], [0, 0], [0, 0]];
const ok = { slider: true, up: true, hasRanges: true, isPaused: false, pose: POSE, box: BOX, onRefused: () => {} };

test('an unpaused ask in a slider mode on a live link sends the ranges of the pose and box', () => {
  setVerbs(VERB_ROWS);
  const sent = [], wanted = paused();
  assert.equal(askRanges({ ...ok, wanted, send: (m) => sent.push(m) }), true);
  assert.deepEqual(sent.map(noAsk), [{ type: 'ranges', pose: POSE, box: BOX }]);
  assert.equal(wanted.take(), false, 'nothing is held for Resume');
});

test('a paused ask is not sent: it is marked, and Resume takes it once', () => {
  setVerbs(VERB_ROWS);
  const sent = [], wanted = paused();
  assert.equal(askRanges({ ...ok, isPaused: true, wanted, send: (m) => sent.push(m) }), false);
  assert.deepEqual(sent.map(noAsk), []);
  assert.equal(wanted.take(), true);
  assert.equal(wanted.take(), false, 'taken once');
});

test('nothing is asked outside a slider mode, on a dead link, or without the ranges verb', () => {
  setVerbs(VERB_ROWS);
  for (const off of [{ slider: false }, { up: false }, { hasRanges: false }]) {
    const sent = [], wanted = paused();
    assert.equal(askRanges({ ...ok, ...off, wanted, send: (m) => sent.push(m) }), false, JSON.stringify(off));
    assert.deepEqual(sent.map(noAsk), [], JSON.stringify(off));
    assert.equal(wanted.take(), false, `${JSON.stringify(off)}: not marked either`);
  }
});

test('a ranges ask refused by the host reaches the refusal handler', () => {
  setVerbs(VERB_ROWS.filter((r) => r.type !== 'ranges'));
  const got = [];
  assert.equal(askRanges({ ...ok, wanted: paused(), send: () => assert.fail('must not send'), onRefused: (r) => got.push(r) }), false);
  assert.equal(got[0].re, 'ranges');
  setVerbs(VERB_ROWS);
});
