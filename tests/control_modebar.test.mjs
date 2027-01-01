// The mode pills from the host (web/control/modebar.js, modeswitch.js lock): their names are hello.modes', in its order;
// a mode the readiness says may not run is disabled, its title the host's words verbatim; the page's own gate comes first.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const mq = () => ({ matches: false, addEventListener() {} });
Object.assign(globalThis, { window: { matchMedia: mq, addEventListener() {}, innerWidth: 1200 }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} } });
document.addEventListener = () => {}; document.body.replaceChildren();
const { gate, lockModes, modeList, newer } = await import('hwc/control/modebar.js');
const { modeSwitch } = await import('../web/control/modeswitch.js');
const { setPlainWords } = await import('hwc/control/plain.js');
const { PLAIN_WORDS } = await import('../web/control/plan.js');
setPlainWords(PLAIN_WORDS); // this machine's refusal and need words (plan.js), as the page sets them

const HELLO = { modes: [{ name: 'idle', label: 'Idle', group: 'Manual', summary: 'the host holds where it is' },
  { name: 'move', label: 'Move', group: 'Manual', summary: 'set a target, then Go' },
  { name: 'balance', label: 'Balance', group: 'Auto', summary: 'the host keeps a ball on the plate' }] };
const MISS = [{ code: 'camera', why: 'this hub has no camera', hint: null }, { code: 'planner', why: 'not warm', hint: null }];
const READY = { rev: 1, modes: { idle: { ok: true, missing: [] }, move: { ok: true, missing: [] }, balance: { ok: false, missing: MISS } } };
const bar = () => modeSwitch({ modes: modeList(HELLO), onMode() {} });
const pills = (b) => b.root.querySelectorAll('button').filter((p) => p.hasAttribute('data-mode'));

// a kit control's lock is aria-disabled (it stays focusable); the reason sits outside the button
const locked = (b) => b.getAttribute('aria-disabled') === 'true';

test('modeList: the host\'s modes, in its order, as the bar takes them', () => {
  assert.deepEqual(modeList(HELLO).map((m) => m[0]), ['idle', 'move', 'balance']);
  assert.deepEqual(modeList(HELLO)[2], ['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto']);
  assert.deepEqual(modeList({}), []);
});

test('gate: ok, or the missing words joined; a mode the document lacks may not run', () => {
  assert.deepEqual(gate(READY, 'move'), { ok: true, missing: [], why: null });
  assert.equal(gate(READY, 'balance').why, 'Camera offline');
  assert.equal(gate(READY, 'nosuch').ok, false);
  const cold = { modes: { move: { ok: false, missing: [{ code: 'power' }] } } };
  assert.equal(gate(cold, 'move', 'off').why, 'Enable first');
  assert.equal(gate(cold, 'move', 'stopped').why, 'Resume first', 'the motors hold already: nothing to enable');
  assert.equal(gate(null, 'idle').ok, false);
});

test('a mode not ready is disabled with the host\'s words; the gate\'s reason comes first; ready ones keep their own title', () => {
  const b = bar();
  const [idle, move, balance] = pills(b);
  // lockModes takes the page's gate: why('mode:NAME') is the mode's reason (the gate's row reasons first, then the readiness)
  const byReadiness = (readiness, row = null) => (key) => row ?? gate(readiness, key.slice('mode:'.length)).why;
  lockModes(b, byReadiness(READY));
  assert.deepEqual([locked(idle), locked(move), locked(balance)], [false, false, true]);
  assert.equal(balance.title, 'Camera offline');
  assert.equal(move.title, 'manual: set a target, then Go');
  lockModes(b, byReadiness(READY, 'Paused: Resume first'));
  assert.ok([idle, move, balance].every((p) => locked(p) && p.title === 'Paused: Resume first'));
  lockModes(b, byReadiness({ ...READY, modes: { ...READY.modes, balance: { ok: true, missing: [] } } }));
  assert.equal(locked(balance), false);
});

test('newer: a readiness message replaces the hello\'s unless older', () => {
  assert.equal(newer(READY, { rev: 2 }).rev, 2);
  assert.equal(newer(READY, { rev: 0 }).rev, 1);
  assert.equal(newer(null, READY), READY);
});
