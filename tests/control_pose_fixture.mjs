import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The Target window on happy-dom (tests/control_pose* share it).
import { install } from 'hwc/test-dom.mjs';
import { HOME } from './home_pose.mjs';

install();
const { posePanel } = await import('hwc/control/pose.js');

export { HOME };
export const Z = HOME[2]; // the home's z: the tests' poses are home plus an offset in z
export const EXTENT = [[-125.008, -120.002, -50.75, -44.91, -39.184, -57.526],  // its extents (hello.space)
  [123.716, 134.924, 91.986, 33.535, 40.14, 56.122]];

export const tick = () => new Promise((r) => setImmediate(r)); // the host's answers (resolved promises) land
export const J = [[0, 0, 0, 0, 0, 0]];

// host(pose, body) -> the host's /api/place answer, or a Promise of it (default: it closes);
// the clock moves 100 ms a reading: every question is past the gap. The mode is entered (redraw).
export function panel(host = () => ({ ok: true, joints: J }), extent = EXTENT) {
  const calls = { pose: [], settle: [], asked: [], ask: [], shown: [], stream: [] };
  let t = 0;
  const p = posePanel({ reason: laneFor(), 
    home: HOME, extent, timing: { now: () => (t += 100) },
    host: (body) => { calls.asked.push(body); return Promise.resolve(host(body.pose, body)); },
    show: (v) => calls.shown.push(v),
    onPose: (x, how) => calls.pose.push([[...x], how.adopted]),
    stream: (x) => { calls.stream.push([...x]); return true; },
    onSettle: (x) => calls.settle.push([...x]),
    onAsk: (x) => calls.ask.push([...x]),
  });
  p.root.prepend(...p.end); // the card's head (mini, hint), where Pose control puts them
  p.redraw();
  const boxes = p.root.querySelectorAll('input').filter((i) => i.getAttribute('type') === 'number'); // x y z roll pitch yaw
  const ranges = p.root.querySelectorAll('input').filter((i) => i.getAttribute('type') === 'range');
  const rest = p.root.querySelectorAll('button').find((b) => b.textContent === 'Rest'); // the Rest button: the rest pose as the target
  return { p, calls, boxes, ranges, rest };
}

export const WALLS = { pose: HOME, lo: [-10, -10, -20, -5, -5, -5], hi: [10, 10, 60, 5, 5, 5],
  why: { lo: ['x', 'y', 'z', 'r', 'p', 'w'], hi: ['x', 'y', 'z', 'r', 'p', 'w'] } };
export const drag = (ranges, k, x) => { ranges[k].value = String(x); ranges[k].dispatchEvent(new Event('input')); };
