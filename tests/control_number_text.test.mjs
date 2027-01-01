// This machine's number text: a value that is not finite is the dash or the phase's own words, never NaN (the kit's rule is hw-console's test).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const { catchStatus } = await import('../web/control/catch/status.js');
const { calibrateButton } = await import('../web/control/power/recovery.js');
const { fmt } = await import('../web/control/catch/range.js');
const { liveSay } = await import('../web/control/disturb/gesture.js');

test('the text sites: a non-finite value shows the dash (the HUD live line)', () => {
  assert.equal(liveSay('ROTATE', 'N·m', NaN, 0.5, '+z', Infinity), 'ROTATE – N·m · 50 % · +z · cap – N·m');
  assert.equal(liveSay('DRAG', 'N', 2, 1, 'x', 4), 'DRAG 2 N · 100 % · x · cap 4 N');
});

test('a non-finite value never reaches the Balance status: the words are the phase\'s, never NaN', () => {
  assert.deepEqual(catchStatus({ phase: 'catching', r: NaN }), { text: 'catching', tone: 'hot' });
});

test('the pitcher readout: a non-finite distance is the dash; a tie rounds toward +infinity (Math.round)', () => {
  assert.equal(fmt(NaN), '–');
  assert.equal(fmt(Infinity), '–', 'not "– m": the metres branch never sees it');
  assert.equal(fmt(null), '–');
  assert.equal(fmt(2.5), '3 mm');
  assert.equal(fmt(-2.5), '-2 mm', 'a negative tie rounds toward +infinity too');
  assert.equal(fmt(1500), '1.50 m');
  assert.equal(fmt(10000), '10.0 m');
});

test('the Calibrate and Stop buttons carry their titles', () => {
  const gate = { why: () => null, on: () => () => {} };
  const { start, stop } = calibrateButton({ send: () => {}, gate });
  assert.deepEqual([start, stop].map((b) => [b.textContent, b.getAttribute('title')]), [
    ['Calibrate', 'Photo, correct, go home, confirm'],
    ['Stop', 'Stop calibrating and hold here'],
  ]);
});
