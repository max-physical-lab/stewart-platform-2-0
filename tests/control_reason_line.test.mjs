// One persistent reason line per window (Phase 3c; the Target window's cards share one slot, web/control/notice/index.js reasonSlot): a card that a gate can hold says why in its one reason line (web/control/notice/index.js reasonLine,
// bindReason), and its refusals and results are other lines. The reason is not repeated in a status line, and it repaints at each gate
// change. A gate here is a fake with the page's own shape (why(key), on(fn)); the cards are built as the page builds them.
import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from 'hwc/control/proto/inflight.js';
import { beforeEach } from 'node:test';

install();
useVerbRows();
beforeEach(() => inflight.clear());
const { bindReason, reasonLine, reasonSlot } = await import('hwc/control/notice/index.js');
const { movePanel } = await import('hwc/control/move.js');
const { scriptCard } = await import('hwc/control/scriptcard.js');

// a gate with the page's shape: why(key) → the reason or null; on(fn) subscribes; hold(key, why) changes a reason and repaints
function fakeGate() {
  const held = {}, subs = new Set();
  return {
    why: (key) => held[key] ?? null,
    on: (fn) => { subs.add(fn); return () => subs.delete(fn); },
    hold(key, why) { if (why == null) delete held[key]; else held[key] = why; for (const fn of subs) fn(); },
    subscribers: () => subs.size,
  };
}

// every node under root (and root), as the test reads a card's lines
const every = (root) => [root, ...root.querySelectorAll('*')];
// the elements that hold `text` themselves: text in an element with no child that holds it (an ancestor holds it only through its child)
const holders = (root, text) => every(root).filter((n) => n.tagName !== '#TEXT' && n.textContent === text && !(n.children ?? []).some((c) => c.tagName !== '#TEXT' && c.textContent === text));

test('bindReason: the line says the first held reason among its keys, repaints on each gate change, and unbinds', () => {
  const gate = fakeGate();
  const line = reasonLine();
  const unbind = bindReason(line, gate, ['a', 'b']);
  assert.equal(line.text(), '', 'nothing held: no reason');
  gate.hold('b', 'Power is off');
  assert.equal(line.root.textContent, 'Power is off');
  gate.hold('a', 'Paused: Resume first');
  assert.equal(line.root.textContent, 'Paused: Resume first', 'the first key that holds names the reason');
  gate.hold('a', null);
  assert.equal(line.root.textContent, 'Power is off');
  unbind();
  gate.hold('b', null);
  gate.hold('b', 'Not connected to the host');
  assert.equal(line.root.textContent, 'Power is off', 'an unbound line no longer repaints');
  assert.equal(gate.subscribers(), 0);
});

test('a Move card: its one reason line says why Go waits; the status line keeps its results and is not the reason', () => {
  const gate = fakeGate();
  const sent = [];
  const slot = reasonSlot(); // the Target window's line: Go's lane (rank 1)
  const p = movePanel({ running: () => true, go: (t, s) => sent.push([t, s]), getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {}, reason: slot.lane(1, { visible: () => true }) });
  const [, status] = p.notes; // (job, status, info)
  const reason = slot.root;
  p.gate(gate.why('move'));
  gate.hold('move', 'Not connected to the host');
  p.gate(gate.why('move'));
  assert.equal(reason.textContent, 'Not connected to the host');
  assert.equal(status.textContent, '', 'the status line does not repeat the reason');
  p.gate(null);
  assert.equal(reason.textContent, '', 'the reason goes when the gate clears');
});

test('a Script card: Run waits for the gate, and the one reason line says why; no other line repeats it', () => {
  const gate = fakeGate();
  const slot = reasonSlot(); // the window's line; the card has none of its own
  const c = scriptCard(() => {}, gate, slot.lane(2, { visible: () => true }));
  gate.hold('script', 'Power is off');
  assert.equal(holders(slot.root, 'Power is off').length, 1, 'exactly one line says the reason');
  assert.equal(holders(c.root, 'Power is off').length, 0, 'the card has no line of its own');
  gate.hold('script', null);
  assert.equal(holders(slot.root, 'Power is off').length, 0, 'the reason goes with the gate');
});

test('a reason line is not a live region: it is read where the operator looks, the refusals are the announced lines', () => {
  const line = reasonLine();
  line.set('Power is off');
  assert.equal(line.root.getAttribute('role'), null);
});
