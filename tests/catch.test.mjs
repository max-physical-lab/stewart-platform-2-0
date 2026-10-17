// web/control/catch: the ball on the plate (onPlate) against rotations built
// by hand; a drop followed through its phases (stale frames before the drop
// reaches the host, landing, a bounce, settling, caught, lost); the words;
// the pitcher's envelope (random drops inside it, the disc clamp); the aim's
// fall; the trail's window.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fall } from '../web/control/catch/aim.js';
import { clampDisc, randomDrop } from '../web/control/catch/pitcher.js';
import { catchStatus } from '../web/control/catch/status.js';
import { makeTracker, onPlate, plateRotation } from '../web/control/catch/track.js';
import { keep } from '../web/control/catch/trail.js';

const DEG = Math.PI / 180;
const C = [0, 0, 148.568], TOP = 43, R = 21.35;
const close = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} vs ${b}`);
const mul = (A, B) => [0, 1, 2].flatMap((i) => [0, 1, 2].map((j) => A[3 * i] * B[j] + A[3 * i + 1] * B[3 + j] + A[3 * i + 2] * B[6 + j]));
const rx = (a) => [1, 0, 0, 0, Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a)];
const ry = (a) => [Math.cos(a), 0, Math.sin(a), 0, 1, 0, -Math.sin(a), 0, Math.cos(a)];
const rz = (a) => [Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a), 0, 0, 0, 1];
// a plate-frame point (x, y, height above the top of the ball's bottom) in the world at `pose`
const world = (pose, [x, y, h]) => {
  const M = plateRotation(pose), l = [x, y, TOP + R + h];
  return [0, 1, 2].map((i) => C[i] + pose[i] + M[3 * i] * l[0] + M[3 * i + 1] * l[1] + M[3 * i + 2] * l[2]);
};

test('plateRotation is Rz(yaw)·Ry(pitch)·Rx(roll)', () => {
  const [r, p, y] = [7, -11, 23];
  const want = mul(rz(y * DEG), mul(ry(p * DEG), rx(r * DEG)));
  plateRotation([0, 0, 0, r, p, y]).forEach((v, k) => close(v, want[k], 1e-12));
});

test('onPlate: at home, rolled by hand, and anywhere back to where it was put', () => {
  const home = onPlate([10, -20, C[2] + TOP + R + 5], [0, 0, 0, 0, 0, 0], C, TOP, R);
  [10, -20].forEach((v, k) => close(home.pos[k], v));
  close(home.gap, 5);
  // rolled 10° about x: the local (0, 30, top + r) is at (0, 30c - zs, 30s + zc) about the center
  const a = 10 * DEG, z = TOP + R;
  const rolled = onPlate([0, 30 * Math.cos(a) - z * Math.sin(a), C[2] + 30 * Math.sin(a) + z * Math.cos(a)],
    [0, 0, 0, 10, 0, 0], C, TOP, R);
  close(rolled.pos[0], 0);
  close(rolled.pos[1], 30);
  close(rolled.gap, 0);
  const pose = [3, -4, 6, 8, -6, 15];
  const back = onPlate(world(pose, [-35, 12, 2.5]), pose, C, TOP, R);
  close(back.pos[0], -35);
  close(back.pos[1], 12);
  close(back.gap, 2.5);
});

const JUDGE = { settle_mm: 5, landed_mm: 0.5, dwell: 0.5, plate_radius: 140 };
const run = (tr, frames) => frames.map(([t, b]) => tr.feed(t, b));

test('tracker: stale frames, fall, landing, catching, settling, caught', () => {
  const tr = makeTracker(JUDGE);
  assert.equal(tr.feed(0, { pos: [0, 0], gap: 0 }).phase, 'ready');
  tr.thrown();
  // the old ball still at rest, then none (the host replaced it): not lost, not landed
  const stale = run(tr, [[0.0, { pos: [2, 0], gap: 0 }], [0.02, null]]);
  assert.deepEqual(stale.map((s) => s.phase), ['falling', 'falling']);
  const fly = run(tr, [[0.04, { pos: [30, 20], gap: 30 }], [0.1, { pos: [30, 20], gap: 10 }],
    [0.12, { pos: [29, 20], gap: 0.2 }]]);
  assert.deepEqual(fly.map((s) => s.phase), ['falling', 'falling', 'catching']);
  close(fly[2].landedAt, 0.08); // since the first frame of the new ball
  const s = tr.feed(0.5, { pos: [3, 0], gap: 0 });
  assert.equal(s.phase, 'settling');
  close(s.settledAt, 0.46);
  assert.equal(tr.feed(0.9, { pos: [2, 0], gap: 0 }).phase, 'settling');
  const done = tr.feed(1.01, { pos: [1, 0], gap: 0 }); // 0.97 s since the first frame: 0.51 s settled
  assert.equal(done.phase, 'caught');
  close(done.r, 1);
});

test('tracker: a bounce lands it; leaving the settle radius restarts the dwell', () => {
  const tr = makeTracker(JUDGE);
  tr.thrown();
  // the gap rises near the plate (the bounce fell between frames): landed
  const s = run(tr, [[0, { pos: [0, 0], gap: 20 }], [0.05, { pos: [0, 0], gap: 2 }], [0.06, { pos: [0, 0], gap: 3 }]]);
  assert.deepEqual(s.map((x) => x.phase), ['falling', 'falling', 'bouncing']);
  close(s[2].landedAt, 0.06);
  assert.equal(tr.feed(0.1, { pos: [1, 0], gap: 0 }).phase, 'settling');
  assert.equal(tr.feed(0.3, { pos: [8, 0], gap: 0 }).phase, 'catching');
  const back = tr.feed(0.4, { pos: [4, 0], gap: 0 });
  close(back.settledAt, 0.4);
  assert.equal(tr.feed(0.85, { pos: [4, 0], gap: 0 }).phase, 'settling');
  // a rise higher up is the plate tilting away under a falling ball: not a landing
  const tilt = makeTracker(JUDGE);
  tilt.thrown();
  assert.deepEqual(run(tilt, [[0, { pos: [0, 0], gap: 20 }], [0.05, { pos: [0, 0], gap: 21 }]]).map((x) => x.phase),
    ['falling', 'falling']);
});

test('tracker: lost when the ball goes or rolls off the edge; reset is ready again', () => {
  const gone = makeTracker(JUDGE);
  gone.thrown();
  run(gone, [[0, { pos: [0, 0], gap: 20 }], [0.1, { pos: [0, 0], gap: 0 }]]);
  assert.equal(gone.feed(0.2, null).phase, 'lost');
  assert.equal(gone.feed(0.3, { pos: [0, 0], gap: 0 }).phase, 'lost'); // stays lost
  const edge = makeTracker(JUDGE);
  edge.thrown();
  run(edge, [[0, { pos: [0, 0], gap: 20 }], [0.1, { pos: [100, 0], gap: 0 }]]);
  assert.equal(edge.feed(0.2, { pos: [100, 101], gap: 0 }).phase, 'lost');
  edge.reset();
  assert.equal(edge.feed(0.3, { pos: [0, 0], gap: 0 }).phase, 'ready');
});

test('catchStatus: words and tones for every phase, nothing when nothing is followed', () => {
  const st = { r: 3.2, gap: 4, settledAt: 0.61 };
  const tones = { falling: 'hot', bouncing: 'hot', catching: 'hot', settling: 'cool', caught: 'fine', lost: 'alarm' };
  for (const [phase, tone] of Object.entries(tones)) {
    const s = catchStatus({ ...st, phase }, { settle_mm: 5, height: 25 });
    assert.equal(s.text, phase);
    assert.equal(s.tone, tone);
    assert.ok(s.say.length > 0);
  }
  assert.match(catchStatus({ phase: 'falling' }, { settle_mm: 5, height: 25 }).say, /25 mm/);
  assert.match(catchStatus({ ...st, phase: 'caught' }, { settle_mm: 5 }).say, /0\.61 s/);
  assert.equal(catchStatus({ phase: 'ready' }, { settle_mm: 5 }), null);
});

test('randomDrop stays inside the envelope (after the card truncates to 0.1)', () => {
  const env = { r_mm: 60, height_mm: [10, 40], v_max_mm_s: 200 / Math.SQRT2 };
  let seed = 1;
  const rng = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
  const trunc = (x) => Math.trunc(x * 10) / 10;
  for (let i = 0; i < 2000; i++) {
    const d = randomDrop(env, rng);
    assert.ok(Math.hypot(...d.xy.map(trunc)) <= env.r_mm);
    assert.ok(Math.hypot(...d.v.map(trunc)) <= env.v_max_mm_s);
    assert.ok(d.height >= 10 && d.height <= 40);
  }
  // the edges: rng 1⁻ reaches the rim less the 0.1
  const edge = randomDrop(env, () => 1 - 1e-12);
  close(Math.hypot(...edge.xy), 59.9, 1e-6);
});

test('clampDisc: inside unchanged; the moved axis gives way', () => {
  assert.deepEqual(clampDisc([30, 40], 60, 0), [30, 40]);
  const out = clampDisc([60, 40], 60, 0);
  close(out[1], 40);
  close(Math.hypot(...out), 60);
  assert.ok(out[0] > 0);
  const neg = clampDisc([-10, -70], 60, 1);
  close(neg[0], -10);
  close(neg[1], -Math.sqrt(3600 - 100));
});

test('fall: free fall from the release height, carried sideways by v', () => {
  const f = fall({ xy: [10, -5], height: 20, v: [100, 50] }, 21.35);
  close(f.t, Math.sqrt(40 / 9810));
  assert.deepEqual(f.release, [10, -5, 41.35]);
  close(f.land[0], 10 + 100 * f.t);
  close(f.land[1], -5 + 50 * f.t);
  close(f.land[2], 21.35);
});

test('trail keeps the last second, in order', () => {
  const pts = [0, 0.3, 0.6, 0.9, 1.2, 1.5].map((t) => [t, t, 0, 0]);
  assert.deepEqual(keep(pts, 1.5).map((p) => p[0]), [0.6, 0.9, 1.2, 1.5]);
  assert.equal(keep(pts, 0.9), pts); // nothing to drop: the same array
});

test('tracker: r is from the balancer target; the edge from the plate center', () => {
  const tr = makeTracker({ ...JUDGE, target: [20, 0] });
  tr.thrown();
  const s = run(tr, [[0, { pos: [0, 0], gap: 20 }], [0.1, { pos: [22, 0], gap: 0 }]]);
  close(s[1].r, 2);
  assert.equal(s[1].phase, 'settling');
  assert.equal(tr.feed(0.2, { pos: [139, 0], gap: 0 }).phase, 'catching'); // 119 mm off, still on
  assert.equal(tr.feed(0.3, { pos: [141, 0], gap: 0 }).phase, 'lost');
});
