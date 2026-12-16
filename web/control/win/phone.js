// The control page on a phone (hwc/web/look/phone.css; chosen from three directions,
// docs/process 240–245): the 3D view fills the screen, the desk's windows
// (web/control/win/desk.js) live in a bottom sheet — a grabber, three detents (peek, half,
// most: web/control/win/sheet.js), and Control | Monitor choosing which windows it holds —
// and the view is framed in what the sheet leaves (hwc/web/operator/camera.js frameIn). The top
// bar keeps one row: the modes, Pause (pause.js) and ⋯, which opens the rest
// (SIM, VIEW, WINDOW, help) over the view. On its side the sheet is a column
// on the right, the view left of it. Where the sheet was and which half it
// showed are remembered in this browser (a convenience: it works without).
// Not a phone: nothing here applies, the desk is as it was.
import { setVar } from '../style.js';
import { phoneGroups, PLAN } from '../plan.js';
import { ESC, onEscape } from '../pointer.js';
import { store } from 'hwc/ui/dom.js';
import { el, seg, toggle } from '../ui.js';
import { cover, detents, dragged, settle } from './sheet.js';

// the phone breakpoints: 640 px wide (hwc/web/look/topbar.css, components.css) and 520 px tall, on its side; the same numbers
// as the tokens' breakpoints (hwc/web/look/tokens.css) when those are on main; keep the three in step
export const PHONE = '(max-width: 640px), (max-height: 520px)'; // portrait, or a phone on its side

// which windows (win-<id>) each half of the sheet holds, in the order shown: the desk's plan's (plan.js)
const GROUPS = phoneGroups(PLAN);
const KEY = 'stewart.phone';

// desk: the desk's root (.desk); bar: the top bar's root; onCover(): the
// part of the screen the view has changed (it refits).
export function phoneShell({ desk, bar, onCover }) {
  const mq = window.matchMedia(PHONE), body = document.body;
  const load = () => store.get(KEY) ?? {};
  let { at = 1, tab = 'Control' } = load(); // the detent, the half
  if (!GROUPS[tab])
    tab = 'Control';
  if (![0, 1, 2].includes(at))
    at = 1;
  const keep = () => store.set(KEY, { at, tab });

  // ---- the bar: ⋯ opens the rest over the view (no refit); a tap elsewhere or Escape closes it ----
  // a disclosure (aria-expanded): its look is the kit's; the bar's own open class is what the CSS keys on
  const more = toggle({ label: '⋯', state: 'expanded', shape: 'pill', title: 'more', attrs: { class: 'more', 'aria-label': 'more' },
    onChange: (on) => open(on) });
  const open = (on) => {
    bar.classList.toggle('open', on);
    more.set(on);
  };
  document.addEventListener('pointerdown', (e) => {
    if (!bar.contains(e.target) && !(/** @type {Element} */ (e.target)).closest?.('.showpop'))
    open(false);
  });
  onEscape(() => {
    open(false);
    return false;
  }, ESC.dismiss);
  // a tool picked (the console's Drag | Disturb seg in .tools) shuts the menu. Any other press in the bar (a button of the menu, a range) leaves it as it is
  bar.addEventListener('click', (e) => {
    if (/** @type {Element} */ (e.target).closest?.('.tools button'))
      open(false);
  });

  // ---- Control | Monitor: which windows the sheet holds ----
  // the tabs look (the kit's segbar); a re-press of the chosen half scrolls the sheet to its top (pick)
  const halves = seg({ options: Object.keys(GROUPS).map((k) => ({ id: k, label: k, refire: true })), value: tab, look: 'tabs',
    onChange: (name) => pick(name), label: 'Sheet' });
  function pick(name) {
    tab = name;
    halves.set(name);
    for (const w of desk.querySelectorAll(':scope > .win')) {
      const i = GROUPS[name].indexOf(w.id.slice(4));
      w.classList.toggle('away', i < 0);
      setVar(w, '--win-order', i);
    }
    desk.scrollTop = 0;
    keep();
  }
  const grabber = el('i', { class: 'grabber', title: 'drag, or tap to step its height' });
  const head = el('div', { class: 'sheet-head' }, grabber, halves.root);

  // ---- the sheet's height: a detent, or where a drag of its head has it ----
  const ds = () => detents(window.innerHeight);
  let h = ds()[at], drag = null;
  const put = (x) => {
    h = x;
    setVar(desk, '--sheet', `${x}px`);
    onCover();
  };
  head.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || !mq.matches || window.innerWidth > window.innerHeight)
      return; // on its side: a column
    if (/** @type {Element} */ (e.target).closest('.segbar'))
      return; // a tap on Control | Monitor (a capture would take its click)
    drag = { y: e.clientY, from: h, dy: 0, t: performance.now(), v: 0, tap: e.target === grabber };
    head.setPointerCapture(e.pointerId);
    desk.classList.add('dragging');
  });
  head.addEventListener('pointermove', (e) => {
    if (!drag)
      return;
    const now = performance.now(), dy = drag.y - e.clientY;
    drag.v = (dy - drag.dy) / Math.max(1, now - drag.t); // px/ms, + up: the last move's
    Object.assign(drag, { dy, t: now });
    put(dragged(drag.from, dy, ds()));
  });
  const drop = () => {
    if (!drag)
      return;
    desk.classList.remove('dragging');
    at = settle({ at, h: drag.from + drag.dy, v: drag.v, moved: Math.abs(drag.dy), detents: ds(), tapped: drag.tap });
    drag = null;
    put(ds()[at]);
    keep();
  };
  head.addEventListener('pointerup', drop);
  head.addEventListener('pointercancel', drop);

  function apply() {
    const on = mq.matches;
    body.classList.toggle('phone', on);
    if (!on) {
      head.remove();
      open(false);
      more.root.remove();
      for (const w of desk.querySelectorAll(':scope > .win')) {
        w.classList.remove('away');
        setVar(w, '--win-order', '');
      }
      onCover();
      return;
    }
    desk.prepend(head);
    bar.append(more.root);
    pick(tab);
    put(ds()[at]);
  }
  mq.addEventListener('change', apply);
  window.addEventListener('resize', () => {
    if (mq.matches && !drag)
    put(ds()[at]);
  }); // the detents follow the screen
  apply();

  return {
    // the part of the screen the 3D view has (sheet.js cover), null: not a phone
    cover: () => (mq.matches ? cover({ W: window.innerWidth, H: window.innerHeight, sheet: h,
      barBottom: bar.classList.contains('open') ? 56 : bar.getBoundingClientRect().bottom,
      column: desk.getBoundingClientRect().width }) : null),
  };
}
