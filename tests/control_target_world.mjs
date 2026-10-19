// The Target's world for its tests (control_target*.test.mjs): a model host
// (reach along x), its questions held open until answered, fake time.
import { makeTarget } from '../web/control/target.js';

export const key = (p) => p.map((x) => x.toFixed(6)).join(',');
let LIMIT = 50; // the model host's reach along x (a reconnect may change it)
export const reach = (x) => { LIMIT = x; };
export const closes = (p) => p[0] < LIMIT;
export const J = (p) => [[p[0] / 100, p[1] / 100, 0, 0, 0, 0]]; // a pose's joints in the model (one leg is enough)
const cm = (x) => Math.round(x * 1e8) / 1e6; // a joint back to its pose coordinate (no float noise)
export const legsOf = (legs) => (legs ? `${cm(legs[0][0])},${cm(legs[0][1])}` : null);
export const timeout = () => Object.assign(new Error('signal timed out'), { name: 'TimeoutError' });

export function rng(seed) { // mulberry32
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
export const flush = () => new Promise((r) => setImmediate(r));

export function world() {
  let t = 0;
  const timers = [], asks = [], targets = [];
  const w = { shown: null, note: '', shows: 0, targets, asks, tags: new Map() };
  w.tag = (pose, t) => w.tags.set(key(pose), t); // what the sliders' pose was when it came (sure…): asks carry it
  const place = (body, signal) => new Promise((resolve, reject) => {
    const a = { body, done: false, tag: w.tags.get(key(body.pose)) ?? null };
    a.answer = (x) => { if (!a.done) { a.done = true; resolve(x); } };
    a.fail = (e) => { if (!a.done) { a.done = true; reject(e); } };
    signal.addEventListener('abort', () => a.fail(signal.reason));
    asks.push(a);
  });
  w.T = makeTarget({ start: [0, 0, 0, 0, 0, 0], place, now: () => t,
    later: (f, ms) => { const h = { at: t + ms, f }; timers.push(h); return h; },
    deadline: () => new AbortController().signal, // timeouts are events here
    onTarget: (g, how) => targets.push({ g, how }), onShow: (v) => { w.shown = v; w.shows++; }, onNote: (s) => { w.note = s; } });
  w.open = () => asks.filter((a) => !a.done);
  w.advance = (ms) => {
    t += ms;
    for (const h of timers.splice(0)) if (h.at <= t) h.f(); else timers.push(h);
  };
  w.due = () => timers.length > 0;
  return w;
}

// the host's answer to an open question, by the model (or a failure)
export function reply(a, how = 'host') {
  if (how === 'timeout') a.fail(timeout());
  else if (how === 'network') a.fail(new TypeError('Failed to fetch'));
  else if (how === 'wrong') a.answer({ ok: false, failed: [3], why: 'leg 3 disagrees' });
  else a.answer(closes(a.body.pose) ? { ok: true, joints: J(a.body.pose) } : { ok: false, failed: [1], why: 'leg 1 out of reach' });
}
