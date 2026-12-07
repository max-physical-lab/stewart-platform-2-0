// How a routine is told in one line, for every window that lists them (the routines page's shelf, the Recorder): what it is, and the
// routine a run played. The catalogue is the host's (`runs` messages: {runs, routines}, host/served/routinebook.py); nothing is computed here but words.
import { num } from './ui.js';

/** the Recorder's words for a routine no run has played (its row has no Play: there is no run) */
export const unrunWord = 'not run yet';

/** what a routine is: its length and generator (or why it cannot be read) @param {any} r */
export const routineSub = (r) => (r.error ? r.error : `${num(r.duration_us / 1e6, 1)} s · ${r.recipe?.gen ?? '?'}`);

/** the conditions a routine was compiled under, in a line (the host's: host/routines/compiled.py brief), so an operator sees why a Run is refused on another machine @param {any} r */
export const conditionsWord = (r) => (r.error ? '' : r.conditions ?? 'not compiled (no conditions): recompile');

/** the routine a run played, `routine NAME` ('' for a run of none); a run recorded before routines were immutable also says its dry-run `amp` @param {any} run a catalogue run */
export const playedWord = (run) => (run.routine ? `routine ${run.routine.name}${typeof run.amp === 'number' && run.amp !== 1 ? ` · amp ${num(run.amp, 2)}` : ''}` : '');
