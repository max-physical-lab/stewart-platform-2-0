// ⌘K: find a control of the page by its name. The rows are the controls that are on the page now, read at each open by their own words and
// their window's; Enter or a click moves to one (scrolled to, focused, flashed). It never presses it: a control sends its own command.
import { ESC, onEscape } from './pointer.js';
import { button, el, textField } from './ui.js';

const CONTROL = 'button, select, input';
/** A control's own words; one with no letter in them (an icon) and one with none of its own (a list, a slider) go by their label. */
const wordsOf = (node) => {
  const own = node.tagName === 'BUTTON' ? node.textContent.trim() : '';
  return (/\p{L}/u.test(own) ? own : node.getAttribute('aria-label') || node.getAttribute('title') || '').replace(/\s+/g, ' ');
};

/** The controls on show: [{ node, name, where (its window's title), hint }], in the page's order, one row per name and window. */
export function pageControls(root = document) {
  const seen = new Set(), out = [];
  for (const tagged of root.querySelectorAll('[data-verb]')) {
    for (const node of tagged.matches(CONTROL) ? [tagged] : tagged.querySelectorAll(CONTROL)) {
      const where = node.closest('.win')?.querySelector('.name')?.textContent ?? '', name = wordsOf(node), id = `${where}/${name}`;
      if (!name || seen.has(id) || node.closest('[hidden], .pal'))
        continue;
      seen.add(id);
      out.push({ node, name, where, hint: node.getAttribute('title') ?? '' });
    }
  }
  return out;
}

/** @param {{ controls?: () => { node: any, name: string, where: string, hint: string }[] }} [o] */
export function palette({ controls = pageControls } = {}) {
  // the kit's text field: its label is hidden (aria-label "command"); the box keeps the palette's own class
  const field = textField({ label: { text: 'command', hidden: true }, placeholder: 'Find a control…', attrs: { class: 'pal-q' },
    onInput: () => {
      sel = 0;
      render();
    } });
  const input = field.input;
  const list = el('ul', { class: 'pal-list' }); // the rows are kit buttons (a listbox of options would need the option role, which a kit button cannot take)
  // a press on a row keeps the focus in the input (no focus moves to the row): ↑/↓ and typing go on working after a click
  list.addEventListener('mousedown', (e) => e.preventDefault());
  const box = el('div', { class: 'pal-box', role: 'dialog', 'aria-label': 'commands' }, input, list);
  const root = el('div', { class: 'pal', hidden: '' }, box);
  let rows = [], sel = 0, back = null; // back: the element that had the focus when the palette opened
  const shown = () => rows.filter((c) => `${c.name} ${c.where} ${c.hint}`.toLowerCase().includes(input.value.trim().toLowerCase()));
  function render() {
    const hits = shown();
    sel = Math.min(sel, Math.max(0, hits.length - 1));
    list.replaceChildren(...hits.map((c, i) => {
      const label = el('span', { class: 'pal-text' }, el('b', {}, c.name), el('small', {}, c.where));
      const on = i === sel; // the highlighted row: aria-current says so; the rows are out of the tab order (the input is the only tab stop)
      return el('li', { class: on ? 'sel' : '' }, button(label, () => pick(c), { variant: 'quiet',
        attrs: { class: 'pal-row', tabindex: -1, 'aria-current': on ? 'true' : null } }));
    }));
  }
  function pick({ node }) {
    close();
    node.scrollIntoView({ block: 'center' });
    node.focus();
    node.classList.add('flash');
  }
  // opening remembers the focus (the ⌘K button, or the body); closing gives it back when that node is still on the page
  function open(on) {
    if (on && root.hidden)
      back = document.activeElement;
    root.hidden = !on;
    if (on) {
      rows = controls();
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
  const trigger = button('⌘K', () => open(root.hidden), { shape: 'pill', title: 'Find a control (Ctrl/⌘ K)' });
  const shortcut = (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    open(root.hidden);
  }
  };
  return { root, button: trigger, open, shortcut, close, isOpen: () => !root.hidden };
}
