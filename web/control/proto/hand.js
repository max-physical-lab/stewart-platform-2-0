// A hand on a control that the machine follows as it moves (a slider dragged): the newest value goes at once, the next as soon as the one before it is
// answered, and those in between are never sent. So the line sets the pace by itself, nothing queues up behind the hand, and the last value always arrives.
import { inflight } from './inflight.js';

/** @template T @param {string} key the command's key (`light.set`) @param {(v: T) => boolean} tell sends one value: false, it was not sent
 *  @returns {(v: T) => void} the hand's next value */
export function followHand(key, tell) {
  let next = /** @type {{ v: T } | null} */ (null), asking = false;
  const go = () => {
    if (asking || !next)
      return;
    const { v } = next;
    next = null;
    asking = true;
    asking = tell(v);
  };
  inflight.on((k, e) => {
    if (k !== key || e?.state === 'asking')
      return;
    asking = false;
    if (e?.state !== 'shown')
      next = null; // refused, or nothing answered: what the hand asked meanwhile would meet the same
    go();
  });
  return (v) => {
    next = { v };
    go();
  };
}
