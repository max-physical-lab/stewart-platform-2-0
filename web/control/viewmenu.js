// The console's View ▾ (console.js): what the 3D view draws and how the page looks, the things set once and left —
// Show (inspect.js's part controls), Dark, the charts' window (chart/timeaxis.js), Reset layout, and the help (mouse,
// keys, Disturb). One popover under its button, right-aligned with it; a press outside or Escape shuts it. The theme is
// pinned on <html data-theme> only while it differs from the system's, and remembered in this browser (a convenience).
import { sliderOf, spanOf, spanText } from './chart/timeaxis.js';
import { el } from './ui.js';

const KEY = 'stewart-control-theme';
const store = {
  get: () => { try { return localStorage.getItem(KEY); } catch { return null; } },
  set: (v) => { try { if (v) localStorage.setItem(KEY, v); else localStorage.removeItem(KEY); } catch { /* private */ } },
};
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
// the help: groups of items (a heading and a list each)
export const HELP = [
  { title: 'Time', items: ['simulated ÷ real time (log); past what this computer runs (max, hatched) it runs flat out, behind'] },
  { title: 'Mouse', items: ['drag ⠿ (top right) to move a panel, hold Shift to snap', '− / + (top left) resize it',
    'drag the view to rotate, right-drag to pan, scroll to zoom', 'click a part for its name'] },
  { title: 'Keys', items: ['M Move pose tool', 'D Disturb tool', 'P pause or resume', 'Space resume (paused)',
    'Esc cancels a press or a pending Go', 'Shift lifts the plate, Alt turns it (Move)', '⌘K / Ctrl K commands'] },
  { title: 'Disturb', items: ['Hit taps the plate', 'Hold pushes it', 'Sine shakes the table', 'Wind gusts the ball'] },
];
const helpNodes = () => HELP.flatMap(({ title, items }) => [el('h3', {}, title), el('ul', {}, ...items.map((t) => el('li', {}, t)))]);

/** show: Show's nodes; feed: the charts' (span, setSpan, onSpan); onReset: the layout's -> {button, pop} */
export function viewMenu({ show, feed, onReset }) {
  const opt = (label, title, onclick) => el('button', { class: 'opt', title, onclick }, label);
  const doc = document.documentElement, system = window.matchMedia('(prefers-color-scheme: dark)');
  const dark = () => (doc.dataset.theme ? doc.dataset.theme === 'dark' : system.matches);
  if (store.get() && (store.get() === 'dark') !== system.matches) doc.dataset.theme = store.get();
  else store.set(null); // a pin equal to the system's look: follow the system
  const theme = opt('Dark', 'light / dark', () => {
    const want = dark() ? 'light' : 'dark';
    if ((want === 'dark') === system.matches) delete doc.dataset.theme; else doc.dataset.theme = want;
    store.set(doc.dataset.theme ?? null);
    paint();
  });
  const paint = () => theme.classList.toggle('on', dark());
  system.addEventListener('change', paint);
  paint();

  const span = el('input', { type: 'range', id: 'span', min: 0, max: 1, step: 'any', value: sliderOf(feed.span()), 'aria-label': 'chart window' });
  const spanOut = el('output', { id: 'span-out' }, spanText(feed.span()));
  span.addEventListener('input', () => feed.setSpan(spanOf(+span.value)));
  feed.onSpan((s) => put(spanOut, spanText(s)));

  const line = (label, ...c) => el('div', { class: 'vline' }, el('b', {}, label), ...c);
  const pop = el('div', { class: 'sys showpop viewpop', hidden: '' },
    line('Parts', ...show),
    line('Look', theme, Object.assign(opt('Reset layout', 'put every panel back where it started', onReset), { className: 'opt' })),
    line('Charts', span, spanOut),
    el('details', { class: 'help' }, el('summary', {}, 'Help: mouse, keys, Disturb'), ...helpNodes()));
  const button = opt('View ▾', 'what the view draws, the look, the charts, help', () => open(pop.hidden));
  const open = (on) => {
    pop.hidden = !on;
    button.classList.toggle('on', on);
    if (!on) return;
    const r = button.getBoundingClientRect();
    pop.style.right = `${Math.max(8, window.innerWidth - r.right)}px`; pop.style.top = `${r.bottom + 8}px`;
  };
  document.addEventListener('pointerdown', (e) => { if (!pop.hidden && !pop.contains(e.target) && !button.contains(e.target)) open(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') open(false); });
  return { button, pop };
}
