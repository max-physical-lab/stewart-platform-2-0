// B4: a window has one reason line (notice/index.js reasonSlot). Its cards take lanes ranked top to bottom; the top-most lane that
// holds a reason is the line's words, and no card has a line of its own in the DOM.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { WHY } from '../web/control/gate/gate.js';

install();
useVerbRows(); // the host's hello.verbs: the Run and Go rows are on this rig (the Target window test locks through them)
const { reasonSlot } = await import('../web/control/notice/index.js');

test('a window with four locked cards has one reason line in the DOM; the top-most lock says it', () => {
  const slot = reasonSlot();
  const host = document.createElement('section');
  host.append(slot.root);
  const [pose, move, script, auto] = [0, 1, 2, 3].map((r) => slot.lane(r));
  pose('the sliders wait: the host is moving');
  move('Go waits: the target is not decided');
  script('Run waits: the power is off');
  auto('Auto waits: the drives are off');
  assert.equal(host.children.length, 1, 'one reason line in the DOM');
  assert.equal(slot.root.textContent, 'the sliders wait: the host is moving', 'the top-most card (pose, rank 0) says it');
});

test('unlock the top: the next lock (in card order) says it; unlock all: the line is empty', () => {
  const slot = reasonSlot();
  const [pose, move, script, auto] = [0, 1, 2, 3].map((r) => slot.lane(r));
  pose('p'); move('m'); script('s'); auto('a');
  pose(null);
  assert.equal(slot.root.textContent, 'm', 'the next lock shows');
  move(null);
  assert.equal(slot.root.textContent, 's');
  script(null); auto(null);
  assert.equal(slot.root.textContent, '', 'nothing locked: no words');
});

test('a lane that repeats its own reason does not move the line; a lower lane never overrides a higher one', () => {
  const slot = reasonSlot();
  const [pose, , script] = [0, 1, 2].map((r) => slot.lane(r));
  script('s');
  assert.equal(slot.root.textContent, 's');
  pose('p'); pose('p2');
  assert.equal(slot.root.textContent, 'p2', 'the top lane updates its words');
  script('s2');
  assert.equal(slot.root.textContent, 'p2', 'the lower lane does not override');
});

// the Target window's wiring: a real Go card and a real script card hold lanes of one slot; the window shows one line, the top-most lock's
test('the Target window: Go (rank 1) and Run (rank 2) lock together; the one line says the Go words, and neither card keeps a line', async () => {
  const { movePanel } = await import('../web/control/move.js');
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const { createGate } = await import('../web/control/gate/gate.js');
  const { rowOf } = await import('../web/control/verbmsg.js');
  const slot = reasonSlot();
  const gate = createGate(() => ({ up: true, paused: false, off: true, state: 'off', lead: null, readiness: null, row: rowOf }));
  const move = movePanel({ running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {}, reason: slot.lane(1) });
  const script = scriptCard(() => true, gate, slot.lane(2));
  const why = gate.why('script');
  assert.ok(why, 'the gate holds Run (the fixture)');
  move.gate(why); // Go holds too (its own gate reason, the same fixture)
  assert.equal(slot.root.textContent, why, 'the one line says the top-most lock (Go, rank 1)');
  const lines = (root) => [root, ...root.querySelectorAll('*')].filter((n) => n.textContent === why && !n.children?.length);
  assert.equal(lines(slot.root).length, 1, 'one line in the window');
  assert.equal(lines(script.root).length, 0, 'the script card has no line of its own');
  move.gate(null);
  assert.equal(slot.root.textContent, why, 'Go unlocked: Run (rank 2) says it');
});

// a reason that is not on this rig (WHY.absent) is no lock: the window's line never says it (cb214cc3: a control not here is hidden)
test('a lane holding only an absent reason adds no line; a real reason on a lower lane still shows', () => {
  const slot = reasonSlot();
  const [pose, move] = [0, 1].map((r) => slot.lane(r));
  move(WHY.absent);
  assert.equal(slot.root.textContent, '', 'an absent reason is no line');
  pose('the sliders wait: the host is moving');
  assert.equal(slot.root.textContent, 'the sliders wait: the host is moving');
  move(WHY.absent);
  pose(null);
  assert.equal(slot.root.textContent, '', 'nothing held: no words');
});
