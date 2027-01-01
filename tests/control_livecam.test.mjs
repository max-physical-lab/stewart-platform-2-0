// web/control/panels/livecam.js on happy-dom: a real machine's Camera panel picture. The hub's stream is read frame by frame and held only
// while shown; a stream that is refused, ends or stalls says why from the hub's status and is asked for again on policy's delay; the
// box never turns into the model's view and never sits on a last frame as if it were live.
import assert from 'node:assert/strict';
import test, { afterEach } from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
globalThis.MutationObserver ??= class { observe() {} }; // hwc's token() watches the theme
const drawn = [];
const proto = document.createElement('canvas').constructor.prototype;
proto.getContext = function getContext() { return new Proxy({}, { get: (_, k) => (k === 'drawImage' ? (...a) => drawn.push(a) : () => {}), set: () => true }); };
const { liveCam } = await import('hwc/control/panels/livecam.js');
const { policy } = await import('hwc/control/policy.js');

const enc = new TextEncoder();
const part = (payload) => { // one multipart part as camd writes it (vision/camd_http.py)
  const head = enc.encode(`--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${payload.length}\r\n\r\n`);
  return Uint8Array.from([...head, ...payload, 13, 10]);
};
const tick = () => new Promise((r) => setImmediate(r));
const closed = []; // the decoded pictures that were closed (an ImageBitmap holds memory until it is)
const decode = async (blob) => { const pic = { blob, close() { closed.push(pic); } }; return pic; };

// the hub: /api/camera/stream answers per `stream` (a status code, or 'live' for a body the test feeds), /api/camera/status says `camera`:
// ok is 200; camd down is the hub's 503 {"camera":"down"} and camd dead is camd's 503 {"camera":"dead"} passed through (host/camera/camproxy.py,
// vision/camd_http.py), so down/dead arrive as a non-2xx answer carrying the diagnosis.
// setTimeout is recorded, not run: the test fires the timers it means to.
function hub({ stream = 'live', camera = 'ok' } = {}) {
  const h = { asked: [], timers: [], signal: null, push: null, end: null };
  globalThis.fetch = async (url, init) => {
    h.asked.push(url);
    if (url === '/api/camera/status') { if (camera === 'throw') throw new Error('offline'); if (camera === 'hang') return new Promise(() => {}); const ok = camera === 'ok'; return { ok, status: ok ? 200 : 503, json: async () => (camera === 'down' ? { camera, msg: 'camd is not answering' } : { camera }) }; }
    if (stream !== 'live') return { ok: false, status: stream, body: null };
    h.signal = init.signal;
    const body = new ReadableStream({ start(c) {
      h.push = (bytes) => c.enqueue(bytes); h.end = () => c.close();
      init.signal.addEventListener('abort', () => c.error(new DOMException('aborted', 'AbortError')));
    } });
    return { ok: true, status: 200, body };
  };
  globalThis.setTimeout = (fn, ms) => { h.timers.push({ fn, ms }); return h.timers.length; };
  globalThis.clearTimeout = (id) => { if (h.timers[id - 1]) h.timers[id - 1].fn = null; };
  h.fire = (ms) => { const t = [...h.timers].reverse().find((x) => x.ms === ms && x.fn); const f = t.fn; t.fn = null; f(); };
  return h;
}
const realTimers = { setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout, fetch: globalThis.fetch };
afterEach(() => Object.assign(globalThis, realTimers)); // the recorded timers and the fake hub do not outlive their test
const note = (cam) => cam.node.querySelector('.livecam-note').textContent;
const off = (cam) => cam.node.classList.contains('off');

test('frames are drawn as they arrive, split by Content-Length, even across chunk edges, and each decoded picture is closed', async () => {
  const h = hub();
  const cam = liveCam({ size: [640, 480], decode });
  drawn.length = 0;
  closed.length = 0;
  cam.show(true);
  await tick();
  const a = part([1, 2, 3]), b = part([4, 5, 6, 7]), both = Uint8Array.from([...a, ...b]);
  h.push(both.slice(0, 10)); // a chunk ends inside the header
  await tick();
  assert.equal(drawn.length, 0);
  const mid = a.length + b.length - 4; // two bytes into the second payload
  h.push(both.slice(10, mid)); // the first part whole, the second cut inside its payload
  await tick();
  assert.equal(drawn.length, 1, 'a part cut inside its payload is waited for, not drawn short');
  h.push(both.slice(mid));
  await tick();
  assert.equal(drawn.length, 2);
  assert.deepEqual([...new Uint8Array(await drawn[0][0].blob.arrayBuffer())], [1, 2, 3], 'the picture drawn is the decoded payload');
  assert.deepEqual([...new Uint8Array(await drawn[1][0].blob.arrayBuffer())], [4, 5, 6, 7]);
  assert.equal(closed.length, 2, 'every decoded picture is closed');
  assert.ok(!off(cam));
  assert.equal(cam.node.querySelector('img'), null, 'a canvas, not an <img> that would sit on a last frame');
});

