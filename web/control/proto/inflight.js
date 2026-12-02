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
// A Stop (stop: true) is confirmed by the frame that shows it stopped (power.stop, stopScript); a Stop a frame shows after its wait lapsed is
// shown late (frame()), so its cue clears. A Stop whose certification is winding down (the frame shows `certifying`) waits for the wind-down,
// up to policy.inflight.planning from its press. STOP_UNANSWERED is the cue a Stop shows when nothing answers within its ask wait.
// The commands cmd.run sends are all here. Two sends are not: Disturb's hand sends its sim stream and undisturb messages through its own
// builder (disturb/gmodel.js sendBuilt), a continuous hand with no per-message answer; its refusals still reach the card (refusals.js).
// A busy control (ui.js busyAnnounce while its command asks) swallows its clicks until the ask resolves, so a second press with other
// values (a second Run with another script) is not sent while the first asks: intended, one ask at a time; the wait is bounded by the
// policy timeout (a Run: planning, 120 s; a power press: ask, 2 s). The start and the end are announced once each (ui.js), not per update.
// A reboot is asked per leg (askKey: 'power.reboot.<leg>'): two legs ask and are confirmed on their own, and the host's refusal names its leg
// (verbs.refusal), so it ends exactly that leg's ask. A same-name Run is confirmed only by the run that
// began after the press (its pre is the run live at the press). A busy control's text wins over its owner's edit of it (hwc busy.js).
import { policy } from '../policy.js';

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
  // the reads the page repeats on a timer (calibrate/panel.js policy.calibrate.poll, shorter than the lapse): a repeat is the next read, not a double send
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
/** The words of the command that just ended, for its busy control's end (busyAnnounce): 'done' (the host showed it), 'refused', or
 *  'timed out'. Of several keys, the one asked last (its entry's t0 is the latest) that is no longer asking; done when none is. An entry
 *  still asking is not an end: it is skipped (a control still asking says its start, not this). */
export function endWord(...keys) {
  let last = null;
  for (const k of keys) {
    const g = inflight.get(k);
    if (g && g.state !== 'asking' && g.state !== 'dropped' && (last === null || g.t0 >= last.t0)) last = g; // a dropped ask ends nothing to say
  }
  if (last === null) return 'done';
  return last.state === 'refused' ? 'refused' : last.state === 'timeout' ? 'timed out' : 'done';
}

const realClock = {
  now: () => performance.now(),
  after: (ms, fn) => { const id = policy.after(fn, ms); return () => policy.clear(id); }, // unref: a lapse never holds a test process open
};

