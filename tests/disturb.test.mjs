// The Disturb window's arithmetic (web/control/disturb/model.js): the size slider per
// preset, the command sent, the slingshot's pull, the arrows' scale and the verdict.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { PULL, arrowLength, command, mark, pull, resized, sizeRange, verdict } from '../web/control/disturb/model.js';

test('the size slider: a tap is an impulse, a weight a mass, the others their unit', () => {
  const tap = sizeRange({ shape: 'tap', on: 'force' });
  assert.equal(tap.unit, 'N·s');
  assert.equal(tap.label, 'impulse');
  assert.equal(sizeRange({ shape: 'push', on: 'torque' }).unit, 'N·m');
  assert.equal(sizeRange({ shape: 'wind', on: 'force' }).label, 'gusts rms');
  assert.equal(sizeRange({ shape: 'sine', on: 'base' }).unit, 'm/s²');
  const w = sizeRange({ mass: 0.2 });
  assert.deepEqual([w.key, w.unit, w.max], ['mass', 'kg', 1]);
  for (const r of [tap, sizeRange({ shape: 'chirp', on: 'force' })]) assert.ok(r.min > 0 && r.min < r.max);
});

test('the command carries only what the card changed', () => {
  const k = { shape: 'push', on: 'force', size: 4, at: [0, 0], dir: [1, 0, 0] };
  assert.deepEqual(command('push', k, {}), { type: 'sim', action: 'disturb', kind: 'push' });
  assert.deepEqual(command('push', k, { size: 4, at: [30, 5], hold: undefined }),
    { type: 'sim', action: 'disturb', kind: 'push', at: [30, 5] });
});

test('the slingshot: from the release toward the press, linear to the top at PULL', () => {
  const p = pull([0, 0, 0], [-PULL / 2, 0, 0], 30);
  assert.deepEqual(p.dir, [1, 0, 0]);
  assert.equal(p.size, 15);
  assert.equal(p.length, PULL / 2);
  const far = pull([0, 0, 10], [0, 0, 10 + 3 * PULL], 30); // past PULL: held at the top
  assert.deepEqual([far.dir, far.size, far.length], [[0, 0, -1], 30, PULL]);
  assert.equal(pull([0, 0, 0], [1, 1, 1], 30), null); // a click, not a pull
  assert.equal(pull([0, 0, 0], [NaN, 0, 0], 30), null);
});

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
  for (const s of ['peak 1.235 mm', 'torque 102 % (saturated)', 'ball fell', 'trip: 0x9D', 'left the space']) assert.ok(v.includes(s), s);
  assert.ok(!v.includes('settled'));
  assert.ok(verdict({ ...m, ball: 'none', settle: 0.25, fault: null, inSpace: true }).includes('settled 0.25 s'));
  assert.equal(verdict(null), '');
  assert.deepEqual([mark(m), mark({ ...m, survived: true }), mark({ done: false })], ['✗', '✓', '…']);
  const unk = { ...m, survived: null, inSpace: null, fault: null, ball: 'none' }; // the space check never answered
  assert.equal(mark(unk), '?');
  assert.ok(verdict(unk).includes('space unknown'));
});

test('wind to tap resets the size though 0.5 N rms fits a tap range', () => {
  const wind = { shape: 'wind', on: 'force', size: 0.5 };
  assert.equal(resized(wind, { ...wind, shape: 'tap' }), 0.05);
  assert.equal(resized(wind, { ...wind, shape: 'sine' }), undefined);
});
