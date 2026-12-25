// The confirmation table of the page's commands (Phase 3a): what confirms each command (CONFIRM: a frame's shown test, or a reply, or
// none), the wait each one has, and the keys a command is asked and confirmed under (keyOf). Pure: no store, no clock. The store
// that asks, confirms and lapses them is web/control/proto/inflight.js (it reads this table).

/** The cue text a Stop's lapsed wait gets (stopcue.js: the Machine window's cue line). */
export const STOP_UNANSWERED = 'no answer';

import { ENABLING, OFF, ON, stateOf } from '../gate/powerstate.js';

// frame(f): the frame's fields (host/session/hostframe.py): f.host.mode, f.host.certifying, f.host.script, f.paused, f.k.
export const CONFIRM = Object.freeze({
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
  job: { by: 'reply', timeout: 'ask', rearm: true }, // the records of the newest moves, to this page (move.js)
  park: { by: 'frame', timeout: 'planning', shown: (f) => f.host?.mode === 'move' || stateOf(f) === OFF }, // its move begun, or already released
  claim: { by: 'none', timeout: 'ask', rearm: true }, // the lease renewal: the lease frame is the lease's own view (lease.js)
  stream: { by: 'none', timeout: 'ask', rearm: true }, // a drag's target: each one supersedes (the host's walk decides)
  ranges: { by: 'none', timeout: 'ask', rearm: true }, // the walls of a pose: asked again for the same pose on a redraw
  'sim.preview': { by: 'none', timeout: 'ask', rearm: true }, // the pitcher's aim, previewed each time it settles (web/control/catch/pitcher.js)
});
const NONE = Object.freeze({ by: 'none', timeout: 'ask' });
/** What confirms the command: its CONFIRM entry, or NONE for one the table does not name. */
export function confirmOf(key) {
  return CONFIRM[key] ?? NONE;
}
/** The key a command is asked and confirmed under: its type, and its action when it has one. */
export function keyOf(type, action = null) {
  return action == null ? type : `${type}.${action}`;
}
