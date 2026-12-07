// What the page says of a compiled routine (web/control/script/diag.js): within limits, too fast (a routine is never slowed: a Run would refuse it, and
// the scale of its amplitudes that fits is named), and leaving the motion space.
import assert from 'node:assert/strict';
import test from 'node:test';
import { facts, verdict } from '../web/control/script/diag.js';

const base = { duration: 12, n: 1201, dt_us: 10_000, peak: [5, 0, 3, 0, 0, 0], roundtrip: 0.0004, plot: null,
  check: { bad: null, peak: 120, cap: 300, k: 1, accel: 2000, accelCap: 4943, ampMax: 1 } };
const with_ = (check) => ({ ...base, check: { ...base.check, ...check } });

test('a routine inside the crank\'s limits is ok and says how much room it has', () => {
  const v = verdict(base);
  assert.equal(v.tone, 'ok');
  assert.match(v.text, /speed 120 of 300/);
});

test('past the speed cap it is bad, says it would be refused (never slowed), and names the scale of its amplitudes that fits', () => {
  const v = verdict(with_({ peak: 450, k: 1.5, ampMax: 0.667 }));
  assert.equal(v.tone, 'bad');
  assert.match(v.text, /never slowed/);
  assert.match(v.text, /×0\.67 or less/);
  assert.match(v.text, /18\.0 s/); // the effective length at k 1.5
});

test('past the acceleration cap the words name the acceleration, not the speed', () => {
  const v = verdict(with_({ accel: 9000, k: 1.35, ampMax: 0.55 }));
  assert.match(v.text, /acceleration 9000 > 4943/);
});

test('a walk that leaves the motion space is bad with the second it leaves at', () => {
  const v = verdict(with_({ bad: [3.25, [0, 0, 0, 0, 0, 0]], ampMax: null }));
  assert.equal(v.tone, 'bad');
  assert.match(v.text, /3\.25 s/);
  assert.equal(facts(with_({ bad: [3.25, []], ampMax: null })).find(([k]) => k === 'largest scale')[1].startsWith('none'), true);
});

test('the facts are the length, peaks, crank, largest scale, what it was compiled for and table error in reading order', () => {
  assert.deepEqual(facts(base).map(([k]) => k), ['length', 'peak', 'crank', 'largest scale', 'compiled for', 'table error']);
});
