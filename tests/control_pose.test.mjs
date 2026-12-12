// The Target window (web/control/pose.js) on happy-dom: one home. The target
// starts at the host's home, the sliders read from it, an adopted target is
// not the user's to send, and the target itself stays absolute (about pose 0).
// Reachability (web/control/target.js): the host's answer (host -> Promise), or at
// once inside the dragged slider's fresh wall (wall.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { EXTENT, HOME, J, WALLS, Z, drag, panel, tick } from './control_pose_fixture.mjs';

test('the target starts at the host home, and the sliders read 0 there (not pose 0)', () => {
  const { p, boxes, calls } = panel();
  assert.deepEqual(p.pose(), HOME);
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, 0, 0, 0, 0]);
  assert.match(p.root.textContent, /home/); // collapsed: home, not "1 axis off home"
  assert.equal(calls.pose.length, 0); // nothing driven, nothing to send, before a mode wants it
});

test('a slider moves the target from home; Home puts it back', async () => {
  const { p, ranges, calls, rest } = panel();
  ranges[2].value = '10.25'; // on the z step grid (-80.75 + k·0.5): a browser snaps to it, as the fake does
  ranges[2].dispatchEvent(new Event('input'));
  await tick(); // no walls yet: the host's answer decides
  assert.deepEqual(p.pose(), [0, 0, Z + 10.25, 0, 0, 0]); // absolute: home + 10.25
  assert.deepEqual(calls.pose.at(-1), [[0, 0, Z + 10.25, 0, 0, 0], false]); // the user's
  rest.dispatchEvent(new Event('click'));
  await tick();
  assert.deepEqual(p.pose(), HOME);
  assert.deepEqual(calls.settle.at(-1), HOME);
});

test("an adopted target is shown from home and marked the host's (not sent), once", async () => {
  const { p, boxes, calls } = panel();
  p.adopt([0, 0, 25.000000012, 0, 0, 1e-9]);
  await tick();
  assert.deepEqual(calls.pose.at(-1)[1], true);
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, +(25 - Z).toFixed(2), 0, 0, 0]); // to 0.01, no float noise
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
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, +(Z - 20).toFixed(2), 0, 0, 0]);
});

test('each track spans the machine\'s reach from home (hello.space), not a constant; a new reach respans it', () => {
  const { p, ranges } = panel();
  const end = (r, k) => +(r[k] ?? r.getAttribute(k));
  assert.deepEqual(ranges.map((r) => [end(r, 'min'), end(r, 'max')]),
    [[-125, 123.71], [-120, 134.92], [Math.ceil((EXTENT[0][2] - Z) * 100) / 100, Math.floor((EXTENT[1][2] - Z) * 100) / 100], [-44.91, 33.53], [-39.18, 40.14], [-57.52, 56.12]]); // inward to 0.01
  p.home(HOME, [EXTENT[0], EXTENT[1].map((x, k) => (k === 2 ? 70 : x))]);
  assert.equal(end(ranges[2], 'max'), 70 - Z);
});

