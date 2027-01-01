// The Pitcher's aim pad (web/control/catch/pad.js) on happy-dom: a drag of the ball asks for the aim (clamped to the disc the hand can
// reach), a drag of the hand asks for the side (its angle, 0..359), a pointer that is up asks for nothing, and draw() puts the ball, the
// hand and the way between them where the shot says. happy-dom has no SVG transform: the pad's screen-to-pad map is the identity here.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import './control_rows.mjs';

install();
const { pitchPad } = await import('../web/control/catch/pad.js');
if (typeof globalThis.DOMPoint === 'undefined') globalThis.DOMPoint = class { constructor(x, y) { this.x = x; this.y = y; } matrixTransform() { return this; } };

const PLATE = 40, P = PLATE * 1.3; // the pad's half-width: the plate times 1.3
function padWith() {
  const aims = [], sides = [];
  const pad = pitchPad(PLATE, { onAim: (xy) => aims.push(xy), onAzimuth: (deg) => sides.push(deg) });
  pad.root.getScreenCTM = () => ({ inverse: () => ({}) });
  const ball = pad.root.querySelector('.ball'), hand = pad.root.querySelector('.handle');
  const ev = (type, x, y, id = 1) => { const e = new Event(type); Object.assign(e, { clientX: x, clientY: y, pointerId: id }); return e; };
  const move = (x, y) => pad.root.dispatchEvent(ev('pointermove', x, y));
  return { pad, aims, sides, ball, hand, move, down: (node) => node.dispatchEvent(ev('pointerdown', 0, 0)), up: () => pad.root.dispatchEvent(ev('pointerup', 0, 0)) };
}
const num = (n, a) => Number(n.getAttribute(a));

test('dragging the ball asks for an aim inside the disc, clamped on the moved axis', () => {
  const w = padWith();
  w.down(w.ball);
  w.move(10, -5); // the pad is y-down: the screen's -5 is the plate's +5
  assert.deepEqual(w.aims, [[10, 5]]);
  w.move(100, 0); // beyond the disc (R = plate × 1.2 = 48): x gives way
  assert.deepEqual(w.aims.at(-1).map((v) => v + 0), [48, 0], '(+ 0: the identity map yields −0 for a zero y)');
});

test('dragging the hand asks for the side: its angle in degrees, 0..359', () => {
  const w = padWith();
  w.down(w.hand);
  w.move(0, -10); // straight up on the plate: 90°
  assert.deepEqual(w.sides, [90]);
  w.move(-10, 0); // to the left: 180°
  assert.deepEqual(w.sides.at(-1), 180);
});

test('no drag, or a pointer that is up, asks for nothing', () => {
  const w = padWith();
  w.move(10, 10);
  assert.deepEqual(w.aims, []);
  w.down(w.ball);
  w.up();
  w.move(10, 10);
  assert.deepEqual(w.aims, [], 'a released pointer keeps nothing');
});

test('draw() places the ball, the hand on the rim and the way between them; the side is hidden at rest', () => {
  const w = padWith();
  w.pad.draw({ aim: [12, -7], azimuth: 0, by: 'apex', distance: 300 });
  assert.equal(num(w.ball, 'cx'), 12);
  assert.equal(num(w.ball, 'cy'), 7, 'the plate y is up: the SVG y is its negative');
  assert.ok(Math.abs(num(w.hand, 'cx') - PLATE * 1.2) < 1e-9 && Math.abs(num(w.hand, 'cy')) < 1e-9, 'azimuth 0 puts the hand on +x');
  assert.equal(w.hand.hasAttribute('hidden'), false);
  w.pad.draw({ aim: [0, 0], azimuth: 90, by: 'rest', distance: 0 });
  assert.equal(w.hand.hasAttribute('hidden'), true, 'at rest there is no side: the hand is hidden');
});

test('envelope(r): the envelope circle and its label sit on the rim (0: none)', () => {
  const w = padWith();
  w.pad.envelope(25);
  assert.equal(num(w.pad.root.querySelector('.env'), 'r'), 25);
  assert.equal(num(w.pad.root.querySelector('.env-t'), 'y'), -25 - P * 0.04);
});
