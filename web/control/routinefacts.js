// How a routine is told in one line, for every window that lists them (the routines page's shelf, the Recorder): its state, what it is, and the
// routine a run played. The catalogue is the host's (`runs` messages: {runs, routines}, host/served/routinebook.py); nothing is computed here but words.
import { num } from './ui.js';

/** `unrun`, `ran × n` or `unreadable` @param {any} r a catalogue routine */
export const stateWord = (r) => (r.error ? 'unreadable' : r.state === 'ran' ? `ran × ${r.runs}` : 'unrun');

/** the Recorder's words for a routine no run has played (its row has no Play: there is no run) */
export const unrunWord = 'not run yet';

/** what a routine is: its length and generator (or why it cannot be read) @param {any} r */
export const routineSub = (r) => (r.error ? r.error : `${num(r.duration_us / 1e6, 1)} s · ${r.recipe?.gen ?? '?'}`);

/** the routine a run played, `routine NAME · amp A` ('' for a run of none) @param {any} run a catalogue run */
export const playedWord = (run) => (run.routine ? `routine ${run.routine.name} · amp ${num(run.amp ?? 1, 2)}` : '');
