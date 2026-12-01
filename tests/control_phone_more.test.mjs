// The phone's top-bar menu (web/control/win/phone.js): the ⋯ button opens the rest of the bar and every close path shuts it, and the
// button's aria-expanded follows each one (the kit's disclosure). Runs on tests/fake_dom.mjs with a phone-sized window.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './fake_dom.mjs';

install();
const winListeners = {}, docListeners = {};
const on = (map) => (t, fn) => { (map[t] ??= []).push(fn); };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.window = { innerWidth: 390, innerHeight: 800, matchMedia: () => ({ matches: true, addEventListener() {} }),
  addEventListener: on(winListeners), removeEventListener() {} };
globalThis.document.addEventListener = on(docListeners);
globalThis.document.removeEventListener = () => {};
const { phoneShell } = await import('../web/control/win/phone.js');
const { pressEscape } = await import('../web/control/pointer.js');

function setup() {
  const bar = document.createElement('div');
  bar.classList.add('topbar');
  const desk = document.createElement('div');
  const shell = phoneShell({ desk, bar, onCover: () => {} });
  const more = [bar, ...bar.all()].find((n) => n.className.split(' ').includes('more'));
  return { bar, desk, shell, more };
}
const expanded = (n) => n.getAttribute('aria-expanded');
const press = (type, target) => (docListeners[type] ?? []).forEach((fn) => fn({ type, target }));

test('the more button opens the bar and says so (aria-expanded true); a second press shuts it', () => {
  const { bar, more } = setup();
  assert.ok(more, 'the ⋯ button is in the bar');
  assert.equal(expanded(more), 'false');
  more.dispatch('click');
  assert.equal(expanded(more), 'true');
  assert.ok(bar.classList.contains('open'));
  more.dispatch('click');
  assert.equal(expanded(more), 'false');
  assert.ok(!bar.classList.contains('open'));
});

test('an outside pointerdown shuts the menu and aria-expanded follows', () => {
  const { bar, more } = setup();
  more.dispatch('click');
  press('pointerdown', document.createElement('div'));
  assert.equal(expanded(more), 'false');
  assert.ok(!bar.classList.contains('open'));
});

test('Escape shuts the menu and aria-expanded follows', () => {
  const { bar, more } = setup();
  more.dispatch('click');
  pressEscape();
  assert.equal(expanded(more), 'false');
  assert.ok(!bar.classList.contains('open'));
});

test('a tool picked in the bar shuts the menu and aria-expanded follows', () => {
  const { bar, more } = setup();
  more.dispatch('click');
  const tool = { closest: (s) => (s === '.tool' ? {} : null) };
  (bar.listeners.click ?? []).forEach((fn) => fn({ type: 'click', target: tool }));
  assert.equal(expanded(more), 'false');
  assert.ok(!bar.classList.contains('open'));
});
