// The control page's number text (web/control/*: the kit's num/sig and the sigValue number round trip): one rule everywhere.
// A value that is not finite is the dash, a value that rounds to zero carries no sign, and sigValue reads back what the old
// toPrecision text read back to (the same number for every finite value).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { sigValue } = await import('../web/control/units.js');
const { catchStatus } = await import('../web/control/catch/status.js');
const { rateText } = await import('../web/control/timescale.js');
const { spanText } = await import('../web/control/chart/timeaxis.js');
const { jobCard } = await import('../web/control/calibrate/job.js');

test('sigValue is the number the old toPrecision text read back to, for every finite value', () => {
  for (const v of [0.5, -0.5, 2.675, -2.675, 12345, 9.9e20, 1.5e21, 1.5e-7, -1.5e-7, 0.0001, 1, 0, -0.0001, 999.96]) {
    for (const n of [1, 2, 3]) assert.equal(sigValue(v, n), +v.toPrecision(n), `${v} to ${n}`);
  }
  assert.ok(Number.isNaN(sigValue(NaN, 2)), 'not finite: NaN, as the old text gave');
});

test('a non-finite value in a status sentence is the dash, never NaN', () => {
  const s = catchStatus({ phase: 'catching', r: NaN }, { settle_mm: 5 });
  assert.equal(s.say, '– mm from the target; the balancer tilts the plate under it');
});

test('rateText and spanText: a non-finite value is the dash; a negative zero prints as zero', () => {
  assert.equal(rateText(NaN), '–×');
  assert.equal(spanText(-0.04), '0.0 s');
  assert.equal(spanText(12.5), '13 s');
});

test('the calibrate buttons Fit and Record lens carry their titles', () => {
  const { root } = jobCard({ send: () => {} });
  const titles = [...root.querySelectorAll('button')].map((b) => [b.textContent, b.getAttribute('title')]);
  assert.deepEqual(titles.filter(([t]) => t === 'Fit' || t === 'Record lens'), [
    ['Fit', 'fit the recorded boards with this step'],
    ['Record lens', 'record the lens under this name; no machine moves'],
  ]);
});
