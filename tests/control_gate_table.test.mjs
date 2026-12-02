// The page's one gate (web/control/gate/gate.js) against the host's verb policy, row by row: for every verb row the host publishes
// (tests/verb_rows.json: lease, drives, pausedOk, stopNow) and every state (link × paused × another page's lease × power off), the
// reason the gate gives is the host's own refusal order (link, pause, lease, power), and a stop never waits for a state.
// The expectation is written from the host's policy words (verbs.py: lease "free", paused_ok, drives, stop_now), not from the code.
import assert from 'node:assert/strict';
import test from 'node:test';
import { useVerbRows, VERB_ROWS } from './control_rows.mjs';
useVerbRows();

const { createGate, isStop, LEASED, WHY } = await import('../web/control/gate/gate.js');
const { rowOf } = await import('../web/control/verbmsg.js');

const STATES = [];
for (const up of [true, false]) for (const paused of [false, true]) for (const lead of [null, '#7 agent']) for (const off of [false, true]) STATES.push({ up, paused, lead, off });
const gateIn = (s, readiness = null) => createGate(() => ({ ...s, readiness, row: rowOf }));

// the host's order: no link; the pause (a row not taken while paused); another page's lease (a lease row); power off (a drives row,
// not the power's own verbs nor calibration: those are the host's state machine); a stop (free, stopNow, or drives+free) is none of these
function hostSays(row, s) {
  if (!s.up) return WHY.down;
  if (row.stopNow || (row.drives && row.lease === 'free')) return null;
  if (!row.pausedOk && s.paused) return WHY.paused;
  if (row.lease !== 'free' && s.lead) return LEASED(s.lead);
  if (row.drives && row.type !== 'power' && row.type !== 'calrun' && s.off) return WHY.off;
  return null;
}

test('every host row, every state: the gate gives the host\'s own refusal and its order', () => {
  let checked = 0;
  for (const row of VERB_ROWS) for (const s of STATES) {
    assert.equal(gateIn(s).why(row), hostSays(row, s), `${row.type}.${row.action ?? ''} ${JSON.stringify(s)}`);
    checked += 1;
  }
  assert.equal(checked, VERB_ROWS.length * 16);
});

test('a stop is never locked by a state: only the link can refuse it (power.stop, stopScript, calrun.job.stop)', () => {
  const stops = VERB_ROWS.filter((r) => isStop(r));
  assert.deepEqual(stops.map((r) => `${r.type}.${r.action ?? ''}`).sort(), ['calrun.job.stop', 'power.stop', 'stopScript.']);
  for (const row of stops) for (const s of STATES) {
    const why = gateIn(s).why(row);
    assert.equal(why, s.up ? null : WHY.down, `${row.type} ${JSON.stringify(s)}`);
  }
});

test('the named controls the gate now locks: Script, Calibrate writes, bench moves, Disturb Apply, timescale, Collision check', () => {
  const off = { up: true, paused: false, lead: null, off: true };
  const paused = { up: true, paused: true, lead: null, off: false };
  const led = { up: true, paused: false, lead: '#7 agent', off: false };
  // Script: Run waits for the power and the pause; its Stop never does
  assert.equal(gateIn(off).why('script'), WHY.off);
  assert.equal(gateIn(paused).why('script'), WHY.paused);
  assert.equal(gateIn(led).why('script'), LEASED('#7 agent'));
  assert.equal(gateIn(off).why('stopScript'), null, 'Stop stays available while a script runs');
  // Calibrate writes: a trim, a fit, a zero are the calibration's (the drives may be off: calrun.current is off-only), and wait on the pause
  assert.equal(gateIn(off).why('calrun.trim'), null);
  assert.equal(gateIn(paused).why('calrun.trim'), WHY.paused);
  assert.equal(gateIn(led).why('calrun.zero.apply'), LEASED('#7 agent'));
  // Disturb Apply (sim.disturb: not taken while paused); timescale is taken while paused (lease only); End loads (sim.undisturb) never
  assert.equal(gateIn(paused).why('sim.disturb'), WHY.paused);
  assert.equal(gateIn(paused).why('sim.timescale'), null);
  assert.equal(gateIn(led).why('sim.timescale'), LEASED('#7 agent'));
  assert.equal(gateIn(led).why('sim.undisturb'), null);
  // Collision check and Move's Go: a move, drives: power and pause hold it
  assert.equal(gateIn(off).why('move'), WHY.off);
  assert.equal(gateIn(paused).why('move'), WHY.paused);
});

test('power: Enable is the power\'s own (no power reason), Release is taken paused, Release is not the lease\'s when free', () => {
  const off = { up: true, paused: false, lead: null, off: true };
  assert.equal(gateIn(off).why('power.enable'), null);
  assert.equal(gateIn({ up: true, paused: true, lead: null, off: false }).why('power.enable'), WHY.paused);
  assert.equal(gateIn({ up: true, paused: true, lead: null, off: false }).why('power.release'), null);
});

test('mode readiness: a mode waits for its row first, then for what the host says it misses (hello.readiness)', () => {
  const readiness = { rev: 3, modes: { balance: { ok: false, missing: [{ code: 'calib', why: 'no calibration' }] }, idle: { ok: true, missing: [] } } };
  const ok = { up: true, paused: false, lead: null, off: false };
  assert.equal(gateIn(ok, readiness).why('mode:balance'), 'no calibration');
  assert.equal(gateIn(ok, readiness).why('mode:idle'), null);
  assert.equal(gateIn(ok, readiness).why('mode:nowhere'), 'nowhere: not on this machine');
  assert.equal(gateIn({ ...ok, paused: true }, readiness).why('mode:balance'), WHY.paused, 'the row\'s reason first');
});

test('the gate reads its facts fresh at each ask, and subscribers hear changed()', () => {
  let s = { up: true, paused: false, lead: null, off: false };
  const g = createGate(() => ({ ...s, row: rowOf }));
  const heard = [];
  const off = g.on(() => heard.push(g.why('move')));
  assert.equal(g.why('move'), null);
  s = { ...s, paused: true };
  assert.equal(g.why('move'), WHY.paused, 'no changed() needed for the next ask');
  g.changed();
  assert.deepEqual(heard, [WHY.paused]);
  off();
  g.changed();
  assert.equal(heard.length, 1);
});
