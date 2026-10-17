// web/control/viewcube.js: the cube turns as the camera does, and each cell
// turns the camera where it says. Camera matrices are built here as
// viewer.view builds them: Z-up, looking at the target from (az, el).
import assert from 'node:assert/strict';
import test from 'node:test';
import { FACES, cellDir, cubeMatrix, faceMatrix, viewOf } from '../web/control/viewcube.js';

const RAD = Math.PI / 180;
const norm = (v) => { const r = Math.hypot(...v); return v.map((x) => x / r); };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const near = (a, b, tol = 1e-9) => a.every((x, i) => Math.abs(x - b[i]) < tol);

// world-to-camera matrix (three.js Matrix4 elements, column-major) of a
// camera at (az, el) about the origin, up +Z (three's lookAt)
function viewMatrix(az, el) {
  const back = [Math.cos(el * RAD) * Math.cos(az * RAD), Math.cos(el * RAD) * Math.sin(az * RAD), Math.sin(el * RAD)];
  const right = norm(cross([0, 0, 1], back)), up = cross(back, right);
  // rows of the rotation are right, up, back; column-major elements
  const m = new Array(16).fill(0);
  [right, up, back].forEach((row, r) => row.forEach((x, c) => { m[c * 4 + r] = x; }));
  m[15] = 1;
  return m;
}
// a CSS matrix3d (column-major) applied to a point
const apply = (m, p) => [0, 1, 2].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]);
// where a face-local point (x right, y down) of a face lands in CSS coordinates
const onScreen = (az, el, face, p) => apply(cubeMatrix(viewMatrix(az, el)), apply(faceMatrix(face, 32), [...p, 0]));
const face = (name) => FACES.find((f) => f[0] === name);

test('each face reads upright when the camera looks at it from its own view', () => {
  for (const f of FACES) {
    const [az, el] = viewOf(cellDir(f, 1, 1), -90);
    const o = onScreen(az, el, f, [0, 0]), x = onScreen(az, el, f, [1, 0]), y = onScreen(az, el, f, [0, 1]);
    assert.ok(near(x.map((v, i) => v - o[i]), [1, 0, 0], 0.01), `${f[0]}: its x runs right`); // 0.01: the pole's 0.1°
    assert.ok(near(y.map((v, i) => v - o[i]), [0, 1, 0], 0.01), `${f[0]}: its y runs down`);
    assert.ok(o[2] > 31.9, `${f[0]}: it faces the viewer`);
  }
});

test('the old presets: front, side (right), top with the front below it', () => {
  assert.deepEqual(viewOf(cellDir(face('front'), 1, 1)).map((x) => +x.toFixed(6)), [-90, 0]);
  assert.deepEqual(viewOf(cellDir(face('right'), 1, 1)).map((x) => +x.toFixed(6)), [0, 0]);
  assert.deepEqual(viewOf(cellDir(face('top'), 1, 1), -90), [-90, 89.9]);
  // from the top, FRONT's center lies below TOP's on the screen
  const [az, el] = viewOf(cellDir(face('top'), 1, 1), -90);
  assert.ok(onScreen(az, el, face('front'), [0, 0])[1] > onScreen(az, el, face('top'), [0, 0])[1]);
});

test('straight up or down keeps the side nearest the current view at the bottom', () => {
  assert.equal(viewOf([0, 0, 1], 10)[0], 0);
  assert.equal(viewOf([0, 0, 1], 100)[0], 90);
  assert.equal(viewOf([0, 0, 1], -170)[0], -180);
  assert.deepEqual(viewOf([0, 0, -1], -80), [-90, -89.9]);
});

test('edges and corners: the diagonal views, the same from every face that shares them', () => {
  const [az, el] = viewOf(cellDir(face('front'), 2, 0)); // front face, upper right corner
  assert.ok(Math.abs(az - -45) < 1e-9 && Math.abs(el - Math.asin(1 / Math.sqrt(3)) / RAD) < 1e-9);
  const corner = cellDir(face('front'), 2, 0);
  assert.ok(near(cellDir(face('right'), 0, 0), corner)); // right face, upper left
  assert.ok(near(cellDir(face('top'), 2, 2), corner)); // top face, lower right
  const edge = viewOf(cellDir(face('front'), 1, 0)); // front-top edge
  assert.ok(Math.abs(edge[0] - -90) < 1e-9 && Math.abs(edge[1] - 45) < 1e-9);
  // 26 distinct directions over the 54 cells
  const dirs = new Set(FACES.flatMap((f) => [0, 1, 2].flatMap((i) => [0, 1, 2].map((j) => cellDir(f, i, j).map((x) => x.toFixed(6)).join()))));
  assert.equal(dirs.size, 26);
});

test('the cube matrix is a pure rotation-reflection (CSS y down): no scale, no shift', () => {
  const m = cubeMatrix(viewMatrix(-60, 25));
  for (const c of [0, 1, 2]) assert.ok(Math.abs(Math.hypot(m[c * 4], m[c * 4 + 1], m[c * 4 + 2]) - 1) < 1e-12);
  assert.deepEqual(m.slice(12), [0, 0, 0, 1]);
});
