// The page's feedback in five legal forms (Phase 3c). Nothing else under web/control writes a message's role, a live region or a
// message's timer: tests/control_notice_ast.test.mjs holds that. A card, the console, the Now panel and the desk speak through these.
//   1 note      inlineNote(lines): a card's line of its last command's words. set(text, tone): a result, not announced; tone 'bad' is a
//               refusal (or the E-stop cue's words): role=alert until the next set() or clear().
//   2 progress  progress({ live }): a host job's bar and its words (the kit's progressRow). Not live by default: a job's words change per
//               frame (a percent, the seconds), and a live region would read each one. live: true only where the words are milestones (a stage,
//               no percent: the bar carries it).
//   3 state     busy / busyAnnounce: a control's busy label and its start and its end, through the kit's one announcer (hwc busy_announce.js);
//               stateWord(node, text): a readout's state word (a Now word, a badge), plain text.
//   4 notice    notice({ level, ms }): a transient message. level polite (role=status) or assertive (role=alert). ms: it clears after that
//               long; 0 holds until the next show or clear. The console's status row, the Now alarm and the desk's toast are notices.
//   5 reason    reasonSlot(): the one persistent line per window that says why a control waits (the gate's reason), its cards ranked by lane.
//               reasonLine(): the same line for a window with one card that holds a gate (Catch, Disturb). None is shown when the controls may run.
// The timings are policy.notice (policy.js), passed by each caller. The live regions are the nodes' own role attribute, set here only (setRole).
import { policy } from '../policy.js';
import { arming, busyAnnounce, busy, isBusy, el, note, progressRow, put } from '../ui.js';
import { isAbsent } from '../gate/gate.js';

export const FORMS = Object.freeze(['note', 'progress', 'state', 'notice', 'reason']);
export const LEVEL_ROLE = Object.freeze({ polite: 'status', assertive: 'alert' });
const TONES = Object.freeze(['', 'ok', 'warn', 'bad']);

// a message's full text is its title (a clipped line keeps its words); none while there is no text
function titled(node, text) {
  node.title = text; // a property, as the kit writes a note's title (a text node, no lock: tests/control_kit_allow.mjs)
}

// the one writer of a node's role (null: none). An unchanged role is not written.
function setRole(node, role) {
  if (role == null) { if (node.hasAttribute('role')) node.removeAttribute('role'); return; }
  if (node.getAttribute('role') !== role) node.setAttribute('role', role);
}

function levelRole(level) {
  if (!(level in LEVEL_ROLE)) throw new TypeError(`notice: level must be 'polite' or 'assertive', got ${String(level)}; fix: notice({ level: 'polite' })`);
  return LEVEL_ROLE[level];
}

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
      if (!TONES.includes(tone)) throw new TypeError(`inlineNote.set: tone must be '', 'ok', 'warn' or 'bad', got ${String(tone)}; fix: set('saved', 'ok')`);
      paint(text, tone, tone === 'bad' ? 'alert' : null);
    },
    clear() { paint('', '', null); },
    text: () => shown,
  };
}

/**
 * Form 2: a host job's progress row (the kit's progressRow). show({ value, max, text }) | show(null) (hidden). Not live unless { live: true }:
 * live (role=status) is for a row whose words are milestones (a stage, no percent). A row that changes per frame is not announced.
 * @param {{ live?: boolean }} [opts]
 */
export function progress({ live = false } = {}) {
  return progressRow({ live });
}

/**
 * Form 3 (readout): a state word's text in a node with no role. Busy labels go through busy / busyAnnounce (the kit's announcer).
 * @param {Element} node @param {string} text
 */
export function stateWord(node, text) {
  put(node, text);
}

