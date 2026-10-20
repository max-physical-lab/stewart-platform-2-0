// The replay's camera window opens at the dock's width (--dock-w) or the default (320 px), never NaN.
import assert from 'node:assert/strict';
import test from 'node:test';
import { dockWidth } from '../web/replay/eyecam.js';

test('a defined --dock-w sets the window width (px, as the CSS length reads)', () => {
  assert.equal(dockWidth(' 300px'), 300);
  assert.equal(dockWidth('412'), 412);
});

test('no --dock-w defined: the default 320 px, not NaN and not the canvas size', () => {
  assert.equal(dockWidth(''), 320);
  assert.equal(dockWidth(undefined), 320);
  assert.equal(dockWidth('auto'), 320);
});
