// The contract of a page command's refusal (web/control/proto/cmd.js, verbmsg.js), pinned: a local refusal always reaches a sink and nothing is sent;
// its shape is the host's ({re, action when the command has one, widget when its row has one, message}); the bounds check is inclusive
// at both ends, for a single value and for each element of a list; and a null field of an open row is refused, not sent.
import assert from 'node:assert/strict';
import test from 'node:test';
import { VERB_ROWS } from './control_rows.mjs';
import { cmd } from '../web/control/proto/cmd.js';
import { rowOf, setVerbs } from '../web/control/verbmsg.js';

const without = (type, action = null) => VERB_ROWS.filter((r) => !(r.type === type && (r.action ?? null) === action));
const refused = (type, action, values) => {
  const got = [];
  const sent = [];
  const ok = cmd.run((m) => sent.push(m), type, action, values, (r) => got.push(r));
  return { ok, got, sent };
};

test('a local refusal reaches the call\'s sink exactly once and nothing is sent; with no sink it throws', () => {
  setVerbs(VERB_ROWS);
  const r = refused('calrun', 'current', { ma: 50 });
  assert.equal(r.ok, false);
  assert.equal(r.got.length, 1);
  assert.equal(r.sent.length, 0);
  cmd.setRefusalSink(null);
  assert.throws(() => cmd.run(() => assert.fail('must not send'), 'calrun', 'current', { ma: 50 }), RangeError);
});

test('a bounded refusal has the host\'s shape: re, action and widget of its row, and the message the bounds phrase', () => {
  setVerbs(VERB_ROWS);
  assert.deepEqual(refused('calrun', 'current', { ma: 50 }).got[0],
    { re: 'calrun', action: 'current', widget: 'cal-current', message: 'calrun.current: ma 100..3000, not 50' });
});

test('a row without an action has no action key, and keeps its widget', () => {
  setVerbs(VERB_ROWS);
  const got = refused('move', null, { target: 10, speed: 2 }).got[0];
  assert.deepEqual(got, { re: 'move', widget: 'move.go', message: 'move: speed 0..1, not 2' });
  assert.equal('action' in got, false);
});

test('a row this machine lacks has its action when it has one, and no widget (the row names it)', () => {
  setVerbs(without('sim', 'undisturb'));
  assert.deepEqual(refused('sim', 'undisturb', {}).got[0], { re: 'sim', action: 'undisturb', message: 'not on this machine' });
  setVerbs(VERB_ROWS);
});

test('a bound is inclusive at both ends, for a single value and for each element of a list', () => {
  setVerbs(VERB_ROWS);
  const ok = (ma) => refused('calrun', 'current', { ma }).ok;
  assert.equal(ok(100), true);
  assert.equal(ok(3000), true);
  assert.equal(ok(99), false, 'lo - 1');
  assert.equal(ok(3001), false, 'hi + 1');
  assert.equal(ok([800, 800, 800, 800, 800, 3000]), true);
  assert.equal(ok([800, 800, 800, 800, 800, 3001]), false, 'hi + 1 in a list');
  assert.equal(ok([800, 800, 800, 800, 800, 99]), false, 'lo - 1 in a list');
  const r = refused('calrun', 'current', { ma: [800, 3001] });
  assert.equal(r.sent.length, 0);
  assert.match(r.got[0].message, /not 3001/);
});

test('a null field of an open row (a sim world\'s) is refused, not sent; an absent field is left out', () => {
  setVerbs(VERB_ROWS);
  assert.equal(rowOf('sim', 'disturb')?.open, true);
  const nul = refused('sim', 'disturb', { kind: 'weight', mass: null });
  assert.equal(nul.ok, false);
  assert.equal(nul.sent.length, 0);
  assert.match(nul.got[0].message, /mass is null/);
  const absent = refused('sim', 'disturb', { kind: 'weight' });
  assert.equal(absent.ok, true);
  assert.equal('mass' in absent.sent[0], false);
});
