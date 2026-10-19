// The replay page's player (web/replay/player.js): the state of a recorded run at any time, interpolated between
// its samples, and a clock that runs at `speed` × real time while playing.
import assert from 'node:assert/strict';
import test from 'node:test';

let frames = [];
globalThis.requestAnimationFrame = (cb) => { frames.push(cb); return frames.length; };
const { makePlayer } = await import('../web/replay/player.js');

const close = (a, b, eps = 1e-12) => { assert.equal(a.length, b.length); a.forEach((x, k) => assert.ok(Math.abs(x - b[k]) < eps, `${a} vs ${b}`)); };

// three samples 5 ms apart; the ball is lost (est null) at the last
const run = {
  t: [0, 0.005, 0.01],
  pose: [[0, 0, 0, 0, 0, 0], [1, 2, 3, 4, 5, 6], [2, 4, 6, 8, 10, 12]],
  setpoint: [[0, 0, 0, 0, 0, 0], [1, 1, 1, 1, 1, 1], [2, 2, 2, 2, 2, 2]],
  joints: [[[0, 0], [0, 0]], [[1, 2], [3, 4]], [[2, 4], [6, 8]]],
  setpoint_joints: [[[0, 0], [0, 0]], [[0, 0], [0, 0]], [[1, 1], [1, 1]]],
  truth: [[0, 0], [10, 0], [20, 0]],
  est: [[0, 0], [10, 0], [null, null]],
  ball_pos: [[0, 0, 0], [0, 0, 1], [0, 0, 2]],
  ball_quat: [[1, 0, 0, 0], [1, 0, 0, 0], [0, 1, 0, 0]],
};

test('seek: the state between two samples is their blend (poses, joints, ball, estimate), the index the one before', () => {
  const got = [];
  const p = makePlayer((s) => got.push(s));
  p.load(run);
  assert.equal(got.length, 1); // load shows the first sample
  assert.equal(got[0].t, 0);
  p.seek(0.0075);
  const s = got.at(-1);
  assert.equal(s.i, 1);
  close(s.pose, [1.5, 3, 4.5, 6, 7.5, 9]);
  close(s.setpoint, [1.5, 1.5, 1.5, 1.5, 1.5, 1.5]);
  close(s.joints[1], [4.5, 6]);
  close(s.setpointJoints[1], [0.5, 0.5]);
  close(s.truth, [15, 0]);
  close(s.ball.pos, [0, 0, 1.5]);
  assert.equal(s.est, null); // one end has no estimate
  p.seek(0.0025);
  close(got.at(-1).est.pos, [5, 0]);
});

test('seek clamps to the run, and the blend of quaternions goes the short way round, unit length', () => {
  const got = [];
  const p = makePlayer((s) => got.push(s));
  p.load(run);
  p.seek(-1);
  assert.equal(got.at(-1).t, 0);
  p.seek(5);
  assert.equal(got.at(-1).t, 0.01);
  assert.equal(p.now(), 0.01);
  p.seek(0.0075);
  const q = got.at(-1).ball.quat;
  assert.ok(Math.abs(Math.hypot(...q) - 1) < 1e-12);
  const flipped = { ...run, ball_quat: [[1, 0, 0, 0], [1, 0, 0, 0], [-1, 0, 0, 0]] }; // the same turn, the other sign
  p.load(flipped);
  p.seek(0.0075);
  close(got.at(-1).ball.quat, [1, 0, 0, 0]);
});

test('play runs the clock at speed × real time, ends once at the last sample, and play again restarts', () => {
  frames = [];
  const got = [];
  const p = makePlayer((s) => got.push(s));
  p.load(run);
  p.speed(0.5);
  p.play();
  assert.ok(p.playing());
  assert.equal(frames.length, 1);
  frames.shift()(1000); // the first frame: no time has passed
  assert.equal(p.now(), 0);
  frames.shift()(1004); // 4 ms of wall time at 0.5×: 2 ms of the run
  assert.ok(Math.abs(p.now() - 0.002) < 1e-12);
  p.pause();
  assert.ok(!p.playing());
  frames.splice(0).forEach((cb) => cb(1008)); // a frame already asked sees it paused: nothing more
  assert.ok(Math.abs(p.now() - 0.002) < 1e-12);
  const n = got.length;
  p.play();
  frames.shift()(2000);
  frames.shift()(2100); // far past the end
  assert.equal(p.now(), 0.01);
  assert.equal(got.at(-1).ended, true);
  assert.ok(!p.playing());
  assert.equal(got.length, n + 3);
  p.play(); // at the end: from the start
  assert.equal(p.now(), 0);
  assert.ok(p.playing());
});

test('nothing loaded: seek and play do nothing', () => {
  frames = [];
  const got = [];
  const p = makePlayer((s) => got.push(s));
  p.seek(1);
  p.play();
  assert.deepEqual(got, []);
  assert.ok(!p.playing());
});
