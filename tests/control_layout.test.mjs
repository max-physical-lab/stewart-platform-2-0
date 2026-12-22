// The control page's pure parts: window geometry (snap, anchors, size
// steps, the default layout), the time charts' arithmetic (window, scale,
// decimation, end labels, crank sense), the time-scale slider and the Now
// panel's state colors.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { G, KEEP, M, SNAP, TOP, anchorOf, defaults, fromAnchor, keep, snap, stepped } from '../web/control/win/geometry.js';
import { aside, clashes, clear, hit, nearestFree } from '../web/control/win/layout.js';
import { stripLayout } from '../web/control/win/strip.js';
import { crankSense } from '../web/shared/crank.js';
import { SPAN_MAX, SPAN_MIN, first, history, nice, scaler, sliderOf, spanOf, spread, stride }
  from '../web/control/chart/timeaxis.js';
import { policy } from '../web/control/policy.js';
import { LO, ceiling, rateText, settle } from '../web/control/timescale.js';

const view = { w: 1400, h: 900 };

test('snap: a view edge, beside another window with the gap, edges aligned; nothing out of reach', () => {
  const b = { x: M + SNAP - 1, y: 300, w: 200, h: 100 };
  assert.deepEqual(snap(b, [], view), { x: M, y: 300, gx: M, gy: null });
  const o = { x: 600, y: 280, w: 300, h: 200 };
  const s = snap({ x: 600 + 300 + G + 5, y: 284, w: 200, h: 100 }, [o], view);
  assert.equal(s.x, 600 + 300 + G); // beside it
  assert.equal(s.y, 280); // tops aligned
  assert.equal(s.gx, 600 + 300 + G / 2);
  const far = snap({ x: 1000, y: 600, w: 100, h: 50 }, [o], view); // > NEAR below it: it does not count on x
  assert.deepEqual([far.x, far.gx], [1000, null]);
});

test('anchor: kept by the nearest corner, so a resized view keeps a window by its edges', () => {
  const b = { x: 1100, y: 700, w: 250, h: 150 };
  const a = anchorOf(b, view);
  assert.deepEqual(a, { h: 'r', x: 50, v: 'b', y: 50 });
  assert.deepEqual(fromAnchor(a, 250, 150, { w: 1000, h: 600 }), [700, 400]);
  assert.deepEqual(fromAnchor(anchorOf({ x: 20, y: 60, w: 200, h: 80 }, view), 200, 80, { w: 800, h: 500 }), [20, 60]);
});

test('a size step grows away from the nearest edges; KEEP px always stay in view', () => {
  assert.deepEqual(stepped({ x: 1100, y: 700, w: 250, h: 150 }, 400, 300, view), [950, 550]);
  assert.deepEqual(stepped({ x: 12, y: 56, w: 250, h: 150 }, 400, 300, view), [12, 56]);
  assert.deepEqual(keep(5000, -40, 300, 100, view), [view.w - KEEP, TOP]); // never under the top bar
  assert.deepEqual(keep(-1000, 0, 300, 100, view), [M - 300 + KEEP, TOP]);
});

test('the default layout: two columns under the bar, the bottom row filling the room between', () => {
  const L = defaults(view, { left: [{ id: 'a', w: 270, h: 200 }, { id: 'b', w: 240, h: 100 }],
    right: [{ id: 'c', w: 290, h: 300 }], bottom: [{ id: 'n', w: 180, h: 160 }, { id: 't', w: 900, h: 260 }], fill: 't' });
  assert.deepEqual(L.a, { x: M, y: TOP });
  assert.deepEqual(L.b, { x: M, y: TOP + 200 + G });
  assert.deepEqual(L.c, { x: view.w - M - 290, y: TOP });
  assert.deepEqual(L.n, { x: M, y: view.h - M - 160 }); // no column reaches the row's top (view height - M - 260): it starts at the margin
  const x = M + 180 + G;
  assert.deepEqual(L.t, { x, y: view.h - M - 260, w: 900 });
  // a column that reaches the row's top: the row starts past it, and ends at the right column's edge
  const R = defaults(view, { left: [{ id: 'a', w: 270, h: 700 }], right: [{ id: 'c', w: 290, h: 780 }],
    bottom: [{ id: 'n', w: 180, h: 160 }, { id: 't', w: 900, h: 260 }], fill: 't' });
  assert.deepEqual(R.n, { x: M + 270 + G, y: view.h - M - 160 });
  // the right column's edge (view.w - M - 290) less G, the row's room: 1098 - G - 482
  assert.deepEqual(R.t, { x: M + 270 + G + 180 + G, y: view.h - M - 260, w: view.w - M - 290 - G - (M + 270 + G + 180 + G) });
});

