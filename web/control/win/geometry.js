// Where the control page's windows go (web/control/win/desk.js): pure, no DOM. Boxes
// are {x, y, w, h} in CSS px from the window's top left; the view is
// {w, h}, the browser window.
//
// - snap: with Shift held while dragging, a window takes the nearest of the
//   view's edges (a margin M in) and the other windows' edges (beside one
//   with a gap G, or edge on edge) within SNAP px, per axis; another window
//   counts on an axis only if it is within NEAR px on the other one;
// - anchor: a window is kept by its nearest corner (left or right, top or
//   bottom, and how far from those edges), so a resized view keeps every
//   window by the edges it sits against;
// - a size step (−/+) keeps the corner nearest the view's edges where it is:
//   the window grows away from them;
// - nothing is lost: at least KEEP px of a window stay inside the view, and one
//   that fits keeps its bottom M px above the view's bottom;
export const M = 12; // px: the view's margin
export const G = 10; // px: the gap between two windows side by side
export const SNAP = 14; // px: how near an edge has to be to take the window
const NEAR = 48; // px: how near on the other axis another window has to be to count
export const KEEP = 80; // px of a window always in the view
export const TOP = 56; // px: the top boundary of a view that does not say (the desk measures it: view.top, under the top bar)
// the top boundary of a view: its measured top (what hangs under the top bar, and G below it), else TOP
export const topOf = (view) => view.top ?? TOP;
// the bottom boundary: its measured bottom (above a strip of tiles, web/control/win/strip.js), else M above the view's bottom
export const bottomOf = (view) => view.bottom ?? view.h - M;

// One axis: the window at v, len long, in [lo, hi], beside the others ({a, b}:
// their extent on this axis; along(o): near enough on the other axis).
// -> {v: where it goes, at: where the guide is} | null (nothing within SNAP)
function snapAxis(v, len, lo, hi, others, along = (..._a) => true) {
  const c = [{ v: lo + M, at: lo + M }, { v: hi - M - len, at: hi - M }];
  for (const o of others) {
    if (!along(o))
      continue;
    c.push({ v: o.b + G, at: o.b + G / 2 }, { v: o.a - G - len, at: o.a - G / 2 }, // beside it
      { v: o.a, at: o.a }, { v: o.b - len, at: o.b }); // edges aligned
  }
  let best = null;
  for (const k of c)
    if (Math.abs(k.v - v) <= SNAP && (!best || Math.abs(k.v - v) < Math.abs(best.v - v)))
    best = k;
  return best;
}

// The box b snapped to the view and the other boxes: {x, y, gx, gy} (gx, gy:
// the guides' positions, null where that axis did not snap). x is settled
// first; y is judged against where x went.
export function snap(b, others, view) {
  const sx = snapAxis(b.x, b.w, 0, view.w, others.map((o) => ({ a: o.x, b: o.x + o.w, o })),
    ({ o }) => b.y < o.y + o.h + NEAR && b.y + b.h > o.y - NEAR);
  const x = sx ? sx.v : b.x;
  const sy = snapAxis(b.y, b.h, topOf(view) - M, bottomOf(view) + M, others.map((o) => ({ a: o.y, b: o.y + o.h, o })),
    ({ o }) => x < o.x + o.w + NEAR && x + b.w > o.x - NEAR);
  return { x, y: sy ? sy.v : b.y, gx: sx ? sx.at : null, gy: sy ? sy.at : null };
}

// [x, y] moved just enough that KEEP px of the box stay in view, and (when it
// fits: h + M <= view height) its bottom M px above the view's bottom; its top never
// above the view (the title is what moves it).
export function keep(x, y, w, h, view) {
  const low = h <= bottomOf(view) - topOf(view) ? bottomOf(view) - h : view.h - 30;
  return [Math.round(Math.max(M - w + KEEP, Math.min(view.w - KEEP, x))),
    Math.round(Math.max(topOf(view), Math.min(low, y)))]; // never under the top bar (the view's top)
}

// The box's anchor: its nearest corner {h: 'l' | 'r', x, v: 't' | 'b', y}, x and
// y measured from those edges.
export function anchorOf(b, view) {
  const right = b.x + b.w / 2 > view.w / 2, bottom = b.y + b.h / 2 > view.h / 2;
  return { h: right ? 'r' : 'l', x: right ? view.w - (b.x + b.w) : b.x,
    v: bottom ? 'b' : 't', y: bottom ? view.h - (b.y + b.h) : b.y };
}

