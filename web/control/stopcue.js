// The unanswered Stop cues: one store, keyed by the stop kind (a key is a stop kind when its CONFIRM entry says `stop`: power.stop,
// stopScript). Every outcome of a Stop that is not shown sets a sticky cue in the kind's words: its wait lapsed ("no answer from the
// host"), the host refused it (its reason), or it was never sent (its reason, the link down). Only a shown answer clears the cue (a frame
// that shows the machine stopped included, inflight.frame's late-shown branch). A re-press leaves it: the stop is still unconfirmed. No
// mode switch touches it: no card owns it. It is rendered in one place, the Power window's cue area (power.js).
import { inflight } from './proto/inflight.js';
import { confirmOf, STOP_UNANSWERED } from './proto/confirm.js';

// the words a cue names its kind by; a kind with no word yet (a Stop a page starts later) is named by its key
const KIND = Object.freeze({ 'power.stop': 'E-stop', stopScript: 'Script Stop', 'calrun.job.stop': 'Calibration Stop' });

/** The cue text of a Stop's entry e ({key, state, why}), or null while it asks or is shown. */
function stopCueText(key, e) {
  const kind = KIND[key] ?? key;
  const why = e.why ? String(e.why) : 'no reason given';
  switch (e.state) {
    case 'timeout':
      return e.answered != null ? `${kind}: answered, not stopped yet (machine: ${e.answered})` : `${kind}: ${STOP_UNANSWERED}`;
    case 'refused':
      return `${kind} refused: ${why}`;
    case 'dropped':
      return `${kind} not sent: ${why}`;
    default:
      return null;
  }
}

/** The store over an in-flight source (the page's `inflight`; tests pass their own). list(): the cue texts, in the order they were set. */
export function makeStopCues(src = inflight) {
  const cues = new Map(); // key -> text
  const subs = new Set();
  const changed = () => {
    for (const fn of [...subs])
    fn([...cues.values()]);
  };
  src.on((key, c) => {
    if (!c || !confirmOf(key).stop)
      return;
    if (c.state === 'shown') {
      if (cues.delete(key))
      changed();
      return;
    }
    const text = stopCueText(key, c);
    if (text !== null && cues.get(key) !== text) {
      cues.set(key, text);
      changed();
    }
  });
  return {
    list: () => [...cues.values()],
    /** No cue (a test starts with none: the page never calls it, a Stop's cue lasts until its answer). */
    reset() {
      cues.clear();
      changed();
    },
    on(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

/** The page's one store of stop cues. */
export const stopCues = makeStopCues();
