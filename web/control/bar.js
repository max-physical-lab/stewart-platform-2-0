// Top pill bar of the user's control page: the control mode (one of three)
// and view toggles. The theme pill pins <html data-theme> (look/tokens.css);
// the choice is remembered in this browser only (a convenience: the page
// works the same without storage).
import { el } from './ui.js';

const KEY = 'stewart-control-theme';
const store = {
  get: () => { try { return localStorage.getItem(KEY); } catch { return null; } },
  set: (v) => { try { localStorage.setItem(KEY, v); } catch { /* private mode: not remembered */ } },
};

// modes: [[id, label, title]]; toggles: [[id, label, title, initial]].
// onMode(id); onToggle(id, on).
export function makeBar(root, { modes, toggles, onMode, onToggle }) {
  const pill = (label, title, onclick) => el('button', { class: 'pill', title, onclick }, label);
  const modePills = new Map(modes.map(([id, label, title]) => [id, pill(label, title, () => select(id))]));
  function select(id) {
    for (const [k, p] of modePills) p.classList.toggle('on', k === id);
    onMode(id);
  }

  const state = new Map();
  const togglePills = toggles.map(([id, label, title, initial], i) => {
    const p = pill(label, title, () => flip(id, p));
    if (i === 0) p.classList.add('gap');
    state.set(id, initial);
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
  const doc = document.documentElement;
  const dark = () => (doc.dataset.theme ? doc.dataset.theme === 'dark'
    : window.matchMedia('(prefers-color-scheme: dark)').matches);
  if (store.get()) doc.dataset.theme = store.get();
  const theme = pill('Dark', 'light / dark', () => {
    doc.dataset.theme = dark() ? 'light' : 'dark';
    store.set(doc.dataset.theme);
    theme.classList.toggle('on', dark());
  });
  theme.classList.toggle('on', dark());

  root.append(...modePills.values(), ...togglePills, theme);
  return { select, on: (id) => state.get(id) };
}
