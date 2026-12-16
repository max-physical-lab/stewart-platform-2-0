// What a compile's answer says about a routine, in words and numbers (host/served/realroutines.py _data: the routine's facts, its stamped conditions and its check).
// Pure: no DOM. The check is the walk of the compile about this hub's home: the verdict a Run is held to (a routine is run as it was compiled, for this machine).
import { num } from '../ui.js';

export const AXES = Object.freeze(['x', 'y', 'z', 'roll', 'pitch', 'yaw']);
export const UNITS = Object.freeze(['mm', 'mm', 'mm', '°', '°', '°']);

/**
 * The verdict of a compiled routine: {tone: 'ok' | 'warn' | 'bad', text}. `bad` (the walk leaves the motion space) and `k > 1` (the crank would have
 * to be slowed: a routine is never slowed, so a run refuses) are both a routine that cannot run; `ampMax` is the largest scale of its amplitudes that could.
 * @param {any} data a `compiled` reply's data
 */
export function verdict(data) {
  const c = data.check;
  if (c.bad)
    return { tone: 'bad', text: `leaves the motion space at ${num(c.bad[0], 2)} s: lower the amplitude or move the path` };
  if (c.k > 1 + 1e-9) {
    const by = c.peak > c.cap ? `crank ${num(c.peak, 0)} > ${num(c.cap, 0)} °/s` : `crank acceleration ${num(c.accel, 0)} > ${num(c.accelCap ?? 0, 0)} °/s²`;
    return { tone: 'bad', text: `too fast (${by}): a routine is never slowed, so a Run would refuse it. Compile a gentler one: its amplitudes ×${num(c.ampMax ?? 1 / c.k, 2)} or less, or a lower frequency (f/${num(c.k, 2)}, ${num(data.duration * c.k, 1)} s)` };
  }
  return { tone: 'ok', text: `within the crank's limits (speed ${num(c.peak, 0)} of ${num(c.cap, 0)} °/s, acceleration ${num(c.accel, 0)} of ${num(c.accelCap ?? 0, 0)} °/s²)` };
}

/** The facts as [label, value] rows, in the order they are read. @param {any} data */
export function facts(data) {
  const c = data.check;
  return [
    ['length', `${num(data.duration, 2)} s · ${data.n} rows every ${num(data.dt_us / 1000, 2)} ms`],
    ['peak', data.peak.map((p, i) => `${AXES[i]} ${num(p, 2)} ${UNITS[i]}`).join(' · ')],
    ['crank', `${num(c.peak, 0)} °/s of ${num(c.cap, 0)} · ${num(c.accel, 0)} of ${num(c.accelCap ?? 0, 0)} °/s²`],
    ['largest scale', c.ampMax == null ? 'none (leaves the motion space)' : `×${num(c.ampMax, 3)} of these amplitudes`],
    ['compiled for', data.conditions ?? '–'],
    ['table error', `${num(data.roundtrip, 4)} mm or ° at the worst row`],
  ];
}
