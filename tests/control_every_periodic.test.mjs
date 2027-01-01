// The Disturb gesture's repeating wait on the real policy.every (no injected `every`), under node's fake clock: while a drag streams it
// fires once per timing.gesture.beat. A one-shot every (setTimeout) goes red here. The shared modules' waits: hw-console's own test.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
const { timing } = await import('../web/control/timing.js');
const { attachGesture } = await import('../web/control/disturb/gesture.js');

// the fake clock: node's mock timers, with each fire of a repeating (setInterval) or one-shot (setTimeout) wait logged by its period, so a
// caller's count is what the real policy.every and policy.after scheduled, not what a test injected
function clock(t) {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const fires = { every: [], after: [] };
  const mi = globalThis.setInterval, mt = globalThis.setTimeout;
  globalThis.setInterval = (fn, ms, ...rest) => mi((...a) => { fires.every.push(ms); return fn(...a); }, ms, ...rest);
  globalThis.setTimeout = (fn, ms, ...rest) => mt((...a) => { fires.after.push(ms); return fn(...a); }, ms, ...rest);
  return { fires, tick: (ms) => t.mock.timers.tick(ms), count: (ms) => fires.every.filter((m) => m === ms).length };
}

test('the gesture beat: while a drag streams, one repeat per timing.gesture.beat (200 ms)', (t) => {
  const c = clock(t);
  const sent = [];
  const hud = { ring: () => {}, arrow: () => {}, twist: () => {}, hover: () => {}, say: () => {}, clearSay: () => {} };
  const picker = { pick: () => ({ key: 'plate', P: { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] }, xy: [0, 0] }),
    flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }), plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate() { return this; }, toArray: () => [0, 0, 1] }) };
  const state = { pct: 100, action: 'drag' };
  const caps = () => ({ stream: { force: 10, torque: 1, ball: 10 }, hit: { force: 10, ball: 10 } });
  let claimed = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use: () => {} };
  attachGesture(loads, hud, picker, router, { send: (m) => { sent.push(m); return true; }, enabled: () => true, caps, state: () => state,
    set: () => {}, ui: () => {}, failed: () => {} });
  const ev = (x, y) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false });
  const h = claimed.claim(ev(0, 0));
  h.move(ev(50, 0));
  const streams = () => sent.filter((m) => m.action === 'stream' && m.end !== true).length;
  const before = streams();
  c.tick(1000);
  assert.equal(streams() - before, 5, 'five beats over 1000 ms while the hand rests');
  assert.equal(c.count(timing.gesture.beat), 5);
});
