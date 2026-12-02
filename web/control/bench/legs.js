// The legs bench's logic (the crank-level rig's page): the six-leg table, the commands of its verbs, the run's progress. Pure: no DOM,
// no socket. The window that shows it is web/control/panels/legs.js. A command is [type, action, values] (a verb row's name and its values): the card
// sends it through cmd.run (web/control/proto/cmd.js), which builds the message from the verb's row in hello.verbs (its bounds are the host's, not
// copied here). What stays here is what no verb row declares: a theta (the rig-typed `target`), a script's peak (deg/s), the run shapes.
// The move's limits are the host's (hello.moveLimits, host/session/hostframe.py), passed in. The *Msg builders are the same commands
// built by cmd.build (the wire, for the golden table and the tests).

import { LEGS } from '../common.js';
import { num } from '../ui.js';
import { cmd } from '../proto/cmd.js';

export const TRIM_STEPS = [-1, -0.1, 0.1, 1]; // deg: the trim buttons (a ± step each)
export const MODES = ['arrive', 'roundtrip', 'traj']; // legs.start's shapes

const finite = (x) => typeof x === 'number' && Number.isFinite(x);
const legOk = (i) => LEGS.includes(i); // the six legs (LEGS): an integer 0..5

/** The six legs' rows: the angle each reads, the angle it is commanded, and the difference (NaN when a leg has no reading). */
export function legRows(theta, commanded) {
  return LEGS.map((leg) => {
    const t = theta?.[leg], c = commanded?.[leg];
    const err = finite(t) && finite(c) ? t - c : NaN;
    return { leg, theta: finite(t) ? Math.round(t * 10) / 10 : null, cmd: finite(c) ? Math.round(c * 10) / 10 : null, err };
  });
}

/** move on the crank-level rig: `legs` (one leg, a list, or 'all') to theta, at `speed`: a share (0,1] of the budget lim.peakMaxDegS.
 *  `lim` is hello.moveLimits ({peakMaxDegS, thetaDeg: [lo, hi]}); none before the first hello: refused. The command: [type, action, values]. */
export function moveCmd(legs, theta, speed, lim) {
  if (!lim) throw new RangeError('move: the rig\'s limits are not in hello yet');
  const [lo, hi] = lim.thetaDeg;
  const list = legs === 'all' ? LEGS : [].concat(legs);
  if (!list.length || !list.every(legOk)) throw new RangeError('move: legs 0-5 (or all)');
  if (!finite(theta) || theta < lo || theta > hi) throw new RangeError(`move: theta ${lo}..${hi} deg`);
  if (!finite(speed) || speed <= 0 || speed > 1) throw new RangeError('move: speed 0 < speed <= 1 (a share of the budget)');
  return ['move', null, { target: theta, legs: legs === 'all' ? 'all' : list, speed }];
}
/** The move's message (cmd.build of moveCmd). */
export function moveMsg(legs, theta, speed, lim) {
  const [type, action, values] = moveCmd(legs, theta, speed, lim);
  return cmd.build(type, action, values);
}

/** @param {{ mode?: string, to?: any, peak?: number, gate?: number, traj?: any[], dt?: number }} [o] */
/** script on the crank-level rig: a run of `mode` (arrive, roundtrip to `to`, or a sampled `traj` with `dt`), at most `peak` deg/s,
 * stopped past `gate` deg. The command: [type, action, values] of the script verb (name: the registry shape). */
export function startCmd(o = /** @type {any} */ ({})) {
  const { mode = 'roundtrip', to, peak, gate, traj, dt } = o;
  if (!MODES.includes(mode)) throw new RangeError(`start: mode ${MODES.join(', ')}`);
  if (!finite(peak) || peak <= 0) throw new RangeError('start: peak (deg/s) is a positive number');
  const fields = { name: mode, peak };
  if (mode === 'traj') {
    if (!Array.isArray(traj) || traj.length < 3 || !finite(dt)) throw new RangeError('start: traj (N x 6, N >= 3) and dt (s)');
    Object.assign(fields, { traj, dt });
  } else {
    if (!finite(to) && !Array.isArray(to)) throw new RangeError('start: to (theta, deg)');
    fields.to = to;
  }
  if (finite(gate) && gate > 0) fields.gate = gate;
  return ['script', null, fields];
}
/** The run's message (cmd.build of startCmd). */
export function startMsg(o = /** @type {any} */ ({})) {
  const [type, action, values] = startCmd(o);
  return cmd.build(type, action, values);
}

/** script.pause / script.resume: the command ([type, action, values]). */
export const pauseCmd = (resume) => ['script', resume ? 'resume' : 'pause', {}];
/** script.pause / script.resume's message (cmd.build of pauseCmd). */
export const pauseMsg = (resume) => {
  const [type, action, values] = pauseCmd(resume);
  return cmd.build(type, action, values);
};

/** The run as one line for the bench's progress: its phase, how far it is (prog of dur, s), and why it ended. */
export function runText(run) {
  if (!run) return 'no run';
  const head = `${run.phase} ${finite(run.prog) ? num(run.prog, 1) : '?'}/${finite(run.dur) ? num(run.dur, 1) : '?'} s`;
  return run.why ? `${head} — ${run.why}` : head;
}
