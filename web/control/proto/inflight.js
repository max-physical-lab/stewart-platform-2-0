// makeInflight is one store (the records, the arrival stamp, the ask sequence, the last run), read together
// by begin, frame, reply and the lapse; its confirmation table is confirm.js.
// The one in-flight state of the page's commands (Phase 3a). cmd.run marks a command `asking` when it sends it; the host's frame or reply
// shows it, the host refuses it, or its wait lapses (policy.inflight): `asking → shown | refused | timeout`. A command is keyed by its verb
// row: `type`, or `type.action` (a sim's `sim.pause`). CONFIRM (confirm.js) says, per command, what confirms it: `by: 'frame'` (shown(frame, values)
// on a frame), `by: 'reply'` (the host's reply, passed to reply(key)), or `by: 'none'` (no frame or reply shows it: a refusal or the
// lapse ends it, and a success is not seen on the wire). `timeout` names the policy wait; `rearm` lets a command that repeats its values
// (a lease renewal, a drag's target, a range ask, an E-stop) be sent again while it asks. Subscribers (on) hear each change; the page
// repaints on them.
// A frame confirms only what was received after the command was sent: web/control/playout.js holds frames for the host's pace, so a frame received
// before the press can be handed on after it. web/control/link.js stamps each received frame (arrive), and begin records the last stamp it had
// (seen): a frame with a stamp at or below it is older than the command and confirms nothing. A frame without a stamp is new (a test's).
// A Script Stop is confirmed by the frame that shows it stopped, including after its wait lapsed. A power Stop is confirmed only by its own
// board reply, even if a frame already shows stopped. A Stop whose certification is winding down (the frame shows `certifying`) waits for the wind-down,
// up to policy.inflight.planning from its press. STOP_UNANSWERED (confirm.js) is the cue a Stop shows when nothing answers within its ask wait.
// The commands cmd.run sends are all here. Two sends are not: Disturb's hand sends its sim disturb and stream messages through its own
// builder (web/control/disturb/gmodel.js sendBuilt), a continuous hand with no per-message answer; its refusals still reach the card (refusals.js).
// A busy control (ui.js busyAnnounce while its command asks) swallows its clicks until the ask resolves, so a second press with other
// values (a second Run with another script) is not sent while the first asks: intended, one ask at a time; the wait is bounded by the
// policy timeout (a Run: planning, 120 s; a power press: ask, 2 s). The start and the end are announced once each (ui.js), not per update.
// A reboot is asked per leg (askKey: 'power.reboot.<leg>'): two legs ask and are confirmed on their own, and the host's refusal names its leg
// (verbs.refusal), so it ends exactly that leg's ask. A same-name Run is confirmed only by the run that
// began after the press (its pre is the run live at the press). A busy control's text wins over its owner's edit of it (hwc busy.js).
import { policy } from '../policy.js';
import { CONFIRM, askKey, confirmOf, keyOf } from './confirm.js';
import { STOPPED, stateValue } from '../gate/powerstate.js';

/** The words of the command that just ended, for its busy control's end (busyAnnounce): 'done' (the host showed it), 'refused', or
 *  'timed out'. Of several keys, the one asked last (its entry's t0 is the latest) that is no longer asking; done when none is. An entry
 *  still asking is not an end: it is skipped (a control still asking says its start, not this). */
/** The end words busy.js types as done | refused | timed out; a dropped non-Stop ask says its reason ("not sent: <why>"), which busy.js shows as
 *  given: the return is `any` for that reason (hwc's busy type is the union of the three). @param {...string} keys @returns {any} */
export function endWord(...keys) {
  let last = null;
  for (const k of keys) {
    const g = inflight.get(k);
    // a dropped Stop ends nothing to say (its cue does); a dropped other ask says why it was not sent (the link down)
    if (g && g.state !== 'asking' && !(g.state === 'dropped' && confirmOf(k).stop) && (last === null || g.t0 >= last.t0))
      last = g;
  }
  if (last === null)
    return 'done';
  if (last.state === 'dropped')
    return `not sent: ${last.why ?? 'dropped'}`;
  return last.state === 'refused' ? 'refused' : last.state === 'timeout' ? 'timed out' : 'done';
}

