// What a compile's answer says about a routine, in words and numbers (host/served/realroutines.py _data: the routine's facts and the check at amp 1).
// Pure: no DOM. The check is the host's estimate (the walk about this hub's home at amp 1); a run certifies again and decides (the page says so).
import { num } from '../ui.js';

export const AXES = Object.freeze(['x', 'y', 'z', 'roll', 'pitch', 'yaw']);
export const UNITS = Object.freeze(['mm', 'mm', 'mm', '°', '°', '°']);

/**
 * The verdict of a compiled routine: {tone: 'ok' | 'warn' | 'bad', text}. `bad` (the walk leaves the motion space) and `k > 1` (the crank would have
 * to be slowed: a routine is never slowed, so a run refuses) are both a routine that cannot run at amp 1; `ampMax` is the largest amp that can.
 * @param {any} data a `compiled` reply's data
 */
export function verdict(data) {
  const c = data.check;
  if (c.bad) return { tone: 'bad', text: `leaves the motion space at ${num(c.bad[0], 2)} s: lower the amplitude or move the path` };
  if (c.k > 1 + 1e-9) {
    const by = c.peak > c.cap ? `crank ${num(c.peak, 0)} > ${num(c.cap, 0)} °/s` : `crank acceleration ${num(c.accel, 0)} > ${num(c.accelCap ?? 0, 0)} °/s²`;
    return { tone: 'bad', text: `too fast at amp 1 (${by}): a routine is never slowed, so it would be refused. Run at amp ≤ ${num(c.ampMax ?? 1 / c.k, 2)} (effective f/${num(c.k, 2)}, ${num(data.duration * c.k, 1)} s)` };
  }
  return { tone: 'ok', text: `within the crank's limits at amp 1 (speed ${num(c.peak, 0)} of ${num(c.cap, 0)} °/s, acceleration ${num(c.accel, 0)} of ${num(c.accelCap ?? 0, 0)} °/s²)` };
}

/** The facts as [label, value] rows, in the order they are read. @param {any} data */
export function facts(data) {
  const c = data.check;
  return [
    ['length', `${num(data.duration, 2)} s · ${data.n} rows every ${num(data.dt_us / 1000, 2)} ms`],
    ['peak', data.peak.map((p, i) => `${AXES[i]} ${num(p, 2)} ${UNITS[i]}`).join(' · ')],
    ['crank', `${num(c.peak, 0)} °/s of ${num(c.cap, 0)} · ${num(c.accel, 0)} of ${num(c.accelCap ?? 0, 0)} °/s²`],
    ['most amp', c.ampMax == null ? 'none (leaves the motion space)' : num(c.ampMax, 3)],
    ['table error', `${num(data.roundtrip, 4)} mm or ° at the worst row`],
  ];
}
