// The Target window (web/control/pose.js) on a fake DOM: one home. The target
// starts at the host's home, the sliders read from it, an adopted target is
// not the user's to send, and the target itself stays absolute (about pose 0).
// Reachability: the host's answer (drive -> Promise), or at once inside the
// dragged slider's fresh wall (wall.js).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { posePanel } = await import('../web/control/pose.js');
const HOME = [0, 0, 30, 0, 0, 0]; // motion_space.json's rest pose, off pose 0
const EXTENT = [[-125.008, -120.002, -50.75, -44.91, -39.184, -57.526],  // its extents (hello.space)
  [123.716, 134.924, 91.986, 33.535, 40.14, 56.122]];

const tick = () => new Promise((r) => setImmediate(r)); // the host's answers (resolved promises) land

// host(pose, sure) -> the answer, or a Promise of it (default: it closes)
function panel(host = () => ({ ok: true, failed: [], why: null })) {
  const calls = { pose: [], settle: [], drive: [], ask: [] };
  const desk = { add: ({ body, end }) => { const root = document.createElement('section'); root.append(...end, ...body); return { root }; } };
  const p = posePanel(desk, {
    home: HOME, extent: EXTENT,
    drive: (x, sure) => { calls.drive.push([[...x], sure]); return Promise.resolve(host(x, sure)); },
    onPose: (x, how) => calls.pose.push([[...x], how.adopted]),
    onSettle: (x) => calls.settle.push([...x]),
    onAsk: (x) => calls.ask.push([...x]),
  });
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
  assert.deepEqual(calls.pose.at(-1), [[0, 0, 40, 0, 0, 0], false]); // the user's: Stream sends it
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

// the walls at the home target: z in [-20, 60] (absolute), every axis free a little
const WALLS = { pose: HOME, lo: [-10, -10, -20, -5, -5, -5], hi: [10, 10, 60, 5, 5, 5],
  why: { lo: ['x', 'y', 'z', 'r', 'p', 'w'], hi: ['x', 'y', 'z', 'r', 'p', 'w'] } };
const drag = (ranges, k, x) => { ranges[k].value = String(x); ranges[k].dispatch('input'); };

test('inside the dragged slider\'s fresh wall the target moves at once; the host checks it after', async () => {
  const { p, ranges, calls } = panel();
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 2, 20);
  assert.deepEqual(p.pose(), [0, 0, 50, 0, 0, 0]); // no answer yet: taken (sure)
  assert.deepEqual(calls.drive.at(-1), [[0, 0, 50, 0, 0, 0], true]);
  drag(ranges, 0, 4); // a second axis off the walls' target: not covered, the host decides
  assert.deepEqual(p.pose(), [0, 0, 50, 0, 0, 0]);
  assert.equal(calls.drive.at(-1)[1], false);
  await tick();
  assert.deepEqual(p.pose(), [4, 0, 50, 0, 0, 0]);
});

test('a pose the host refuses leaves the target at the last it closed, and says so', async () => {
  const { p, ranges, calls } = panel((x) => (x[0] > 5 ? { ok: false, failed: [2], why: 'leg 2 out of reach on the way' } : { ok: true }));
  drag(ranges, 0, 3);
  await tick();
  drag(ranges, 0, 8);
  await tick();
  assert.deepEqual(p.pose(), [3, 0, 30, 0, 0, 0]);
  assert.match(p.root.textContent, /unreachable: leg 2 out of reach on the way/);
  assert.deepEqual(calls.pose.at(-1)[0], [3, 0, 30, 0, 0, 0]); // nothing unreachable was sent
});

test('a sure target the host refuses after all goes back to the last it closed', async () => {
  let refuse = false;
  const { p, ranges, calls } = panel(() => (refuse ? { ok: false, failed: [1], why: null } : { ok: true }));
  p.ask();
  p.ranges(WALLS);
  drag(ranges, 2, 5);
  await tick(); // closed
  refuse = true;
  drag(ranges, 2, 10);
  assert.deepEqual(p.pose(), [0, 0, 40, 0, 0, 0]); // taken as sure
  await tick();
  assert.deepEqual(p.pose(), [0, 0, 35, 0, 0, 0]); // the host's verdict wins
  assert.deepEqual(calls.pose.at(-1)[0], [0, 0, 35, 0, 0, 0]); // sent back
  assert.deepEqual(calls.drive.at(-1), [[0, 0, 35, 0, 0, 0], true]);
  assert.match(p.root.textContent, /unreachable: leg 1/);
});

test('a slider released before its answer settles, and asks for walls, at the target it lands on', async () => {
  let answer;
  const { p, ranges, calls } = panel(() => new Promise((r) => { answer = r; }));
  drag(ranges, 1, 6);
  ranges[1].dispatch('change');
  assert.equal(calls.settle.length, 0); // not yet decided
  assert.equal(calls.ask.length, 0);
  answer({ ok: true });
  await tick();
  assert.deepEqual(calls.settle.at(-1), [0, 6, 30, 0, 0, 0]);
  assert.deepEqual(calls.ask.at(-1), [0, 6, 30, 0, 0, 0]);
});

test('entering a slider mode redraws the target: a pose still awaiting its answer no longer counts', async () => {
  let answer;
  const { p, ranges, boxes, calls } = panel((x, sure) => (sure ? { ok: true } : new Promise((r) => { answer = r; })));
  drag(ranges, 1, 6); // unsure (no walls): waits
  p.redraw();
  assert.deepEqual(calls.drive.at(-1), [HOME, true]);
  assert.equal(+boxes[1].value, 0); // the sliders back on the target
  answer({ ok: true }); // its late answer: older than the redraw
  await tick();
  assert.deepEqual(p.pose(), HOME);
});

test('no answer from the host: said, and nothing decided', async () => {
  const { p, ranges } = panel(() => ({ ok: false, failed: [], why: null, error: 'no answer in time' }));
  drag(ranges, 0, 3);
  await tick();
  assert.deepEqual(p.pose(), HOME);
  assert.match(p.root.textContent, /the host did not answer: no answer in time/);
});
