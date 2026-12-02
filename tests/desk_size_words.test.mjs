// The desk's window chrome (web/control/win/desk.js) on tests/dom.mjs (happy-dom): a window's grow button says what its press does
// ('larger' while the window is at its smaller open size, 'smaller' at the largest) as its title and aria-label, after add() and after
// each size step; its close button says what it does (title) and is labelled 'close'.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const mq = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
class ResizeObserverStub { observe() {} unobserve() {} disconnect() {} }
Object.assign(globalThis, { ResizeObserver: ResizeObserverStub,
  window: { innerWidth: 1280, innerHeight: 800, matchMedia: mq, addEventListener() {}, removeEventListener() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} } });
const { makeDesk } = await import('../web/control/win/desk.js');

// the columns only: each window's size is its registry layout (web/control/window/registry.js: camera opens at 's')
const PLAN = () => ({ left: [], right: [], bottom: [], fill: null, narrow: { right: [], bottom: [], fill: null } });
const button = (w, cls) => w.root.querySelectorAll('button').find((b) => b.classList.contains(cls));

test('grow: its title and aria-label say what a press does, after add() and after each size step', () => {
  const desk = makeDesk({ plan: PLAN() });
  const w = desk.add({ id: 'camera', kind: 'panel', title: 'Camera', sizes: ['s', 'l'], widths: { s: 200, l: 400 }, body: [] });
  const grow = button(w, 'grow');
  assert.equal(w.size(), 's', 'the plan size');
  assert.equal(grow.getAttribute('title'), 'larger', 'at the smaller open size a press grows it');
  assert.equal(grow.getAttribute('aria-label'), 'larger');
  grow.dispatchEvent(new Event('click'));
  assert.equal(w.size(), 'l');
  assert.equal(grow.getAttribute('title'), 'smaller', 'at the largest a press shrinks it');
  assert.equal(grow.getAttribute('aria-label'), 'smaller');
  grow.dispatchEvent(new Event('click'));
  assert.equal(w.size(), 's');
  assert.equal(grow.getAttribute('title'), 'larger');
  assert.equal(grow.getAttribute('aria-label'), 'larger');
  desk.dispose();
});

test('close: labelled close, titled with what it does (it is hidden until the window has an onClose)', () => {
  const desk = makeDesk({ plan: PLAN() });
  const w = desk.add({ id: 'c', kind: 'card', title: 'C', sizes: ['s'], widths: { s: 200 }, body: [] });
  const close = button(w, 'close');
  assert.equal(close.getAttribute('aria-label'), 'close');
  assert.equal(close.getAttribute('title'), 'take it off the desk (Components puts it back)');
  desk.dispose();
});
