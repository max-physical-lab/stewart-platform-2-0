// How a routine and a recorded run are told in one line, for every window that lists them (the routines page's shelf and data
// view, the Recorder): what a routine is, the routine a run played, and a run's kind, length, ending and size. The catalogue is
// the host's (`runs` messages: {runs, routines}, host/served/routinebook.py); nothing is computed here but words.
import { num } from './ui.js';

/** the Recorder's words for a routine no run has played (its row has no Play: there is no run) */
export const unrunWord = 'not run yet';

/** what a routine is: its length and generator (or why it cannot be read) @param {any} r */
export const routineSub = (r) => (r.error ? r.error : `${num(r.duration_us / 1e6, 1)} s · ${r.recipe?.gen ?? '?'}`);

/** the conditions a routine was compiled under, in a line (the host's: host/routines/compiled.py brief), so an operator sees why a Run is refused on another machine @param {any} r */
export const conditionsWord = (r) => (r.error ? '' : r.conditions ?? 'not compiled (no conditions): recompile');

/** the routine a run played, `routine NAME` ('' for a run of none); a run recorded before routines were immutable also says its dry-run `amp` @param {any} run a catalogue run */
export const playedWord = (run) => (run.routine ? `routine ${run.routine.name}${typeof run.amp === 'number' && run.amp !== 1 ? ` · amp ${num(run.amp, 2)}` : ''}` : '');

const MB = 1e6;
/** a run's size on disk: its tape and its document together, in MB @param {any} r */
export const runSize = (r) => `${num(((r.tape?.bytes ?? 0) + (r.doc?.bytes ?? 0)) / MB, 1)} MB`;

/** what a run is, in one line: its length, how it ended, the routine it played and its size (a run recorded before the manifest
 * says only that). `kind` puts the recording's kind first, `events` adds the event count, and `sizeFirst` puts the size before
 * the routine it played: the Recorder's row differs from the routines page's in exactly those three @param {any} r */
export const runFacts = (r, { kind = false, events = false, sizeFirst = false } = {}) => (r.legacy ? `before manifests · ${runSize(r)}` : [...(kind ? [r.kind ?? '?'] : []), `${num(r.duration_s ?? 0, 1)} s`, r.ended ?? '?', ...(events ? [`${r.events ?? 0} events`] : []), ...(sizeFirst ? [runSize(r), playedWord(r)] : [playedWord(r), runSize(r)])].filter(Boolean).join(' · '));
