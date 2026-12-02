// The one in-flight state of the page's commands (Phase 3a). cmd.run marks a command `asking` when it sends it; the host's frame or reply
// shows it, the host refuses it, or its wait lapses (policy.inflight): `asking → shown | refused | timeout`. A command is keyed by its verb
// row: `type`, or `type.action` (a sim's `sim.pause`). CONFIRM says, per command, what confirms it: `by: 'frame'` (shown(frame, values)
// on a frame), `by: 'reply'` (the host's reply, passed to reply(key)), or `by: 'none'` (no frame or reply shows it: a refusal or the
// lapse ends it, and a success is not seen on the wire). `timeout` names the policy wait; `rearm` lets a command that repeats its values
// (a lease renewal, a drag's target, a range ask) be sent again while it asks. Subscribers (on) hear each change; the page repaints on them.
import { policy } from '../policy.js';

// frame(f): the frame's fields (host/session/hostframe.py): f.host.mode, f.host.certifying, f.host.script, f.paused, f.k.
export const CONFIRM = Object.freeze({
  mode: { by: 'frame', timeout: 'ask', shown: (f, v) => (f.host.certifying?.mode ?? f.host.mode) === v.mode },
  'sim.pause': { by: 'frame', timeout: 'ask', shown: (f, v) => !!f.paused === v.on },
  'sim.timescale': { by: 'frame', timeout: 'ask', shown: (f, v) => Math.abs(f.k - v.k) < 1e-9 },
  script: { by: 'frame', timeout: 'planning', shown: (f, v) => f.host.script?.name === v.name && f.host.script.elapsed < f.host.script.T },
  stopScript: { by: 'frame', timeout: 'ask', shown: (f) => !f.host.script },
  'power.enable': { by: 'frame', timeout: 'ask', shown: (f) => ['enabling', 'on'].includes(f.host?.power?.state) }, // the drives enabling (or on)
  'power.release': { by: 'frame', timeout: 'ask', shown: (f) => f.host?.power?.state === 'off' }, // the drives released
  'claim.take': { by: 'frame', timeout: 'ask', shown: (f, v) => f.lease?.holder != null && f.lease.who === v.who }, // this page's name holds the lease
  move: { by: 'reply', timeout: 'planning' }, // the host's planned reply (move.js), or its refusal
  claim: { by: 'none', timeout: 'ask', rearm: true }, // the lease renewal: the lease frame is the lease's own view (lease.js)
  stream: { by: 'none', timeout: 'ask', rearm: true }, // a drag's target: each one supersedes (the host's walk decides)
  ranges: { by: 'none', timeout: 'ask', rearm: true }, // the walls of a pose: asked again for the same pose on a redraw
  // the reads the page repeats on a timer (calibrate/panel.js POLL_MS, shorter than the lapse): a repeat is the next read, not a double send
  'cal.status': { by: 'none', timeout: 'ask', rearm: true },
  'cal.job': { by: 'none', timeout: 'ask', rearm: true },
  'cal.history': { by: 'none', timeout: 'ask', rearm: true },
  'cal.vision': { by: 'none', timeout: 'ask', rearm: true },
  'sim.preview': { by: 'none', timeout: 'ask', rearm: true }, // the pitcher's aim, previewed each time it settles (catch/pitcher.js)
});
const NONE = Object.freeze({ by: 'none', timeout: 'ask' });
/** What confirms the command: its CONFIRM entry, or NONE for one the table does not name. */
export function confirmOf(key) { return CONFIRM[key] ?? NONE; }
/** The key of a command: its type, and its action when it has one. */
export function keyOf(type, action = null) { return action == null ? type : `${type}.${action}`; }

const realClock = {
  now: () => performance.now(),
  after: (ms, fn) => { const id = setTimeout(fn, ms); /** @type {any} */ (id)?.unref?.(); return () => clearTimeout(id); }, // unref: a lapse never holds a test process open
};

/** A store of in-flight commands on `clock` ({now(), after(ms, fn) → cancel}). */
export function makeInflight(clock = realClock) {
  let clk = clock;
  const map = new Map(); // key -> {state, values, t0, stop}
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
      cur?.stop?.();
      const e = { state: 'asking', values, t0: clk.now(), stop: null };
      const ms = policy.inflight[confirmOf(key).timeout];
      e.stop = clk.after(ms, () => { if (map.get(key) === e) end(key, 'timeout'); });
      map.set(key, e);
      changed(key);
      return true;
    },
    /** The frame's confirmations: every asking command the frame shows is shown. */
    frame(f) {
      for (const [key, e] of [...map]) {
        const c = confirmOf(key);
        if (e.state === 'asking' && c.by === 'frame' && c.shown(f, e.values)) end(key, 'shown');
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
    /** Drops every command (a new session: the host's answers to the old one never come). */
    clear() { for (const key of [...map.keys()]) api.drop(key); },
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
