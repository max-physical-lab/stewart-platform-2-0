// web/control/catch: the ball on the plate (onPlate) against rotations built
// by hand; a drop followed through its phases (stale frames before the drop
// reaches the host, a drop that never comes, landing, a bounce between
// frames, settling, caught, lost, a new ball after); the words; the
// pitcher's envelope (random drops inside it, the disc clamp), its throw
// commands, presets and random throws; the host's arc as the aim draws it;
// a side throw followed in the air beyond the edge; the trail's window.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as THREE from 'three';
import { arcPoints, makeAim } from '../web/control/catch/aim.js';
import { clampDisc } from '../web/control/catch/pitcher.js';
import { catchStatus } from '../web/control/catch/status.js';
import { rotationOf } from 'hwc/shared/kin/math.js';
import { dropHeight, judgeOf, makeTracker, onPlate } from '../web/control/catch/track.js';
import { stale } from '../web/control/catch/trail.js';
import { BY, command, fromLog, presets, randomShot, toLog } from '../web/control/catch/throwspec.js';

// the host's launch table (hello.sim.launch: tests/hello_rows.json, pinned by tests/test_hello_rows.py): the sliders' ranges and the envelopes
const HELLO = JSON.parse(readFileSync(new URL('./hello_rows.json', import.meta.url), 'utf8')); // the judge's thresholds too (judge)
const LAUNCH = HELLO.launch;
const { range: RANGE, envelopes: ENVELOPES } = LAUNCH;

