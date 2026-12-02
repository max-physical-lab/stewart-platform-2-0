// A hand's press whose message the row refuses (a NaN point or a NaN level): the press's refusal goes to the card (ctx.failed, which
// cancels the gesture as view.js does), no throw leaves a pointer handler, and nothing is sent after the refusal: not a move's stream,
// not the beat's repeat (gesture.js: startDrag, stopStream).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows(); // the page's rows: a message is built from them
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');

const ev = (x, y) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false });
const noop = () => {};
const hud = { ring: noop, arrow: noop, twist: noop, ripple: noop, say: noop, clearSay: noop, result: noop, hover: noop };

// a hand on the plate's centre (xy: the press's point on the plate), its stream's cap: capFor() (may change between moves)
function rig({ xy = [0, 0], capFor = () => 10, cancelOnFail = true } = {}) {
  const sent = [], failures = [];
  let claimed = null, gesture = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use: noop };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const picker = { pick: () => ({ key: 'plate', P: P0, xy }), flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }),
    plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate() { return this; }, toArray: () => [0, 0, 1] }) };
  const state = { pct: 100, kind: 'hit', lift: false, dir: 0, twist: 1 };
  const caps = () => ({ stream: { force: capFor(), torque: 1, ball: 10, base: 1 }, hit: { force: 10, torque: 1, ball: 10, base: 1 } });
  gesture = attachGesture({}, loads, hud, picker, router, { send: (m) => sent.push(m), enabled: () => true, caps, state: () => state,
    set: noop, windS: () => 2, ui: noop, failed: (msg) => { failures.push(msg); if (cancelOnFail) gesture.cancel(); } });
  return { sent, failures, hand: () => claimed };
}

test('a start the row refuses (a NaN point) is the card’s refusal: no throw out of the move, one refusal, nothing sent after it', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ xy: [NaN, 0] });
  const h = r.hand().claim(ev(0, 0));
  assert.doesNotThrow(() => h.move(ev(50, 0)));
  assert.equal(r.failures.length, 1);
  assert.deepEqual(r.sent, []);
  assert.doesNotThrow(() => { t.mock.timers.tick(1000); h.move(ev(60, 0)); h.up(ev(60, 0)); });
  assert.equal(r.failures.length, 1, 'no further refusal after the gesture is over');
  assert.deepEqual(r.sent, []);
});

test('a stream the row refuses (a NaN level) stops the press: advancing 1000 ms sends and refuses nothing more', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let cap = 10;
  const r = rig({ capFor: () => cap });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0)); // the start: sent
  assert.equal(r.sent[0].action, 'disturb', 'the start is sent');
  cap = NaN; // the next level is NaN: the stream is refused
  assert.doesNotThrow(() => { h.move(ev(60, 0)); t.mock.timers.tick(40); }); // the stream is flushed at its SEND_MS slot
  assert.equal(r.failures.length, 1);
  const before = r.sent.length;
  t.mock.timers.tick(1000);
  assert.equal(r.failures.length, 1, 'the beat is stopped with the press: no repeat refusal');
  assert.equal(r.sent.length, before, 'no stream goes out after the refusal');
});

test('a refused start ends the press even where the card does not cancel it: no stream follows the refusal', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ xy: [NaN, 0], cancelOnFail: false });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  assert.equal(r.failures.length, 1);
  assert.doesNotThrow(() => { h.move(ev(70, 0)); h.up(ev(70, 0)); t.mock.timers.tick(1000); });
  assert.equal(r.failures.length, 1);
  assert.deepEqual(r.sent, []);
});
