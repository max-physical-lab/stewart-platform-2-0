// Form 1, the note (web/control/notice/index.js lists the five forms): a card's inline line of its last command's words. set(text, tone): a result,
// not announced; a refusal (tone bad) is role=alert until the next set() or clear().
import { note } from '../ui.js';
import { setRole } from './role.js';

const TONES = Object.freeze(['', 'ok', 'warn', 'bad']);

/**
 * Form 1: a card's inline note of `lines` (0–3 kept lines, the kit's note). set(text, tone) shows a result, not announced. A refusal is
 * tone 'bad' (the host's words, or the page's own "not sent"): role=alert until the next set() or clear(). A generic line (any other tone)
 * takes no role, so a result is read when the operator looks at it (a note that changed with every frame would flood a reader).
 * @param {0 | 1 | 2 | 3} [lines]
 */
export function inlineNote(lines = 1) {
  const n = note(lines);
  let shown = ''; // the text the line shows (text(): a caller clears only its own words)
  const paint = (text, tone, role) => {
    setRole(n.root, role);
    shown = text;
    n.set(text, tone);
  };
  return {
    root: n.root,
    /** a line: bad is a refusal (role=alert); other tones take no role. */
    set(text, tone = '') {
      if (!TONES.includes(tone))
        throw new TypeError(`inlineNote.set: tone must be '', 'ok', 'warn' or 'bad', got ${String(tone)}; fix: set('saved', 'ok')`);
      paint(text, tone, tone === 'bad' ? 'alert' : null);
    },
    clear() {
      paint('', '', null);
    },
    text: () => shown,
  };
}
