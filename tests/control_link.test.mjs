// The control page's line to the host (web/control/link.js): a line that dies
// without closing (WiFi gone, a laptop asleep) is dropped and redialled once
// no message has come for a while, unless the session is paused (no frames).
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';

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
