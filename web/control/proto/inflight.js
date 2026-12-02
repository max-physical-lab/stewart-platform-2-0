// The one in-flight state of the page's commands (Phase 3a). cmd.run marks a command `asking` when it sends it; the host's frame or reply
// shows it, the host refuses it, or its wait lapses (policy.inflight): `asking → shown | refused | timeout`. A command is keyed by its verb
// row: `type`, or `type.action` (a sim's `sim.pause`). CONFIRM says, per command, what confirms it: `by: 'frame'` (shown(frame, values)
// on a frame), `by: 'reply'` (the host's reply, passed to reply(key)), or `by: 'none'` (no frame or reply shows it: a refusal or the
// lapse ends it, and a success is not seen on the wire). `timeout` names the policy wait; `rearm` lets a command that repeats its values
// (a lease renewal, a drag's target, a range ask, an E-stop) be sent again while it asks. Subscribers (on) hear each change; the page
// repaints on them.
// A frame confirms only what was received after the command was sent: playout.js holds frames for the host's pace, so a frame received
// before the press can be handed on after it. link.js stamps each received frame (arrive), and begin records the last stamp it had
// (seen): a frame with a stamp at or below it is older than the command and confirms nothing. A frame without a stamp is new (a test's).
// The commands cmd.run sends are all here. Two sends are not: Disturb's hand sends its sim stream and undisturb messages through its own
// builder (disturb/gmodel.js sendBuilt), a continuous hand with no per-message answer; its refusals still reach the card (refusals.js).
// A busy control (ui.js busyAnnounce while its command asks) swallows its clicks until the ask resolves, so a second press with other
// values (a second Run with another script) is not sent while the first asks: intended, one ask at a time; the wait is bounded by the
// policy timeout (a Run: planning, 120 s; a power press: ask, 2 s). The start and the end are announced once each (ui.js), not per update.
import { policy } from '../policy.js';

// frame(f): the frame's fields (host/session/hostframe.py): f.host.mode, f.host.certifying, f.host.script, f.paused, f.k.
export const CONFIRM = Object.freeze({
  // a mode is shown when the host's mode is it; a certification of its way in (f.host.certifying) is pending, not the answer: the wait
  // is the planning one (5–27 s, 449-run-latency), a refusal ends it
  mode: { by: 'frame', timeout: 'planning', shown: (f, v) => f.host.mode === v.mode },
  'sim.pause': { by: 'frame', timeout: 'ask', shown: (f, v) => !!f.paused === v.on },
  'sim.timescale': { by: 'frame', timeout: 'ask', shown: (f, v) => Math.abs(f.k - v.k) < 1e-9 },
  // a run shows as its script (name, elapsed under T); a run that ran and is gone from the next frame finished between two frames: shown
  script: { by: 'frame', timeout: 'planning', shown: (f, v, e) => {
    if (f.host.script?.name === v.name) { e.ran = true; return f.host.script.elapsed < f.host.script.T; }
    return e.ran === true && !f.host.script;
  } },
  stopScript: { by: 'frame', timeout: 'ask', shown: (f) => !f.host.script, rearm: true, stop: true }, // Stop is never dropped (a repeat is sent, see stopRepeat)
  'power.enable': { by: 'frame', timeout: 'ask', shown: (f) => ['enabling', 'on'].includes(f.host?.power?.state) }, // the drives enabling (or on)
  'power.release': { by: 'frame', timeout: 'ask', shown: (f) => f.host?.power?.state === 'off' }, // the drives released
  'power.stop': { by: 'none', timeout: 'ask', rearm: true, stop: true },
  'calrun.job.stop': { by: 'none', timeout: 'ask', stop: true }, // a stop: never dropped while it asks (its burst guard, stopRepeat) // E-stop: never dropped; a repeat is sent (the host brakes again)
  // the leg booted: frame.power_can.reboot is the legs a reboot takes (host/safety/powerrules.py reboot_legs: the angle unknown, the drive off);
  // a leg that left it has its angle back. The row is an object {legs} while a reboot is allowed; else the refusal's code, a string: when no
  // leg is left to take (the last one booted) the host writes 'nothing_to_reboot', which means the asked leg has booted too; any other
  // code (state_not_allowed) confirms nothing. Pinned by tests/power_can_reboot.json (the host's own encoding)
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
  // the reads the page repeats on a timer (calibrate/panel.js POLL_MS, shorter than the lapse): a repeat is the next read, not a double send
  'cal.status': { by: 'none', timeout: 'ask', rearm: true },
  'cal.job': { by: 'none', timeout: 'ask', rearm: true },
  'cal.history': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision': { by: 'none', timeout: 'ask', rearm: true },
  // a measurement or a diff asked again is the next one: each press is a request (the host's refusal or reply ends it)
  'cal.diff': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision.measure': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision.tau': { by: 'none', timeout: 'ask', rearm: true },
  'sim.preview': { by: 'none', timeout: 'ask', rearm: true }, // the pitcher's aim, previewed each time it settles (catch/pitcher.js)
});
const NONE = Object.freeze({ by: 'none', timeout: 'ask' });
/** What confirms the command: its CONFIRM entry, or NONE for one the table does not name. */
export function confirmOf(key) { return CONFIRM[key] ?? NONE; }
/** The key of a command: its type, and its action when it has one. */
export function keyOf(type, action = null) { return action == null ? type : `${type}.${action}`; }
/** The words of the command that just ended, for its busy control's end (busyAnnounce): 'done' (the host showed it), 'refused', or
 *  'timed out'. Of several keys, the one asked last (its entry's t0 is the latest) that is no longer asking; done when none is. */
