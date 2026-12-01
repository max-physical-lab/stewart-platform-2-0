// The startup bar (web/control/loader.js) on tests/fake_dom.mjs: its stage rows are built once, when the module is set up (not at the
// first frame), so one li per stage whatever number of frames draw it.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './fake_dom.mjs';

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

test('the stage rows are built at module setup: one li per stage before any frame draws', () => {
  assert.ok(stages > 0);
  assert.equal(list.children.length, stages);
});

test('drawing twice (two frames) keeps one li per stage', () => {
  codeLoaded();
  frames.splice(0).forEach((fn) => fn());
  codeLoaded();
  frames.splice(0).forEach((fn) => fn());
  assert.equal(list.children.length, stages);
  finish(); // clears the poll interval the module started
});
