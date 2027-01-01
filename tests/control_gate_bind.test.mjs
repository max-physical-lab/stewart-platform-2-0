import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
import { readFileSync } from 'node:fs';
// The controls the gate locks (Script, the Machine's Calibrate and Park, a hand, the timescale): each is bound to the page's gate
// (web/control/gate/bind.js bindLock) by its verb row, so a state the host refuses is shown as the lock's reason before it is pressed.
// Stop stays pressable whatever the state (only the link locks it). A card built alone (no page) is open (gate.js openGate).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
useVerbRows();

install();
const { createGate, openGate, WHY, LEASED } = await import('hwc/control/gate/gate.js');
const { rowOf } = await import('hwc/control/verbmsg.js');
const { bindLock } = await import('hwc/control/gate/bind.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { powerCard } = await import('hwc/control/power.js');

// the page's facts, set per test; gate.changed() is what lock() does after a change
const facts = { up: true, paused: false, state: 'on', lead: null, readiness: null };
const gate = createGate(() => ({ ...facts, off: facts.state !== 'on', row: rowOf }));
const locked = (b) => b.getAttribute('aria-disabled') === 'true';
const reason = (b) => b.title ?? '';
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const apply = (f) => { Object.assign(facts, { up: true, paused: false, state: 'on', lead: null }, f); gate.changed(); };

test('bindLock: the node waits with the gate\'s reason and is free when the gate is open; it paints at the next change', () => {
  const node = document.createElement('button');
  bindLock(node, gate, 'sim.timescale');
  apply({ lead: '#7 agent' });
  assert.equal(locked(node), true);
  assert.equal(reason(node), LEASED);
  apply({});
  assert.equal(locked(node), false);
});

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const MACHINE = (state) => ({ host: { power: { state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, motor: 'on' } },
  power_can: { enable: null, release: null, stop: null, clear: 'not_clearable' } });
const machineCard = () => powerCard(desk, () => {}, { ...POWER_RIG, gate, clock: () => 0, later: () => 0 });

test('Script: Run waits for the pause and the power; Stop is never locked (DV8)', () => {
  const sent = [];
  const card = scriptCard((m) => sent.push(m), gate, laneFor());
  apply({ paused: true });
  assert.equal(locked(byLabel(card.root, 'Run')), true);
  assert.equal(reason(byLabel(card.root, 'Run')), WHY.paused);
  assert.equal(locked(byLabel(card.root, 'Stop')), false, 'Stop is pressable while paused');
  apply({ state: 'off' });
  assert.equal(reason(byLabel(card.root, 'Run')), WHY.off);
  assert.equal(locked(byLabel(card.root, 'Stop')), false, 'and while the power is off');
  apply({ up: false });
  assert.equal(locked(byLabel(card.root, 'Stop')), false, 'the link down included: a Stop is pressable (DV8)');
  apply({});
  assert.equal(locked(byLabel(card.root, 'Run')), false);
  assert.deepEqual(sent, [], 'a locked Run sends nothing');
});

test('the Calibrate button waits for the lease and is free while off (its row: any power, the lease)', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { ...POWER_RIG, gate, clock: () => 0, later: () => 0 });
  const start = byLabel(c.root, 'Calibrate');
  apply({ state: 'off' });
  assert.equal(locked(start), false);
  apply({ state: 'off', lead: '#2 agent' });
  assert.equal(locked(start), true);
  assert.equal(reason(start), LEASED);
  apply({ state: 'off' });
  assert.equal(locked(start), false);
  assert.deepEqual(sent, []);
});

test('an open gate (a card on its own) locks nothing', () => {
  const node = document.createElement('button');
  const open = openGate();
  bindLock(node, open, 'calrun.current');
  open.changed();
  assert.equal(locked(node), false);
});

// the bind's own rules (review items 2, 3): locked at creation; a redrawn row lets go of its subscription; the history's redraws stay bounded
const { unbindLock } = await import('hwc/control/gate/bind.js');

