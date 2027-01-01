// This machine's desk plan: its windows table (the registry's SOURCE, frozen by makeRegistry), the bus's stage order, and the
// plain refusal/needs words - the machine-specific tables the page's shared modules take as arguments (hwc/control/plan.js
// makes PLAN from the registry; hwc/control/plain.js setPlainWords takes the words below). page.js wires them in.
import { makeRegistry, groupsOf as pureGroupsOf, defaultOf as pureDefaultOf } from 'hwc/control/window/registry.js';
import { makePlan, modeNames, phoneGroups } from 'hwc/control/plan.js';

const SOURCE = {
  // the Machine window: its state, what is wrong with it, the page's one E-stop: never off the desk
  power: { owns: ['power', 'power.', 'park', 'cal', 'cal-', 'calrun', 'recalibrate'],
    library: { group: 'Control', rank: 0, default: true }, layout: { column: 'left', size: 'm', min: 'm', safety: true, narrow: { min: 's' } } },
  target: { owns: ['stream', 'ranges', 'move', 'move.', 'script', 'stopScript', 'target.'], // Pose control: Stream, Move's draft, Script (its widgets script.run / script.stop route by their type)
    library: { group: 'Control', rank: 1, default: true }, layout: { column: 'left', size: 'm', min: 'm', narrow: { min: 's' } } },
  pitcher: { owns: ['sim', 'pitcher.'], // a sim action no other window owns (web/control/catch/view.js: its own actions)
    library: { group: 'Control', rank: 2, default: true }, layout: { column: 'left', size: 'm', shrink: 1, narrow: { shrink: 1 } } },
  disturb: { owns: ['sim.disturb', 'sim.stream', 'disturb.'],
    library: { group: 'Control', rank: 3, default: true }, layout: { column: 'left', size: 'm', min: 'm', squeeze: 160, narrow: { min: 'm' } } }, // Disturb: the dock's three actions
  fan: { owns: ['fan', 'fan.', 'light', 'light.'], library: { group: 'Control', rank: 5 }, layout: { column: 'left', size: 'm' } }, // the G474's two PWM outputs: the fan (PC7) and the lamp (PE3) (web/control/panels/fan.js)
  drives: { owns: [], library: { group: 'Monitor', rank: 2 }, layout: { column: 'right', size: 'm', shrink: 6, strip: 1 } },
  tracking: { owns: [], library: { group: 'Monitor', rank: 3 }, layout: { column: 'right', size: 'm', shrink: 5, strip: 2, recorded: true } },
  camera: { owns: [], library: { group: 'Monitor', rank: 4 }, layout: { column: 'right', size: 's', shrink: 8, strip: 4 } },
  time: { owns: [], library: { group: 'Monitor', rank: 1, default: true }, layout: { column: 'bottom', size: 'm', min: 's', shrink: 4, strip: 3, recorded: true } }, // the bottom row's fill (plan.js); a chart
  recorder: { owns: ['rec', 'rec.', 'runs', 'runs.'], library: { group: 'Monitor', rank: 7 }, layout: { column: 'right', size: 'm', shrink: 11 } }, // record the session, the catalogue of runs, a run played in place (web/control/panels/recorder.js)
  console: { owns: ['mode', 'claim', 'lease.', 'bar.', 'sim.timescale', 'sim.pause', 'pause.'] }, // the top bar: modes, who drives, rate, Pause
};

export const registry = makeRegistry(SOURCE);
export const WINDOWS = registry.WINDOWS;
export const { WINDOW_IDS, layoutOf, stripIds, shrinkIds, squeezeIds } = registry;
export const groupsOf = (windows = WINDOWS) => pureGroupsOf(windows);
export const defaultOf = (windows = WINDOWS) => pureDefaultOf(windows);
export { modeNames, phoneGroups };
export const PLAN = makePlan(registry, 'time'); // the bottom row's fill ('time', below) takes the room left

const BUS = Object.freeze([
  { name: 'words', hello: 'page' }, { name: 'lead', hello: 'page' }, { name: 'modes', hello: 'page' },
  { name: 'verbs', hello: 'page' }, { name: 'lease', hello: 'page', frame: 'lease' }, { name: 'power', hello: 'page', frame: 'power' },
  { name: 'inflight', frame: 'inflight' }, { name: 'pitcher', hello: 'page' }, { name: 'tabs', hello: 'page' }, { name: 'forget', hello: 'page' },
  { name: 'stage', hello: 'page' }, { name: 'sim-windows', hello: 'page' }, { name: 'gate', hello: 'gate' }, { name: 'mode', frame: 'mode' },
  { name: 'pause', frame: 'pause' }, { name: 'gate', frame: 'gate' }, { name: 'refusals', frame: 'refusals' }, { name: 'world', frame: 'world' },
  { name: 'sim-frames', frame: 'sim' }, { name: 'kin', frame: 'pose', view: true }, { name: 'adopt', frame: 'pose' }, { name: 'ball', frame: 'ball', view: true },
  { name: 'readouts', frame: 'instruments', view: true }, { name: 'instruments', frame: 'instruments' },
].map((u) => Object.freeze(u)));
export { BUS };

const BY_COMMAND = Object.freeze({
  mode: 'Couldn\'t change mode', stream: 'Couldn\'t follow the target', move: 'Couldn\'t move', park: 'Couldn\'t park', script: 'Couldn\'t run it',
  ranges: 'Couldn\'t check the reach', claim: 'Couldn\'t take control', fan: 'Fan didn\'t answer', light: 'Lamp didn\'t answer',
  rec: 'Couldn\'t record', runs: 'Couldn\'t read the recordings', 'runs.delete': 'Couldn\'t delete it', routines: 'Couldn\'t do that',
  sim: 'Couldn\'t do that', 'sim.pause': 'Couldn\'t pause', 'sim.timescale': 'Couldn\'t change the speed', 'sim.kind': 'Couldn\'t change the ball',
  'sim.place': 'Couldn\'t place the ball', 'sim.drop': 'Couldn\'t drop the ball', 'sim.throw': 'Couldn\'t throw the ball',
  'sim.preview': 'No throw reaches the plate', 'sim.flick': 'Couldn\'t flick the ball', 'sim.push': 'Couldn\'t push the ball',
  'sim.disturb': 'Couldn\'t push there', 'sim.stream': 'Couldn\'t push there',
  power: 'Not possible now', 'power.enable': 'Motors didn\'t turn on', 'power.release': 'Couldn\'t release', 'power.clear': 'Couldn\'t clear',
  'power.motor': 'Couldn\'t switch the motors', 'calrun.dismiss': 'Calibrate instead', calrun: 'Couldn\'t calibrate',
});
const NEEDS = Object.freeze({ power: 'Enable first', zeros: 'Calibrate first', pose: 'Calibrate first',
  busy: 'Still moving', camera: 'Camera offline', planner: 'Starting up', tilt_cap: 'Not set up for this ball',
  delivery: 'Needs a rebuild', kind: 'Unknown machine', unreadable: 'Something went wrong', imu_level: 'Calibrate first' });
/** plain.js's machine tables (setPlainWords in main.js, before the page starts) */
export const PLAIN_WORDS = { byCommand: BY_COMMAND, needs: NEEDS };
