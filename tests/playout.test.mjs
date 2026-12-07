import assert from 'node:assert/strict';
import { test } from 'node:test';
import { makeHandOn } from '../web/control/playout.js';
import { policy } from '../web/control/policy.js';

const FRAME = 1 / 60;

// frames sent FRAME apart; arrival = send + offset + trip(i), never before the frame ahead (TCP keeps
// order: a late frame holds up the ones behind it, which then come in a burst); the page ticks every ms
function run(trip, n = 600) {
  let t = 0, last = -Infinity;
  const got = [], arrive = [];
  for (let i = 0; i < n; i++) {
    last = Math.max(last, 100 + i * FRAME + 5 + trip(i));
    arrive.push([last, { w: 100 + i * FRAME, i }]);
  }
  const p = makeHandOn((f) => got.push([t, f.i]), () => t);
  let k = 0;
  for (t = 105; t < 105 + n * FRAME + 1; t += 0.001) {
    while (k < arrive.length && arrive[k][0] <= t) p.push(arrive[k++][1]);
    p.tick();
  }
  return { got, p };
}

test('a steady link: frames handed on as they come, no delay', () => {
  const { got, p } = run(() => 0.02);
  assert.equal(got.length, 600);
  assert.ok(p.delay() < 0.002); // the 1 ms the page sees arrivals at
});

test('a bursty link: handed on FRAME apart, in order, after the second it takes to learn the spread', () => {
  // every 30th frame waits 150 ms more, the ones behind it pile up behind it: bursts
  const { got, p } = run((i) => 0.02 + (i % 30 === 0 ? 0.15 : 0));
  assert.deepEqual(got.map((g) => g[1]), [...Array(600).keys()]);
  const gaps = got.slice(120).map((g, j) => g[0] - got[119 + j][0]); // past the first 2 s
  assert.ok(Math.max(...gaps) < FRAME + 0.002, `max gap ${Math.max(...gaps)}`);
  assert.ok(p.delay() > 0.1 && p.delay() <= policy.playout.maxDelayS);
});

test('tick() reports whether frames are still held: true while some are, false once none is', () => {
  let t = 0;
  const got = [];
  const p = makeHandOn((f) => got.push(f.i), () => t);
  assert.equal(p.tick(), false, 'nothing held');
  for (let i = 0; i < 100; i++) p.push({ w: i / 60, i }); // a burst: the last ones are due only after the delay (as above)
  assert.equal(p.tick(), true, 'some frames of the burst are still held');
  t = 10;
  assert.equal(p.tick(), false, 'everything handed on');
  assert.equal(got.length, 100);
});

test('frames without w (an older host) and a full queue are handed on at once', () => {
  const got = [];
  const p = makeHandOn((f) => got.push(f), () => 0);
  p.push({ i: 0 });
  assert.equal(got.length, 1);
  for (let i = 0; i < 200; i++) p.push({ w: -1e3 + i, i }); // far in the future of a frozen clock
  assert.ok(p.held() <= 120 && got.length > 1);
});

test('after(fn): at once when nothing is held, else behind the frames pushed before it and ahead of the ones after', () => {
  let t = 0;
  const got = [];
  const p = makeHandOn((f) => got.push(f.i), () => t);
  p.after(() => got.push('none held'));
  assert.deepEqual(got, ['none held']);
  got.length = 0;
  for (let i = 0; i < 100; i++) p.push({ w: i / 60, i }); // a burst: the last ones are due only after the delay
  p.tick();
  const shown = got.length;
  assert.ok(shown > 0 && shown < 100, `${shown} shown`);
  p.after(() => got.push('refused'));
  p.push({ w: 100 / 60, i: 100 });
  p.tick();
  assert.ok(!got.includes('refused'), 'not before the frame held ahead of it');
  t = 10; // later: everything is due
  p.tick();
  assert.deepEqual(got.slice(shown), [...Array(100 - shown).keys()].map((k) => shown + k).concat(['refused', 100]));
  p.after(() => got.push('flushed'));
  p.push({ w: 1e3, i: 101 }); // held again
  p.after(() => got.push('late'));
  p.flush();
  assert.deepEqual(got.slice(-3), ['flushed', 101, 'late']);
});

test('drop discards what is held, frames and queued messages alike, and forgets the clock; reset hands it on first (#408)', () => {
  const fill = () => {
    const got = [];
    let t = 0;
    const p = makeHandOn((f) => got.push(f.i), () => t);
    for (let i = 0; i < 10; i++) p.push({ w: 100 + i * FRAME, i });
    p.after(() => got.push('msg'));
    return { p, got, at: (v) => { t = v; } };
  };
  const a = fill();
  a.p.drop();
  a.at(1e3);
  assert.equal(a.p.tick(), false);
  assert.deepEqual(a.got, [], 'nothing held is handed on');
  assert.equal(a.p.held(), 0);
  a.p.push({ w: 5, i: 99 }); // a new host's clock: its own base
  a.at(1e3 + 1);
  a.p.tick();
  assert.deepEqual(a.got, [99]);
  const b = fill();
  b.p.reset();
  assert.deepEqual(b.got, [...Array(10).keys(), 'msg'], 'reset (a new connection) hands on what the same line had sent');
});
