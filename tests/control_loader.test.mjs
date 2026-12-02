// The startup bar (web/control/loader.js) on tests/dom.mjs (happy-dom): its stage rows are built once, when the module is set up (not at the
// first frame), so one li per stage whatever number of frames draw it.
import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { install } from './dom.mjs';

install();
const frames = [];
globalThis.requestAnimationFrame = (fn) => { frames.push(fn); return frames.length; };
globalThis.cancelAnimationFrame = () => {};
globalThis.PerformanceObserver = class { observe() {} disconnect() {} };

const fill = document.createElement('i'), line = document.createElement('span'), list = document.createElement('ol');
const bar = document.createElement('div');
bar.querySelector = (sel) => ({ '.ld-bar i': fill, '.ld-now': line, '.ld-stages': list })[sel] ?? null;
document.getElementById = () => bar;

const { startup, codeLoaded, finish } = await import('../web/control/loader.js');
const stages = startup.view().stages.length;
// the poll interval (started at setup) keeps the process alive: finish() clears it whatever a test did, so a failing test ends the run at once
after(() => finish());

test('the stage rows are built at module setup: one li per stage before any frame draws (none appended: the assertion says so)', () => {
  assert.ok(stages > 0);
  assert.equal(list.children.length, stages, `${stages} stage rows must be appended to the list at setup (loader.js), found ${list.children.length}`);
});

test('drawing twice (two frames) keeps one li per stage', () => {
  // the rows must be there before a frame draws them: a missing row fails here with its count, not as a TypeError inside a frame
  assert.equal(list.children.length, stages, 'no rows to draw: loader.js did not append them at setup');
  codeLoaded();
  frames.splice(0).forEach((fn) => fn());
  codeLoaded();
  frames.splice(0).forEach((fn) => fn());
  assert.equal(list.children.length, stages);
});
