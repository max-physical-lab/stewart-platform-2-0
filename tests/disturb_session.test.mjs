// The Disturb tool's session policy, no DOM (web/control/disturb/gmodel.js, gtarget.js): what a click, a drag and a rotate send, the
// Escape ladder, and what Move and a pause take away from the hands. The DOM parts (the dock, the card, the HUD) are not driven
// here: their rules are these functions.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ACTIONS, endMsg, escapeStep, handsOn, impulseOf, streamMsg } from '../web/control/disturb/gmodel.js';
import { TARGETS, hitMsg, levelOf, startMsg, twistOf } from '../web/control/disturb/gtarget.js';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

const CAP = { force: 60, torque: 3 };

test('the actions are exactly Drag, Rotate and Hit', () => {
  assert.deepEqual(ACTIONS, [['drag', 'Drag'], ['rotate', 'Rotate'], ['hit', 'Hit']]);
});

test('a hit is an impulse, linear in its hold (a light tap is still felt), down onto the plate', () => {
  const normal = [0, 0, -1];
  const half = hitMsg(TARGETS.plate, [0, 0], impulseOf(600, 2.5), normal);
  const full = hitMsg(TARGETS.plate, [0, 0], impulseOf(5000, 2.5), normal);
  assert.deepEqual([half.kind, half.size, full.size], ['hit', 1.25, 2.5]);
  assert.deepEqual(half.dir, normal);
  assert.equal(impulseOf(0, 2.5), 0.025);
  assert.equal(hitMsg(TARGETS.ball, [0, 0], 0.01, [1, 0, 0]).target, 'ball');
  assert.ok(!('point' in hitMsg(TARGETS.ball, [0, 0], 0.01, [1, 0, 0])), 'the ball is hit where it is: no plate point');
});

test('a drag starts a stream at the press point and ends with the end message; the level saturates at the cap', () => {
  assert.deepEqual([startMsg('drag', TARGETS.plate, [1, 2]).kind, startMsg('drag', TARGETS.plate, [1, 2]).point], ['drag', [1, 2]]);
  assert.equal(startMsg('drag', TARGETS.ball, [1, 2]).target, 'ball');
  const L = levelOf([0, -1], 900, 60, CAP.force); // far past the radius
  assert.deepEqual(streamMsg(L.vec).vec, [0, -60, 0]); // the drag's direction, at the cap
  const soft = levelOf([0.6, 0.8], 30, 60, CAP.force);
  assert.ok(Math.abs(soft.vec[0] / soft.vec[1] - 0.75) < 1e-3, 'the drag direction');
  assert.equal(levelOf([1, 0], 2, 60, CAP.force), null, 'a drag too short has no direction');
  assert.deepEqual(endMsg(), { type: 'sim', action: 'stream', end: true });
});

test('a rotate starts a stream with no point; its torque is the sweep over a quarter turn, signed', () => {
  const m = startMsg('rotate', TARGETS.spin, [5, 5]);
  assert.deepEqual([m.kind, 'point' in m, 'target' in m], ['rotate', false, false]);
  assert.equal(twistOf(0.01, CAP.torque), null, 'no sweep yet');
  assert.deepEqual(twistOf(Math.PI / 2, CAP.torque).vec, [0, 0, 3]);
  assert.deepEqual(twistOf(-Math.PI / 4, CAP.torque).vec, [0, 0, -1.5]);
});

test('Escape: a press in progress is pointer.js’s; else the tool goes back to Move', () => {
  assert.equal(escapeStep({ pressing: true, tool: 'disturb' }), null);
  assert.equal(escapeStep({ pressing: false, tool: 'disturb' }), 'tool');
  assert.equal(escapeStep({ pressing: false, tool: 'move' }), null);
});

test('Move and a pause take the hands away', () => {
  assert.equal(handsOn('move', false), false); // the dock is inert in Move
  assert.equal(handsOn('disturb', true), false); // paused: "Resume to disturb"
  assert.equal(handsOn('disturb', false), true);
});
