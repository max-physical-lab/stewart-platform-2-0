// The page's one gate: why a control waits, or null (go). A control is asked by its verb row (hello.verbs: lease, drives, pausedOk, stopNow,
// power) or by a named kind ('mode:balance': the mode's readiness). The page keeps no copy of the host's policy: each reason follows from
// the row's published fields, in the host's own order: the link, then the lease (admit_common), then the pause (emuadmit), then the
// machine's state (the handler's own check). Every window reads it through gate.why(key); the words are the reasons table below.
// A key with no verb row on this machine is gated as the strictest row (STRICT_ROW: a lease and a pause apply, its power need is unknown:
// it locks, fail closed); a stop key with no row is a stop (STOP_ROW: never locked). The row is never absent past this point.
// Pure apart from the store: facts() is read on each ask (fresh).
//
// facts() -> {up, paused, off, state, lead, readiness, row(type, action)}
//   up: the link; paused: the simulation (Pause, or asked); state: the power ('on' | 'off' | 'stopped' | …; the hello's gate block, the frame's
//   host.power); off: state is not 'on' (kept for the callers that asked it); lead: who else drives (lease.js view().lead, null when this
//   page may); readiness: hello.readiness (modereg, the modes that may run); row(type, action): the verb row on this machine, or null.
//
// Decisions (the review of the gate store, 2026-12-02; each is a row field or a rule below, not a table of exceptions):
// - a stop (power.stop, stopScript, calrun.job.stop: the host row's `stop` field) is never locked: not by the link, a state, a lease
//   or a pause (every stop row is pausedOk: tests/control_gate_table.test.mjs pins it). DV8 (E-stop never disabled), corrected wording:
//   refused locally when the page knows the link is down (cmd.run: "not connected to the host: not sent", nothing queued); otherwise sent, and flagged "sent — no answer from the host" when nothing answers within the ask wait (policy.inflight.ask, 2 s).
//   The page cannot see a dead socket: a send that answers true with no frame is that case, and is flagged by the stop's cue, not refused.
// - an unknown `power` need locks (fail closed): "Power state need unknown: <need>".
// - not verb rows, so not gated here: the Collision check (inspect.js: an /api geometry query, app.collision.report), the playground's
//   loads (the world's own controls); a card's own switches (a toggle, its state is the host's frame) bind only where they send a verb.
// - calrun.vision.follow is locked by the pause and the lease (the emulator's admit refuses it while paused), not by the power: the host
//   stops an on machine itself (visionzero), so its row says power any.
import { gate as modeReadiness } from '../modebar.js';

// the reasons, one table: the words a locked control shows (its title, its line); the host's own words are not translated here
export const WHY = { down: 'Not connected to the host', paused: 'Paused: Resume first', off: 'Power is off' };
export const LEASED = (who) => `Another page drives (${who}): Take control`;

// a stop is the host row's `stop` field (power.stop, calrun.job.stop, stopScript). It is never locked: the operator must always be able to
// stop the machine, so a press with no link is refused where it is shown, and a silent one is flagged by its cue (inflight)
export const isStop = (row) => !!row && row.stop === true; // the host's own field (hello.verbs `stop`: a stop, never locked by the page)

// the machine's state a row needs (its `power` field, per rig: hello.verbs): the handler's own check, as the probes pin it
// (tests/test_gate_rows.py): on (the crank rig's stream: a stopped tick drops the pose), off (calrun.current, restore: the drives off),
// off-or-stopped (zero.apply), on-or-stopped (the crank rig's script and run: a stopped machine is taken and enabled), any
function stateReason(f, row) {
  const need = row?.power ?? 'any', state = f.state ?? (f.off ? 'off' : 'on');
  if (need === 'on') return state === 'on' ? null : (state === 'off' ? WHY.off : `Power is ${state}`);
  if (need === 'off') return state === 'off' ? null : `Power is ${state}: Release first`;
  if (need === 'off-or-stopped') return state === 'off' || state === 'stopped' ? null : `Power is ${state}: Stop first`;
  if (need === 'on-or-stopped') return state === 'on' || state === 'stopped' ? null : (state === 'off' ? WHY.off : `Power is ${state}`);
  if (need === 'any') return null;
  return need === 'unknown' ? 'No verb row for this control on this machine' : `Power state need unknown: ${need}`; // fail closed: a field this page does not know locks (never open by default)
}

