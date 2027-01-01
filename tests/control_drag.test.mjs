// The plate drag's arithmetic (web/control/dragmath.js): the pointer's ray on
// the drag's plane, the pose that puts the grabbed point under it, and the
// host's target taken once it has settled after a drop.
import assert from 'node:assert/strict';
import test from 'node:test';
import '../web/control/poseaxes.js';
import { dragKind, dragPlane, dragPose, planeHit, settler } from 'hwc/control/dragmath.js';

const near = (a, b, tol = 1e-9) => a.every((x, k) => Math.abs(x - b[k]) < tol);

test('the ray meets the plane ahead of it, never behind or along it', () => {
  assert.ok(near(planeHit([0, 0, 100], [0, 0, -1], [0, 0, 30], [0, 0, 1]), [0, 0, 30]));
  assert.ok(near(planeHit([10, 0, 100], [1, 0, -1], [0, 0, 50], [0, 0, 1]), [60, 0, 50]));
  assert.equal(planeHit([0, 0, 100], [0, 0, 1], [0, 0, 30], [0, 0, 1]), null); // behind
  assert.equal(planeHit([0, 0, 100], [1, 0, 0], [0, 0, 30], [0, 0, 1]), null); // along it
});

test('xy and yaw drag in the horizontal plane; z in the vertical one facing the camera', () => {
  assert.deepEqual(dragPlane('xy', [1, 2, 3], [500, 0, 400]), { point: [1, 2, 3], normal: [0, 0, 1] });
  const z = dragPlane('z', [0, 0, 30], [300, 400, 900]);
  assert.ok(near(z.normal, [0.6, 0.8, 0]));
  assert.equal(dragPlane('z', [0, 0, 30], [0, 0, 900]), null); // straight down: no vertical plane faces it
});

test('the pose puts the grabbed point under the pointer: x/y, z, or a turn about the center', () => {
  const start = [0, 0, 30, 1, 2, 10];
  assert.deepEqual(dragPose(start, 'xy', [50, 0, 150], [62, -5, 150], null), [12, -5, 30, 1, 2, 10]);
  assert.deepEqual(dragPose(start, 'z', [50, 0, 150], [50, 0, 158], null), [0, 0, 38, 1, 2, 10]);
  const turned = dragPose(start, 'yaw', [100, 0, 150], [0, 100, 150], [0, 0, 178]);
  assert.ok(near(turned, [0, 0, 30, 1, 2, 100])); // a quarter turn about the center
  const back = dragPose(start, 'yaw', [-100, 1, 150], [-100, -1, 150], [0, 0, 178]);
  assert.ok(Math.abs(back[5] - (10 + 1.1459)) < 1e-3); // across ±180: the short way, not −358°
});

test('Shift lifts, Alt turns, a plain drag slides', () => {
  assert.equal(dragKind({ shiftKey: true }), 'z');
  assert.equal(dragKind({ altKey: true }), 'yaw');
  assert.equal(dragKind({}), 'xy');
});

test('after a drop the host target is taken once it has held still, once', () => {
  let t = 0;
  const s = settler(300, () => t);
  assert.equal(s.see([1]), null); // not armed: nothing
  s.arm();
  assert.equal(s.see([1]), null);
  t = 200; assert.equal(s.see([2]), null); // still coming in (a corner of the slide)
  t = 400; assert.equal(s.see([2]), null); // 200 ms still
  t = 520; assert.deepEqual(s.see([2]), [2]);
  t = 900; assert.equal(s.see([2]), null); // once
  s.arm(); s.cancel(); t = 2000;
  assert.equal(s.see([3]), null); // a new drag cancels it
});
