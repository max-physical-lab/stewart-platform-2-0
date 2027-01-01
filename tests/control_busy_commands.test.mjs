import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The busy state of the commands a press starts and the host answers later (Phase 3 item 4 of the modularization plan): power.enable,
// power.release, claim.take (Take control), script (Run) and move (Go). Each one: the press shows busy on the very frame it
// is pressed (before any host reply), a second press while it asks is not sent, a frame that shows it or a host refusal ends the busy,
// and a lapse with no answer ends it too. Run is busy until the host answers (nothing is certified at a press) and Stop stays pressable. The clock is the in-flight store's: a fake one, moved by hand.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, confirmed, POWER_RIG } from './control_rows.mjs';
import { inflight } from 'hwc/control/proto/inflight.js';
import { policy } from 'hwc/control/policy.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { ARM_MS } from 'hwc/control/ui.js';
import { refuseByHost } from './host_refusals.mjs';
import { fakeClock } from './control_fakes.mjs';

install();
useVerbRows(); // the page's rows: every command is built from them
const CLK = fakeClock();
inflight.useClock(CLK); // the in-flight lapse runs on this clock (a test moves it)
beforeEach(() => inflight.clear()); // each test is a fresh page

const { powerCard } = await import('hwc/control/power.js');
const { makeLease } = await import('hwc/control/lease.js');
const WHO = 'playground'; // this page's claim name (lease.js makeLease's who, as page.js passes it)
const { scriptCard } = await import('hwc/control/scriptcard.js');
const { movePanel } = await import('hwc/control/move.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const byVerb = (root, v) => root.querySelectorAll('button').find((b) => b.getAttribute('data-verb') === v);
const byText = (root, t) => root.querySelectorAll('button').find((b) => b.textContent === t);
const busy = (b) => b.getAttribute('aria-busy') === 'true';
const click = (b) => b.dispatchEvent(new Event('click'));
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const live = (state, can) => ({ host: { power: P(state) }, power_can: can });
const HOST = (f) => ({ host: f });
const ALLOW = { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: { legs: [2] } };
// the wire's ask (web/control/proto/cmd.js) is not what these assert: the messages are compared without it
const noAsk = ({ ask: _ask, ...m }) => m;

test('power.enable: busy on the press frame; a second press is not sent; the frame that shows the drives enabling ends it', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(noAsk(m)), { ...POWER_RIG, clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'enable' }] });
  c.frame(live('off', ALLOW));
  const en = byVerb(c.root, 'power.enable');
  click(en);
  assert.deepEqual(sent, [{ type: 'power', action: 'enable' }]);
  assert.equal(busy(en), true, 'the same frame as the press');
  assert.equal(en.textContent, 'Enabling…');
  click(en);
  assert.equal(sent.length, 1, 'a second press while it asks is not sent');
  c.frame(live('off', ALLOW)); // a frame with no enabling state: still asking
  assert.equal(busy(en), true);
  confirmed(HOST({ power: P('enabling') })); // the host shows it
  c.frame(live('enabling', ALLOW));
  assert.equal(busy(en), false);
  assert.equal(en.textContent, 'Enable');
});

test('Enable says that the plate moves: its title before the press, the card\'s line while the drives come on', () => {
  const c = powerCard(desk, () => {}, { ...POWER_RIG, clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'enable' }] });
  c.frame(live('off', ALLOW));
  assert.match(byVerb(c.root, 'power.enable').title, /the plate first moves about 3 mm and back/);
  assert.doesNotMatch(c.root.textContent, /plate moves/);
  c.frame(live('enabling', { ...ALLOW, enable: 'state_not_allowed' }));
  assert.match(c.root.textContent, /Checking the legs: the plate moves about 3 mm/);
  for (const state of ['on', 'clearing', 'booting']) { // nothing is checked there, and the plate stands still
    c.frame(live(state, { ...ALLOW, enable: 'state_not_allowed' }));
    assert.doesNotMatch(c.root.textContent, /Checking/, state);
  }
});

