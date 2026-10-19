// The hand gestures' arithmetic (web/control/disturb/gmodel.js): push force by drag length, hit impulse by hold time,
// the commands they send (host/primitive.py's fields) and the words for them.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { CHARGE_S, PULL_MM, charge, copyText, endMsg, hitMsg, impulseOf, pushMsg, pushOf, ring, sayHit, sayPush, streamMsg }
  from '../web/control/disturb/gmodel.js';

test('a push: along the horizontal drag, linear in its length up to the full pull, then capped', () => {
  const p = pushOf([0, 0, 40], [PULL_MM / 2, 0, 90], 60); // the height of the pointer's ray is not a push
  assert.deepEqual(p.dir, [1, 0, 0]);
  assert.equal(p.force, 30);
  assert.equal(pushOf([0, 0, 0], [0, -10 * PULL_MM, 0], 60).force, 60);
  assert.equal(pushOf([0, 0, 0], [3, 0, 0], 60), null); // too short to have a direction
  const d = pushOf([10, 10, 0], [10 + 30, 10 + 40, 0], 60);
  assert.ok(Math.abs(Math.hypot(...d.dir) - 1) < 1e-12 && d.length === 50);
});

test('a hit: the impulse grows with the hold, quadratically, to the cap at CHARGE_S, never zero', () => {
  assert.equal(charge(0), 0);
  assert.equal(charge(CHARGE_S * 1000), 1);
  assert.equal(charge(10 * CHARGE_S * 1000), 1);
  assert.equal(impulseOf(0, 2.5), 0.025);
  assert.equal(impulseOf(CHARGE_S * 500, 2.5), 0.625); // half the hold: a quarter of the cap
  assert.equal(impulseOf(5000, 2.5), 2.5);
  assert.deepEqual([ring(0).full, ring(CHARGE_S * 1000).full], [false, true]);
  assert.ok(Math.abs(ring(CHARGE_S * 500).sweep - Math.PI) < 1e-12);
});

test('the commands are the host primitive, rounded for the wire', () => {
  assert.deepEqual(hitMsg([30.04, -11.96], [0, 0, -1], 0.04), { type: 'sim', action: 'disturb', target: 'plate',
    kind: 'force', profile: 'impulse', size: 0.04, point: [30, -12], dir: [0, 0, -1] });
  assert.deepEqual(pushMsg([1, 2]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream',
    point: [1, 2], dir: [1, 0, 0] });
  assert.deepEqual(streamMsg([1.23456, 0, 0]), { type: 'sim', action: 'stream', vec: [1.2346, 0, 0] });
  assert.deepEqual(endMsg(), { type: 'sim', action: 'stream', end: true });
});

test('the words: the same ones the host says (host/primitive.py phrase)', () => {
  assert.equal(sayPush(3.2), '≈ Push 3.2 N');
  assert.equal(sayHit(0.04), '≈ Tap 0.04 N·s');
  assert.equal(JSON.parse(copyText({ kind: 'tap', size: 0.04 })).action, 'disturb');
});

// ---- the other things a hand can grab, holds and loops (gtarget.js, gloop.js, gweight.js)
import { analyse } from '../web/control/disturb/gloop.js';
import { TARGETS, holdMsg, levelOf, loopMsg, sayLevel, sayLoop, sayTap, startMsg, tapMsg, twistOf, weightMsg }
  from '../web/control/disturb/gtarget.js';
import { wheeled } from '../web/control/disturb/gweight.js';

test('every target is a host primitive: its stream, tap, hold and loop', () => {
  assert.deepEqual(startMsg(TARGETS.plate, [1, 2]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'force',
    profile: 'stream', point: [1, 2], dir: [1, 0, 0] });
  assert.deepEqual(startMsg(TARGETS.rim, [90, 0]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'torque', profile: 'stream', dir: 'yaw' });
  assert.deepEqual(startMsg(TARGETS.ball, [0, 0]), { type: 'sim', action: 'disturb', target: 'ball', kind: 'force', profile: 'stream', dir: [1, 0, 0] });
  assert.deepEqual(startMsg(TARGETS.table, [0, 0]), { type: 'sim', action: 'disturb', target: 'base', kind: 'accel', profile: 'stream', dir: [1, 0, 0] });
  assert.deepEqual(tapMsg(TARGETS.rim, [90, 0], 0.2, [0, 0, -1]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'torque',
    profile: 'impulse', size: 0.2, dir: [0, 0, 1] });
  assert.deepEqual(tapMsg(TARGETS.table, [0, 0], 0.1, [0.6, 0.8, 0]).dir, [0.6, 0.8, 0]);
  assert.deepEqual(holdMsg(TARGETS.plate, [10, 5], [0, -6, 0]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'force',
    profile: 'hold', size: 6, point: [10, 5], dir: [0, -1, 0] });
  assert.deepEqual(holdMsg(TARGETS.rim, [0, 0], [0, 0, -2]).dir, [0, 0, -1]);
  assert.deepEqual(loopMsg(TARGETS.plate, [3, 4], { f: 1.834, amp: 2.07, axis: [1, 0, 0] }), { type: 'sim', action: 'disturb',
    target: 'plate', kind: 'force', profile: 'periodic', size: 2.07, point: [3, 4], f: 1.83, T: 20, dir: [1, 0, 0] });
  const ch = loopMsg(TARGETS.table, [0, 0], { f: 1, f1: 4, amp: 3, axis: [0, 1, 0] });
  assert.deepEqual([ch.f0, ch.f1, ch.f], [1, 4, undefined]);
  assert.equal(loopMsg(TARGETS.rim, [0, 0], { f: 2, amp: 1, axis: [0, 0, 1] }).dir, 'yaw');
  assert.deepEqual(weightMsg([10.04, 3], 0.2), { type: 'sim', action: 'disturb', target: 'plate', kind: 'mass', size: 0.2, point: [10, 3] });
});

