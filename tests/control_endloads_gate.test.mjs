// End loads pressability through the real gate and the real verb row (tests/verb_rows.json: sim.undisturb is lease free, pausedOk,
// power any). Pressable whenever a load acts and the link is up, whatever the pause, the lease elsewhere or the power; locked only
// when the link is down or no load acts. A key swap to another verb (sim.timescale: lease held elsewhere locks it) must go red here.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { VERB_ROWS } from './control_rows.mjs';

install();
const proto = document.createElement('div').constructor.prototype;
proto.contains = function contains(n) { return n === this || [...this.querySelectorAll('*')].includes(n); };
proto.getBoundingClientRect = () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const appended = [];
const noop = () => {};
Object.assign(globalThis, { window: { matchMedia: () => ({ matches: false, addEventListener: noop }), addEventListener: noop, innerWidth: 1280 },
  localStorage: { getItem: () => null, setItem: noop, removeItem: noop } });
document.body.append = (...n) => appended.push(...n.filter((x) => x.getAttribute?.('data-kit') !== 'reasons'));
document.addEventListener = noop;
const { makeConsole } = await import('../web/control/console.js');
const { createGate } = await import('../web/control/gate/gate.js');

const feed = { span: () => 1, setSpan: noop, onSpan: noop };
const every = (root) => [root, ...root.querySelectorAll('*')];
const cls = (n, c) => n.className.split(' ').includes(c);
const rowOfVerb = (type, action) => VERB_ROWS.find((v) => v.type === type && (v.action ?? null) === action) ?? null;
const titleOf = (n) => n.title || n.getAttribute('title');

// a console on `facts`, its End loads node; loads(acting) as the page's bus reports it
function endLoadsOn(facts) {
  appended.length = 0;
  const gate = createGate(() => ({ ...facts, row: rowOfVerb }));
  const b = makeConsole({ onGhost: noop, onRate: noop, onEndLoads: noop, feed, onReset: noop, show: [],
    pause: document.createElement('button'), gate });
  const console_ = appended.find((n) => cls(n, 'console'));
  const end = every(console_).find((n) => n.tagName === 'BUTTON' && n.textContent === 'End loads');
  return { b, end };
}
const LINK_UP = { up: true, paused: false, off: false, state: 'on', lead: null, readiness: null };

test('End loads is locked only when the link is down or no load acts (the real sim.undisturb row)', () => {
  // connected, nothing paused, nobody else leads, power on
  let { b, end } = endLoadsOn(LINK_UP);
  b.loads(false);
  assert.equal(end.getAttribute('aria-disabled'), 'true', 'connected, no load acts: locked');
  assert.equal(titleOf(end), 'no load is acting: nothing to end', 'the page reason is the title');
  b.loads(true);
  assert.equal(end.getAttribute('aria-disabled'), null, 'connected, a load acts: pressable');
});

test('End loads stays pressable while paused, leased elsewhere or power off, when a load acts', () => {
  const cases = {
    paused: { ...LINK_UP, paused: true },
    'leased elsewhere': { ...LINK_UP, lead: '#2 agent' },
    'power off': { ...LINK_UP, off: true, state: 'off' },
  };
  for (const [name, facts] of Object.entries(cases)) {
    const { b, end } = endLoadsOn(facts);
    b.loads(true);
    assert.equal(end.getAttribute('aria-disabled'), null, `${name}, a load acts: pressable`);
    b.loads(false);
    assert.equal(end.getAttribute('aria-disabled'), 'true', `${name}, no load acts: locked`);
  }
});

test('End loads is locked with the link reason when the link is down, whether or not a load acts', () => {
  const { b, end } = endLoadsOn({ ...LINK_UP, up: false });
  b.loads(true);
  assert.equal(end.getAttribute('aria-disabled'), 'true', 'link down with a load acting: still locked');
  assert.equal(titleOf(end), 'Not connected to the host', 'the gate reason first');
});
