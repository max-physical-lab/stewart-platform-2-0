// The desk's teardown (web/control/win/desk.js dispose): every listener it adds is removed (the narrow view's `change` too), and a
// font load that finishes after the teardown does not lay the desk out again. Counted, not timed: each listener is added and removed
// through a stub that keeps the count, and the relayout is counted through policy.after (the desk's one scheduling call).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const listeners = new Map(); // "target|type" -> the live listener count
const count = (who, type, d) => listeners.set(`${who}|${type}`, (listeners.get(`${who}|${type}`) ?? 0) + d);
const live = (who) => [...listeners].filter(([k, v]) => k.startsWith(`${who}|`) && v > 0).map(([k, v]) => `${k}=${v}`);
const mqListeners = (who) => ({ matches: false, addEventListener(t, f) { count(who, t, 1); }, removeEventListener(t, f) { count(who, t, -1); } });
const mq = mqListeners('mq');
Object.assign(globalThis, { ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  window: { innerWidth: 1280, innerHeight: 800, matchMedia: () => mq,
    addEventListener(t) { count('window', t, 1); }, removeEventListener(t) { count('window', t, -1); } },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} } });

const { makeDesk } = await import('hwc/control/win/desk.js');
const { PLAN, registry } = await import('../web/control/plan.js');

// the fonts: a load that the test finishes by hand
let finishFonts = () => {};
document.fonts = { ready: new Promise((res) => { finishFonts = res; }) };

test('dispose removes every listener the desk added (window resize, the phone and the narrow view), and the late font relayout is dropped', async () => {
  const desk = makeDesk({ plan: PLAN, registry, key: 'test.desk.dispose' });
  const scheduled = []; // the relayouts the desk schedules (policy.after is one setTimeout: counted on the global)
  const realTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms, ...rest) => { scheduled.push(ms); return realTimeout(fn, ms, ...rest); };
  try {
    desk.ready(); // adds the listeners; the first pass; the fonts' relayout waits for the load
    const before = live('window').length + live('mq').length;
    assert.ok(before > 0, 'the desk listens: its resize and its view changes');
    assert.ok(live('mq').some((x) => x.includes('change=')), 'the narrow view\'s change is one of them');
    desk.dispose();
    assert.deepEqual(live('mq'), [], 'every media-query listener is removed on dispose (narrow included)');
    assert.deepEqual(live('window'), [], 'the window listeners are removed on dispose');
    const n = scheduled.length;
    finishFonts();
    await Promise.resolve(); await Promise.resolve();
    assert.equal(scheduled.length, n, 'a font load after the teardown schedules no relayout');
  } finally {
    globalThis.setTimeout = realTimeout;
  }
});
