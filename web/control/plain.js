// The page's words for why something did not happen: a few plain words per code, else per command. The host's own text is written for the
// CLI and the logs (a leg's degrees, a revision, a file): the page never prints it, `log` keeps it in the browser's console.
import { FAULT, STOPPED_STATE } from './gate/powerstate.js';
import { words } from './hostwords.js';

const BY_CODE = Object.freeze({
  not_connected: 'Not connected', bad_value: 'Value out of range', under_calibration: 'Calibrating',
  no_device: 'Machine not plugged in', no_link: 'Machine disconnected', not_on_kind: 'Not available', outside_scope: 'Someone else has control',
});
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
const OTHER = 'Couldn\'t do that';

/** The words of a refusal {re, action, code} (the host's, or one this page shaped: proto/cmd.js refusalOf). */
function refusalWords({ re, action = null, code = null }) {
  return (code && (BY_CODE[code] ?? words.power[code])) || BY_COMMAND[`${re}.${action}`] || BY_COMMAND[re] || OTHER;
}

// what a mode still needs (hello.readiness missing[].code: host/session/modegate.py CODES)
const NEEDS = Object.freeze({ power: 'Enable first', zeros: 'Calibrate first', pose: 'Calibrate first', step: 'Calibrate first', lease: 'Someone else has control',
  busy: 'Still moving', camera: 'Camera offline', ball: 'Wrong ball', planner: 'Starting up', tilt_cap: 'Not set up for this ball', lag: 'Not set up for this ball',
  delivery: 'Needs a rebuild', stage_max: 'Turned off on this machine', kind: 'Unknown machine', unreadable: 'Something went wrong' });
/** The words of the first thing a mode misses; `state` is the machine's power state (gate/powerstate.js): a stopped one is resumed, not enabled. */
export function needWords(missing, state) {
  const code = missing?.[0]?.code;
  if (code === 'power' && [STOPPED_STATE, FAULT].includes(state))
    return 'Resume first';
  return NEEDS[code] ?? 'Not possible now';
}

/** A refusal as the page shows it: its `message` in plain words. The original goes to the console: every reader of a refusal gets this one. */
export function plainRefusal(r) {
  log(['refused', r.re, r.action].filter(Boolean).join(' '), r.message);
  return { ...r, message: refusalWords(r) };
}

/** The words of an error of the session's ({record?, fatal?, hold?}): what the operator loses by it. `hold`: the motion ended; whether the motors hold. */
export function errorWords({ record, fatal = false, hold }) {
  if (fatal)
    return 'Controller stopped';
  if (hold !== undefined)
    return hold ? 'Stopped, motors on' : 'Stopped';
  return record ? 'Recording wasn\'t saved' : 'Something went wrong';
}

/** The host's own text, for whoever debugs the page. */
export function log(where, text) {
  if (text)
    console.warn(`${where}: ${text}`);
}
