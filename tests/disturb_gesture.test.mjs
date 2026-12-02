// The hand gestures' arithmetic (web/control/disturb/gmodel.js, gtarget.js, gloop.js, gweight.js): a drag's magnitude
// on the plate's radius, a click's impulse linear in its charge, the levels and their directions, the commands they send
// (host/world/primitive.py's fields) and the wiggle read as a frequency.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { CHARGE_S, MOUSE_PX, TOUCH_PX, charge, copyText, endMsg, impulseOf, magnitude, moveThreshold, ring, streamMsg }
  from '../web/control/disturb/gmodel.js';
import { analyse } from '../web/control/disturb/gloop.js';
import { TARGETS, TWIST_RAD, holdMsg, levelOf, loopMsg, noiseMsg, startMsg, tapMsg, twistOf, weightMsg }
  from '../web/control/disturb/gtarget.js';
import { wheeled } from '../web/control/disturb/gweight.js';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

test('a drag’s magnitude: its length over the plate’s radius on the screen, held to the cap', () => {
  assert.equal(magnitude(30, 60), 0.5);
  assert.equal(magnitude(300, 60), 1);
  assert.equal(magnitude(30, 0), 0); // no radius on the screen (the plate off it): nothing
  assert.equal(moveThreshold('mouse'), MOUSE_PX);
  assert.equal(moveThreshold('touch'), TOUCH_PX);
  assert.ok(TOUCH_PX > MOUSE_PX);
});

test('a click: the impulse is linear in the charge, to the cap at CHARGE_S, never zero', () => {
  assert.equal(charge(0), 0);
  assert.equal(charge(CHARGE_S * 1000), 1);
  assert.equal(charge(10 * CHARGE_S * 1000), 1);
  assert.equal(impulseOf(0, 2.5), 0.025); // a hundredth of the cap: a light tap is still felt
  assert.equal(impulseOf(CHARGE_S * 500, 2.5), 1.25); // half the hold, half the cap (linear, not quadratic)
  assert.equal(impulseOf(5000, 2.5), 2.5);
  assert.equal(impulseOf(CHARGE_S * 250, 4) * 2, impulseOf(CHARGE_S * 500, 4));
  assert.deepEqual([ring(0).full, ring(CHARGE_S * 1000).full], [false, true]);
  assert.ok(Math.abs(ring(CHARGE_S * 500).sweep - Math.PI) < 1e-12);
});

test('the stream and its end are the host primitive, rounded for the wire', () => {
  assert.deepEqual(streamMsg([1.23456, 0, -0.5]), { type: 'sim', action: 'stream', vec: [1.2346, 0, -0.5] });
  assert.deepEqual(endMsg(), { type: 'sim', action: 'stream', end: true });
  assert.equal(JSON.parse(copyText({ kind: 'tap', size: 0.04 })).action, 'disturb');
});

test('every target is a host primitive: its stream, tap, hold, noise and loop', () => {
  assert.deepEqual(startMsg(TARGETS.plate, [1, 2]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'force',
    profile: 'stream', point: [1, 2], dir: [1, 0, 0] });
  assert.deepEqual(startMsg(TARGETS.rim, [90, 0]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'torque', profile: 'stream', dir: 'yaw' });
  assert.deepEqual(startMsg(TARGETS.ball, [0, 0]), { type: 'sim', action: 'disturb', target: 'ball', kind: 'force', profile: 'stream', dir: [1, 0, 0] });
  assert.deepEqual(startMsg(TARGETS.table, [0, 0]), { type: 'sim', action: 'disturb', target: 'base', kind: 'accel', profile: 'stream', dir: [1, 0, 0] });
  assert.deepEqual(tapMsg(TARGETS.rim, [90, 0], 0.2, [0, 0, -1]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'torque',
    profile: 'impulse', size: 0.2, dir: [0, 0, -1] }); // the rim's sign is the dock's, passed in
  assert.deepEqual(tapMsg(TARGETS.table, [0, 0], 0.1, [0.6, 0.8, 0]).dir, [0.6, 0.8, 0]);
  assert.deepEqual(holdMsg(TARGETS.plate, [10, 5], [0, -6, 0]), { type: 'sim', action: 'disturb', target: 'plate', kind: 'force',
    profile: 'hold', size: 6, point: [10, 5], dir: [0, -1, 0] });
  assert.deepEqual(holdMsg(TARGETS.rim, [0, 0], [0, 0, -2]).dir, [0, 0, -1]);
  assert.deepEqual(loopMsg(TARGETS.plate, [3, 4], { f: 1.834, amp: 2.07, axis: [1, 0, 0] }), { type: 'sim', action: 'disturb',
    target: 'plate', kind: 'force', profile: 'periodic', size: 2.07, point: [3, 4], f: 1.83, T: 20, dir: [1, 0, 0] });
  const ch = loopMsg(TARGETS.table, [0, 0], { f: 1, f1: 4, amp: 3, axis: [0, 1, 0] });
  assert.deepEqual([ch.f0, ch.f1, ch.f], [1, 4, undefined]);
  assert.equal(loopMsg(TARGETS.rim, [0, 0], { f: 2, amp: 1, axis: [0, 0, 1] }).dir, 'yaw');
  assert.deepEqual(noiseMsg(TARGETS.plate, [1, 2], 1.23456, [0, 1, 0], 10), { type: 'sim', action: 'disturb', target: 'plate',
    kind: 'force', profile: 'noise', size: 1.23, point: [1, 2], dir: [0, 1, 0], T: 10 });
  assert.deepEqual(weightMsg([10.04, 3], 0.2), { type: 'sim', action: 'disturb', target: 'plate', kind: 'mass', size: 0.2, point: [10, 3] });
});

