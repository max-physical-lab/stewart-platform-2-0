// The control page on a phone (look/phone.css; chosen from three directions,
// docs/process 240–245): the 3D view fills the screen, the desk's windows
// (win/desk.js) live in a bottom sheet — a grabber, three detents (peek, half,
// most: win/sheet.js), and Control | Monitor choosing which windows it holds —
// and the view is framed in what the sheet leaves (camera.js frameIn). The top
// bar keeps one row: the modes, Pause (pause.js) and ⋯, which opens the rest
// (SIM, VIEW, WINDOW, help) over the view. On its side the sheet is a column
// on the right, the view left of it. Where the sheet was and which half it
// showed are remembered in this browser (a convenience: it works without).
// Not a phone: nothing here applies, the desk is as it was.
import { el } from '../ui.js';
import { cover, detents, dragged, settle } from './sheet.js';

// the phone breakpoints: 640 px wide (look/topbar.css, components.css) and 520 px tall, on its side; the same numbers
// as the tokens' breakpoints (look/tokens.css) when those are on main; keep the three in step
export const PHONE = '(max-width: 640px), (max-height: 520px)'; // portrait, or a phone on its side

// which windows (win-<id>) each half of the sheet holds, in the order shown
const GROUPS = { Control: ['power', 'target', 'script', 'collision', 'pitcher', 'return', 'rally', 'disturb'],
  Monitor: ['now', 'time', 'tracking', 'drives', 'ball', 'camera'] };
const KEY = 'stewart.phone';

// desk: the desk's root (.desk); bar: the top bar's root; onCover(): the
// part of the screen the view has changed (it refits).
export function phoneShell({ desk, bar, onCover }) {
  const mq = window.matchMedia(PHONE), body = document.body;
  const load = () => { try { return JSON.parse(localStorage.getItem(KEY)) ?? {}; } catch { return {}; } };
  let { at = 1, tab = 'Control' } = load(); // the detent, the half
  if (!GROUPS[tab]) tab = 'Control';
  if (![0, 1, 2].includes(at)) at = 1;
  const keep = () => { try { localStorage.setItem(KEY, JSON.stringify({ at, tab })); } catch { /* private window */ } };

  // ---- the bar: ⋯ opens the rest over the view (no refit); a tap elsewhere or Escape closes it ----
  const more = el('button', { class: 'opt more', title: 'more', 'aria-label': 'more', 'aria-expanded': 'false' }, '⋯');
  const open = (on) => { bar.classList.toggle('open', on); more.classList.toggle('on', on); more.setAttribute('aria-expanded', String(on)); };
  more.addEventListener('click', () => open(!bar.classList.contains('open')));
  document.addEventListener('pointerdown', (e) => { if (!bar.contains(e.target) && !(/** @type {Element} */ (e.target)).closest?.('.showpop')) open(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') open(false); });
  bar.addEventListener('click', (e) => { if (/** @type {Element} */ (e.target).closest?.('.tool')) open(false); }); // a tool picked: the menu shuts

  // ---- Control | Monitor: which windows the sheet holds ----
  const halves = new Map(Object.keys(GROUPS).map((k) => [k, el('button', { class: 'seg-b', role: 'tab' }, k)]));
  function pick(name) {
    tab = name;
    for (const [k, b] of halves) { b.classList.toggle('on', k === name); b.setAttribute('aria-selected', String(k === name)); }
    for (const w of desk.querySelectorAll(':scope > .win')) {
      const i = GROUPS[name].indexOf(w.id.slice(4));
      w.classList.toggle('away', i < 0);
      w.style.order = i;
    }
    desk.scrollTop = 0;
    keep();
  }
  for (const [k, b] of halves) b.addEventListener('click', () => pick(k));
  const grabber = el('i', { class: 'grabber', title: 'drag, or tap to step its height' });
  const head = el('div', { class: 'sheet-head' }, grabber, el('div', { class: 'segbar', role: 'tablist' }, ...halves.values()));

  // ---- the sheet's height: a detent, or where a drag of its head has it ----
  const ds = () => detents(window.innerHeight);
  let h = ds()[at], drag = null;
  const put = (x) => { h = x; desk.style.setProperty('--sheet', `${x}px`); onCover(); };
  head.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || !mq.matches || window.innerWidth > window.innerHeight) return; // on its side: a column
    if (e.target.closest('.segbar')) return; // a tap on Control | Monitor (a capture would take its click)
    drag = { y: e.clientY, from: h, dy: 0, t: performance.now(), v: 0, tap: e.target === grabber };
    head.setPointerCapture(e.pointerId);
    desk.classList.add('dragging');
  });
  head.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const now = performance.now(), dy = drag.y - e.clientY;
    drag.v = (dy - drag.dy) / Math.max(1, now - drag.t); // px/ms, + up: the last move's
    Object.assign(drag, { dy, t: now });
    put(dragged(drag.from, dy, ds()));
  });
  const drop = () => {
    if (!drag) return;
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
      more.remove();
      for (const w of desk.querySelectorAll(':scope > .win')) { w.classList.remove('away'); w.style.order = ''; }
      onCover();
      return;
    }
    desk.prepend(head);
    bar.append(more);
    pick(tab);
    put(ds()[at]);
  }
  mq.addEventListener('change', apply);
  window.addEventListener('resize', () => { if (mq.matches && !drag) put(ds()[at]); }); // the detents follow the screen
  apply();

  return {
    // the part of the screen the 3D view has (sheet.js cover), null: not a phone
    cover: () => (mq.matches ? cover({ W: window.innerWidth, H: window.innerHeight, sheet: h,
      barBottom: bar.classList.contains('open') ? 56 : bar.getBoundingClientRect().bottom,
      column: desk.getBoundingClientRect().width }) : null),
  };
}
