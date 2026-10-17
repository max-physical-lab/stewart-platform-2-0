// The control page's status line (web/control/status.js) from host frames.
import assert from 'node:assert/strict';
import test from 'node:test';
import { progress, SETTLE_MM, status } from '../web/control/status.js';

const frame = (host = {}, sim = { rt: 1, behind: false, ball: null }) => ({
  host: { mode: 'stream', pose: [0, 0, 0, 0, 0, 0], setpoint: [0, 0, 0, 0, 0, 0], unreachable: false, blocked: false,
    move: null, script: null, est: null, ...host }, sim });

test('a refused setpoint outranks everything', () => {
  assert.equal(status(frame({ unreachable: true, move: { progress: 0.5, T: 1 } }), { mode: 'move' }).tone, 'alarm');
  assert.equal(status(frame({ blocked: true }), { mode: 'balance' }).text, 'holding');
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
  const b = (host, sim) => status(frame(host, sim), { mode: 'balance', target: [0, 0] }).text;
  assert.equal(b({}), 'no ball');
  assert.equal(b({}, { rt: 1, ball: { pos: [0, 0, 0] } }), 'looking');
  assert.equal(b({}, null), 'looking'); // no sim part: the host cannot know there is no ball
  assert.equal(b({ est: { pos: [SETTLE_MM + 1, 0], vel: [0, 0] } }), 'balancing');
  assert.equal(b({ est: { pos: [1, 1], vel: [0, 0] } }), 'balanced');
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
