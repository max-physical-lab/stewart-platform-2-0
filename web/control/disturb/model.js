// The Disturb card's arithmetic, no DOM (tests/disturb.test.mjs): an arrow's length and the words of a response (the host's metrics,
// host/world/response.py).

import { num } from 'hwc/ui/format.js';

// mm of arrow for a load of `x` in a unit whose top is `top`: 20 mm at nothing, 140 at the top, sqrt between
export const arrowLength = (x, top) => 20 + 120 * Math.sqrt(Math.min(1, Math.abs(x) / top));

// A response's words (host/world/response.py metrics).
export function verdict(m) {
  if (!m)
    return '';
  const bits = [`peak ${num(m.peakMm, 3)} mm ${num(m.peakDeg, 3)}°`];
  if (m.settle != null)
    bits.push(`settled ${num(m.settle, 2)} s`);
  bits.push(`torque ${Math.round(100 * (m.load ?? 0))} %${m.saturated ? ' (saturated)' : ''}`);
  if (m.ball !== 'none')
    bits.push(m.ball === 'fell' ? 'ball fell' : `ball ≤ ${num(m.ballMaxMm)} mm`);
  if (m.fault)
    bits.push(`trip: ${m.fault}`);
  if (m.inSpace === false)
    bits.push('left the space');
  else if (m.done && m.survived === null)
    bits.push('space unknown');
  return bits.join(' · ');
}

export const mark = (m) => (!m?.done ? '…' : m.survived === null ? '?' : m.survived ? '✓' : '✗');

// the result line of a load's response (host/world/disturb.py frame): mark · what it was · peak · settle
export function resultLine(done) {
  const m = done.metrics;
  const text = `${mark(m)} ${done.say.split(' @')[0]} · peak ${num(m.peakMm, 2)} mm · ${m.settle != null ? `settled ${num(m.settle, 1)} s` : 'not settled'}`;
  return { text, tone: m.survived === false ? 'bad' : 'ok' };
}
