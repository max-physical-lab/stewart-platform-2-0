// The page's one gate (web/control/gate/gate.js) against the host's verb policy, row by row. The expectation is written from the
// host's own order (admit_common: the link, the lease; emuadmit: the pause; the handler: the machine's state) and from the published
// row fields only (tests/verb_rows.json: the crank-level rig's rows; tests/verb_rows_platform.json: the platform rig's): never from
// gate.js. A drift test fails if gate.js reads a row field the host does not publish.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { useVerbRows, VERB_ROWS } from './control_rows.mjs';
useVerbRows();

const { createGate, isStop, LEASED, WHY } = await import('../web/control/gate/gate.js');
const PLATFORM_ROWS = JSON.parse(readFileSync(new URL('./verb_rows_platform.json', import.meta.url), 'utf8'));
// the host's power vocabulary, read from its own contract (host/contract/verbs.py POWER_STATES): the page's accepted values follow it
const HOST_POWER = [...readFileSync(new URL('../host/contract/verbs.py', import.meta.url), 'utf8').match(/POWER_STATES = \(([^)]*)\)/)[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
const lookup = (rows) => (type, action) => rows.find((r) => r.type === type && (r.action ?? null) === (action ?? null)) ?? null;

const STATES = [];
for (const up of [true, false]) for (const paused of [false, true]) for (const lead of [null, '#7 agent']) for (const state of ['on', 'off', 'stopped']) STATES.push({ up, paused, lead, state });
const gateIn = (rows, s, readiness = null) => createGate(() => ({ ...s, off: s.state !== 'on', readiness, row: lookup(rows) }));

// the host's refusal order, from the published fields: a stop (the row's stop field) is never refused by the page (DV8: a press
// with no link is refused where it is shown); else no link; another page's lease (lease not free); the pause (not pausedOk); the machine's
// state (power: any | on | off | off-or-stopped)
const KNOWN_POWER = HOST_POWER;
function hostSays(row, s) {
  if (row.stop === true) return null; // the row's own field: a stop is never locked (gate.js isStop)
  if (!s.up) return WHY.down;
  if (row.lease !== 'free' && s.lead) return LEASED(s.lead);
  if (!row.pausedOk && s.paused) return WHY.paused;
  const power = row.power; // no default: a row with no power is undeclared, and an undeclared need locks
  if (!KNOWN_POWER.includes(power)) return `Power state need unknown: ${power}`; // fail closed
  if (power === 'on' && s.state !== 'on') return s.state === 'off' ? WHY.off : `Power is ${s.state}`;
  if (power === 'off' && s.state !== 'off') return `Power is ${s.state}: Release first`;
  if (power === 'off-or-stopped' && s.state !== 'off' && s.state !== 'stopped') return `Power is ${s.state}: Stop first`;
  if (power === 'on-or-stopped' && s.state !== 'on' && s.state !== 'stopped') return s.state === 'off' ? WHY.off : `Power is ${s.state}`;
  return null;
}

for (const [name, rows] of [['crank-level rig', VERB_ROWS], ['platform rig', PLATFORM_ROWS]]) {
  test(`${name}: every host row, every state: the gate gives the host's own refusal, in the host's order`, () => {
    let checked = 0;
    for (const row of rows) for (const s of STATES) {
      assert.equal(gateIn(rows, s).why({ type: row.type, action: row.action }), hostSays(row, s), `${row.type}.${row.action ?? ''} ${JSON.stringify(s)}`);
      checked += 1;
    }
    assert.equal(checked, rows.length * STATES.length);
  });
}

test('a stop is never locked (DV8: E-stop never disabled): not by the link, a state, a lease or a pause; every stop row is pausedOk', () => {
  for (const rows of [VERB_ROWS, PLATFORM_ROWS]) {
    const stops = rows.filter((r) => isStop(r));
    assert.deepEqual(stops.map((r) => `${r.type}.${r.action ?? ''}`).sort(), ['calrun.job.stop', 'power.stop', 'stopScript.']);
    for (const row of stops) {
      assert.equal(row.pausedOk, true, `${row.type}.${row.action ?? ''} is a stop: a paused simulation must take it`);
      for (const s of STATES) assert.equal(gateIn(rows, s).why({ type: row.type, action: row.action }), null, `${row.type}.${row.action ?? ''} ${JSON.stringify(s)}`);
    }
  }
});

test('the crank rig\'s run takes a stopped machine (start_run enables it); its stream and the platform\'s stream and script need on (the real ticks: test_gate_rows)', () => {
  const stopped = { up: true, paused: false, lead: null, state: 'stopped' };
  assert.equal(gateIn(VERB_ROWS, stopped).why('stream'), 'Power is stopped', 'the crank rig: a stopped tick drops the pose; the stream refuses it');
  assert.equal(gateIn(VERB_ROWS, stopped).why('script'), null, 'the crank rig: a stopped machine runs (start_run enables it)');
  assert.equal(gateIn(PLATFORM_ROWS, stopped).why('stream'), 'Power is stopped', 'the platform: on only');
  assert.equal(gateIn(PLATFORM_ROWS, stopped).why('script'), 'Power is stopped');
});

test('an unknown state need is locked, never open (fail closed), and the oracle says the same', () => {
  const rows = [{ type: 'bogus', action: null, lease: 'free', urgent: false, power: 'bogus', pausedOk: true, drives: false, stop: false }];
  const up = { up: true, paused: false, lead: null, state: 'on' };
  assert.equal(gateIn(rows, up).why('bogus'), 'Power state need unknown: bogus');
  assert.equal(hostSays(rows[0], up), 'Power state need unknown: bogus');
});

test('the calibration writes are locked by the machine state their handler checks (the three bugs of the first gate are gone)', () => {
  const off = { up: true, paused: false, lead: null, state: 'off' };
  const on = { ...off, state: 'on' };
  // calrun.current and restore need the drives off; zero.apply off or stopped; the crank rig's trim needs on, the platform's any
  assert.equal(gateIn(VERB_ROWS, on).why('calrun.current'), `Power is on: Release first`);
  assert.equal(gateIn(VERB_ROWS, off).why('calrun.restore'), null);
  assert.equal(gateIn(VERB_ROWS, on).why('calrun.restore'), `Power is on: Release first`);
  assert.equal(gateIn(VERB_ROWS, on).why('calrun.zero.apply'), `Power is on: Stop first`);
  assert.equal(gateIn(VERB_ROWS, { ...on, state: 'stopped' }).why('calrun.zero.apply'), null);
  assert.equal(gateIn(VERB_ROWS, off).why('calrun.trim'), WHY.off, 'the crank rig: the trim moves the rig, which must be on');
  assert.equal(gateIn(PLATFORM_ROWS, off).why('calrun.trim'), null, 'the platform rig: a trim is any state');
  assert.equal(gateIn(PLATFORM_ROWS, { ...off, paused: true }).why('calrun.trim'), WHY.paused, 'and waits for the pause');
});

test('Script: Run waits for the power and the pause; Stop never does; bench moves wait for the machine on', () => {
  const off = { up: true, paused: false, lead: null, state: 'off' };
  const paused = { up: true, paused: true, lead: null, state: 'on' };
  const led = { up: true, paused: false, lead: '#7 agent', state: 'on' };
  assert.equal(gateIn(VERB_ROWS, off).why('script'), WHY.off);
  assert.equal(gateIn(VERB_ROWS, paused).why('script'), WHY.paused);
  assert.equal(gateIn(VERB_ROWS, led).why('script'), LEASED('#7 agent'));
  assert.equal(gateIn(VERB_ROWS, off).why('stopScript'), null, 'Stop stays available while a script runs');
  assert.equal(gateIn(VERB_ROWS, off).why('move'), WHY.off);
  assert.equal(gateIn(VERB_ROWS, paused).why('move'), WHY.paused);
});

test('A hand (sim.disturb) waits for the pause; the timescale is taken while paused (the lease only)', () => {
  const paused = { up: true, paused: true, lead: null, state: 'on' };
  const led = { up: true, paused: false, lead: '#7 agent', state: 'on' };
  assert.equal(gateIn(VERB_ROWS, paused).why('sim.disturb'), WHY.paused);
  assert.equal(gateIn(VERB_ROWS, paused).why('sim.timescale'), null);
  assert.equal(gateIn(VERB_ROWS, led).why('sim.timescale'), LEASED('#7 agent'));
  assert.equal(gateIn(VERB_ROWS, led).why('sim.preview'), null);
});

test('power: Enable is the power\'s own (any state), Release is taken paused', () => {
  const off = { up: true, paused: false, lead: null, state: 'off' };
  assert.equal(gateIn(VERB_ROWS, off).why('power.enable'), null);
  assert.equal(gateIn(VERB_ROWS, { ...off, paused: true, state: 'on' }).why('power.enable'), WHY.paused);
  assert.equal(gateIn(VERB_ROWS, { ...off, paused: true, state: 'on' }).why('power.release'), null);
});

test('the vision Follow is locked by the pause and the lease, not by the power (the host stops an on machine itself)', () => {
  const on = { up: true, paused: false, lead: null, state: 'on' };
  assert.equal(gateIn(VERB_ROWS, { ...on, state: 'off' }).why('calrun.vision.follow'), null);
  assert.equal(gateIn(VERB_ROWS, { ...on, paused: true }).why('calrun.vision.follow'), WHY.paused);
  assert.equal(gateIn(VERB_ROWS, { ...on, lead: '#2 agent' }).why('calrun.vision.follow'), LEASED('#2 agent'));
});

test('mode readiness: a mode waits for its row first (the machine on: a known over-lock for Idle), then for what the host says it misses', () => {
  const readiness = { rev: 3, modes: { balance: { ok: false, missing: [{ code: 'calib', why: 'no calibration' }] }, idle: { ok: true, missing: [] } } };
  const ok = { up: true, paused: false, lead: null, state: 'on' };
  assert.equal(gateIn(VERB_ROWS, ok, readiness).why('mode:balance'), 'no calibration');
  assert.equal(gateIn(VERB_ROWS, ok, readiness).why('mode:idle'), null);
  assert.equal(gateIn(VERB_ROWS, { ...ok, state: 'stopped' }, readiness).why('mode:idle'), null, 'Idle is taken in any state (realcmd.mode): not locked after an E-stop');
  assert.equal(gateIn(VERB_ROWS, { ...ok, state: 'stopped' }, readiness).why('mode:balance'), 'Power is stopped', 'a run mode needs on');
  assert.equal(gateIn(VERB_ROWS, ok, readiness).why('mode:nowhere'), 'nowhere: not on this machine');
  assert.equal(gateIn(VERB_ROWS, { ...ok, paused: true }, readiness).why('mode:balance'), WHY.paused, 'the row\'s reason first');
});

test('the gate reads its facts fresh at each ask; subscribers hear changed(); an unsubscribed one hears nothing', () => {
  let s = { up: true, paused: false, lead: null, state: 'on' };
  const g = createGate(() => ({ ...s, off: s.state !== 'on', row: lookup(VERB_ROWS) }));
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
  assert.equal(g.subscribers(), 0);
});

test('drift: gate.js reads only the row fields the host publishes (hello.verbs)', () => {
  const src = readFileSync(new URL('../web/control/gate/gate.js', import.meta.url), 'utf8').replace(/\/\/.*$/gm, '');
  // every name a row is read by in gate.js: row / r / need (any spelling of the row, optional chaining included), a rowFor(...) call, and a
  // spread of a row with a key ({ ...row, power: ... }); the published fields are the union of every row's keys, both rigs
  const read = new Set([
    ...src.matchAll(/\b(?:row|r|need|rowFor\([^)]*\))\??\.([A-Za-z]+)/g),
    ...src.matchAll(/\{\s*\.\.\.row\s*,\s*([A-Za-z]+)\s*:/g),
  ].map((m) => m[1]));
  const published = new Set([...VERB_ROWS, ...PLATFORM_ROWS].flatMap((r) => Object.keys(r)));
  for (const f of read) assert.ok(published.has(f), `gate.js reads a row's ${f}, which hello.verbs does not publish`);
  assert.ok(read.has('power') && read.has('pausedOk') && read.has('lease') && read.has('stop'));
});

test('a stop is the row\'s stop field alone: a row with stop true and no stopNow or drives is never locked (the page reads the field, not a derivation)', () => {
  const row = { type: 'probe', action: null, stop: true, stopNow: false, drives: false, lease: 'other', pausedOk: false, power: 'on', rigs: 'both' };
  const down = { up: false, paused: true, lead: '#2', state: 'off' };
  assert.equal(gateIn([row], down).why('probe'), null, 'the gate: a stop is never locked');
  assert.equal(hostSays(row, down), null, 'the expectation reads row.stop too');
});

test('every row of both rigs declares a power need the host publishes; a row with none locks, never opens (#236)', () => {
  for (const [name, rows] of [['crank-level rig', VERB_ROWS], ['platform rig', PLATFORM_ROWS]]) {
    for (const row of rows) {
      if (row.stop === true) continue; // a stop is never locked, whatever its need
      assert.ok(HOST_POWER.includes(row.power), `${name}: ${row.type}.${row.action ?? ''} power ${JSON.stringify(row.power)} is not a host need`);
    }
  }
  const undeclared = { type: 'x', action: null, lease: 'free', pausedOk: true, stop: false };
  const gate = createGate(() => ({ up: true, paused: false, lead: null, state: 'on', off: false, readiness: null, row: () => undeclared }));
  assert.equal(gate.why('x'), 'Power state need unknown: (undeclared)');
});
