// web/control/eyeview.js on happy-dom and three: what the camera under the cover shows is pinned by its drawing calls (the
// canvas context is recorded). The expected mark positions are three's own projection of the lens's ray, computed here the way
// the view's camera computes them (lookAt, project): the oracle is three, not the module under test.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three';
import { install } from './dom.mjs';

install();
const proto = document.createElement('canvas').constructor.prototype;
const calls = [];
proto.getContext = function getContext() {
  return new Proxy({}, { get: (_, k) => (k === 'canvas' ? this : (...args) => { calls.push([k, ...args]); }), set: () => true });
};
globalThis.ResizeObserver = class { observe() {} };
globalThis.MutationObserver = class { observe() {} }; // the tokens cache watches the theme (hwc tokens.js)
window.matchMedia ??= () => ({ matches: false, addEventListener() {} });

const { eyeView } = await import('../web/control/eyeview.js');

// rig JSON's camera shape: a 4:3 sensor, fixed to the frame, looking down the plate
const cam = { resolution: [320, 240], fov_v_deg: 40, position: [0, -320, 140], up: [0, 0, 1], dir: [0, 0.36, -0.93],
  right: [1, 0, 0] };

function rig() {
  const passes = [];
  const v = {
    THREE,
    renderer: {
      getPixelRatio: () => 1, domElement: { width: 320, height: 240 }, shadowMap: { needsUpdate: false },
      getClearColor() {}, getClearAlpha: () => 1, getScissorTest: () => false, getViewport() {}, getScissor() {},
      setViewport() {}, getCurrentViewport(p) { p.set(0, 0, 320, 240); }, setScissor() {}, setScissorTest() {},
      setClearColor() {}, render() {},
    },
    scene: { children: [] },
    stage: { watchTheme() {}, version: () => 1, shadowStale: () => false },
    render() {}, flush() {}, later() {}, addPass: (fn) => passes.push(fn),
  };
  return { v, pass: () => passes[0](), parts: { root: { traverse() {} } } };
}

// three's answer for a sensor pixel: the lens ray from the eye, projected by the view camera, in canvas pixels (320 x 240)
function oracle([u, v]) {
  const [rw, rh] = cam.resolution, f = rh / 2 / Math.tan((cam.fov_v_deg * Math.PI) / 360);
  const eye = new THREE.PerspectiveCamera(cam.fov_v_deg, rw / rh, 0.5, 5000);
  eye.position.set(...cam.position);
  eye.up.set(...cam.up);
  eye.lookAt(...cam.position.map((p, i) => p + cam.dir[i]));
  eye.updateMatrixWorld();
  const ray = new THREE.Vector3(...cam.dir)
    .addScaledVector(new THREE.Vector3(...cam.right), (u - rw / 2) / f)
    .addScaledVector(new THREE.Vector3(...cam.up), -(v - rh / 2) / f);
  const p = ray.add(eye.position).project(eye);
  return [((p.x + 1) / 2) * 320, ((1 - p.y) / 2) * 240];
}

// one shot of the view with the mark at m; returns the drawing calls of that shot
function shot(m) {
  const r = rig();
  const view = eyeView({ v: r.v, rig: { camera: cam }, parts: r.parts });
  view.canvas.width = 320;
  view.canvas.height = 240;
  view.mark(m);
  calls.length = 0;
  r.pass();
  return { view, calls: calls.splice(0) };
}

test('a mark that is not seen: the words at the top left, no ring', () => {
  const { calls: c } = shot(null);
  const text = c.filter(([k]) => k === 'fillText');
  assert.deepEqual(text, [['fillText', 'ball not seen', 8, 16]]);
  assert.equal(c.some(([k]) => k === 'arc'), false);
});

test('no mark yet (undefined): nothing but the picture is drawn', () => {
  const { calls: c } = shot(undefined);
  assert.equal(c.some(([k]) => k === 'arc' || k === 'fillText'), false);
  assert.ok(c.some(([k]) => k === 'drawImage'), 'the picture itself is copied out');
});

test('a seen pixel at the sensor centre: the ring is centred on the canvas centre', () => {
  const { calls: c } = shot([160, 120]);
  const arc = c.find(([k]) => k === 'arc');
  assert.ok(arc);
  assert.ok(Math.abs(arc[1] - 160) < 1e-9 && Math.abs(arc[2] - 120) < 1e-9, `centre ${arc[1]},${arc[2]}`);
  assert.equal(arc[3], 9); // the ring's radius at the default width
});

test('a seen pixel off centre: the ring is where three projects the lens ray (the pinhole, no refraction)', () => {
  for (const m of [[100, 60], [250, 200], [10, 230]]) {
    const { calls: c } = shot(m);
    const arc = c.find(([k]) => k === 'arc');
    const [ox, oy] = oracle(m);
    assert.ok(Math.abs(arc[1] - ox) < 1e-6 && Math.abs(arc[2] - oy) < 1e-6, `${m}: ${arc[1]},${arc[2]} vs ${ox},${oy}`);
  }
});

test('the mark is redrawn only when it moves: the same pixel again is not a new shot', () => {
  const r = rig();
  const view = eyeView({ v: r.v, rig: { camera: cam }, parts: r.parts });
  view.canvas.width = 320;
  view.canvas.height = 240;
  view.mark([100, 60]);
  r.pass();
  calls.length = 0;
  view.mark([100, 60]); // same pixel: no change, no dirty
  r.pass();
  assert.equal(calls.filter(([k]) => k === 'drawImage').length, 0, 'an unchanged pose and mark draw nothing');
});

test('the picture is copied out of the main canvas whole (the bottom-left rectangle of the drawing buffer) at the canvas size', () => {
  const { calls: c } = shot(null);
  const img = c.find(([k]) => k === 'drawImage');
  // drawImage(buf, sx, sy, sw, sh, dx, dy, dw, dh): buf height 240, the viewport 320 x 240 at DPR 1
  assert.deepEqual(img.slice(2), [0, 0, 320, 240, 0, 0, 320, 240]);
});
