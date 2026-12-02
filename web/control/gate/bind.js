// bindLock(node, gate, key): the control waits for the gate's reason for its verb row (gate.js why), locked and unlocked as the gate
// moves. It paints at the gate's next change (gate.changed(), which main.js lock() calls on every change): a control built before the
// first hello is not painted on build, which the loading mask covers. Returns the node, so a build can wrap its button in it.
import { lockNode } from '../ui.js';

export function bindLock(node, gate, key) {
  gate.on(() => lockNode(node, gate.why(key), 'bindLock()'));
  return node;
}
