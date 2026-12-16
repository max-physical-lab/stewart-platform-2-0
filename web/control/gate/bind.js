// bindLock(node, gate, key): the control waits for the gate's reason for its verb row (gate.js why); key may be a function of the state. It is locked now, at its creation,
// and again at each gate change (gate.changed(), which web/control/main.js lock() calls). A node that is removed from the page (a redrawn row) is
// unbound by unbindLock(node): its subscription goes with it, so the gate's subscribers stay the page's, not the history of its redraws.
// Returns the node, so a build can wrap its button in it. also(): a reason of the page's own, asked after the gate's (null: none), for a
// control that also waits for something the gate does not hold (End loads: no load acts); relock(node) asks again when that moves.
import { lockNode } from '../ui.js';
import { isAbsent } from './gate.js';

const unbinds = new WeakMap(); // node -> its gate subscription's remover
const paints = new WeakMap(); // node -> its paint (relock)

export function bindLock(node, gate, key, also = null) {
  const paint = () => { // key(): a verb that depends on the control's state (a toggle's verb)
    const why = gate.why(typeof key === 'function' ? key() : key);
    if (isAbsent(why)) {
      node.dataset.absent = '';
      node.hidden = true;
      lockNode(node, null, 'bindLock()');
      return;
    } // not on this rig: hidden, no lock
    if (node.dataset.absent !== undefined) {
      delete node.dataset.absent;
      node.hidden = false;
    } // only what bindLock hid is shown again
    lockNode(node, why ?? also?.() ?? null, 'bindLock()');
  };
  paint();
  unbindLock(node); // a node bound again keeps one subscription
  unbinds.set(node, gate.on(paint));
  paints.set(node, paint);
  return node;
}

export function relock(node) {
  paints.get(node)?.();
}

export function unbindLock(node) {
  unbinds.get(node)?.();
  unbinds.delete(node);
}
