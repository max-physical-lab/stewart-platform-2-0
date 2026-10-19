// The replay page's player (web/replay/player.js): the state at any time interpolated between the recorded
// samples, a clock that runs at `speed` x real time while playing, the end, and a restart from it.
import assert from 'node:assert/strict';
import test from 'node:test';

let frame = null;
globalThis.requestAnimationFrame = (f) => { frame = f; return 1; };
const { makePlayer } = await import('../web/replay/player.js');

const six = (v) => [v, 0, 0, 0, 0, 0];
const legs = (v) => Array.from({ length: 6 }, () => [v, v, v, v, v, v]);
const R = Math.SQRT1_2;
// three samples, 1 s apart: x = 0, 10, 20 mm; the ball's quaternion turns 90 deg about z over the first second
const RUN = {
  t: [0, 1, 2],
  pose: [six(0), six(10), six(20)], setpoint: [six(0), six(5), six(10)],
  joints: [legs(0), legs(1), legs(3)], setpoint_joints: [legs(0), legs(0.5), legs(1)],
  truth: [six(0), six(10), six(20)], est: [[null, null], [4, 5], [6, 7]],
  ball_pos: [[0, 0, 0], [0, 1, 0], [0, 2, 0]], ball_quat: [[1, 0, 0, 0], [R, 0, 0, R], [0, 0, 0, 1]],
};

function player() {
  const frames = [];
  const p = makePlayer((s) => frames.push(s));
  p.load(RUN);
  return { p, frames, last: () => frames.at(-1) };
}
const step = (ms) => { const f = frame; frame = null; f(ms); }; // the page's next animation frame, at wall ms

test('load shows the first sample; a time between two is interpolated, joints leg by leg', () => {
  const { p, last } = player();
  assert.equal(last().t, 0);
  assert.deepEqual(last().pose, six(0));
  p.seek(1.5);
  assert.equal(last().i, 1);
  assert.deepEqual(last().pose, six(15));
  assert.deepEqual(last().setpoint, six(7.5));
  assert.equal(last().joints.length, 6);
  assert.deepEqual(last().joints[3], [2, 2, 2, 2, 2, 2]); // legs(1) .. legs(3), halfway
  assert.deepEqual(last().setpointJoints[0], [0.75, 0.75, 0.75, 0.75, 0.75, 0.75]);
  assert.deepEqual(last().ball.pos, [0, 1.5, 0]);
});

test('the ball\'s quaternion is blended the short way round and kept a unit', () => {
  const { p, last } = player();
  p.seek(0.5);
  const q = last().ball.quat;
  assert.ok(Math.abs(Math.hypot(...q) - 1) < 1e-12);
  assert.ok(q[0] > q[3] && q[3] > 0); // between identity and 90 deg about z
  p.seek(1.5); // (R, 0, 0, R) to (0, 0, 0, 1)
  assert.ok(Math.abs(Math.hypot(...last().ball.quat) - 1) < 1e-12);
  // q and -q are the same rotation: a sample stored with the other sign does not swing the long way
  const flipped = { ...RUN, ball_quat: [[1, 0, 0, 0], [-R, 0, 0, -R], [0, 0, 0, 1]] };
  const frames = [];
  const f = makePlayer((s) => frames.push(s));
  f.load(flipped);
  f.seek(0.5);
  assert.ok(Math.abs(frames.at(-1).ball.quat[0] - q[0]) < 1e-12 && Math.abs(frames.at(-1).ball.quat[3] - q[3]) < 1e-12);
});

test('the estimate is null when either sample of the pair has none', () => {
  const { p, last } = player();
  p.seek(0.5);
  assert.equal(last().est, null); // the first sample has none
  p.seek(1.5);
  assert.deepEqual(last().est, { pos: [5, 6] });
});

test('seek clamps to the run, and the end is the last sample', () => {
  const { p, last } = player();
  p.seek(-3);
  assert.equal(p.now(), 0);
  p.seek(9);
  assert.equal(p.now(), 2);
  assert.deepEqual(last().pose, six(20));
  assert.equal(last().i, 1); // the pair it is the end of
});

test('play runs the clock at speed x wall time and ends at the last sample, flagged', () => {
  const { p, frames, last } = player();
  p.speed(0.5);
  p.play();
  assert.equal(p.playing(), true);
  step(1000); // the first animation frame only sets the wall clock
  assert.equal(p.now(), 0);
  step(3000); // 2 s of wall at half speed: 1 s of the run
  assert.equal(p.now(), 1);
  assert.deepEqual(last().pose, six(10));
  p.pause();
  step(9000);
  assert.equal(p.now(), 1); // paused: the clock stays
  assert.equal(p.playing(), false);
  p.play();
  step(10000);
  step(13000); // 3 s of wall: 1.5 s, past the end (1 s left)
  assert.equal(p.now(), 2);
  assert.equal(p.playing(), false);
  assert.equal(last().ended, true);
  assert.equal(frames.filter((f) => f.ended).length, 1);
  assert.equal(frame, null); // no further animation frames asked
});

test('play from the end starts over; nothing happens before a run is loaded', () => {
  const empty = makePlayer(() => assert.fail('no frame without a run'));
  empty.play();
  empty.seek(1);
  assert.equal(empty.playing(), false);
  const { p } = player();
  p.seek(2);
  p.play();
  assert.equal(p.now(), 0);
  assert.equal(p.playing(), true);
});

test('loading another run stops the playing one and shows its start', () => {
  const { p, last } = player();
  p.play();
  p.load({ ...RUN, t: [5, 6, 7] });
  assert.equal(p.playing(), false);
  assert.equal(p.now(), 5);
  assert.equal(last().t, 5);
});
