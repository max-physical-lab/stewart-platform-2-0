// The Disturb dock: the kind row (Hit | Hold | Sine | Wind), Lift, the click's direction (the ball and the table) or the
// twist's sign (the rim); then seven labelled pictograms that light the surface each gesture acts on and, while the hand
// works, show the live number as their badge (a frequency while wiggling, the cue of the loop; the impulse and its share
// of the cap while charging); then copy the last load as a command, and "more" (the card). End loads is in the card's
// head (card.js), so it shows with the dock closed. In Move the dock is inert and says so; paused, the hands are off and
// it says Resume to disturb (the tools stay on).
import { GESTURES, SURFACE, activeOf, icon } from './gicons.js';
import { DIRS, KINDS, axisWord } from './gmodel.js';
import { tag } from '../ui.js';

const NAME = { hit: 'Click', push: 'Drag', twist: 'Rim', wind: 'Ball', shake: 'Table', weight: 'Weight', loop: 'Loop' }; // the short labels
const TIP = { hit: 'Press on the plate: a click hits, its ring fills to the cap', push: 'Drag on the plate: a push along the drag',
  twist: 'Press on the rim: a twist (± sets its sign)', wind: 'Press on the ball: a kick or a drag, along the drag',
  shake: 'Press on the table: a jolt or a slide', weight: 'Drag onto the plate to set a weight down (± its mass)',
  loop: 'A wiggle of the hand: looped at its own frequency (Sine)' };
const fmt = (s) => (s.f1 ? `${s.f.toFixed(1)}→${s.f1.toFixed(1)}Hz` : s.f ? `${s.f.toFixed(1)}Hz` : s.phase === 'charge' ? `${s.J} ${s.unit}` : s.level === undefined ? '' : `${+s.level.toPrecision(2)}`);
// the DOM's properties where they are one; any other key (aria-label, role…) is an attribute: Object.assign would only
// add a JS expando for a hyphenated key, and no reader (or selector) would see it
const PROPS = new Set(['type', 'title', 'hidden', 'textContent']);
const make = (tag, cls, attrs = {}, html = '') => {
  const node = Object.assign(document.createElement(tag), { className: cls, innerHTML: html });
  for (const [k, v] of Object.entries(attrs)) { if (PROPS.has(k)) node[k] = v; else node.setAttribute(k, String(v)); }
  return node;
};

