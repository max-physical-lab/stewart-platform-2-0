// The controls the gate now locks (commit: Script, Calibrate writes, Legs bench, Disturb Apply, timescale): each is bound to the page's
// gate (gate/bind.js bindLock) by its verb row, so a state the host refuses is shown as the lock's reason before it is pressed.
// Stop stays pressable whatever the state (only the link locks it). A card built alone (no page) is open (gate.js openGate).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows();

install();
const { createGate, openGate, WHY, LEASED } = await import('../web/control/gate/gate.js');
const { rowOf } = await import('../web/control/verbmsg.js');
const { bindLock } = await import('../web/control/gate/bind.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { disturbCard } = await import('../web/control/disturb/card.js');
const { legsCard } = await import('../web/control/calibrate/legs.js');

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
  assert.equal(reason(node), LEASED('#7 agent'));
  apply({});
  assert.equal(locked(node), false);
});

test('Script: Run waits for the pause and the power; Stop waits for nothing but the link', () => {
  const sent = [];
  const card = scriptCard((m) => sent.push(m), gate);
  apply({ paused: true });
  assert.equal(locked(byLabel(card.root, 'Run')), true);
  assert.equal(reason(byLabel(card.root, 'Run')), WHY.paused);
  assert.equal(locked(byLabel(card.root, 'Stop')), false, 'Stop is pressable while paused');
  apply({ state: 'off' });
  assert.equal(reason(byLabel(card.root, 'Run')), WHY.off);
  assert.equal(locked(byLabel(card.root, 'Stop')), false, 'and while the power is off');
  apply({ up: false });
  assert.equal(reason(byLabel(card.root, 'Stop')), WHY.down, 'the link is the one reason that holds a stop');
  apply({});
  assert.equal(locked(byLabel(card.root, 'Run')), false);
  assert.deepEqual(sent, [], 'a locked Run sends nothing');
});

test('Disturb Apply waits while paused (sim.disturb is not taken while paused)', () => {
  const shown = []; // the card's window: its body, built on the desk
  disturbCard({ add: (o) => { shown.push(o); return { root: document.createElement('section'), ...o }; } }, () => {}, { gate, onSet: () => {}, onSay: () => {} });
  const root = document.createElement('section'); root.append(...shown.flatMap((o) => o.body ?? []));
  apply({ paused: true });
  const b = byLabel(root, 'Apply');
  assert.equal(locked(b), true);
  assert.equal(reason(b), WHY.paused);
  apply({});
  assert.equal(locked(b), false);
});

test('Calibrate writes: a crank-level trim waits for the power on and the lease; a platform trim waits for the lease only', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 1, gate });
  const trim = card.root.querySelectorAll('button').find((b) => b.textContent === '+');
  apply({ state: 'off' });
  assert.equal(locked(trim), true, 'the crank rig trim moves the rig: it needs the power on (calrun.trim, power on)');
  assert.equal(reason(trim), WHY.off);
  apply({ state: 'on', lead: '#2 agent' });
  assert.equal(locked(trim), true);
  assert.equal(reason(trim), LEASED('#2 agent'));
  apply({});
  assert.equal(locked(trim), false);
  assert.deepEqual(sent, []);
});

test('an open gate (a card on its own) locks nothing', () => {
  const node = document.createElement('button');
  const open = openGate();
  bindLock(node, open, 'calrun.trim');
  open.changed();
  assert.equal(locked(node), false);
});
