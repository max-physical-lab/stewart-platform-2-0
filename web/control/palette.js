// The ⌘K command palette: the host's verbs, read from hello.verbs (the verb table, host/contract/verbtable.py; no list
// of the page's own). Type to filter; Enter or a click on a verb with a control on this page moves to that control (scrolled to, focused,
// flashed). A verb with no control here shows its summary and its CLI line. The palette never sends a verb: the controls send theirs.
import { ESC, onEscape } from './pointer.js';
import { button, el, textField } from './ui.js';
import { stateWord } from './notice/index.js';

export const verbKey = (v) => (v.action ? `${v.type}.${v.action}` : v.type);
const leaseWord = (v) => (v.lease === 'free' ? 'free' : v.lease === 'lease' ? 'lease' : v.lease ?? '');

/** @param {{ verbs: () => object[] }} o verbs: the hello's rows (hello.verbs), read at each open */
export function palette({ verbs }) {
  // the kit's text field: its label is hidden (aria-label "command"); the box keeps the palette's own class
  const field = textField({ label: { text: 'command', hidden: true }, placeholder: 'Type a verb or a name…', attrs: { class: 'pal-q' },
    onInput: () => {
      sel = 0;
      render();
    } });
  const input = field.input;
  const list = el('ul', { class: 'pal-list' }); // the rows are kit buttons (a listbox of options would need the option role, which a kit button cannot take)
  // a press on a row keeps the focus in the input (no focus moves to the row): ↑/↓ and typing go on working after a click
  list.addEventListener('mousedown', (e) => e.preventDefault());
  const info = el('p', { class: 'pal-info' }, '');
  const box = el('div', { class: 'pal-box', role: 'dialog', 'aria-label': 'commands' }, input, list, info);
  const root = el('div', { class: 'pal', hidden: '' }, box);
  let rows = [], sel = 0, back = null; // back: the element that had the focus when the palette opened
  const shown = () => rows.filter((v) => `${verbKey(v)} ${v.summary ?? ''}`.toLowerCase().includes(input.value.trim().toLowerCase()));
  function render() {
    const hits = shown();
    sel = Math.min(sel, Math.max(0, hits.length - 1));
    list.replaceChildren(...hits.map((v, i) => {
      const label = el('span', { class: 'pal-text' }, el('span', {}, el('b', {}, verbKey(v)), ' ', v.summary ?? ''), el('small', { class: 'pal-lease' }, leaseWord(v)));
      const on = i === sel; // the highlighted row: aria-current says so; the rows are out of the tab order (the input is the only tab stop)
      return el('li', { class: on ? 'sel' : '' }, button(label, () => pick(v), { variant: 'quiet',
        attrs: { class: 'pal-row', tabindex: -1, 'aria-current': on ? 'true' : null, 'data-verb': verbKey(v), 'data-widget': v.widget ?? '' } }));
    }));
    stateWord(info, '');
  }
  // the page's control for a verb (every control carries data-verb); none: null
  const controlOf = (key) => document.querySelector(`[data-verb="${key}"]`);
  function pick(v) {
    const c = /** @type {HTMLElement | null} */ (controlOf(verbKey(v)));
    if (c) {
      close();
      c.scrollIntoView({ block: 'center' });
      c.focus();
      c.classList.add('flash');
      return;
    }
    stateWord(info, `${verbKey(v)}: no control on this page · CLI: ${v.cli ?? '–'}`);
  }
  // opening remembers the focus (the ⌘K button, or the body); closing gives it back when that node is still on the page
  function open(on) {
    if (on && root.hidden)
      back = document.activeElement;
    root.hidden = !on;
    if (on) {
      rows = verbs() ?? [];
      field.set('');
      sel = 0;
      render();
      input.focus?.();
      return;
    }
    const was = back;
    back = null;
    if (was?.isConnected)
      was.focus?.();
  }
  const close = () => open(false);
  input.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229)
      return; // an IME's composition: its keys (Enter picks a candidate, arrows move in it) are the IME's, not the palette's; Safari ends the composition before that Enter keydown, which then carries keyCode 229 and isComposing false
    const hits = shown();
    if (e.key === 'ArrowDown') {
      sel = Math.min(sel + 1, hits.length - 1);
      render();
    }
    else if (e.key === 'ArrowUp') {
      sel = Math.max(sel - 1, 0);
      render();
    }
    else if (e.key === 'Enter' && hits[sel])
      pick(hits[sel]);
    else if (e.key === 'Tab')
      e.preventDefault(); // the input is the only tab stop: focus stays here, Shift+Tab too (a modal)
  });
  onEscape(() => {
    close();
    return false;
  }, ESC.dismiss);
  root.addEventListener('click', (e) => {
    if (e.target === root)
    close();
  });
  const trigger = button('⌘K', () => open(root.hidden), { shape: 'pill', title: 'command palette (Ctrl/⌘ K)' });
  const shortcut = (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    open(root.hidden);
  }
  };
  return { root, button: trigger, open, shortcut, close, isOpen: () => !root.hidden };
}
