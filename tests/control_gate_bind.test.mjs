import { laneFor } from './control_lane.mjs';
import { readFileSync } from 'node:fs';
// The controls the gate now locks (commit: Script, Calibrate writes, Legs bench, Disturb Apply, timescale): each is bound to the page's
// gate (web/control/gate/bind.js bindLock) by its verb row, so a state the host refuses is shown as the lock's reason before it is pressed.
// Stop stays pressable whatever the state (only the link locks it). A card built alone (no page) is open (gate.js openGate).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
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

// the bind's own rules (review items 2, 3): locked at creation; a redrawn row lets go of its subscription; the history's redraws stay bounded
const { unbindLock } = await import('../web/control/gate/bind.js');
const { historyCard } = await import('../web/control/calibrate/history.js');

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

test('the history card: 100 redraws leave the gate\'s subscribers where one redraw left them (rows let go of theirs)', () => {
  const card = historyCard({ send: () => {}, rev: () => 3, gate });
  const revs = [1, 2, 3].map((rev) => ({ rev, at: 0, actor: 'a', reason: 'r', keys: ['k'] }));
  card.set(revs);
  const once = gate.subscribers();
  for (let i = 0; i < 100; i += 1) card.set(revs);
  assert.equal(gate.subscribers(), once, 'the redraws do not add subscribers');
  assert.ok(once >= 3 * 2 + 1, 'each row binds its diff and its Restore, and Reload is bound too');
});

test('the history\'s Restore is locked while paused the moment its row is drawn (the probe: aria-disabled was null until the next change)', () => {
  apply({ paused: true });
  const card = historyCard({ send: () => {}, rev: () => 3, gate });
  card.set([{ rev: 2, at: 0, actor: 'a', reason: 'r', keys: [] }]);
  const restore = card.root.querySelectorAll('button').find((b) => b.textContent === 'Restore');
  assert.equal(locked(restore), true);
  assert.equal(reason(restore), WHY.paused);
  const reload = card.root.querySelectorAll('button').find((b) => b.textContent === 'Reload');
  assert.equal(locked(reload), false, 'Reload is a read the host takes while paused (cal.history)');
  apply({});
});

test('the vision card: Measure, Measure τ, Live, Follow and Calibrate wait for the pause (the reads the host refuses while paused)', async () => {
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // (the vision timeline's charts size themselves with one)
  globalThis.requestAnimationFrame ??= () => 0;
  const { visionCal } = await import('../web/control/calibrate/vision.js');
  apply({ paused: true });
  const card = visionCal({ send: () => {}, onRefuse: () => {}, gate });
  const by = (label) => card.root.querySelectorAll('button').find((b) => b.textContent === label);
  for (const label of ['Measure', 'Measure τ', 'Calibrate']) assert.equal(locked(by(label)), true, label);
  assert.equal(reason(by('Measure')), WHY.paused);
  assert.equal(locked(by('Live')), true, 'Live waits for the pause');
  assert.equal(by('Follow') && locked(by('Follow')), true, 'Follow waits for the pause (the emulator refuses it while paused)');
  apply({});
  assert.equal(locked(by('Measure')), false);
});

test('the Calibrate panel\'s poll sends the reads the gate lets through: the status and the history while paused, not the job (not taken)', async (t) => {
  const { calibratePanel } = await import('../web/control/calibrate/panel.js');
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
  globalThis.requestAnimationFrame ??= () => 0;
  apply({ paused: true });
  const sent = [];
  const panel = calibratePanel({ add: () => ({ root: document.createElement('section') }) }, { send: (m) => sent.push(m), gate });
  t.after(() => panel.active(false));
  panel.active(true);
  const actions = sent.filter((m) => m.type === 'cal').map((m) => m.action);
  assert.ok(actions.includes('status'), 'cal.status is taken while paused (a file read)');
  assert.equal(actions.includes('job'), false, 'cal.job is not taken while paused: not sent');
  apply({});
});

test('bindLock with a key function: the verb is asked at each change (the toggle names a verb by its state)', () => {
  let verb = 'sim.disturb'; // not paused-ok: a paused page waits
  const node = document.createElement('button');
  bindLock(node, gate, () => verb);
  apply({ paused: true });
  assert.equal(locked(node), true, 'sim.disturb: a paused page waits');
  assert.equal(reason(node), WHY.paused);
  verb = 'sim.undisturb'; // paused-ok: the same node, asking the verb it now names, is free
  apply({ paused: true });
  assert.equal(locked(node), false, 'sim.undisturb is taken paused: the node follows the key it is given');
});

// a control whose row is not on this rig is hidden (its absence is not a lock), and shown again on a rig that has the row; only what
// bindLock hid is shown again (a node the page hides itself keeps its own state)
test('a control with no row on this rig is hidden, not locked; a rig that has the row shows it again', async () => {
  const { setVerbs } = await import('../web/control/verbmsg.js');
  const { VERB_ROWS } = await import('./control_rows.mjs');
  const crank = JSON.parse(readFileSync(new URL('./verb_rows_crank.json', import.meta.url), 'utf8'));
  const b = document.createElement('button');
  b.hidden = false;
  setVerbs(crank);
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