// the strictest row: a control whose verb row is absent on this machine waits for what the host's most cautious row waits for. Its
// power need is not one the page knows, so it locks ("Power state need unknown")
export const STRICT_ROW = Object.freeze({ lease: 'mine', pausedOk: false, stop: false, power: 'unknown' });
// a stop with no row on this machine (the host publishes its row in hello.verbs; a stop is never locked whether or not it is there)
export const STOP_ROW = Object.freeze({ lease: 'free', pausedOk: true, stop: true, power: 'any' });
const STOP_NAME = /(^|\.)stop$|^stopScript$/; // power.stop, calrun.job.stop, stopScript (the names the host's stop rows carry)

// the reason a row waits for, given the facts: the first of the host's refusals that holds, else null
export function reasonOf(f, row0) {
  const row = row0 ?? STRICT_ROW; // an absent row is the strictest one, never open by default
  if (isStop(row)) return null; // a stop is never locked (DV8): a press with no link is refused where it is shown; a silent one is flagged
  if (!f.up) return WHY.down; // the link: nothing reaches the host
  if (row.lease !== 'free' && f.lead) return LEASED(f.lead); // another page leads (admit_common, before the pause)
  if (!row.pausedOk && f.paused) return WHY.paused; // the simulation is paused: only what a paused one takes (emuadmit)
  return stateReason(f, row); // the machine's state, by the row's own field
}

/** @typedef {{ why: (key: any) => string | null, facts: () => any, on: (fn: () => void) => () => void, changed: () => void, subscribers: () => number }} Gate */
// a key that names a stop (no row on this machine): 'power.stop', 'stopScript', or {type, action} of one
const stopKey = (key) => (key && typeof key === 'object' ? key.action === 'stop' || key.type === 'stopScript' : STOP_NAME.test(String(key)));
// the gate: why(key) with key a verb row, {type, action}, 'type' / 'type.action', or 'mode:NAME' (a mode's readiness, after the rest)
export function createGate(facts) {
  const subs = new Set();
  const rowFor = (key) => {
    if (key && typeof key === 'object') return facts().row(key.type, key.action ?? null) ?? key; // a row given: the one on this machine
    const dot = String(key).indexOf('.'); // the type has no dot; an action may (zero.apply)
    return dot < 0 ? facts().row(String(key), null) ?? null : facts().row(String(key).slice(0, dot), String(key).slice(dot + 1)) ?? null;
  };
  return {
    why(key) {
      const f = facts();
      if (typeof key === 'string' && key.startsWith('mode:')) {
        const name = key.slice(5);
        // the mode row is the strictest of its values; its power is the mode's own readiness (below), so an absent row keeps the lease and the pause and leaves power to readiness; Idle has no state check on the host (realcmd.mode)
        const row = rowFor('mode') ?? { ...STRICT_ROW, power: 'any' };
        return reasonOf(f, name === 'idle' ? { ...row, power: 'any' } : row) ?? modeReadiness(f.readiness, name).why;
      }
      const row = rowFor(key) ?? (stopKey(key) ? STOP_ROW : null);
      return reasonOf(f, row);
    },
    facts,
    // on(fn): called by changed(), which the page calls when a fact moves (lock); the returned function removes fn
    on(fn) { subs.add(fn); return () => subs.delete(fn); },
    changed() { for (const fn of subs) fn(); },
    subscribers: () => subs.size,
  };
}

// The facts the page's gate reads (main.js createGate), as the page's shared state holds them (state/pageState.js). session: each hello
// (its verb rows may differ); a change of any field re-applies the locks (main.js subscribes with it).
export const gateFacts = (s) => ({ link: s.link, paused: s.paused, power: s.power, lease: s.lease, ready: s.ready, mode: s.mode, session: s.session });

// a gate with nothing holding: a card built without the page (a test, a card on its own) is open, its controls go
export const openGate = () => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: () => ({ lease: 'free', pausedOk: true, power: 'any' }) }));
