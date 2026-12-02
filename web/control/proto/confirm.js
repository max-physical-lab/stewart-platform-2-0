// The confirmation table of the page's commands (Phase 3a): what confirms each command (CONFIRM: a frame's shown test, or a reply, or
// none), the wait each one has, and the keys a command is asked and confirmed under (keyOf, askKey). Pure: no store, no clock. The store
// that asks, confirms and lapses them is web/control/proto/inflight.js (it reads this table).

/** The cue text a Stop's lapsed wait gets (stopcue.js: the Power window's cue area). */
export const STOP_UNANSWERED = 'sent — no answer from the host';

/** The power states in which the machine is not driving: a Stop is answered by a frame in one of them. The host's enable guard is
 *  ("off", "stopped") (host/safety/powerrules.py STATES). "fault" is added here on purpose: the firmware's STOP on a fault keeps the state
 *  fault and brakes the drives (firmware/g474/core/fw_power.c: braked = true, state unchanged), so a fault frame after a Stop means the
 *  machine stopped. Transitional states (booting, enabling, on, clearing) are not stopped. Pinned against both sources by the
 *  stopped-states test (tests/control_inflight.test.mjs). */
export const STOPPED_STATES = Object.freeze(['off', 'stopped', 'fault']);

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
      if (e.pre?.name === v.name && s.elapsed > (now - e.t0) / 1000) return false;
      e.ran = true;
      return s.elapsed < s.T;
    }
    return e.ran === true && !s;
  } },
  // a Stop is shown when nothing runs and nothing is being certified: a certification the Stop cancels stays on the frame (`certifying`)
  // until its worker call returns, so the frame shows the cancel's end (frame() waits for it, up to policy.inflight.planning)
  // a frame without host says nothing about the script (undefined: no info, neither shown nor a change of the ask)
  stopScript: { by: 'frame', timeout: 'ask', rearm: true, stop: true, shown: (f) => (f.host ? !f.host.script && !f.host.certifying : undefined) }, // a repeat is sent (stopRepeat)
  'power.enable': { by: 'frame', timeout: 'ask', shown: (f) => ['enabling', 'on'].includes(f.host?.power?.state) }, // the drives enabling (or on)
  'power.release': { by: 'frame', timeout: 'ask', shown: (f) => f.host?.power?.state === 'off' }, // the drives released
  // E-stop: never dropped; a repeat is sent (the host brakes again). Shown when the frame shows the machine stopped (STOPPED_STATES).
  'power.stop': { by: 'frame', timeout: 'ask', rearm: true, stop: true, shown: (f) => STOPPED_STATES.includes(f.host?.power?.state) },
  // the leg booted: frame.power_can.reboot is the legs a reboot takes (host/safety/powerrules.py reboot_legs: the angle unknown, the drive off);
  // a leg that left it has its angle back. The row is an object {legs} while a reboot is allowed; else the refusal's code, a string: when no
  // leg is left to take (the last one booted) the host writes 'nothing_to_reboot', which means the asked leg has booted too; any other
  // code (state_not_allowed) confirms nothing. Pinned by tests/power_can_reboot.json (the host's own encoding)
  // one entry per leg (askKey: 'power.reboot.<leg>'): each leg's ask is its own; the frame shows its leg, and the host's refusal names it
  'power.reboot': { by: 'frame', timeout: 'reboot', shown: (f, v) => {
    const r = f.power_can?.reboot;
    if (r === 'nothing_to_reboot') return true;
    return r != null && typeof r === 'object' && !r.legs.includes(v.leg);
  } },
  'claim.take': { by: 'frame', timeout: 'ask', shown: (f, v) => f.lease?.holder != null && f.lease.holder === v.you }, // this page (its id, hello.you) holds the lease
  move: { by: 'reply', timeout: 'planning' }, // the host's planned reply (move.js), or its refusal
  claim: { by: 'none', timeout: 'ask', rearm: true }, // the lease renewal: the lease frame is the lease's own view (lease.js)
  stream: { by: 'none', timeout: 'ask', rearm: true }, // a drag's target: each one supersedes (the host's walk decides)
  ranges: { by: 'none', timeout: 'ask', rearm: true }, // the walls of a pose: asked again for the same pose on a redraw
  // the reads the page repeats on a timer (web/control/calibrate/panel.js policy.calibrate.poll, shorter than the lapse): a repeat is the next read, not a double send
  'cal.status': { by: 'none', timeout: 'ask', rearm: true },
  'cal.job': { by: 'none', timeout: 'ask', rearm: true },
  'cal.history': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision': { by: 'none', timeout: 'ask', rearm: true },
  // a measurement or a diff asked again is the next one: each press is a request (the host's refusal or reply ends it)
  'cal.diff': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision.measure': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision.tau': { by: 'none', timeout: 'ask', rearm: true },
  'sim.preview': { by: 'none', timeout: 'ask', rearm: true }, // the pitcher's aim, previewed each time it settles (web/control/catch/pitcher.js)
});
const NONE = Object.freeze({ by: 'none', timeout: 'ask' });
// the commands asked per value: each value is its own ask (a reboot per leg), so two legs can be asked and confirmed independently
const KEYED = Object.freeze({ 'power.reboot': 'leg' });
/** What confirms the command: its CONFIRM entry, or NONE for one the table does not name (a per-value key takes its base's entry). */
export function confirmOf(key) { return CONFIRM[key] ?? CONFIRM[KEYED_BASE(key)] ?? NONE; }
function KEYED_BASE(key) { for (const b of Object.keys(KEYED)) if (key.startsWith(`${b}.`)) return b; return key; }
/** The key of a command: its type, and its action when it has one. */
export function keyOf(type, action = null) { return action == null ? type : `${type}.${action}`; }
/** The key a command asks under: keyOf, plus the value it is asked per (a reboot's leg: 'power.reboot.2'). */
export function askKey(type, action, values = {}) {
  const base = keyOf(type, action);
  const field = KEYED[base];
  return field === undefined ? base : `${base}.${values[field]}`;
}