// The Target sliders' walls (web/control/band.js): the clamp and the band's segments.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { background, clamp, current, segments } from '../web/control/band.js';

test('the thumb stays inside the band; no band, no clamp', () => {
  const band = { lo: -12.5, hi: 30 };
  assert.equal(clamp(40, band), 30);
  assert.equal(clamp(-50, band), -12.5);
  assert.equal(clamp(3, band), 3);
  assert.equal(clamp(99, null), 99);
  assert.equal(clamp(-30, { lo: -17.895978, hi: 29.314848 }), -17.89); // rounded inward: a clean box, inside
  assert.equal(clamp(30, { lo: -17.895978, hi: 29.314848 }), 29.31);
});

test('a band inside the track: out, soft, in, soft, out', () => {
  const s = segments({ lo: -10, hi: 30 }, -50, 50, 2);
  assert.deepEqual(s.map((x) => x.kind), ['out', 'soft', 'in', 'soft', 'out']);
  assert.deepEqual(s.map((x) => [x.a, x.b]), [[0, 40], [40, 42], [42, 78], [78, 80], [80, 100]]);
});

test('a wall past the track shows no out there, its soft zone cut at the end', () => {
  const s = segments({ lo: -80, hi: 49 }, -50, 50, 2);
  assert.deepEqual(s.map((x) => x.kind), ['in', 'soft', 'out']);
  assert.deepEqual(s.map((x) => [x.a, x.b]), [[0, 97], [97, 99], [99, 100]]);
});

test('an end with no wall (free to the track) has no soft zone', () => {
  const s = segments({ lo: -Infinity, hi: 10 }, -50, 50, 2);
  assert.deepEqual(s.map((x) => x.kind), ['in', 'soft', 'out']);
  assert.deepEqual(s.map((x) => [x.a, x.b]), [[0, 58], [58, 60], [60, 100]]);
  assert.equal(clamp(-80, { lo: -Infinity, hi: 10 }), -80);
});

test('a band narrower than two soft zones is soft throughout', () => {
  const s = segments({ lo: 0, hi: 1 }, -10, 10, 2);
  assert.deepEqual(s.map((x) => x.kind), ['out', 'soft', 'soft', 'out']);
  assert.ok(s.every((x) => x.b > x.a));
});

test('no band: one segment, nothing forbidden; the background names its colours', () => {
  assert.deepEqual(segments(null, -5, 5, 1), [{ a: 0, b: 100, kind: 'in' }]);
  const css = background({ lo: -10, hi: 30 }, -50, 50, 2);
  assert.match(css, /^linear-gradient\(to right, transparent 0%, transparent 40%, var\(--band-soft\) 40%/);
  assert.match(css, /repeating-linear-gradient\(135deg, var\(--band-hatch\)/);
});

test('a reply is current only for the pose asked', () => {
  assert.ok(current({ pose: [0, 0, 30, 0, 0, 0] }, [0, 0, 30, 0, 0, 0]));
  assert.ok(!current({ pose: [0, 0, 30, 0, 0, 0] }, [0, 0, 30.5, 0, 0, 0]));
});
