// The control page's status line (web/control/status.js) from host frames.
import assert from 'node:assert/strict';
import test from 'node:test';
import { progress, status } from '../web/control/status.js';

const frame = (host = {}, sim = { rt: 1, behind: false, ball: null }) => ({
  host: { mode: 'stream', pose: [0, 0, 0, 0, 0, 0], setpoint: [0, 0, 0, 0, 0, 0], unreachable: false,
    move: null, script: null, est: null, ...host }, rt: sim?.rt, sim: sim && (({ rt, ...rest }) => rest)(sim) }); // rt: a top-level key (hwc/1)

test('a refused setpoint outranks everything', () => {
  assert.equal(status(frame({ unreachable: true, move: { progress: 0.5, T: 1 } }), { mode: 'move' }).tone, 'alarm');
  assert.equal(status(frame({ unreachable: true }), { mode: 'balance' }).text, 'holding');
});

test('a machine still booting has no reads yet: booting, not a pose lost', () => {
  const booting = { lost: 'no encoder reads yet', power: { state: 'booting', drives: [], fault: null } };
  assert.equal(status(frame(booting), { mode: 'idle' }).text, 'booting');
  assert.equal(status(frame({ ...booting, power: { state: 'off', drives: [], fault: null } }), { mode: 'idle' }).text,
    'pose unknown');
});

test('stream and move: moving, at target, waiting, tracking', () => {
  assert.equal(status(frame({ move: { progress: 0.42, T: 1 } }), { mode: 'move' }).text, 'moving 42 %');
  assert.equal(status(frame(), { mode: 'stream', goal: [0, 0, 0.01, 0, 0, 0] }).text, 'at target');
  assert.equal(status(frame(), { mode: 'move', goal: [5, 0, 0, 0, 0, 0] }).text, 'waiting for Go');
  assert.equal(status(frame(), { mode: 'stream', goal: [5, 0, 0, 0, 0, 0] }).text, 'tracking');
});

test('script: ready, going home, running, done', () => {
  const s = (elapsed) => status(frame({ script: elapsed === null ? null : { name: 'sway', elapsed, T: 3 } }), { mode: 'script' }).text;
  assert.deepEqual([s(null), s(-0.2), s(1), s(3.1)], ['ready', 'going home', 'running sway', 'done']);
});

test('balance: no ball, looking, balancing, balanced; a real machine has no world to ask', () => {
  const b = (host, sim) => status(frame(host, sim), { mode: 'balance', target: [0, 0], settle: 5 }).text;
  assert.equal(b({}), 'no ball');
  assert.equal(b({}, { rt: 1, ball: { pos: [0, 0, 0] } }), 'looking');
  assert.equal(b({}, null), 'looking'); // no sim part: the host cannot know there is no ball
  assert.equal(b({ est: { pos: [6, 0], vel: [0, 0] } }), 'balancing');
  assert.equal(b({ est: { pos: [1, 1], vel: [0, 0] } }), 'balanced');
});

test('catch: the host plan in its own words until the hand-off, then Balance', () => {
  const c = (phase, more = {}, sim) => status(frame({ t: 1, catch: { phase, caught: 0, events: [], est: null, ...more } }, sim),
    { mode: 'catch', target: [0, 0], settle: 5 });
  assert.equal(c('approaching').text, 'going home');
  assert.match(c('waiting').say, /Place a ball/);
  assert.match(c('approaching', { zWait: 84.73 }).say, /up to the wait height \(z 84\.7 mm\)/);
  assert.match(c('waiting', {}, { rt: 1, ball: { pos: [0, 0, 0] } }).say, /watching for a ball/);
  assert.match(c('watching', { est: { vel: [0, 0, -300] } }).say, /300 mm\/s/);
  const plan = c('planned', { caught: 2, events: [{ kind: 'touch', t: 0.9, v: 500 }, { kind: 'dock', t: 1.05, v: 380 }] });
  assert.equal(plan.text, 'dock planned');
  assert.match(plan.say, /in 50 ms at 380 mm\/s.*\(2 caught\)/);
  assert.equal(plan.own, true); // the drop follower keeps out of it
  assert.equal(c('seated').tone, 'fine');
  assert.equal(c('balancing', { est: undefined }).text, 'no ball'); // Balance's words from the hand-off on
});

