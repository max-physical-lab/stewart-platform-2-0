// web/control/panels/livecam.js on happy-dom: a real machine's Camera panel picture. The hub's stream is held only while shown, a refused
// stream says why from the hub's status and is asked for again on policy's delay, and the box never turns into the model's view.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { liveCam } = await import('../web/control/panels/livecam.js');
const { policy } = await import('../web/control/policy.js');

const STREAM = '/api/camera/stream';
const tick = () => new Promise((r) => setImmediate(r)); // lets the status ask resolve

// fetch answers the hub's status with the given camera word; setTimeout is recorded, not run
function rig(camera) {
  const asked = [], timers = [];
  globalThis.fetch = async (url) => { asked.push(url); if (camera === 'throw') throw new Error('offline'); return { json: async () => ({ camera }) }; };
  globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  globalThis.clearTimeout = (id) => { if (timers[id - 1]) timers[id - 1].fn = null; };
  return { asked, timers };
}
const fail = (cam) => cam.node.querySelector('img').dispatchEvent(new window.Event('error'));
const src = (cam) => cam.node.querySelector('img').getAttribute('src');
const note = (cam) => cam.node.querySelector('.livecam-note').textContent;

test('the stream is open only while shown', () => {
  rig('ok');
  const cam = liveCam();
  assert.equal(src(cam), null, 'built shut: no client taken before the panel is seen');
  cam.show(true);
  assert.equal(src(cam), STREAM);
  cam.show(false);
  assert.equal(src(cam), null, 'shut: the proxy slot is released');
  assert.equal(cam.node.querySelector('canvas'), null, 'the box holds the camera picture, never the model view');
});

test('a refused stream says why, asks again after policy.camera.retry, and recovers', async () => {
  const { asked, timers } = rig('down');
  const cam = liveCam();
  cam.show(true);
  fail(cam);
  await tick();
  assert.deepEqual(asked, ['/api/camera/status']);
  assert.match(note(cam), /camd is not running/);
  assert.ok(cam.node.classList.contains('off'));
  assert.equal(src(cam), null, 'no stale picture over the words');
  assert.equal(timers.at(-1).ms, policy.camera.retry);
  timers.at(-1).fn();
  assert.equal(src(cam), STREAM, 'asked for again');
  assert.equal(note(cam), '');
  assert.ok(!cam.node.classList.contains('off'));
});

test('each status word has its own line; an unreachable hub says so', async () => {
  for (const [camera, re] of [['dead', /cannot read the device/], ['ok', /every stream slot/], ['throw', /hub did not answer/]]) {
    rig(camera);
    const cam = liveCam();
    cam.show(true);
    fail(cam);
    await tick();
    assert.match(note(cam), re, camera);
  }
});

test('a failure after the panel was shut is not retried', async () => {
  const { timers } = rig('down');
  const cam = liveCam();
  cam.show(true);
  fail(cam);
  cam.show(false); // shut while the status is asked
  await tick();
  assert.equal(timers.length, 0);
  assert.equal(src(cam), null);
  assert.equal(note(cam), '');
});
