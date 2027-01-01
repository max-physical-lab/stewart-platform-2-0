// The page's Stop set is the host's. The host's verb table marks each Stop with `stop` (hello.verbs, tests/verb_rows.json); the page's isStop
// (web/control/proto/cmd.js: its confirm entry's stop) must agree for every row, with no exception: every host Stop has a page sender and a
// confirm entry (power.stop, stopScript, calrun job.stop). A Stop is never locked (DV8) and is confirmed as power.stop is.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { VERB_ROWS, useVerbRows } from './control_rows.mjs';

install();
useVerbRows();
const { confirmOf, keyOf } = await import('hwc/control/proto/confirm.js');
const { CONFIRM_TABLE: CONFIRM } = await import('../web/control/plan.js');
const { isStop } = await import('hwc/control/proto/cmd.js');
const { createGate, isStop: gateIsStop } = await import('hwc/control/gate/gate.js');
const { rowOf } = await import('hwc/control/verbmsg.js');

const act = (r) => r.action ?? null;
const hostStops = VERB_ROWS.filter((r) => r.stop === true).map((r) => keyOf(r.type, act(r)));
const pageSent = hostStops;

test('the host marks its Stops, and the page\'s isStop agrees row by row', () => {
  assert.ok(hostStops.length >= 3, `the host has Stops: ${hostStops.join(', ')}`);
  for (const r of VERB_ROWS) assert.equal(isStop(r.type, act(r)), r.stop === true, `${keyOf(r.type, act(r))}: the page's Stop set is the host's`);
});

test('the confirm table\'s Stops are the host\'s Stops (one set, derived from the host)', () => {
  const pageStops = Object.keys(CONFIRM).filter((k) => CONFIRM[k].stop === true).sort();
  assert.deepEqual(pageStops, [...pageSent].sort());
});

test('each page Stop is confirmed like power.stop: asked, re-armed on a repeat, its own timeout', () => {
  for (const k of pageSent) {
    const e = confirmOf(k);
    assert.equal(e.stop, true, `${k} is a stop`);
    assert.equal(e.rearm, true, `${k} re-arms: a repeat is sent`);
    assert.equal(e.timeout, confirmOf('power.stop').timeout, `${k} waits as power.stop does`);
  }
});

test('no host Stop is ever locked: a paused or unlinked page still lets each through (DV8)', () => {
  const gate = createGate(() => ({ up: false, paused: true, off: true, state: 'off', lead: 'other', readiness: null, row: rowOf }));
  for (const r of VERB_ROWS.filter((x) => x.stop === true)) {
    assert.equal(gateIsStop(r), true, `${keyOf(r.type, act(r))}: the gate's isStop reads the host's field`);
    assert.equal(gate.why(keyOf(r.type, act(r))), null, `${keyOf(r.type, act(r))} is never locked`);
  }
});
