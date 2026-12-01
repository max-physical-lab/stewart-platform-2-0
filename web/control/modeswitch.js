// The mode switch at the top of Pose control (posecontrol.js): the host's modes (hello.modes, host/contract/modereg.py) as one
// segmented control, a group each (Hold | Streaming | Position | Auto: the host's `group`, never the page's). A pill
// whose mode may not run now is disabled, its title the host's words for why (modebar.js lockModes). It was the console's
// MODE row; it lives with the controls it switches (user 11-30).
import { el, tag } from './ui.js';

// modes: [[id, label, title, group]] (modebar.js modeList); onMode(id): a press
export function modeSwitch({ modes, onMode }) {
  const pills = new Map(), own = new Map(), groups = new Map();
  const root = el('div', { class: 'segs modesw' });
  tag(root, 'mode', 'bar.modes');
  for (const [id, label, title, g] of modes) {
    if (!groups.has(g)) {
      const seg = el('div', { class: 'seg' }), grp = el('div', { class: 'grp' }, el('span', { class: 'cap' }, g), seg);
      groups.set(g, { seg, grp });
      root.append(grp);
    }
    const t = `${g.toLowerCase()}: ${title}`, { seg, grp } = groups.get(g);
    own.set(id, t);
    const p = el('button', { class: 'opt', title: t, 'data-mode': id, onclick: () => { mark(id); onMode(id); } }, label);
    pills.set(id, p);
    seg.append(p);
    grp.style.flexGrow = String(seg.children.length); // each group as wide as its pills
  }
  let why = null;
  const mark = (id) => { for (const [k, p] of pills) p.classList.toggle('on', k === id); };
  return {
    root,
    show: mark, // a mode chosen elsewhere (another page, the host)
    // why every pill waits (null: none), else modeWhy(id): why that mode may not run
    lock(w, modeWhy = (_id) => null) {
      why = w;
      for (const [id, p] of pills) { const m = w ?? modeWhy(id); p.disabled = !!m; p.title = m ?? own.get(id); }
    },
    retitle: (id, title) => { own.set(id, title); const p = pills.get(id); if (p) p.title = why ?? title; }, // the host's words for it
  };
}
