// The control page's line to the host (web/control/link.js): a line that dies
// without closing (WiFi gone, a laptop asleep) is dropped and redialled once
// no message has come for a while, unless the session is paused (no frames); what the host says goes
// to its handler, frames at the host's pace; what the page says goes out, or is refused when the line is down.
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';

let t = 0;
const sockets = [];
class FakeSocket {
  constructor(url) { this.url = url; this.readyState = 0; this.closed = false; this.sent = []; sockets.push(this); }
  open() { this.readyState = 1; this.onopen?.(); }
  say(m) { this.onmessage?.({ data: JSON.stringify(m) }); }
  close() { this.closed = true; this.readyState = 2; }
  send(m) { this.sent.push(JSON.parse(m)); }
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
    for (let k = 0; k < 6; k++) { t += 500; mock.timers.tick(500); a.say({ type: 'frame', host: {}, sim: { paused: false } }); }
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
    b.say({ type: 'frame', host: {}, sim: { paused: true } }); // the frame a pause parks on: none until Resume
    t += 60000;
    mock.timers.tick(60000);
    assert.equal(downs.length, 1); // paused: silence is not a dead line
  } finally {
    mock.timers.reset();
  }
});

// A line on mock timers (its watchdog is a setInterval): fn(dial) with dial(handlers) -> {link, sock, got}, got the
// handlers' calls in order, [name, message].
function withLine(fn) {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const raf = [];
  globalThis.requestAnimationFrame = (f) => raf.push(f);
  globalThis.document.hidden = true;
  try {
    const dial = (extra = {}) => {
      const got = [];
      const on = (name) => (m) => got.push([name, m]);
      const link = makeLink({ onHello: on('hello'), onFrame: on('frame'), onPlan: on('plan'), onRanges: on('ranges'),
        onRefused: on('refused'), onError: on('error'), onDown: on('down'), onOpen: on('open'), onWarming: on('warming'),
        onThrow: on('throw'), onPreview: on('preview'), now: () => t, ...extra });
      return { link, sock: sockets.at(-1), got };
    };
    fn(dial, raf);
  } finally {
    mock.timers.reset();
    globalThis.requestAnimationFrame = () => 0;
    globalThis.document.hidden = true;
  }
}

test('each message of the host reaches its handler; a throw and a preview hand on the throw itself', () => {
  withLine((dial) => {
    const { sock, got } = dial();
    sock.open();
    for (const m of [{ type: 'hello', you: 3 }, { type: 'warming', percent: 10 }, { type: 'planned', T: 1 }, { type: 'ranges' },
      { type: 'refused', re: 'move', message: 'no' }, { type: 'error', message: 'e' },
      { type: 'throw', throw: { id: 1 } }, { type: 'preview', throw: { id: 2 } }]) sock.say(m);
    assert.deepEqual(got.map((g) => g[0]), ['open', 'hello', 'warming', 'plan', 'ranges', 'refused', 'error', 'throw', 'preview']);
    assert.deepEqual(got.at(-2)[1], { id: 1 });
    assert.deepEqual(got.at(-1)[1], { id: 2 });
    assert.deepEqual(got[3][1], { type: 'planned', T: 1 });
  });
});

test('send goes out on a line that is up; down, it is refused to the page that sent it, not queued', () => {
  withLine((dial) => {
    const { link, sock, got } = dial();
    assert.equal(link.up(), false);
    link.send({ type: 'mode', mode: 'move' }); // dialled, not open yet
    assert.deepEqual(got, [['refused', { re: 'mode', message: 'not connected to the host: not sent' }]]);
    sock.open();
    assert.equal(link.up(), true);
    link.send({ type: 'mode', mode: 'move' });
    link.sim('disturb', { kind: 'tap' });
    assert.deepEqual(sock.sent, [{ type: 'mode', mode: 'move' }, { type: 'sim', action: 'disturb', kind: 'tap' }]);
    sock.onclose(); // the host went away
    link.send({ type: 'stream', pose: [0, 0, 0, 0, 0, 0] });
    assert.equal(sock.sent.length, 2);
    assert.equal(got.at(-1)[0], 'refused');
  });
});

test('a line that closes is redialled after RETRY_MS, and says whether it was ever up', () => {
  withLine((dial) => {
    const { link, sock, got } = dial();
    sock.onclose(); // never opened
    assert.deepEqual(got, [['down', 'no host at this address — is `npm run serve` running?']]);
    assert.equal(sockets.at(-1), sock);
    mock.timers.tick(999);
    assert.equal(sockets.at(-1), sock);
    mock.timers.tick(1);
    const next = sockets.at(-1);
    assert.notEqual(next, sock); // dialled again
    next.open();
    next.say({ type: 'hello' });
    next.onclose();
    assert.equal(got.at(-1)[1], 'the host went away — reconnecting…');
    assert.equal(link.up(), false);
    mock.timers.tick(1000);
    assert.notEqual(sockets.at(-1), next);
  });
});

test('frames: as they come in a hidden tab, at the host\'s pace (a tick of the page) in a visible one', () => {
  withLine((dial, raf) => {
    const { sock, got } = dial();
    sock.open();
    sock.say({ type: 'hello' });
    const w = performance.now() / 1000;
    globalThis.document.hidden = true;
    sock.say({ type: 'frame', w, host: {}, sim: {} });
    assert.equal(got.filter((g) => g[0] === 'frame').length, 1); // no animation frames in a hidden tab
    globalThis.document.hidden = false;
    sock.say({ type: 'frame', w: w + 0.0167, host: {}, sim: {} });
    assert.equal(got.filter((g) => g[0] === 'frame').length, 1); // held for the playout
    assert.equal(raf.length, 1);
    mock.timers.tick(0);
    raf.shift()(performance.now());
    assert.equal(got.filter((g) => g[0] === 'frame').length, 2);
  });
});

test('A39: a plan or a refusal does not overtake the frames the playout still holds', { todo: 'audit A39 (B6)' }, () => {
  withLine((dial, raf) => {
    const { sock, got } = dial();
    sock.open();
    sock.say({ type: 'hello' });
    globalThis.document.hidden = false;
    sock.say({ type: 'frame', w: performance.now() / 1000, host: {}, sim: {} }); // held until the page's next tick
    sock.say({ type: 'planned', T: 1 });
    raf.shift()?.(performance.now() + 50);
    const order = got.map((g) => g[0]).filter((n) => n === 'frame' || n === 'plan');
    assert.deepEqual(order, ['frame', 'plan']);
  });
});
