// The page's one gate: why a control waits, or null (go). A control is asked by its verb row (hello.verbs: lease, drives, pausedOk, stopNow,
// power) or by a named kind ('mode:balance': the mode's readiness). The page keeps no copy of the host's policy: each reason follows from
// the row's published fields, in the host's own order: the link, then the lease (admit_common), then the pause (emuadmit), then the
// machine's state (the handler's own check). Every window reads it through gate.why(key); the words are the reasons table below.
// A key with no verb row on this machine is not here (its kind or rig does not have the verb): its reason is WHY.absent, the control is
// hidden where it is bound (web/control/gate/bind.js), and it is no lock anywhere; a stop key with no row is still a stop (STOP_ROW: never locked).
// Pure apart from the store: facts() is read on each ask (fresh).
//
// facts() -> {up, paused, off, state, lead, readiness, row(type, action)}
//   calibrating: the host's calibration job runs: it locks every row that drives, but for what ends it (endsCalibration);
//   held: why the host refuses every motion (its own words for the hold that stands: host.power.held), or null: it locks the rows that move the
//   plate, the ones that need the machine on; a mode's switch only shows its controls, so only a mode that starts moving (balance) is one;
//   playback: the run being played back in place (web/control/playback/), or null: it locks every row that is not a stop or a data row (below);
//   up: the link; paused: the simulation (Pause, or asked); state: the power ('on' | 'off' | 'stopped' | …; the hello's gate block, the frame's
//   host.power); off: state is not 'on' (kept for the callers that asked it); lead: who else drives (lease.js view().lead, null when this
//   page may); readiness: hello.readiness (modereg, the modes that may run); row(type, action): the verb row on this machine, or null.
//
// Decisions (the review of the gate store, 2026-12-02; each is a row field or a rule below, not a table of exceptions):
// - a stop (power.stop, stopScript, calrun.job.stop: the host row's `stop` field) is never locked: not by the link, a state, a lease
//   or a pause (every stop row is pausedOk: tests/control_gate_table.test.mjs pins it). DV8 (E-stop never disabled), corrected wording:
//   refused locally when the page knows the link is down (cmd.run: "Not connected", nothing queued); otherwise sent, and flagged "no answer" when nothing answers within the ask wait (policy.inflight.ask, 2 s).
//   The page cannot see a dead socket: a send that answers true with no frame is that case, and is flagged by the stop's cue, not refused.
// - an unknown `power` need locks (fail closed).
// - not verb rows, so not gated here: the playground's
//   loads (the world's own controls); a card's own switches (a toggle, its state is the host's frame) bind only where they send a verb.
// - calrun.vision.follow is locked by the pause and the lease (the emulator's admit refuses it while paused), not by the power: the host
//   stops an on machine itself (visionzero), so its row says power any.
import { gate as modeReadiness } from '../modebar.js';
import { BOOTING, CLEARING, ENABLING, FAULT, needKnown, needMet, OFF, stateValue, STOPPED_STATE, UNKNOWN } from './powerstate.js';

// the reasons, one table: the words a locked control shows (its title, its line); the host's own words are not translated here
export const WHY = { down: 'Not connected', paused: 'Paused', off: 'Motors are off', absent: 'Not available',
  playback: 'Playing a recording', calibrating: 'Calibrating', busy: 'Not possible now' };
// what the machine's state says when a control needs it on
const STATE_WHY = Object.freeze({ [OFF]: WHY.off, [BOOTING]: 'Starting', [ENABLING]: 'Turning on', [CLEARING]: 'Clearing', [STOPPED_STATE]: 'Stopped', [FAULT]: 'Safety stop' });
// a reason that says the control is not on this machine: it is hidden, not locked (bind.js, console.js, web/control/notice/index.js)
export const isAbsent = (w) => w === WHY.absent;
export const LEASED = 'Someone else has control';
// the need a row with no `power` field reads: not a need the page knows, so it locks
const UNDECLARED = '(undeclared)';

// a stop is the host row's `stop` field (power.stop, calrun.job.stop, stopScript). It is never locked: the operator must always be able to
// stop the machine, so a press with no link is refused where it is shown, and a silent one is flagged by its cue (inflight)
export const isStop = (row) => !!row && row.stop === true; // the host's own field (hello.verbs `stop`: a stop, never locked by the page)

// the machine's state a row needs (its `power` field, per rig: hello.verbs): the handler's own check, as the probes pin it
// (tests/test_gate_rows.py): on (the crank rig's stream: a stopped tick drops the pose), off (calrun.current, restore: the drives off),
// off-or-stopped (camera calibration), on-or-stopped, any
// the state a row's need reads (powerstate.js: the one vocabulary; a state the page does not know is 'unknown', which locks every need but any)
function stateReason(f, row) {
  // a row with no `power` is undeclared: an unknown need, so it locks (never open by default; the host publishes every row's power)
  const need = row.power ?? UNDECLARED, state = f.state !== undefined ? stateValue(f.state) : UNKNOWN; // no state given: unknown (never 'on' by default)
  if (need === 'any')
    return null;
  if (!needKnown(need))
    return WHY.busy; // fail closed: a field this page does not know locks (never open by default)
  if (needMet(need, state))
    return null;
  if (need === 'off')
    return 'Release first';
  if (need === 'off-or-stopped')
    return 'Stop first';
  return STATE_WHY[state] ?? WHY.busy; // on, on-or-stopped
}

