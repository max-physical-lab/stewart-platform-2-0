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
const { cmd } = await import('../web/control/proto/cmd.js');

const ev = (x, y) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false });
const noop = () => {};
// (log: every send, say, ui and refusal, in order: what the page drew or sent after a refusal is read from it)
const logHud = (log) => ({ ring: noop, arrow: noop, twist: noop, ripple: noop, say: (t) => log.push(["say", t]), clearSay: () => log.push(["clearSay"]), result: noop, hover: noop });

// a hand on the plate's centre (xy: the press's point on the plate), its stream's cap: capFor() (may change between moves)
function rig({ xy = [0, 0], capFor = () => 10, cancelOnFail = true, kind = "hit" } = {}) {
  const sent = [], failures = [], log = [];
  let claimed = null, gesture = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use: noop };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const picker = { pick: () => ({ key: 'plate', P: P0, xy }), flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }),
    plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate() { return this; }, toArray: () => [0, 0, 1] }) };
  const state = { pct: 100, kind, lift: false, dir: 0, twist: 1 };
  const caps = () => ({ stream: { force: capFor(), torque: 1, ball: 10, base: 1 }, hit: { force: 10, torque: 1, ball: 10, base: 1 } });
  gesture = attachGesture({}, loads, logHud(log), picker, router, { send: (m) => { sent.push(m); log.push(["send"]); }, enabled: () => true, caps, state: () => state,
    set: noop, windS: () => 2, ui: (s) => log.push(["ui", s?.phase]), failed: (msg) => { failures.push(msg); log.push(["fail"]); if (cancelOnFail) gesture.cancel(); } });
  return { sent, failures, log, hand: () => claimed };
}
// the log after the first refusal: nothing the page draws or sends
const afterFail = (log) => log.slice(log.findIndex((e) => e[0] === "fail") + 1);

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

// the press's clock: performance.now() moves by hand, so a stream is flushed in its move (no timer)
test('a drag stream the row refuses inside the move ends the press there: no live line, drag phase or send follows the refusal', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  let cap = 10;
  const r = rig({ capFor: () => cap });
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0)); // the start and its first stream: sent
  assert.equal(r.failures.length, 0);
  cap = NaN; // the next level is NaN: its stream is refused synchronously
  now += 100;
  assert.doesNotThrow(() => h.move(ev(60, 0)));
  assert.equal(r.failures.length, 1);
  const tail = afterFail(r.log);
  assert.deepEqual(tail.filter((e) => e[0] === "say" || (e[0] === "ui" && e[1] === "drag")), [], "no live line or drag phase after the refusal");
  assert.ok(tail.filter((e) => e[0] === "send").length <= 1 && (tail.length === 0 || JSON.stringify(r.sent.at(-1)).includes("\"end\":true")), "after the refusal only the stream end (the host had a stream open) is sent");
});

test('a Hold release whose end the row refuses sends no hold: the refusal ended the press', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const real = cmd.build;
  t.mock.method(cmd, 'build', (verb, action, body) => { if (body?.end) throw new Error("the end is refused"); return real.call(cmd, verb, action, body); });
  const r = rig({ kind: "hold" });
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0)); // the start: streaming
  now += 100; h.move(ev(60, 0)); // a level held: p.last set
  assert.equal(r.failures.length, 0);
  now += 100;
  assert.doesNotThrow(() => h.up(ev(60, 0)));
  assert.equal(r.failures.length, 1, "the end's refusal");
  assert.deepEqual(afterFail(r.log).filter((e) => e[0] === "send"), [], "no hold sent after the refusal");
});
