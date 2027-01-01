// gesture.js's dispose() takes back everything attachGesture added: its owner in the router (the press's claim) and its Escape
// step (pointer.js's ladder). Escape is the shared registry, so the test drives it with pressEscape(); a lost remove keeps
// the owner or the step alive and fails here.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { pressEscape } = await import('hwc/control/pointer.js');

// a router that keeps its owners as pointer.js's does (add sorts by prio; remove takes out every owner of a name) and the tools asked of it
function fakeRouter() {
  const owners = [], used = [];
  return { owners, used,
    add(o) { owners.push(o); owners.sort((a, b) => b.prio - a.prio); },
    remove(name) { for (let i = owners.length - 1; i >= 0; i--) if (owners[i].name === name) owners.splice(i, 1); },
    tool: () => 'disturb', use: (t) => used.push(t) };
}

function attach(router) {
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const picker = { pick: () => ({ key: 'plate', P: P0, xy: [0, 0] }), flat: () => null, plateXY: () => null, radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate: () => ({ toArray: () => [0, 0, -1] }) }) };
  const state = { pct: 100, action: 'hit' };
  return attachGesture(loads, { ring() {}, arrow() {}, twist() {}, hover() {}, say() {}, clearSay() {} },
    picker, router, { send: () => true, enabled: () => true, caps: () => ({ stream: {}, hit: { force: 10, ball: 10 } }),
      state: () => state, set() {}, ui() {}, failed() {} });
}

test('dispose takes the hands out of the router: no owner is left, and a press no longer reaches the gesture', () => {
  const router = fakeRouter();
  const g = attach(router);
  assert.equal(router.owners.length, 1, 'attached: the hands are the disturb owner');
  g.dispose();
  assert.equal(router.owners.length, 0, 'disposed: no owner named hands remains');
});

test('dispose takes the Escape step out too: Escape no longer sends the tool back to Move (the step is the gesture’s only while attached)', () => {
  const router = fakeRouter();
  const g = attach(router);
  pressEscape();
  assert.deepEqual(router.used, ['move'], 'attached: Escape asks for the Move tool');
  g.dispose();
  router.used.length = 0;
  pressEscape();
  assert.deepEqual(router.used, [], 'disposed: Escape reaches no step of the gesture');
});
