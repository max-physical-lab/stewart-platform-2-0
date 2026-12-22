// The contract of a page command's refusal (web/control/proto/cmd.js, verbmsg.js, plain.js), pinned: a local refusal always reaches a sink and
// nothing is sent; its shape is ({re, action when the command has one, widget when its row has one, code, message}) with the message in the
// page's plain words; the host-facing text of the refusal (the bounds phrase) goes to the console only; the bounds check is inclusive at both
// ends, for a single value and for each element of a list; and a null field of an open row is refused, not sent.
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
// the lines the page wrote to the console (plain.js log): the refusal's host text, for whoever debugs the page
const logged = (fn) => {
  const was = console.warn, lines = [];
  console.warn = (...a) => lines.push(a.join(' '));
  try { return { value: fn(), lines }; } finally { console.warn = was; }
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

test('a bounded refusal has the page\'s shape: re and action, code bad_value, the message in plain words; the bounds phrase goes to the console', () => {
  setVerbs(VERB_ROWS);
  const { value, lines } = logged(() => refused('calrun', 'current', { ma: 50 }));
  assert.deepEqual(value.got[0],
    { re: 'calrun', action: 'current', code: 'bad_value', message: 'Value out of range' });
  assert.ok(lines.includes('refused calrun current: calrun.current: ma 100..3000, not 50'));
});

test('a row without an action has no action key, and keeps its widget', () => {
  setVerbs(VERB_ROWS);
  const { value } = logged(() => refused('move', null, { target: 10, speed: 2 }));
  const got = value.got[0];
  assert.deepEqual(got, { re: 'move', widget: 'move.go', code: 'bad_value', message: 'Value out of range' });
  assert.equal('action' in got, false);
});

test('a row this machine lacks has its action when it has one, and no widget (the row names it)', () => {
  setVerbs(without('sim', 'undisturb'));
  const { value } = logged(() => refused('sim', 'undisturb', {}));
  assert.deepEqual(value.got[0], { re: 'sim', action: 'undisturb', code: 'not_on_kind', message: 'Not available' });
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
  const { value, lines } = logged(() => refused('calrun', 'current', { ma: [800, 3001] }));
  assert.equal(value.sent.length, 0);
  assert.ok(lines.some((l) => /not 3001/.test(l)), 'the bounds phrase, with the value, is on the console');
});

test('a null field of an open row (a sim world\'s) is refused, not sent; an absent field is left out', () => {
  setVerbs(VERB_ROWS);
  assert.equal(rowOf('sim', 'disturb')?.open, true);
  const { value: nul, lines } = logged(() => refused('sim', 'disturb', { kind: 'weight', mass: null }));
  assert.equal(nul.ok, false);
  assert.equal(nul.sent.length, 0);
  assert.ok(lines.some((l) => /mass is null/.test(l)), 'the reason of the refusal is on the console');
  const absent = refused('sim', 'disturb', { kind: 'weight' });
  assert.equal(absent.ok, true);
  assert.equal('mass' in absent.sent[0], false);
});
