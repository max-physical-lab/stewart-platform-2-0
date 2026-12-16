// The page's windows, declared once (the contract: web/control/window/defineWindow.js). Each entry names a window, the commands a refusal of which it
// answers (`owns`), and its desk layout (`layout`; none: not a desk window, the top bar). `owns`: a key is a command type ('calrun'), a
// type and action ('sim.pause'), or a prefix of the verb row's widget (a key ending in `.` or `-`: 'power.' owns widget 'power.reboot').
// A refusal's owner: its widget's prefix first, then type.action, then type (route). No owner: the Now panel (the page's fallback).
//
// layout (web/control/win/desk.js lays the desk out from it; web/control/plan.js keeps the columns):
//   column   'left' | 'right' | 'bottom': the plan's column the window starts in (its order in the column: this list's order)
//   size     the size it opens at (its sizes are the desk's: a card or panel's add())
//   min      the smallest size a fitted desk may give it (undefined: its first size)
//   shrink   the rank of the window in the shrink list (lower first; the cards first); undefined: not in it
//   strip    the rank of a window in the narrow view's instrument strip (web/control/win/strip.js): a collapsed tile along the bottom edge
//   safety   true: stays above every other window (its controls are never covered)
//   squeeze  px: the least a column may give a window whose body scrolls (web/control/win/geometry.js stack)
//   library  the component menu: group ('Control' | 'Calibration' | 'Monitor'), rank in the group, default (on a first visit's desk)
//   narrow   the narrow view's overrides (web/control/win/strip.js): min (its smallest size there), shrink (its rank there); absent: not listed there
const SOURCE = {
  power: { owns: ['power', 'power.'],
    library: { group: 'Control', rank: 0, default: true }, layout: { column: 'left', size: 'm', min: 'm', safety: true, narrow: { min: 's' } } }, // the page's one E-stop: never off the desk
  target: { owns: ['stream', 'ranges', 'move', 'move.', 'script', 'stopScript', 'target.'], // Pose control: Stream, Move's draft, Script (its widgets script.run / script.stop route by their type)
    library: { group: 'Control', rank: 1, default: true }, layout: { column: 'left', size: 'm', min: 'm', narrow: { min: 's' } } },
  collision: { owns: [], library: { group: 'Calibration', rank: 1, default: true }, layout: { column: 'left', size: 'm', shrink: 2, narrow: { shrink: 2 } } },
  pitcher: { owns: ['sim', 'pitcher.'], // a sim action no other window owns (web/control/catch/view.js: its own actions)
    library: { group: 'Control', rank: 2, default: true }, layout: { column: 'left', size: 'm', shrink: 1, narrow: { shrink: 1 } } },
  disturb: { owns: ['sim.disturb', 'sim.stream', 'disturb.'],
    library: { group: 'Control', rank: 3, default: true }, layout: { column: 'left', size: 'm', min: 'm', squeeze: 160, narrow: { min: 'm' } } }, // Disturb: the dock's three actions
  legs: { owns: ['script.pause', 'script.resume'], library: { group: 'Control', rank: 4, default: true }, layout: { column: 'left', size: 'm' } }, // pause and resume are its own (exact keys); Run and move-all share their types with Pose control and Move (web/control/panels/legs.js)
  fan: { owns: ['fan', 'fan.', 'light', 'light.'], library: { group: 'Control', rank: 5 }, layout: { column: 'left', size: 'm' } }, // the G474's two PWM outputs: the fan (PC7) and the lamp (PE3) (web/control/panels/fan.js)
  drives: { owns: [], library: { group: 'Monitor', rank: 2 }, layout: { column: 'right', size: 'm', shrink: 6, strip: 1 } },
  tracking: { owns: [], library: { group: 'Monitor', rank: 3 }, layout: { column: 'right', size: 'm', shrink: 5, strip: 2 } },
  ball: { owns: [], library: { group: 'Monitor', rank: 4 }, layout: { column: 'right', size: 'm', shrink: 7, strip: 4 } },
  camera: { owns: [], library: { group: 'Monitor', rank: 5 }, layout: { column: 'right', size: 's', shrink: 8, strip: 5 } },
  // calibrate: job_stopped is the host's Stop report (an event routed by its type: the window's event member, defineWindow.js)
  calibrate: { owns: ['cal', 'calrun', 'cal-', 'job_stopped'], library: { group: 'Calibration', rank: 0 }, layout: { column: 'right', size: 'm', shrink: 10 } },
  now: { owns: [], library: { group: 'Monitor', rank: 0, default: true }, layout: { column: 'bottom', size: 'm', shrink: 3, narrow: { shrink: 3 } } }, // the Now panel: the page's fallback
  time: { owns: [], library: { group: 'Monitor', rank: 1, default: true }, layout: { column: 'bottom', size: 'm', min: 's', shrink: 4, strip: 3 } }, // the bottom row's fill (plan.js); a chart
  recorder: { owns: ['rec', 'rec.', 'runs', 'runs.'], library: { group: 'Monitor', rank: 7 }, layout: { column: 'right', size: 'm', shrink: 11 } }, // record the session, the catalogue of runs, a run played in place (web/control/panels/recorder.js)
  console: { owns: ['mode', 'claim', 'lease.', 'bar.', 'sim.timescale', 'sim.pause', 'pause.'] }, // the top bar: modes, who drives, rate, Pause
};
// frozen all the way down: an owns list or a layout is the registry's, never a window's to change
const deepFreeze = (o) => {
  for (const v of Object.values(o))
  if (v && typeof v === 'object')
  deepFreeze(v);
  return Object.freeze(o);
};
export const WINDOWS = deepFreeze(SOURCE);
export const WINDOW_IDS = Object.freeze(Object.keys(WINDOWS));

