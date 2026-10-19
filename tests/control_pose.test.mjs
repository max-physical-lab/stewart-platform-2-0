// The Target window (web/control/pose.js) on a fake DOM: one home. The target
// starts at the host's home, the sliders read from it, an adopted target is
// not the user's to send, and the target itself stays absolute (about pose 0).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { posePanel } = await import('../web/control/pose.js');
const HOME = [0, 0, 30, 0, 0, 0]; // motion_space.json's rest pose, off pose 0
const EXTENT = [[-125.008, -120.002, -50.75, -44.91, -39.184, -57.526],  // its extents (hello.space)
  [123.716, 134.924, 91.986, 33.535, 40.14, 56.122]];

function panel() {
  const calls = { pose: [], settle: [], drive: [] };
  const desk = { add: ({ body, end }) => { const root = document.createElement('section'); root.append(...end, ...body); return { root }; } };
  const p = posePanel(desk, {
    home: HOME, extent: EXTENT,
    drive: (x) => { calls.drive.push([...x]); return { ok: true }; },
    onPose: (x, how) => calls.pose.push([[...x], how.adopted]),
    onSettle: (x) => calls.settle.push([...x]),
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

test('a slider moves the target from home; Home puts it back', () => {
  const { p, ranges, calls, home } = panel();
  ranges[2].value = '10';
  ranges[2].dispatch('input');
  assert.deepEqual(p.pose(), [0, 0, 40, 0, 0, 0]); // absolute: home + 10
  assert.deepEqual(calls.pose.at(-1), [[0, 0, 40, 0, 0, 0], false]); // the user's: Stream sends it
  home.dispatch('click');
  assert.deepEqual(p.pose(), HOME);
  assert.deepEqual(calls.settle.at(-1), HOME);
});

test("an adopted target is shown from home and marked the host's (not sent), once", () => {
  const { p, boxes, calls } = panel();
  p.adopt([0, 0, 25.000000012, 0, 0, 1e-9]);
  assert.deepEqual(calls.pose.at(-1)[1], true);
  assert.deepEqual(boxes.map((b) => +b.value), [0, 0, -5, 0, 0, 0]); // to 0.01, no float noise
  const n = calls.pose.length;
  p.adopt([0, 0, 25.000000012, 0, 0, 1e-9]);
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

test("a refused target: the host's own rest is outside the space (its way out), the user's is past the wall", () => {
  const { p, ranges } = panel();
  const rest = [-0.0021, 0.0155, -30.5726, -0.0021, 0.0023, 32.1367]; // where Enable held a fallen platform (felix)
  const why = 'L1 R1 limit 25.7° − 1.5° error';
  p.adopt(rest);
  p.ask();
  p.ranges({ pose: rest, refused: why });
  assert.match(p.root.textContent, /outside the motion space: the platform rests here \(L1 R1 limit/);
  assert.doesNotMatch(p.root.textContent, /past the wall/);
  ranges[5].value = '33';
  ranges[5].dispatch('input');
  ranges[5].dispatch('change'); // the user's target now: asked anew
  p.ranges({ pose: p.pose(), refused: why });
  assert.match(p.root.textContent, /past the wall: L1 R1 limit/);
});

test("a slider's band holds only while the other five axes are where it was computed", () => {
  const { p, ranges } = panel();
  const reply = (pose) => ({ pose, lo: pose.map((x) => x - 5), hi: pose.map((x) => x + 5),
    why: { lo: Array(6).fill('wall'), hi: Array(6).fill('wall') } });
  p.ask();
  p.ranges(reply(HOME));
  ranges[0].value = '8';
  ranges[0].dispatch('input');
  assert.equal(p.pose()[0], 5); // its own band: clamped, no round trip
  ranges[2].value = '3'; // z moves (not released: its walls not asked yet)
  ranges[2].dispatch('input');
  ranges[0].value = '8';
  ranges[0].dispatch('input');
  assert.equal(p.pose()[0], 8); // x's band was for z = 0: stale, not clamped (the host's walk stops at the wall)
  ranges[0].dispatch('change'); // asked at the new target
  p.ranges(reply(p.pose()));
  ranges[0].value = '20';
  ranges[0].dispatch('input');
  assert.equal(p.pose()[0], 13); // the new band: clamped again
});
