// What a compile's answer says about a routine, in words and numbers (host/served/realroutines.py _data: the routine's facts and its check).
// Pure: no DOM. The check is the walk of the compile about this hub's home: the verdict a Run is held to (a routine is run as it was compiled, for this machine).
import { num } from 'hwc/control/ui.js';
import { AXIS_NAMES as AXES, AXIS_UNITS as UNITS } from '../poseaxes.js';

/**
 * The verdict of a compiled routine: {tone: 'ok' | 'warn' | 'bad', text}. `bad` (the walk leaves the motion space) and `k > 1` (the crank would have
 * to be slowed: a routine is never slowed, so a run refuses) are both a routine that cannot run; `ampMax` is the largest scale of its amplitudes that could.
 * @param {any} data a `compiled` reply's data
 */
export function verdict(data) {
  const c = data.check;
  if (c.bad)
    return { tone: 'bad', text: `Out of reach at ${num(c.bad[0], 2)} s: use a smaller amplitude` };
  if (c.k > 1 + 1e-9) {
    return { tone: 'bad', text: `Too fast: amplitude ×${num(c.ampMax ?? 1 / c.k, 2)} or less, or frequency ÷${num(c.k, 2)}` };
  }
  return { tone: 'ok', text: 'Ready to run' };
}

/** The facts as [label, value] rows, in the order they are read. @param {any} data */
export function facts(data) {
  const c = data.check;
  return [
    ['length', `${num(data.duration, 2)} s`],
    ['peak', data.peak.map((p, i) => `${AXES[i]} ${num(p, 2)} ${UNITS[i]}`).join(' · ')],
    ['crank', `${num(c.peak, 0)} °/s of ${num(c.cap, 0)} · ${num(c.accel, 0)} of ${num(c.accelCap ?? 0, 0)} °/s²`],
    ['largest scale', c.ampMax == null ? 'none (out of reach)' : `×${num(c.ampMax, 3)} of these amplitudes`],
  ];
}
