// The Disturb dock: the three actions as labelled pictograms (Drag, Rotate, Hit), the one picked lit; while the hand works, the
// live number is the badge of the pictogram (the impulse while charging a hit); then "More" (the card: cap, responses, charts). In
// Move the dock is inert and says so; paused, the hands are off and it says Resume to disturb (the tools stay on).
import { setVar } from 'hwc/control/style.js';
import { icon } from './gicons.js';
import { ACTIONS } from './gmodel.js';
import { el, put, seg, svgFrom, tag, toggle } from 'hwc/control/ui.js';
import { reasonLine } from 'hwc/control/notice/index.js';

const TIP = { drag: 'Press and drag on the plate or the ball: a force along your hand, while you hold it',
  rotate: 'Press on the plate and sweep around its centre: a torque, while you hold it',
  hit: 'Press on the plate or the ball: a hit, its ring fills to the cap on release' };

// a face: the pictogram and its caption (a node: the kit's button label takes one)
const face = (svgMarkup, name, ...more) => el('span', { class: 'g-face' }, svgMarkup, el('span', { class: 'g-name' }, name), ...more);

// ctx: {win, router (pointer.js), state() -> the view's {action}, set(patch) (the view's)}
export function mountDock(ctx) {
  const root = el('div', { class: 'gui gui-a-dock' });
  const note = reasonLine();
  note.root.classList.add('g-note');
  root.append(note.root);
  // the actions: one seg of tiles (the page's class tiles, the .g-ic look). A press asks the model (ctx.set); the seg shows what the model holds
  const badges = new Map(), badge = (a) => {
    const b = el('span', { class: 'g-badge' });
    badges.set(a, b);
    return b;
  };
  const grid = seg({ label: 'Action', attrs: { class: 'tiles' }, value: ctx.state().action, size: 'sm',
    onChange: (a) => {
      ctx.set({ action: a });
      grid.set(ctx.state().action);
    },
    options: ACTIONS.map(([a, name]) => ({ id: a, title: TIP[a], attrs: { class: 'g-ic', 'aria-label': `${name}: ${TIP[a]}` },
      label: face(svgFrom(icon(a, 26)), name, badge(a)) })) });
  tag(grid.root, 'sim.stream', 'disturb.stream'); // a press-and-drag streams the load (gesture.js)
  root.append(tag(el('div', { class: 'g-tiles' }, grid.root), 'sim.disturb', 'disturb.add')); // and a hit, or the start of a stream, is one disturbance

  const more = toggle({ label: face(svgFrom(icon('more', 20)), 'More'), variant: 'quiet', title: 'the card: cap, responses and charts',
    attrs: { class: 'g-tool', 'aria-label': 'More' }, onChange: () => {
      const open = ctx.win.root.classList.toggle('open');
      more.set(open);
      setVar(ctx.win.root, '--win-w', dockPx(ctx.win.root)); // the card's width when open, the content's when closed
    } });
  root.append(el('div', { class: 'g-tools' }, more.root));
  ctx.win.root.classList.add('gui-a');
  setVar(ctx.win.root, '--win-w', dockPx(ctx.win.root));
  ctx.win.root.querySelector('.body').prepend(root);

  let paused = false, toolNow = 'disturb';
  // the dock's own enabling: Move and paused each say why, and the actions take no press then
  function gate() {
    const move = toolNow === 'move', off = move || paused;
    const why = move ? 'Pick ✋ Disturb to use the hands' : paused ? 'Resume to disturb' : null;
    root.classList.toggle('inert', move);
    root.classList.toggle('paused', paused && !move);
    grid.lock(why); // the actions wait with the reason as their title (seg's lock)
    note.set(why);
    note.root.hidden = !off;
  }
  ctx.router.onTool((t) => {
    toolNow = t;
    gate();
  });

  return {
    paused(on) {
      paused = on;
      gate();
    },
    // the view's action and the live gesture state (gesture.js `ui`)
    sync(s, st) {
      grid.set(st.action);
      for (const [a] of ACTIONS)
        put(badges.get(a), a === st.action && s?.phase === 'charge' ? `${s.J} ${s.unit}` : '');
    },
  };
}
// the dock's width: open, the card's (300 px); closed, its content's own (max-content: the head and the pictograms)
export const DOCK_OPEN = '300px';
export const dockPx = (root) => (root.classList.contains('open') ? DOCK_OPEN : 'max-content');
