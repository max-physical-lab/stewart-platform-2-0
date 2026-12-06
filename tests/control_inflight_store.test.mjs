import { laneFor } from './control_lane.mjs';
// The in-flight store's rules that the commands lean on (web/control/proto/inflight.js), on fake clocks: a frame confirms only what it
// received after the press (playout holds frames: arrivalStamped in web/control/link.js stamps them); a loop reads a shown run after a hello; a
// stale frame of a finished run confirms no new Run; a mode's certification is pending, not its answer; a Go the link refuses at once
// leaves no planning row; a shown command is not overwritten; Stop and E-stop are sent again; a float timescale is shown.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight, makeInflight } from '../web/control/proto/inflight.js';
import { policy } from '../web/control/policy.js';
import { cmd } from '../web/control/proto/cmd.js';
import { fakeClock } from './control_fakes.mjs';

install();
useVerbRows();
const CLK = fakeClock();
inflight.useClock(CLK);
beforeEach(() => inflight.clear());
const { scriptCard } = await import('../web/control/scriptcard.js');
const { movePanel } = await import('../web/control/move.js');
const { pauseControl } = await import('../web/control/pause.js');
const { arrivalStamped } = await import('../web/control/link.js');
const click = (b) => b.dispatchEvent(new Event('click'));
const button = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const verb = (root, v) => root.querySelectorAll('button').find((b) => b.getAttribute('data-verb') === v);
const checkbox = (root) => root.querySelectorAll('input').find((i) => i.getAttribute('type') === 'checkbox');

test('the loop goes on across a hello: a shown run stays shown when the new session ends the asking commands', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  checkbox(c.root).checked = true; // loop
  click(verb(c.root, 'script'));
  const running = { host: { script: { name: 'routine', elapsed: 1, T: 5 } } };
  confirmed(running);
  c.frame(running);
  inflight.clear(); // the hello (web/control/main.js forget)
  c.frame({ host: { script: { name: 'routine', elapsed: 5.6, T: 5 } } }); // ended, past T + LOOP_REST: looped
  assert.equal(sent.length, 2, 'the loop re-runs after the hello');
});

test('a stale frame of a finished run of the same script confirms no new Run; the host starting this one does', () => {
  const c = scriptCard(() => {}, undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  click(verb(c.root, 'script'));
  const stale = { host: { script: { name: 'routine', elapsed: 5, T: 5 } } };
  confirmed(stale);
  c.frame(stale);
  assert.equal(inflight.asking('script'), true, 'a finished run is not this one starting');
  const started = { host: { script: { name: 'routine', elapsed: 0, T: 5 } } };
  confirmed(started);
  assert.equal(inflight.get('script').state, 'shown');
});

test('a mode certification is pending, not its answer: the wait is the planning one, and only host.mode confirms it', () => {
  const sent = [];
  cmd.run((m) => sent.push(m), 'mode', null, { mode: 'move' });
  assert.equal(inflight.asking('mode'), true);
  const certifying = { host: { mode: 'idle', certifying: { kind: 'move', name: 'move', mode: 'move', stage: 'certifying', percent: 40 } } };
  confirmed(certifying);
  assert.equal(inflight.asking('mode'), true, 'a certifying frame is not the answer');
  CLK.advance(policy.inflight.ask); // 2 s: the short wait would have lapsed here
  assert.equal(inflight.asking('mode'), true, 'a certification waits the planning wait');
  confirmed({ host: { mode: 'move' } });
  assert.equal(inflight.get('mode').state, 'shown');
  assert.equal(sent.length, 1);
});

test('a frame received before the press is not its answer, even when playout hands it on after the press', () => {
  const old = inflight.arrive({ host: {}, paused: true }); // received, held by playout
  inflight.begin('sim.pause', { on: true }); // the press
  inflight.frame(old); // playout hands the older frame on now
  assert.equal(inflight.get('sim.pause').state, 'asking', 'an older frame confirms nothing');
  inflight.frame(inflight.arrive({ host: {}, paused: true })); // the host's answer
  assert.equal(inflight.get('sim.pause').state, 'shown');
});

test('the arrival stamp is kept outside the frame: a recorded or copied frame carries no field of the page', () => {
  const f = { host: {}, paused: true };
  inflight.arrive(f);
  assert.deepEqual(Object.keys(f), ['host', 'paused'], 'no rx field on the frame');
  assert.equal(JSON.stringify(f), '{"host":{},"paused":true}', 'the frame serialises as it arrived');
});

test('link.js stamps each frame on arrival (before playout holds it), so the store can tell an older frame from a newer one', () => {
  const got = [];
  const handOn = arrivalStamped({ push: (f) => got.push(f), tick: () => false });
  const a = {}, b = {};
  handOn.push(a);
  handOn.push(b);
  assert.ok(inflight.stampOf(a) >= 1 && inflight.stampOf(b) === inflight.stampOf(a) + 1, 'stamped in arrival order');
  assert.equal(got.length, 2, 'the frames still go on to the playout');
  assert.equal(handOn.tick(), false, 'the playout\'s own methods are kept');
});

test('a Go the link refuses at once leaves no planning row: the refusal ends the wait and clears the row', () => {
  let p = null;
  p = movePanel({ reason: laneFor(),  running: () => true,
    go: (target, speed) => cmd.run((m) => { inflight.refuse('move', null, {}, m.ask); p.failed('the target is out of reach'); }, 'move', null, { target, speed }),
    getTarget: () => [1, 2, 3, 0, 0, 0], check: () => {} });
  const [job] = p.notes;
  p.verdict('clear');
  click(p.tail[1]);
  assert.equal(job.hidden, true, 'refused at once: no planning row');
  assert.equal(inflight.get('move').state, 'refused');
});

test('the planned reply ends the Go wait (shown), and the row says it was planned in', () => {
  const sent = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (target, speed) => cmd.run((m) => sent.push(m), 'move', null, { target, speed }),
    getTarget: () => [1, 2, 3, 0, 0, 0], check: () => {} });
  const [, , info] = p.notes;
  p.verdict('clear');
  click(p.tail[1]);
  assert.equal(inflight.asking('move'), true);
  p.planned({ T: 1.25, Tmin: 0.5, binding: { kind: 'speed', leg: 2 } });
  assert.equal(inflight.get('move').state, 'shown', 'the planned reply is the answer');
  assert.match(info.textContent, /planned in/);
});

