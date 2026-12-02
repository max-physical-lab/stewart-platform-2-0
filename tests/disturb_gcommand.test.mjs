// web/control/disturb/gcommand.js (the hands’ command mapping, pure): what a release does by its press, which words a drag shows, the
// click’s direction by target, and which kinds stream. gesture.js’s happy path is pinned by tests/disturb_gesture_flow.test.mjs.
import assert from 'node:assert/strict';
import test from 'node:test';
import { LABEL, clickDirOf, dirWordOf, headOf, liveSay, releaseOf, streamsIn } from '../web/control/disturb/gcommand.js';

test('a release by its press: a looped wiggle commits; a click taps; a push ends, unless it is a Sine, a Wind, or a hold', () => {
  const rel = (kind, shift = false, pushing = true, looped = false) => releaseOf({ kind, shift, pushing, looped });
  assert.equal(rel('hit', false, false), 'tap', 'a click is an impulse, whatever its kind');
  assert.equal(rel('wind', false, false), 'tap', 'a click in Wind is still a tap');
  assert.equal(rel('hit', false, true, true), 'loop', 'a looped wiggle commits first, whatever the kind');
  assert.equal(rel('sine', false, true, false), 'sine');
  assert.equal(rel('wind', false, true, false), 'gust');
  assert.equal(rel('hold', false, true, false), 'hold', 'Hold holds on release');
  assert.equal(rel('hit', true, true, false), 'hold', 'Shift holds in any kind');
  assert.equal(rel('wind', true, true, false), 'gust', 'Shift does not hold a gust');
  assert.equal(rel('sine', true, true, false), 'sine', 'Shift does not hold a wiggle');
  assert.equal(rel('hit', false, true, false), 'end', 'a push ends its stream');
});

test('the words: the kind’s label; a torque is TWIST; the level line’s head and direction word', () => {
  assert.deepEqual(LABEL, { hit: 'PUSH', hold: 'HOLD', sine: 'SINE', wind: 'WIND' });
  assert.equal(headOf('hit', false), 'PUSH');
  assert.equal(headOf('sine', false), 'SINE');
  assert.equal(headOf('hold', true), 'TWIST', 'a torque reads TWIST whatever the kind');
  assert.equal(dirWordOf(true, [0, 0, -1]), '−yaw');
  assert.equal(dirWordOf(true, [0, 0, 1]), '+yaw');
  assert.equal(dirWordOf(false, [1, 0, 0]), '+x', 'a force: the axis word');
});

test('clickDirOf: the plate’s normal, the rim’s twist sign, the ball’s and the table’s dock arrow', () => {
  const normal = [0, 0, -1], dir = [1, 0, 0];
  assert.deepEqual(clickDirOf('plate', { normal, twist: 1, dir }), normal);
  assert.deepEqual(clickDirOf('rim', { normal: null, twist: -1, dir }), [0, 0, -1]);
  assert.deepEqual(clickDirOf('ball', { normal: null, twist: 1, dir }), dir);
  assert.deepEqual(clickDirOf('table', { normal: null, twist: 1, dir: [0, 1, 0] }), [0, 1, 0]);
});

test('streamsIn: a drag streams its level in every kind but Wind (a gust is one message on release)', () => {
  for (const k of ['hit', 'hold', 'sine']) assert.equal(streamsIn(k), true, k);
  assert.equal(streamsIn('wind'), false);
});

test('liveSay: head, level in the unit to 2 significant figures, the share of the cap, the direction word, the cap; non-finite is the dash', () => {
  assert.equal(liveSay('PUSH', 'N', 1.234, 0.4, 'x', 2.5), 'PUSH 1.2 N · 40 % · x · cap 2.5 N');
  assert.equal(liveSay('TWIST', 'N·m', 0.5, 1, '+yaw', 1), 'TWIST 0.5 N·m · 100 % · +yaw · cap 1 N·m');
  assert.equal(liveSay('PUSH', 'N', NaN, 0, 'x', 1), 'PUSH – N · 0 % · x · cap 1 N');
});
