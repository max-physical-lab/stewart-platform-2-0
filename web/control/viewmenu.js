// The console's View ▾ (console.js): what the 3D view draws and how the page looks, the things set once and left —
// Show (inspect.js's part controls), Dark, the charts' window (chart/timeaxis.js), Reset layout, and the help (mouse,
// keys, Disturb). One popover under its button, right-aligned with it; a press outside or Escape shuts it. The theme is
// pinned on <html data-theme> only while it differs from the system's, and remembered in this browser (a convenience).
import { getTheme, initTheme, setTheme, setThemeKey } from 'hwc/shared/theme.js';
import { sliderOf, spanOf, spanText } from './chart/timeaxis.js';
import { THEME_KEY } from '../shared/theme-key.js';
import { ESC, onEscape } from './pointer.js';
import { el, put, seg } from './ui.js';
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
  // the look is hwc's (shared/theme.js): the pin, the stored choice, the system's change and another tab's storage event;
  // Light | Dark is one seg (the kit's), as every choice on the page is
  const look = seg({ options: [{ id: 'light', label: 'Light', title: 'the light look' }, { id: 'dark', label: 'Dark', title: 'the dark look' }],
    onChange: (id) => setTheme(id), size: 'sm', label: 'Look' });
  const paint = () => look.set(getTheme() === 'dark' ? 'dark' : 'light');
  setThemeKey(THEME_KEY);
  initTheme(paint); // applies the stored choice and paints once

  const span = el('input', { type: 'range', id: 'span', min: 0, max: 1, step: 'any', value: sliderOf(feed.span()), 'aria-label': 'chart window' });
  const spanOut = el('output', { id: 'span-out' }, spanText(feed.span()));
  span.addEventListener('input', () => feed.setSpan(spanOf(+span.value)));
  feed.onSpan((s) => put(spanOut, spanText(s)));

  const line = (label, ...c) => el('div', { class: 'vline' }, el('b', {}, label), ...c);
  const pop = el('div', { class: 'sys showpop viewpop', hidden: '' },
    line('Parts', ...show),
    line('Look', look.root, opt('Reset layout', 'put every panel back where it started', onReset)),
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
  document.addEventListener('pointerdown', (e) => { if (!pop.hidden && !pop.contains(/** @type {Node} */ (e.target)) && !button.contains(/** @type {Node} */ (e.target))) open(false); });
  onEscape(() => { open(false); return false; }, ESC.dismiss);
  return { button, pop };
}
