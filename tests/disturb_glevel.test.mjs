// glevel.js (the level a hand makes, pure of the gesture): a rotate's sweep unwraps across ±π (it grows the short way), and a drag's
// level is its length over the plate's radius along the hand's direction on the plate.
import assert from 'node:assert/strict';
import test from 'node:test';
import { handLevel } from '../web/control/disturb/glevel.js';
import { TARGETS } from '../web/control/disturb/gtarget.js';

test('a rotate across the ±π seam goes the short way: the sweep is the short arc, not the long one', () => {
  const p = { T: TARGETS.spin, theta: 3.0, sweep: 0, R: 100 };
  const picker = { plateXY: () => ({ xy: [Math.cos(-3.0), Math.sin(-3.0)] }) };
  const L = handLevel(p, { clientX: 0, clientY: 0 }, { picker, cap: 10 });
  const short = 2 * Math.PI - 6; // -3.0 - 3.0 is -6 rad; the short way is +0.283
  assert.ok(Math.abs(p.sweep - short) < 1e-9, `sweep ${p.sweep} is the short arc`);
  assert.ok(L && L.dir[2] > 0, 'so the torque is about +z');
});

test('a drag: the level is its length over the radius, along the hand on the plate (not the screen)', () => {
  const p = { T: TARGETS.plate, hit: { P: { x: 0, y: 0, z: 0 } }, x: 0, y: 0, R: 100 };
  const picker = { flat: () => ({ x: 0, y: 50 }) }; // the cursor 50 mm off on +y
  const L = handLevel(p, { clientX: 30, clientY: 0 }, { picker, cap: 10 }); // the screen drag is 30 px of a 100 px radius
  assert.ok(L && Math.abs(L.frac - 0.3) < 1e-9 && L.level === 3, `${JSON.stringify(L)}`);
  assert.deepEqual(L.vec, [0, 3, 0]);
  assert.equal(handLevel({ ...p }, { clientX: 1, clientY: 0 }, { picker, cap: 10 }), null, 'too short to have a direction');
});