test('Pause: the press shows its asking state; the lapse with no frame repaints the host\'s state (through the store)', () => {
  const sent = [], keys = [];
  document.addEventListener = (type, fn) => { if (type === 'keydown') keys.push(fn); };
  document.body.replaceChildren();
  const press = (key) => keys.forEach((fn) => fn({ key, target: document.createElement('div'), preventDefault() {} }));
  const pc = pauseControl((on) => cmd.run((m) => sent.push(m.on), 'sim', 'pause', { on }), { up: () => true }); // web/control/main.js: the sim's pause through cmd.run
  pc.hello({ paused: false, t: 0 });
  assert.equal(pc.button.dataset.s, 'running');
  press('P');
  assert.deepEqual(sent, [true]);
  assert.equal(pc.button.dataset.s, 'pausing', 'the press is shown at once');
  CLK.advance(policy.inflight.ask);
  assert.equal(pc.button.dataset.s, 'running', 'the lapse repaints without a frame');
});

test('a shown command is not overwritten: a refusal or the lapse after the answer changes nothing', () => {
  const clk = fakeClock();
  const s = makeInflight(clk);
  s.begin('sim.pause', { on: true });
  s.resolve('sim.pause', 'shown');
  assert.equal(s.refuse('sim', 'pause'), false, 'a refusal of a shown command ends nothing');
  clk.advance(10 * policy.inflight.ask);
  assert.equal(s.get('sim.pause').state, 'shown', 'and its lapse never came');
});

test('the repeat policy: E-stop and Stop repeat after stopRepeat while they ask, a burst is one press; a state change already asking is not sent twice', () => {
  const sent = [];
  const send = (m) => sent.push(m);
  cmd.run(send, 'power', 'stop', {});
  cmd.run(send, 'power', 'stop', {}); // the same press (a burst, inside stopRepeat): not sent again
  assert.equal(sent.length, 1, 'E-stop: a burst is one press');
  CLK.advance(policy.inflight.stopRepeat);
  cmd.run(send, 'power', 'stop', {});
  assert.equal(sent.length, 2, 'E-stop: a repeat at stopRepeat is sent (never dropped)');
  cmd.run(send, 'stopScript', null, {});
  cmd.run(send, 'stopScript', null, {});
  assert.equal(sent.length, 3, 'Stop: a burst is one press');
  CLK.advance(policy.inflight.stopRepeat);
  cmd.run(send, 'stopScript', null, {});
  assert.equal(sent.length, 4, 'Stop: a repeat at stopRepeat is sent');
  cmd.run(send, 'power', 'reboot', { leg: 2 });
  cmd.run(send, 'power', 'reboot', { leg: 2 });
  assert.equal(sent.filter((m) => m.action === 'reboot').length, 1, 'a reboot already asking is not sent twice');
  cmd.run(send, 'cal', 'vision.measure', {});
  cmd.run(send, 'cal', 'vision.measure', {});
  assert.equal(sent.filter((m) => m.action === 'vision.measure').length, 2, 'a measurement asked again is the next one');
});

test('the timescale is shown at the float the host reports for the asked value (0.1 × 3 is not 0.3 exactly)', () => {
  const s = makeInflight(fakeClock());
  s.begin('sim.timescale', { k: 0.3 });
  s.frame({ k: 0.1 * 3 });
  assert.equal(s.get('sim.timescale').state, 'shown');
});

test('a compile that keeps telling its progress outlasts its wait; one the host goes silent on lapses a wait after its last word', () => {
  const key = 'routines.compile';
  const wait = policy.inflight.compile;
  assert.ok(inflight.begin(key, { gen: 'sweep', params: {}, req: 1 }));
  for (let k = 0; k < 4; k++) { CLK.advance(wait / 2); inflight.stir(key); } // (twice its wait in all, a word every half)
  assert.equal(inflight.get(key).state, 'asking', 'a walk that talks is waited for');
  CLK.advance(wait - 1);
  assert.equal(inflight.get(key).state, 'asking');
  CLK.advance(1);
  assert.equal(inflight.get(key).state, 'timeout', 'silent for its wait: lapsed');
  inflight.stir(key); // (a late word finds nothing asking)
  assert.equal(inflight.get(key).state, 'timeout');
});