test('no picture is shown before a frame has come, nor after the panel was shut and opened again', async () => {
  const h = hub();
  const cam = liveCam({ size: [640, 480], decode });
  assert.ok(off(cam), 'built: nothing to show');
  cam.show(true);
  await tick();
  assert.ok(off(cam));
  assert.equal(note(cam), 'Connecting…');
  h.push(part([1]));
  await tick();
  assert.ok(!off(cam));
  cam.show(false);
  assert.ok(off(cam), 'shut: the last frame is not left on show');
  cam.show(true);
  await tick();
  assert.ok(off(cam), 'opened again: the old frame is not shown while the new stream connects');
});

test('a frame that was being decoded when the panel was shut is not drawn', async () => {
  const h = hub();
  let release = null;
  const slow = () => new Promise((resolve) => { release = () => resolve({ close() {} }); });
  const cam = liveCam({ size: [640, 480], decode: slow });
  cam.show(true);
  await tick();
  drawn.length = 0;
  h.push(part([1]));
  await tick();
  cam.show(false); // the decode is still pending
  release();
  await tick();
  assert.equal(drawn.length, 0, 'the old frame does not come back after a shut');
  assert.ok(off(cam));
});

test('every frame re-arms the stall watch: a healthy stream is not cut after policy.camera.stall', async () => {
  const h = hub();
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  h.push(Uint8Array.from([...part([1]), ...part([2])]));
  await tick();
  const watches = h.timers.filter((t) => t.ms === policy.camera.stall);
  assert.equal(watches.length, 3, 'one at connect, one per frame');
  assert.deepEqual(watches.map((t) => t.fn !== null), [false, false, true], 'only the newest is armed');
});

test('a stream that cannot be read is let go, not left holding a slot', async () => {
  for (const how of ['no Content-Length', 'decode fails', 'no header at all']) {
    const h = hub();
    const cam = liveCam({ size: [640, 480], decode: how === 'decode fails' ? async () => { throw new Error('bad jpeg'); } : decode });
    cam.show(true);
    await tick();
    h.push(how === 'decode fails' ? part([1]) : how === 'no header at all' ? new Uint8Array(2048).fill(65) : enc.encode('--frame\r\nContent-Type: image/jpeg\r\n\r\n'));
    await tick();
    assert.ok(h.signal.aborted, how);
    assert.ok(off(cam), how);
  }
});

test('shut: the stream is aborted (the proxy slot freed) and nothing is retried', async () => {
  const h = hub();
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  cam.show(false);
  await tick();
  assert.ok(h.signal.aborted);
  assert.equal(h.asked.filter((u) => u === '/api/camera/status').length, 0, 'a shut stream is not a failure');
  assert.ok(off(cam));
  assert.equal(note(cam), '');
});

test('a refused stream says why, asks again after policy.camera.retry, and recovers', async () => {
  const h = hub({ stream: 503, camera: 'down' });
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  assert.equal(note(cam), 'Camera offline');
  assert.ok(off(cam));
  assert.equal(h.timers.at(-1).ms, policy.camera.retry);
  const before = h.asked.filter((u) => u === '/api/camera/stream').length;
  h.fire(policy.camera.retry);
  await tick();
  assert.equal(h.asked.filter((u) => u === '/api/camera/stream').length, before + 1, 'asked for again');
});

test('the words: offline when camd is down or the hub does not answer, busy when another tab holds the stream', async () => {
  for (const [camera, words] of [['dead', 'Camera offline'], ['ok', 'Camera open in another tab'], ['throw', 'Camera offline']]) {
    hub({ stream: 503, camera });
    const cam = liveCam({ size: [640, 480], decode });
    cam.show(true);
    await tick();
    assert.equal(note(cam), words, camera);
  }
});

test('a stream that ends, or sends no frame for policy.camera.stall, leaves the words, not the last frame', async () => {
  for (const how of ['end', 'stall']) {
    const h = hub();
    const cam = liveCam({ size: [640, 480], decode });
    cam.show(true);
    await tick();
    h.push(part([9, 9]));
    await tick();
    assert.ok(!off(cam), how);
    if (how === 'end') h.end(); else h.fire(policy.camera.stall);
    await tick();
    assert.ok(off(cam), `${how}: the picture is hidden`);
    assert.equal(note(cam), 'Camera offline', how);
    assert.equal(h.timers.at(-1).ms, policy.camera.retry, how);
  }
});

test('a failure of a stream that was shut and opened again does not touch the new one', async () => {
  const h = hub({ stream: 503, camera: 'down' });
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  cam.show(false);
  cam.show(true); // the first stream's refusal and status are still in flight
  await tick();
  const retries = h.timers.filter((t) => t.ms === policy.camera.retry && t.fn);
  assert.equal(retries.length, 1, 'one retry timer: the live stream\'s, not the shut one\'s too');
});

test('a failure after the panel was shut is not retried', async () => {
  const h = hub({ stream: 503, camera: 'down' });
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  cam.show(false); // shut while the stream and the status are asked
  await tick();
  assert.equal(h.timers.filter((t) => t.ms === policy.camera.retry && t.fn).length, 0);
  assert.equal(note(cam), '');
});

