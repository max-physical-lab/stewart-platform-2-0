// web/control/link.js retarget: the line moves to another machine's hub, and what the old hub's line still held (frames in the playout
// queue, the messages ordered behind them) is dropped, not handed on before the new hub's hello (#408).
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';
import { useVerbRows } from './control_rows.mjs';
import { FakeSocket, sockets } from './control_fakes.mjs';
useVerbRows();

let url = new URL('http://h:8730/control.html');
globalThis.location = new Proxy({}, { get: (_, k) => url[k] });
globalThis.history = { state: null, replaceState(_s, _t, u) { url = new URL(String(u), url); } };
globalThis.WebSocket = FakeSocket;
globalThis.document = { hidden: false, addEventListener() {} }; // visible: frames go through the playout queue
const raf = [];
globalThis.requestAnimationFrame = (cb) => raf.push(cb);
const { makeLink } = await import('../web/control/link.js');

test('retarget drops the frames and messages the old line still held; the new line is shown as usual', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  try {
    const got = [];
    const link = makeLink({ onFrame: (f) => got.push(`frame ${f.i}`), onRefused: (r) => got.push(`refused ${r.re}`), onRuns: () => got.push('runs'),
      onHello: () => got.push('hello'), onDown: (m) => got.push(`down ${m}`), now: () => 0 });
    const a = sockets.at(-1);
    a.open();
    a.say({ type: 'hello' });
    for (let i = 0; i < 100; i++) a.say({ type: 'frame', w: i / 60, i, host: {}, paused: false });
    raf.splice(0).forEach((cb) => cb(0)); // the frames due now are shown; the last ~15 are held
    const shown = got.length;
    assert.ok(shown > 1 && shown < 101, `${shown} shown: the rest is held`);
    a.say({ type: 'refused', re: 'mode', message: 'no' }); // ordered behind the held frames
    a.say({ type: 'runs', runs: [] });
    assert.equal(got.length, shown, 'held behind the frames');
    link.retarget(8731);
    const b = sockets.at(-1);
    assert.notEqual(b, a);
    assert.equal(b.url, 'ws://h:8731/ws?progress=1&role=gui');
    assert.deepEqual(got.slice(shown), ['down switching machine…'], 'nothing of the old line after the old frames shown: no frame, refusal or runs');
    raf.splice(0).forEach((cb) => cb(0));
    assert.equal(got.length, shown + 1, 'and none of it later either');
    b.open();
    b.say({ type: 'hello' });
    for (let i = 0; i < 3; i++) b.say({ type: 'frame', w: 5 + i / 60, i: 1000 + i, host: {}, paused: false });
    raf.splice(0).forEach((cb) => cb(0));
    assert.deepEqual(got.slice(shown + 1, shown + 2), ['hello']);
    assert.ok(got.includes('frame 1000'), 'the new machine\'s frames are shown, on its own host clock');
    assert.ok(!got.some((e) => e === 'refused mode' || e === 'runs'));
  } finally {
    mock.timers.reset();
  }
});
