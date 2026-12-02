// The busy state of the commands a press starts and the host answers later (Phase 3 item 4 of the modularization plan): power.enable,
// power.release, power.reboot, claim.take (Take control), script (Run) and move (Go). Each one: the press shows busy on the very frame it
// is pressed (before any host reply), a second press while it asks is not sent, a frame that shows it or a host refusal ends the busy,
// and a lapse with no answer ends it too. Run also shows its certification (certifying: percent, stage) and Stop stays pressable while
// it certifies. The clock is the in-flight store's: a fake one, moved by hand.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';
import { policy } from '../web/control/policy.js';
import { cmd } from '../web/control/proto/cmd.js';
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
const { scriptCard } = await import('../web/control/scriptcard.js');
const { movePanel } = await import('../web/control/move.js');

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

test('power.reboot: the leg asked is busy until the frame shows it booted (no longer among the legs a reboot takes), else the host\x27s give-up (25 s)', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => CLK.now(), later: () => 0 });
  c.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'reboot' }] });
  c.frame(P('off'), { ...ALLOW, reboot: { legs: [2, 3] } });
  const r2 = byText(c.root, 'Reboot L2');
  click(r2);
  assert.deepEqual(sent, [{ type: 'power', action: 'reboot', leg: 2 }]);
  assert.equal(busy(r2), true, 'the leg pressed is busy the same frame');
  confirmed({ power_can: { ...ALLOW, reboot: 'nothing_to_reboot' } });
  assert.equal(busy(r2), true, 'a frame with no reboot row confirms nothing');
  confirmed({ power_can: { ...ALLOW, reboot: { legs: [2, 3] } } });
  assert.equal(busy(r2), true, 'leg 2 still among the legs a reboot takes: not booted yet');
  confirmed({ power_can: { ...ALLOW, reboot: { legs: [3] } } });
  assert.equal(busy(r2), false, 'leg 2 booted (its angle known): confirmed');
  click(r2); // a press after the answer is a new one
  assert.equal(sent.length, 2, 'sent again once the first is answered');
  CLK.advance(policy.inflight.ask);
  assert.equal(busy(r2), true, 'no frame at the 2 s lapse: the reboot is still going, so it still asks');
  CLK.advance(policy.inflight.reboot - policy.inflight.ask);
  assert.equal(busy(r2), false, 'the host gives up at 25 s: the lapse ends it');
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

test('claim.take: another playground tab holding the lease does not end this page\'s busy; this page holding it (hello.you) does', () => {
  const sent = [];
  let t = 0;
  const l = makeLease({ send: (m) => sent.push(m), clock: () => t, every: () => 0 });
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
  const l = makeLease({ send: (m) => sent.push(m), clock: () => t, every: () => 0, later });
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
  click(take);
  assert.equal(take.textContent, 'Confirm take');
  assert.equal(laters.at(-1).ms, ARM_MS, 'the armed label asks for its revert at ARM_MS');
  t += ARM_MS + 1; // no frame
  laters.at(-1).fn();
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

test('Run: press is busy on the same frame with planning…; a second press is not sent; Stop stays pressable while it certifies', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m));
  c.configure({ sway: 'sways', fast: 'fast' });
  const run = byVerb(c.root, 'script'), stop = byVerb(c.root, 'stopScript');
  click(run);
  assert.deepEqual(sent, [{ type: 'script', name: 'sway' }]);
  assert.equal(busy(run), true);
  assert.equal(run.textContent, 'planning…');
  click(run);
  assert.equal(sent.length, 1, 'locked against double press');
  assert.notEqual(stop.getAttribute('aria-disabled'), 'true', 'Stop is pressable during certification');
  click(stop);
  assert.deepEqual(sent.at(-1), { type: 'stopScript' }, 'Stop is sent');
});

