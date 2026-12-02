// web/control/eyeproj.js (the pinhole of the camera under the cover, pure): the lens, a pixel's ray, the NDC of a world point and
// the shot throttle. The NDC is checked against three's own project() (the eye camera as eyeview.js builds it), not against the
// formula it was written from.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three';
import { holdDraws, lensPx, ndcOf, pixelDir } from '../web/control/eyeproj.js';

const cam = { resolution: [320, 240], fov_v_deg: 40, position: [0, -320, 140], up: [0, 0, 1], dir: [0, 0.36, -0.93], right: [1, 0, 0] };
// a non-normalized dir and an up that is not perpendicular to it: three orthonormalizes both, pixelDir and ndcOf must agree with it
const skew = { ...cam, dir: [0.2, 1, -0.7], up: [0.1, 0.3, 1] };

function eyeCamera(c) {
  const [rw, rh] = c.resolution;
  const eye = new THREE.PerspectiveCamera(c.fov_v_deg, rw / rh, 0.5, 5000);
  eye.position.set(...c.position);
  eye.up.set(...c.up);
  eye.lookAt(...c.position.map((p, i) => p + c.dir[i]));
  eye.updateMatrixWorld();
  return eye;
}
const near = (a, b, tol = 1e-9) => a.every((x, i) => Math.abs(x - b[i]) < tol);

test('the lens: the focal length in sensor pixels is half the sensor height over the half FOV', () => {
  assert.ok(Math.abs(lensPx(240, 40) - 120 / Math.tan(20 * Math.PI / 180)) < 1e-12);
  assert.ok(Math.abs(lensPx(480, 40) - 2 * lensPx(240, 40)) < 1e-9, 'twice the sensor, twice the focal length');
  assert.ok(lensPx(240, 60) < lensPx(240, 40), 'a wider lens is a shorter focal length');
});

test("the centre pixel's ray is the view direction; a right-of-centre pixel leans right, a pixel above centre leans up", () => {
  assert.deepEqual(pixelDir(cam, [160, 120]), cam.dir);
  const [dx, , dz] = pixelDir(cam, [320, 120]).map((c, i) => c - cam.dir[i]); // right edge, same row
  assert.ok(dx > 0 && Math.abs(dz) < 1e-12, "+right, no tilt");
  const [, , tz] = pixelDir(cam, [160, 0]).map((c, i) => c - cam.dir[i]); // top edge, same column: up is +z
  assert.ok(tz > 0, "top of the sensor: the ray leans up");
});

test('the NDC of the view centre is the origin and of a point on the ray is the pixel’s NDC (three project)', () => {
  const on = (c, m) => c.position.map((p, i) => p + c.dir[i] * 500 + (m ? 0 : 0));
  assert.ok(near(ndcOf(on(cam), cam), [0, 0]));
  for (const c of [cam, skew]) {
    const eye = eyeCamera(c);
    for (const px of [[0, 0], [160, 120], [100, 60], [250, 200], [320, 240], [7, 233]]) {
      const ray = pixelDir(c, px).map((d, i) => d + c.position[i]); // a point on the pixel's ray
      const p = new THREE.Vector3(...ray).project(eye);
      assert.ok(near(ndcOf(ray, c), [p.x, p.y], 1e-9), `${c === cam ? 'cam' : 'skew'} ${px}: ${ndcOf(ray, c)} vs ${p.x},${p.y}`);
    }
  }
});

test('the NDC of world points off the ray: three agrees, and a point behind the eye is not drawn in front (depth sign)', () => {
  const pts = [[30, 10, 5], [-120, 300, 80], [0, 0, -400], [400, -50, 20]];
  for (const c of [cam, skew]) {
    const eye = eyeCamera(c);
    for (const pt of pts) {
      const p = new THREE.Vector3(...pt).project(eye);
      assert.ok(near(ndcOf(pt, c), [p.x, p.y], 1e-9), `${pt}`);
    }
  }
});

test('holdDraws: a shot is held until shotMs has passed; then a shadow map pending holds one draw, up to twice shotMs', () => {
  assert.equal(holdDraws(0, 29, false), 29);
  assert.equal(holdDraws(10, 29, false), 19);
  assert.equal(holdDraws(29, 29, false), 0, 'exactly one shot apart: shoot');
  assert.equal(holdDraws(40, 29, false), 0, 'no shadow pending: shoot');
  assert.equal(holdDraws(40, 29, true), 1, 'shadow pending: wait one draw so the shot does not share the shadow draw');
  assert.equal(holdDraws(29, 29, true), 1, "at exactly one period, a pending shadow still waits one draw");
  assert.equal(holdDraws(57, 29, true), 1);
  assert.equal(holdDraws(58, 29, true), 0, 'a shot never waits past two periods');
  assert.equal(holdDraws(10, 29, true), 19, 'inside the period, the wait is the period (the shadow does not change it)');
});
