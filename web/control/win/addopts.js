// Size: 23 lines, under the 150 target: a window's nodes and its record, assembled from the options add() is given (desk.js).
// It holds no state: the record is returned to desk.js, which registers it and wires its listeners. Its one outside call is the step function on ctx
// (the size step the ⤢/⤡ button makes), passed in explicitly so this module never reaches into the desk's closure.
import { button, el } from '../ui.js';

// onClose: the × (the Components menu puts the card back); the button is hidden without one.
// Returns the window record: root (the section), body, head, grip, grow, close, sizes (['c', ...sizes]), widths, sized, title.
export function windowNodes({ id, kind, title = null, nameWhenOpen = true, sizes, widths, head = [], end = [], body = [], sized = undefined,
  onClose = null }, ctx) {
  // the size: the smallest open one ⇄ the largest (its click steps it)
  const grow = button('⤢', () => {
    const i = w.sizes.indexOf(w.size), top = w.sizes.length - 1;
    ctx.step(w, i === top ? 1 - i : top - i);
  },
    { attrs: { class: 'grow' } }); // its title and name are setSize's (every window gets one at add)
  const close = button('×', () => onClose?.(), { title: 'take it off the desk (Components puts it back)', attrs: { class: 'close', 'aria-label': 'close' } });
  close.hidden = !onClose;
  const name = title == null ? null : el('span', { class: 'name', ...(nameWhenOpen ? {} : { 'data-c': 'only' }) }, title);
  const grip = el('span', { class: 'grip', title: 'drag to move · hold Shift to snap' });
  const content = el('div', { class: 'body' }, ...body);
  const hd = el('div', { class: 'head' }, el('span', { class: 'lights' }, close, grow), name, ...head,
    el('span', { class: 'end', 'data-c': 'also' }, ...end));
  const r = el('section', { class: `win ${kind}`, id: `win-${id}` }, hd, content, grip);
  const w = { id, kind, title: title ?? id, root: r, body: content, sizes: ['c', ...sizes], widths, sized, grow, close, size: null, anchor: null, head: hd, grip };
  return w;
}