// Where a box w × h with anchor a goes in this view: [x, y] (kept in view).
export function fromAnchor(a, w, h, view) {
  return keep(a.h === 'r' ? view.w - a.x - w : a.x, a.v === 'b' ? view.h - a.y - h : a.y, w, h, view);
}

// A size step: the box was b, is now w × h; [x, y] keeping its corner
// nearest the view's edges in place.
export function stepped(b, w, h, view) {
  const right = b.x + b.w / 2 > view.w / 2, bottom = b.y + b.h / 2 > view.h / 2;
  return keep(right ? b.x + b.w - w : b.x, bottom ? b.y + b.h - h : b.y, w, h, view);
}

// Boxes stacked from top down one column; a box that does not fit under the
// column's last (its bottom M px above the view's) goes to the next column,
// beside it: right of the left ones (side 'l'), left of the right ones ('r').
// out[id] = {x, y}; -> the column's far edge (the right edge of the left
// columns, the left edge of the right ones).
// A box never goes over a fixed card (view.fixed: the console, the switcher): it is put under it.
function stack(view, list, top, side, out) {
  let edge = side === 'l' ? M : view.w - M, y = top, cw = 0; // the column's edge (left | right), its next y, its widest
  const xOf = (b) => (side === 'l' ? edge : edge - b.w);
  const under = (b, y0) => { // y0 moved down past every fixed box the box at (xOf(b), y0) would cover
    let at = y0;
    for (let moved = true; moved;) {
      moved = false;
      for (const f of view.fixed ?? []) {
        const x = xOf(b);
        if (x < f.x + f.w && x + b.w > f.x && at < f.y + f.h && at + b.h > f.y) {
          at = f.y + f.h + G;
          moved = true;
        }
      }
    }
    return at;
  };
  for (const b of list) {
    const need = Math.min(b.h, b.min ?? b.h), lo = { ...b, h: need }; // b.min: a window whose body scrolls fits where its least does
    let at = under(lo, y);
    if (y > top && at + need > bottomOf(view)) {
      edge = side === 'l' ? edge + cw + G : edge - cw - G;
      y = top;
      cw = 0;
      at = under(lo, y);
    }
    const h = Math.max(need, Math.min(b.h, bottomOf(view) - at)); // squeezed into the room left (out h: the height it gets)
    out[b.id] = { x: xOf(b), y: at, ...(h < b.h ? { h } : {}) };
    y = at + h + G;
    cw = Math.max(cw, b.w);
  }
  return side === 'l' ? edge + cw : edge - cw;
}

// The default layout, from what each shown window measures ({id, w, h}): the
// left columns (controls) and the right ones (instruments) stacked from `top`
// (under the top bar), the bottom row left to right from the left columns'
// edge, its last window (`fill`) as wide as the room left (at most its own
// width, at least `min`: a view too narrow for it overlaps). -> {id: {x, y,
// w?}} (w: a width the layout set)
export function defaults(view, { left = [], right = [], bottom = [], fill = null, min = 200, top = TOP }) {
  const out = {};
  stack(view, left, top, 'l', out);
  stack(view, right, Math.max(top, view.rtop ?? top), 'r', out); // the right columns: under the console (desk.js view rtop)
  // the bottom row runs from the left columns' edge to the right columns' edge, over the columns that reach its top
  // (a column that ends above the row leaves its room to the row)
  const rowTop = bottomOf(view) - Math.max(0, ...bottom.map((b) => b.h));
  const reach = (list) => list.filter((b) => out[b.id].y + (out[b.id].h ?? b.h) > rowTop);
  let x = Math.max(M, ...reach(left).map((b) => out[b.id].x + b.w + G));
  const rLeft = Math.min(view.w - M, ...reach(right).map((b) => out[b.id].x - G)); // the bottom row's room ends here
  for (const b of bottom) {
    let w = b.w;
    if (b.id === fill) {
      w = Math.max(min, Math.min(b.w, rLeft - x));
      out[b.id] = { x, y: bottomOf(view) - b.h, w };
    } else
      out[b.id] = { x, y: bottomOf(view) - b.h };
    x += w + G;
  }
  return out;
}
