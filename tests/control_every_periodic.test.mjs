// The real policy.every is periodic (M2): each page caller that starts a repeating wait (the lease renewal, the hub poll, the loader's
// redraw, the calibration poll, the gesture's beat) fires once per its period under node's fake clock, with no injected `every`. The other
// tests inject their own `every` fake, so they never ran the real one; this file does. A one-shot every (setTimeout) goes red here.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.PerformanceObserver ??= class { observe() {} disconnect() {} };
const { policy } = await import('../web/control/policy.js');
const { makeLease } = await import('../web/control/lease.js');
const { hubSwitch } = await import('../web/control/hubswitch.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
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

test('policy.every repeats at its period and policy.clear stops it (the real every, under the fake clock)', (t) => {
  const c = clock(t);
  let n = 0;
  const h = policy.every(() => { n += 1; }, 100);
  c.tick(1000);
  assert.equal(n, 10, 'one fire per 100 ms over 1000 ms');
  policy.clear(h);
  c.tick(1000);
  assert.equal(n, 10, 'cleared: no more fires');
});

test('policy.after runs once (a one-shot wait is not a period)', (t) => {
  const c = clock(t);
  let n = 0;
  policy.after(() => { n += 1; }, 100);
  c.tick(1000);
  assert.equal(n, 1);
});

test('the hub poll: one poll at once, then one per policy.hub.poll (3000 ms)', (t) => {
  const c = clock(t);
  let gets = 0;
  hubSwitch({ get: () => { gets += 1; return new Promise(() => {}); } });
  assert.equal(gets, 1, 'the poll at once');
  c.tick(9000);
  assert.equal(gets, 4, 'three more: at 3000, 6000, 9000 ms');
  assert.equal(c.count(policy.hub.poll), 3);
});

test('the loader redraw: one per policy.loader.poll (500 ms), started when the module loads', async (t) => {
  const c = clock(t);
  // the loader's stage rows and bar: as tests/control_loader.test.mjs builds them (the module reads them at setup)
  const fill = document.createElement('i'), line = document.createElement('span'), list = document.createElement('ol');
  const bar = document.createElement('div');
  bar.querySelector = (sel) => ({ '.ld-bar i': fill, '.ld-now': line, '.ld-stages': list })[sel] ?? null;
  document.getElementById = () => bar;
  const { startup, finish } = await import('../web/control/loader.js');
  t.after(() => finish());
  let views = 0;
  const view = startup.view;
  startup.view = (...a) => { views += 1; return view.apply(startup, a); };
  t.after(() => { startup.view = view; });
  c.tick(2000);
  assert.equal(views, 4, 'four redraws over 2000 ms');
});

test('the lease renewal tick: one per quarter of the renewal interval (2 s / 4 = 500 ms)', (t) => {
  const c = clock(t);
  const l = makeLease({ send: () => {}, clock: () => 0, visible: () => true, up: () => true });
  l.hello({ you: 3, leaseRenewS: 2 });
  c.tick(2000);
  assert.equal(c.count(2000 / policy.lease.ticksPerRenewal), 4, 'four ticks over 2000 ms');
});

test('the calibration poll: one read per policy.calibrate.poll (1500 ms) while the panel is shown', (t) => {
  const c = clock(t);
  const sent = [];
  const panel = calibratePanel({ add: () => ({ root: document.createElement('section') }) }, { send: (m) => sent.push(m) });
  t.after(() => panel.active(false));
  panel.active(true);
  const before = c.fires.every.length;
  c.tick(4500);
  assert.equal(c.fires.every.length - before, 3, 'three polls over 4500 ms');
  assert.equal(c.count(policy.calibrate.poll), 3);
});

test('the gesture beat: while a hold streams, one repeat per policy.gesture.beat (200 ms)', (t) => {
  const c = clock(t);
  const sent = [];
  const hud = { ring: () => {}, arrow: () => {}, twist: () => {}, ripple: () => {}, hover: () => {}, say: () => {}, clearSay: () => {}, result: () => {} };
  const picker = { pick: () => ({ key: 'plate', P: { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] }, xy: [0, 0] }),
    flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }), plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate() { return this; }, toArray: () => [0, 0, 1] }) };
  const state = { pct: 100, kind: 'hit', lift: false, dir: 0, twist: 1 };
  const caps = () => ({ stream: { force: 10, torque: 1, ball: 10, base: 1 }, hit: { force: 10, torque: 1, ball: 10, base: 1 } });
  let claimed = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use: () => {} };
  attachGesture({}, loads, hud, picker, router, { send: (m) => { sent.push(m); return true; }, enabled: () => true, caps, state: () => state,
    set: () => {}, windS: () => 2, ui: () => {}, failed: () => {} });
  const ev = (x, y) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey: false });
  const h = claimed.claim(ev(0, 0));
  h.move(ev(50, 0));
  const streams = () => sent.filter((m) => m.action === 'stream' && m.end !== true).length;
  const before = streams();
  c.tick(1000);
  assert.equal(streams() - before, 5, 'five beats over 1000 ms while the hand rests');
  assert.equal(c.count(policy.gesture.beat), 5);
});
