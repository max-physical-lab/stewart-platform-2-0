// The hands’ command mapping (gesture.js asks it; pure: no press state, no DOM): the words a live line shows (LABEL, liveSay),
// a drag’s head and direction word, the click’s direction by target, the streams by kind, and what a release does by its press
// (releaseOf). The state machine (gesture.js) owns the press and sends the messages; this module says which one.
import { sigText } from '../units.js';
import { axisWord } from './gmodel.js';

export const LABEL = { hit: 'PUSH', hold: 'HOLD', sine: 'SINE', wind: 'WIND' }; // the words of a drag by kind
// the HUD’s live line while a press loads: the head (TWIST or the kind’s word), the level and the cap in the unit, the share of the cap,
// the direction. Non-finite numbers are the dash (sigText), never NaN in words
export const liveSay = (head, unit, level, frac, dirText, cap) =>
  `${head} ${sigText(level, 2)} ${unit} · ${Math.round(100 * frac)} % · ${dirText} · cap ${sigText(cap, 2)} ${unit}`;
// the head of a drag’s line: TWIST for a torque, else the kind’s word
export const headOf = (kind, torque) => (torque ? 'TWIST' : LABEL[kind]);
// the direction word of a drag’s line: the yaw sign for a torque, else the axis word of the level’s direction
export const dirWordOf = (torque, dir) => (torque ? (dir[2] < 0 ? '−yaw' : '+yaw') : axisWord(dir));
// the click’s direction: the plate’s normal (down onto it, given by the caller), the rim’s twist sign, the ball’s and the table’s the
// dock’s arrow (dir, a unit vector)
export const clickDirOf = (key, { normal, twist, dir }) => (key === 'plate' ? normal : key === 'rim' ? [0, 0, twist] : dir);
// a drag streams its level in every kind but Wind (a gust is sent once, on release)
export const streamsIn = (kind) => kind !== 'wind';
// what a release does: 'loop' (a wiggle was looped: commit it), 'tap' (a click: its impulse), 'sine' (a wiggle with no loop: the end,
// then the no-wiggle result), 'gust' (Wind: one gust at the level), 'hold' (Hold, or Shift in any kind: the hold, or the end when
// the hold is refused), 'end' (a push ends its stream)
export function releaseOf({ kind, shift, pushing, looped }) {
  if (looped) return 'loop';
  if (!pushing) return 'tap';
  if (kind === 'sine') return 'sine';
  if (kind === 'wind') return 'gust';
  if (kind === 'hold' || shift) return 'hold';
  return 'end';
}
