// The Target window (web/control/pose.js) on a fake DOM: one home. The target
// starts at the host's home, the sliders read from it, an adopted target is
// not the user's to send, and the target itself stays absolute (about pose 0).
// Reachability (control/target.js): the host's answer (host -> Promise), or at
// once inside the dragged slider's fresh wall (wall.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { posePanel } = await import('../web/control/pose.js');
const HOME = [0, 0, 30, 0, 0, 0]; // motion_space.json's rest pose, off pose 0
const EXTENT = [[-125.008, -120.002, -50.75, -44.91, -39.184, -57.526],  // its extents (hello.space)
  [123.716, 134.924, 91.986, 33.535, 40.14, 56.122]];

const tick = () => new Promise((r) => setImmediate(r)); // the host's answers (resolved promises) land
const J = [[0, 0, 0, 0, 0, 0]];

// host(pose, body) -> the host's /api/place answer, or a Promise of it (default: it closes);
// the clock moves 100 ms a reading: every question is past the gap. The mode is entered (redraw).
function panel(host = () => ({ ok: true, joints: J })) {
  const calls = { pose: [], settle: [], asked: [], ask: [], shown: [] };
  let t = 0;
  const desk = { add: ({ body, end }) => { const root = document.createElement('section'); root.append(...end, ...body); return { root }; } };
  const p = posePanel(desk, {
    home: HOME, extent: EXTENT, timing: { now: () => (t += 100) },
    host: (body) => { calls.asked.push(body); return Promise.resolve(host(body.pose, body)); },
    show: (v) => calls.shown.push(v),
    onPose: (x, how) => calls.pose.push([[...x], how.adopted, how.sent]),
    onSettle: (x) => calls.settle.push([...x]),
    onAsk: (x) => calls.ask.push([...x]),
  });
  p.redraw();
  const boxes = p.root.querySelectorAll('input').filter((i) => i.attrs.type === 'number'); // x y z roll pitch yaw
  const ranges = p.root.querySelectorAll('input').filter((i) => i.attrs.type === 'range');
  const home = p.root.querySelectorAll('button').find((b) => b.textContent === 'Home');
  return { p, calls, boxes, ranges, home };
}

test('the target starts at the host home, and the sliders read 0 there (not pose 0)', () => {
  const { p, boxes, calls } = panel();
  assert.deepEqual(p.pose(), HOME);
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, 0, 0, 0, 0]);
  assert.match(p.root.textContent, /home/); // collapsed: home, not "1 axis off home"
  assert.equal(calls.pose.length, 0); // nothing driven, nothing to send, before a mode wants it
});

test('a slider moves the target from home; Home puts it back', async () => {
  const { p, ranges, calls, home } = panel();
  ranges[2].value = '10';
  ranges[2].dispatch('input');
  await tick(); // no walls yet: the host's answer decides
  assert.deepEqual(p.pose(), [0, 0, 40, 0, 0, 0]); // absolute: home + 10
  assert.deepEqual(calls.pose.at(-1), [[0, 0, 40, 0, 0, 0], false, false]); // the user's: Stream sends it
  home.dispatch('click');
  await tick();
  assert.deepEqual(p.pose(), HOME);
  assert.deepEqual(calls.settle.at(-1), HOME);
});

test("an adopted target is shown from home and marked the host's (not sent), once", async () => {
  const { p, boxes, calls } = panel();
  p.adopt([0, 0, 25.000000012, 0, 0, 1e-9]);
  await tick();
  assert.deepEqual(calls.pose.at(-1)[1], true);
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, -5, 0, 0, 0]); // to 0.01, no float noise
  const n = calls.pose.length;
  p.adopt([0, 0, 25.000000012, 0, 0, 1e-9]);
  await tick();
  assert.equal(calls.pose.length, n); // the same target: nothing
  assert.equal(calls.settle.length, 0); // no collision check per adopted frame
});

