// The control page's line to the host (web/control/link.js): a line that dies
// without closing (WiFi gone, a laptop asleep) is dropped and redialled once
// no message has come for a while, unless the session is paused (no frames).
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';
import { cmd } from '../web/control/proto/cmd.js';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';
useVerbRows();

let t = 0;
const sockets = [];
class FakeSocket {
  constructor(url) { this.url = url; this.readyState = 0; this.closed = false; sockets.push(this); }
  open() { this.readyState = 1; this.onopen?.(); }
  say(m) { this.onmessage?.({ data: JSON.stringify(m) }); }
  close() { this.closed = true; this.readyState = 2; }
  send() {}
}
globalThis.WebSocket = FakeSocket;
globalThis.location = { protocol: 'http:', host: 'twin' };
globalThis.document = { hidden: true, addEventListener() {} };
globalThis.requestAnimationFrame = () => 0;
const { makeLink } = await import('../web/control/link.js');

test('silence while the session runs drops the line and dials anew; before the hello or paused, silence is expected', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  try {
    const downs = [];
    makeLink({ onDown: (m) => downs.push(m), now: () => t });
    const a = sockets.at(-1);
    a.open();
    t += 30000;
    mock.timers.tick(30000); // the server builds the session before its hello: seconds, not a dead line
    assert.equal(downs.length, 0);
    a.say({ type: 'hello' });
    for (let k = 0; k < 6; k++) { t += 500; mock.timers.tick(500); a.say({ type: 'frame', host: {}, paused: false }); }
    assert.equal(downs.length, 0); // frames coming: alive
    t += 5000;
    mock.timers.tick(5000); // silent past SILENT_MS, never closed (the network is gone)
    assert.deepEqual(downs, ['the host went away — reconnecting…']);
    assert.ok(a.closed);
    mock.timers.tick(1000); // RETRY_MS: a new line
    const b = sockets.at(-1);
    assert.notEqual(b, a);
    a.onclose?.(); // the dead one's close, late: not a second loss
    assert.equal(downs.length, 1);
    b.open();
    b.say({ type: 'frame', host: {}, paused: true }); // the frame a pause parks on: none until Resume
    t += 60000;
    mock.timers.tick(60000);
    assert.equal(downs.length, 1); // paused: silence is not a dead line
  } finally {
    mock.timers.reset();
  }
});

// ---- the page visible: frames through the playout queue (a burst of 100: the last ~15 are due a moment later) ----
const raf = [];
function visible() {
  document.hidden = false;
  globalThis.requestAnimationFrame = (cb) => raf.push(cb);
}
const burst = (s, n = 100) => { for (let i = 0; i < n; i++) s.say({ type: 'frame', w: i / 60, i, host: {}, paused: false }); };

test('a line that never was up says there is no host; one that was says it is reconnecting, on every failed redial', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  try {
    const downs = [];
    makeLink({ onDown: (m) => downs.push(m), now: () => t });
    const a = sockets.at(-1);
    a.onclose(); // refused before it opened
    assert.match(downs.at(-1), /^no host at this address/);
    mock.timers.tick(1000);
    const b = sockets.at(-1);
    b.open();
    b.onclose();
    assert.match(downs.at(-1), /reconnecting/);
    mock.timers.tick(1000);
    sockets.at(-1).onclose(); // the redial fails: it was up once, so the host is not "not running"
    assert.match(downs.at(-1), /reconnecting/);
    mock.timers.tick(1000);
    sockets.at(-1).onclose();
    assert.match(downs.at(-1), /reconnecting/);
    assert.equal(downs.length, 4);
  } finally {
    mock.timers.reset();
  }
});

