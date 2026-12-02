// The hand gestures' arithmetic, no DOM (tests/disturb_gesture.test.mjs, tests/disturb_session.test.mjs): a drag's
// magnitude is its length over the plate's radius on the screen (both px), a click's impulse is linear in its charge,
// and the policy says which tool, pause and key take a press. The caps are the host's (hello.sim.disturb.gesture),
// scaled by the card's percentage (view.js); the page only turns a hand into numbers and a mode into a message.

import { round, sig } from 'hwc/ui/format.js';
import { cmd } from '../proto/cmd.js';

export const CHARGE_S = 1.2; // s held for the full hit
export const MIN_PX = 4; // px a drag must travel to have a direction
export const SEND_MS = 33; // the stream is sent at most this often
export const BEAT_MS = 200; // ...and repeated this often while the hand rests (the host's TTL is 1 s)
export const MOUSE_PX = 10; // px of travel that makes a mouse press a drag
export const TOUCH_PX = 14; // ...and a finger's (less exact)

// the four kinds of the dock: Hit (a click is a hit, a drag the level while it is held), Hold (the level stays after
// release, until its ✕), Sine (a wiggle is looped at its own frequency), Wind (a drag's release is a gust)
export const KINDS = [['hit', 'Hit'], ['hold', 'Hold'], ['sine', 'Sine'], ['wind', 'Wind']];
// a click on the ball or the table, with no drag: the direction the dock's arrow cycles through
export const DIRS = [[1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0]];

export const moveThreshold = (pointerType) => (pointerType === 'touch' ? TOUCH_PX : MOUSE_PX);
// a drag's magnitude: its length over the plate's radius (px), held to the cap (1)
export const magnitude = (lenPx, Rpx) => (Rpx > 0 ? Math.min(1, Math.max(0, lenPx / Rpx)) : 0);
// the cap the page may send now: the host's top, scaled by the card's percentage
export const capPct = (cap, pct) => (cap * pct) / 100;
// how full the hit's charge is after `ms` held: 0..1 (a light tap at once, the cap after CHARGE_S)
export const charge = (ms) => Math.min(1, Math.max(0, ms / 1000 / CHARGE_S));
// the charge ring's sweep (rad) and whether it is at the cap
export const ring = (ms) => ({ sweep: 2 * Math.PI * charge(ms), full: charge(ms) >= 1 });
// a click's impulse: linear in the charge to the cap, never less than a hundredth of it (a light tap is still felt)
export const impulseOf = (ms, cap) => Number(sig(cap * Math.max(0.01, charge(ms)), 3));

// a hand's message, built (cmd.build of its row) and handed to send. A value the row refuses goes to refused (the card's status) and
// nothing is sent: a pointer handler never throws out of a press. A send that answers false (the link is down) is refused too. True when sent.
export function sendBuilt(make, send, refused) {
  let msg;
  try { msg = make(); } catch (e) { refused(String(e?.message ?? e)); return false; }
  if (send(msg) === false) { refused(cmd.NOT_CONNECTED); return false; }
  return true;
}

export const streamMsg = (vec) => cmd.build('sim', 'stream', { vec: vec.map((x) => round(x, 4)) });
export const endMsg = () => cmd.build('sim', 'stream', { end: true });
// a command as the user pastes it: the event's cmd under the sim disturb envelope
export const copyText = (c) => JSON.stringify(cmd.build('sim', 'disturb', c));

// the policy (no DOM): the hands and the dock's kinds and gestures take a press only with the Disturb tool and not paused;
// End loads (and copy) is never off
export const handsOn = (tool, paused) => tool === 'disturb' && !paused;
// the Escape ladder, in order: a press in progress is pointer.js's (null); else Lift off, else the kind back to Hit,
// else the Disturb tool back to Move; null when there is nothing to undo
export function escapeStep({ pressing, lift, kind, tool }) {
  if (pressing) return null;
  if (lift) return 'lift';
  if (kind !== 'hit') return 'kind';
  if (tool === 'disturb') return 'tool';
  return null;
}
// the word of a level's direction: its dominant axis and sign ('+x', '-z'); none is '·'
export function axisWord(v) {
  const a = v.map((c) => Math.abs(c ?? 0)), m = Math.max(...a);
  if (!(m > 1e-9)) return '·';
  const i = a.indexOf(m);
  return (v[i] < 0 ? '-' : '+') + 'xyz'[i];
}