test("the view's measured top (under the bar): keep, snap, the nearest free place and the default layout respect it; no top: TOP", () => {
  const v = { w: 1000, h: 700, top: 80 };
  assert.deepEqual(keep(300, 0, 200, 100, v), [300, 80]);
  assert.deepEqual(keep(300, 0, 200, 100, { w: 1000, h: 700 }), [300, TOP]);
  assert.equal(snap({ x: 300, y: 84, w: 200, h: 100 }, [], v).y, 80); // the top edge snaps to the bar's band
  assert.ok(nearestFree({ w: 200, h: 100 }, [], v, { x: 0, y: 0 }).y >= 80);
  assert.deepEqual(defaults(v, { left: [{ id: 'a', w: 270, h: 200 }], top: v.top }).a, { x: M, y: 80 });
});

test('strip: tiles fill rows left to right on the bottom margin; one that does not fit wraps to the next row', () => {
  const v = { w: 600, h: 600 };
  const s = stripLayout(v, [{ id: 'a', w: 200, h: 40 }, { id: 'b', w: 250, h: 40 }, { id: 'c', w: 300, h: 40 }]);
  assert.deepEqual(s.at.a, { x: M, y: s.top });
  assert.deepEqual(s.at.b, { x: M + 200 + G, y: s.top });
  assert.deepEqual(s.at.c, { x: M, y: s.top + 40 + G }); // 300 more would reach 782 > 588: the next row
  assert.equal(s.top, v.h - M - 40 * 2 - G); // two rows: the block ends M above the bottom
  assert.deepEqual(stripLayout({ w: 800, h: 600 }, [{ id: 'a', w: 200, h: 40 }]).top, 600 - M - 40);
});

test('the window: 1–60 s, log, continuous both ways', () => {
  assert.equal(spanOf(0), SPAN_MIN);
  assert.equal(spanOf(1), SPAN_MAX);
  assert.ok(Math.abs(spanOf(0.5) - Math.sqrt(SPAN_MIN * SPAN_MAX)) < 1e-9);
  for (const s of [1, 2.5, 6, 30, 60]) assert.ok(Math.abs(spanOf(sliderOf(s)) - s) < 1e-9);
});

test('history: SPAN_MAX s kept, a time going back starts over; the window found by search', () => {
  const h = history();
  for (let i = 0; i <= 70 * 60; i++) h.push({ t: i / 60 });
  assert.ok(h.buf[0].t >= 70 - SPAN_MAX - 1e-9 && h.buf[0].t < 70 - SPAN_MAX + 0.02);
  const k = first(h.buf, 70, 6);
  assert.ok(h.buf[k].t >= 64 && h.buf[k - 1].t < 64);
  assert.equal(first([{ t: 0 }, { t: 1 }], 10, 5), 2); // all older: an empty window
  assert.equal(first([], 0, 5), 0);
  h.push({ t: 1 });
  assert.equal(h.buf.length, 1);
  assert.equal(stride(3600, 400), 9);
  assert.equal(stride(100, 400), 1);
});

test('scale: fixed, or automatic in 1-2-5 steps that grow at once and shrink after HOLD s', () => {
  assert.deepEqual([0.07, 0.1, 0.11, 3, 7, 10].map(nice), [0.1, 0.1, 0.2, 5, 10, 10]);
  assert.equal(nice(1 + 1e-12), 1); // the shared rounding: a value a float short of 2 stays 1
  assert.equal(nice(2 + 1e-12), 2);
  assert.deepEqual(scaler([-5, 5])([100], 0), [-5, 5]);
  const s = scaler({ floor: 0.05 });
  assert.deepEqual(s([0.3], 0), [0, 0.5]);
  assert.deepEqual(s([0.01], 0.5), [0, 0.5]); // not yet
  assert.deepEqual(s([0.01], 0.5 + policy.chart.holdS), [0, 0.05]);
  assert.deepEqual(s([3], 2), [0, 5]); // at once
  assert.deepEqual(scaler({ floor: 0 })([], 0)[0], 0);
  assert.ok(scaler({ floor: 0 })([-3], 0)[1] > 0); // never an empty range
  const y = scaler({ sym: 5 });
  assert.deepEqual(y([-12, 3], 0), [-20, 20]);
});

test('end labels: at least the gap apart, in place where they can be, inside the box', () => {
  assert.deepEqual(spread([50, 10, 52], 11), [50, 10, 61]);
  assert.deepEqual(spread([95, 96], 10, 0, 100), [90, 100]);
});

