// A refusal ends only the ask it answers (web/control/proto/inflight.js refuse): the host echoes the `ask` sequence cmd.run stamped on the command
// (web/control/proto/cmd.js). A late refusal of an older ask (its wait lapsed, or the page was cleared, and the command was asked again) ends nothing;
// a refusal with no ask ends nothing. The refusals are the host's own (tests/fixtures/refusals.json, via tests/host_refusals.mjs).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { hostRefusal, refuseByHost } from './host_refusals.mjs';

useVerbRows(); // the page's rows: its commands are built from them
install();
const { cmd } = await import('../web/control/proto/cmd.js');
const { inflight } = await import('../web/control/proto/inflight.js');
const { policy } = await import('../web/control/policy.js');

// a clock the test moves: a wait lapses when its time passes (inflight.useClock)
function fakeClock() {
  let t = 0;
  const timers = [];
  return {
    now: () => t,
    after: (ms, fn) => { const x = { at: t + ms, fn, dead: false }; timers.push(x); return () => { x.dead = true; }; },
    advance(ms) { t += ms; for (const x of timers) if (!x.dead && x.at <= t) { x.dead = true; x.fn(); } },
  };
}

const ENABLE = { type: 'power', action: 'enable' };
function askOf(sent) { return sent.at(-1).ask; }

test('each ask is stamped with its own positive sequence on the wire, and a message the page did not ask carries none', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const sent = [];
    const send = (m) => { sent.push(m); return true; };
    cmd.run(send, 'power', 'enable', {}, () => {});
    fk.advance(policy.inflight.ask + 1);
    cmd.run(send, 'power', 'enable', {}, () => {});
    const [a, b] = sent.map((m) => m.ask);
    assert.ok(Number.isInteger(a) && a >= 1 && Number.isInteger(b) && b > a, `seq ${a} then ${b}`);
    assert.deepEqual(Object.keys(sent[0]).sort(), ['action', 'ask', 'type']);
  } finally { restore(); }
});

test('a late refusal of a lapsed ask does not end the ask asked again (the stale refusal of a new ask)', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const sent = [];
    cmd.run((m) => { sent.push(m); return true; }, 'power', 'enable', {}, () => {});
    const old = askOf(sent);
    fk.advance(policy.inflight.ask + 1);
    assert.equal(inflight.get('power.enable').state, 'timeout', 'the first ask lapsed');
    cmd.run((m) => { sent.push(m); return true; }, 'power', 'enable', {}, () => {});
    assert.equal(inflight.get('power.enable').state, 'asking', 'asked again');
    refuseByHost(ENABLE, { ask: old }); // the old answer arrives late
    assert.equal(inflight.get('power.enable').state, 'asking', 'the new ask is not ended by the old refusal');
    refuseByHost(ENABLE, { ask: askOf(sent) });
    assert.equal(inflight.get('power.enable').state, 'refused', 'the refusal of the new ask ends it');
  } finally { restore(); }
});

test('after clear() (a new session), a stale refusal of the cleared ask ends nothing', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const sent = [];
    cmd.run((m) => { sent.push(m); return true; }, 'power', 'enable', {}, () => {});
    const old = askOf(sent);
    inflight.clear();
    cmd.run((m) => { sent.push(m); return true; }, 'power', 'enable', {}, () => {});
    refuseByHost(ENABLE, { ask: old });
    assert.equal(inflight.get('power.enable').state, 'asking', 'the new ask stands');
  } finally { restore(); }
});

test('a refusal with no ask, or an ask the page never sent, ends nothing (the wait lapses)', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    cmd.run(() => true, 'power', 'enable', {}, () => {});
    refuseByHost(ENABLE, { ask: undefined });
    refuseByHost(ENABLE, { ask: 0 });
    refuseByHost(ENABLE, { ask: 999999 });
    assert.equal(inflight.get('power.enable').state, 'asking');
    fk.advance(policy.inflight.ask + 1);
    assert.equal(inflight.get('power.enable').state, 'timeout', 'nothing ended it: the wait lapses');
  } finally { restore(); }
});

test('a reboot\'s stale refusal ends no leg: leg 4\'s ask is ended only by leg 4\'s own refusal', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const sent = [];
    const send = (m) => { sent.push(m); return true; };
    cmd.run(send, 'power', 'reboot', { leg: 2 }, () => {});
    cmd.run(send, 'power', 'reboot', { leg: 4 }, () => {});
    const leg2 = sent[0].ask, leg4 = sent[1].ask;
    refuseByHost({ type: 'power', action: 'reboot', leg: 4 }, { ask: leg2 }); // leg 2's seq names leg 4's key: nothing
    assert.equal(inflight.get('power.reboot.4').state, 'asking');
    refuseByHost({ type: 'power', action: 'reboot', leg: 4 }, { ask: leg4 });
    assert.equal(inflight.get('power.reboot.4').state, 'refused');
    assert.equal(inflight.get('power.reboot.2').state, 'asking', 'leg 2 is untouched');
  } finally { restore(); }
});

test('the host fixture carries the ask it echoes (one for each refused command)', () => {
  assert.ok(Number.isInteger(hostRefusal(ENABLE).ask) && hostRefusal(ENABLE).ask >= 1);
});
