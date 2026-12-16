// Form 4, the transient message: a notice with a level and a timer, and a container that is a notice by its own content (web/control/notice/index.js
// lists the five forms). Its timer is the policy's (policy.notice); the page's only other timers are the caller's.
import { policy } from '../policy.js';
import { el, put } from '../ui.js';
import { levelRole, setRole } from './role.js';

// a message's full text is its title (a clipped line keeps its words); none while there is no text
function titled(node, text) {
  node.title = text; // a property, as the kit writes a note's title (a text node, no lock: tests/control_kit_allow.mjs)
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
  const shownOn = (on) => {
    if (shownClass)
    root.classList.toggle(shownClass, on);
  };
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
          if (keepText)
            shownOn(false); else
            api.clear();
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
