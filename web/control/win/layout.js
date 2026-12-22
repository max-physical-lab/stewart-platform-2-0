// The desk's layout rules that are pure (no DOM; web/control/win/desk.js does the moving):
// overlaps, whether a layout is clear, the nearest free place for a box, and
// which windows move to clear the overlaps. Boxes are {x, y, w, h} in CSS px;
// the view is {w, h}. A box's id and saved flag ride along ({id, saved}).
import { G, M, bottomOf, topOf } from './geometry.js';

const STEP = 16; // px: the grid the nearest free place is searched on, after the windows' own edges

// a remembered layout as it should be ({id: {a: anchor, s: size}}; another version's, or a hand-edited one: what is not, is dropped)
const fine = (a) => a && (a.h === 'l' || a.h === 'r') && (a.v === 't' || a.v === 'b')
  && Number.isFinite(a.x) && Number.isFinite(a.y);
export function valid(s) {
  if (!s || typeof s !== 'object' || Array.isArray(s))
    return null;
  const out = Object.fromEntries(Object.entries(s).filter(([, e]) => e && fine(e.a) && typeof e.s === 'string'));
  return Object.keys(out).length ? out : null;
}

export const hit = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

// a box inside the view: its margins M (the top: TOP, under the top bar)
const inside = (b, view) => b.x >= M && b.x + b.w <= view.w - M && b.y >= topOf(view) && b.y + b.h <= bottomOf(view);

// The nearest place {x, y} where a box of b's size is inside the view and
// clear of the others, from `from`: beside or below or above one of them, or
// anywhere on the grid. null: there is none.
export function nearestFree({ w, h }, others, view, from) {
  const cands = [];
  for (const o of others) {
    cands.push({ x: o.x, y: o.y + o.h + G }, { x: o.x, y: o.y - G - h }, { x: o.x + o.w + G, y: o.y }, { x: o.x - G - w, y: o.y });
  }
  for (let y = topOf(view); y <= bottomOf(view) - h; y += STEP)
    for (let x = M; x <= view.w - M - w; x += STEP)
    cands.push({ x, y });
  let best = null, bd = Infinity;
  for (const c of cands) {
    const b = { x: Math.round(c.x), y: Math.round(c.y), w, h };
    if (!inside(b, view) || others.some((o) => hit(b, o)))
      continue;
    const d = (b.x - from.x) ** 2 + (b.y - from.y) ** 2;
    if (d < bd) {
      bd = d;
      best = b;
    }
  }
  return best && { x: best.x, y: best.y };
}

// Whether the layout is not clear: two boxes overlap, or a box runs past the view's bottom (its margin, or a strip's top),
// its left edge, or its right margin.
export function clashes(boxes, view) {
  return boxes.some((b, i) => b.y + b.h > bottomOf(view) || b.x < 0 || b.x + b.w > view.w - M
    || boxes.some((o, j) => j > i && hit(b, o)));
}

// Who moves when two boxes overlap: an unsaved one (the plan's) before a saved
// one (the user's); of two unsaved, the later listed; of two saved, only the
// window pref (the one the user grew) moves, else neither (a drag stands).
function mover(a, b, pref) {
  if (a.saved !== b.saved)
    return a.saved ? b : a;
  const p = pref != null && (a.id === pref || b.id === pref) ? (a.id === pref ? a : b) : null;
  if (!a.saved)
    return p ? (p === a ? b : a) : b;
  return p;
}

// The moves that clear the overlaps of list ([{id, x, y, w, h, saved}]): each
// moving window goes to its nearest free place. -> {moves: [{id, x, y}],
// failed}: failed when pref (a window the user grew) has no clear place, then
// nothing moves (the caller reverts its change). A window with no room stays.
export function clear(list, view, pref = null) {
  const cur = list.map((b) => ({ ...b }));
  const moves = [], stuck = new Set();
  for (let n = 0; n < 4 * list.length + 4; n++) {
    let pick = -1;
    for (let i = 0; i < cur.length && pick < 0; i++) {
      for (let j = i + 1; j < cur.length && pick < 0; j++) {
        if (!hit(cur[i], cur[j]))
          continue;
        const m = mover(cur[i], cur[j], pref);
        if (m && !stuck.has(m.id))
          pick = cur.indexOf(m);
      }
    }
    if (pick < 0)
      break;
    const m = cur[pick];
    const at = nearestFree(m, cur.filter((_, k) => k !== pick), view, m);
    if (!at) {
      if (m.id === pref)
        return { moves: [], failed: true };
      stuck.add(m.id);
      continue;
    }
    Object.assign(m, at);
    moves.push({ id: m.id, x: at.x, y: at.y });
  }
  const grown = pref != null ? cur.find((b) => b.id === pref) : null;
  if (grown && cur.some((o) => o !== grown && hit(o, grown)))
    return { moves: [], failed: true };
  return { moves, failed: false };
}

// The user's windows that cover each other since one's content grew, moved apart: list is each at its own place ({id, x, y, w, h}) with `pinned` (it
// never moves) and `over`, the ids the user laid it over (that overlap stands). The larger keeps its place, or takes the nearest that is free of
// the larger ones: it is the one in use, and a smaller one gives way. others: the fixed boxes.
// -> [{id, x, y}]; one with no free place stays.
export function aside(list, others, view) {
  const placed = [], moves = [];
  for (const b of list.toSorted((p, q) => (q.pinned ? 1 : 0) - (p.pinned ? 1 : 0) || q.w * q.h - p.w * p.h)) {
    const covered = placed.some((o) => hit(b, o) && !b.over?.has(o.id) && !o.over?.has(b.id));
    const at = covered && !b.pinned ? nearestFree(b, [...placed, ...others], view, b) : null;
    if (at)
      moves.push({ id: b.id, ...at });
    placed.push({ ...b, ...at });
  }
  return moves;
}