test("a refused target: the host's own rest is outside the space (its way out), the user's is past the wall", async () => {
  const { p, ranges } = panel();
  await tick();
  const held = [-0.0021, 0.0155, -30.5726, -0.0021, 0.0023, 32.1367]; // where Enable held a fallen platform (felix)
  const why = 'L1 R1 limit 25.7° − 1.5° error';
  p.adopt(held);
  await tick(); // the host closes it: the target, the host's
  assert.deepEqual(p.pose(), held);
  p.ask();
  p.ranges({ pose: held, refused: why });
  assert.match(p.root.textContent, /outside the motion space: the platform rests here \(L1 R1 limit/);
  assert.doesNotMatch(p.root.textContent, /past the wall/);
  ranges[5].value = '33';
  ranges[5].dispatchEvent(new Event('input')); // no walls: the host's answer decides
  ranges[5].dispatchEvent(new Event('change'));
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
  ranges[0].dispatchEvent(new Event('input'));
  assert.equal(+boxes[0].value, 5); // its own band: clamped, no round trip
  ranges[2].value = '3'; // z moves (not released: its walls not asked yet)
  ranges[2].dispatchEvent(new Event('input'));
  ranges[0].value = '8';
  ranges[0].dispatchEvent(new Event('input'));
  assert.equal(+boxes[0].value, 8); // x's band was for z = 0: stale, not clamped (the host's walk stops at the wall)
  ranges[0].dispatchEvent(new Event('change')); // settled where the host closes it, asked there
  await tick();
  p.ranges(reply(p.pose()));
  ranges[0].value = '20';
  ranges[0].dispatchEvent(new Event('input'));
  assert.equal(+boxes[0].value, 13); // the new band: clamped again
});

// the walls at the home target: z in [-20, 60] from home, every axis free a little

test('inside the dragged slider\'s fresh wall the target moves at once; the host checks it after', async () => {
  let answer;
  const { p, ranges, calls } = panel((x) => (x[0] ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 2, 20.25);
  assert.deepEqual(p.pose(), [0, 0, Z + 20.25, 0, 0, 0]); // no answer yet: taken (sure)
  assert.deepEqual(calls.shown.at(-1).plate, [0, 0, Z + 20.25, 0, 0, 0]);
  assert.ok(calls.shown.at(-1).legs); // trailing: the last that closed, while it is asked
  await tick();
  drag(ranges, 0, 4); // a second axis off the walls' target: not covered, the host decides
  assert.deepEqual(p.pose(), [0, 0, Z + 20.25, 0, 0, 0]);
  assert.equal(calls.shown.at(-1).legs, null);
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(p.pose(), [4, 0, Z + 20.25, 0, 0, 0]);
});

test('a pose the host refuses leaves the target at the last it closed, and says so', async () => {
  const { p, ranges, calls } = panel((x) => (x[0] > 5 ? { ok: false, failed: [2], why: 'leg 2 out of reach on the way' } : { ok: true, joints: J }));
  drag(ranges, 0, 3);
  await tick();
  drag(ranges, 0, 8);
  await tick();
  assert.deepEqual(p.pose(), [3, 0, Z, 0, 0, 0]);
  assert.match(p.root.textContent, /out of reach: leg 2 out of reach on the way/);
  assert.deepEqual(calls.pose.at(-1)[0], [3, 0, Z, 0, 0, 0]); // nothing unreachable was sent
  assert.deepEqual(calls.shown.at(-1).plate, [3, 0, Z, 0, 0, 0]); // the ghost on the target
});

test('a sure target the host refuses after all goes back to the last it closed, settled and walled there', async () => {
  let refuse = false;
  const { p, ranges, calls } = panel(() => (refuse ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 2, 5.25);
  await tick(); // closed
  refuse = true;
  drag(ranges, 2, 10.25);
  ranges[2].dispatchEvent(new Event('change'));
  assert.deepEqual(p.pose(), [0, 0, Z + 10.25, 0, 0, 0]); // taken as sure
  assert.deepEqual(calls.settle.at(-1), [0, 0, Z + 10.25, 0, 0, 0]); // and settled there at once
  await tick();
  assert.deepEqual(p.pose(), [0, 0, Z + 5.25, 0, 0, 0]); // the host's verdict wins
  assert.deepEqual(calls.pose.at(-1)[0], [0, 0, Z + 5.25, 0, 0, 0]); // sent back
  assert.deepEqual(calls.settle.at(-1), [0, 0, Z + 5.25, 0, 0, 0]); // checked anew where it went back to
  assert.deepEqual(calls.ask.at(-1), [0, 0, Z + 5.25, 0, 0, 0]); // and its walls
  assert.match(p.root.textContent, /out of reach: leg 1/);
});

test('a reconnect (hello: home, then the mode set again) forgets the host\'s answers', async () => {
  let down = true;
  const { p, ranges, calls } = panel((x) => (x[0] && down ? Promise.reject(new TypeError('Failed to fetch')) : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 0, 3); // sure: the target at once; its legs get no answer
  await tick();
  assert.deepEqual(p.pose(), [3, 0, Z, 0, 0, 0]);
  assert.match(p.root.textContent, /did not answer: Failed to fetch · its legs are not drawn/);
  const n = calls.asked.length;
  down = false;
  const asks = calls.ask.length;
  p.home([0, 0, 20, 0, 0, 0]); // hello: the host back (a new home) …
  await tick();
  assert.equal(calls.asked.length, n); // nothing asked yet: the redraw does
  assert.equal(calls.ask.length, asks); // nor its walls
  p.home(HOME);
  p.redraw(); // … and web/control/main.js sets the mode again
  await tick();
  assert.equal(calls.asked.length, n + 1); // asked anew, once
  assert.equal(calls.ask.length, asks + 1); // its walls, once
  assert.deepEqual(p.pose(), [3, 0, Z, 0, 0, 0]);
  assert.ok(calls.shown.at(-1).legs);
  assert.doesNotMatch(p.root.textContent, /did not answer/);
});

test('a slider released before its answer settles, and asks for walls, at the target it lands on', async () => {
  let answer;
  const { ranges, calls } = panel((x) => (x[1] ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  const asks = calls.ask.length;
  drag(ranges, 1, 6);
  ranges[1].dispatchEvent(new Event('change'));
  assert.equal(calls.settle.length, 0); // not yet decided
  assert.equal(calls.ask.length, asks);
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(calls.settle.at(-1), [0, 6, Z, 0, 0, 0]);
  assert.deepEqual(calls.ask.at(-1), [0, 6, Z, 0, 0, 0]);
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