test('bindLock locks at its creation: a control built while paused is not pressable before the next gate change', () => {
  apply({ paused: true });
  const node = bindLock(document.createElement('button'), gate, 'calrun.restore'); // a write the host refuses while paused: no change needed to see it
  assert.equal(locked(node), true);
  assert.equal(reason(node), WHY.paused);
  apply({ state: 'off' });
  assert.equal(locked(node), false, 'and free when the gate is open (Restore needs the drives off)');
});

test('unbindLock removes the subscription: a removed control is no longer repainted by the gate', () => {
  const before = gate.subscribers();
  const node = bindLock(document.createElement('button'), gate, 'sim.timescale');
  assert.equal(gate.subscribers(), before + 1);
  unbindLock(node);
  assert.equal(gate.subscribers(), before);
  bindLock(node, gate, 'sim.timescale');
  bindLock(node, gate, 'sim.timescale'); // bound again: one subscription, not two
  assert.equal(gate.subscribers(), before + 1);
  unbindLock(node);
});

test('the Machine card: 100 frames leave the gate\'s subscribers where one frame left them (its controls bind once)', () => {
  const c = machineCard();
  c.frame(MACHINE('off'));
  const once = gate.subscribers();
  for (let i = 0; i < 100; i += 1) c.frame(MACHINE('off'));
  assert.equal(gate.subscribers(), once, 'the redraws do not add subscribers');
  assert.ok(once >= 3, 'Park, Calibrate and its Stop are bound');
});

test('the Calibrate button is locked while paused the moment it is drawn (the probe: aria-disabled was null until the next change)', () => {
  apply({ paused: true });
  const c = machineCard();
  const start = byLabel(c.root, 'Calibrate');
  assert.equal(locked(start), true);
  assert.equal(reason(start), WHY.paused);
  apply({});
  assert.equal(locked(start), false);
});

test('bindLock with a key function: the verb is asked at each change (the toggle names a verb by its state)', () => {
  let verb = 'sim.disturb'; // not paused-ok: a paused page waits
  const node = document.createElement('button');
  bindLock(node, gate, () => verb);
  apply({ paused: true });
  assert.equal(locked(node), true, 'sim.disturb: a paused page waits');
  assert.equal(reason(node), WHY.paused);
  verb = 'sim.timescale'; // paused-ok: the same node, asking the verb it now names, is free
  apply({ paused: true });
  assert.equal(locked(node), false, 'sim.timescale is taken paused: the node follows the key it is given');
});

// a control whose row is not on this rig is hidden (its absence is not a lock), and shown again on a rig that has the row; only what
// bindLock hid is shown again (a node the page hides itself keeps its own state)
test('a control with no row on this rig is hidden, not locked; a rig that has the row shows it again', async () => {
  const { setVerbs } = await import('hwc/control/verbmsg.js');
  const { VERB_ROWS } = await import('./control_rows.mjs');
  const withoutMode = VERB_ROWS.filter((r) => r.type !== 'mode');
  const b = document.createElement('button');
  b.hidden = false;
  setVerbs(withoutMode);
  const g = createGate(() => ({ ...facts, off: facts.state !== 'on', row: rowOf }));
  bindLock(b, g, 'mode');
  assert.equal(b.hidden, true);
  assert.equal(locked(b), false, 'hidden, not shown as locked');
  assert.equal(reason(b), '', 'no reason title on a control that is not here');
  setVerbs(VERB_ROWS);
  g.changed();
  assert.equal(b.hidden, false);
  assert.equal(b.dataset.absent, undefined);
  const own = document.createElement('button');
  own.hidden = true; // the page's own hide
  setVerbs(VERB_ROWS);
  bindLock(own, g, 'mode');
  assert.equal(own.hidden, true, 'a node the page hid stays hidden when its row is here');
});
