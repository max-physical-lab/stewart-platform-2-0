// The routines the host keeps (`runs` messages carry {runs, routines}: host/served/routinebook.py) as a list: a routine is `unrun` until a run names its id
// (the Recorder lists the same state; the id joins, never the name). Choosing one shows it in detail.js (run, stop, delete, its runs).
import { unbindLock } from '../gate/bind.js';
import { button, el, num } from '../ui.js';
import { makeDetail } from './detail.js';

const stateWord = (r) => (r.error ? 'unreadable' : r.state === 'ran' ? `ran × ${r.runs}` : 'unrun');

/** @param {{send: Function, gate: any, load: (doc: any) => void, say: any}} o `load(doc)`: put a routine's recipe in the editor; `say`: the page's status line */
export function makeShelf({ send, gate, load, say }) {
  const held = { routines: [], runs: [], name: null, running: null }; // the last catalogue, the routine chosen (by name), the run that is live
  const list = el('ul', { class: 'rlist' });
  const detail = makeDetail({ send, gate, load, say });
  const chosen = () => held.routines.find((r) => r.name === held.name) ?? null; // (a routine another page deleted is no longer chosen)

  const row = (r) => el('li', { class: 'rrow', ...(r.name === held.name ? { 'aria-current': 'true' } : {}) },
    button(el('span', { class: 'rlabel' }, el('strong', {}, r.name), el('span', { class: `rstate ${r.state ?? 'unrun'}` }, stateWord(r)),
      el('span', { class: 'muted' }, r.error ? r.error : `${num(r.duration_us / 1e6, 1)} s · ${r.recipe?.gen ?? '?'}`)),
    () => { held.name = r.name; draw(); }, { variant: 'quiet', attrs: { class: 'rpick' } }));

  function draw() {
    for (const b of list.querySelectorAll('button')) unbindLock(b);
    list.replaceChildren(...(held.routines.length ? held.routines.map(row) : [el('li', { class: 'muted' }, 'nothing saved yet: compile one and save it')]));
    detail.show(chosen(), held.runs);
  }

  return {
    root: el('div', { class: 'shelf' }, list, detail.root),
    /** a `runs` message: the catalogue (this page's list, or any page's delete, save or routine delete) @param {any} m */
    runs(m) {
      held.runs = m.runs ?? [];
      held.routines = m.routines ?? [];
      if (m.deleted) say.set(`${m.deleted} moved to the trash`, 'ok');
      draw();
    },
    /** a frame: which routine runs, if one does (the page says it on the bar) @param {any} f */
    frame(f) { held.running = f.host?.script?.name === 'routine' ? f.host.script : null; },
    running: () => held.running,
    choose(name) { held.name = name; draw(); },
  };
}
