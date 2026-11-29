// The MODE pills from the host (web/control/modebar.js, console.js lock; 08 §4.3): their names are hello.modes', in its order;
// a mode the readiness says may not run is disabled, its title the host's words verbatim; the page's own gate comes first.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const mq = () => ({ matches: false, addEventListener() {} });
Object.assign(globalThis, { window: { matchMedia: mq, addEventListener() {}, innerWidth: 1200 }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} } });
Object.assign(document, { addEventListener() {}, body: document.createElement('body'), documentElement: Object.assign(document.createElement('html'), { dataset: {} }) });
const { gate, lockModes, modeList, newer } = await import('../web/control/modebar.js');
const { makeConsole: makeBar } = await import('../web/control/console.js');

const HELLO = { modes: [{ name: 'idle', label: 'Idle', group: 'Manual', summary: 'the host holds where it is' },
  { name: 'move', label: 'Move', group: 'Manual', summary: 'set a target, then Go' },
  { name: 'balance', label: 'Balance', group: 'Auto', summary: 'the host keeps a ball on the plate' }] };
const MISS = [{ code: 'stage_max', why: 'P5: not on the real machine yet', hint: null }, { code: 'camera', why: 'no camera', hint: null }];
const READY = { rev: 1, modes: { idle: { ok: true, missing: [] }, move: { ok: true, missing: [] }, balance: { ok: false, missing: MISS } } };
const feed = { span: () => 10, setSpan() {}, onSpan() {} };
const bar = () => makeBar({ modes: modeList(HELLO), onMode() {}, onGhost() {}, onRate() {}, onStop() {}, feed, onReset() {}, show: [],
  pause: document.createElement('button') });
const pills = (b) => b.root.querySelectorAll('button').filter((p) => p.className === 'opt' && HELLO.modes.some((m) => m.label === p.textContent));

test('modeList: the host\'s modes, in its order, as the bar takes them', () => {
  assert.deepEqual(modeList(HELLO).map((m) => m[0]), ['idle', 'move', 'balance']);
  assert.deepEqual(modeList(HELLO)[2], ['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto']);
  assert.deepEqual(modeList({}), []);
});

test('gate: ok, or the missing words joined; a mode the document lacks may not run', () => {
  assert.deepEqual(gate(READY, 'move'), { ok: true, missing: [], why: null });
  assert.equal(gate(READY, 'balance').why, 'P5: not on the real machine yet; no camera');
  assert.equal(gate(READY, 'nosuch').ok, false);
  assert.equal(gate(null, 'idle').ok, false);
});

test('a mode not ready is disabled with the host\'s words; the gate\'s reason comes first; ready ones keep their own title', () => {
  const b = bar();
  const [idle, move, balance] = pills(b);
  lockModes(b, READY, null);
  assert.deepEqual([idle.disabled, move.disabled, balance.disabled], [false, false, true]);
  assert.equal(balance.title, 'P5: not on the real machine yet; no camera');
  assert.equal(move.title, 'manual: set a target, then Go');
  lockModes(b, READY, 'Paused: Resume first');
  assert.ok([idle, move, balance].every((p) => p.disabled && p.title === 'Paused: Resume first'));
  lockModes(b, { ...READY, modes: { ...READY.modes, balance: { ok: true, missing: [] } } }, null);
  assert.equal(balance.disabled, false);
});

test('newer: a readiness message replaces the hello\'s unless older', () => {
  assert.equal(newer(READY, { rev: 2 }).rev, 2);
  assert.equal(newer(READY, { rev: 0 }).rev, 1);
  assert.equal(newer(null, READY), READY);
});
