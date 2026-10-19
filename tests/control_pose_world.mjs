// The Target window's test harness (control_pose*.test.mjs): a fake DOM, one
// home, a fake host; the walls at home.
import { install } from './fake_dom.mjs';

install();
const { posePanel } = await import('../web/control/pose.js');
export const HOME = [0, 0, 30, 0, 0, 0]; // motion_space.json's rest pose, off pose 0
export const EXTENT = [[-125.008, -120.002, -50.75, -44.91, -39.184, -57.526],  // its extents (hello.space)
  [123.716, 134.924, 91.986, 33.535, 40.14, 56.122]];

export const tick = () => new Promise((r) => setImmediate(r)); // the host's answers (resolved promises) land
export const J = [[0, 0, 0, 0, 0, 0]];

// host(pose, body) -> the host's /api/place answer, or a Promise of it (default: it closes);
// the clock moves 100 ms a reading: every question is past the gap. The mode is entered (redraw).
export function panel(host = () => ({ ok: true, joints: J })) {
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

// the walls at the home target: z in [-20, 60] (absolute), every axis free a little
export const WALLS = { pose: HOME, lo: [-10, -10, -20, -5, -5, -5], hi: [10, 10, 60, 5, 5, 5],
  why: { lo: ['x', 'y', 'z', 'r', 'p', 'w'], hi: ['x', 'y', 'z', 'r', 'p', 'w'] } };
export const drag = (ranges, k, x) => { ranges[k].value = String(x); ranges[k].dispatch('input'); };