test('a line lost hands on the frames it had sent before it reports it; a handler that throws costs one message', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  visible();
  const log = console.error;
  console.error = () => {};
  try {
    const events = [];
    makeLink({ onFrame: (f) => { events.push(f.i); if (f.i === 3) throw new Error('a panel broke'); },
      onDown: () => events.push('down'), onRefused: (r) => events.push(`refused ${r.re}`), now: () => t });
    const a = sockets.at(-1);
    a.open();
    a.say({ type: 'hello' });
    burst(a);
    raf.splice(0).forEach((cb) => cb(0)); // one animation frame: the frames due now (all but the last ~15)
    assert.ok(events.includes(4) && events.includes(50), 'the frames after the one that threw were handed on');
    assert.ok(events.length < 100, `${events.length} shown: the rest is held`);
    assert.ok(raf.length > 0, 'the held frames are checked again at the next animation frame');
    a.say({ type: 'refused', re: 'mode', message: 'no' }); // behind the held frames
    assert.ok(!events.includes('refused mode'), 'a refusal waits behind the frames before it');
    a.onclose(); // the line dies
    assert.deepEqual(events.slice(-2), ['refused mode', 'down']);
    assert.equal(events.filter((e) => typeof e === 'number').length, 100, 'every frame shown before the page says offline');
  } finally {
    console.error = log;
    mock.timers.reset();
    document.hidden = true;
  }
});

test('the host\'s messages reach their handlers (hidden tab: as they come); send is refused while down, JSON while up', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  try {
    const got = [], sent = [];
    const push = (k) => (m) => got.push([k, m.type ?? m]);
    const link = makeLink({ onHello: push('hello'), onFrame: push('frame'), onPlan: push('plan'), onRanges: push('ranges'),
      onRefused: (m) => { inflight.refuse(m.re, m.action, {}, m.ask); got.push(['refused', m.message ?? m.type]); }, // the page wires a refusal to the store (refusals.js)
      onError: push('error'), onWarming: push('warming'),
      onThrow: (t) => got.push(['throw', t]), onPreview: (t) => got.push(['preview', t]), now: () => t });
    const a = sockets.at(-1);
    cmd.run(link.send, 'sim', 'pause', { on: true });
    assert.match(got.at(-1)[1], /not connected to the host/); // down: not sent
    a.open();
    a.send = (s) => sent.push(JSON.parse(s));
    cmd.run(link.send, 'sim', 'pause', { on: true });
    link.send({ type: 'mode', mode: 'idle' });
    assert.deepEqual(sent.map(({ ask: _ask, ...m }) => m), [{ type: 'sim', action: 'pause', on: true }, { type: 'mode', mode: 'idle' }]); // ask: web/control/proto/cmd.js (checked by the stale-refusal tests)
    for (const m of [{ type: 'warming' }, { type: 'hello' }, { type: 'frame', sim: {} }, { type: 'planned' }, { type: 'ranges' },
      { type: 'refused' }, { type: 'error' }, { type: 'throw', throw: 1 }, { type: 'preview', throw: 2 }]) a.say(m);
    assert.deepEqual(got.slice(1).map(([k]) => k), ['warming', 'hello', 'frame', 'plan', 'ranges', 'refused', 'error', 'throw', 'preview']);
    assert.deepEqual(got.at(-2), ['throw', 1]); // the throw's payload, not the envelope
    assert.deepEqual(got.at(-1), ['preview', 2]);
    assert.ok(link.up());
  } finally {
    mock.timers.reset();
  }
});

test('a trial\'s end and a recording\'s write reach their handlers, each message once, in its own order', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] }); // makeLink's watchdog interval would keep the process alive
  try {
    const got = [];
    makeLink({ onTrial: (t) => got.push(`trial ${t.stage} ${t.ok}`), onRecorded: (r) => got.push(`recorded ${r.name}`), now: () => t });
    const a = sockets.at(-1);
    a.open();
    a.say({ type: 'trial', stage: 'S1', mode: 'balance', ended: 'done', ok: true, run: 'r1' });
    a.say({ type: 'recorded', name: 'rec1', path: '/x', samples: 3, ended: 'done' });
    assert.deepEqual(got, ['trial S1 true', 'recorded rec1']);
  } finally {
    mock.timers.reset();
  }
});
