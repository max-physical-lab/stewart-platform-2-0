// The vision calibration's progress bar (web/control/calibrate/vision.js update): the value is clamped into [0, n] at the caller
// (the kit's progressRow throws beyond it), a bar with no positive finite n is hidden, and a value that is not finite runs with no measure.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // (the vision timeline's charts size themselves with one)
globalThis.requestAnimationFrame ??= () => 0;
const { visionCal } = await import('../web/control/calibrate/vision.js');

const base = { live: false, busy: false, last: null, rows: [], trust_px: 2 };
const bar = (v) => [v.root, ...v.root.querySelectorAll("*")].find((n) => n.className === 'progress-row');
const meter = (v) => [v.root, ...v.root.querySelectorAll("*")].find((n) => n.tagName === 'PROGRESS');

test('a job in progress shows its bar, the value inside [0, n]', () => {
  const v = visionCal({ send: () => {} });
  v.update({ ...base, progress: { job: 'measure', k: 2, n: 4, step: 'legs' } });
  assert.equal(bar(v).hidden, false);
  assert.equal(meter(v).max, 4);
  assert.equal(meter(v).value, 2);
  assert.match(bar(v).textContent, /measuring · legs · 2\/4/);
});

test('a value beyond n is clamped to n, and one below 0 to 0', () => {
  const v = visionCal({ send: () => {} });
  v.update({ ...base, progress: { job: 'calibrate', k: 7, n: 4 } });
  assert.equal(meter(v).value, 4);
  v.update({ ...base, progress: { job: 'calibrate', k: -3, n: 4 } });
  assert.equal(meter(v).value, 0);
});

test('no positive finite n hides the bar, and no throw', () => {
  for (const n of [0, -2, NaN, Infinity, undefined]) {
    const v = visionCal({ send: () => {} });
    assert.doesNotThrow(() => v.update({ ...base, progress: { job: 'measure', k: 1, n } }), `n = ${n}`);
    assert.equal(bar(v).hidden, true, `n = ${n}`);
  }
});

test('a value that is not finite runs the bar with no measure', () => {
  const v = visionCal({ send: () => {} });
  v.update({ ...base, progress: { job: 'measure', k: NaN, n: 3 } });
  assert.equal(bar(v).hidden, false);
  assert.equal(meter(v).getAttribute('value'), null);
});

test('no job: the bar is hidden', () => {
  const v = visionCal({ send: () => {} });
  v.update({ ...base, progress: null });
  assert.equal(bar(v).hidden, true);
});
