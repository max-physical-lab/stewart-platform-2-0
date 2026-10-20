// The replay's camera window opens at the dock's width (--dock-w) or the default (320 px), never NaN; on a first view it
// starts collapsed in the bottom left corner (clear of the model), and a remembered placement wins.
import assert from 'node:assert/strict';
import test from 'node:test';
import { dockWidth, firstPlace } from '../web/replay/eyecam.js';

test('a first view (nothing remembered) starts collapsed at the bottom left, not over the model', () => {
  assert.deepEqual(firstPlace({}, 800), { x: 12, y: 800, open: false });
});

test('a remembered placement is kept as it was left: no first-view default over it', () => {
  assert.deepEqual(firstPlace({ x: 400, y: 90, open: true, w: 320, fov: 60 }, 800), {});
});

test('a defined --dock-w sets the window width (px, as the CSS length reads)', () => {
  assert.equal(dockWidth(' 300px'), 300);
  assert.equal(dockWidth('412'), 412);
});

test('no --dock-w defined: the default 320 px, not NaN and not the canvas size', () => {
  assert.equal(dockWidth(''), 320);
  assert.equal(dockWidth(undefined), 320);
  assert.equal(dockWidth('auto'), 320);
});
