// Top pill bar of the user's control page: the control mode (one of
// several) and view toggles. The theme pill flips light / dark: <html data-theme>
// (look/tokens.css) is pinned only while the choice differs from the system's,
// so choosing the system's look follows the system again. The pin is
// remembered in this browser only (a convenience: the page works without it).
import { el } from './ui.js';

const KEY = 'stewart-control-theme';
const store = {
  get: () => { try { return localStorage.getItem(KEY); } catch { return null; } },
  set: (v) => {
    try { if (v) localStorage.setItem(KEY, v); else localStorage.removeItem(KEY); } catch { /* private mode: not remembered */ }
  },
};

// modes: [[id, label, title, group?]] (a run of one group, e.g. who sets the
// target: Auto or Manual, sits in a capsule headed by its name);
// toggles: [[id, label, title, initial]].
// onMode(id) when a mode is chosen here (select); show(id) marks one chosen
// elsewhere (another page) without it. onToggle(id, on) when a toggle is
// flipped here; set(id, on) shows a state from elsewhere without it;
// enable(id, on) greys a toggle out; lock(on) greys the mode pills out.
export function makeBar(root, { modes, toggles, onMode, onToggle }) {
  const pill = (label, title, onclick) => el('button', { class: 'pill', title, onclick }, label);
  const modePills = new Map(modes.map(([id, label, title]) => [id, pill(label, title, () => select(id))]));
  const modeRow = [];
  for (const [id, , , group] of modes) {
    const last = modeRow.at(-1);
    if (!group) modeRow.push(modePills.get(id));
    else if (last?.dataset.group === group) last.append(modePills.get(id));
    else modeRow.push(el('div', { class: 'pill-group', role: 'group', 'aria-label': group, 'data-group': group },
      el('span', { class: 'pill-label', 'aria-hidden': 'true' }, group), modePills.get(id)));
  }
  const mark = (id) => { for (const [k, p] of modePills) p.classList.toggle('on', k === id); };
  function select(id) {
    mark(id);
    onMode(id);
  }

  const state = new Map(), toggleOf = new Map();
  const togglePills = toggles.map(([id, label, title, initial], i) => {
    const p = pill(label, title, () => flip(id, p));
    if (i === 0) p.classList.add('gap');
    state.set(id, initial);
    toggleOf.set(id, p);
    p.classList.toggle('on', initial);
    return p;
  });
  function flip(id, p) {
    const on = !state.get(id);
    state.set(id, on);
    p.classList.toggle('on', on);
    onToggle(id, on);
  }

  // theme: pinned choice, else the system's
  const doc = document.documentElement, system = window.matchMedia('(prefers-color-scheme: dark)');
  const dark = () => (doc.dataset.theme ? doc.dataset.theme === 'dark' : system.matches);
  const show = () => theme.classList.toggle('on', dark());
  if (store.get() && (store.get() === 'dark') !== system.matches) doc.dataset.theme = store.get();
  else store.set(null); // a pin equal to the system's look: follow the system
  const theme = pill('Dark', 'light / dark', () => {
    const want = dark() ? 'light' : 'dark';
    if ((want === 'dark') === system.matches) delete doc.dataset.theme; // the system's: follow it
    else doc.dataset.theme = want;
    store.set(doc.dataset.theme ?? null);
    show();
  });
  system.addEventListener('change', show);
  show();

  root.append(...modeRow, ...togglePills, theme);
  return { select, show: mark, on: (id) => state.get(id),
    set: (id, on) => { state.set(id, on); toggleOf.get(id).classList.toggle('on', on); },
    enable: (id, on) => { toggleOf.get(id).disabled = !on; },
    lock: (on) => { for (const p of modePills.values()) p.disabled = on; } }; // no mode while the machine is not on
}
