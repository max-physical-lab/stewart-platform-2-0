// The Disturb tool's session policy, no DOM (web/control/disturb/gmodel.js, gtarget.js, gloop.js): what a click, a drag, a
// Hold, a Sine and a Wind send, the Escape ladder's order, and what Move and a pause take away from the hands. The DOM
// parts (the dock, the card, the HUD) are not driven here: their rules are these functions.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { PRESET, endMsg, escapeStep, handsOn, impulseOf, stopOn, streamMsg } from '../web/control/disturb/gmodel.js';
import { analyse } from '../web/control/disturb/gloop.js';
import { TARGETS, holdMsg, levelOf, loopMsg, noiseMsg, startMsg, tapMsg } from '../web/control/disturb/gtarget.js';

const CAP = { force: 60, torque: 3, base: 8 };
const wiggle = (f, n = 100) => Array.from({ length: n }, (_, i) => {
  const t = i * 33, s = 30 * Math.sin(2 * Math.PI * f * t / 1000);
  return { t, v: [0.6 * s, 0.8 * s, 0] };
});

test('a click is an impulse, linear in its hold (a light tap is still felt)', () => {
  const normal = [0, 0, -1];
  const half = tapMsg(TARGETS.plate, [0, 0], impulseOf(600, 2.5), normal);
  const full = tapMsg(TARGETS.plate, [0, 0], impulseOf(5000, 2.5), normal);
  assert.deepEqual([half.profile, half.size, full.size], ['impulse', 1.25, 2.5]);
  assert.deepEqual(half.dir, normal);
  assert.equal(impulseOf(0, 2.5), 0.025);
});

test('a drag starts a stream along its vector and ends with the end message; the stream saturates at the cap', () => {
  assert.equal(startMsg(TARGETS.plate, [1, 2]).profile, 'stream');
  const L = levelOf(TARGETS.plate, { h: [0, -1], s: [0, -1] }, 900, 60, CAP.force); // far past the radius
  const m = streamMsg(L.vec);
  assert.deepEqual(m.vec, [0, -60, 0]); // the drag's direction, at the cap
  const soft = levelOf(TARGETS.plate, { h: [0.6, 0.8], s: [0.6, -0.8] }, 30, 60, CAP.force);
  const v = streamMsg(soft.vec).vec;
  assert.ok(Math.abs(v[0] / v[1] - 0.75) < 1e-3, 'the drag direction, not the camera’s');
  assert.deepEqual(endMsg(), { type: 'sim', action: 'stream', end: true });
});

test('Hold keeps the level the hand had on release, as the level and its direction', () => {
  const h = holdMsg(TARGETS.plate, [5, 5], [0, -6, 0]);
  assert.deepEqual([h.profile, h.size, h.dir], ['hold', 6, [0, -1, 0]]);
});

test('Sine: a wiggle is read, and looped at its own frequency', () => {
  const a = analyse(wiggle(2), CAP.force);
  assert.ok(a && Math.abs(a.f - 2) < 0.1, 'a wiggle at 2 Hz');
  const l = loopMsg(TARGETS.plate, [0, 0], a);
  assert.deepEqual([l.profile, l.T], ['periodic', 20]);
  assert.equal(analyse(wiggle(2).map((s) => ({ t: s.t, v: [1, 1, 0] })), CAP.force), null, 'no wiggle: no loop');
});

test('Wind: a gust on release, its size the level, for 10 s', () => {
  const g = noiseMsg(TARGETS.plate, [0, 0], 4, [1, 0, 0]);
  assert.deepEqual([g.profile, g.size, g.T], ['noise', 4, 10]);
});

test('the kinds the dock offers are the card’s presets', () => {
  assert.deepEqual(Object.values(PRESET), ['tap', 'press', 'sine', 'wind']);
});

test('Escape: a press in progress is pointer.js’s; else Lift off, the kind to Hit, the tool to Move, in that order', () => {
  assert.equal(escapeStep({ pressing: true, lift: true, kind: 'sine', tool: 'disturb' }), null);
  const steps = [];
  let s = { pressing: false, lift: true, kind: 'sine', tool: 'disturb' };
  for (let i = 0; i < 4; i++) {
    const step = escapeStep(s);
    if (!step) break;
    steps.push(step);
    if (step === 'lift') s = { ...s, lift: false };
    else if (step === 'kind') s = { ...s, kind: 'hit' };
    else s = { ...s, tool: 'move' };
  }
  assert.deepEqual(steps, ['lift', 'kind', 'tool']);
  assert.equal(escapeStep({ pressing: false, lift: false, kind: 'hit', tool: 'move' }), null);
});

test('Move and a pause take the hands away; End loads is never off', () => {
  assert.equal(handsOn('move', false), false); // the dock is inert in Move
  assert.equal(handsOn('disturb', true), false); // paused: "Resume to disturb"
  assert.equal(handsOn('disturb', false), true);
  assert.equal(stopOn(), true);
  assert.equal(stopOn(), stopOn());
});