// ctx: {win, router (pointer.js), busy() (a press is live), hover(surface | null), copy(), copyable (is there a load yet),
// weight(el) -> {dispose}, state() -> the view's {kind, lift, dir, twist}, set(patch) (the view's)}
export function mountDock(ctx) {
  const root = make('div', 'gui gui-a-dock');
  const note = make('div', 'g-note', { hidden: true });
  const kindRow = make('div', 'g-seg', { role: 'radiogroup', 'aria-label': 'Kind' });
  const kindBtns = Object.fromEntries(KINDS.map(([k, label]) => {
    const b = make('button', 'g-kind', { type: 'button', textContent: label, title: `${label}: ${KIND_TIP[k]}`, 'aria-label': `Kind ${label}` });
    b.addEventListener('click', () => ctx.set({ kind: k }));
    kindRow.append(b);
    return [k, b];
  }));
  const mods = make('div', 'g-mods');
  const lift = make('button', 'g-mod', { type: 'button', textContent: 'Lift', title: 'the drag’s vertical is height (z), on the plate and the ball', 'aria-label': 'Lift: drag up is height' });
  lift.addEventListener('click', () => ctx.set({ lift: !ctx.state().lift }));
  const dirBtn = make('button', 'g-mod', { type: 'button', title: 'the direction of a click on the ball or the table, with no drag (the arrow shows it)', 'aria-label': 'Click direction' });
  dirBtn.addEventListener('click', () => ctx.set({ dir: (ctx.state().dir + 1) % DIRS.length }));
  const twistBtn = make('button', 'g-mod', { type: 'button', title: 'the sign of a click on the rim', 'aria-label': 'Twist sign' });
  twistBtn.addEventListener('click', () => ctx.set({ twist: -ctx.state().twist }));
  mods.append(lift, dirBtn, twistBtn);
  root.append(note, kindRow, mods);

  const cells = {};
  const grid = tag(make('div', 'g-grid'), 'sim.stream', 'disturb.stream'); // a press-and-drag streams the load (gesture.js)
  for (const g of GESTURES) {
    const c = make('button', 'g-ic', { type: 'button', title: TIP[g], 'aria-label': `${NAME[g]}: ${TIP[g]}` }, `${icon(g, 26)}<span class="g-name">${NAME[g]}</span><span class="g-badge"></span>`);
    c.addEventListener('pointerenter', () => { if (!ctx.busy()) ctx.hover(SURFACE[g]); }); // not while a press has the surface lit
    c.addEventListener('pointerleave', () => { if (!ctx.busy()) ctx.hover(null); });
    grid.append(c);
    cells[g] = c;
  }
  root.append(grid);

  const tools = make('div', 'g-tools');
  const tool = (name, label, title, fn) => {
    const b = make('button', 'g-ic g-tool', { type: 'button', title, 'aria-label': label }, `${icon(name, 20)}<span class="g-name">${label}</span>`);
    b.addEventListener('click', () => fn(b));
    tools.append(b);
    return b;
  };
  const copy = tool('copy', 'Copy', 'copy the last load as a command', ctx.copy);
  copy.classList.toggle('na', !ctx.copyable);
  tool('more', 'More', 'the card: fields, where, responses and charts', (b) => {
    const open = ctx.win.root.classList.toggle('open');
    b.classList.toggle('toggled', open);
    ctx.win.root.style.width = dockPx(ctx.win.root); // the card's width when open, the content's when closed
  });
  root.append(tools);

  const weight = ctx.weight(cells.weight);
  ctx.win.root.classList.add('gui-a');
  ctx.win.root.style.width = dockPx(ctx.win.root);
  ctx.win.root.querySelector('.body').prepend(root);

  let paused = false, toolNow = 'disturb';
  // the dock's own enabling: Move and paused each say why, the kind row and the gestures take no press then
  function gate() {
    const off = toolNow === 'move' || paused;
    root.classList.toggle('inert', toolNow === 'move');
    root.classList.toggle('paused', paused && toolNow !== 'move');
    for (const b of [...kindRow.children, ...mods.children, ...grid.children]) b.disabled = off;
    note.hidden = !off;
    note.textContent = toolNow === 'move' ? 'Pick ✋ Disturb to use the hands' : paused ? 'Resume to disturb' : '';
  }
  ctx.router.onTool((t) => { toolNow = t; gate(); });

  return {
    copyable: (has) => copy.classList.toggle('na', !has),
    paused(on) { paused = on; gate(); },
    // the view's state (kind, Lift, direction, twist) and the live gesture state (gesture.js `ui`)
    sync(s, st) {
      for (const [k, b] of Object.entries(kindBtns)) { const on = st.kind === k; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); }
      lift.classList.toggle('on', !!st.lift);
      lift.setAttribute('aria-pressed', String(!!st.lift));
      dirBtn.textContent = `Dir ${axisWord(DIRS[st.dir])}`;
      twistBtn.textContent = st.twist > 0 ? '↻ twist' : '↺ twist';
      const on = activeOf(s);
      for (const g of GESTURES) {
        cells[g].classList.toggle('on', g === on);
        cells[g].classList.toggle('cue', g === 'loop' && s?.phase === 'drag' && !!s.f);
        cells[g].querySelector('.g-badge').textContent = g === on && s ? fmt(s) : '';
      }
    },
    weight, // {cancel, dispose}: gweight.js (its element is the weight cell)
  };
}
// the dock's width: open, the card's (300 px); closed, its content's own (max-content: the head's End loads and the pictograms)
export const DOCK_OPEN = '300px';
export const dockPx = (root) => (root.classList.contains('open') ? DOCK_OPEN : 'max-content');
const KIND_TIP = { hit: 'a click is an impulse; a drag pushes while held', hold: 'a drag stays after release (until its ✕)',
  sine: 'a wiggle is looped at its own frequency', wind: 'a drag sends a gust on release' };
