// This machine's desk plan: its windows table (the registry's SOURCE, frozen by makeRegistry), the bus's stage order, and the
// plain refusal/needs words - the machine-specific tables the page's shared modules take as arguments (hwc/control/plan.js
// makes PLAN from the registry; hwc/control/plain.js setPlainWords takes the words below). page.js wires them in.
import { makeRegistry, groupsOf as pureGroupsOf, defaultOf as pureDefaultOf } from 'hwc/control/window/registry.js';
import { makePlan, modeNames, phoneGroups } from 'hwc/control/plan.js';
import { ENABLING, OFF, ON, stateOf } from 'hwc/control/gate/powerstate.js';
import { setPlainWords } from 'hwc/control/plain.js';
import { setConfirmTable } from 'hwc/control/proto/confirm.js';
import { setEndedWords } from 'hwc/control/routinefacts.js';
import './poseaxes.js';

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
/** plain.js's machine tables */
export const PLAIN_WORDS = { byCommand: BY_COMMAND, needs: NEEDS };

// The confirmation table (hwc/control/proto/confirm.js): what confirms each command, its wait, and the keys it is
// asked and confirmed under. frame(f): the frame's fields (host/session/hostframe.py): f.host.mode, f.host.certifying, f.host.script, f.paused, f.k.
/** @typedef {{ by: string, timeout: string, shown?: (f: any, v: any, e: any, now: any) => any, stop?: boolean, rearm?: boolean }} ConfirmEntry */
const CONFIRM_TABLE = /** @type {Record<string, ConfirmEntry>} */ (Object.freeze({
  // a mode is shown when the host's mode is it; a certification of its way in (f.host.certifying) is pending, not the answer: the wait
  // is the planning one (5–27 s, 449-run-latency), a refusal ends it
  mode: { by: 'frame', timeout: 'planning', shown: (f, v) => f.host.mode === v.mode },
  'sim.pause': { by: 'frame', timeout: 'ask', shown: (f, v) => !!f.paused === v.on },
  'sim.timescale': { by: 'frame', timeout: 'ask', shown: (f, v) => Math.abs(f.k - v.k) < 1e-9 },
  // a run shows as its script (name, elapsed under T); a run that ran and is gone from the next frame finished between two frames: shown
  // a run already live when the press was sent (e.pre, the last frame's run) of this name: only a run that began after the press is this
  // one, its elapsed no more than the time since the press (now - e.t0); the refusal still ends the wait first (refuse)
  script: { by: 'frame', timeout: 'planning', shown: (f, v, e, now) => {
    const s = f.host.script;
    if (s?.name === v.name) {
      if (e.pre?.name === v.name && s.elapsed > (now - e.t0) / 1000)
        return false;
      e.ran = true;
      return s.elapsed < s.T;
    }
    return e.ran === true && !s;
  } },
  // a Stop is shown when nothing runs and nothing is being certified: a certification the Stop cancels stays on the frame (`certifying`)
  // until its worker call returns, so the frame shows the cancel's end (frame() waits for it, up to policy.inflight.planning)
  // a frame without host says nothing about the script (undefined: no info, neither shown nor a change of the ask)
  stopScript: { by: 'frame', timeout: 'ask', rearm: true, stop: true, shown: (f) => (f.host ? !f.host.script && !f.host.certifying : undefined) }, // a repeat is sent (stopRepeat)
  'power.enable': { by: 'frame', timeout: 'ask', shown: (f) => [ENABLING, ON].includes(stateOf(f)) }, // the drives enabling (or on)
  'power.release': { by: 'frame', timeout: 'ask', shown: (f) => stateOf(f) === OFF }, // the drives released
  'power.motor': { by: 'frame', timeout: 'ask', shown: (f, v) => f.host?.power?.motor === v.state }, // the switch the G474 says (HEALTH)
  // E-stop: the board's reply identifies this press; an already stopped frame cannot confirm a new Stop.
  'power.stop': { by: 'reply', timeout: 'ask', rearm: true, stop: true },
  // Calibrate: the host answers at once with its job's view. Its Stop is shown when the job has ended, however long the reply takes
  'calrun.recalibrate': { by: 'reply', timeout: 'ask' },
  'calrun.job.stop': { by: 'frame', timeout: 'ask', rearm: true, stop: true, shown: (f) => (f.host?.recalibrate ? !f.host.recalibrate.running : undefined) },
  'claim.take': { by: 'frame', timeout: 'ask', shown: (f, v) => f.lease?.holder != null && f.lease.holder === v.you }, // this page (its id, hello.you) holds the lease
  // the routines page's verbs (host/served/realroutines.py): each is answered to this page ({type: routines, action}); a compile is asked again at each
  // edit (rearm: the newer replaces the older, whose answer is `superseded`) and takes the planning wait (a 120 s routine's walk)
  'routines.compile': { by: 'reply', timeout: 'compile', rearm: true },
  'routines.get': { by: 'reply', timeout: 'ask' },
  'routines.save': { by: 'reply', timeout: 'ask' },
  'routines.delete': { by: 'reply', timeout: 'ask' },
  // the fan and the lamp (host/machine/fan.py, light.py): the G474's answer, to this page ({type: fan|light, action}); a slider sends its next level when this one is answered (hand.js)
  'fan.set': { by: 'reply', timeout: 'ask', rearm: true },
  'fan.get': { by: 'reply', timeout: 'ask', rearm: true },
  'light.set': { by: 'reply', timeout: 'ask', rearm: true },
  'light.get': { by: 'reply', timeout: 'ask', rearm: true },
  move: { by: 'reply', timeout: 'planning' }, // the host's planned reply (move.js), or its refusal
  job: { by: 'reply', timeout: 'ask', rearm: true }, // a job's record, to this page (move.js)
  park: { by: 'frame', timeout: 'planning', shown: (f) => f.host?.mode === 'move' || stateOf(f) === OFF }, // its move begun, or already released
  claim: { by: 'none', timeout: 'ask', rearm: true }, // the lease renewal: the lease frame is the lease's own view (lease.js)
  stream: { by: 'none', timeout: 'ask', rearm: true }, // a drag's target: each one supersedes (the host's walk decides)
  ranges: { by: 'none', timeout: 'ask', rearm: true }, // the walls of a pose: asked again for the same pose on a redraw
  'sim.preview': { by: 'none', timeout: 'ask', rearm: true }, // the pitcher's aim, previewed each time it settles (web/control/catch/pitcher.js)
}));
export { CONFIRM_TABLE };

const HELP_TEXT = [
  { title: 'Time', items: ['simulated ÷ real time (log); past what this computer runs (max, hatched) it runs flat out, behind'] },
  { title: 'Mouse', items: ['drag ⠿ (top right) to move a panel, hold Shift to snap', '− / + (top left) resize it',
    'drag the view to rotate, right-drag to pan, scroll to zoom', 'click a part for its name'] },
  { title: 'Keys', items: ['M Drag tool', 'D Disturb tool', 'P pause or resume', 'Space resume (paused)',
    'Esc cancels a press or a pending Go', 'Shift lifts the plate, Alt turns it (Drag)', '⌘K / Ctrl K commands'] },
  { title: 'Disturb', items: ['Drag pushes the plate or the ball', 'Rotate twists the plate', 'Hit knocks the plate or the ball'] },
];
export { HELP_TEXT };

// Every page of this machine imports this module, so both tables are in place before its first command or refusal.
setPlainWords(PLAIN_WORDS);
setEndedWords({ words: { 'still rolling': 'Finished, ball still rolling' },
  broke: /^(because the machine left `on`|guard trip|the G474 holds|the daemon dropped|the camera stopped)/ });
setConfirmTable(CONFIRM_TABLE);