test('cranks: odd legs (limits mirrored) drawn in their own sense, one pair of bands', () => {
  const lim = [{ min: -141.075, max: 84.505 }, { min: -84.505, max: 141.075 }];
  const c = crankSense([...lim, ...lim, ...lim]);
  assert.deepEqual(c.sign, [1, -1, 1, -1, 1, -1]);
  assert.deepEqual([c.lo, c.hi], [-141.075, 84.505]);
  assert.deepEqual(crankSense([{ min: -30, max: 60 }, { min: -60.0001, max: 30 }]).sign, [1, -1]); // rounding: still mirrored
});

test('time scale: the ceiling (min of kMax and the measured rtMax) only marks the track; settles on powers of two up to kMax', () => {
  assert.equal(ceiling(4, null), 2);
  assert.ok(Math.abs(ceiling(4, 0.39) - Math.log2(0.39)) < 1e-12);
  const top = Math.log2(4); // the slider's own max, not the ceiling
  assert.equal(settle(1, top), 1); // past the measured ceiling (0.39×): 2× is still asked
  assert.equal(settle(3, top), top); // past kMax: held at it
  assert.equal(settle(-2.05, top), -2); // ¼×
  assert.equal(settle(-1.5, top), -1.5);
  assert.equal(settle(LO, top), LO);
  assert.deepEqual([0.0156, 0.25, 1, 12].map(rateText), ['0.016×', '0.25×', '1.0×', '12×']);
});

test('keep: a window that fits keeps its bottom M px above the view; one taller keeps its title in view', () => {
  assert.deepEqual(keep(100, 900, 200, 300, view), [100, view.h - 300 - M]);
  assert.deepEqual(keep(100, 900, 200, 1000, view), [100, view.h - 30]);
});

test('defaults: a left window that does not fit under the last goes into a second column beside it', () => {
  const L = defaults(view, { left: [{ id: 'a', w: 270, h: 600 }, { id: 'b', w: 240, h: 400 }],
    bottom: [{ id: 'n', w: 180, h: 160 }] });
  assert.deepEqual(L.a, { x: M, y: TOP });
  assert.deepEqual(L.b, { x: M + 270 + G, y: TOP });
  assert.deepEqual(L.n, { x: M, y: view.h - M - 160 }); // neither column reaches the row (a ends at 656, the row starts at 728)
  const T = defaults(view, { left: [{ id: 'a', w: 270, h: 600 }, { id: 'b', w: 240, h: 700 }],
    bottom: [{ id: 'n', w: 180, h: 160 }] });
  assert.deepEqual(T.n, { x: M + 270 + G + 240 + G, y: view.h - M - 160 }); // b reaches the row: the row starts past it
});

test('clashes: an overlap, or a box below the bottom margin of a view it fits in', () => {
  assert.equal(clashes([{ x: 0, y: 0, w: 100, h: 100 }, { x: 50, y: 50, w: 100, h: 100 }], view), true);
  assert.equal(clashes([{ x: 0, y: 0, w: 100, h: 100 }, { x: 100, y: 0, w: 100, h: 100 }], view), false); // edge on edge is clear
  assert.equal(clashes([{ x: 0, y: 600, w: 100, h: 100 }], { w: 400, h: 690 }), true);
});

test('nearestFree: the nearest clear place inside the view, beside a window or on the grid', () => {
  const o = { x: 12, y: 56, w: 200, h: 200 };
  const p = nearestFree({ w: 100, h: 100 }, [o], { w: 600, h: 600 }, { x: 230, y: 60 });
  assert.ok(p.x >= o.x + o.w + G && p.y === TOP); // beside it, not over it (the grid may land a few px off the gap)
  assert.equal(nearestFree({ w: 100, h: 100 }, [{ x: 0, y: 0, w: 600, h: 600 }], { w: 600, h: 600 }, { x: 0, y: 0 }), null);
});

test('clear: an unsaved window moves off a saved one; saved windows stand; a grown window with no room fails', () => {
  const v = { w: 1000, h: 700 };
  const s = { id: 's', x: 100, y: 100, w: 200, h: 200, saved: true };
  const u = { id: 'u', x: 150, y: 150, w: 200, h: 100, saved: false };
  const r = clear([s, u], v);
  assert.equal(r.failed, false);
  assert.deepEqual(r.moves.map((m) => m.id), ['u']);
  assert.equal(hit({ ...r.moves[0], w: 200, h: 100 }, s), false); // a clear place, nearest to where it was
  assert.deepEqual(clear([s, { ...s, id: 't' }], v), { moves: [], failed: false }); // two saved: the user's, as they are
  const big = { id: 'big', x: 12, y: 56, w: 376, h: 232, saved: true };
  const g = { id: 'g', x: 12, y: 56, w: 100, h: 50, saved: true };
  assert.deepEqual(clear([big, g], { w: 400, h: 300 }, 'g'), { moves: [], failed: true });
  // grown, and overlapping an unsaved window: that one moves, the grown stays
  const q = clear([{ id: 'u', x: 12, y: 56, w: 100, h: 50, saved: false }, { id: 'g', x: 50, y: 60, w: 100, h: 50, saved: false }], v, 'g');
  assert.equal(q.failed, false);
  assert.deepEqual(q.moves.map((m) => m.id), ['u']);
});

