// What the page says of a compiled routine (web/control/script/diag.js): within limits, too fast (a routine is never slowed: a Run would refuse it, and
// the scale of its amplitudes that fits is named), and leaving the motion space.
import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import assert from 'node:assert/strict';
import test from 'node:test';
import { facts, verdict } from 'hwc/control/script/diag.js';

const base = { duration: 12, n: 1201, dt_us: 10_000, peak: [5, 0, 3, 0, 0, 0], roundtrip: 0.0004, plot: null,
  check: { bad: null, peak: 120, cap: 300, k: 1, accel: 2000, accelCap: 4943, ampMax: 1 } };
const with_ = (check) => ({ ...base, check: { ...base.check, ...check } });

test('a routine inside the crank\'s limits is ready, and its crank row says how much room it has', () => {
  assert.deepEqual(verdict(base), { tone: 'ok', text: 'Ready to run' });
  assert.equal(facts(base).find(([k]) => k === 'crank')[1], '120 °/s of 300 · 2000 of 4943 °/s²');
});

test('past the speed cap it is bad, and names both ways to fit: the scale of its amplitudes, the divisor of its frequency', () => {
  const fast = with_({ peak: 450, k: 1.5, ampMax: 0.667 });
  assert.deepEqual(verdict(fast), { tone: 'bad', text: 'Too fast: amplitude ×0.67 or less, or frequency ÷1.50' });
  assert.match(facts(fast).find(([k]) => k === 'crank')[1], /^450 °\/s of 300/);
});

test('past the acceleration cap it is as bad, and the crank row shows which limit it is', () => {
  const hard = with_({ accel: 9000, k: 1.35, ampMax: 0.55 });
  assert.deepEqual(verdict(hard), { tone: 'bad', text: 'Too fast: amplitude ×0.55 or less, or frequency ÷1.35' });
  assert.match(facts(hard).find(([k]) => k === 'crank')[1], /9000 of 4943 °\/s²$/);
});

test('a walk that leaves the motion space is bad with the second it leaves at', () => {
  const v = verdict(with_({ bad: [3.25, [0, 0, 0, 0, 0, 0]], ampMax: null }));
  assert.equal(v.tone, 'bad');
  assert.match(v.text, /3\.25 s/);
  assert.equal(facts(with_({ bad: [3.25, []], ampMax: null })).find(([k]) => k === 'largest scale')[1].startsWith('none'), true);
});

test('the facts are the length, peaks, crank, and largest scale in reading order', () => {
  assert.deepEqual(facts(base).map(([k]) => k), ['length', 'peak', 'crank', 'largest scale']);
});
