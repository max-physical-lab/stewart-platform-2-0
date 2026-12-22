// the layout's planners (web/control/win/desk.js calls them): the plan's boxes (lay, boxesOf), the
// window stepped down to fit (shrinkable, fit), the overlap clearing (resolve) and the strip's tiles (placeTiles). None holds state: each
// takes a ctx from desk.js {wins, shown(), cur(), view(), tiles(), saved(), fixed(), setSize(w, s), place(w, x, y), save()} and reads the
// desk's value through it. arrange itself (the relayout queue, the missed pass) stays in desk.js: it writes that state.
import { setVar } from '../style.js';
import { aside, clashes, clear } from './layout.js';
import { defaults, fromAnchor } from './geometry.js';
import { layoutOf } from '../window/registry.js';

export const box = (e) => {
  const r = e.getBoundingClientRect();
  return { x: r.left, y: r.top, w: r.width, h: r.height };
};
// a window's own height: a squeezed one's too (its body scrolls: what it would be given room)
const tall = (w) => {
  const h = box(w.root).h;
  return w.root.style.maxHeight ? h - w.body.clientHeight + w.body.scrollHeight : h;
};
// a window's smallest size the desk fits it to: its plan min, else 'c' for the shrink list, else its summary 's' (never folded to 'c')
export const floor = (ctx, w) => {
  const m = ctx.cur().min(w.id);
  return Math.max(1, m ? w.sizes.indexOf(m) : 1);
};

// the boxes the shown windows get: a saved one where its anchor puts it, else where the plan has it
function boxesOf(ctx, at) {
  return ctx.shown().map((w) => {
    const b = box(w.root), a = ctx.saved()?.[w.id]?.a, p = at[w.id];
    const [x, y] = a ? fromAnchor(a, b.w, b.h, ctx.view()) : [p?.x ?? 120, p?.y ?? 120];
    return { id: w.id, x, y, w: a ? b.w : (p?.w ?? b.w), h: a ? b.h : (p?.h ?? tall(w)), saved: !!a };
  });
}

// the next window to step down: the shrink list first, then the columns from the bottom up; only the unsaved (the user's sizes stand)
export function shrinkable(ctx) {
  const c = ctx.cur();
  for (const id of [...c.shrink, ...[...c.left, ...c.right].reverse()]) {
    const w = ctx.wins.get(id);
    if (w && !w.root.hidden && !ctx.saved()?.[id] && w.sizes.indexOf(w.size) > floor(ctx, w))
      return w;
  }
  return null;
}

// the plan's default layout of the shown windows at their current sizes (a fill window's width the layout set)
// (a shown window the plan does not list joins an edge column too: a card the left, a panel the right; nothing floats mid-view)
export function lay(ctx, top) {
  const c = ctx.cur(), m = (ids) => ids.map((id) => ctx.wins.get(id)).filter((w) => w && !w.root.hidden)
    .map((w) => ({ id: w.id, w: w.id === c.fill && w.size !== 'c' ? w.widths[w.size] : box(w.root).w, h: tall(w), min: layoutOf(w.id)?.squeeze }));
  const listed = new Set([...c.left, ...c.right, ...c.bottom]), rest = (k) => ctx.shown().filter((w) => !listed.has(w.id) && w.kind === k).map((w) => w.id);
  return defaults(ctx.view(), { left: m([...c.left, ...rest('card')]), right: m([...c.right, ...rest('panel')]), bottom: m(c.bottom), fill: c.fill, top });
}

// the plan does not fit the view (a column too tall, two windows over each other): unsaved windows step down, one size at a time,
// until it fits or none can
// minimise: only a laid-out-again view (resize: the page's ready, a resize, a window shown) minimises; a grow the desk cannot clear stays
// refused (desk.js step), it does not minimise others to make room
export function fit(ctx, top, minimise = false) {
  for (let n = 0; n < 40 && clashes([...boxesOf(ctx, lay(ctx, top)), ...ctx.fixed()], ctx.view()); n++) {
    const w = shrinkable(ctx);
    if (!w)
      break;
    ctx.setSize(w, w.sizes[w.sizes.indexOf(w.size) - 1]);
  }
  // still over each other at the smallest sizes (a column too tall for a short view): the unsaved windows the plan lists last are
  // minimised to their title ('c'), one at a time until clear; ⤢ on the title brings one back, and step() says when there is no room
  if (!minimise)
    return;
  const c = ctx.cur();
  for (const id of [...c.left, ...c.right, ...c.bottom].reverse()) {
    if (!clashes([...boxesOf(ctx, lay(ctx, top)), ...ctx.fixed()], ctx.view()))
      return;
    const w = ctx.wins.get(id);
    if (w && !w.root.hidden && !ctx.saved()?.[id] && w.size !== 'c')
      ctx.setSize(w, 'c');
  }
}

// clears the overlaps (layout.js clear) and saves; pref (a window the user grew) with no clear place: false, nothing moves
export function resolve(ctx, pref = null) {
  const list = [...ctx.shown().map((w) => ({ id: w.id, ...box(w.root), saved: !!ctx.saved()?.[w.id] })), ...ctx.fixed()];
  const { moves, failed } = clear(list, ctx.view(), pref);
  if (failed)
    return false;
  for (const m of moves)
    ctx.place(ctx.wins.get(m.id), m.x, m.y);
  if (moves.length)
    ctx.save();
  return true;
}

// the user's windows, each back at its own place, then the ones a grown window covers moved aside: their saved places stand, so they return
// when it shrinks. The plan's windows are not in the way: resolve moves them after
export function giveWay(ctx) {
  const saved = ctx.saved() ?? {}, view = ctx.view();
  const mine = ctx.shown().filter((w) => saved[w.id]?.a);
  const list = mine.map((w) => {
    const { w: bw, h } = box(w.root), [x, y] = fromAnchor(saved[w.id].a, bw, h, view);
    return { id: w.id, x, y, w: bw, h, over: w.over, pinned: !!layoutOf(w.id)?.safety };
  });
  const moved = new Map(aside(list, ctx.fixed(), view).map((m) => [m.id, m]));
  for (const b of list) {
    const w = ctx.wins.get(b.id), to = moved.get(b.id) ?? b;
    ctx.place(w, to.x, to.y);
    w.anchor = saved[b.id].a;
  }
}

// the strip: each tile where the strip has it (an expanded one, a row above the collapsed)
const putTile = (w, x, y) => {
  setVar(w.root, '--win-x', `${x}px`);
  setVar(w.root, '--win-y', `${y}px`);
};
export function placeTiles(ctx, v) {
  for (const t of ctx.tiles())
    putTile(t, v.strip.at[t.id].x, v.strip.at[t.id].y);
}
