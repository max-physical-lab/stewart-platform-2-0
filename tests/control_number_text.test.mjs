// The control page's number text (web/control/*: the kit's num/sig and the sigValue/sigText pair): one rule everywhere.
// A value that is not finite is the dash in text, a value that rounds to zero carries no sign, and sigValue stays a NUMBER for the
// sites that compute with it (sigText is the text of the same number).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { sigValue, sigText } = await import('../web/control/units.js');
const { catchStatus } = await import('../web/control/catch/status.js');
const { rateText } = await import('../web/control/timescale.js');
const { spanText } = await import('../web/control/chart/timeaxis.js');
const { tickLabel } = await import('../web/control/chart/timechart.js');
const { jobCard } = await import('../web/control/calibrate/job.js');
const { fmt } = await import('../web/control/catch/pitcher.js');
const { clearText } = await import('../web/control/inspect.js');
const { liveSay } = await import('../web/control/disturb/gesture.js');
const { fmt: badgeFmt } = await import('../web/control/disturb/guia.js');

test('sigValue is the number the old toPrecision text read back to, for every finite value', () => {
  for (const v of [0.5, -0.5, 2.675, -2.675, 12345, 9.9e20, 1.5e21, 1.5e-7, -1.5e-7, 0.0001, 1, 0, -0.0001, 999.96]) {
    for (const n of [1, 2, 3]) assert.equal(sigValue(v, n), +v.toPrecision(n), `${v} to ${n}`);
  }
  // a number, not text: the sites that compute with it (wheeled, sized) keep NaN as NaN
  assert.ok(Number.isNaN(sigValue(NaN, 2)));
});

test('sigText: the text of sigValue; a non-finite value is the dash, never NaN or Infinity', () => {
  assert.equal(sigText(NaN, 2), '–');
  assert.equal(sigText(Infinity, 3), '–');
  assert.equal(sigText(-Infinity, 2), '–');
  assert.equal(sigText(1.5, 3), '1.5', 'trailing zeros stripped, as the toPrecision text was');
  assert.equal(sigText(12345, 3), '12300');
  assert.equal(sigText(-0.0001, 2), '-0.0001', 'ASCII minus, as sigValue reads it');
  assert.equal(sigText(1.5e-7, 2), '1.5e-7');
});

test('the text sites: a non-finite value shows the dash (the badge, the chart tick, the HUD live line)', () => {
  assert.equal(badgeFmt({ level: NaN }), '–');
  assert.equal(badgeFmt({ level: -Infinity }), '–');
  assert.equal(badgeFmt({ level: 0.5 }), '0.5');
  assert.equal(tickLabel(NaN), '–');
  assert.equal(tickLabel(Infinity), '–');
  assert.equal(tickLabel(-1.5), '-1.5');
  assert.equal(liveSay('TWIST', 'N·m', NaN, 0.5, '+yaw', Infinity), 'TWIST – N·m · 50 % · +yaw · cap – N·m');
  assert.equal(liveSay('PUSH', 'N', 2, 1, 'x', 4), 'PUSH 2 N · 100 % · x · cap 4 N');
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

test('the pitcher readout: a non-finite distance is the dash; a tie rounds toward +infinity (Math.round)', () => {
  assert.equal(fmt(NaN), '–');
  assert.equal(fmt(Infinity), '–', 'not "– m": the metres branch never sees it');
  assert.equal(fmt(null), '–');
  assert.equal(fmt(2.5), '3 mm');
  assert.equal(fmt(-2.5), '-2 mm', 'a negative tie rounds toward +infinity too');
  assert.equal(fmt(1500), '1.50 m');
  assert.equal(fmt(10000), '10.0 m');
});

test('the inspect clearance: a tiny penetration keeps its sign (it must not look like contact); a clearance prints as it is', () => {
  assert.equal(clearText(-0.004), '-0.00 mm', 'penetration, rounded to zero, is not 0.00');
  assert.equal(clearText(0.004), '0.00 mm');
  assert.equal(clearText(0), '0.00 mm');
  assert.equal(clearText(-0.2), '-0.20 mm');
  assert.equal(clearText(1.5), '1.50 mm');
  assert.equal(clearText(NaN), '– mm');
});

test('the calibrate buttons Fit and Record lens carry their titles', () => {
  const { root } = jobCard({ send: () => {} });
  const titles = [...root.querySelectorAll('button')].map((b) => [b.textContent, b.getAttribute('title')]);
  assert.deepEqual(titles.filter(([t]) => t === 'Fit' || t === 'Record lens'), [
    ['Fit', 'fit the recorded boards with this step'],
    ['Record lens', 'record the lens under this name; no machine moves'],
  ]);
});