const realClock = {
  now: () => performance.now(),
  after: (ms, fn) => {
    const id = policy.after(fn, ms);
    return () => policy.clear(id);
  }, // unref: a lapse never holds a test process open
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
  const changed = (key) => {
    for (const fn of [...subs])
    fn(key, get(key));
  };
  // the command's end: only while it asks (a late timer or reply finds nothing to end)
  const end = (key, state, why = null) => {
    const e = map.get(key);
    if (!e || e.state !== 'asking')
      return false;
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
    e.stop = clk.after(Math.max(0, policy.inflight.planning - (clk.now() - e.t0)), () => {
      if (map.get(key) === e)
      end(key, 'timeout');
    });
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
      if (cur?.state === 'asking' && !confirmOf(key).rearm && same(cur.values, values))
        return false;
      // a Stop or E-stop: its previous press still unanswered and younger than stopRepeat is the same press (a burst); nothing else gates it
      if (cur?.state === 'asking' && confirmOf(key).stop && clk.now() - cur.t0 < policy.inflight.stopRepeat)
        return false;
      cur?.stop?.();
      const e = { state: 'asking', values, ask, t0: clk.now(), stop: null, seen: arrived, ran: false, pre: lastScript };
      const ms = policy.inflight[confirmOf(key).timeout];
      e.stop = clk.after(ms, () => {
        if (map.get(key) === e)
        end(key, 'timeout');
      });
      map.set(key, e);
      changed(key);
      return true;
    },
    /** A word of work under way for an asking command (a compile's progress): its wait counts again from now, so the wait is the host's
     * silence, not the work's length (a 120 s routine's walk takes 150–220 s: #416). A command not asking is left as it is. */
    stir(key) {
      const e = map.get(key);
      if (!e || e.state !== 'asking')
        return;
      e.stop?.();
      e.stop = clk.after(policy.inflight[confirmOf(key).timeout], () => {
        if (map.get(key) === e)
        end(key, 'timeout');
      });
    },
    /** A frame is received (web/control/link.js, before playout holds it): stamped with the receipt order, so a frame older than a press confirms nothing. */
    arrive(f) {
      if (f && typeof f === 'object')
      stamps.set(f, ++arrived);
      return f;
    },
    /** The stamp arrive gave the frame, or null (a frame that did not arrive through the link: a test's). */
    stampOf(f) {
      return stamps.get(f) ?? null;
    },
    /** The frame's confirmations: every asking command the frame shows is shown (a frame received before the command was sent is not). */
    frame(f) {
      const sc = f?.host?.script;
      const rx = stamps.get(f);
      for (const [key, e] of [...map]) {
        const c = confirmOf(key);
        if (c.by !== 'frame' || (rx != null && rx <= e.seen))
          continue; // a frame received before the command was sent confirms nothing
        confirmFrame(f, key, e, c);
        answerStop(f, key, e, c);
      }
      lastScript = sc ? { name: sc.name, elapsed: sc.elapsed, T: sc.T } : null; // after the asks: a press's pre is the run before its frame
    },
    /** The host's reply to a `by: 'reply'` command; power Stop must name the ask. */
    reply(key, ask = null) {
      if (confirmOf(key).by !== 'reply')
        return false;
      const e = map.get(key);
      if (key === 'power.stop' && (!Number.isInteger(ask) || ask < 1 || e?.ask !== ask))
        return false;
      if (key === 'power.stop' && e.state === 'timeout') {
        e.state = 'shown';
        changed(key);
        return true;
      }
      return end(key, 'shown');
    },
    /** The host refused the command: refused. Its refusal names the ask (the routing keys: the action, a reboot's leg; and `ask`, the
     *  sequence cmd.run stamped, echoed by host/contract/verbs.py refusal), so it ends exactly that ask. A refusal with no ask, or with
     *  the seq of an older ask of the same key, ends nothing (the wait lapses). */
    refuse(type, action = null, values = {}, ask = null, why = null) {
      const key = askKey(type, action, values);
      const e = map.get(key);
      if (!Number.isInteger(ask) || ask < 1 || e?.ask !== ask)
        return false; // an older ask's refusal (or one with no ask) ends nothing
      if (key === 'power.stop' && e.state === 'timeout') {
        e.state = 'refused';
        e.why = why;
        changed(key);
        return true;
      }
      return end(key, 'refused', why);
    },
    /** Ends the wait with an outcome (tests, and the page's own ends): shown | refused | timeout. */
    resolve(key, outcome) {
      return end(key, outcome);
    },
    /** The page stops waiting for the command with no outcome (a mode change, a new session, a send that threw). */
    /** The page did not send the command (the link down, or the send threw): nothing asks. A Stop keeps its entry as `dropped` with the
     *  reason (its cue says "E-stop not sent: <why>"); any other ask is removed. A Stop that already ended keeps its outcome. */
    drop(key, why = null) {
      const e = map.get(key);
      if (!e)
        return;
      e.stop?.();
      e.stop = null;
      if (confirmOf(key).stop) {
        if (e.state !== 'asking')
          return;
        e.state = 'dropped';
        e.why = why;
        changed(key);
        return;
      }
      map.delete(key);
      changed(key);
    },
    /** The link is down: nothing more answers. A Stop asking ends as a timeout (its cue stays until confirmed); any other ask
     *  ends now as dropped with the reason (its busy control says "not sent: <why>", no wait for the lapse). */
    down(why = 'link down') {
      for (const key of [...map.keys()]) {
        if (!api.asking(key))
          continue;
        if (confirmOf(key).stop) {
          end(key, 'timeout');
          continue;
        }
        const e = map.get(key);
        e.stop?.();
        e.stop = null;
        e.state = 'dropped';
        e.why = why;
        changed(key);
      }
    },
    /** A new session (hello): the answers to the old one's waits never come, so the asking ones end. Shown ones stay (a loop reads them).
     *  A Stop still asking ends as a timeout, not dropped: its unanswered cue persists until its own confirmation arrives.
     *  Every other ask is dropped (no outcome, nothing to say). */
    clear() {
      for (const key of [...map.keys()]) {
        if (!api.asking(key))
          continue;
        if (confirmOf(key).stop)
          end(key, 'timeout'); else
          api.drop(key);
      }
    },
    /** The command's entry ({key, state, values, t0}), or null. */
    get,
    /** Whether the command asks now. */
    asking(key) {
      return map.get(key)?.state === 'asking';
    },
    /** The values a command asks with while it asks (what the page shows until the host shows it), else null. */
    askedValues(key) {
      const e = map.get(key);
      return e?.state === 'asking' ? e.values : null;
    },
    /** Milliseconds since the command was sent while it asks, else null. */
    elapsed(key) {
      const e = map.get(key);
      return e?.state === 'asking' ? clk.now() - e.t0 : null;
    },
    /** fn(key, entry) on each change of any command; returns the unsubscribe. */
    on(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
    /** Tests: the clock the store times its waits on. Returns the restore. */
    useClock(c) {
      const prev = clk;
      clk = c;
      return () => {
      clk = prev;
    };
    },
  };
  // a frame's confirmation of one asking command (or a late one): a frame that shows it ends its wait as shown
  function confirmFrame(f, key, e, c) {
    if (e.state === 'asking') {
      // a Stop that the frame shows winding down a certification: its wait runs to the planning wait from its press (windTo)
      if (c.stop && f?.host?.certifying != null)
        windTo(key, e);
      if (c.shown(f, e.values, e, clk.now()))
        end(key, 'shown');
    } else if (e.state !== 'shown' && c.stop && c.shown(f, e.values, e, clk.now())) {
      e.state = 'shown'; // a stop the host shows after its wait lapsed or was refused: the page says so (its cue clears), it was not lost
      changed(key);
    }
  }
  // a post-press frame that shows the machine not stopped yet (a transitional state): the Stop is answered, not confirmed. Its cue says so
  function answerStop(f, key, e, c) {
    const ps = f?.host?.power?.state;
    if (c.stop && e.state !== 'shown' && ps != null && !STOPPED.includes(stateValue(ps)) && e.answered !== ps) {
      e.answered = ps;
      if (e.state !== 'asking')
        changed(key);
    }
  }

  return api;
}

/** The page's store: every command cmd.run sends goes through it. */
export const inflight = makeInflight();