test('a column never stacks a window over a fixed card, and squeezes a scrolling one into the room left', () => {
  const fixed = [{ x: 628, y: 12, w: 384, h: 353 }, { x: 302, y: 12, w: 314, h: 46 }];
  const v = { w: 1024, h: 768, top: 56, bottom: 605, fixed };
  const box = (id, w, h, min) => ({ id, w, h, ...(min ? { min } : {}) });
  const left = [box('a', 220, 86), box('b', 240, 185), box('c', 268, 245), box('p', 250, 199), box('d', 257, 473, 160)];
  const out = defaults(v, { left, top: 56 });
  assert.equal(out.p.y, 58 + G, 'under the switcher it would cover');
  assert.deepEqual(out.d, { x: out.p.x, y: out.p.y + 199 + G, h: 605 - (out.p.y + 199 + G) }, 'squeezed under Pitcher, not a third column');
  for (const b of left) {
    const o = { ...b, ...out[b.id], h: out[b.id].h ?? b.h };
    assert.ok(!fixed.some((f) => hit(o, f)), `${b.id} clear of the fixed cards`);
  }
});

test('one nice(): the replay plot draws its ticks with the chart module\'s, and defines none', () => {
  const plot = readFileSync(new URL('../web/replay/plot.js', import.meta.url), 'utf8');
  assert.match(plot, /import \{[^}]*\bnice\b[^}]*\} from '\.\.\/control\/chart\/timeaxis\.js';/);
  assert.doesNotMatch(plot, /\bnice\s*=|function nice\b/);
});

// two windows the user stacked, G apart; `a` grown by `more` px
const stacked = (more, over = {}) => [
  { id: 'a', x: M, y: TOP, w: 200, h: 100 + more, pinned: false, ...over.a },
  { id: 'b', x: M, y: TOP + 100 + G, w: 200, h: 120, pinned: false, ...over.b }];

test('aside: what a grown window covers moves to a free place, the grown one stays; apart, nothing moves', () => {
  assert.deepEqual(aside(stacked(0), [], view), []);
  const list = stacked(60), [m, ...more] = aside(list, [], view);
  assert.deepEqual([m.id, more], ['b', []]);
  assert.equal(hit(list[0], { ...list[1], ...m }), false);
  assert.deepEqual(aside(list.toReversed(), [], view), [m], 'whichever is listed first');
});

test('aside: an overlap the user made stays; a pinned window never moves; a place another window holds is not free', () => {
  assert.deepEqual(aside(stacked(60, { a: { over: new Set(['b']) } }), [], view), []);
  assert.deepEqual(aside(stacked(60, { b: { over: new Set(['a']) } }), [], view), []);
  assert.deepEqual(aside(stacked(60, { b: { pinned: true } }), [], view).map((m) => m.id), ['a']);
  const [free] = aside(stacked(60), [], view), box = { x: free.x, y: free.y, w: 200, h: 120 };
  const [other] = aside(stacked(60), [box], view);
  assert.equal(hit({ ...box, x: other.x, y: other.y }, box), false);
  assert.deepEqual(aside(stacked(60), [{ x: 0, y: 0, w: view.w, h: view.h }], view), [], 'no free place: it stays');
});

test('aside: the larger window takes the nearest place under the pinned one, and the smaller one in that place gives way', () => {
  const top = { id: 'top', x: M, y: TOP, w: 200, h: 208, pinned: true };
  const big = { id: 'big', x: M, y: TOP + 150, w: 200, h: 300 }, small = { id: 'small', x: M, y: TOP + 230, w: 180, h: 40 };
  const at = Object.fromEntries(aside([top, small, big], [], view).map(({ id, x, y }) => [id, { x, y }]));
  assert.equal(at.big.x, M);
  assert.ok(at.big.y >= TOP + 208 && at.big.y <= TOP + 208 + G, `right under it: ${at.big.y}`);
  assert.equal(hit({ ...big, ...at.big }, { ...small, ...at.small }), false);
  assert.equal(at.top, undefined);
});