export function endWord(...keys) {
  let last = null;
  for (const k of keys) {
    const g = inflight.get(k);
    if (g && g.state !== 'asking' && (last === null || g.t0 >= last.t0)) last = g;
  }
  if (last === null) return 'done';
  return last.state === 'refused' ? 'refused' : last.state === 'timeout' ? 'timed out' : 'done';
}

const realClock = {
  now: () => performance.now(),
  after: (ms, fn) => { const id = setTimeout(fn, ms); /** @type {any} */ (id)?.unref?.(); return () => clearTimeout(id); }, // unref: a lapse never holds a test process open
};

/** A store of in-flight commands on `clock` ({now(), after(ms, fn) → cancel}). */
export function makeInflight(clock = realClock) {
  let clk = clock;
  const map = new Map(); // key -> {state, values, t0, stop, seen}
  let arrived = 0; // the stamp of the last frame received (arrive)
  const stamps = new WeakMap(); // frame -> its stamp: kept off the frame, so a recorded or copied frame carries nothing of the page's
  const subs = new Set();
  const changed = (key) => { for (const fn of [...subs]) fn(key, get(key)); };
  // the command's end: only while it asks (a late timer or reply finds nothing to end)
  const end = (key, state) => {
    const e = map.get(key);
    if (!e || e.state !== 'asking') return false;
    e.stop?.();
    e.stop = null;
    e.state = state;
    changed(key);
    return true;
  };
  const get = (key) => { const e = map.get(key); return e ? { key, state: e.state, values: e.values, t0: e.t0 } : null; };
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  const api = {
    /** Marks the command asking (cmd.run, before its send). false: it already asks with these values and does not rearm: not sent again. */
    begin(key, values = {}) {
      const cur = map.get(key);
      if (cur?.state === 'asking' && !confirmOf(key).rearm && same(cur.values, values)) return false;
      // a Stop or E-stop: its previous press still unanswered and younger than stopRepeat is the same press (a burst); nothing else gates it
      if (cur?.state === 'asking' && confirmOf(key).stop && clk.now() - cur.t0 < policy.inflight.stopRepeat) return false;
      cur?.stop?.();
      const e = { state: 'asking', values, t0: clk.now(), stop: null, seen: arrived, ran: false };
      const ms = policy.inflight[confirmOf(key).timeout];
      e.stop = clk.after(ms, () => { if (map.get(key) === e) end(key, 'timeout'); });
      map.set(key, e);
      changed(key);
      return true;
    },
    /** A frame is received (link.js, before playout holds it): stamped with the receipt order, so a frame older than a press confirms nothing. */
    arrive(f) { if (f && typeof f === 'object') stamps.set(f, ++arrived); return f; },
    /** The stamp arrive gave the frame, or null (a frame that did not arrive through the link: a test's). */
    stampOf(f) { return stamps.get(f) ?? null; },
    /** The frame's confirmations: every asking command the frame shows is shown (a frame received before the command was sent is not). */
    frame(f) {
      for (const [key, e] of [...map]) {
        const c = confirmOf(key);
        const rx = stamps.get(f);
        if (e.state !== 'asking' || c.by !== 'frame' || (rx != null && rx <= e.seen)) continue;
        if (c.shown(f, e.values, e)) end(key, 'shown');
      }
    },
    /** The host's reply to the command (a `by: 'reply'` command): shown. */
    reply(key) { if (confirmOf(key).by === 'reply') end(key, 'shown'); },
    /** The host refused the command: refused (a refusal of a command not asking is nothing to end). */
    refuse(type, action = null) { return end(keyOf(type, action), 'refused'); },
    /** Ends the wait with an outcome (tests, and the page's own ends): shown | refused | timeout. */
    resolve(key, outcome) { return end(key, outcome); },
    /** The page stops waiting for the command with no outcome (a mode change, a new session, a send that threw). */
    drop(key) {
      const e = map.get(key);
      if (!e) return;
      e.stop?.();
      map.delete(key);
      changed(key);
    },
    /** A new session (hello): the answers to the old one's waits never come, so the asking ones end. Shown ones stay (a loop reads them). */
    clear() { for (const key of [...map.keys()]) if (api.asking(key)) api.drop(key); },
    /** The command's entry ({key, state, values, t0}), or null. */
    get,
    /** Whether the command asks now. */
    asking(key) { return map.get(key)?.state === 'asking'; },
    /** The values a command asks with while it asks (what the page shows until the host shows it), else null. */
    askedValues(key) { const e = map.get(key); return e?.state === 'asking' ? e.values : null; },
    /** Milliseconds since the command was sent while it asks, else null. */
    elapsed(key) { const e = map.get(key); return e?.state === 'asking' ? clk.now() - e.t0 : null; },
    /** fn(key, entry) on each change of any command; returns the unsubscribe. */
    on(fn) { subs.add(fn); return () => subs.delete(fn); },
    /** Tests: the clock the store times its waits on. Returns the restore. */
    useClock(c) { const prev = clk; clk = c; return () => { clk = prev; }; },
  };
  return api;
}

/** The page's store: every command cmd.run sends goes through it. */
export const inflight = makeInflight();
