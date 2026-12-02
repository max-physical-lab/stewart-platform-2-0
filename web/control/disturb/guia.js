// The Disturb dock: the kind row (Hit | Hold | Sine | Wind), Lift, the click's direction (the ball and the table) or the
// twist's sign (the rim); then seven labelled pictograms that light the surface each gesture acts on and, while the hand
// works, show the live number as their badge (a frequency while wiggling, the cue of the loop; the impulse and its share
// of the cap while charging); then copy the last load as a command, and "more" (the card). End loads is in the card's
// head (card.js), so it shows with the dock closed. In Move the dock is inert and says so; paused, the hands are off and
// it says Resume to disturb (the tools stay on).
import { setVar } from '../style.js';
import { GESTURES, SURFACE, activeOf, icon } from './gicons.js';
import { DIRS, KINDS, axisWord } from './gmodel.js';
import { button, el, lockNode, num, put, seg, svgFrom, tag, toggle } from '../ui.js';
import { sigText } from '../units.js';
import { reasonLine } from '../notice/index.js';

const NAME = { hit: 'Click', push: 'Push', twist: 'Rim', wind: 'Ball', shake: 'Table', weight: 'Weight', loop: 'Loop' }; // the short labels
const TIP = { hit: 'Press on the plate: a click hits, its ring fills to the cap', push: 'Drag on the plate: a push along the drag',
  twist: 'Press on the rim: a twist (± sets its sign)', wind: 'Press on the ball: a kick or a drag, along the drag',
  shake: 'Press on the table: a jolt or a slide', weight: 'Drag onto the plate to set a weight down (± its mass)',
  loop: 'A wiggle of the hand: looped at its own frequency (Sine)' };
// a gesture's badge: its frequency (a loop, a sine's sweep), its charge, or its level (the dash when the level is not finite)
export const fmt = (s) => (s.f1 ? `${num(s.f, 1)}→${num(s.f1, 1)}Hz` : s.f ? `${num(s.f, 1)}Hz` : s.phase === 'charge' ? `${s.J} ${s.unit}` : s.level === undefined ? '' : sigText(s.level, 2));

// a face: the pictogram and its caption (a node: the kit's button label takes one)
const face = (svgMarkup, name, ...more) => el('span', { class: 'g-face' }, svgMarkup, el('span', { class: 'g-name' }, name), ...more);

