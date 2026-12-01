// Each leg's crank lag (web/control/panels/legbars.js): the host's crank command minus the encoders',
// in degrees, the same for a simulated frame and a real one; none while either side is unknown.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { legBars, legLag } = await import('../web/control/panels/legbars.js');

const R = Math.PI / 180;
const Q = [0.1, -0.2, 0.3, 0, 0.05, -0.05];
const T = Q.map((q, i) => q + [1, -2, 0.5, 0, 3, -1][i] * R); // the command: each leg ahead by these degrees

test('lag: (qTarget − q) in degrees per leg, and their rms', () => {
  const l = legLag({ qTarget: T, q: Q });
  [1, -2, 0.5, 0, 3, -1].forEach((d, i) => assert.ok(Math.abs(l.deg[i] - d) < 1e-9, `leg ${i}`));
  assert.ok(Math.abs(l.rms - Math.sqrt((1 + 4 + 0.25 + 0 + 9 + 1) / 6)) < 1e-9);
});

test('no lag while either side is unknown (a booting machine: the host sends null)', () => {
  assert.equal(legLag({ qTarget: null, q: Q }), null);
  assert.equal(legLag({ qTarget: T, q: null }), null);
  assert.equal(legLag({}), null);
  assert.equal(legLag(null), null);
});

test('a simulated frame and a real one give the same lag: only the host block is read', () => {
  const sim = { sim: { kind: 'golf' }, q: new Array(36).fill(0), host: { qTarget: T, q: Q, pose: [0, 0, 0, 0, 0, 0] } };
  const real = { host: { qTarget: T, q: Q, joints: [], drawn: null, link: 'ok' } };
  assert.deepEqual(legLag(sim.host), legLag(real.host));
});

test('bars: |deg| against the scale (clipped), the signed value; none drawn for no reading', () => {
  const box = document.createElement('div'), bars = legBars(box);
  assert.equal(box.children.length, 6);
  bars.update([1, -2, 0.5, 0, 12, -1], 5);
  const fill = (i) => box.children[i].children[1].children[0].style.width;
  assert.equal(fill(0), '20%');
  assert.equal(fill(1), '40%');
  assert.equal(fill(4), '100%');
  assert.match(box.children[1].textContent, /-2\.00°/);
  bars.update(null, 5);
  assert.equal(fill(1), '0%');
  assert.match(box.children[1].textContent, /–/);
});

// the kit's meter: a width is a percent to the hundredth (no trailing zero), an unknown value is the dash with no degree sign
test('bars: the width is written as the kit writes a percent; a non-finite value is the dash, not NaN°', () => {
  const box = document.createElement('div'), bars = legBars(box);
  bars.update([NaN, 1, 0, 0, 0, 0], 5);
  assert.equal(box.children[1].children[1].children[0].style.width, '20%');
  assert.match(box.children[0].textContent, /–$/);
  assert.doesNotMatch(box.children[0].textContent, /NaN/);
});

// the bars are one class (legbars) on their container: the look's muted label rule and the legs meters key on it
test('bars: the container carries the legbars class', () => {
  const box = document.createElement('div');
  legBars(box);
  assert.ok(box.classList.contains('legbars'));
});
