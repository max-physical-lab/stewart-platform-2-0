// The Disturb card's arithmetic (web/control/disturb/model.js): an arrow's length, the words of a response and a load's result line.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { arrowLength, mark, resultLine, verdict } from '../web/control/disturb/model.js';

test('arrows: 20 mm at nothing, 140 at the top, monotone, held past it', () => {
  assert.equal(arrowLength(0, 30), 20);
  assert.equal(arrowLength(30, 30), 140);
  assert.equal(arrowLength(-90, 30), 140);
  assert.ok(arrowLength(1, 30) < arrowLength(2, 30));
});

test('the verdict says what the host measured', () => {
  const m = { done: true, survived: false, peakMm: 1.23456, peakDeg: 0.5, settle: null, load: 1.02, saturated: true,
    ball: 'fell', fault: '0x9D', inSpace: false };
  const v = verdict(m);
  for (const s of ['peak 1.235 mm', 'torque 102 % (saturated)', 'ball fell', 'safety stop', 'left the space']) assert.ok(v.includes(s), s);
  assert.ok(!v.includes('settled'));
  assert.ok(verdict({ ...m, ball: 'none', settle: 0.25, fault: null, inSpace: true }).includes('settled 0.25 s'));
  assert.equal(verdict(null), '');
  assert.deepEqual([mark(m), mark({ ...m, survived: true }), mark({ done: false })], ['✗', '✓', '…']);
  const unk = { ...m, survived: null, inSpace: null, fault: null, ball: 'none' }; // the space check never answered
  assert.equal(mark(unk), '?');
  assert.ok(verdict(unk).includes('space unknown'));
});

test('the result line: the mark, what it was (the host\'s words before the @), the peak and the settle', () => {
  const m = { done: true, survived: true, peakMm: 1.234, settle: 0.5 };
  assert.deepEqual(resultLine({ say: 'Hit 0.08 N·s @ (90, −30)', metrics: m }), { text: '✓ Hit 0.08 N·s · peak 1.23 mm · settled 0.5 s', tone: 'ok' });
  assert.deepEqual(resultLine({ say: 'Drag 3 N @ (0, 0)', metrics: { ...m, survived: false, settle: null } }), { text: '✗ Drag 3 N · peak 1.23 mm · not settled', tone: 'bad' });
});

// a verdict with a value the host did not send: the dash in its place, never NaN or a throw
test('the verdict with a missing peak shows the dash in its place', () => {
  const v = verdict({ done: true, survived: true, peakDeg: NaN, load: 0.5, settle: null, ball: 'none', fault: null, inSpace: true });
  assert.ok(v.startsWith('peak – mm –°'), v);
  assert.doesNotMatch(v, /NaN|undefined/);
});
