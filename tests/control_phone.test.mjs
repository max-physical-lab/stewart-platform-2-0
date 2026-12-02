// The phone layout's pure parts (web/control/win/sheet.js): the bottom sheet's detents and where a drag settles.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { FLICK, cover, detents, dragged, settle } from '../web/control/win/sheet.js';
import { PLAN, phoneGroups } from '../web/control/plan.js';
import { layoutOf, WINDOW_IDS } from '../web/control/window/registry.js';
const DESK_IDS = WINDOW_IDS.filter((id) => layoutOf(id)); // the desk's windows (a registry window with a layout)

const d = detents(812); // a 375 × 812 phone

test('detents: peek, half, most of the screen, ascending', () => {
  assert.deepEqual(d, [168, 406, 698]);
});

test('a slow release settles on the nearest detent; a flick goes one on, never past the ends', () => {
  assert.equal(settle({ at: 1, h: 600, v: 0.1, moved: 194, detents: d }), 2);
  assert.equal(settle({ at: 1, h: 300, v: -0.1, moved: 106, detents: d }), 1);
  assert.equal(settle({ at: 1, h: 420, v: FLICK + 0.1, moved: 14, detents: d }), 2); // flicked up, though nearest is half
  assert.equal(settle({ at: 1, h: 390, v: -(FLICK + 0.1), moved: 16, detents: d }), 0);
  assert.equal(settle({ at: 2, h: 698, v: 2, moved: 30, detents: d }), 2);
  assert.equal(settle({ at: 0, h: 150, v: -2, moved: 18, detents: d }), 0);
});

test('a tap on the grabber steps up, from the top back to peek; a press on the tabs stays', () => {
  assert.equal(settle({ at: 0, h: 168, moved: 2, detents: d, tapped: true }), 1);
  assert.equal(settle({ at: 2, h: 698, moved: 0, detents: d, tapped: true }), 0);
  assert.equal(settle({ at: 1, h: 406, moved: 3, detents: d }), 1);
});

test('dragging is kept between a little under peek and the top', () => {
  assert.equal(dragged(406, -1000, d), 128);
  assert.equal(dragged(406, 1000, d), 698);
  assert.equal(dragged(406, 50, d), 456);
});

test('the view is framed between the bar and the sheet, or left of the column on its side', () => {
  assert.deepEqual(cover({ W: 375, H: 812, barBottom: 56, sheet: 406, column: 375 }), { top: 64, bottom: 406, left: 0, right: 0 });
  assert.deepEqual(cover({ W: 844, H: 390, barBottom: 50, sheet: 195, column: 360 }), { top: 58, bottom: 0, left: 0, right: 372 });
});

test('every desk window id is in exactly one phone group, and the groups cover the desk', () => {
  const groups = phoneGroups(PLAN), ids = Object.values(groups).flat();
  assert.deepEqual(Object.keys(groups), ['Control', 'Monitor']);
  assert.equal(new Set(ids).size, ids.length); // none twice
  assert.deepEqual([...ids].sort(), [...DESK_IDS].sort()); // every desk window (the registry's layouts), and only those
  assert.deepEqual(groups.Control, PLAN.left);
});