// a stop with no row on this machine (the host publishes its row in hello.verbs; a stop is never locked whether or not it is there)
const STOP_ROW = Object.freeze({ lease: 'free', pausedOk: true, stop: true, power: 'any' });
const STOP_NAME = /(^|\.)stop$|^stopScript$/; // power.stop, calrun.job.stop, stopScript (the names the host's stop rows carry)

// what a running calibration gives way to (host/served/recalibrate.py LETS_GO): the drives let go
const endsCalibration = (row) => row.type === 'power' && ['release', 'motor'].includes(row.action);

const movesPlate = (row) => row.drives === true && row.power === 'on' && row.type !== 'mode';

// who has the machine instead of this press, in the host's order: another page, the calibration, the pause; else null
function takenReason(f, row) {
  if (row.lease !== 'free' && f.lead)
    return LEASED; // another page leads (admit_common, before the pause)
  if (f.calibrating && row.drives && !endsCalibration(row))
    return WHY.calibrating; // the job has the machine (host/served/recalibrate.py refusal)
  return !row.pausedOk && f.paused ? WHY.paused : null; // the simulation is paused: only what a paused one takes (emuadmit)
}

// the reason a row waits for, given the facts: the first of the host's refusals that holds, else null
export function reasonOf(f, row) {
  if (!row)
    return WHY.absent; // no row on this machine: not here (hidden, see isAbsent); fail closed, never open
  if (isStop(row))
    return null; // a stop is never locked (DV8): a press with no link is refused where it is shown; a silent one is flagged
  if (f.playback && !row.data)
    return WHY.playback; // a recording is playing (the Recorder): nothing commands the machine, only data verbs (the row's `data`) stay open: the one place this is decided
  if (!f.up)
    return WHY.down; // the link: nothing reaches the host
  return takenReason(f, row) ?? stateReason(f, row) ?? (f.held && movesPlate(row) ? f.held : null); // the machine's state, by the row's own field; then the hold
}

/** @typedef {{ why: (key: any) => string | null, facts: () => any, on: (fn: () => void) => () => void, changed: () => void, subscribers: () => number }} Gate */
// a key that names a stop (no row on this machine): 'power.stop', 'stopScript', or {type, action} of one
const stopKey = (name) => STOP_NAME.test(name);
// a key in either spelling, as one [type, action]: {type, action} or 'type' / 'type.action' (an action may have dots: calrun.job.stop)
const keyOf = (key) => {
  if (key && typeof key === 'object')
    return [key.type, key.action ?? null];
  const s = String(key), dot = s.indexOf('.');
  return dot < 0 ? [s, null] : [s.slice(0, dot), s.slice(dot + 1)];
};
const nameOf = ([type, action]) => (action == null ? type : `${type}.${action}`);
// the gate: why(key) with key a verb row, {type, action}, 'type' / 'type.action', or 'mode:NAME' (a mode's readiness, after the rest)
export function createGate(facts) {
  const subs = new Set();
  return {
    why(key) {
      const f = facts();
      if (typeof key === 'string' && key.startsWith('mode:')) {
        const name = key.slice(5);
        // the mode row is the strictest of its values; its power is the mode's readiness; Idle has no state check on the host (realcmd.mode)
        const row = facts().row('mode', null);
        return reasonOf(f, row && name === 'idle' ? { ...row, power: 'any' } : row) ?? (name === 'balance' ? f.held : null) ?? modeReadiness(f.readiness, name, f.state).why;
      }
      const [type, action] = keyOf(key), name = nameOf([type, action]);
      const row = f.row(type, action) ?? (stopKey(name) ? STOP_ROW : null);
      return reasonOf(f, row);
    },
    facts,
    // on(fn): called by changed(), which the page calls when a fact moves (lock); the returned function removes fn
    on(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
    changed() {
      for (const fn of subs)
      fn();
    },
    subscribers: () => subs.size,
  };
}

// The facts the page's gate reads (web/control/main.js createGate), as the page's shared state holds them (web/control/state/pageState.js). session: each hello
// (its verb rows may differ); a change of any field re-applies the locks (web/control/main.js subscribes with it).
// mode: lock() reads the mode (the stream and move targets' gates differ by it), so a mode change relocks; sendWhy is a gate.why call, read live.
export const gateFacts = (s) => ({ link: s.link, paused: s.paused, power: s.power, lease: s.lease, ready: s.ready, mode: s.mode, session: s.session, playback: s.playback, calibrating: s.calibrating, held: s.held });

// the facts nothing holds beyond (linked, unpaused, unleaded, no state, no playback), with `more`'s facts differing: a page
// whose only facts are the link and the verb rows (the routines page) reads its gate through these, so the rows the host
// publishes decide every lock it can take, never a hand-written copy of the row's fields on the page
export const openFacts = (more = () => ({})) => () => ({ up: true, paused: false, off: false, state: UNKNOWN, lead: null, readiness: null, playback: null, calibrating: false, row: () => ({ lease: 'free', pausedOk: true, power: 'any' }), ...more() });

// a gate with nothing holding: a card built without the page (a test, a card on its own) is open, its controls go
export const openGate = () => createGate(openFacts());
