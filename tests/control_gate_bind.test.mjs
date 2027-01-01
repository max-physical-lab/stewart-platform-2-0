// The Machine window's Calibrate and Park (power/recovery.js, power/rig.js) are bound to the page's gate by their verb rows. The bind
// itself is tested in hw-console.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
useVerbRows();

install();
const { createGate, WHY, LEASED } = await import('hwc/control/gate/gate.js');
const { rowOf } = await import('hwc/control/verbmsg.js');
const { powerCard } = await import('hwc/control/power.js');

// the page's facts, set per test; gate.changed() is what lock() does after a change
const facts = { up: true, paused: false, state: 'on', lead: null, readiness: null };
const gate = createGate(() => ({ ...facts, off: facts.state !== 'on', row: rowOf }));
const locked = (b) => b.getAttribute('aria-disabled') === 'true';
const reason = (b) => b.title ?? '';
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const apply = (f) => { Object.assign(facts, { up: true, paused: false, state: 'on', lead: null }, f); gate.changed(); };

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const MACHINE = (state) => ({ host: { power: { state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, motor: 'on' } },
  power_can: { enable: null, release: null, stop: null, clear: 'not_clearable' } });
const machineCard = () => powerCard(desk, () => {}, { ...POWER_RIG, gate, clock: () => 0, later: () => 0 });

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
