// The routines the host keeps (`runs` messages carry {runs, routines}: host/served/routinebook.py) as a list; the folder is one for both hubs, so it is
// the same list whichever hub this page reads. Whether a routine has run is per machine and is data (the Recorded runs card), not said here. Choosing one
// shows it in detail.js (load, delete).
import { unbindLock } from 'hwc/control/gate/bind.js';
import { routineSub } from '../routinefacts.js';
import { button, el } from 'hwc/control/ui.js';
import { makeDetail } from './detail.js';

/** @param {{send: Function, gate: any, load: (doc: any) => void, say: any}} o `load(doc)`: put a routine's recipe in the editor; `say`: this card's status line, under the detail */
export function makeShelf({ send, gate, load, say }) {
  const held = { routines: [], name: null }; // the last catalogue, the routine chosen (by name)
  const list = el('ul', { class: 'rlist' });
  const detail = makeDetail({ send, gate, load, say });
  const chosen = () => held.routines.find((r) => r.name === held.name) ?? null; // (a routine another page deleted is no longer chosen)

  const row = (r) => el('li', { class: 'rrow', ...(r.name === held.name ? { 'aria-current': 'true' } : {}) },
    button(el('span', { class: 'rlabel' }, el('strong', {}, r.name), el('span', { class: 'muted' }, routineSub(r))),
    () => {
      held.name = r.name;
      draw();
    }, { variant: 'quiet', attrs: { class: 'rpick' } }));

  function draw() {
    for (const b of list.querySelectorAll('button'))
      unbindLock(b);
    list.replaceChildren(...(held.routines.length ? held.routines.map(row) : [el('li', { class: 'muted' }, 'No routines yet')]));
    detail.show(chosen());
  }

  return {
    root: el('div', { class: 'shelf' }, list, detail.root, say.root),
    /** a `runs` message: the catalogue (this page's list, or any page's delete, save or routine delete) @param {any} m */
    runs(m) {
      held.routines = m.routines ?? [];
      draw();
    },
    choose(name) {
      held.name = name;
      draw();
    },
  };
}
