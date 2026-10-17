// The System panel of the control page (top of the left dock, look/
// components.css .sys): the page itself rather than the machine — its name,
// what is happening (the status, written by dash.js), what is shown (Show,
// inspect.js) and how to look around. It folds to its name and the status
// (word, sentence, alarm): those stay in view; the status's readings, Show
// and the hint fold away. Its open state is remembered in this browser.
import { el, fold, shut, wide } from './ui.js';

// status: dash.js's {word, say, alarm, detail, clock}; show: the Show controls.
export function systemPanel({ word, say, alarm, detail, clock }, show) {
  const toggle = el('button', { class: 'btn', title: 'collapse / expand' });
  const body = el('div', { class: 'fold' }, el('div', {}, detail, clock,
    el('h3', {}, 'Show'), ...show,
    el('p', { class: 'hint' }, 'drag to rotate · right-drag to pan · scroll to zoom · click a part for its name')));
  const root = el('section', { class: 'sys' },
    el('div', { class: 'title' }, el('h1', {}, 'Stewart 2.0'), toggle),
    el('h3', {}, 'What’s happening'), word, say, alarm, body);
  fold(toggle, 'stewart.system', wide(), (on) => shut(body, !on));
  return root;
}
