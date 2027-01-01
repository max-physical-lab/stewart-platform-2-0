// What each action does to the thing it grabs, no DOM (tests/disturb_gesture.test.mjs): the plate (Drag: a force along the
// hand; Hit: an impulse down onto it), the ball (the same, on the ball), and the plate's centre (Rotate: a torque about its z, by
// the hand's sweep around it). Each is a host command (host/world/kinds.py): kind × target. Drag and Rotate stream their level
// while the hand is held; Hit is one impulse on release. The caps are the host's (hello.sim.disturb.gesture), scaled by the card's
// percentage.
import { round, sig } from 'hwc/ui/format.js';
import { MIN_PX, magnitude } from './gmodel.js';
import { cmd } from 'hwc/control/proto/cmd.js';

export const TWIST_RAD = Math.PI / 2; // the sweep about the plate's center for the full torque

// the surfaces a hand grabs: plate and ball (Drag, Hit), spin (Rotate: the plate, as a whole)
export const TARGETS = {
  plate: { target: 'plate', kind: 'force', cap: 'force', color: '--accent', unit: 'N', unitS: 'N·s' },
  ball: { target: 'ball', kind: 'force', cap: 'ball', color: '--pose-roll', unit: 'N', unitS: 'N·s' },
  spin: { target: 'plate', kind: 'torque', cap: 'torque', color: '--pose-yaw', unit: 'N·m', unitS: 'N·m·s' },
};

const r1 = (xy) => xy.map((x) => Math.round(x * 10) / 10);
const r4 = (v) => v.map((x) => round(x, 4));
const where = (T, xy) => (T.kind === 'force' && T.target === 'plate' ? { point: r1(xy) } : {});
const disturb = (fields) => cmd.build('sim', 'disturb', fields);

// the stream's start (the level follows as `stream` messages): a drag, or a rotate
export const startMsg = (action, T, xy) => disturb({ kind: action, ...(T.target === 'ball' ? { target: 'ball' } : {}), ...where(T, xy) });
// a hit: the impulse J along dir (the plate's comes down against its normal; the ball's is the push away from the hand)
export const hitMsg = (T, xy, J, dir) => disturb({ kind: 'hit', target: T.target, size: J, ...where(T, xy), dir: r4(dir) });

// the level a drag makes now: h = [x, y] the unit horizontal drag on the plate (world), lenPx its length, Rpx the plate's radius on
// the screen, cap the top (scaled). {vec, level, frac, dir} | null while the drag is too short to have a direction.
export function levelOf(h, lenPx, Rpx, cap) {
  if (!(lenPx >= MIN_PX) || !h)
    return null;
  const frac = magnitude(lenPx, Rpx), level = Number(sig(cap * frac, 3));
  return { vec: [h[0] * level, h[1] * level, 0], level, frac, dir: [h[0], h[1], 0] };
}
// a rotation: the sweep (rad, signed, about the plate's center) -> {vec [0, 0, N·m], level, frac, dir} | null while nothing
export function twistOf(sweep, cap) {
  if (!(Math.abs(sweep) >= 0.05))
    return null;
  const sign = Math.sign(sweep), frac = magnitude(Math.abs(sweep), TWIST_RAD), level = Number(sig(cap * frac, 3));
  return { vec: [0, 0, sign * level], level, frac, dir: [0, 0, sign] };
}
