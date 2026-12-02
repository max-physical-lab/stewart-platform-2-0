// The page's Stop set is the host's. The host's verb table marks each Stop with `stop` (hello.verbs, tests/verb_rows.json); the page's isStop
// (web/control/proto/cmd.js: its confirm entry's stop) must agree for every row. The one host Stop with no page sender is listed here with the
// host's own reason; control_inflight.test.mjs pins that it has no confirm entry. A new host Stop, or a page sender added for this one, fails
// here until the list and the confirm table agree. A Stop is never locked (DV8) and is confirmed as power.stop is.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { VERB_ROWS, useVerbRows } from './control_rows.mjs';

install();
useVerbRows();
const { CONFIRM, confirmOf, keyOf } = await import('../web/control/proto/confirm.js');
const { isStop } = await import('../web/control/proto/cmd.js');
const { createGate, isStop: gateIsStop } = await import('../web/control/gate/gate.js');
const { rowOf } = await import('../web/control/verbmsg.js');

const NO_PAGE_SENDER = { 'calrun.job.stop': 'the host\'s verb table: "No page control sends it" (the CLI cal job-stop is the operator\'s stop)' };
const act = (r) => r.action ?? null;
const hostStops = VERB_ROWS.filter((r) => r.stop === true).map((r) => keyOf(r.type, act(r)));
const pageSent = hostStops.filter((k) => !(k in NO_PAGE_SENDER));

test('the host marks its Stops, and the page\'s isStop agrees row by row (the listed one aside)', () => {
  assert.ok(hostStops.length >= 3, `the host has Stops: ${hostStops.join(', ')}`);
  for (const r of VERB_ROWS) {
    const k = keyOf(r.type, act(r));
    assert.equal(isStop(r.type, act(r)), r.stop === true && !(k in NO_PAGE_SENDER), `${k}: the page's Stop set is the host's`);
  }
});

test('the confirm table\'s Stops are the host\'s Stops that have a page sender (one set, derived from the host)', () => {
  const pageStops = Object.keys(CONFIRM).filter((k) => CONFIRM[k].stop === true).sort();
  assert.deepEqual(pageStops, [...pageSent].sort());
  for (const k of Object.keys(NO_PAGE_SENDER)) {
    assert.ok(hostStops.includes(k), `${k} is a host Stop`);
    assert.equal(k in CONFIRM, false, `${k} has no confirm entry (it has no page sender)`);
  }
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
