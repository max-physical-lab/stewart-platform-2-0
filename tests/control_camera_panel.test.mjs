// web/control/panels/camera.js on happy-dom: the Camera panel's picture follows the machine's kind. A real machine shows the camera's own
// stream (livecam.js) and never builds the model view; the sim and the emulator, which have no camera, show the model's view (eyeview.js).
// Either way the picture is drawn or held only while the panel is open and on screen.
import assert from 'node:assert/strict';
import test, { afterEach } from 'node:test';
import * as THREE from 'three';
import { install } from 'hwc/test-dom.mjs';

install();
const proto = document.createElement('canvas').constructor.prototype;
proto.getContext = function getContext() { return new Proxy({}, { get: (_, k) => (k === 'canvas' ? this : () => {}), set: () => true }); };
globalThis.ResizeObserver = class { observe() {} };
globalThis.MutationObserver = class { observe() {} };
window.matchMedia ??= () => ({ matches: false, addEventListener() {} });
let seen = null; // the panel's IntersectionObserver callback and its target
globalThis.IntersectionObserver = class { constructor(fn) { seen = { fn }; } observe(node) { seen.node = node; } unobserve(node) { if (seen.node === node) seen.node = null; } };

const { cameraPanel } = await import('hwc/control/panels/camera.js');

const cam = { model: 'DECXIN', resolution: [320, 240], fov_v_deg: 40, position: [0, -320, 140], up: [0, 0, 1], dir: [0, 0.36, -0.93], right: [1, 0, 0] };
function app() {
  const passes = [];
  const v = { THREE, renderer: { getPixelRatio: () => 1, domElement: { width: 320, height: 240 }, shadowMap: {} },
    scene: { children: [] }, stage: { watchTheme() {}, version: () => 1, shadowStale: () => false }, render() {}, flush() {}, later() {},
    addPass: (fn) => passes.push(fn) };
  return { v, rig: { camera: cam }, parts: { root: { traverse() {} } }, passes };
}
// a desk that keeps the window the panel adds and sizes it at once, as the real desk's add() does (web/control/win/desk.js setSize)
const desks = [];
function desk() {
  const d = { added: null, add(w) { d.added = w; w.sized('m'); return { root: document.createElement('div') }; } };
  desks.push(d);
  return d;
}
// a failed assertion must not leave a stream held: its stall and retry timers would keep the test process alive
afterEach(() => { for (const d of desks.splice(0)) d.added?.sized('c'); });
// the hub: a stream that never sends; the panel's requests and whether the last one is still open are what the test reads
const asked = [];
let signal = null;
globalThis.fetch = async (url, init) => {
  asked.push(url);
  if (url === '/api/camera/status') return { json: async () => ({ camera: 'ok' }) };
  signal = init?.signal ?? null;
  return { ok: true, status: 200, body: new ReadableStream({ start(c) { init?.signal?.addEventListener('abort', () => c.error(new DOMException('aborted', 'AbortError'))); } }) };
};
const held = () => asked.length > 0 && signal && !signal.aborted;
const CAMERA = { model: 'DECXIN', size: [640, 480] };

test('a real machine shows the camera stream and builds no model view', () => {
  const a = app(), d = desk();
  cameraPanel(d, a, 'real', CAMERA);
  assert.equal(a.passes.length, 0, 'no render pass of the scene on the real machine');
  assert.ok(d.added.body[0].classList.contains('livecam-box'));
  assert.deepEqual(asked, [], 'no slot taken before the panel is seen');
  seen.fn([{ isIntersecting: true }]); // a browser's observer reports once on observe()
  assert.deepEqual(asked, ['/api/camera/stream']);
  assert.match(d.added.end[0].textContent, /DECXIN/, 'titled with the camera model');
  d.added.sized('c'); // a stream held open would keep the test process alive
});

test('the sim and the emulator show the model view', () => {
  for (const kind of ['sim', 'emu']) {
    const a = app(), d = desk();
    cameraPanel(d, a, kind, CAMERA);
    assert.equal(a.passes.length, 1, kind);
    assert.equal(d.added.body[0].tagName, 'CANVAS', kind);
  }
});

test('the real stream is held only while the panel is open and on screen', () => {
  const d = desk();
  cameraPanel(d, app(), 'real', CAMERA);
  asked.length = 0;
  seen.fn([{ isIntersecting: true }]);
  assert.ok(held());
  d.added.sized('c');
  assert.ok(!held(), 'collapsed: the slot is freed');
  d.added.sized('m');
  assert.ok(held());
  seen.fn([{ isIntersecting: false }]);
  assert.ok(!held(), 'scrolled away: the slot is freed');
  seen.fn([{ isIntersecting: true }]);
  assert.ok(held());
  assert.equal(seen.node, d.added.body[0], 'the visibility of the picture itself is watched');
  let hidden = true; // a browser tab sent to the background: the observer may say nothing, the document does
  try {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
    document.dispatchEvent(new window.Event('visibilitychange'));
    assert.ok(!held(), 'a hidden tab holds no slot');
    hidden = false;
    document.dispatchEvent(new window.Event('visibilitychange'));
    assert.ok(held(), 'shown again: the stream is asked for again');
  } finally {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); // not left hidden for a later test, whatever failed
  }
});

test('a line moved to another machine shows that machine\'s picture, and the old stream is freed at once', () => {
  const a = app(), d = desk();
  const panel = cameraPanel(d, a, 'sim', CAMERA);
  const box = document.createElement('div');
  box.append(d.added.body[0]);
  const model = box.firstChild;
  assert.equal(model.tagName, 'CANVAS');
  panel.hello('real');
  assert.ok(box.firstChild.classList.contains('livecam-box'), 'the real machine: its camera');
  assert.equal(seen.node, box.firstChild, 'the new picture is the one watched');
  asked.length = 0;
  seen.fn([{ isIntersecting: true }]);
  assert.ok(held());
  panel.hello('emu');
  assert.equal(box.firstChild, model, 'back on a machine with no camera: the same model view, not a second render pass');
  assert.equal(a.passes.length, 1);
  assert.ok(!held(), 'the stream slot is freed when its picture goes');
});
