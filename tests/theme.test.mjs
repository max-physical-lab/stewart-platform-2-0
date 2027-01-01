import { HELP_TEXT } from '../web/control/plan.js';
// The light / dark setting shared by the control and replay pages (hwc/web/shared/theme.js): the pin on <html
// data-theme, the stored choice under one key, and a storage that is blocked (it must never break a page).
import assert from 'node:assert/strict';
import test from 'node:test';
import { KEY, getTheme, initTheme, setTheme, setThemeKey } from 'hwc/shared/theme.js';
import { viewMenu } from 'hwc/control/viewmenu.js';
import { THEME_KEY } from '../web/shared/theme-key.js';
import { install } from 'hwc/test-dom.mjs';

// A page: its <html>, the system's preference, a storage (a Map-backed one, or one that throws), the listeners.
function page({ system = false, stored = null, blocked = false } = {}) {
  const root = { dataset: {} }, map = new Map(), listeners = {};
  if (stored !== null) map.set(KEY, stored);
  const ok = {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(k, String(v)); },
    removeItem: (k) => { map.delete(k); },
  };
  const boom = () => { throw new Error('storage blocked'); };
  const def = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  def('document', { documentElement: root });
  def('localStorage', blocked ? { getItem: boom, setItem: boom, removeItem: boom } : ok);
  def('matchMedia', () => ({ matches: system, addEventListener: (t, f) => { listeners[`media ${t}`] = f; } }));
  def('addEventListener', (t, f) => { listeners[t] = f; });
  return { root, map, listeners };
}

test('initTheme applies a stored pin that differs from the system', () => {
  const p = page({ system: false, stored: 'dark' });
  initTheme();
  assert.equal(p.root.dataset.theme, 'dark');
  assert.equal(getTheme(), 'dark');
});

test('a stored pin equal to the system look is dropped: the page follows the system', () => {
  const p = page({ system: true, stored: 'dark' });
  initTheme();
  assert.equal(p.root.dataset.theme, undefined);
  assert.equal(p.map.has(KEY), false);
  assert.equal(getTheme(), 'dark');
});

test('no stored choice: no pin, the system look', () => {
  const p = page({ system: false });
  initTheme();
  assert.equal(p.root.dataset.theme, undefined);
  assert.equal(getTheme(), 'light');
});

test('setTheme pins a look that differs from the system and stores it; the system look clears the pin', () => {
  const p = page({ system: true });
  setTheme('light');
  assert.equal(p.root.dataset.theme, 'light');
  assert.equal(p.map.get(KEY), 'light');
  assert.equal(getTheme(), 'light');
  setTheme('dark'); // the system's look: no pin, nothing stored
  assert.equal(p.root.dataset.theme, undefined);
  assert.equal(p.map.has(KEY), false);
  setTheme(null);
  assert.equal(p.root.dataset.theme, undefined);
});

test('a storage that throws never breaks the page: the look still applies for this page', () => {
  page({ system: false, stored: null, blocked: true });
  assert.doesNotThrow(() => initTheme());
  assert.doesNotThrow(() => setTheme('dark'));
  assert.equal(document.documentElement.dataset.theme, 'dark');
  assert.equal(getTheme(), 'dark');
  assert.doesNotThrow(() => setTheme(null));
});

test('the startup repaint sees the stored choice already applied', () => {
  page({ system: false, stored: 'dark' });
  const seen = [];
  initTheme(() => seen.push(getTheme()));
  assert.deepEqual(seen, ['dark']); // once, at startup, with the pin in effect
});

test('a choice made on the other page (same key, storage event) is applied and repaints', () => {
  const p = page({ system: false });
  let repaints = 0;
  initTheme(() => { repaints++; });
  assert.equal(repaints, 1); // the startup call
  p.map.set(KEY, 'dark');
  p.listeners.storage({ key: 'some-other-key' });
  assert.equal(p.root.dataset.theme, undefined); // another key: nothing
  assert.equal(repaints, 1);
  p.listeners.storage({ key: KEY });
  assert.equal(p.root.dataset.theme, 'dark');
  assert.equal(repaints, 2);
});

test('a change of the system look repaints the page', () => {
  const p = page({ system: false });
  let repaints = 0;
  initTheme(() => { repaints++; });
  p.listeners['media change']();
  assert.equal(repaints, 2); // the startup call and this one
});

test('View ▾ Dark pins the look under the control key; another tab\'s storage event repaints the button', () => {
  const hwcKey = KEY; // viewMenu sets hwc's key for this module: restored below, so no later test sees it
  try {
    const p = page({ system: false });
    install(); // the builders need only createElement; viewMenu also takes the document's listeners
    Object.defineProperty(globalThis.document, 'documentElement', { value: p.root, configurable: true }); // the page's root, as viewMenu reads it
    globalThis.document.addEventListener = () => {};
    const { pop } = viewMenu({ show: [], feed: { span: () => 1, setSpan() {}, onSpan() {} }, onReset() {}, help: HELP_TEXT, helpSummary: 'Help: mouse, keys, Disturb', themeKey: THEME_KEY });
    const dark = pop.querySelectorAll('button').find((b) => b.textContent === 'Dark');
    Object.defineProperty(dark, 'classList', { value: { toggle: (_c, on) => { dark.lit = on; } } }); // happy-dom has no classes
    dark.dispatchEvent(new Event('click'));
    assert.equal(p.root.dataset.theme, 'dark');
    assert.equal(p.map.get(THEME_KEY), 'dark'); // the key the replay page's themeKey shares
    assert.equal(dark.lit, true);
    p.map.delete(THEME_KEY); // the other tab follows the system again
    p.listeners.storage({ key: THEME_KEY });
    assert.equal(p.root.dataset.theme, undefined);
    assert.equal(dark.lit, false); // the other tab's choice repaints this page's button
  } finally {
    setThemeKey(hwcKey);
  }
});
