// web/control/eyeview.js on happy-dom and three: what the camera under the cover shows is pinned by its drawing calls (the
// canvas context is recorded). The view draws the picture and nothing else: no overlay (the host's detection was removed, #188).
import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three';
import { install } from 'hwc/test-dom.mjs';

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

// one shot of the view; returns the drawing calls of that shot
function shot() {
  const r = rig();
  const view = eyeView({ v: r.v, rig: { camera: cam }, parts: r.parts });
  view.canvas.width = 320;
  view.canvas.height = 240;
  calls.length = 0;
  r.pass();
  return { view, calls: calls.splice(0) };
}

test('a shot draws the picture and nothing over it (no overlay, no text)', () => {
  const { calls: c } = shot();
  assert.equal(c.some(([k]) => k === 'arc' || k === 'fillText' || k === 'stroke'), false);
  assert.ok(c.some(([k]) => k === 'drawImage'), 'the picture itself is copied out');
});

test('the picture is copied out of the main canvas whole (the bottom-left rectangle of the drawing buffer) at the canvas size', () => {
  const { calls: c } = shot();
  const img = c.find(([k]) => k === 'drawImage');
  // drawImage(buf, sx, sy, sw, sh, dx, dy, dw, dh): buf height 240, the viewport 320 x 240 at DPR 1
  assert.deepEqual(img.slice(2), [0, 0, 320, 240, 0, 0, 320, 240]);
});

test('an unchanged pose draws nothing the second time', () => {
  const r = rig();
  eyeView({ v: r.v, rig: { camera: cam }, parts: r.parts }).canvas.width = 320;
  r.pass();
  calls.length = 0;
  r.pass();
  assert.equal(calls.filter(([k]) => k === 'drawImage').length, 0, 'an unchanged pose draws nothing');
});
