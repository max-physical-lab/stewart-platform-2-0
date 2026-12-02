// What each thing a hand can grab does, no DOM (tests/disturb_gesture.test.mjs): the plate (click: hit, drag: push),
// its rim (twist: a torque about the plate's z), the ball (a kick, wind) and the table (a jolt, a slide). Each is a host
// primitive (host/world/primitive.py): target × kind × profile, and the same press gives all of them by the dock's kind:
// a click is an impulse, a drag a stream (Hold: kept on release, Sine: looped, Wind: a gust on release).
// The caps are the host's (hello.sim.disturb.gesture), scaled by the card's percentage.
import { policy } from '../policy.js';
import { round, sig } from 'hwc/ui/format.js';
import { MIN_PX, magnitude } from './gmodel.js';
import { cmd } from '../proto/cmd.js';

export const TWIST_RAD = Math.PI / 2; // the sweep about the plate's center for the full torque
const LOOP_S = policy.disturb.loopS; // s a looped wiggle lasts (the ✕ ends it sooner)

export const TARGETS = {
  plate: { target: 'plate', kind: 'force', cap: 'force', color: '--accent', unit: 'N', unitS: 'N·s' },
  rim: { target: 'plate', kind: 'torque', cap: 'torque', color: '--pose-yaw', unit: 'N·m', unitS: 'N·m·s' },
  ball: { target: 'ball', kind: 'force', cap: 'ball', color: '--pose-roll', unit: 'N', unitS: 'N·s' },
  table: { target: 'base', kind: 'accel', cap: 'base', color: '--sky', unit: 'm/s²', unitS: 'm/s' },
};

const r1 = (xy) => xy.map((x) => Math.round(x * 10) / 10);
const r4 = (v) => v.map((x) => round(x, 4));
const where = (T, xy) => (T.target === 'plate' && T.kind === 'force' ? { point: r1(xy) } : {});
const head = (T, profile) => ({ target: T.target, kind: T.kind, profile });
const disturb = (fields) => cmd.build('sim', 'disturb', fields);

// the stream's start (the level follows as `stream` messages); a rim's stream is a yaw, the others' [1, 0, 0] until a level
export const startMsg = (T, xy) => disturb({ ...head(T, 'stream'), ...where(T, xy), dir: T.kind === 'torque' ? 'yaw' : [1, 0, 0] });
// a click: the impulse J along dir (a rim's: [0, 0, ±1], the twist's sign; the plate's hit comes down against its normal)
export const tapMsg = (T, xy, J, dir) => disturb({ ...head(T, 'impulse'), size: J, ...where(T, xy), dir: r4(dir) });
// Hold: the level the hand had, held until its ✕ (the table's has no end without its T: host/world/primitive.py)
export function holdMsg(T, xy, vec) {
  const n = Math.hypot(...vec);
  return disturb({ ...head(T, 'hold'), size: Number(sig(n, 3)), ...where(T, xy), dir: r4(vec.map((x) => x / n)) });
}
// Sine: the wiggle looped — a sine at f (Hz), or a chirp f0 → f1 — of amplitude amp along axis, for LOOP_S s
export function loopMsg(T, xy, l) {
  const { f, f1, amp, axis } = l;
  return disturb({ ...head(T, 'periodic'), size: Number(sig(amp, 3)), ...where(T, xy),
    ...(f1 === undefined ? { f: round(f, 2) } : { f0: round(f, 2), f1: round(f1, 2) }), T: LOOP_S,
    dir: T.kind === 'torque' ? 'yaw' : r4(axis) });
}
// Wind: a gust of rms `size` along dir for windS s (hello.sim.disturb.dock.windS: the host's wind preset)
export const noiseMsg = (T, xy, size, dir, windS) => disturb({ ...head(T, 'noise'), size: Number(sig(size, 3)), ...where(T, xy),
  dir: T.kind === 'torque' ? [0, 0, 1] : r4(dir), T: windS });
export const weightMsg = (xy, kg) => disturb({ target: 'plate', kind: 'mass', size: kg, point: r1(xy) });

// the level a drag makes now: h = [x, y] the unit horizontal drag on the plate (world), s = [x, up] the unit screen
// drag (Lift: the screen's vertical becomes z, for a force or the ball), lenPx its length, Rpx the plate's radius on
// the screen, cap the top (scaled). {vec, level, frac, dir} | null while the drag is too short to have a direction.
export function levelOf(T, { h, s }, lenPx, Rpx, cap, lift = false) {
  if (!(lenPx >= MIN_PX) || !h) return null;
  const frac = magnitude(lenPx, Rpx), level = Number(sig(cap * frac, 3));
  const v = lift && T.kind === 'force' ? [h[0] * Math.abs(s[0]), h[1] * Math.abs(s[0]), s[1]] : [h[0], h[1], 0];
  const n = Math.hypot(...v);
  if (!(n > 1e-9)) return null;
  const dir = v.map((x) => x / n);
  return { vec: dir.map((x) => x * level), level, frac, dir };
}
// a twist: the sweep (rad, signed, about the plate's center) -> {vec [0, 0, N·m], level, frac, dir} | null while nothing
export function twistOf(sweep, cap) {
  if (!(Math.abs(sweep) >= 0.05)) return null;
  const sign = Math.sign(sweep), frac = magnitude(Math.abs(sweep), TWIST_RAD), level = Number(sig(cap * frac, 3));
  return { vec: [0, 0, sign * level], level, frac, dir: [0, 0, sign] };
}