test('a new home keeps the target where it is and reads it from the new home', () => {
  const { p, boxes } = panel();
  p.home([0, 0, 20, 0, 0, 0]);
  assert.deepEqual(p.pose(), HOME);
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, 10, 0, 0, 0]);
});

test('each track spans the machine\'s reach from home (hello.space), not a constant; a new reach respans it', () => {
  const { p, ranges } = panel();
  const end = (r, k) => +(r[k] ?? r.attrs[k]);
  assert.deepEqual(ranges.map((r) => [end(r, 'min'), end(r, 'max')]),
    [[-125, 123.71], [-120, 134.92], [-80.75, 61.98], [-44.91, 33.53], [-39.18, 40.14], [-57.52, 56.12]]); // inward to 0.01
  p.home(HOME, [EXTENT[0], EXTENT[1].map((x, k) => (k === 2 ? 70 : x))]);
  assert.equal(end(ranges[2], 'max'), 40);
});

test("a refused target: the host's own rest is outside the space (its way out), the user's is past the wall", async () => {
  const { p, ranges } = panel();
  await tick();
  const rest = [-0.0021, 0.0155, -30.5726, -0.0021, 0.0023, 32.1367]; // where Enable held a fallen platform (felix)
  const why = 'L1 R1 limit 25.7° − 1.5° error';
  p.adopt(rest);
  await tick(); // the host closes it: the target, the host's
  assert.deepEqual(p.pose(), rest);
  p.ask();
  p.ranges({ pose: rest, refused: why });
  assert.match(p.root.textContent, /outside the motion space: the platform rests here \(L1 R1 limit/);
  assert.doesNotMatch(p.root.textContent, /past the wall/);
  ranges[5].value = '33';
  ranges[5].dispatch('input'); // no walls: the host's answer decides
  ranges[5].dispatch('change');
  await tick(); // closed: the user's target now, settled and asked anew
  p.ranges({ pose: p.pose(), refused: why });
  assert.match(p.root.textContent, /past the wall: L1 R1 limit/);
});

test("a slider's band holds only while the other five axes are where it was computed", async () => {
  const { p, boxes, ranges } = panel();
  await tick();
  const reply = (pose) => ({ pose, lo: pose.map((x) => x - 5), hi: pose.map((x) => x + 5),
    why: { lo: Array(6).fill('wall'), hi: Array(6).fill('wall') } });
  p.ask();
  p.ranges(reply(HOME));
  ranges[0].value = '8';
  ranges[0].dispatch('input');
  assert.equal(+boxes[0].value, 5); // its own band: clamped, no round trip
  ranges[2].value = '3'; // z moves (not released: its walls not asked yet)
  ranges[2].dispatch('input');
  ranges[0].value = '8';
  ranges[0].dispatch('input');
  assert.equal(+boxes[0].value, 8); // x's band was for z = 0: stale, not clamped (the host's walk stops at the wall)
  ranges[0].dispatch('change'); // settled where the host closes it, asked there
  await tick();
  p.ranges(reply(p.pose()));
  ranges[0].value = '20';
  ranges[0].dispatch('input');
  assert.equal(+boxes[0].value, 13); // the new band: clamped again
});

// the walls at the home target: z in [-20, 60] (absolute), every axis free a little
const WALLS = { pose: HOME, lo: [-10, -10, -20, -5, -5, -5], hi: [10, 10, 60, 5, 5, 5],
  why: { lo: ['x', 'y', 'z', 'r', 'p', 'w'], hi: ['x', 'y', 'z', 'r', 'p', 'w'] } };
const drag = (ranges, k, x) => { ranges[k].value = String(x); ranges[k].dispatch('input'); };

test('inside the dragged slider\'s fresh wall the target moves at once; the host checks it after', async () => {
  let answer;
  const { p, ranges, calls } = panel((x) => (x[0] ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 2, 20);
  assert.deepEqual(p.pose(), [0, 0, 50, 0, 0, 0]); // no answer yet: taken (sure)
  assert.deepEqual(calls.shown.at(-1).plate, [0, 0, 50, 0, 0, 0]);
  assert.ok(calls.shown.at(-1).legs); // trailing: the last that closed, while it is asked
  await tick();
  drag(ranges, 0, 4); // a second axis off the walls' target: not covered, the host decides
  assert.deepEqual(p.pose(), [0, 0, 50, 0, 0, 0]);
  assert.equal(calls.shown.at(-1).legs, null);
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(p.pose(), [4, 0, 50, 0, 0, 0]);
});

test('a pose the host refuses leaves the target at the last it closed, and says so', async () => {
  const { p, ranges, calls } = panel((x) => (x[0] > 5 ? { ok: false, failed: [2], why: 'leg 2 out of reach on the way' } : { ok: true, joints: J }));
  drag(ranges, 0, 3);
  await tick();
  drag(ranges, 0, 8);
  await tick();
  assert.deepEqual(p.pose(), [3, 0, 30, 0, 0, 0]);
  assert.match(p.root.textContent, /unreachable: leg 2 out of reach on the way/);
  assert.deepEqual(calls.pose.at(-1)[0], [3, 0, 30, 0, 0, 0]); // nothing unreachable was sent
  assert.deepEqual(calls.shown.at(-1).plate, [3, 0, 30, 0, 0, 0]); // the ghost on the target
});

test('a sure target the host refuses after all goes back to the last it closed, settled and walled there', async () => {
  let refuse = false;
  const { p, ranges, calls } = panel(() => (refuse ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 2, 5);
  await tick(); // closed
  refuse = true;
  drag(ranges, 2, 10);
  ranges[2].dispatch('change');
  assert.deepEqual(p.pose(), [0, 0, 40, 0, 0, 0]); // taken as sure
  assert.deepEqual(calls.settle.at(-1), [0, 0, 40, 0, 0, 0]); // and settled there at once
  await tick();
  assert.deepEqual(p.pose(), [0, 0, 35, 0, 0, 0]); // the host's verdict wins
  assert.deepEqual(calls.pose.at(-1)[0], [0, 0, 35, 0, 0, 0]); // sent back
  assert.deepEqual(calls.settle.at(-1), [0, 0, 35, 0, 0, 0]); // checked anew where it went back to
  assert.deepEqual(calls.ask.at(-1), [0, 0, 35, 0, 0, 0]); // and its walls
  assert.match(p.root.textContent, /unreachable: leg 1/);
});

test('a reconnect (hello: home, then the mode set again) forgets the host\'s answers', async () => {
  let down = true;
  const { p, ranges, calls } = panel((x) => (x[0] && down ? Promise.reject(new TypeError('Failed to fetch')) : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 0, 3); // sure: the target at once; its legs get no answer
  await tick();
  assert.deepEqual(p.pose(), [3, 0, 30, 0, 0, 0]);
  assert.match(p.root.textContent, /did not answer: Failed to fetch · its legs are not drawn/);
  const n = calls.asked.length;
  down = false;
  const asks = calls.ask.length;
  p.home([0, 0, 20, 0, 0, 0]); // hello: the host back (a new home) …
  await tick();
  assert.equal(calls.asked.length, n); // nothing asked yet: the redraw does
  assert.equal(calls.ask.length, asks); // nor its walls
  p.home(HOME);
  p.redraw(); // … and main.js sets the mode again
  await tick();
  assert.equal(calls.asked.length, n + 1); // asked anew, once
  assert.equal(calls.ask.length, asks + 1); // its walls, once
  assert.deepEqual(p.pose(), [3, 0, 30, 0, 0, 0]);
  assert.ok(calls.shown.at(-1).legs);
  assert.doesNotMatch(p.root.textContent, /did not answer/);
});

test('a slider released before its answer settles, and asks for walls, at the target it lands on', async () => {
  let answer;
  const { ranges, calls } = panel((x) => (x[1] ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  const asks = calls.ask.length;
  drag(ranges, 1, 6);
  ranges[1].dispatch('change');
  assert.equal(calls.settle.length, 0); // not yet decided
  assert.equal(calls.ask.length, asks);
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(calls.settle.at(-1), [0, 6, 30, 0, 0, 0]);
  assert.deepEqual(calls.ask.at(-1), [0, 6, 30, 0, 0, 0]);
});

test('entering a slider mode redraws the target: a pose still awaiting its answer no longer counts', async () => {
  let answer;
  const { p, ranges, boxes, calls } = panel((x) => (x[1] ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  drag(ranges, 1, 6); // unsure (no walls): waits
  await tick();
  p.idle();
  p.redraw();
  assert.equal(+boxes[1].value, 0); // the sliders back on the target
  assert.deepEqual(calls.shown.at(-1).plate, HOME);
  answer({ ok: true, joints: J }); // its late answer: dropped with the mode
  await tick();
  assert.deepEqual(p.pose(), HOME);
});

test('no answer from the host: said, and nothing decided', async () => {
  const { p, ranges } = panel((x) => (x[0] ? Promise.reject(Object.assign(new Error('t'), { name: 'TimeoutError' })) : { ok: true, joints: J }));
  await tick();
  drag(ranges, 0, 3);
  await tick();
  await tick();
  assert.deepEqual(p.pose(), HOME);
  assert.match(p.root.textContent, /the host did not answer: none in 5 s/);
});

test('a dragged plate (follow): its standing at once, and its target changes marked sent (the drag streams itself)', async () => {
  let answer;
  const { p, calls } = panel((x) => (x[0] > 5 ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  assert.deepEqual(p.follow([3, 0, 30, 0, 0, 0]), { ok: true, pending: false }); // inside x's fresh wall: sure
  assert.deepEqual(calls.pose.at(-1), [[3, 0, 30, 0, 0, 0], false, true]);
  assert.deepEqual(p.follow([8, 0, 31, 0, 0, 0]), { ok: false, pending: true }); // two axes off: the host decides
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(calls.pose.at(-1), [[8, 0, 31, 0, 0, 0], false, true]); // taken later: still not streamed again
  assert.deepEqual(p.set([0, 2, 31, 0, 0, 0]), { ok: false, pending: true }); // set: the user's, streamed on taking
  await tick();
  assert.deepEqual(calls.pose.at(-1), [[0, 2, 31, 0, 0, 0], false, false]);
});

test('a reconnect alone (home) already forgets: the next question walks from pose 0, not an old answer', async () => {
  const { p, ranges, calls } = panel();
  await tick(); // home closed: the next question would walk from it
  drag(ranges, 1, 2);
  await tick();
  assert.ok(calls.asked.at(-1).from); // walked from home's answer
  p.home(HOME);
  drag(ranges, 1, 4);
  await tick();
  assert.equal(calls.asked.at(-1).from, undefined); // that session's answers are gone
});

test('the walls reply is read as whose the target was when they were asked (askedHosts), not whose it is now', async () => {
  const { p, ranges } = panel();
  await tick();
  const rest = [-0.0021, 0.0155, -30.5726, -0.0021, 0.0023, 32.1367];
  p.adopt(rest);
  await tick(); // the host's
  p.ask(); // asked as the host's
  ranges[5].value = '33';
  ranges[5].dispatch('input'); // the user's now (closes), no new ask yet
  await tick();
  p.ranges({ pose: rest, refused: 'L1 R1 limit' }); // the reply to the ask above
  assert.match(p.root.textContent, /outside the motion space: the platform rests here/);
});

test('a pose the host refused: neither the target nor pending when it comes again (follow or set)', async () => {
  const { p } = panel((x) => (x[0] > 5 ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  assert.deepEqual(p.follow([8, 0, 31, 0, 0, 0]), { ok: false, pending: true });
  await tick();
  await tick(); // refused (from home, then from pose 0)
  assert.deepEqual(p.follow([8, 0, 31, 0, 0, 0]), { ok: false, pending: false });
  assert.deepEqual(p.set([8, 0, 31, 0, 0, 0]), { ok: false, pending: false });
  assert.deepEqual(p.pose(), HOME);
});
