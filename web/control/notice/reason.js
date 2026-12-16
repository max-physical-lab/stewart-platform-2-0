// Form 5, the reason line: the one persistent line per window that says why a control waits (the gate's reason), and its cards' lanes
// (web/control/notice/index.js lists the five forms). A card's refusals and results are other lines (Form 1).
import { note } from '../ui.js';
import { isAbsent } from '../gate/gate.js';

/**
 * Form 5, bound: the line says the first reason among `keys` that the gate holds (gate.why(key); null: none), and repaints at each gate
 * change. A card binds its one reason line to its own gate keys; its refusals and results are other lines (inlineNote).
 * @param {{ set: (why: string | null) => void }} line @param {{ why: (key: any) => string | null, on: (fn: () => void) => () => void }} gate
 * @param {any[]} keys
 */
export function bindReason(line, gate, keys) {
  const paint = () => {
    let w = null;
    for (const k of keys) {
    const x = gate.why(k);
    if (x && !isAbsent(x)) {
    w = x;
    break;
  }
  }
    line.set(w);
  }; // a key not on this rig is no line
  paint();
  return gate.on(paint);
}

/**
 * Form 5, one per window: a window's reason slot. Its cards take a lane each, ranked by their place on the window, top to bottom
 * (the lower rank is higher up). The line shows the reason of the top-most lane that holds one; the other locks keep their own
 * disabled state and title, and say nothing new. One line in the DOM per window, whatever the number of cards.
 * A lane is shown only while its card is on show: `visible()` says so (the window's mode decides which card is on the window; a card
 * off the window says nothing, even while it is locked). repaint() re-reads the visibility when the mode changes.
 * @returns {{ root: HTMLElement, lane: (rank: number, opts: { visible: () => boolean }) => (why: string | null) => void, repaint: () => void }}
 */
export function reasonSlot() {
  const line = reasonLine();
  const lanes = new Map(); // rank -> { why, visible }
  const paint = () => {
    // the top-most lane that is on show AND holds a reason (a lane on show with no reason does not hide a lower one)
    const top = [...lanes].filter(([, l]) => l.why && l.visible()).sort(([a], [b]) => a - b)[0];
    line.set(top ? top[1].why : null);
  };
  return {
    root: line.root,
    lane(rank, { visible }) {
      if (!Number.isInteger(rank) || rank < 0)
        throw new TypeError(`reasonSlot: a lane's rank is a whole number from 0 (got ${rank})`);
      if (typeof visible !== 'function')
        throw new TypeError(`reasonSlot: lane ${rank} needs visible(): the card is on the window or not`);
      if (lanes.has(rank))
        throw new TypeError(`reasonSlot: lane ${rank} is taken`);
      const l = { why: null, visible };
      lanes.set(rank, l);
      return (why) => {
        l.why = why && !isAbsent(why) ? why : null;
        paint();
      }; // a reason not on this rig is no lock (cb214cc3)
    },
    repaint: paint,
  };
}

/**
 * Form 5: the card's one persistent reason line: set(why) shows why a control waits (a gate's reason), set(null) hides nothing and says
 * nothing (none is needed while the controls may run). Its line is kept (one line high), so the card does not change height.
 */
export function reasonLine() {
  const n = note(1);
  let text = '';
  return {
    root: n.root,
    set(why) {
      const t = why ?? '';
      if (t === text)
        return;
      text = t;
      n.set(t, t ? 'warn' : '');
    },
    text: () => text,
  };
}
