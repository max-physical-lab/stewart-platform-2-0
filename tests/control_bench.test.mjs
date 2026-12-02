// The crank-level bench's pure logic (web/control/bench/legs.js): the six-leg table, the bounds each message is checked
// against, and the run's progress line. No DOM.
import assert from 'node:assert/strict';
import test from 'node:test';

import { readFileSync } from 'node:fs';
import { legRows, moveMsg, pauseMsg, runText, startMsg } from '../web/control/bench/legs.js';
import { LEGS } from '../web/control/common.js';
import { setVerbs } from '../web/control/verbmsg.js';

// the host's rows (tests/verb_rows.json: hello.verbs of the crank-level rig, pinned by tests/test_handler_registry.py): every bound comes from them
setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8')));
// hello.moveLimits (tests/hello_rows.json, pinned by tests/test_hello_rows.py): the move's budget and theta range
const LIM = JSON.parse(readFileSync(new URL('./hello_rows.json', import.meta.url), 'utf8')).moveLimits;

test('the six-leg table: theta and command rounded to 0.1, the error, and no reading is null (NaN error)', () => {
  const rows = legRows([10.04, 20, NaN, 30, 40, 50], [10, 19.5, 0, 30, 40.2, 50]);
  assert.equal(rows.length, 6);
  assert.equal(rows[0].theta, 10);
  assert.ok(Math.abs(rows[0].err - 0.04) < 1e-9);
  assert.equal(rows[2].theta, null);
  assert.ok(Number.isNaN(rows[2].err));
  assert.ok(Math.abs(rows[1].err - 0.5) < 1e-9);
});

test('move: legs, a theta in the rig range, a speed share in (0,1] (the row bound)', () => {
  assert.deepEqual(moveMsg([1, 2], 40, 0.5, LIM), { type: 'move', target: 40, legs: [1, 2], speed: 0.5 });
  assert.equal(moveMsg([1], 40, 7 / 15, LIM).speed * 15, 7);
  assert.throws(() => moveMsg([1], 40, 0.5), RangeError); // no limits before the first hello
  assert.equal(moveMsg('all', 40, 0.5, LIM).legs, 'all');
  assert.throws(() => moveMsg([], 40, 0.5, LIM), RangeError);
  assert.throws(() => moveMsg([0], 96, 0.5, LIM), RangeError);
  assert.throws(() => moveMsg([0], 40, 1.5, LIM), RangeError);
  assert.throws(() => moveMsg([0], 40, 0, LIM), RangeError);
});

test('move: the rig range is inclusive: exactly lo and hi are sent, and a theta just outside either end is refused', () => {
  const [lo, hi] = LIM.thetaDeg;
  assert.equal(moveMsg([3], lo, 0.5, LIM).target, lo);
  assert.equal(moveMsg([3], hi, 0.5, LIM).target, hi);
  assert.throws(() => moveMsg([3], lo - 0.1, 0.5, LIM), RangeError);
  assert.throws(() => moveMsg([3], hi + 0.1, 0.5, LIM), RangeError);
});

test('start: arrive and roundtrip carry `to`; traj carries traj and dt; a gate is kept only when positive', () => {
  assert.deepEqual(startMsg({ mode: 'arrive', to: 30, peak: 7 }), { type: 'script', name: 'arrive', peak: 7, to: 30 });
  const t = startMsg({ mode: 'traj', traj: [[0, 0, 0, 0, 0, 0], [1, 1, 1, 1, 1, 1], [2, 2, 2, 2, 2, 2]], dt: 0.01, peak: 60, gate: 3 });
  assert.equal(t.dt, 0.01);
  assert.equal(t.gate, 3);
  assert.equal('gate' in startMsg({ mode: 'arrive', to: 1, peak: 7, gate: 0 }), false);
  assert.throws(() => startMsg({ mode: 'spin', to: 1, peak: 7 }), RangeError);
  assert.throws(() => startMsg({ mode: 'traj', traj: [[0]], dt: 0.01, peak: 7 }), RangeError);
});

test('pause and resume are the run verbs', () => {
  assert.deepEqual(pauseMsg(false), { type: 'script', action: 'pause' });
  assert.deepEqual(pauseMsg(true), { type: 'script', action: 'resume' });
});

test('the run line: phase, progress over duration, and why it ended', () => {
  assert.equal(runText(null), 'no run');
  assert.equal(runText({ phase: 'running', prog: 3.24, dur: 10 }), 'running 3.2/10.0 s');
  assert.equal(runText({ phase: 'aborted', prog: 1, dur: 4, why: 'leg 2 reads 3 commanded 0' }), 'aborted 1.0/4.0 s — leg 2 reads 3 commanded 0');
  assert.deepEqual(LEGS, [0, 1, 2, 3, 4, 5]);
});

// a value that rounds to zero carries no sign on the bench (num: -0.04 is 0.0, not -0.0)
test('the run line prints a negative value that rounds to zero as 0', () => {
  assert.equal(runText({ phase: 'running', prog: -0.04, dur: -0.04 }), 'running 0.0/0.0 s');
});

// legOk is the six legs (0..5): a leg outside them, or one that is not an integer, is refused before the message is built
test('move: a leg that is not 0..5 (6, -1, 1.5) is refused; every one of 0..5 is kept', () => {
  for (const bad of [[6], [-1], [1.5], [0, 6]]) assert.throws(() => moveMsg(bad, 40, 0.5, LIM), RangeError, JSON.stringify(bad));
  for (let i = 0; i <= 5; i++) assert.deepEqual(moveMsg([i], 40, 0.5, LIM).legs, [i]);
});