test('a status that never answers does not end the retries', async () => {
  const h = hub({ stream: 503, camera: 'hang' });
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  assert.equal(note(cam), 'Connecting…');
  const before = h.asked.filter((u) => u === '/api/camera/stream').length;
  h.fire(policy.camera.retry);
  await tick();
  assert.equal(h.asked.filter((u) => u === '/api/camera/stream').length, before + 1, 'asked for again though the status is still pending');
});

test('shut while the retry is waiting: the retry does not fire', async () => {
  const h = hub({ stream: 503, camera: 'down' });
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  assert.equal(h.timers.filter((t) => t.ms === policy.camera.retry && t.fn).length, 1, 'a retry is waiting');
  cam.show(false);
  assert.equal(h.timers.filter((t) => t.ms === policy.camera.retry && t.fn).length, 0, 'the shut cleared it');
  assert.equal(note(cam), '');
});

test('a frame decoded for a stream that was shut and opened again is not drawn on the new one', async () => {
  const h = hub();
  const pending = [];
  const slow = (blob) => new Promise((resolve) => { const pic = { blob, close() {} }; pending.push(() => resolve(pic)); });
  const cam = liveCam({ size: [640, 480], decode: slow });
  cam.show(true);
  await tick();
  drawn.length = 0;
  h.push(part([1]));
  await tick();
  cam.show(false);
  cam.show(true); // a new stream; the old frame is still being decoded
  await tick();
  pending[0]();
  await tick();
  assert.equal(drawn.length, 0, 'the old stream\'s frame is not drawn');
  assert.ok(off(cam));
});

test('the frame is drawn at the canvas size, and the connecting note is gone once a frame is shown', async () => {
  const h = hub();
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  assert.equal(note(cam), 'Connecting…');
  drawn.length = 0;
  h.push(part([1]));
  await tick();
  assert.equal(drawn.length, 1);
  assert.deepEqual(drawn[0].slice(1), [0, 0, 640, 480], 'the whole 640x480 canvas, no offset');
  assert.equal(note(cam), '', 'no words left over the live picture');
});

test('show(true) again on a live stream asks for nothing and keeps the picture', async () => {
  const h = hub();
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick();
  h.push(part([1]));
  await tick();
  cam.show(true);
  cam.show(true);
  await tick();
  assert.equal(h.asked.filter((u) => u === '/api/camera/stream').length, 1, 'one request');
  assert.ok(!off(cam), 'the picture stays');
  assert.ok(!h.signal.aborted);
});

test('the status of an old failed stream, arriving late, does not touch the new stream\'s picture', async () => {
  const h = hub({ stream: 503, camera: 'ok' });
  let answer = null, streams = 0;
  const first = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url === '/api/camera/status') return new Promise((resolve) => { answer = () => resolve({ ok: false, status: 503, json: async () => ({ camera: 'down', msg: 'camd is not answering' }) }); });
    if (++streams === 1) return first(url, init); // the first ask is refused
    return { ok: true, status: 200, body: new ReadableStream({ start(c) { h.push = (b) => c.enqueue(b); init.signal.addEventListener('abort', () => c.error(new DOMException('aborted', 'AbortError'))); } }) };
  };
  const cam = liveCam({ size: [640, 480], decode });
  cam.show(true);
  await tick(); // refused; its status is pending
  cam.show(false);
  cam.show(true); // a new stream, live
  await tick();
  h.push(part([1]));
  await tick();
  assert.ok(!off(cam), 'the new stream shows its picture');
  answer(); // the old stream's status arrives now
  await tick();
  assert.ok(!off(cam), 'the old words did not cover the live picture');
  assert.equal(note(cam), '');
});

test('overlay draws the live ball sighting on the stacked overlay canvas and clears on null', () => {
  const ops = [];
  const orig = proto.getContext;
  proto.getContext = function getContext() {
    return new Proxy({}, { get: (_, k) => (...a) => ops.push([k, ...a]), set: () => true });
  };
  try {
    const cam = liveCam({ size: [640, 480], decode });
    ops.length = 0;
    cam.overlay({ ok: true, pos: [12.3, -4.5], px: [640, 480], d_px: 40, cam_size: [1280, 960] });
    assert.ok(ops.some(([k]) => k === 'clearRect'));
    const ell = ops.find(([k]) => k === 'ellipse');
    assert.ok(ell, 'draws detection ellipse');
    assert.equal(ell[1], 320);
    assert.equal(ell[2], 240);
    const txt = ops.find(([k]) => k === 'fillText');
    assert.ok(txt && txt[1].includes('12.3') && txt[1].includes('-4.5'));
    ops.length = 0;
    cam.overlay(null);
    assert.ok(ops.some(([k]) => k === 'clearRect'));
    assert.ok(!ops.some(([k]) => k === 'ellipse'));
  } finally {
    proto.getContext = orig;
  }
});
