// B4: a window has one reason line (web/control/notice/index.js reasonSlot). Its cards take lanes ranked top to bottom; the top-most lane that
// holds a reason is the line's words, and no card has a line of its own in the DOM.
import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { WHY } from 'hwc/control/gate/gate.js';

install();
useVerbRows(); // the host's hello.verbs: the Run and Go rows are on this rig (the Target window test locks through them)
const { reasonSlot } = await import('hwc/control/notice/index.js');

test('a window with four locked cards has one reason line in the DOM; the top-most lock says it', () => {
  const slot = reasonSlot();
  const host = document.createElement('section');
  host.append(slot.root);
  const [pose, move, script, auto] = [0, 1, 2, 3].map((r) => slot.lane(r, { visible: () => true }));
  pose('the sliders wait: the host is moving');
  move('Go waits: the target is not decided');
  script('Run waits: the power is off');
  auto('Auto waits: the drives are off');
  assert.equal(host.children.length, 1, 'one reason line in the DOM');
  assert.equal(slot.root.textContent, 'the sliders wait: the host is moving', 'the top-most card (pose, rank 0) says it');
});

test('unlock the top: the next lock (in card order) says it; unlock all: the line is empty', () => {
  const slot = reasonSlot();
  const [pose, move, script, auto] = [0, 1, 2, 3].map((r) => slot.lane(r, { visible: () => true }));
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
  const [pose, , script] = [0, 1, 2].map((r) => slot.lane(r, { visible: () => true }));
  script('s');
  assert.equal(slot.root.textContent, 's');
  pose('p'); pose('p2');
  assert.equal(slot.root.textContent, 'p2', 'the top lane updates its words');
  script('s2');
  assert.equal(slot.root.textContent, 'p2', 'the lower lane does not override');
});

// the Target window's wiring: a real Go card and a real script card hold lanes of one slot; the window shows one line, the top-most lock's
test('the Target window: Go (rank 1) and Run (rank 2) lock together; the one line says the Go words, and neither card keeps a line', async () => {
  const { movePanel } = await import('hwc/control/move.js');
  const { scriptCard } = await import('hwc/control/scriptcard.js');
  const { createGate } = await import('hwc/control/gate/gate.js');
  const { rowOf } = await import('hwc/control/verbmsg.js');
  const slot = reasonSlot();
  const gate = createGate(() => ({ up: true, paused: false, off: true, state: 'off', lead: null, readiness: null, row: rowOf }));
  const move = movePanel({ running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {}, reason: slot.lane(1, { visible: () => true }) });
  const script = scriptCard(() => true, gate, slot.lane(2, { visible: () => true }));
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
  const [pose, move] = [0, 1].map((r) => slot.lane(r, { visible: () => true }));
  move(WHY.absent);
  assert.equal(slot.root.textContent, '', 'an absent reason is no line');
  pose('the sliders wait: the host is moving');
  assert.equal(slot.root.textContent, 'the sliders wait: the host is moving');
  move(WHY.absent);
  pose(null);
  assert.equal(slot.root.textContent, '', 'nothing held: no words');
});

// Round 3: a lane is shown only while its card is on show (visible()) and locked; the top-most rank among those says the line. The lanes
// are made in reverse order here, so the rank (not the order of making) decides. Mode x lock table: stream: lane 0 only; move: 1; script: 2;
// auto (any other mode): 3; hold (idle): none.
test('reasonSlot: the line shows the top-most lane that is on show AND locked (mode x lock table)', () => {
  let mode = 'idle';
  const slot = reasonSlot();
  const visible = {
    0: () => mode === 'stream',
    1: () => mode === 'move',
    2: () => mode === 'script',
    3: () => !['idle', 'stream', 'move', 'script'].includes(mode),
  };
  const set = [];
  for (const r of [3, 2, 1, 0]) set[r] = slot.lane(r, { visible: visible[r] }); // made in reverse: the rank decides
  const expect = { idle: '', stream: 'R0', move: 'R1', script: 'R2', hover: 'R3' };
  for (const [m, want] of Object.entries(expect)) {
    mode = m;
    slot.repaint();
    [0, 1, 2, 3].forEach((r) => set[r](`R${r}`)); // every card locked
    assert.equal(slot.root.textContent, want, `${m}, all locked`);
    [0, 1, 2, 3].forEach((r) => set[r](null));
    assert.equal(slot.root.textContent, '', `${m}, unlocked`);
  }
  mode = 'stream'; slot.repaint();
  set[1]('R1'); set[3]('R3');
  assert.equal(slot.root.textContent, '', 'a locked card that is not on show says nothing (stream: lane 1 and 3 are off)');
  set[1](null); set[3](null);
});

test('Auto lane: its words are cleared on select(), so a stale Auto reason does not come back with the mode', async () => {
  const { poseControl } = await import('hwc/control/posecontrol.js');
  const slot = reasonSlot();
  const el = (tag) => document.createElement(tag);
  const pc = poseControl({ add: () => ({ root: el('section') }) }, {
    sw: { root: el('div') }, pose: { root: el('div'), end: [] }, script: { root: el('div'), mini: el('span') }, slot,
  });
  pc.hello([{ name: 'hover', summary: 'hovering' }]);
  pc.select('hover');
  pc.readiness({ modes: { hover: { ok: false, missing: [{ code: 'camera', why: 'no fit' }] } } });
  assert.equal(slot.root.textContent, 'Camera offline', 'the Auto mode says its missing words');
  for (const m of ['stream', 'move', 'script']) {
    pc.select(m);
    assert.equal(slot.root.textContent, '', `${m}: why another mode is locked is not said`);
  }
  pc.select('idle');
  assert.equal(slot.root.textContent, 'Camera offline', 'Hold: a mode is being picked');
  pc.select('stream');
  pc.select('hover');
  // the pill is still locked by readiness: its words show on the lowest lane (rank 4), the Auto lane's stale words do not come back
  assert.equal(slot.root.textContent, 'Camera offline', 'the locked pill says it (rank 4)');
  pc.readiness({ modes: { hover: { ok: true, missing: [] } } });
  assert.equal(slot.root.textContent, '', 'unlocked: no stale Auto words, no pill words');
});

test('reasonSlot: two lanes on show and locked: the higher (lower rank) says the line, whatever the order they were made in', () => {
  const slot = reasonSlot();
  const set = [];
  for (const r of [3, 1]) set[r] = slot.lane(r, { visible: () => true }); // made 3 then 1
  set[3]('R3'); set[1]('R1');
  assert.equal(slot.root.textContent, 'R1', 'rank 1 is above rank 3');
});