const DEG = Math.PI / 180;
const C = [0, 0, 148.568], TOP = 43, R = 21.35;
const close = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} vs ${b}`);
// a plate-frame point (x, y, height above the top of the ball's bottom) in the world at `pose`
const world = (pose, [x, y, h]) => {
  const M = rotationOf(pose), l = [x, y, TOP + R + h];
  return [0, 1, 2].map((i) => C[i] + pose[i] + M[3 * i] * l[0] + M[3 * i + 1] * l[1] + M[3 * i + 2] * l[2]);
};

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

const JUDGE = { ...judgeOf({ judge: HELLO.judge }), plate_radius: 140 };
test('the judge is hello\'s: no threshold in hello, no catch judged, the speed still read', () => {
  const tr = makeTracker({ plate_radius: 140 });
  tr.feed(0, { pos: [0, 0], gap: 100 });
  const fly = tr.feed(0.1, { pos: [3, 0], gap: 90 });
  assert.equal(fly.phase, 'ready');
  close(fly.speed, 30, 1e-9);
  for (let i = 0; i < 40; i++) assert.equal(tr.feed(0.2 + i * 0.05, { pos: [0, 0], gap: 0 }).phase, 'ready');
});
const run = (tr, frames) => frames.map(([t, b]) => tr.feed(t, b));

test('the judge comes from hello.judge alone: a hello with no sim judges a catch; none in hello judges nothing', () => {
  const noSim = { judge: HELLO.judge, balance: { target: [0, 0] } }; // the real machine: every machine's hello, no sim
  const judge = judgeOf(noSim);
  assert.deepEqual(judge, { settle_mm: HELLO.judge.settle, landed_mm: HELLO.judge.landed_mm, dwell: HELLO.judge.dwell,
    arm_mm: HELLO.judge.arm_mm, wait_s: HELLO.judge.wait_s, bounce_mm: HELLO.judge.bounce_mm });
  const tr = makeTracker({ ...judge, plate_radius: 140, target: [0, 0] });
  tr.feed(0, { pos: [0, 0], gap: 0 });
  tr.thrown();
  const seq = run(tr, [[0.04, { pos: [30, 20], gap: 30 }], [0.12, { pos: [29, 20], gap: 0.2 }], [0.5, { pos: [3, 0], gap: 0 }],
    [1.01, { pos: [1, 0], gap: 0 }]]);
  assert.equal(seq.at(-1).phase, 'caught'); // judged: not 'ready' (the unjudged tracker never leaves it)
  assert.equal(judgeOf({ balance: { target: [0, 0] } }), null);
  assert.equal(judgeOf({ judge: { settle: 5, landed_mm: 0.5 } }), null); // one missing: none
  assert.equal(judgeOf({ judge: { settle: 5, landed_mm: 0.5, dwell: 0.5 } }), null); // the page's three limits missing: none
});

test('the catch thresholds come from hello.judge alone: a host bounce limit changes what a rise is', () => {
  const rise = (judge) => {
    const tr = makeTracker({ ...judgeOf({ judge }), plate_radius: 140 });
    tr.thrown();
    return run(tr, [[0, { pos: [0, 0], gap: 20 }], [0.05, { pos: [0, 0], gap: 10 }], [0.06, { pos: [0, 0], gap: 12 }]]).at(-1).phase;
  };
  assert.equal(rise(HELLO.judge), 'bouncing'); // 10 mm is under the host's bounce limit
  assert.equal(rise({ ...HELLO.judge, bounce_mm: 5 }), 'falling'); // 10 mm is not under 5 mm: the plate tilting, no landing
});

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

test('tracker: lost when the ball goes or rolls off the edge; a new ball or reset is ready again', () => {
  const gone = makeTracker(JUDGE);
  gone.thrown();
  run(gone, [[0, { pos: [0, 0], gap: 20 }], [0.1, { pos: [0, 0], gap: 0 }]]);
  assert.equal(gone.feed(0.2, null).phase, 'lost');
  assert.equal(gone.feed(0.25, null).phase, 'lost');
  assert.equal(gone.feed(0.3, { pos: [0, 0], gap: 0 }).phase, 'ready'); // Place: a new ball, nothing followed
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

test('arcPoints: the host rows [t, x, y, z] as the line points, flat', () => {
  assert.deepEqual([...arcPoints([[0, 1, 2, 3], [0.01, 4, 5, 6]])], [1, 2, 3, 4, 5, 6]);
  assert.equal(arcPoints(Array.from({ length: 3000 }, (_, i) => [i, 0, 0, 0])).length, 3 * 2048);
});

test("aim: the host's world points are drawn as they are, so Balance about home (z 30) puts the ring on the plate", () => {
  const was = [globalThis.getComputedStyle, globalThis.document, globalThis.MutationObserver, globalThis.window];
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
  globalThis.MutationObserver = class { observe() {} }; // hwc's token() watches the theme
  globalThis.window = { matchMedia: () => ({ addEventListener() {} }) };
  globalThis.document = { documentElement: {} };
  try {
    const scene = new THREE.Scene();
    const aim = makeAim({ v: { THREE, scene, stage: { watchTheme() {} }, render() {} } });
    const r = 10, top = 30 + 43; // the plate's top at home z 30 with the plant's plateTop 43 (mm, world)
    const landing = { t: 0.4, xy: [12, -3], p: [12, -3, top + r], onPlate: true };
    aim.show({ p: [0, 0, 300], arc: [[0, 0, 0, 300], [0.4, 12, -3, top + r]], landing }, r);
    const [ball, ring] = scene.getObjectByName('catch-aim').children;
    assert.deepEqual(ball.position.toArray(), [0, 0, 300]);
    close(ring.position.z, top + 0.4); // the ball's bottom there + 0.4: not 30 mm low, inside the plate
    assert.deepEqual(ring.position.toArray().slice(0, 2), [12, -3]);
  } finally {
    [globalThis.getComputedStyle, globalThis.document, globalThis.MutationObserver, globalThis.window] = was;
  }
});

test('command: the aimed form host/world/pitch.py takes, one launch setter, backspin lifting', () => {
  const base = { aim: [10, -5], height: 1500, distance: 3000, azimuth: 90, arc: 'low', spin: 0 };
  assert.deepEqual(command({ ...base, by: 'rest', value: 0 }), { aim: [10, -5], height: 1500, azimuth: 90, distance: 0 });
  assert.deepEqual(command({ ...base, by: 'speed', value: 9 }), { aim: [10, -5], height: 1500, azimuth: 90, distance: 3000, speed: 9000, arc: 'low' });
  assert.equal(command({ ...base, by: 'speed', value: 'terminal' }).speed, 'terminal');
  for (const [by, k] of [['elevation', 'elevation'], ['time', 'time'], ['apex', 'apex']]) {
    const c = command({ ...base, by, value: 7 });
    assert.equal(c[k], 7);
    assert.equal(['speed', 'elevation', 'time', 'apex'].filter((m) => m in c).length, 1);
  }
  // from +y (azimuth 90) toward the aim: its way is −y; backspin is about h × z = (−1, 0, 0)·… : ω × v lifts
  const w = command({ ...base, by: 'speed', value: 9, spin: 10 }).spin, v = [0, -1, 0];
  const lift = w[0] * v[1] - w[1] * v[0];
  assert.ok(lift > 0 && Math.abs(Math.hypot(...w) - 2 * Math.PI * 10) < 1e-9);
});

test('presets and random throws are complete shots; the log sliders invert', () => {
  for (const [, [label, s]] of Object.entries(presets(LAUNCH))) {
    assert.ok(label && BY.includes(s.by) && s.height > 0, label);
    if (s.by !== 'rest') assert.ok(s.value === 'terminal' || (s.value >= RANGE[s.by].lo && s.value <= RANGE[s.by].hi), label);
  }
  let x = 0.3;
  const rng = () => (x = (x * 9301 + 49297) % 233280 / 233280);
  for (const kind of Object.keys(ENVELOPES).filter((k) => k !== 'verified')) {
    for (let i = 0; i < 50; i++) {
      const s = randomShot(kind, 140, LAUNCH, rng);
      assert.ok(Math.hypot(...s.aim) <= LAUNCH.aimFraction * 140 + 1 && s.height >= 10 && s.height <= 20000, kind);
      if (kind === 'throws') assert.ok(s.distance >= 1000 && s.by === 'apex' && s.value > s.height);
      if (kind === 'drops1') assert.ok(s.height <= 1000 && s.by === 'rest');
    }
  }
  for (const v of [10, 123, 20000]) close(fromLog(toLog(v, 10, 20000), 10, 20000), v, 1e-9 * v);
  assert.equal(fromLog(toLog(0, 100, 20000, true), 100, 20000, true), 0);
  close(fromLog(toLog(500, 100, 20000, true), 100, 20000, true), 500, 1e-6);
});

test('tracker: a throw from the side is falling while it is in the air beyond the edge', () => {
  const tr = makeTracker(JUDGE);
  tr.thrown();
  assert.equal(tr.feed(0, { pos: [900, 0], gap: 400 }).phase, 'falling');
  assert.equal(tr.feed(0.1, { pos: [400, 0], gap: 200 }).phase, 'falling');
  assert.equal(tr.feed(0.2, { pos: [20, 0], gap: 0 }).phase, 'catching');
  const miss = makeTracker(JUDGE);
  miss.thrown();
  miss.feed(0, { pos: [900, 0], gap: 400 });
  assert.equal(miss.feed(0.3, { pos: [300, 0], gap: -30 }).phase, 'lost'); // under the top beyond the edge: missed
});

test('trail keeps the last second', () => {
  const times = [0, 0.3, 0.6, 0.9, 1.2, 1.5];
  assert.equal(stale(times, 6, 1.5), 2); // 0 and 0.3 are out
  assert.equal(stale(times, 6, 0.9), 0);
  assert.equal(stale(times, 3, 5), 3); // all of the first three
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

test('tracker: a drop that never shows is given up after a second; speed in every phase', () => {
  const tr = makeTracker(JUDGE);
  assert.equal(tr.feed(0, { pos: [10, 0], gap: 0 }).speed, 0);
  const rolling = tr.feed(0.1, { pos: [20, 0], gap: 0 });
  assert.equal(rolling.phase, 'ready');
  close(rolling.speed, 100); // nothing followed, still measured
  tr.thrown(); // the link was down: the ball rolls on, never dropped
  assert.equal(tr.feed(0.2, { pos: [30, 0], gap: 0 }).phase, 'falling');
  assert.equal(tr.feed(1.1, { pos: [40, 0], gap: 0 }).phase, 'falling');
  assert.equal(tr.feed(1.3, { pos: [42, 0], gap: 0 }).phase, 'ready');
});

test('tracker: a bounce between frames at impact speed lands it; caught, then moved on, ends the follow', () => {
  const tr = makeTracker(JUDGE);
  tr.thrown();
  // 40 mm drop seen at 60 Hz: 30, 18, 7 mm, the impact and the hop between frames, then 9 mm up
  const s = run(tr, [[0, { pos: [0, 0], gap: 30 }], [0.017, { pos: [0, 0], gap: 18 }], [0.034, { pos: [0, 0], gap: 7 }],
    [0.051, { pos: [0, 0], gap: 9 }]]);
  assert.deepEqual(s.map((x) => x.phase), ['falling', 'falling', 'falling', 'bouncing']);
  run(tr, [[0.2, { pos: [1, 0], gap: 0 }], [0.75, { pos: [1, 0], gap: 0 }]]);
  assert.equal(tr.feed(0.8, { pos: [1, 0], gap: 0 }).phase, 'caught');
  assert.equal(tr.feed(1.0, { pos: [20, 0], gap: 0 }).phase, 'ready'); // flicked away: no longer this drop's
});

test("dropHeight: the host's release height from the plate as it stands, not from pose 0 (Balance runs about home z 30)", () => {
  for (const pose of [[0, 0, 30, 0, 0, 0], [0, 0, 30, 10, -6, 0], [3, -4, 6, 8, -6, 15]]) {
    const h = dropHeight(world(pose, [15, -25, 1000]), pose, C, TOP, R);
    close(h, 1000, 1e-6); // 'dropped from 1000 mm' for a 1000 mm drop; the old formula read 1030 at z 30
  }
  close(dropHeight(world([0, 0, 30, 0, 0, 0], [0, 0, 1000]), [0, 0, 0, 0, 0, 0], C, TOP, R), 1030, 1e-6); // the stale pose it replaced
  assert.equal(dropHeight([0, 0, 300], null, C, TOP, R), null); // no frame has shown the plate yet: no number rather than a wrong one
  assert.equal(dropHeight(world([0, 0, 30, 0, 0, 0], [0, 0, -5]), [0, 0, 30, 0, 0, 0], C, TOP, R), 0); // under the plate's top: 0, not negative
});

test('every catch module loads (the DOM ones too: no DOM is touched at import)', async () => {
  const { makeCatch } = await import('../web/control/catch/view.js');
  assert.equal(typeof makeCatch, 'function');
});

test('tracker: a caught ball taken away is the follow over, not lost', () => {
  const tr = makeTracker(JUDGE);
  tr.thrown();
  run(tr, [[0, { pos: [0, 0], gap: 20 }], [0.1, { pos: [1, 0], gap: 0 }]]);
  assert.equal(tr.feed(0.7, { pos: [1, 0], gap: 0 }).phase, 'caught');
  assert.equal(tr.feed(0.8, null).phase, 'ready');
});
