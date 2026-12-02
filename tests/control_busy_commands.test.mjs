// The busy state of the commands the power card and the Take control chip start and the host answers later (Phase 3 item 4 of the
// modularization plan): power.enable, power.release, power.reboot, claim.take. Each one: the press shows busy on the very frame it is
// pressed (before any host reply), a second press while it asks is not sent, a frame that shows it or a host refusal ends the busy, and
// a lapse with no answer ends it too. The clock is the in-flight store's: a fake one, moved by hand.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';
import { policy } from '../web/control/policy.js';
import { ARM_MS } from '../web/control/ui.js';

install();
useVerbRows(); // the page's rows: every command is built from them
const CLK = fakeClock();
inflight.useClock(CLK); // the in-flight lapse runs on this clock (a test moves it)
beforeEach(() => inflight.clear()); // each test is a fresh page

function fakeClock() {
  let t = 0;
  const timers = [];
  return {
    now: () => t,
    after: (ms, fn) => { const x = { at: t + ms, fn, live: true }; timers.push(x); return () => { x.live = false; }; },
    advance(ms) { t += ms; for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); } },
  };
}
const { powerCard } = await import('../web/control/power.js');
const { makeLease, WHO } = await import('../web/control/lease.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const byVerb = (root, v) => root.querySelectorAll('button').find((b) => b.attrs['data-verb'] === v);
const byText = (root, t) => root.querySelectorAll('button').find((b) => b.textContent === t);
const busy = (b) => b.getAttribute('aria-busy') === 'true';
const click = (b) => b.dispatch('click');
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const HOST = (f) => ({ host: f });
const ALLOW = { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: { legs: [2] } };

test('power.enable: busy on the press frame; a second press is not sent; the frame that shows the drives enabling ends it', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'enable' }] });
  c.frame(P('off'), ALLOW);
  const en = byVerb(c.root, 'power.enable');
  click(en);
  assert.deepEqual(sent, [{ type: 'power', action: 'enable' }]);
  assert.equal(busy(en), true, 'the same frame as the press');
  assert.equal(en.textContent, 'enabling…');
  click(en);
  assert.equal(sent.length, 1, 'a second press while it asks is not sent');
  c.frame(P('off'), ALLOW); // a frame with no enabling state: still asking
  assert.equal(busy(en), true);
  confirmed(HOST({ power: P('enabling') })); // the host shows it
  c.frame(P('enabling'), ALLOW);
  assert.equal(busy(en), false);
  assert.equal(en.textContent, 'Enable');
});

test('power.enable: a host refusal ends the busy and the card says why; a lapse with no answer ends it too', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'enable' }] });
  c.frame(P('off'), ALLOW);
  const en = byVerb(c.root, 'power.enable');
  click(en);
  assert.equal(busy(en), true);
  inflight.refuse('power', 'enable'); // what refusals.refused does with the host's refusal
  c.failed('the machine is moving (stop, let it come to rest)');
  assert.equal(busy(en), false, 'refused: idle');
  assert.match(c.root.textContent, /the machine is moving/, 'refused: the words are on the card');
  click(en);
  assert.equal(busy(en), true);
  CLK.advance(policy.inflight.ask); // no frame, no refusal: the wait lapses
  assert.equal(busy(en), false, 'lapse: idle');
  assert.equal(sent.length, 2, 'a press after the lapse is sent again');
});

test('power.release: two presses (the first arms, no busy); the second is busy and ends on the frame that shows the drives off', () => {
  const sent = [];
  let t = 0;
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => t, later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'release' }] });
  c.frame(P('on'), ALLOW);
  const rel = byVerb(c.root, 'power.release');
  click(rel);
  assert.deepEqual(sent, [], 'the first press arms');
  assert.equal(busy(rel), false);
  t += 100;
  click(rel);
  assert.deepEqual(sent, [{ type: 'power', action: 'release' }]);
  assert.equal(busy(rel), true, 'busy on the sending press');
  assert.equal(rel.textContent, 'releasing…');
  click(rel);
  assert.equal(sent.length, 1, 'no resend while it asks');
  confirmed(HOST({ power: P('off') }));
  c.frame(P('off'), ALLOW);
  assert.equal(busy(rel), false);
  assert.equal(rel.textContent, 'Release');
});

test('power.reboot: the leg asked is busy until the lapse; another leg is its own command', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'reboot' }] });
  c.frame(P('off'), { ...ALLOW, reboot: { legs: [2, 3] } });
  const r2 = byText(c.root, 'Reboot L2');
  click(r2);
  assert.deepEqual(sent, [{ type: 'power', action: 'reboot', leg: 2 }]);
  assert.equal(busy(r2), true, 'the leg pressed is busy the same frame');
  CLK.advance(policy.inflight.ask);
  assert.equal(busy(r2), false, 'no frame answers a reboot: the lapse ends it');
});

test('claim.take: two presses within ARM_MS send; busy on the sending press; the frame that shows this page holding it ends it', () => {
  const sent = [];
  let t = 0;
  const l = makeLease({ send: (m) => sent.push(m), clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  click(take);
  assert.deepEqual(sent, []);
  assert.equal(take.textContent, 'Confirm take');
  t += 100;
  click(take);
  assert.deepEqual(sent, [{ type: 'claim', action: 'take', who: WHO }]);
  assert.equal(busy(take), true, 'the same frame as the sending press');
  click(take);
  assert.equal(sent.length, 1, 'a re-press while it asks is not sent');
  confirmed({ lease: { holder: 3, who: WHO, ttl: 5 } });
  l.frame({ lease: { holder: 3, who: WHO, ttl: 5 } });
  assert.equal(busy(take), false, 'confirmed: idle');
});

test('claim.take: a host refusal ends the busy; the armed label reverts by the clock with no frame (bug d)', () => {
  const sent = [];
  let t = 0;
  const ticks = [];
  const l = makeLease({ send: (m) => sent.push(m), clock: () => t, every: (fn) => ticks.push(fn) });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  click(take);
  assert.equal(take.textContent, 'Confirm take');
  t += ARM_MS + 1; // no frame
  ticks[0]();
  assert.equal(take.textContent, 'Take control', 'the armed label reverts at ARM_MS');
  click(take); // press 2 re-arms
  assert.equal(take.textContent, 'Confirm take');
  t += 100;
  click(take); // press 3 sends
  assert.equal(sent.length, 1);
  assert.equal(busy(take), true);
  inflight.refuse('claim', 'take');
  assert.equal(busy(take), false, 'refused: idle');
});

