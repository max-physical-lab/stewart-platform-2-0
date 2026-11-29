// The lease chip (web/control/lease.js; host/leasing.py, 12 §3.1): its words for each holder, the message its button sends,
// two presses to take a live lease, one to claim a lapsed one, and the renewal: only while this page drives and is seen.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { ARM_MS, WHO, leaseView, makeLease, takeMsg } = await import('../web/control/lease.js');
const F = (holder, ttl = 5, who = null) => ({ lease: { holder, who, ttl } });

test('the chip: free, mine, another page live (its who, its seconds), another page lapsed', () => {
  const free = leaseView(F(null, null), 3);
  assert.deepEqual([free.free, free.mine, free.lead, takeMsg(free)], [true, false, null, null]);
  assert.match(free.text, /your first command takes control/);
  const mine = leaseView(F(3), 3);
  assert.deepEqual([mine.text, mine.mine, mine.lead, takeMsg(mine)], ['you drive', true, null, null]);
  const live = leaseView(F(7, 2.4, 'bench'), 3);
  assert.equal(live.text, '#7 bench drives · 2.4 s');
  assert.equal(live.lead, '#7 bench');
  assert.deepEqual(takeMsg(live), { type: 'claim', action: 'take', who: WHO });
  const lapsed = leaseView(F(7, 0), 3);
  assert.equal(lapsed.text, '#7 agent: lapsed');
  assert.deepEqual(takeMsg(lapsed), { type: 'claim', who: WHO });
  assert.equal(leaseView(null, 3).free, true, 'no frame yet: nobody');
});

test('Take control: two presses within ARM_MS hand it over; one press claims a lapsed lease', () => {
  let t = 0;
  const sent = [];
  const l = makeLease({ send: (m) => sent.push(m), clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame(F(7, 4));
  assert.equal(take.hidden, false);
  take.dispatch('click');
  assert.deepEqual(sent, []);
  assert.equal(take.textContent, 'Confirm take');
  t += ARM_MS + 1;
  take.dispatch('click'); // too late: armed anew
  assert.deepEqual(sent, []);
  t += 100;
  take.dispatch('click');
  assert.deepEqual(sent, [{ type: 'claim', action: 'take', who: WHO }]);
  l.frame(F(7, 0));
  take.dispatch('click');
  assert.deepEqual(sent.at(-1), { type: 'claim', who: WHO });
  l.frame(F(3));
  assert.equal(take.hidden, true, 'mine: nothing to take');
});

test('the renewal: a claim each leaseRenewS while this page drives and is visible; none hidden, free, another\'s or down', () => {
  let t = 0, seen = true, up = true;
  const sent = [], ticks = [];
  const l = makeLease({ send: (m) => sent.push(m), up: () => up, visible: () => seen, clock: () => t, every: (fn) => ticks.push(fn) });
  l.hello({ you: 3, leaseRenewS: 1 });
  assert.equal(ticks.length, 1, 'one timer: a paused session sends no frames');
  l.frame(F(null, null));
  l.frame(F(7));
  assert.equal(sent.length, 0);
  l.frame(F(3));
  assert.deepEqual(sent, [{ type: 'claim', who: WHO }]);
  t += 500; ticks[0]();
  assert.equal(sent.length, 1, 'not before leaseRenewS');
  t += 600; ticks[0]();
  assert.equal(sent.length, 2);
  seen = false;
  t += 5000; ticks[0]();
  assert.equal(sent.length, 2, 'hidden: the lease lapses, an agent may claim it');
  seen = true; up = false; ticks[0]();
  assert.equal(sent.length, 2, 'no link: nothing to send');
});

test('Arm agents: only on a hub with the gate, two presses while visible; the chip counts the arming down', async () => {
  const { ARM_MIN, armText } = await import('../web/control/lease.js');
  let t = 0, seen = true;
  const sent = [];
  const l = makeLease({ send: (m) => sent.push(m), visible: () => seen, clock: () => t, every: () => 0 });
  const arm = () => l.root.querySelectorAll('button').find((b) => b.attrs['data-verb'] === 'agent.arm');
  l.hello({ you: 3, leaseRenewS: 1, agentArm: null });
  assert.equal(arm().hidden, true, 'the sim, an emulator without the gate');
  l.hello({ you: 3, leaseRenewS: 1, agentArm: { until: null, by: null, left: 0 } });
  assert.equal(arm().hidden, false);
  seen = false;
  arm().dispatch('click'); arm().dispatch('click');
  assert.deepEqual(sent, [], 'a hidden page never arms');
  seen = true;
  arm().dispatch('click');
  assert.equal(arm().textContent, 'Confirm arm');
  t += 100;
  arm().dispatch('click');
  assert.deepEqual(sent, [{ type: 'agent', action: 'arm', minutes: ARM_MIN }]);
  assert.equal(armText({ until: 1, by: 'playground', left: 125.4 }), 'agents armed 2:05');
  assert.equal(armText({ until: null, by: null, left: 0 }), 'agents not armed');
  assert.equal(armText(null), '');
});