/** the component menu's groups, in their order: each a list of the ids its windows (library: { group, rank }) hold, by rank */
const GROUP_ORDER = Object.freeze(['Control', 'Calibration', 'Monitor']);
export const groupsOf = (windows = WINDOWS) => {
  const out = Object.fromEntries(GROUP_ORDER.map((g) => [g, []]));
  for (const id of Object.keys(windows)) {
    const lib = windows[id].library;
    if (!lib)
      continue;
    if (!(lib.group in out))
      throw new Error(`registry: ${id} is in no menu group ${lib.group}`);
    out[lib.group].push({ id, rank: lib.rank });
  }
  return Object.fromEntries(GROUP_ORDER.map((g) => [g, out[g].sort((a, b) => a.rank - b.rank).map((x) => x.id)]));
};
/** the windows a first visit's desk shows (library.default), in the registry's order */
export const defaultOf = (windows = WINDOWS) => Object.keys(windows).filter((id) => windows[id].library?.default);

const desk = () => WINDOW_IDS.filter((id) => WINDOWS[id].layout);
/** the desk window's layout (undefined: none, the window is not on the desk) */
export const layoutOf = (id) => WINDOWS[id]?.layout;
/** the ids in a column, in the registry's order */
export const columnOf = (column) => desk().filter((id) => WINDOWS[id].layout.column === column);
/** the instrument strip's ids, in their rank order (the narrow view) */
export const stripIds = () => desk().filter((id) => WINDOWS[id].layout.strip != null).sort((a, b) => WINDOWS[a].layout.strip - WINDOWS[b].layout.strip);
/** the shrink list, in rank order: the desk's, or the narrow view's (narrow: a window is in it by its narrow rank) */
export const shrinkIds = (narrow = false) => desk().filter((id) => rank(id, narrow) != null).sort((a, b) => rank(a, narrow) - rank(b, narrow));
const rank = (id, narrow) => (narrow ? WINDOWS[id].layout.narrow?.shrink : WINDOWS[id].layout.shrink);
/** the windows with a squeeze (px) */
export const squeezeIds = () => desk().filter((id) => WINDOWS[id].layout.squeeze != null);

// The bus (bus.js busFrom): each registration of the page's windows' steps, in the order they run. A stage is a key of bus.js's HELLO or FRAME
// (`hello`, `frame`); ties in a stage run in this list's order. `view: true`: the step only draws the machine's state, so a playing recording's frames go through it too (bus.js). The 25 entries are the page's registrations, in the page's order (the
// window with a hello and a frame at two places in the order: gate). `control_bus.test.mjs` holds the order.
export const BUS = Object.freeze([
  { name: 'reload', hello: 'page' }, { name: 'words', hello: 'page' }, { name: 'lead', hello: 'page' }, { name: 'modes', hello: 'page' },
  { name: 'verbs', hello: 'page' }, { name: 'lease', hello: 'page', frame: 'lease' }, { name: 'power', hello: 'page', frame: 'power' },
  { name: 'inflight', frame: 'inflight' }, { name: 'pitcher', hello: 'page' }, { name: 'tabs', hello: 'page' }, { name: 'forget', hello: 'page' },
  { name: 'stage', hello: 'page' }, { name: 'sim-windows', hello: 'page' }, { name: 'gate', hello: 'gate' }, { name: 'mode', frame: 'mode' },
  { name: 'pause', frame: 'pause' }, { name: 'gate', frame: 'gate' }, { name: 'refusals', frame: 'refusals' }, { name: 'world', frame: 'world' },
  { name: 'sim-frames', frame: 'sim' }, { name: 'kin', frame: 'pose', view: true }, { name: 'adopt', frame: 'pose' }, { name: 'ball', frame: 'ball', view: true },
  { name: 'readouts', frame: 'instruments', view: true }, { name: 'instruments', frame: 'instruments' },
].map((u) => Object.freeze(u)));