// ctx: {win, router (pointer.js), busy() (a press is live), hover(surface | null), copy(), copyable (is there a load yet),
// weight(el) -> {dispose}, state() -> the view's {kind, lift, dir, twist}, set(patch) (the view's)}
export function mountDock(ctx) {
  const root = el('div', { class: 'gui gui-a-dock' });
  const note = reasonLine(); note.root.classList.add('g-note');
  // the kinds: one seg. A press asks the model (ctx.set); the seg shows what the model holds, so a refused press is re-set to it
  const kinds = seg({ options: KINDS.map(([k, label]) => ({ id: k, label, title: `${label}: ${KIND_TIP[k]}`, attrs: { 'aria-label': `Kind ${label}` }, refire: true })),
    value: ctx.state().kind ?? null, onChange: (k) => { ctx.set({ kind: k }); kinds.set(ctx.state().kind ?? null); }, size: 'sm', label: 'Kind' });
  // Lift is pressed or not (the model's); the two others name their value on the button (sync paints it)
  const lift = toggle({ label: 'Lift', variant: 'quiet', title: 'the drag’s vertical is height (z), on the plate and the ball',
    attrs: { 'aria-label': 'Lift: drag up is height' }, onChange: () => { ctx.set({ lift: !ctx.state().lift }); lift.set(!!ctx.state().lift); } });
  // their names start with the visible text (sync repaints both): the label in the name (WCAG 2.5.3)
  const dirBtn = button('Dir', () => ctx.set({ dir: (ctx.state().dir + 1) % DIRS.length }), { variant: 'quiet',
    title: 'the direction of a click on the ball or the table, with no drag (the arrow shows it)', attrs: { 'aria-label': 'Dir: click direction' } });
  const twistBtn = button('↻ twist', () => ctx.set({ twist: -ctx.state().twist }), { variant: 'quiet',
    title: 'the sign of a click on the rim', attrs: { 'aria-label': '↻ twist: sign' } });
  const mods = el('div', { class: 'g-mods' }, lift.root, dirBtn, twistBtn);
  root.append(note.root, kinds.root, mods);
  // the tiles' group holds the tiles only; the ± row (web/control/disturb/gweight.js) goes in the .g-tiles wrapper, over the spare cell
  const tiles = el('div', { class: 'g-tiles' });

  // the gestures: one seg of tiles (the page's class tiles, the .g-ic look). Its press is not a choice: onChange puts back what
  // the model shows (lastOn), so a tile is lit only by the live gesture (sync). Its badge is the live number.
  const badges = {};
  let lastOn = null;
  const grid = seg({ label: 'Gestures', attrs: { class: 'tiles' }, value: null, onChange: () => grid.set(lastOn),
    options: GESTURES.map((g) => ({ id: g, title: TIP[g], attrs: { class: 'g-ic', 'aria-label': `${NAME[g]}: ${TIP[g]}` },
      label: face(svgFrom(icon(g, 26)), NAME[g], badges[g] = el('span', { class: 'g-badge' })) })) });
  tag(grid.root, 'sim.stream', 'disturb.stream'); // a press-and-drag streams the load (gesture.js)
  // the surface the dock itself lit (null: none). A locked tile takes no hover (its pointer-events are on, so it hears the pointer)
  let hovered = null;
  for (const g of GESTURES) {
    const c = grid.button(g);
    c.addEventListener('pointerenter', () => {
      if (ctx.busy() || locked()) return; // not while a press has the surface lit, nor for a gesture that cannot fire
      hovered = SURFACE[g];
      ctx.hover(hovered);
    });
    // `hovered` always drops (a left tile owns no hover); only the hud's hover(null) waits for a press. Unlocking while the pointer
    // rests on a tile does not re-light it until the pointer re-enters (accepted).
    c.addEventListener('pointerleave', () => { hovered = null; if (!ctx.busy()) ctx.hover(null); });
  }
  tiles.append(grid.root);
  root.append(tiles);

  const tools = el('div', { class: 'g-tools' });
  const tool = (name, label, title, fn) => {
    const b = button(face(svgFrom(icon(name, 20)), label), () => fn(b), { variant: 'quiet', title, attrs: { class: 'g-tool', 'aria-label': label } });
    tools.append(b);
    return b;
  };
  const copy = tool('copy', 'Copy', 'copy the last load as a command', ctx.copy);
  copy.classList.toggle('na', !ctx.copyable);
  const more = toggle({ label: face(svgFrom(icon('more', 20)), 'More'), variant: 'quiet', title: 'the card: fields, where, responses and charts',
    attrs: { class: 'g-tool', 'aria-label': 'More' }, onChange: () => {
      const open = ctx.win.root.classList.toggle('open');
      more.set(open);
      setVar(ctx.win.root, '--win-w', dockPx(ctx.win.root)); // the card's width when open, the content's when closed
    } });
  tools.append(more.root);
  root.append(tools);

  const weight = ctx.weight(grid.button('weight'), tiles);
  ctx.win.root.classList.add('gui-a');
  setVar(ctx.win.root, '--win-w', dockPx(ctx.win.root));
  ctx.win.root.querySelector('.body').prepend(root);

  let paused = false, toolNow = 'disturb';
  // the dock's own lock (the one predicate: gate() locks by it, and a tile takes no hover while it holds)
  const locked = () => toolNow === 'move' || paused;
  // the dock's own enabling: Move and paused each say why, the kind row and the gestures take no press then
  function gate() {
    const move = toolNow === 'move', off = locked();
    const why = move ? 'Pick ✋ Disturb to use the hands' : paused ? 'Resume to disturb' : null;
    if (off && hovered !== null) { hovered = null; ctx.hover(null); } // a surface lit before the lock is cleared
    root.classList.toggle('inert', move);
    root.classList.toggle('paused', paused && !move);
    kinds.lock(why); // the kinds wait with the reason as their title (seg's lock)
    lift.lock(why);
    lockNode(dirBtn, why);
    lockNode(twistBtn, why);
    grid.lock(why);
    weight.lock(why); // the ± kg keys: the same reason as the grid (gweight.js)
    note.set(why);
    note.root.hidden = !off;
  }
  ctx.router.onTool((t) => { toolNow = t; gate(); });

  return {
    copyable: (has) => copy.classList.toggle('na', !has),
    paused(on) { paused = on; gate(); },
    // the view's state (kind, Lift, direction, twist) and the live gesture state (gesture.js `ui`)
    sync(s, st) {
      kinds.set(st.kind ?? null);
      lift.set(!!st.lift);
      const dir = `Dir ${axisWord(DIRS[st.dir])}`, twist = st.twist > 0 ? '↻ twist' : '↺ twist';
      put(dirBtn, dir);
      dirBtn.setAttribute('aria-label', `${dir}: click direction`);
      put(twistBtn, twist);
      twistBtn.setAttribute('aria-label', `${twist}: sign`);
      const on = activeOf(s);
      lastOn = on;
      grid.set(on);
      for (const g of GESTURES) {
        grid.button(g).classList.toggle('cue', g === 'loop' && s?.phase === 'drag' && !!s.f);
        put(badges[g], g === on && s ? fmt(s) : '');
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
