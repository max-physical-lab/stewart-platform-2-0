// Form 3, the state word: a readout's text in a node with no role, and the kit's busy announcer (web/control/notice/index.js lists the five forms).
import { arming, busy, busyAnnounce, isBusy, put } from '../ui.js';

/**
 * Form 3 (readout): a state word's text in a node with no role. Busy labels go through busy / busyAnnounce (the kit's announcer).
 * @param {Element} node @param {string} text
 */
export function stateWord(node, text) {
  put(node, text);
}

export { arming, busy, busyAnnounce, isBusy };