test('levels: a slide follows the horizontal drag to the cap, a twist the angle swept about the center', () => {
  assert.equal(levelOf(TARGETS.table, [0, 0, 0], [75, 0, 9], 8).level, 4);
  assert.equal(levelOf(TARGETS.ball, [0, 0, 0], [0, 3, 0], 0.5), null);
  assert.deepEqual(twistOf(-Math.PI / 4, 3).vec, [0, 0, -1.5]);
  assert.equal(twistOf(5, 3).level, 3);
  assert.equal(twistOf(0.01, 3), null);
});

test('the words match the host: Push, Slide, Nudge, Turn; Tap, Jolt, Kick, Twist; Sine, Shake, Chirp', () => {
  assert.equal(sayLevel(TARGETS.table, 4), '≈ Slide 4 m/s²');
  assert.equal(sayTap(TARGETS.table, 0.25), '≈ Jolt 0.25 m/s');
  assert.equal(sayLoop(TARGETS.plate, 'plate', { f: 1.83, amp: 2.07 }), '≈ Sine 2.07 N 1.8 Hz');
  assert.equal(sayLoop(TARGETS.table, 'table', { f: 1, f1: 4, amp: 3 }), '≈ Shake chirp 3 m/s² 1–4 Hz');
});

// a hand wiggling at f along an axis at 30 Hz, for n samples
const wiggle = (f, ax = [0.6, 0.8, 0], n = 100, amp = 30) => Array.from({ length: n }, (_, i) => {
  const t = i * 33, s = amp * Math.sin(2 * Math.PI * f * t / 1000);
  return { t, v: [ax[0] * s, ax[1] * s, 0] };
});

test('a wiggle: its frequency, its amplitude and the axis it moves along; a rest or a drift is none', () => {
  const a = analyse(wiggle(2), 60);
  assert.ok(Math.abs(a.f - 2) < 0.1 && Math.abs(a.amp - 30) < 0.5);
  assert.ok(Math.abs(Math.abs(a.axis[0]) - 0.6) < 1e-6 && Math.abs(Math.abs(a.axis[1]) - 0.8) < 1e-6);
  assert.ok(Math.abs(analyse(wiggle(0.8), 60).f - 0.8) < 0.08);
  assert.equal(analyse(wiggle(2).map((s) => ({ t: s.t, v: [1, 1, 0] })), 60), null); // a hand at rest
  assert.equal(analyse(wiggle(2, [1, 0, 0], 100, 2), 60), null); // a tremor, under a sixth of the cap
  assert.equal(analyse(wiggle(2).slice(0, 5), 60), null); // too short
  const ramp = Array.from({ length: 100 }, (_, i) => ({ t: i * 33, v: [i * 0.5, 0, 0] }));
  assert.equal(analyse(ramp, 60), null); // one way only
  const torque = wiggle(1.5).map((s) => ({ t: s.t, v: [0, 0, s.v[0]] }));
  assert.deepEqual(analyse(torque, 3 * 10)?.axis, [0, 0, 1]); // a twist back and forth
});

test('a sweep: the second reading is faster than the first', () => {
  const chirp = Array.from({ length: 150 }, (_, i) => { const t = i * 33, s = 30 * Math.sin(2 * Math.PI * (1 + 0.6 * t / 1000) * t / 1000); return { t, v: [s, 0, 0] }; });
  const early = analyse(chirp.slice(0, 70), 60), late = analyse(chirp, 60);
  assert.ok(late.f > early.f * 1.3, `${early.f} -> ${late.f}`);
});

test('the weight under the wheel: 15 % a notch, held to 0.01–1 kg', () => {
  assert.equal(wheeled(0.2, -1), 0.23);
  assert.equal(wheeled(0.2, 1), 0.17);
  assert.equal(wheeled(0.99, -1), 1);
  assert.equal(wheeled(0.01, 1), 0.01);
});
