// The Pitcher's physical sliders and distance words (web/control/catch/range.js): fmt words a distance (the dash for a non-number, whole mm
// below a metre, metres with 2 decimals, 1 from 10 m, the tie rounds toward +infinity); a row has no range (null) it is hidden, and a row
// with a range is shown, its value rounded to the range's decimals, and it reports its own value (get) as it is set.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import './control_rows.mjs';

install();
const { fmt, row } = await import('../web/control/catch/range.js');

test('fmt: the dash for a non-number; whole mm below a metre; metres with 2 decimals (1 from 10 m); the tie is Math.round', () => {
  assert.equal(fmt(Number.NaN), '–');
  assert.equal(fmt(999.4), '999 mm');
  assert.equal(fmt(1200), '1.20 m');
  assert.equal(fmt(12000), '12.0 m');
  assert.equal(fmt(-2.5), '-2 mm', 'an exact tie goes toward +infinity');
});

test('a row without a range is hidden; with one it is shown and its set value is kept', () => {
  const r = row('height', () => {});
  assert.equal(r.root.hidden, false, 'a row starts shown until a range says otherwise');
  r.range(null);
  assert.equal(r.root.hidden, true, 'no range: hidden');
  r.range({ lo: 0, hi: 500, unit: 'mm', fix: 0, log: false, zero: 0 });
  assert.equal(r.root.hidden, false, 'a range shows it');
  r.set(250);
  assert.equal(r.get(), 250);
});

test('#1224: switching from a sim range back to null (REAL) and calling set() does not throw', () => {
  const r = row('height', () => {});
  r.range({ lo: 50, hi: 2000, unit: 'mm', fix: 0, log: true, zero: 50 });
  r.set(400);
  r.range(null);
  assert.equal(r.root.hidden, true);
  assert.doesNotThrow(() => r.set(400));
});