test('a push: its direction is the drag, its level the magnitude times the cap, saturated at the cap', () => {
  const h = [0.6, 0.8], s = [0.6, -0.8];
  const L = levelOf(TARGETS.plate, { h, s }, 30, 60, 8); // half the plate's radius: half the cap
  assert.deepEqual(L.dir, [0.6, 0.8, 0]);
  assert.equal(L.level, 4);
  assert.equal(L.frac, 0.5);
  assert.ok(Math.abs(Math.hypot(...L.vec) - 4) < 1e-9);
  assert.equal(levelOf(TARGETS.plate, { h, s }, 600, 60, 8).level, 8); // past the radius: the cap, not more
  assert.equal(levelOf(TARGETS.plate, { h, s }, 2, 60, 8), null); // too short to have a direction
  assert.equal(levelOf(TARGETS.plate, { h: null, s }, 30, 60, 8), null); // no horizontal part: nothing
});

test('Lift: a drag up is height (z) on a force, and the horizontal part keeps the drag’s own direction', () => {
  const up = levelOf(TARGETS.plate, { h: [1, 0], s: [0, 1] }, 60, 60, 10, true);
  assert.deepEqual(up.dir, [0, 0, 1]);
  assert.equal(up.level, 10);
  const diag = levelOf(TARGETS.ball, { h: [1, 0], s: [Math.SQRT1_2, Math.SQRT1_2] }, 60, 60, 10, true);
  assert.ok(Math.abs(Math.hypot(...diag.dir) - 1) < 1e-9 && diag.dir[0] > 0 && diag.dir[2] > 0);
  assert.equal(levelOf(TARGETS.table, { h: [1, 0], s: [0, 1] }, 60, 60, 10, true).dir[2], 0); // the table has no height
});

test('a slide follows the horizontal drag to the cap, a twist the angle swept about the centre', () => {
  assert.equal(levelOf(TARGETS.table, { h: [1, 0], s: [1, 0] }, 30, 60, 8).level, 4);
  assert.deepEqual(twistOf(-TWIST_RAD / 2, 3).vec, [0, 0, -1.5]); // a quarter turn of the full: half the cap's
  assert.equal(twistOf(5, 3).level, 3);
  assert.equal(twistOf(0.01, 3), null);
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

test('the weight under the ± buttons: 15 % a notch, held to 0.01–1 kg', () => {
  assert.equal(wheeled(0.2, -1), 0.23);
  assert.equal(wheeled(0.2, 1), 0.17);
  assert.equal(wheeled(0.99, -1), 1);
  assert.equal(wheeled(0.01, 1), 0.01);
});

// the Hold's size is the level in significant figures: a small level keeps its digits (toFixed would send 0)
test('holdMsg sends the level in three significant figures (sig), so a small level is not 0', async () => {
  const { holdMsg } = await import('../web/control/disturb/gtarget.js');
  const { TARGETS } = await import('../web/control/disturb/gtarget.js');
  assert.equal(holdMsg(TARGETS.plate, [0, 0], [0.0004, 0]).size, 0.0004);
  assert.equal(holdMsg(TARGETS.plate, [0, 0], [0.01234, 0]).size, 0.0123);
});

test('a wiggle whose crossings share one timestamp is no frequency (null, not Infinity Hz)', () => {
  // 400 ms of rest, then the level crosses its mean four times in the same instant (samples sharing t): the span is 0
  const same = [{ t: 0, v: [0, 0, 0] }, ...Array.from({ length: 8 }, (_, i) => ({ t: 500, v: [i % 2 ? 30 : -30, 0, 0] }))];
  assert.equal(analyse(same, 60), null);
});