/**
 * Form 4: a transient message. `root` is the node (its class is the caller's); show(text, {level, ms, sticky, onEnd}) writes it at the
 * level's role and clears it after ms (policy.notice): sticky holds it until the next show or clear. onEnd() runs when the timer clears
 * it (not when a newer show or clear replaces it: the caller repaints from there).
 * @param {{ level?: 'polite' | 'assertive', ms?: number, className?: string, shownClass?: string, tag?: string, keepText?: boolean }} [opts]
 *   shownClass: a class the node takes while it shows text (the desk's toast is styled by `.on`); tag: the element (default p);
 *   keepText: at its end the message keeps its text and only loses shownClass (a toast fades out with its words)
 */
export function notice({ level = 'polite', ms = 0, className = 'notice', shownClass = null, tag = 'p', keepText = false } = {}) {
  levelRole(level);
  const root = /** @type {HTMLElement} */ (el(/** @type {keyof HTMLElementTagNameMap} */ (tag), { class: className }));
  setRole(root, levelRole(level)); // the region exists before any text is written into it
  let timer = 0;
  let cancel = () => {};
  const shownOn = (on) => { if (shownClass) root.classList.toggle(shownClass, on); };
  const api = {
    root,
    /**
     * @param {string} text
     * @param {{ level?: 'polite' | 'assertive', ms?: number, sticky?: boolean, onEnd?: () => void }} [o]
     */
    show(text, o = {}) {
      const lvl = o.level ?? level;
      const hold = o.sticky ? 0 : (o.ms ?? ms);
      policy.clear(timer);
      cancel = o.onEnd ?? (() => {});
      setRole(root, levelRole(lvl));
      put(root, text);
      titled(root, text);
      shownOn(text !== '');
      timer = 0;
      if (hold > 0 && text !== '') {
        timer = policy.after(() => {
          timer = 0;
          const done = cancel; // clear() drops the caller's onEnd: it is run once, after the message is gone
          if (keepText) shownOn(false); else api.clear();
          done();
        }, hold);
      }
    },
    /** clears the message now (its onEnd is not run: the caller clears it on purpose) */
    clear() {
      policy.clear(timer);
      timer = 0;
      cancel = () => {};
      put(root, '');
      titled(root, '');
      shownOn(false);
    },
  };
  return api;
}

/**
 * Form 4, for a container that is a notice by its own content (the Reload prompt, the paused badge): its role only. The caller builds the
 * node and its children; this sets the level's role on it. A node that is not a notice has no role here.
 */
/** @template {Element} T @param {T} node @param {'polite' | 'assertive'} level @returns {T} */
export function liveNode(node, level) {
  setRole(node, levelRole(level));
  return node;
}

/**
 * Form 5, bound: the line says the first reason among `keys` that the gate holds (gate.why(key); null: none), and repaints at each gate
 * change. A card binds its one reason line to its own gate keys; its refusals and results are other lines (inlineNote).
 * @param {{ set: (why: string | null) => void }} line @param {{ why: (key: any) => string | null, on: (fn: () => void) => () => void }} gate
 * @param {any[]} keys
 */
export function bindReason(line, gate, keys) {
  const paint = () => { let w = null; for (const k of keys) { const x = gate.why(k); if (x && !isAbsent(x)) { w = x; break; } } line.set(w); }; // a key not on this rig is no line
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
      if (!Number.isInteger(rank) || rank < 0) throw new TypeError(`reasonSlot: a lane's rank is a whole number from 0 (got ${rank})`);
      if (typeof visible !== 'function') throw new TypeError(`reasonSlot: lane ${rank} needs visible(): the card is on the window or not`);
      if (lanes.has(rank)) throw new TypeError(`reasonSlot: lane ${rank} is taken`);
      const l = { why: null, visible };
      lanes.set(rank, l);
      return (why) => { l.why = why && !isAbsent(why) ? why : null; paint(); }; // a reason not on this rig is no lock (cb214cc3)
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
      if (t === text) return;
      text = t;
      n.set(t, t ? 'warn' : '');
    },
    text: () => text,
  };
}

export { arming, busy, busyAnnounce, isBusy };
