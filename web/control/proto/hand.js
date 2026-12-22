// A hand on a control that the machine follows as it moves (a slider dragged), told the way Stream tells a pose: the newest value once an animation frame,
// none waiting for the answer to the one before. The answers come behind the frames the page plays out (web/control/playout.js), so a pace set by them is
// a slow one. A host that falls behind takes only the latest (the rows' `coalesced`), so nothing queues up behind the hand and the last value always arrives.

/** @template T @param {(v: T) => void} tell sends one value @returns {(v: T) => void} the hand's next value: the first at once, then one a frame */
export function followHand(tell) {
  let next = /** @type {{ v: T } | null} */ (null), frame = 0;
  const step = () => {
    frame = 0;
    if (!next)
      return;
    const { v } = next;
    next = null;
    frame = requestAnimationFrame(step);
    tell(v);
  };
  return (v) => {
    next = { v };
    if (!frame)
      step();
  };
}
