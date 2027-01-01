// The console's View ▾ (console.js): what the 3D view draws and how the page looks, the things set once and left —
// Show (showparts.js's part controls), Dark, the charts' window (chart/timeaxis.js), Reset layout, and the help (mouse,
// keys, Disturb). One popover under its button, right-aligned with it; a press outside or Escape shuts it. The theme is
// pinned on <html data-theme> only while it differs from the system's, and remembered in this browser (a convenience).
import { setVar } from 'hwc/control/style.js';
import { getTheme, initTheme, setTheme, setThemeKey } from 'hwc/shared/theme.js';
import { sliderOf, spanOf, spanText } from 'hwc/control/chart/timeaxis.js';
import { THEME_KEY } from '../shared/theme-key.js';
import { ESC, onEscape } from 'hwc/control/pointer.js';
import { slider } from 'hwc/ui/index.js';
import { button, el, put, seg, toggle } from 'hwc/control/ui.js';
// the help: groups of items (a heading and a list each)
const HELP = [
  { title: 'Time', items: ['simulated ÷ real time (log); past what this computer runs (max, hatched) it runs flat out, behind'] },
  { title: 'Mouse', items: ['drag ⠿ (top right) to move a panel, hold Shift to snap', '− / + (top left) resize it',
    'drag the view to rotate, right-drag to pan, scroll to zoom', 'click a part for its name'] },
  { title: 'Keys', items: ['M Drag tool', 'D Disturb tool', 'P pause or resume', 'Space resume (paused)',
    'Esc cancels a press or a pending Go', 'Shift lifts the plate, Alt turns it (Drag)', '⌘K / Ctrl K commands'] },
  { title: 'Disturb', items: ['Drag pushes the plate or the ball', 'Rotate twists the plate', 'Hit knocks the plate or the ball'] },
];
const helpNodes = () => HELP.flatMap(({ title, items }) => [el('h3', {}, title), el('ul', {}, ...items.map((t) => el('li', {}, t)))]);

/** show: Show's nodes; feed: the charts' (span, setSpan, onSpan); onReset: the layout's -> {button, pop}. The View ▾ button is a
 *  disclosure (aria-expanded, aria-controls the popover); its items are the kit's buttons and controls. */
export function viewMenu({ show, feed, onReset }) {
  const POP = 'view-pop';
  // the look is hwc's (hwc/web/shared/theme.js): the pin, the stored choice, the system's change and another tab's storage event;
  // Light | Dark is one seg (the kit's), as every choice on the page is
  const look = seg({ options: [{ id: 'light', label: 'Light', title: 'the light look' }, { id: 'dark', label: 'Dark', title: 'the dark look' }],
    onChange: (id) => setTheme(id), size: 'sm', label: 'Look' });
  const paint = () => look.set(getTheme() === 'dark' ? 'dark' : 'light');
  setThemeKey(THEME_KEY);
  initTheme(paint); // applies the stored choice and paints once

  // the chart window: the kit's slider (readout none; spanOut shows the span's text beside it, as before)
  const sp = slider({ label: { text: 'chart window', hidden: true }, min: 0, max: 1, value: sliderOf(feed.span()), readout: 'none',
    valuetext: (x) => spanText(spanOf(x)), attrs: { id: 'span' }, onInput: (x) => feed.setSpan(spanOf(x)) });
  const span = sp.range;
  const spanOut = el('output', { id: 'span-out' }, spanText(feed.span()));
  feed.onSpan((s) => put(spanOut, spanText(s)));

  const line = (label, ...c) => el('div', { class: 'vline' }, el('b', {}, label), ...c);
  const reset = button('Reset layout', () => onReset(), { shape: 'pill', title: 'put every panel back where it started' });
  const pop = el('div', { class: 'sys showpop viewpop', id: POP, hidden: '' },
    line('Parts', ...show),
    line('Look', look.root, reset),
    line('Charts', span, spanOut),
    el('details', { class: 'help' }, el('summary', {}, 'Help: mouse, keys, Disturb'), ...helpNodes()));
  const disclose = toggle({ label: 'View ▾', state: 'expanded', controls: POP, shape: 'pill', title: 'what the view draws, the look, the charts, help',
    onChange: (on) => open(on) });
  const open = (on) => {
    pop.hidden = !on;
    disclose.set(on);
    if (!on)
      return;
    const r = disclose.root.getBoundingClientRect();
    setVar(pop, '--view-r', `${Math.max(8, window.innerWidth - r.right)}px`);
    setVar(pop, '--view-y', `${r.bottom + 8}px`);
  };
  document.addEventListener('pointerdown', (e) => {
    if (!pop.hidden && !pop.contains(/** @type {Node} */ (e.target)) && !disclose.root.contains(/** @type {Node} */ (e.target)))
    open(false);
  });
  onEscape(() => {
    open(false);
    return false;
  }, ESC.dismiss);
  return { button: disclose.root, pop };
}
