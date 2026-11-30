// The legs bench's logic (the crank-level rig's page, docs/unify-plan/12 §3.6): the six-leg table, the messages of its verbs, the run's
// progress. Pure: no DOM, no socket. The window that shows it is the layout's (U7, not yet chosen). Every verb message is built by
// verbMsg from the verb's row in hello.verbs (web/control/verbmsg.js): its bounds are the host's, not copied here. What stays here is
// what no verb row declares: a theta (the rig-typed `target`), a script's peak (deg/s), the run shapes.

import { verbMsg } from '../verbmsg.js';

export const LEGS = [0, 1, 2, 3, 4, 5];
export const TRIM_STEPS = [-1, -0.1, 0.1, 1]; // deg: the trim buttons (a ± step each)
export const TH_RANGE = [0, 95]; // deg: a move's theta (crankmap TH_MIN..TH_MAX)
export const PEAK_MAX = 15; // deg/s: the fastest move (crankmap MOVE_PEAK_MAX)
export const MODES = ['arrive', 'roundtrip', 'traj']; // legs.start's shapes

const finite = (x) => typeof x === 'number' && Number.isFinite(x);
const legOk = (i) => Number.isInteger(i) && i >= 0 && i < 6;

/** The six legs' rows: the angle each reads, the angle it is commanded, and the difference (NaN when a leg has no reading). */
export function legRows(theta, cmd) {
  return LEGS.map((leg) => {
    const t = theta?.[leg], c = cmd?.[leg];
    const err = finite(t) && finite(c) ? t - c : NaN;
    return { leg, theta: finite(t) ? Math.round(t * 10) / 10 : null, cmd: finite(c) ? Math.round(c * 10) / 10 : null, err };
  });
}

/** calrun.trim(leg, deg) from the trim row (|deg| bounded by the row; not 0). RangeError when the host would refuse it. */
export function trimMsg(row, leg, deg) {
  if (deg === 0) throw new RangeError('trim: a step, not 0');
  return verbMsg(row, { leg, deg });
}

/** move on the crank-level rig (12 §3.3) from the move row: `legs` (one leg, a list, or 'all') to theta, at `speed`: a share (0,1] of the
 *  budget PEAK_MAX deg/s (host/cranklevel/rigdata.py MOVE_SPEED['crank-level'] = 7 / 15). The theta range is the rig's (TH_RANGE: rig-typed, no row bound). */
export function moveMsg(row, legs, theta, speed = 7 / PEAK_MAX) {
  const list = legs === 'all' ? LEGS : [].concat(legs);
  if (!list.length || !list.every(legOk)) throw new RangeError('move: legs 0-5 (or all)');
  if (!finite(theta) || theta < TH_RANGE[0] || theta > TH_RANGE[1]) throw new RangeError(`move: theta ${TH_RANGE[0]}..${TH_RANGE[1]} deg`);
  if (!finite(speed) || speed <= 0 || speed > 1) throw new RangeError('move: speed 0 < speed <= 1 (a share of the budget)');
  return verbMsg(row, { target: theta, legs: legs === 'all' ? 'all' : list, speed });
}

/** @param {{ mode?: string, to?: any, peak?: number, gate?: number, traj?: any[], dt?: number }} [o] */
/** script on the crank-level rig (12 §3.3): a run of `mode` (arrive, roundtrip to `to`, or a sampled `traj` with `dt`), at most `peak` deg/s,
 * stopped past `gate` deg. The message is the script verb's: { type: 'script', name, … } (name: the registry shape). */
export function startMsg(o = /** @type {any} */ ({})) {
  const { mode = 'roundtrip', to, peak, gate, traj, dt } = o;
  if (!MODES.includes(mode)) throw new RangeError(`start: mode ${MODES.join(', ')}`);
  if (!finite(peak) || peak <= 0) throw new RangeError('start: peak (deg/s) is a positive number');
  const msg = { type: 'script', name: mode, peak };
  if (mode === 'traj') {
    if (!Array.isArray(traj) || traj.length < 3 || !finite(dt)) throw new RangeError('start: traj (N x 6, N >= 3) and dt (s)');
    Object.assign(msg, { traj, dt });
  } else {
    if (!finite(to) && !Array.isArray(to)) throw new RangeError('start: to (theta, deg)');
    msg.to = to;
  }
  if (finite(gate) && gate > 0) msg.gate = gate;
  return msg;
}

/** script.pause / script.resume. */
export const pauseMsg = (resume) => ({ type: 'script', action: resume ? 'resume' : 'pause' });

/** calrun.current from the current row: six mA values (or one, for all six), sent only while the machine is off (the G474 takes a current only
 *  then). null: not now. The bounds are the row's. */
export function currentMsg(row, ma, state) {
  if (state !== 'off') return null;
  if (Array.isArray(ma) && ma.length !== 6) throw new RangeError('current: six values (one per leg), or one for all six');
  return verbMsg(row, { ma: Array.isArray(ma) ? ma.map(Number) : Number(ma) });
}

/** The run as one line for the bench's progress: its phase, how far it is (prog of dur, s), and why it ended. */
export function runText(run) {
  if (!run) return 'no run';
  const head = `${run.phase} ${finite(run.prog) ? run.prog.toFixed(1) : '?'}/${finite(run.dur) ? run.dur.toFixed(1) : '?'} s`;
  return run.why ? `${head} — ${run.why}` : head;
}
