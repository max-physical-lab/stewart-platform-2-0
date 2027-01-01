// The control page's status line (web/control/status.js) from host frames.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { balanceInputs, progress, status } from '../web/control/status.js';
import { makeInflight } from 'hwc/control/proto/inflight.js';
import { policy } from 'hwc/control/policy.js';
import { setConfirmTable } from 'hwc/control/proto/confirm.js';
import { CONFIRM_TABLE } from '../web/control/plan.js';

setConfirmTable(CONFIRM_TABLE); // this machine's confirmation table (plan.js), as the page sets it

// the judge the host sends (tests/hello_rows.json, pinned by tests/test_hello_rows.py), so no test hardcodes settle
const HELLO = JSON.parse(readFileSync(new URL('./hello_rows.json', import.meta.url), 'utf8'));

// the machine on by default (a running fixture: power is the host's, and a frame with none reads unknown); a test that means another state sets it
const frame = (host = {}, sim = { rt: 1, behind: false, ball: null }) => ({
  host: { mode: 'stream', pose: [0, 0, 0, 0, 0, 0], setpoint: [0, 0, 0, 0, 0, 0], unreachable: false,
    move: null, script: null, est: null, power: { state: 'on', drives: [], fault: null }, ...host }, rt: sim?.rt, sim: sim && (({ rt, ...rest }) => rest)(sim) }); // rt: a top-level key (hwc/1)

test('a refused setpoint outranks everything', () => {
  assert.equal(status(frame({ unreachable: true, move: { progress: 0.5, T: 1 } }), { mode: 'move' }).tone, 'alarm');
  assert.equal(status(frame({ unreachable: true }), { mode: 'balance' }).text, 'out of reach');
});

test('a machine still booting has no reads yet: starting, not a pose lost', () => {
  const booting = { lost: 'no encoder reads yet', power: { state: 'booting', drives: [], fault: null } };
  assert.equal(status(frame(booting), { mode: 'idle' }).text, 'starting');
  assert.equal(status(frame({ ...booting, power: { state: 'off', drives: [], fault: null } }), { mode: 'idle' }).text,
    'off');
});

test('stream and move: moving, at target, ready, following', () => {
  assert.equal(status(frame({ move: { progress: 0.42, T: 1 } }), { mode: 'move' }).text, 'moving');
  assert.equal(status(frame(), { mode: 'stream', goal: [0, 0, 0.01, 0, 0, 0] }).text, 'at target');
  assert.equal(status(frame(), { mode: 'move', goal: [5, 0, 0, 0, 0, 0] }).text, 'ready');
  assert.equal(status(frame(), { mode: 'stream', goal: [5, 0, 0, 0, 0, 0] }).text, 'following');
});

test('script: ready, going home, running, done', () => {
  const s = (elapsed) => status(frame({ script: elapsed === null ? null : { name: 'sway', elapsed, T: 3 } }), { mode: 'script' }).text;
  assert.deepEqual([s(null), s(-0.2), s(1), s(3.1)], ['ready', 'going home', 'running', 'done']);
});

test('balance: no ball, looking for the ball, balancing, balanced; a real machine has no world to ask', () => {
  const b = (host, sim) => status(frame(host, sim), { mode: 'balance', target: [0, 0], settle: HELLO.judge.settle }).text;
  assert.equal(b({}), 'no ball');
  assert.equal(b({}, { rt: 1, ball: { pos: [0, 0, 0] } }), 'looking for the ball');
  assert.equal(b({}, null), 'looking for the ball'); // no sim part: the host cannot know there is no ball
  assert.equal(b({ est: { pos: [6, 0], vel: [0, 0] } }), 'balancing');
  assert.equal(b({ est: { pos: [1, 1], vel: [0, 0] } }), 'balanced');
});

test('balance from a real hello: instruments maps it through balanceInputs, so r < hello.judge.settle is balanced', () => {
  // realframe's hello as the page gets it: balance without settle, the judge at the top level
  const hello = { balance: { target: [0, 0], tiltMax: 12 }, judge: HELLO.judge };
  const at = (r) => status(frame({ est: { pos: [r, 0], vel: [0, 0] } }), { mode: 'balance', goal: null, ...balanceInputs(hello) }).text;
  assert.equal(at(HELLO.judge.settle - 0.5), 'balanced');
  assert.equal(at(HELLO.judge.settle + 0.5), 'balancing');
  // no judge in the hello: not judged, never a silent 'balancing'
  const unjudged = status(frame({ est: { pos: [0, 0], vel: [0, 0] } }), { mode: 'balance', goal: null, ...balanceInputs({ balance: hello.balance }) });
  assert.equal(unjudged.text, 'not judged');
});

test('progress: a move, a script past its move home, else none', () => {
  assert.deepEqual(progress(frame({ move: { progress: 0.5, T: 2 } })), { f: 0.5, label: '1.0 / 2.0 s' });
  assert.equal(progress(frame({ script: { name: 'x', elapsed: -0.1, T: 2 } })), null);
  assert.deepEqual(progress(frame({ script: { name: 'x', elapsed: 3, T: 2 } })), { f: 1, label: '2.0 / 2.0 s' });
  assert.equal(progress(frame()), null);
});

test('a mode asked for is shown until the host carries it, or until it gives up', () => {
  // the store the mode frame reads (web/control/main.js): the asked mode while it asks, else the host's
  let t = 0; const timers = [];
  const s = makeInflight({ now: () => t, after: (ms, fn) => { const x = { at: t + ms, fn, live: true }; timers.push(x); return () => { x.live = false; }; } });
  const seen = (host) => s.askedValues('mode')?.mode ?? host;
  assert.equal(seen('stream'), 'stream'); // nothing asked: the host's
  s.begin('mode', { mode: 'move' });
  assert.equal(seen('stream'), 'move'); // an older frame does not undo it
  t = 100;
  s.frame({ host: { mode: 'move' } }); // the host has it
  assert.equal(seen('balance'), 'balance'); // later changes (another page) are followed
  s.begin('mode', { mode: 'script' });
  t = 2200; // a mode's wait is the planning one (a certification of its way in): still asking at the short wait
  for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); }
  assert.equal(seen('balance'), 'script', 'the certification is pending at the short wait: the asked mode is still shown');
  t = 100 + policy.inflight.planning; // the wait began at t 100: never shown by the host: the planning wait ends it, and the host's mode is followed again
  for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); }
  assert.equal(seen('balance'), 'balance'); // lapsed, follow it
});

test('a page draws its own sliders while the host says the target is its', async () => {
  const { leader } = await import('hwc/control/sync.js');
  let t = 0;
  const l = leader(500, () => t);
  l.hello(3);
  assert.ok(!l.leads(null) && !l.leads(5));
  l.sent();
  assert.ok(l.leads(5)); // just sent: the frames have not caught up
  t = 600;
  assert.ok(l.leads(3) && !l.leads(5)); // another page took it over
  l.hello(4); // reconnected: a new id (ids only grow), its own last send forgotten
  assert.ok(!l.leads(3));
});

test('a move or a way in being planned is said as such', () => {
  assert.equal(status(frame({ mode: 'move', certifying: { move: [0, 0, 30, 0, 0, 0] } }), { mode: 'move', goal: [0, 0, 30, 0, 0, 0] }).text,
    'planning');
  assert.equal(status(frame({ mode: 'hold', certifying: { mode: 'balance', stage: 'the straight line', percent: 40 } }), { mode: 'balance' }).text,
    'planning'); // a mode's way in: not "no ball" while it is planned
});

