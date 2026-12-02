// The page's one gate: why a control waits, or null (go). A control is asked by its verb row (hello.verbs, the host's policy:
// lease, drives, pausedOk, stopNow) or by a named kind ('mode:balance': the mode's readiness). The page keeps no copy of the host's
// policy: each reason follows from the row's fields, in the host's own order (down, paused, lease, off). Every window reads it through
// gate.why(key); the words are the reasons table below, one place. Pure apart from the store: facts() is read on each ask (fresh).
//
// facts() -> {up, paused, off, lead, readiness, row(type, action)}
//   up: the link; paused: the simulation (Pause, or asked); off: the power is not on (the page's frame, hello.gate);
//   lead: who else drives (lease.js view().lead, null when this page may); readiness: hello.readiness (modereg, the modes that may run);
//   row(type, action): the verb row on this machine, or null.
import { gate as modeReadiness } from '../modebar.js';

// the reasons, one table: the words a locked control shows (its title, its line), the host's own words are not translated here
export const WHY = { down: 'Not connected to the host', paused: 'Paused: Resume first', off: 'Power is off' };
export const LEASED = (who) => `Another page drives (${who}): Take control`;

// a stop: a verb every page may send that drives (power.stop, calrun.job.stop) or a Stop that runs at once (stopScript). The host
// refuses a stop by nothing but the link: it is never locked by a state (the operator must always be able to stop the machine)
export const isStop = (row) => !!row && (!!row.stopNow || (!!row.drives && row.lease === 'free'));
// the power's own verbs: their state machine is the host's (frame.power_can), not the page's "off"
const POWER_OWN = new Set(['power', 'calrun']); // calibration runs with the drives off too (calrun.current is off-only)

// the reason a row waits for, given the facts: the first of the host's refusals that holds, else null
export function reasonOf(f, row) {
  if (!f.up) return WHY.down;
  if (isStop(row)) return null;
  if (row && !row.pausedOk && f.paused) return WHY.paused;
  if (row && row.lease !== 'free' && f.lead) return LEASED(f.lead);
  if (row && row.drives && !POWER_OWN.has(row.type) && f.off) return WHY.off;
  return null;
}

/** @typedef {{ why: (key: any) => string | null, facts: () => any, on: (fn: () => void) => () => void, changed: () => void }} Gate */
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
        return reasonOf(f, rowFor('mode')) ?? modeReadiness(f.readiness, name).why;
      }
      return reasonOf(f, rowFor(key));
    },
    facts,
    // on(fn): called by changed(), which the page calls when a fact moves (lock)
    on(fn) { subs.add(fn); return () => subs.delete(fn); },
    changed() { for (const fn of subs) fn(); },
  };
}

// a gate with nothing holding: a card built without the page (a test, a card on its own) is open, its controls go
export const openGate = () => createGate(() => ({ up: true, paused: false, off: false, lead: null, readiness: null, row: () => null }));