/** A store of in-flight commands on `clock` ({now(), after(ms, fn) → cancel}). */
export function makeInflight(clock = realClock) {
  let clk = clock;
  const map = new Map(); // key -> {state, values, ask, t0, stop, seen, pre}
  let arrived = 0; // the stamp of the last frame received (arrive)
  let ownAsk = 0; // the sequence of an ask the store makes itself (a begin with no ask: a test, or a caller that sends nothing)
  let lastScript = null; // the last frame's run ({name, elapsed, T}) or null: a press records it as its pre (a run already live)
  const stamps = new WeakMap(); // frame -> its stamp: kept off the frame, so a recorded or copied frame carries nothing of the page's
  const subs = new Set();
  const changed = (key) => { for (const fn of [...subs]) fn(key, get(key)); };
  // the command's end: only while it asks (a late timer or reply finds nothing to end)
  const end = (key, state, why = null) => {
    const e = map.get(key);
    if (!e || e.state !== 'asking') return false;
    e.stop?.();
    e.stop = null;
    e.state = state;
    e.why = why; // the reason a refusal or a drop gives (its cue's words), else null
    changed(key);
    return true;
  };
  // a Stop whose certification is winding down (the frame shows it): its wait runs to the planning wait from its press, not the ask wait
  const windTo = (key, e) => {
    e.stop?.();
    e.stop = clk.after(Math.max(0, policy.inflight.planning - (clk.now() - e.t0)), () => { if (map.get(key) === e) end(key, 'timeout'); });
  };
  const get = (key) => {
    const e = map.get(key);
    return e ? { key, state: e.state, values: e.values, t0: e.t0, ask: e.ask, ...(e.why != null ? { why: e.why } : {}), ...(e.answered != null ? { answered: e.answered } : {}) } : null;
  };
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  const api = {
    /** Marks the command asking (cmd.run, before its send). false: it already asks with these values and does not rearm: not sent again. */
    begin(key, values = {}, ask = ++ownAsk) { // a caller that sends the command passes its ask's sequence (cmd.run); else the store's own
      const cur = map.get(key);
      if (cur?.state === 'asking' && !confirmOf(key).rearm && same(cur.values, values)) return false;
      // a Stop or E-stop: its previous press still unanswered and younger than stopRepeat is the same press (a burst); nothing else gates it
      if (cur?.state === 'asking' && confirmOf(key).stop && clk.now() - cur.t0 < policy.inflight.stopRepeat) return false;
      cur?.stop?.();
      const e = { state: 'asking', values, ask, t0: clk.now(), stop: null, seen: arrived, ran: false, pre: lastScript };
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
      const sc = f?.host?.script;
      const rx = stamps.get(f);
      for (const [key, e] of [...map]) {
        const c = confirmOf(key);
        if (c.by !== 'frame' || (rx != null && rx <= e.seen)) continue; // a frame received before the command was sent confirms nothing
        if (e.state === 'asking') {
          // a Stop that the frame shows winding down a certification: its wait runs to the planning wait from its press (windTo)
          if (c.stop && f?.host?.certifying != null) windTo(key, e);
          if (c.shown(f, e.values, e, clk.now())) end(key, 'shown');
        } else if (e.state !== 'shown' && c.stop && c.shown(f, e.values, e, clk.now())) {
          e.state = 'shown'; // a stop the host shows after its wait lapsed or was refused: the page says so (its cue clears), it was not lost
          changed(key);
        }
        // a post-press frame that shows the machine not stopped yet (a transitional state): the Stop is answered, not confirmed. Its cue says so
        const ps = f?.host?.power?.state;
        if (c.stop && e.state !== 'shown' && ps != null && !STOPPED_STATES.includes(ps) && e.answered !== ps) {
          e.answered = ps;
          if (e.state !== 'asking') changed(key);
        }
      }
      lastScript = sc ? { name: sc.name, elapsed: sc.elapsed, T: sc.T } : null; // after the asks: a press's pre is the run before its frame
    },
    /** The host's reply to the command (a `by: 'reply'` command): shown. */
    reply(key) { if (confirmOf(key).by === 'reply') end(key, 'shown'); },
    /** The host refused the command: refused. Its refusal names the ask (the routing keys: the action, a reboot's leg; and `ask`, the
     *  sequence cmd.run stamped, echoed by host/contract/verbs.py refusal), so it ends exactly that ask. A refusal with no ask, or with
     *  the seq of an older ask of the same key, ends nothing (the wait lapses). */
    refuse(type, action = null, values = {}, ask = null, why = null) {
      const key = askKey(type, action, values);
      const e = map.get(key);
      if (!Number.isInteger(ask) || ask < 1 || e?.ask !== ask) return false; // an older ask's refusal (or one with no ask) ends nothing
      return end(key, 'refused', why);
    },
    /** Ends the wait with an outcome (tests, and the page's own ends): shown | refused | timeout. */
    resolve(key, outcome) { return end(key, outcome); },
    /** The page stops waiting for the command with no outcome (a mode change, a new session, a send that threw). */
    /** The page did not send the command (the link down, or the send threw): nothing asks. A Stop keeps its entry as `dropped` with the
     *  reason (its cue says "E-stop not sent: <why>"); any other ask is removed. A Stop that already ended keeps its outcome. */
    drop(key, why = null) {
      const e = map.get(key);
      if (!e) return;
      e.stop?.();
      e.stop = null;
      if (confirmOf(key).stop) {
        if (e.state !== 'asking') return;
        e.state = 'dropped';
        e.why = why;
        changed(key);
        return;
      }
      map.delete(key);
      changed(key);
    },
    /** A new session (hello): the answers to the old one's waits never come, so the asking ones end. Shown ones stay (a loop reads them).
     *  A Stop still asking ends as a timeout, not dropped: its unanswered cue must persist (the operator is told it is unconfirmed) until a
     *  frame shows the machine stopped (frame(): the late-shown branch). Every other ask is dropped (no outcome, nothing to say). */
    clear() {
      for (const key of [...map.keys()]) {
        if (!api.asking(key)) continue;
        if (confirmOf(key).stop) end(key, 'timeout'); else api.drop(key);
      }
    },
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
