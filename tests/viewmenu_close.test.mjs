import { HELP_TEXT } from '../web/control/plan.js';
import { THEME_KEY } from '../web/shared/theme-key.js';
// View ▾ (web/control/viewmenu.js) closes by Escape and by a press outside its popover and button, and its disclosure says so:
// aria-expanded follows the popover ("true" open, "false" shut). The Escape walk (pointer.js pressEscape) and the document's
// pointerdown are driven by hand: happy-dom has no event dispatch for the document.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const docListeners = {};
document.addEventListener = (t, f) => { (docListeners[t] ??= []).push(f); };
const map = new Map();
Object.assign(globalThis, { window: { innerWidth: 1280, addEventListener() {} },
  localStorage: { getItem: (k) => map.get(k) ?? null, setItem: (k, v) => map.set(k, String(v)), removeItem: (k) => map.delete(k) },
  matchMedia: () => ({ matches: false, addEventListener() {} }) });
const { viewMenu } = await import('hwc/control/viewmenu.js');
const { pressEscape } = await import('hwc/control/pointer.js');

function open() {
  const { button, pop } = viewMenu({ show: [], feed: { span: () => 1, setSpan() {}, onSpan() {} }, onReset() {}, help: HELP_TEXT, helpSummary: 'Help: mouse, keys, Disturb', themeKey: THEME_KEY });
  return { button, pop };
}

test('View ▾ aria-expanded is "false" after Escape closes it', () => {
  const { button, pop } = open();
  assert.equal(button.getAttribute('aria-expanded'), 'false', 'shut at the start');
  button.dispatchEvent(new Event('click'));
  assert.equal(pop.hidden, false);
  assert.equal(button.getAttribute('aria-expanded'), 'true', 'open');
  pressEscape();
  assert.equal(pop.hidden, true);
  assert.equal(button.getAttribute('aria-expanded'), 'false', 'Escape shut it: the disclosure says so');
});

test('View ▾ aria-expanded is "false" after a press outside the popover and button closes it', () => {
  const { button, pop } = open();
  button.dispatchEvent(new Event('click'));
  assert.equal(button.getAttribute('aria-expanded'), 'true');
  const outside = document.createElement('div');
  for (const f of docListeners.pointerdown ?? []) f({ type: 'pointerdown', target: outside });
  assert.equal(pop.hidden, true);
  assert.equal(button.getAttribute('aria-expanded'), 'false', 'an outside press shut it: the disclosure says so');
});

test('a press on the View ▾ button itself is the toggle, not an outside press', () => {
  const { button, pop } = open();
  button.dispatchEvent(new Event('click'));
  for (const f of docListeners.pointerdown ?? []) f({ type: 'pointerdown', target: button });
  assert.equal(pop.hidden, false, 'the outside-press handler leaves the button to its own click');
  assert.equal(button.getAttribute('aria-expanded'), 'true');
});
