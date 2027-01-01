// The startup bar (web/control/loader.js) on tests/dom.mjs (happy-dom): one line says what the person waits for, in their words; the
// stages behind it go to the console only.
import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const frames = [];
globalThis.requestAnimationFrame = (fn) => { frames.push(fn); return frames.length; };
globalThis.cancelAnimationFrame = () => {};
globalThis.PerformanceObserver = class { observe() {} disconnect() {} };

const fill = document.createElement('i'), line = document.createElement('span');
const bar = document.createElement('div');
bar.querySelector = (sel) => ({ '.ld-bar i': fill, '.ld-now': line })[sel] ?? null;
document.getElementById = () => bar;

const { startup, codeLoaded, draw, fail, finish } = await import('../web/control/loader.js');
// the poll interval (started at setup) keeps the process alive: finish() clears it whatever a test did, so a failing test ends the run at once
after(() => finish());
const said = () => {
  draw();
  frames.splice(0).forEach((fn) => fn());
  return line.textContent;
};

test('the line says the page loads, then the machine starts, then why it waits; never a file count or a step', () => {
  assert.equal(said(), 'Loading');
  codeLoaded();
  startup.bytes('download', 1e6, 2e7, '1/3 files');
  assert.equal(said(), 'Loading');
  for (const id of ['download', 'parse', 'scene']) startup.end(id, '596 meshes');
  startup.begin('host', 'connecting');
  startup.steps('host', 2, 4, '');
  assert.equal(said(), 'Starting the machine');
  startup.reopen('host', 'Not connected');
  assert.equal(said(), 'Not connected');
  startup.wait('host', 'starting'); // the line is back
  assert.equal(said(), 'Starting the machine');
});

test('a failure stays on the line, without its cause (the console has it)', () => {
  fail(null, 'model.glb: HTTP 404');
  assert.equal(line.textContent, 'Couldn\'t load the page');
  assert.equal(bar.dataset.state, 'failed');
});
