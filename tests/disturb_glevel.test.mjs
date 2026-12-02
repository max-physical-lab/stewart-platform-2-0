// glevel.js (the level a hand makes, pure of the gesture): a rim's twist unwraps across ±π (the sweep grows the short way), and a
// Lift drag on a force target leans its direction up (z) rather than along the plate.
import assert from 'node:assert/strict';
import test from 'node:test';
import { handLevel } from '../web/control/disturb/glevel.js';
import { TARGETS } from '../web/control/disturb/gtarget.js';

test('a twist across the ±π seam goes the short way: the sweep is the short arc, not the long one', () => {
  const p = { T: TARGETS.torque ?? { kind: 'torque' }, theta: 3.0, sweep: 0, R: 100 };
  const picker = { plateXY: () => ({ xy: [Math.cos(-3.0), Math.sin(-3.0)] }) };
  const L = handLevel(p, { clientX: 0, clientY: 0 }, { picker, cap: 10, lift: false });
  const short = 2 * Math.PI - 6; // -3.0 - 3.0 is -6 rad; the short way is +0.283
  assert.ok(Math.abs(p.sweep - short) < 1e-9, `sweep ${p.sweep} is the short arc`);
  assert.ok(L && L.dir[2] > 0, 'so the twist is positive');
});

test('Lift on a force target leans the drag up: the level’s direction gets the z of the screen’s drag', () => {
  const T = TARGETS.plate;
  const mk = () => ({ T, hit: { P: { x: 0, y: 0, z: 0 } }, x: 0, y: 0, R: 100 });
  const picker = { flat: () => ({ x: 50, y: 0 }) }; // the cursor 50 mm off on +x, and the screen drag straight up
  const e = { clientX: 0, clientY: -100 };
  const flat = handLevel(mk(), e, { picker, cap: 10, lift: false });
  const lifted = handLevel(mk(), e, { picker, cap: 10, lift: true });
  assert.ok(flat && lifted, 'both levels exist');
  assert.ok(Math.abs(flat.dir[0] - 1) < 1e-9 && Math.abs(flat.dir[2]) < 1e-9, `along the plate without Lift: ${flat.dir}`);
  assert.ok(lifted.dir[2] > 0.99, `up with Lift: ${lifted.dir}`);
});