test('power.enable: a host refusal ends the busy and the card says why; a lapse with no answer ends it too', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(noAsk(m)), { ...POWER_RIG, clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'enable' }] });
  c.frame(live('off', ALLOW));
  const en = byVerb(c.root, 'power.enable');
  click(en);
  assert.equal(busy(en), true);
  refuseByHost({ type: 'power', action: 'enable' }); // the host's refusal, routed by the page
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
  const c = powerCard(desk, (m) => sent.push(noAsk(m)), { ...POWER_RIG, clock: () => t, later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'release' }] });
  c.frame(live('on', ALLOW));
  const rel = byVerb(c.root, 'power.release');
  click(rel);
  assert.deepEqual(sent, [], 'the first press arms');
  assert.equal(busy(rel), false);
  t += 100;
  click(rel);
  assert.deepEqual(sent, [{ type: 'power', action: 'release' }]);
  assert.equal(busy(rel), true, 'busy on the sending press');
  assert.equal(rel.textContent, 'Releasing…');
  click(rel);
  assert.equal(sent.length, 1, 'no resend while it asks');
  confirmed(HOST({ power: P('off') }));
  c.frame(live('off', ALLOW));
  assert.equal(busy(rel), false);
  assert.equal(rel.textContent, 'Release');
});

test('claim.take: two presses within ARM_MS send; busy on the sending press; the frame that shows this page holding it ends it', () => {
  const sent = [];
  let t = 0;
  const l = makeLease({ who: 'playground', send: (m) => sent.push(noAsk(m)), clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  click(take);
  assert.deepEqual(sent, []);
  assert.equal(take.textContent, 'Sure?');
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

test('claim.take: another playground tab holding the lease does not end this page\'s busy; this page holding it (hello.you) does', () => {
  const sent = [];
  let t = 0;
  const l = makeLease({ who: 'playground', send: (m) => sent.push(noAsk(m)), clock: () => t, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  click(take);
  t += 100;
  click(take);
  assert.equal(busy(take), true);
  confirmed({ lease: { holder: 8, who: WHO, ttl: 5 } }); // a second playground tab (page #8) holds it: not this page
  l.frame({ lease: { holder: 8, who: WHO, ttl: 5 } });
  assert.equal(busy(take), true, 'the same name on another page confirms nothing');
  confirmed({ lease: { holder: 3, who: WHO, ttl: 5 } });
  assert.equal(busy(take), false, 'this page (#3) holds it: confirmed');
});

test('claim.take: a host refusal ends the busy; the armed label reverts by the clock with no frame (bug d)', () => {
  const sent = [];
  let t = 0;
  const laters = [];
  const later = (fn, ms) => laters.push({ fn, ms }); // the label's one-shot revert (no standing timer for it)
  const l = makeLease({ who: 'playground', send: (m) => sent.push(noAsk(m)), clock: () => t, every: () => 0, later });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  click(take);
  assert.equal(take.textContent, 'Sure?');
  assert.equal(laters.at(-1).ms, ARM_MS, 'the armed label asks for its revert at ARM_MS');
  t += ARM_MS + 1; // no frame
  laters.at(-1).fn();
  assert.equal(take.textContent, 'Take control', 'the armed label reverts at ARM_MS');
  click(take); // press 2 re-arms
  assert.equal(take.textContent, 'Sure?');
  t += 100;
  click(take); // press 3 sends
  assert.equal(sent.length, 1);
  assert.equal(busy(take), true);
  refuseByHost({ type: 'claim', action: 'take' });
  assert.equal(busy(take), false, 'refused: idle');
});

test('Run: press is busy on the same frame with Starting…; a second press is not sent; Stop stays pressable', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(noAsk(m)), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }, { name: 'fast', duration_us: 2e6 }]);
  const run = byVerb(c.root, 'script'), stop = byVerb(c.root, 'stopScript');
  click(run);
  assert.deepEqual(sent, [{ type: 'script', name: 'routine', routine: 'sway' }]);
  assert.equal(busy(run), true);
  assert.equal(run.textContent, 'Starting…');
  click(run);
  assert.equal(sent.length, 1, 'locked against double press');
  assert.notEqual(stop.getAttribute('aria-disabled'), 'true', 'Stop is pressable while Run asks');
  click(stop);
  assert.deepEqual(sent.at(-1), { type: 'stopScript' }, 'Stop is sent');
});

test('Run: the running script ends the busy (started); a refusal ends it and shows on the card', () => {
  const c = scriptCard(() => {}, undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  const run = byVerb(c.root, 'script');
  click(run);
  const started = { host: { script: { name: 'routine', elapsed: 0, T: 5 } } };
  confirmed(started);
  c.frame(started);
  assert.equal(busy(run), false, 'running: idle');
  assert.equal(run.textContent, 'Run');
  click(run);
  inflight.refuse('script', null, inflight.get('script').ask);
  c.failed('script: Enable it first');
  assert.equal(busy(run), false);
  assert.match(c.root.textContent, /Enable it first/, 'refused: the words on the script card');
});

test('Go: the planning shows on the press frame; the certifying percent shows its progress; a refusal ends it', () => {
  const sent = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (target, speed) => cmd.run((m) => sent.push(noAsk(m)), 'move', null, { target, speed }),
    getTarget: () => [1, 2, 3, 0, 0, 0] });
  const [job] = p.notes;
  p.tail[1].dispatchEvent(new Event('click'));
  assert.equal(sent.length, 1);
  assert.match(job.textContent, /^Planning/, 'the same frame as the press');
  p.progress(null, { kind: 'move', name: 'move', percent: 40 });
  assert.match(job.textContent, /40 %/);
  p.failed('the target is out of reach');
  assert.equal(job.hidden, true, 'refused: the row is gone');
});

test('Run: a run shows as running from its first tick (no way home), then done', () => {
  const c = scriptCard(() => {}, undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  const mini = c.mini;
  const f = (elapsed) => ({ host: { script: { name: 'routine', elapsed, T: 5 } } });
  c.frame(f(0));
  assert.equal(mini.textContent, 'routine running');
  c.frame(f(5));
  assert.equal(mini.textContent, 'routine done');
});

test('Stop and E-stop: a click burst (50 in 100 ms) is one press; a press after stopRepeat sends; they are independent; a refusal resets the next press', () => {
  const sent = [];
  const sc = scriptCard((m) => sent.push(noAsk(m)), undefined, laneFor());
  sc.routines([{ name: 'sway', duration_us: 5e6 }]);
  const pc = powerCard(desk, (m) => sent.push(noAsk(m)), { ...POWER_RIG, clock: () => CLK.now(), later: () => 0 });
  pc.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'stop' }] });
  pc.frame(live('on', ALLOW));
  const stop = byVerb(sc.root, 'stopScript'), run = byVerb(sc.root, 'script'), estop = byVerb(pc.root, 'power.stop');
  const stops = () => sent.filter((m) => m.type === 'stopScript').length;
  const estops = () => sent.filter((m) => m.type === 'power' && m.action === 'stop').length;
  for (let i = 0; i < 50; i++) { if (i) CLK.advance(2); click(stop); }
  assert.equal(stops(), 1, 'a held key or a click burst is one Stop');
  click(estop);
  assert.equal(estops(), 1, 'E-stop is not blocked by a Stop asking');
  for (let i = 0; i < 10; i++) click(estop);
  assert.equal(estops(), 1, 'an E-stop burst is one E-stop');
  CLK.advance(policy.inflight.stopRepeat);
  click(stop);
  assert.equal(stops(), 2, 'a press at stopRepeat from the first is sent (the host brakes again)');
  click(run);
  CLK.advance(policy.inflight.stopRepeat);
  click(stop);
  assert.equal(stops(), 3, 'Stop is sent while Run asks');
  inflight.refuse('stopScript', null, inflight.get('stopScript').ask); // the host refused it: the next press is sent at once
  click(stop);
  assert.equal(stops(), 4, 'a refused Stop does not collapse the next press');
  assert.equal(busy(run), true, 'Run still asks: Stop did not end it');
});