test('Run: the certification the frames say shows its percent, monotonic 0 → 100; a stage-only frame shows the stage', () => {
  const c = scriptCard(() => {});
  c.configure({ sway: 'sways' });
  const run = byVerb(c.root, 'script');
  click(run);
  const cert = (x) => ({ host: { script: null, certifying: { kind: 'script', name: 'sway', ...x } } });
  const seen = [];
  for (const p of [0, 35, 35, 80, 100]) {
    confirmed(cert({ stage: 'certify', percent: p }));
    c.frame(cert({ stage: 'certify', percent: p }));
    seen.push(run.textContent);
  }
  assert.deepEqual(seen, ['planning… 0 %', 'planning… 35 %', 'planning… 35 %', 'planning… 80 %', 'planning… 100 %']);
  confirmed(cert({ stage: 'the way is certified' }));
  c.frame(cert({ stage: 'the way is certified' }));
  assert.equal(run.textContent, 'planning… the way is certified', 'unmeasured: the stage name, no percent');
  assert.equal(busy(run), true);
});

test('Run: the running script ends the busy (certified and started); a refusal ends it and shows on the card', () => {
  const c = scriptCard(() => {});
  c.configure({ sway: 'sways' });
  const run = byVerb(c.root, 'script');
  click(run);
  const started = { host: { script: { name: 'sway', elapsed: 0, T: 5 } } };
  confirmed(started);
  c.frame(started);
  assert.equal(busy(run), false, 'running: idle');
  assert.equal(run.textContent, 'Run');
  click(run);
  inflight.refuse('script', null);
  c.failed('script refused: the way is not certified');
  assert.equal(busy(run), false);
  assert.match(c.root.textContent, /the way is not certified/, 'refused: the words on the script card');
});

test('Go: the planning shows on the press frame; the certifying percent shows its progress; a refusal ends it', () => {
  const sent = [];
  const p = movePanel({ running: () => true, go: (target, speed) => cmd.run((m) => sent.push(m), 'move', null, { target, speed }),
    getTarget: () => [1, 2, 3, 0, 0, 0], check: () => {} });
  const [job] = p.notes;
  p.verdict('clear');
  p.tail[1].dispatch('click');
  assert.equal(sent.length, 1);
  assert.match(job.textContent, /^planning · /, 'the same frame as the press');
  p.progress(null, { kind: 'move', name: 'move', percent: 40 });
  assert.match(job.textContent, /40 %/);
  p.failed('the target is out of reach');
  assert.equal(job.hidden, true, 'refused: the row is gone');
});

test('Run: the way home shows as going home (the host holds elapsed at 0 until the script starts), then running, then done', () => {
  const c = scriptCard(() => {});
  c.configure({ sway: 'sways' });
  const mini = c.mini;
  const f = (elapsed) => ({ host: { script: { name: 'sway', elapsed, T: 5 } } });
  c.frame(f(0));
  assert.equal(mini.textContent, 'sway going home');
  c.frame(f(0.5));
  assert.equal(mini.textContent, 'sway running');
  c.frame(f(5));
  assert.equal(mini.textContent, 'sway done');
});

test('Stop and E-stop: a click burst (50 in 100 ms) is one press; a press after stopRepeat sends; they are independent; a refusal resets the next press', () => {
  const sent = [];
  const sc = scriptCard((m) => sent.push(m));
  sc.configure({ sway: 'sways' });
  const pc = powerCard(desk, (m) => sent.push(m), { clock: () => CLK.now(), later: () => 0 });
  pc.hello({ powerWords: {}, verbs: [{ type: 'power', action: 'stop' }] });
  pc.frame(P('on'), ALLOW);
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
  inflight.refuse('stopScript', null); // the host refused it: the next press is sent at once
  click(stop);
  assert.equal(stops(), 4, 'a refused Stop does not collapse the next press');
  assert.equal(busy(run), true, 'Run still asks: Stop did not end it');
});

test('Run: a second press the store holds back keeps the certification the frames showed (cleared only by a Run that is sent)', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m));
  c.configure({ sway: 'sways' });
  const run = byVerb(c.root, 'script');
  click(run);
  const cert = (p) => ({ host: { script: null, certifying: { kind: 'script', name: 'sway', stage: 'certify', percent: p } } });
  confirmed(cert(35));
  c.frame(cert(35));
  assert.equal(run.textContent, 'planning… 35 %');
  click(run); // held back: not sent again
  assert.equal(sent.length, 1);
  assert.equal(run.textContent, 'planning… 35 %', 'the press changed nothing on the card');
  c.frame(cert(60)); // the next frame's percent is what it shows
  assert.equal(run.textContent, 'planning… 60 %');
});
