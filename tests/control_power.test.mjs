import { POWER_RIG } from './control_rows.mjs';
// What of the Machine window is this machine's: the messages the emulated hub is sent, and the Calibrate button (power/recovery.js).
// The card's own rules are tested in hw-console.
import { HELLO, ON, P, byLabel, card, desk, liveFrame, locked, powerCard, withoutAsk } from './control_power_card.mjs';
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true });
import assert from 'node:assert/strict';
import test from 'node:test';

const { createGate } = await import('hwc/control/gate/gate.js');
const { rowOf } = await import('hwc/control/verbmsg.js');

test('the page\'s power, lease and script messages are the ones tests/test_playground_emu.py sends the emulated hub', async () => {
  const { readFileSync } = await import('node:fs');
  const { steps } = JSON.parse(readFileSync(new URL('./fixtures/playground_msgs.json', import.meta.url), 'utf8'));
  const want = (pred) => steps.map((s) => s.msg).filter(pred);
  const { c, sent, tick } = card();
  c.frame(liveFrame(P('off'), { ...ON, enable: null }));
  byLabel(c.root, 'Enable').dispatchEvent(new Event('click'));
  byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
  byLabel(c.root, 'Release').dispatchEvent(new Event('click')); tick(100); byLabel(c.root, 'Sure?').dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(withoutAsk), want((m) => m.type === 'power'));
  const { makeLease } = await import('hwc/control/lease.js');
  const claims = [];
  const l = makeLease({ who: 'playground', send: (m) => claims.push(withoutAsk(m)), visible: () => true, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  l.frame({ lease: { holder: 3, who: 'playground', ttl: 5 } });
  assert.deepEqual(claims.map(withoutAsk), want((m) => m.type === 'claim'));
  const { scriptCard } = await import('hwc/control/scriptcard.js');
  const s = [], sc = scriptCard((m) => s.push(withoutAsk(m)), undefined, laneFor());
  sc.routines([{ name: 'sway', duration_us: 5e6 }]);
  byLabel(sc.root, 'Stop').dispatchEvent(new Event('click'));
  assert.deepEqual(s, want((m) => m.type === 'stopScript'));
});

test('Calibrate is locked by the gate while another page has control, and sends nothing; the machine being on does not lock it (it recovers from any pose)', () => {
  const card_ = (lead) => {
    const gate = createGate(() => ({ up: true, paused: false, lead, readiness: null, state: 'on', off: false, row: rowOf }));
    const sent = [];
    const c = powerCard(desk, (m) => sent.push(withoutAsk(m)), { ...POWER_RIG, clock: () => 0, later: () => 0, gate });
    c.hello(HELLO);
    c.frame(liveFrame(P('on')));
    return { c, sent, calibrate: byLabel(c.root, 'Calibrate') };
  };
  const { c, sent, calibrate } = card_('another page');
  assert.equal(locked(calibrate), true, 'locked by the lease at creation');
  c.gate(null); // the card's own reasons clear: the paint must not unlock the calibration button
  assert.equal(locked(calibrate), true, 'still locked: the card does not overwrite bindLock');
  calibrate.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [], 'a locked Calibrate sends nothing');
  assert.equal(locked(card_(null).calibrate), false, 'with the machine on and the lease free, Calibrate is open');
});
