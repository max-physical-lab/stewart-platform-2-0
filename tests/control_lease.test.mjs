// The lease chip (web/control/lease.js; host/session/leasing.py): its words for each holder, the message its button sends,
// two presses to take a live lease, one to claim a lapsed one, and the renewal: only while this page drives and is seen.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from 'hwc/control/proto/inflight.js';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them

install();
const { ARM_MS, leaseView, makeLease, takeMsg } = await import('hwc/control/lease.js');
const WHO = 'playground'; // this page's claim name (lease.js makeLease's who, as page.js passes it)
const F = (holder, ttl = 5, who = null) => ({ lease: { holder, who, ttl } });

test('the chip: nobody, you, an agent live (its lead names it), a lapsed holder reads nobody', () => {
  const free = leaseView(F(null, null), 3, WHO);
  assert.deepEqual([free.free, free.mine, free.lead, takeMsg(free)], [true, false, null, null]);
  assert.equal(free.text, 'nobody');
  const mine = leaseView(F(3), 3, WHO);
  assert.deepEqual([mine.text, mine.mine, mine.lead, takeMsg(mine)], ['you', true, null, null]);
  const live = leaseView(F(7, 2.4, 'bench'), 3, WHO);
  assert.equal(live.text, 'an agent');
  assert.equal(live.lead, '#7 bench');
  assert.deepEqual(takeMsg(live, WHO), { type: 'claim', action: 'take', who: WHO });
  const lapsed = leaseView(F(7, 0), 3, WHO);
  assert.equal(lapsed.text, 'nobody');
  assert.deepEqual(takeMsg(lapsed, WHO), { type: 'claim', who: WHO });
  assert.equal(leaseView(null, 3, WHO).free, true, 'no frame yet: nobody');
});

test('a hold on the bench: an agent has the machine whoever leads, this page too, and two presses take it (#1886)', () => {
  for (const [holder, ttl] of [[null, null], [7, 0], [7, 4], [3, 4]]) {
    const v = leaseView({ lease: { holder, who: null, ttl, held: true } }, 3, WHO);
    assert.deepEqual([v.text, v.mine, v.free, !!v.lead], ['an agent', false, false, true], `holder ${holder}, ttl ${ttl}`);
    assert.deepEqual(takeMsg(v, WHO), { type: 'claim', action: 'take', who: WHO });
  }
  const sent = [];
  const l = makeLease({ who: 'playground', send: (m) => sent.push(m), clock: () => 0, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  l.frame({ lease: { holder: null, who: null, ttl: null, held: true } });
  const take = l.root.querySelector('button');
  assert.equal(take.hidden, false);
  take.dispatchEvent(new Event('click'));
  assert.deepEqual([sent.length, take.textContent], [0, 'Sure?']);
  take.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'claim', action: 'take', who: WHO }]);
  inflight.clear();
  l.frame({ lease: { holder: 3, who: WHO, ttl: 5, held: false } });
  assert.deepEqual([l.view().text, take.hidden], ['you', true]);
});

test('Take control: two presses within ARM_MS hand it over; one press claims a lapsed lease', () => {
  let t = 0;
  const sent = [];
  const l = makeLease({ who: 'playground', send: (m) => sent.push(m), clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame(F(7, 4));
  assert.equal(take.hidden, false);
  take.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), []);
  assert.equal(take.textContent, 'Sure?');
  t += ARM_MS + 1;
  take.dispatchEvent(new Event('click')); // too late: armed anew
  assert.deepEqual(sent.map(noAsk), []);
  t += 100;
  take.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'claim', action: 'take', who: WHO }]);
  l.frame(F(7, 0));
  const before = sent.length;
  take.dispatchEvent(new Event('click')); // the take still waits (no frame showed us holding): busy, its press is swallowed
  assert.equal(sent.length, before, 'a press while the take waits does not re-send');
  inflight.clear(); // the take's wait lapses here (no frame or reply came)
  take.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'claim', who: WHO });
  l.frame(F(3));
  assert.equal(take.hidden, true, 'mine: nothing to take');
});

test('the renewal: a claim each leaseRenewS while this page drives and is visible; none hidden, free, another\'s or down', () => {
  let t = 0, seen = true, up = true;
  const sent = [], ticks = [];
  const l = makeLease({ who: 'playground', send: (m) => sent.push(m), up: () => up, visible: () => seen, clock: () => t, every: (fn) => ticks.push(fn) });
  l.hello({ you: 3, leaseRenewS: 1 });
  assert.equal(ticks.length, 1, 'one timer: a paused session sends no frames');
  l.frame(F(null, null));
  l.frame(F(7));
  assert.equal(sent.length, 0);
  l.frame(F(3));
  assert.deepEqual(sent.map(noAsk), [{ type: 'claim', who: WHO }]);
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

test('no arming: the chip has no Arm agents button, whatever a hello says (user 11-30: agents drive under the lease, the user is told aloud)', () => {
  const l = makeLease({ who: 'playground', send: () => {}, visible: () => true, clock: () => 0, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  assert.ok(!l.root.querySelectorAll('button').some((b) => b.getAttribute('data-verb') === 'agent.arm' || b.textContent === 'Arm agents'));
});

test('the renewal is due each leaseRenewS and at most a quarter late: a claim just before its due time does not wait a whole interval', () => {
  // the page's timer ticks at its own cadence (hello); a frame at 2001 ms claims (lastClaim 2001); a tick at 4000 ms is 1999 ms later
  // (not due) and the next tick at 6000 ms claims: a gap of ~2× the interval. The tick must be fast enough that a renewal is never a
  // whole interval late.
  let t = 0;
  const claims = [], timers = [];
  const l = makeLease({ who: 'playground', send: (m) => { if (m.type === 'claim') claims.push(t); }, up: () => true, visible: () => true, clock: () => t,
    every: (fn, ms) => { timers.push({ fn, ms }); return timers.length; } });
  l.hello({ you: 3, leaseRenewS: 2 }); // renewMs 2000
  const renewMs = 2000;
  const tickMs = timers[0].ms;
  for (t = 1; t <= 20000; t++) {
    if (t === 2001) l.frame(F(3)); // a frame at 2001 ms (the page drives): a claim
    if (t % tickMs === 0) timers[0].fn();
  }
  assert.ok(claims.length >= 8, `claims over 20 s: ${claims.length}`);
  for (let i = 1; i < claims.length; i++) {
    const gap = claims[i] - claims[i - 1];
    assert.ok(gap >= renewMs && gap <= renewMs * 1.25, `claims ${i - 1}→${i}: ${gap} ms (renewMs ${renewMs}, a quarter late at most)`);
  }
});
