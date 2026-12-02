// The unanswered Stop cues: one store, keyed by the stop kind (its in-flight key: power.stop, stopScript, and calrun.job.stop once a page
// sends one; a key is a stop kind when its CONFIRM entry says `stop`). A Stop past its ask wait sets its cue; a shown answer clears it. A
// refusal or a re-press leaves it (the stop is still unconfirmed). No mode switch touches it: no card owns it. It is rendered in one place,
// the Power window's cue area (power.js), which is pinned and always on the desk.
import { confirmOf, inflight, STOP_UNANSWERED } from './proto/inflight.js';

// the words a cue names its kind by; a kind with no word yet (a Stop a page starts later) is named by its key
const KIND = Object.freeze({ 'power.stop': 'E-stop', stopScript: 'Script Stop' });

/** The store over an in-flight source (the page's `inflight`; tests pass their own). list(): the cue texts, in the order they were set. */
export function makeStopCues(src = inflight) {
  const cues = new Map(); // key -> text
  const subs = new Set();
  const changed = () => { for (const fn of [...subs]) fn([...cues.values()]); };
  src.on((key, c) => {
    if (!confirmOf(key).stop) return;
    if (c?.state === 'timeout' && !cues.has(key)) { cues.set(key, `${KIND[key] ?? key}: ${STOP_UNANSWERED}`); changed(); }
    else if (c?.state === 'shown' && cues.delete(key)) changed();
  });
  return {
    list: () => [...cues.values()],
    /** No cue (a test starts with none: the page never calls it, a Stop's cue lasts until its answer). */
    reset() { cues.clear(); changed(); },
    on(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
}

/** The page's one store of stop cues. */
export const stopCues = makeStopCues();