test('rally: the hits so far, and a rally that ended says how and waits for the serve', () => {
  const r = (phase, rally, more = {}) => status(frame({ ret: { phase, struck: 3, binding: null, rally: { streak: 0, end: null, last: null, ...rally }, ...more } }),
    { mode: 'rally' });
  assert.equal(r('approaching', {}).text, 'approaching');
  assert.match(r('waiting', {}).say, /Serve/);
  assert.equal(r('planned', { streak: 12 }).text, 'planned (12 hits)');
  assert.equal(r('planned', { streak: 12 }).tone, 'hot');
  const ended = r('waiting', { end: 'miss', last: 31 });
  assert.match(ended.say, /rally ended \(a strike the ball did not meet\) after 31: serve again/);
  assert.match(r('waiting', { end: 'lost', last: 7 }).say, /the ball was lost\) after 7/);
  assert.match(r('watching', {}, { binding: 'reach' }).say, /reach binds/);
});

test('the detail says how fast the simulation runs, or nothing simulated', () => {
  assert.match(status(frame({}, { rt: 0.8, behind: true, ball: null }), { mode: 'stream' }).detail, /×0\.80 \(this computer is behind\)/);
  assert.equal(status(frame({}, null), { mode: 'stream' }).detail, 'host stream');
});

test('progress: a move, a script past its move home, else none', () => {
  assert.deepEqual(progress(frame({ move: { progress: 0.5, T: 2 } })), { f: 0.5, label: '1.00/2.00 s' });
  assert.equal(progress(frame({ script: { name: 'x', elapsed: -0.1, T: 2 } })), null);
  assert.deepEqual(progress(frame({ script: { name: 'x', elapsed: 3, T: 2 } })), { f: 1, label: '2.00/2.00 s' });
  assert.equal(progress(frame()), null);
});

test('a mode asked for is shown until the host carries it, or until it gives up', async () => {
  const { pending } = await import('../web/control/sync.js');
  let t = 0;
  const p = pending(2000, () => t);
  assert.equal(p.see('stream'), 'stream'); // nothing asked: the host's
  p.ask('move');
  assert.equal(p.see('stream'), 'move'); // an older frame does not undo it
  t = 100;
  assert.equal(p.see('move'), 'move'); // the host has it
  assert.equal(p.see('balance'), 'balance'); // later changes (another page) are followed
  p.ask('script');
  t = 2200;
  assert.equal(p.see('balance'), 'balance'); // never shown by the host: refused, follow it
});

test('a page draws its own sliders while the host says the target is its', async () => {
  const { leader } = await import('../web/control/sync.js');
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

test('a way out being certified, and a leg folded past its toggle, are said as such', () => {
  assert.equal(status(frame({ mode: 'move', certifying: { move: [0, 0, 30, 0, 0, 0] } }), { mode: 'move', goal: [0, 0, 30, 0, 0, 0] }).text,
    'planning way out… ');
  const c = status(frame({ mode: 'hold', certifying: { mode: 'balance', stage: 'the straight line', percent: 40 } }), { mode: 'balance' });
  assert.equal(c.text, 'planning way out… 40 %'); // a mode's way in: not "no ball" while it is planned
  assert.match(c.say, /^the straight line:/);
  const folded = { lost: 'leg 4 is folded through the line of the rod', folded: [4], power: { state: 'off', drives: [], fault: null } };
  const s = status(frame(folded), { mode: 'idle' });
  assert.equal(s.text, 'leg folded');
  assert.match(s.say, /leg 4 is folded/);
});
