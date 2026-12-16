// The narrow desk's instrument strip (a view narrower than STRIP_MAX, not a phone): the instrument windows are collapsed tiles in
// rows along the bottom edge, and the desk's columns end above it (geometry.js bottomOf). An expanded tile is a row of its own
// above the collapsed ones, so the columns end above it too. Pure, no DOM: tiles are {id, w, h, open} (open: expanded); the
// view is {w, h}. Collapsed tiles fill rows left to right (one that does not fit starts the next row); a row is as tall as its
// tallest tile; the block of rows sits on the view's bottom margin.
// px: a view narrower than this takes the strip. The columns and the bottom row need about 1100 px for Time to stay on
// the screen beside the right column (measured: 1000 px runs it off the right edge, 1100 px does not)
import { G, M } from './geometry.js';

export const STRIP_MAX = 1100;

// -> {at: {id: {x, y}}, top: where the block's top row starts (the columns end G above it)}
export function stripLayout(view, tiles) {
  const rows = tiles.filter((t) => t.open).map((t) => [{ id: t.id, x: M, h: t.h }]); // expanded: rows of their own, on top
  let row = [], x = M;
  for (const t of tiles.filter((t) => !t.open)) {
    if (row.length && x + t.w > view.w - M) {
      rows.push(row);
      row = [];
      x = M;
    }
    row.push({ id: t.id, x, h: t.h });
    x += t.w + G;
  }
  if (row.length)
    rows.push(row);
  const at = {};
  let y = view.h - M; // the bottom edge of the row being placed; rows are placed from the last up
  for (let i = rows.length - 1; i >= 0; i--) {
    const rowH = Math.max(...rows[i].map((t) => t.h));
    for (const t of rows[i])
      at[t.id] = { x: t.x, y: y - rowH };
    y -= rowH + G;
  }
  return { at, top: rows.length ? y + G : view.h - M };
}
