// The Disturb card's arithmetic (web/control/disturb/model.js): the size as a percentage of the host's limit, the command a
// preset sends, an arrow's length and the verdict.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { arrowLength, command, mark, resized, sized, sizeRange, verdict } from '../web/control/disturb/model.js';

// the host's limits (host/kinds.py LIMITS: per shape, then target) and its mass top (MASS_MAX)
const LIMITS = { tap: { force: 20, torque: 2, base: 2 }, push: { force: 300, torque: 30, base: 50 } };
LIMITS.wind = LIMITS.push;
LIMITS.sine = LIMITS.push;
const MASS_MAX = 10;

test('the size range: a tap is an impulse, a weight a mass, the others their unit; the top is the host limit', () => {
  const tap = sizeRange({ shape: 'tap', on: 'force' }, LIMITS, MASS_MAX);
  assert.deepEqual([tap.unit, tap.label, tap.top], ['N·s', 'impulse', 20]);
  assert.equal(sizeRange({ shape: 'push', on: 'torque' }, LIMITS).unit, 'N·m');
  assert.equal(sizeRange({ shape: 'wind', on: 'force' }, LIMITS).label, 'gusts rms');
  assert.equal(sizeRange({ shape: 'sine', on: 'base' }, LIMITS).unit, 'm/s²');
  const w = sizeRange({ mass: 0.2 }, LIMITS, MASS_MAX);
  assert.deepEqual([w.key, w.unit, w.max], ['mass', 'kg', 10]);
  assert.equal(sizeRange({ shape: 'sine', on: 'force' }, {}), null); // no limit from the host: no range
});

test('the cap percentage sizes the preset: 0 % nothing, 100 % the host top', () => {
  const r = sizeRange({ shape: 'push', on: 'force' }, LIMITS);
  assert.deepEqual([sized(r, 100), sized(r, 25), sized(r, 0)], [300, 75, 0]);
});

test('the command carries only what the card changed', () => {
  const k = { shape: 'push', on: 'force', size: 4, at: [0, 0], dir: [1, 0, 0] };
  assert.deepEqual(command('push', k, {}), { type: 'sim', action: 'disturb', kind: 'push' });
  assert.deepEqual(command('push', k, { size: 4, at: [30, 5], hold: undefined }),
    { type: 'sim', action: 'disturb', kind: 'push', at: [30, 5] });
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

test('a change of unit resets the size though the number fits; the same unit keeps it', () => {
  const wind = { shape: 'wind', on: 'force', size: 5 };
  assert.equal(resized(wind, { ...wind, shape: 'tap' }, LIMITS, MASS_MAX), 2); // N·s: a tenth of the tap's top
  assert.equal(resized(wind, { ...wind, shape: 'sine' }, LIMITS, MASS_MAX), undefined);
});
