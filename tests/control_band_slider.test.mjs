// The Target sliders (web/control/ui.js slider, the kit's slider with the host's walls): a typed or set value beyond the track is
// kept (overflow), only a wall clamps it; the box keeps the typed text until change; a zero-width track (lo === hi) builds and
// re-spans, and a refused span leaves the slider as it was.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { slider } = await import('../web/control/ui.js');

const make = (o = {}) => slider({ label: 'x', unit: 'mm', min: 0, max: 20, step: 0.5, value: 5, onInput: () => {}, ...o });
const type = (box, text) => { box.value = text; box.dispatchEvent(new Event('input')); };

test('a typed value beyond the track reaches onInput unclamped when no wall holds it', () => {
  const seen = [];
  const s = make({ max: 20, onInput: (x) => seen.push(x) });
  type(s.num, '35');
  assert.deepEqual(seen, [35]);
  assert.equal(s.get(), 35);
});

test('set() beyond the track is kept: get() and the box show it', () => {
  const s = slider({ label: 'x', unit: 'mm', min: 0, max: 10, value: 5, onInput: () => {} });
  s.set(50);
  assert.equal(s.get(), 50);
  assert.equal(s.num.value, '50');
  assert.equal(s.range.value, '10', 'the thumb sits at the nearer end');
});

test('a wall still clamps a typed value, and the box keeps the text until change', () => {
  const seen = [];
  const s = make({ min: 0, max: 20, onInput: (x) => seen.push(x) });
  s.band({ lo: 0, hi: 5 });
  type(s.num, '35');
  assert.deepEqual(seen, [5], 'the walled value reaches onInput');
  assert.equal(s.num.value, '35', 'the box keeps the typed text while the user types');
  assert.equal(s.range.value, '5', 'the thumb shows the walled value');
  s.num.dispatchEvent(new Event('change'));
  assert.equal(s.num.value, '5', 'the box is rewritten on change');
});

test('a zero-width track builds, re-spans and paints nothing without a throw', () => {
  const s = make({ min: 5, max: 5, value: 5 });
  assert.equal(s.get(), 5);
  s.band({ lo: 0, hi: 0 });
  assert.equal(s.range.style['--band-bg'], undefined);
  s.span(0, 10);
  assert.equal(s.range.getAttribute('max'), '10');
  s.span(7, 7);
  assert.equal(s.get(), 5, 'the value is kept beyond the new ends (overflow)');
});

test('a refused span (lo above hi) throws and leaves the slider and its band as they were', () => {
  const s = make({ min: 0, max: 10, value: 4 });
  s.band({ lo: 0, hi: 6 });
  const before = s.range.style['--band-bg'];
  assert.throws(() => s.span(9, 2));
  assert.equal(s.get(), 4);
  assert.equal(s.range.getAttribute('max'), '10');
  assert.equal(s.range.style['--band-bg'], before);
  s.span(0, 8); // and the next span still works
  assert.equal(s.range.getAttribute('max'), '8');
});
